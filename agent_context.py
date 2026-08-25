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

import datetime
import re
import unicodedata

import bot_core
import kb_render
import notices_render
import schedule_render
import sheets_write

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

def kb_items(kind=None):
    """Every KB item across the whole tree, flat, in a stable order. `kind`
    filters to one of "price"/"hours"/"text"; None returns all kinds."""
    kb = kb_render.load_kb()
    items = []
    for t_idx, topic in enumerate(kb["topics"]):
        for s_idx, section in enumerate(topic["sections"]):
            for i_idx, item in enumerate(section["items"]):
                item_kind = item.get("type", "text")
                if kind is not None and item_kind != kind:
                    continue
                items.append({
                    "index": len(items),
                    "topic": topic["title"],
                    "section": " ".join(section.get("headers", [])) or "כללי",
                    "kind": item_kind,
                    "label": item.get("label"),
                    "text": item.get("text"),
                    "price": item.get("price"),
                    "discounted": item.get("discounted"),
                    "value": item.get("value"),
                    "fingerprint": kb_render.render_item(item),
                    "_topic_idx": t_idx,
                    "_section_idx": s_idx,
                    "_item_idx": i_idx,
                })
    return items


def kb_sections():
    """Every (topic, section) pair with its headers, for actions that need to
    pick a destination (kb_text_add) — far cheaper than sending every item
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


def render_kb_lines(items):
    lines = []
    for it in items:
        if it["kind"] == "price":
            val = f'{it["price"]} ש"ח'
            if it.get("discounted"):
                val += f' (הנחה: {it["discounted"]} ש"ח)'
        elif it["kind"] == "hours":
            val = it["value"]
        elif it["kind"] == "tiered_price":
            # Full expanded breakdown, not a one-liner — same text the bot
            # itself reads, so the agent's grounding never disagrees with it.
            val = it["fingerprint"]
        else:
            val = it["text"]
        label = f'{it["label"]}: ' if it.get("label") else ""
        lines.append(f'{it["index"]} | {it["topic"]} | {it["section"]} | {label}{val}')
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


def kb_item_text(item):
    """Text to match a free-text query against — topic + section title are
    included, not just the item's own body. Without them a query naming the
    topic ("חדר כושר", "חדכ") scores zero against an item whose own text
    never repeats the topic (e.g. a bare "גיל כניסה: 14 ומעלה"), so shortlist()
    fell back to padding from list order and returned mostly the topic-0
    (pool) items regardless of what was actually asked for."""
    return " ".join(str(v) for v in (
        item.get("topic"), item.get("section"), item.get("label"),
        item.get("text"), item.get("value"),
    ) if v)


# ---------- Notices ----------

def notices():
    raw = notices_render.load_swept()
    return [
        {
            "index": i, "id": n["id"], "active": n["active"], "priority": n["priority"],
            "text": n["text"], "expires_on": n.get("expires_on"),
        }
        for i, n in enumerate(raw)
    ]


def render_notice_lines(items):
    if not items:
        return "(אין הודעות כרגע)"
    return "\n".join(
        f'{n["index"]} | {"פעיל" if n["active"] else "לא פעיל"} | {n["priority"]} | {n["text"]}'
        f' | {"עד " + n["expires_on"] if n.get("expires_on") else "ללא תפוגה"}'
        for n in items
    )


# ---------- Complaints ----------

def complaints(open_only=True):
    """Draws from get_all_complaints() — every month, not just the current
    tab — newest month first (get_all_complaints's own tab order), so the
    dashboard's staff search bar and the agent's own search see the same
    pool: shortlist() below only ever hands the model its top-k local
    matches, so widening the pool costs one extra Sheets read, not extra
    model context. Each entry carries `tab` so a resolved action can write
    back to the month it actually came from, not whatever "today" resolves
    to at apply time. Includes closed complaints — "was Yossi's complaint
    handled?" is a real question, and every field is editable now."""
    raw = sheets_write.get_all_complaints()
    out = []
    for c in raw:
        if open_only and c.get("resolution"):
            continue
        details = c.get("details", "")
        out.append({
            "index": len(out),
            "row": c["row"],
            "tab": c["month_tab"],
            "name": c.get("customer_name", ""),
            "phone": c.get("customer_phone", ""),
            "topic": c.get("topic", ""),
            "details": details,
            "details_short": details[:90],
            "date_raised": c.get("date_raised", ""),
            "status": "טופל" if c.get("resolution") else "פתוח",
            "fingerprint": fingerprint_complaint(c),
            # Free-text fields no existing caller reads (render_complaint_lines
            # below ignores them) — added for the row-coloring actions, which
            # need real judgment over e.g. "assigned to רונית מהנהלת חשבונות"
            # (that phrase typically lives in resolution/assigned_to, not
            # name/details). Harmless to carry on every entry.
            "assigned_to": c.get("assigned_to", ""),
            "handled_by": c.get("handled_by", ""),
            "resolution": c.get("resolution", ""),
        })
    return out


def render_complaint_lines(items):
    if not items:
        return "(אין פניות פתוחות)"
    return "\n".join(
        f'{c["index"]} | {c["name"] or "—"} | {c["phone"] or "—"} | {c["topic"] or "אחר"} | '
        f'{c["date_raised"] or "—"} | {c["details_short"]}'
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
    hours tab (GET /api/schedule) or the app starts."""
    book = schedule_render.load_book()
    today = datetime.date.today()
    out = {}
    for label, offset in (("current", 0), ("next", 1)):
        month_num = today.month - 1 + offset
        year = today.year + month_num // 12
        month = month_num % 12 + 1
        key = f"{year:04d}-{month:02d}"
        existing = schedule_render.get_month(book, key)
        out[label] = existing or schedule_render.default_schedule_for_month(year, month)
    return out


def _render_one_month(title, month):
    lines = [
        f'{title} — {month["hebrew_month"]} {month["year"]} ({month["start_date"]} עד {month["end_date"]}):',
        "  ברירות מחדל שבועיות:",
    ]
    for wd_str, hours in sorted(month.get("weekly_defaults", {}).items(), key=lambda kv: int(kv[0])):
        name = bot_core._HEBREW_WEEKDAYS.get(int(wd_str), wd_str)
        lines.append(f'    {name}: בריכה {hours.get("pool", "—")} · חדר כושר {hours.get("gym", "—")}')
    exceptions = month.get("exceptions", {})
    if exceptions:
        lines.append("  חריגות קיימות:")
        for date, exc in sorted(exceptions.items()):
            if exc.get("closed"):
                lines.append(f'    {date}: סגור')
            else:
                lines.append(
                    f'    {date}: בריכה {exc.get("pool") or "ברירת מחדל"} · חדר כושר {exc.get("gym") or "ברירת מחדל"}'
                )
    return "\n".join(lines)


def render_schedule_lines(summary):
    if not summary or not (summary.get("current") or summary.get("next")):
        return "(אין לוח זמנים טעון)"
    parts = []
    if summary.get("current"):
        parts.append(_render_one_month("החודש הנוכחי", summary["current"]))
    if summary.get("next"):
        parts.append(_render_one_month("החודש הבא", summary["next"]))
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


def shortlist(entries, query, text_of, k=15):
    """Ranks `entries` by normalized-token overlap between `query` and
    text_of(entry), ties broken by original order, and returns the top `k`
    entries plus the set of their `index` values. Deterministic and local —
    no embeddings, no extra LLM call. Entries below zero overlap are dropped
    only if there are enough scoring matches to fill k; otherwise the head of
    the original list pads the result, so a short/unmatched query still
    returns *something* rather than an empty context."""
    query_tokens = _normalize_tokens(query)
    scored = []
    for pos, entry in enumerate(entries):
        entry_tokens = _normalize_tokens(text_of(entry))
        score = len(query_tokens & entry_tokens)
        scored.append((score, -pos, entry))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)

    top = [entry for score, _, entry in scored[:k] if score > 0]
    if len(top) < min(k, len(entries)):
        seen_idx = {e["index"] for e in top}
        for entry in entries:
            if len(top) >= k:
                break
            if entry["index"] not in seen_idx:
                top.append(entry)
                seen_idx.add(entry["index"])

    allowed_indices = {e["index"] for e in top}
    return top, allowed_indices
