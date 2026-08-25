"""
agent_context.py

Read-only context builders for the AI agent action registry (agent_actions.py).
Each builder returns a small, stable-indexed view of live data so a stage-B
LLM call can reference an item by index instead of describing a path it might
get wrong. Indices are GLOBAL within one builder call and never renumbered —
a caller that shortlists a subset (shortlist()) also gets back the set of
indices that subset drew from, so validation can check "was this index
actually shown to the model" rather than merely "is this index in range".

Deliberately read-only: nothing here writes to disk or to Sheets. Kept
separate from agent_actions.py so the registry stays about *what an action
does*, not how to look up the data it acts on.
"""

import collections
import datetime
import re
import unicodedata

import bot_core
import kb_render
import notices_render
import schedule_render
import sheets_write

# Search result caps — named so a call site can't quietly drift from what
# the model can actually afford to read in one tool result. See haystack()/
# _shortlist() below for what these bound.
KB_SEARCH_K = 40
COMPLAINTS_SEARCH_K = 60

_TOKEN_RE = re.compile(r"[\w']+", re.UNICODE)
_NIQQUD_RE = re.compile(r"[֑-ׇ]")
_GERSHAYIM_RE = re.compile(r"[\"'׳״]")
_FINAL_LETTERS = str.maketrans("ךםןףץ", "כמנפצ")

# Words too generic to carry topic signal on their own — mirrors rule_bot.py's
# STOPWORDS so the two matchers don't drift apart.
_STOPWORDS = {
    "מה", "מתי", "איך", "כמה", "איפה", "האם", "יש", "אין", "של", "על", "עם",
    "אני", "לי", "זה", "או", "גם", "רק", "כל", "אם", "את", "אתם", "שלום",
    "תודה", "בבקשה", "אפשר", "רוצה", "צריך", "תעדכן", "תשנה", "תתקן", "הכלל",
}

# Common staff slang/abbreviations -> canonical topic tokens, so "חדכ"/"חד״כ"/
# "מכון" score against חדר כושר items the same as spelling it out. Deliberately
# small — this covers the everyday shorthand staff actually type, not a full
# thesaurus (see dumb_bot/rule_bot.py's SYNONYMS for the sibling precedent).
_SYNONYMS_RAW = {
    "חדכ": {"חדר", "כושר"},
    "מכון": {"חדר", "כושר"},
    "גים": {"חדר", "כושר"},
    "כושר": {"חדר", "כושר"},
    "שחיה": {"בריכה"},
    "שחייה": {"בריכה"},
    "מסלולים": {"בריכה"},
    "מגרש": {"טניס"},
    "מגרשים": {"טניס"},
    "תלונה": {"פנייה"},
    "פניה": {"פנייה"},
}
# Keys folded through the same final-letter translation applied to every
# token at match time (e.g. "מכון" -> "מכונ") — otherwise a synonym whose
# dictionary form ends in ך/ם/ן/ף/ץ silently never matches. Mirrors the
# fold-keys-through-normalization step in dumb_bot/rule_bot.py's SYNONYMS.
_SYNONYMS = {k.translate(_FINAL_LETTERS): v for k, v in _SYNONYMS_RAW.items()}
# Prefix letters that attach to a word in Hebrew (-ה, -ו, -ב, -כ, -ל, -מ, -ש) —
# stripping one lets "בחדר"/"הכושר"/"לבריכה" score against the bare noun.
_STRIPPABLE_PREFIXES = "ובכלמשה"


# ---------- Knowledge base ----------

# Keys kb_items() itself owns on every entry — an authored item field with
# one of these names would silently overwrite bookkeeping the rest of the
# module depends on, so it's a loud RuntimeError, not a silent clash.
_KB_STRUCTURAL_KEYS = frozenset({
    "index", "topic", "section", "kind", "fingerprint",
    "_topic_idx", "_section_idx", "_item_idx",
})


def kb_items(kind=None):
    """Every KB item across the whole tree, flat, in a stable order. `kind`
    filters to the item's own `type` ("price"/"hours"/"text"/"tiered_price");
    None returns all kinds.

    Every AUTHORED field on the item is spread onto the entry verbatim,
    rather than a hand-picked subset (label/text/price/discounted/value) —
    this is the fix for a bug class that recurred three times (annual
    subscription pricing, tennis pricing, and — one layer over in
    complaints() — assignment fields all being invisible to the agent
    because the field wasn't in whatever list a call site happened to hand-
    maintain). A new item type or a new field on an existing type (e.g.
    tiered_price's base/unit_price/min_units/...) is present on every entry
    the moment it exists in kb.json, with no second list to remember to
    update. See haystack() below, which is what actually turns "present on
    the entry" into "findable by search"."""
    kb = kb_render.load_kb()
    items = []
    for t_idx, topic in enumerate(kb["topics"]):
        for s_idx, section in enumerate(topic["sections"]):
            for i_idx, item in enumerate(section["items"]):
                item_kind = item.get("type", "text")
                if kind is not None and item_kind != kind:
                    continue
                authored = {k: v for k, v in item.items() if k != "type"}
                collisions = _KB_STRUCTURAL_KEYS & set(authored)
                if collisions:
                    raise RuntimeError(
                        f"kb.json item field(s) {sorted(collisions)} collide with a "
                        "structural key kb_items() itself owns — rename the field in kb.json."
                    )
                entry = dict(authored)
                entry.update({
                    "index": len(items),
                    "topic": topic["title"],
                    "section": " ".join(section.get("headers", [])) or "כללי",
                    "kind": item_kind,
                    "fingerprint": kb_render.render_item(item),
                    "_topic_idx": t_idx,
                    "_section_idx": s_idx,
                    "_item_idx": i_idx,
                })
                items.append(entry)
    return items


def kb_sections():
    """Every (topic, section) pair with its headers, for actions that need to
    pick a destination (kb_item_add) — far cheaper than sending every item
    body just to choose where a new line goes."""
    kb = kb_render.load_kb()
    out = []
    for t_idx, topic in enumerate(kb["topics"]):
        for s_idx, section in enumerate(topic["sections"]):
            out.append({
                "index": len(out),
                "topic": topic["title"],
                "headers": section.get("headers", []),
                "_topic_idx": t_idx,
                "_section_idx": s_idx,
            })
    return out


def kb_topics():
    """Every topic, for kb_section_add — picking which topic a brand-new
    section belongs under. Cheaper than kb_sections() when there's no
    existing section to anchor to yet."""
    kb = kb_render.load_kb()
    return [{"index": i, "title": t["title"]} for i, t in enumerate(kb["topics"])]


_CURRENCY_MARKER_RE = re.compile(r'ש"ח|₪')
_TIME_RANGE_MARKER_RE = re.compile(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}")
_KIND_MARKER_RE = {"price": _CURRENCY_MARKER_RE, "hours": _TIME_RANGE_MARKER_RE}


def kb_items_with_hints(kind):
    """(typed, other) — items whose own `type` is `kind`, plus items of any
    OTHER type whose rendered text (kb_render.render_item's own output —
    the exact text the bot itself reads) matches a currency or time-range
    marker. Deterministic regex, not a prompt guess: this is what stops a
    free-text price (tennis courts, an annual subscription folded into a
    combined section) or free-text hours from silently vanishing off "what
    prices/hours exist" — the third recurrence of that bug class, and the
    first one fixed in code instead of a system-prompt paragraph."""
    typed = kb_items(kind=kind)
    marker_re = _KIND_MARKER_RE.get(kind)
    if marker_re is None:
        return typed, []
    other = []
    for it in kb_items(kind=None):
        if it["kind"] == kind:
            continue
        text = it["fingerprint"]
        text = " ".join(text) if isinstance(text, list) else text
        if marker_re.search(text):
            other.append(it)
    return typed, other


def render_kb_lines(items):
    """Derived from `fingerprint` (== kb_render.render_item(item), the same
    function that writes knowledge_base/*.txt) rather than a per-kind
    if/elif rebuilding the text by hand — the old branches KeyError'd on any
    type they didn't know about, and could silently drift from what the bot
    itself actually says. A type render_item can't handle breaks the public
    bot's KB file first, which is what makes this the strongest available
    guarantee that every kind the agent can see is a kind it renders
    correctly: "the agent understands every type" becomes downstream of
    something that can never be silently forgotten."""
    lines = []
    for it in items:
        val = kb_render.strip_item_markers(it["fingerprint"])
        if isinstance(val, list):  # tiered_price expands to one line per unit
            val = " · ".join(val)
        lines.append(f'{it["index"]} | {it["topic"]} | {it["section"]} | {val}')
    return "\n".join(lines) if lines else "(אין פריטים)"


def render_kb_section_lines(sections):
    return "\n".join(
        f'{s["index"]} | {s["topic"]} | {" / ".join(s["headers"]) or "כללי"}'
        for s in sections
    ) or "(אין סעיפים)"


def render_kb_topic_lines(topics):
    return "\n".join(f'{t["index"]} | {t["title"]}' for t in topics) or "(אין נושאים)"


def fingerprint_kb_item(item):
    return item["fingerprint"]


# ---------- Notices ----------

def notices():
    raw = notices_render.load_swept()
    return [
        {
            "index": i, "id": n["id"], "active": n["active"],
            "text": n["text"], "expires_on": n.get("expires_on"),
        }
        for i, n in enumerate(raw)
    ]


def render_notice_lines(items):
    if not items:
        return "(אין הודעות כרגע)"
    return "\n".join(
        f'{n["index"]} | {"פעיל" if n["active"] else "לא פעיל"} | {n["text"]}'
        f' | {"עד " + n["expires_on"] if n.get("expires_on") else "ללא תפוגה"}'
        for n in items
    )


# ---------- Complaints ----------

# Mirrors Complaints.jsx's own statusOf()/DISMISS_DEFAULT exactly — same
# vocabulary the UI already uses, so "closed" complaints (handled or
# dismissed) are addressable by the agent under the name a human would use.
_DISMISS_DEFAULT_NOTE = "לא פנייה אמיתית — נסגר"

STATUS_LABELS = {"open": "פתוח", "assigned": "הועבר לטיפול", "handled": "טופל", "dismissed": "נדחה"}


def _complaint_status(resolution, assigned_to):
    resolution = (resolution or "").strip()
    if resolution:
        return "dismissed" if resolution == _DISMISS_DEFAULT_NOTE else "handled"
    return "assigned" if (assigned_to or "").strip() else "open"


def complaints(open_only=True, month=None, status=None, assigned_to=None, topic=None):
    """Draws from get_all_complaints() — every month, not just the current
    tab — newest month first (get_all_complaints's own tab order), so the
    dashboard's staff search bar and the agent's own search see the same
    pool: _shortlist() below only ever hands the model its top-k local
    matches, so widening the pool costs one extra Sheets read, not extra
    model context. Each entry carries `tab` so a resolved action can write
    back to the month it actually came from, not whatever "today" resolves
    to at apply time. Includes closed complaints by default — "was Yossi's
    complaint handled?" is a real question, and every field is editable now.

    Every entry is built from sheets_write.COLUMN_KEYS rather than a
    hand-picked subset — this is the fix for a real bug (2026-08-25):
    complaint_color_rule declared fields "customer_name"/"customer_id"/
    "customer_phone" (COMPLAINT_COLOR_FIELDS), but this builder used to emit
    "name"/"phone" and never emitted customer_id at all, so those 3 of 8
    color-rule fields silently matched zero rows — the preview said "no
    matching complaints" while the browser's own rule engine (which reads
    the raw API record, where customer_name does exist) colored them fine.
    Same shape as the free-text KB bug: a field not in the record is a field
    the agent can't act on. Building from the real column list means a
    future column is present on every entry the moment it exists on the
    sheet, with no second place to remember to add it.

    month/status/assigned_to/topic are EXACT structural filters, applied
    here before any fuzzy ranking happens elsewhere — the fix for "delete
    the complaints from last month assigned to Baruch," which needs an
    addressable, complete result set, not a ranked top-k guess. open_only
    is the pre-existing coarse filter every write action still relies on
    (excludes handled/dismissed only); status is the finer 4-way filter
    matching the UI's own vocabulary, usable independently of it."""
    raw = sheets_write.get_all_complaints()
    out = []
    for c in raw:
        c_status = _complaint_status(c.get("resolution"), c.get("assigned_to"))
        if open_only and c_status in ("handled", "dismissed"):
            continue
        if month and c.get("month_key") != month:
            continue
        if status and c_status != status:
            continue
        if assigned_to and assigned_to.strip().casefold() not in (c.get("assigned_to") or "").strip().casefold():
            continue
        if topic and c.get("topic") != topic:
            continue
        entry = {k: c.get(k, "") for k in sheets_write.COLUMN_KEYS}
        details = entry.get("details", "")
        entry.update({
            "index": len(out),
            "row": c["row"],
            "tab": c["month_tab"],
            "month_key": c["month_key"],
            "details_short": details[:90],
            "status": c_status,
            "fingerprint": fingerprint_complaint(c),
        })
        out.append(entry)
    return out


def render_complaint_lines(items):
    """The complete renderer — every column, not just the 5 shown to the
    model pre-2026-08-25. The old version silently hid assigned_to/
    handled_by/resolution/customer_id/logged_by from the model even though
    they were carried on every entry, which is exactly why "who is this
    assigned to" and "delete what Baruch handled" couldn't be answered."""
    if not items:
        return "(אין פניות)"
    return "\n".join(
        f'{c["index"]} | {c["customer_name"] or "—"} | {c["customer_phone"] or "—"} | '
        f'{c["customer_id"] or "—"} | {c["topic"] or "אחר"} | {c["date_raised"] or "—"} | '
        f'{STATUS_LABELS.get(c["status"], c["status"])} | הועבר לטיפול: {c["assigned_to"] or "—"} | טופל ע"י: {c["handled_by"] or "—"} | '
        f'אופן טיפול: {c["resolution"] or "—"} | תאריך טיפול: {c["resolved_date"] or "—"} | '
        f'נרשם ע"י: {c["logged_by"] or "—"} | {c["details_short"]}'
        for c in items
    )


def fingerprint_complaint(record):
    """A short, stable signature of a complaint row's identity — re-checked at
    apply time so a proposal against a row that has since changed (or shifted
    position) is refused rather than silently applied to the wrong complaint."""
    details = record.get("details", "")
    return f'{record.get("customer_name", "")}|{details[:40]}'


# ---------- Schedule ----------

def schedule_summary():
    """Both loaded months (current calendar month + next) as flat schedule
    dicts, keyed "current"/"next" — the agent resolves a request's date to
    whichever one contains it. Each carries only its date range, weekly
    defaults, and exceptions, never the full per-day expansion (30+ lines);
    rendering all days for a month is exactly the token-budget mistake that
    broke /ask once already.

    Read-only, matching this module's contract: if a month isn't on disk
    yet, a default is computed in memory for context purposes only (never
    saved here) — it's created for real the next time anyone opens the
    hours tab (GET /api/schedule) or the app starts.

    Any OTHER month actually present in the book (a published future month
    beyond "next", or a kept-around past one) is returned too, under
    "other" keyed by its own month_key — previously invisible to the agent
    entirely just because it wasn't one of the two always-loaded slots
    above. Write actions are unaffected by this (still current/next only,
    see agent_actions._month_for_date) — this is a read-only expansion."""
    book = schedule_render.load_book()
    today = datetime.date.today()
    out = {}
    covered_keys = set()
    for label, offset in (("current", 0), ("next", 1)):
        month_num = today.month - 1 + offset
        year = today.year + month_num // 12
        month = month_num % 12 + 1
        key = f"{year:04d}-{month:02d}"
        covered_keys.add(key)
        existing = schedule_render.get_month(book, key)
        out[label] = existing or schedule_render.default_schedule_for_month(year, month)
    other = {
        key: month for key, month in sorted((book.get("months") or {}).items())
        if key not in covered_keys
    }
    if other:
        out["other"] = other
    return out


_SCHEDULE_CATEGORY_LABELS = {
    "events": "אירועים", "separate": "רחצה נפרדת",
    "separate_b": "רחצה נפרדת (שבוע ב׳)", "announcements": "הודעות",
}


def _render_entry_list(entries):
    """entries is None (not set — inherits the weekly default, nothing to
    say here), [] (an explicit negative — "אין X", overriding a default
    that otherwise would have applied), or a real list of {"label","time"?}
    dicts (schedule_render.LIST_KEYS' shape). These three states are
    genuinely different facts and were being collapsed into "line omitted"
    for both None and [] before this — an exception that explicitly
    cancels a weekly-default event (separate: []) used to be invisible to
    the agent, which could read as "the default still applies"."""
    if entries is None:
        return None
    if not entries:
        return "אין"
    return "; ".join(f'{e["label"]} {e["time"]}' if e.get("time") else e["label"] for e in entries)


def _render_one_month(title, month):
    lines = [
        f'{title} — {month["hebrew_month"]} {month["year"]} ({month["start_date"]} עד {month["end_date"]}):',
    ]
    anchor = month.get("alternation_anchor")
    if anchor:
        lines.append(f'  עוגן שבוע א׳ לרחצה נפרדת מתחלפת: {anchor} (מתחלף מדי שבוע ראשון)')
    lines.append("  ברירות מחדל שבועיות:")
    # Every LIST_KEYS/WEEKLY_ONLY_KEYS category rendered, not just pool/gym
    # — the agent used to WRITE events/separate/announcements (via
    # schedule_day_entry_set) without being able to read any of them back,
    # which is exactly backwards.
    for wd_str, hours in sorted(month.get("weekly_defaults", {}).items(), key=lambda kv: int(kv[0])):
        name = bot_core._HEBREW_WEEKDAYS.get(int(wd_str), wd_str)
        line = f'    {name}: בריכה {hours.get("pool", "—")} · חדר כושר {hours.get("gym", "—")}'
        for key in (*schedule_render.LIST_KEYS, *schedule_render.WEEKLY_ONLY_KEYS):
            rendered = _render_entry_list(hours.get(key))
            if rendered is not None:
                line += f' · {_SCHEDULE_CATEGORY_LABELS[key]}: {rendered}'
        lines.append(line)
    exceptions = month.get("exceptions", {})
    if exceptions:
        lines.append("  חריגות קיימות:")
        for date, exc in sorted(exceptions.items()):
            if exc.get("closed"):
                lines.append(f'    {date}: סגור')
                continue
            line = f'    {date}: בריכה {exc.get("pool") or "ברירת מחדל"} · חדר כושר {exc.get("gym") or "ברירת מחדל"}'
            for key in schedule_render.LIST_KEYS:
                rendered = _render_entry_list(exc.get(key))
                if rendered is not None:
                    line += f' · {_SCHEDULE_CATEGORY_LABELS[key]}: {rendered}'
            lines.append(line)
    return "\n".join(lines)


def render_schedule_lines(summary):
    if not summary or not (summary.get("current") or summary.get("next") or summary.get("other")):
        return "(אין לוח זמנים טעון)"
    parts = []
    if summary.get("current"):
        parts.append(_render_one_month("החודש הנוכחי", summary["current"]))
    if summary.get("next"):
        parts.append(_render_one_month("החודש הבא", summary["next"]))
    for key, month in (summary.get("other") or {}).items():
        parts.append(_render_one_month(f"חודש נוסף ({key})", month))
    return "\n\n".join(parts)


# ---------- Shortlisting (deterministic, no extra model call) ----------

def _normalize_tokens(text):
    """Tokenizes free Hebrew text for matching, folding away the differences
    that otherwise make an exact-spelling shortlist miss an obvious query:
    niqqud, gershayim inside abbreviations (חד"כ/חד״כ -> חדכ), final-letter
    forms, a leading grammatical prefix (בחדר -> also חדר), and a small slang
    dictionary (חדכ -> חדר+כושר). Kept in one place so kb shortlisting and
    (if ever needed) other matchers share the same normalization."""
    text = _NIQQUD_RE.sub("", text or "")
    text = _GERSHAYIM_RE.sub("", text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))

    tokens = set()
    for raw in _TOKEN_RE.findall(text):
        t = raw.translate(_FINAL_LETTERS)
        if len(t) < 2 or t in _STOPWORDS:
            continue
        tokens.add(t)
        tokens |= _SYNONYMS.get(t, set())
        if len(t) >= 4 and t[0] in _STRIPPABLE_PREFIXES:
            stripped = t[1:]
            if stripped not in _STOPWORDS:
                tokens.add(stripped)
                tokens |= _SYNONYMS.get(stripped, set())
    return tokens


# Keys never treated as searchable content — bookkeeping the module itself
# owns (positional/identity fields) or a value that duplicates another
# content field verbatim (details_short vs details). Everything else on a
# record is fair game: a new sheet column or a new KB item field becomes
# searchable the moment it exists, with nothing to remember to update here.
_NON_CONTENT_KEYS = frozenset({
    "index", "row", "tab", "month_tab", "month_key", "fingerprint",
    "kind", "type", "id", "details_short",
})


def haystack(record, extra=()):
    """Canonical searchable text for ANY context record in this module —
    every scalar content field on the record, joined into one string.
    Deliberately NOT a hand-picked field list (that was kb_item_text's and
    _run_search_complaints' old lambda's actual shape, and the root cause of
    a bug that recurred three times: annual-subscription pricing, tennis
    pricing, and complaint assignment were each invisible to search only
    because the call site's own field list didn't happen to include them).
    A field is searchable the moment it's on the record; there's no second
    place to remember to add it. `extra` is for derived strings the record
    itself doesn't carry as a field (e.g. a phone's digits-only form)."""
    parts = []
    for key, value in record.items():
        if key in _NON_CONTENT_KEYS or key.startswith("_") or value in (None, ""):
            continue
        if isinstance(value, (list, tuple)):
            parts.append(" ".join(str(v) for v in value if v))
        else:
            parts.append(str(value))
    parts.extend(str(x) for x in extra if x)
    return " ".join(parts)


def _shortlist(entries, query, k=15, boost=None):
    """Ranks `entries` by normalized-token overlap between `query` and
    haystack(entry), ties broken by original order. Deterministic and
    local — no embeddings, no extra LLM call.

    `boost`, if given, is a predicate(entry) -> bool; a matching entry's
    score gets +1 — used to prefer (never require) a kind the caller asked
    for, so a query still finds a genuinely relevant item of a *different*
    kind instead of that item being filtered out before ranking ever runs
    (kind=price used to mean "only structured price items, query ignored" —
    exactly what hid tennis's free-text pricing).

    A corpus-local stopword pass drops tokens present in over half the
    entries before scoring, so a field every row shares (e.g. every
    complaint's logged_by="קבלה") can't flatten every row to the same
    score and fall back to list order.

    Returns (shown, actionable_indices, matched_count):
    - shown: up to k entries. Entries below zero overlap are included only
      if there aren't enough scoring matches to fill k — the head of the
      original list pads the result, so a short/unmatched query still
      returns *something* as a read answer rather than an empty context.
    - actionable_indices: ONLY entries that scored > 0. Padded entries are
      visible but not actionable — a model writing to a row that merely
      happened to be near the head of an unrelated list is the "delete the
      wrong row" hazard a zero-signal query used to create (every returned
      index, padding included, used to be treated as shown-and-actionable).
    - matched_count: how many entries actually scored > 0, so a caller can
      tell "nothing really matched" from "there just aren't many rows"."""
    query_tokens = _normalize_tokens(query)

    entry_tokens = [_normalize_tokens(haystack(e)) for e in entries]
    # Below this many entries, "present in over half the corpus" isn't
    # noise, it's just the corpus (a single-entry corpus makes every one of
    # its own tokens 100% frequent, which would zero out even an exact
    # match) — skip the pass rather than let it eat real signal on a small
    # result set.
    if len(entries) >= 6:
        doc_freq = collections.Counter()
        for toks in entry_tokens:
            doc_freq.update(toks)
        threshold = len(entries) / 2
        corpus_stop = {t for t, c in doc_freq.items() if c > threshold}
    else:
        corpus_stop = set()

    scored = []
    for pos, (entry, toks) in enumerate(zip(entries, entry_tokens)):
        toks = toks - corpus_stop
        score = len(query_tokens & toks)
        if boost and boost(entry):
            score += 1
        scored.append((score, -pos, entry))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)

    matched = sum(1 for score, _, _ in scored if score > 0)
    top = [entry for score, _, entry in scored[:k] if score > 0]
    actionable = {e["index"] for e in top}
    if len(top) < min(k, len(entries)):
        seen_idx = {e["index"] for e in top}
        for entry in entries:
            if len(top) >= k:
                break
            if entry["index"] not in seen_idx:
                top.append(entry)
                seen_idx.add(entry["index"])

    return top, actionable, matched
