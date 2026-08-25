"""
agent_actions.py

The AI agent's action registry — one Action per operation the staff app can
perform, self-describing enough that agent.py's two-stage prompts are
generated from it rather than hand-written per action. Adding action #N
means adding one registry entry here; it should never require touching
agent.py's prompt text.

Context convention: every Action.context is a callable(staff_message) -> ctx.
List-addressable contexts (notices, KB items/sections, complaints) return
`(entries, allowed_indices)` — `allowed_indices` is None for a full small
list (any in-range index is fine) or a set for a shortlisted subset (only
indices actually shown to the model are acceptable). Non-list contexts
(the schedule summary) just return the raw value. Each action's own
validate()/preview() know which shape their context has.

Each Action:
- context(staff_message)  -> the (small, scoped) live-data view the model
                     may reference by index. None if the action needs no
                     context (e.g. schedule_publish takes no parameters).
- context_render(ctx) -> the Hebrew text block injected into the stage-B
                     prompt.
- fields          -> flat field schema for the stage-B "fill in the params"
                     prompt. Types are limited to str/int/bool/enum — no
                     nesting, no arrays — to keep a 70B model's JSON honest.
- validate(params, ctx) -> raises AgentValidationError with a Hebrew message
                     on any model mistake (bad index, bad format, index not
                     among what was actually shown); returns a "resolved"
                     dict with server-side identity (ids/coords/fingerprints)
                     the model never gets to invent.
- preview(resolved, ctx) -> {"before", "after", "warnings", "anchor"}, ALL
                     computed from live data — never model-authored prose.
                     `anchor` is a small dict the frontend uses to find the
                     exact row/field to render the suggestion against.
- apply(resolved) -> performs the write via the existing load_*/save_*/
                     render_* functions. Re-verifies identity (fingerprint or
                     existence) itself before writing, so a proposal approved
                     against data that has since changed fails loudly instead
                     of silently overwriting something else.
- needs_rebuild   -> whether this action touches files build_model() reads
                     (knowledge_base/*.txt via KB/notices/schedule-publish).
                     Complaint actions and schedule-draft saves don't, so
                     approving them shouldn't cost a model rebuild.
- destructive     -> the frontend styles the approve control as a warning.
"""

import datetime
import os
import re
import time

import agent_context
import bot_core
import complaint_colors
import kb_render
import notices_render
import roster_parse
import roster_render
import roster_solver
import schedule_render
import sheets_write

_TIME_RANGE_RE = re.compile(r"^\d{1,2}:\d{2}-\d{1,2}:\d{2}$")
_NAME_TO_WEEKDAY = {v: k for k, v in bot_core._HEBREW_WEEKDAYS.items()}
_ENTRY_RE = re.compile(r"^(?P<label>.+?)(?:\s+(?P<time>\d{1,2}:\d{2}-\d{1,2}:\d{2}))?$")


def _parse_entries(raw, field_label):
    """Parses a schedule list field (אירועים/רחצה נפרדת/הודעות) from the
    model's flat string param into schedule_render's {"label","time"?} shape.
    "label HH:MM-HH:MM; label" -> a list; "" -> [] (an explicit, deliberate
    clear — see schedule_render's inherit-vs-override rule); None (field not
    in params at all) -> None (leave this category untouched)."""
    if raw is None:
        return None
    raw = str(raw).strip()
    if not raw:
        return []
    entries = []
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        m = _ENTRY_RE.match(part)
        label = m.group("label").strip() if m else ""
        if not label:
            raise AgentValidationError(
                f'{field_label} בפורמט לא תקין (למשל "אימוני שחייה 16:00-22:00; קייטנה 08:30-13:00").'
            )
        entry = {"label": label}
        if m.group("time"):
            entry["time"] = m.group("time")
        entries.append(entry)
    return entries


class AgentValidationError(Exception):
    """A model mistake caught during validate()/preview() — bad index, bad
    format, an index outside what was actually shown, a target that no
    longer exists. Turned into a clean Hebrew "unsupported" response by
    agent.py; never surfaces as a 502."""


class Action:
    def __init__(self, id, label, section, description, examples, context, context_render,
                 fields, validate, preview, apply, needs_rebuild=False, destructive=False, gated=True):
        self.id = id
        self.label = label
        self.section = section
        self.description = description
        self.examples = examples
        self._context = context
        self._context_render = context_render
        self.fields = fields
        self._validate = validate
        self._preview = preview
        self._apply = apply
        self.needs_rebuild = needs_rebuild
        self.destructive = destructive
        # gated=True (default): apply() only runs after a staff member
        # approves the proposal — the right default for anything that
        # touches what a member or a real customer record sees (KB,
        # notices, published schedule, the complaints Sheet). gated=False
        # is opt-in, set explicitly below on internal-draft actions
        # (schedule drafts, roster, local complaint-color display) where a
        # wrong turn costs a click to fix, not a public-facing mistake.
        # destructive=True always wins regardless of this flag — see
        # agent.py's dispatch, which gates on `gated or destructive`.
        self.gated = gated

    def build_context(self, staff_message):
        return self._context(staff_message) if self._context else None

    def render_context(self, ctx):
        return self._context_render(ctx) if self._context_render else ""

    def validate(self, params, ctx):
        return self._validate(params, ctx)

    def preview(self, resolved, ctx):
        return self._preview(resolved, ctx)

    def apply(self, resolved):
        return self._apply(resolved)


def _require_str(params, key, hint):
    value = params.get(key)
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise AgentValidationError(hint)
    return value


def _validate_iso_date(raw, hint="תאריך לא תקין (פורמט YYYY-MM-DD)."):
    try:
        return datetime.date.fromisoformat(str(raw).strip()).isoformat()
    except ValueError:
        raise AgentValidationError(hint)


def _require_index(params, key, entries, allowed, hint):
    """Resolves an index against a (entries, allowed_indices) context. When
    `allowed` is a set, the index must be a member of it (only what the model
    was actually shown) rather than merely in range — a model hallucinating
    an index it was never given is rejected, not silently retargeted."""
    idx = params.get(key)
    if not isinstance(idx, int):
        raise AgentValidationError(hint)
    if allowed is not None:
        if idx not in allowed:
            raise AgentValidationError(hint)
        item = next((e for e in entries if e["index"] == idx), None)
    else:
        item = entries[idx] if 0 <= idx < len(entries) else None
    if item is None:
        raise AgentValidationError(hint)
    return item


def _find_complaint_by_row(row, tab=None):
    """tab=None keeps every pre-existing caller's behavior (today's tab —
    only ever relevant to complaint_create's idempotency check, which is
    deliberately scoped to the current month, see below). The four mutators
    now always pass the tab a proposal was actually built against, so a
    proposal previewed in July and approved in August still resolves against
    July's row instead of silently landing on whatever row shares that
    number in August's tab."""
    for c in sheets_write.get_complaints(tab=tab):
        if c.get("row") == row:
            return c
    return None


def _names_match(given, actual):
    """Forgiving substring compare (either direction, case/whitespace
    folded) — "יוסי" must match "יוסי כהן" but not "דנה". This is the guard
    against the real hazard in this design: the router has no create action
    for complaints today (see complaint_create below), so a create-shaped
    request ("open a complaint for Yossi...") can get misrouted onto one of
    these mutators, and the params stage would then pick SOME index from the
    shortlist — silently overwriting a different customer's row. Requiring
    the model to also state the name it believes it's targeting, and
    rejecting a mismatch, catches that even though the index itself is
    technically "allowed" (it was shown to the model)."""
    def norm(s):
        return re.sub(r"\s+", " ", (s or "").strip()).casefold()
    given_n, actual_n = norm(given), norm(actual)
    if not given_n or not actual_n:
        return True
    return given_n in actual_n or actual_n in given_n


# ============================================================
# notice_create
# ============================================================

def _notice_create_validate(params, ctx):
    text = _require_str(params, "text", "לא צוין תוכן להודעה.")
    priority = params.get("priority")
    if priority not in ("high", "normal"):
        priority = "normal"
    expires_on = params.get("expires_on")
    if expires_on not in (None, ""):
        expires_on = _validate_iso_date(expires_on, "תאריך תפוגה לא תקין (פורמט YYYY-MM-DD).")
        if expires_on < datetime.date.today().isoformat():
            raise AgentValidationError("תאריך התפוגה כבר עבר — יש לציין תאריך עתידי.")
    else:
        expires_on = None
    return {"text": text, "priority": priority, "expires_on": expires_on}


def _notice_create_preview(resolved, ctx):
    entries, _ = ctx
    active = [n for n in entries if n["active"]]
    before = " · ".join(n["text"] for n in active) if active else "אין הודעה פעילה כרגע"
    warnings = []
    if resolved["expires_on"]:
        warnings.append(f'ההודעה תושבת אוטומטית אחרי {resolved["expires_on"]}.')
    return {
        "before": before,
        "after": resolved["text"],
        "warnings": warnings,
        "anchor": {"kind": "notice_new"},
    }


def _notice_create_apply(resolved):
    notices = notices_render.load_notices()
    notice = notices_render.new_notice(resolved["text"], resolved["priority"], True, resolved["expires_on"])
    notices.append(notice)
    notices_render.save_notices(notices)
    notices_render.render_special_instructions()
    return notice


# ============================================================
# notice_update_text
# ============================================================

def _notice_update_text_validate(params, ctx):
    entries, allowed = ctx
    target = _require_index(params, "notice_index", entries, allowed, "לא נמצאה הודעה מתאימה.")
    text = _require_str(params, "text", "לא צוין תוכן מעודכן.")
    return {"notice_id": target["id"], "text": text, "_before_text": target["text"]}


def _notice_update_text_preview(resolved, ctx):
    return {
        "before": resolved["_before_text"],
        "after": resolved["text"],
        "warnings": [],
        "anchor": {"kind": "notice", "id": resolved["notice_id"]},
    }


def _notice_update_text_apply(resolved):
    notices = notices_render.load_notices()
    for n in notices:
        if n["id"] == resolved["notice_id"]:
            n["text"] = resolved["text"]
            notices_render.save_notices(notices)
            notices_render.render_special_instructions()
            return n
    raise ValueError("ההודעה כבר לא קיימת — נסח את הבקשה מחדש.")


# ============================================================
# notice_set_active — covers both activate and deactivate
# ============================================================

def _notice_set_active_validate(params, ctx):
    entries, allowed = ctx
    target = _require_index(params, "notice_index", entries, allowed, "לא נמצאה הודעה מתאימה.")
    active = params.get("active")
    if not isinstance(active, bool):
        raise AgentValidationError("לא ברור אם להפעיל או להשבית את ההודעה.")
    return {"notice_id": target["id"], "active": active}


def _notice_set_active_preview(resolved, ctx):
    entries, _ = ctx
    match = next((n for n in entries if n["id"] == resolved["notice_id"]), None)
    if match is None:
        raise AgentValidationError("ההודעה כבר לא קיימת.")
    state = lambda a: "פעיל" if a else "לא פעיל"
    warnings = []
    if notices_render.reactivating_clears_stale_expiry(match, resolved["active"]):
        warnings.append("תאריך התפוגה שכבר עבר יבוטל אוטומטית — אחרת ההודעה תושבת שוב מיד עם הבדיקה הבאה.")
    return {
        "before": f'{state(match["active"])}: {match["text"]}',
        "after": f'{state(resolved["active"])}: {match["text"]}',
        "warnings": warnings,
        "anchor": {"kind": "notice", "id": resolved["notice_id"]},
    }


def _notice_set_active_apply(resolved):
    notices = notices_render.load_notices()
    for n in notices:
        if n["id"] == resolved["notice_id"]:
            n["active"] = resolved["active"]
            # A notice reactivated past its own expires_on would otherwise
            # get silently flipped back off by the next sweep — see
            # notices_render.reactivating_clears_stale_expiry.
            if notices_render.reactivating_clears_stale_expiry(n, resolved["active"]):
                n["expires_on"] = None
            notices_render.save_notices(notices)
            notices_render.render_special_instructions()
            return n
    raise ValueError("ההודעה כבר לא קיימת — נסח את הבקשה מחדש.")


# ============================================================
# notice_delete
# ============================================================

def _notice_delete_validate(params, ctx):
    entries, allowed = ctx
    target = _require_index(params, "notice_index", entries, allowed, "לא נמצאה הודעה מתאימה.")
    return {"notice_id": target["id"], "_before_text": target["text"]}


def _notice_delete_preview(resolved, ctx):
    return {
        "before": resolved["_before_text"],
        "after": "(ההודעה תימחק)",
        "warnings": [],
        "anchor": {"kind": "notice", "id": resolved["notice_id"]},
    }


def _notice_delete_apply(resolved):
    notices = notices_render.load_notices()
    remaining = [n for n in notices if n["id"] != resolved["notice_id"]]
    if len(remaining) == len(notices):
        raise ValueError("ההודעה כבר לא קיימת — נסח את הבקשה מחדש.")
    notices_render.save_notices(remaining)
    notices_render.render_special_instructions()
    return {"deleted": resolved["notice_id"]}


# ============================================================
# notice_set_expiry — sets/clears an auto-deactivation date on an
# existing notice, independent of notice_set_active's manual on/off.
# ============================================================

def _notice_set_expiry_validate(params, ctx):
    entries, allowed = ctx
    target = _require_index(params, "notice_index", entries, allowed, "לא נמצאה הודעה מתאימה.")
    raw = params.get("expires_on")
    expires_on = None
    if raw not in (None, ""):
        expires_on = _validate_iso_date(raw, "תאריך תפוגה לא תקין (פורמט YYYY-MM-DD).")
    return {"notice_id": target["id"], "expires_on": expires_on, "_before_expires": target.get("expires_on")}


def _notice_set_expiry_preview(resolved, ctx):
    entries, _ = ctx
    match = next((n for n in entries if n["id"] == resolved["notice_id"]), None)
    if match is None:
        raise AgentValidationError("ההודעה כבר לא קיימת.")
    fmt = lambda d: f"עד {d}" if d else "ללא תפוגה"
    return {
        "before": f'{match["text"]} — {fmt(resolved["_before_expires"])}',
        "after": f'{match["text"]} — {fmt(resolved["expires_on"])}',
        "warnings": [],
        "anchor": {"kind": "notice", "id": resolved["notice_id"]},
    }


def _notice_set_expiry_apply(resolved):
    notices = notices_render.load_notices()
    for n in notices:
        if n["id"] == resolved["notice_id"]:
            n["expires_on"] = resolved["expires_on"]
            notices_render.save_notices(notices)
            notices_render.render_special_instructions()
            return n
    raise ValueError("ההודעה כבר לא קיימת — נסח את הבקשה מחדש.")


# ============================================================
# kb_price_set
# ============================================================

def _peg_discount(price):
    """10% off, rounded up — the one discount rule every item in the KB
    uses today (see KnowledgeBase.jsx's identical client-side formula).
    Kept in one place so the agent path and the manual-UI path can never
    silently disagree on what "the discount" means for a given price."""
    return str(-(-int(price) * 9 // 10))  # ceil(price * 0.9) via integer math


def _kb_price_set_validate(params, ctx):
    entries, allowed = ctx
    item = _require_index(params, "item_index", entries, allowed, "לא נמצא פריט מחיר מתאים.")
    price = str(params.get("price", "")).strip()
    if not price.isdigit():
        raise AgentValidationError("המחיר חייב להיות מספר.")
    discounted = params.get("discounted")
    if discounted is not None:
        discounted = str(discounted).strip()
        if discounted and not discounted.isdigit():
            raise AgentValidationError("מחיר ההנחה חייב להיות מספר.")
    discounted = discounted or None
    # No explicit discounted value from the model, but this row already
    # tracks a discount — re-peg it to the new price rather than leaving a
    # stale 10%-off-the-old-price number sitting there (the exact bug this
    # was fixed for on the manual-edit side; the agent path had it too).
    if discounted is None and item.get("discounted") is not None:
        discounted = _peg_discount(price)
    return {
        "_topic_idx": item["_topic_idx"],
        "_section_idx": item["_section_idx"],
        "_item_idx": item["_item_idx"],
        "fingerprint": item["fingerprint"],
        "label": item["label"],
        "price": price,
        "discounted": discounted,
    }


def _strip_kb_item_markers(rendered):
    """kb_render.render_item()'s output is formatted for the bot's own
    knowledge file (a leading '* ' bullet marker, a trailing '.'), not for
    human-facing prose in a staff-facing proposal card. Stripped identically
    from both "before" and "after" — an identical transformation applied to
    both sides can never turn a real change into a false no-op or vice
    versa, so this is purely cosmetic, not a second source of truth."""
    s = rendered[2:] if rendered.startswith("* ") else rendered
    return s[:-1] if s.endswith(".") else s


def _kb_price_set_preview(resolved, ctx):
    entries, _ = ctx
    item = _find_kb_item(entries, resolved)
    if item is None:
        raise AgentValidationError("הפריט כבר לא קיים.")
    after_discounted = resolved["discounted"] or item.get("discounted")
    # Render "after" through the same function as "before" (item["fingerprint"]
    # is kb_render.render_item(item)) rather than hand-building a differently
    # formatted string — otherwise a genuine no-op (same price, same discount)
    # never string-matches "before" and agent.py's before==after guard never
    # catches it, so the model ends up proposing a change that changes nothing.
    after_item = {"type": "price", "label": item["label"], "price": resolved["price"], "discounted": after_discounted}
    return {
        "before": _strip_kb_item_markers(item["fingerprint"]),
        "after": _strip_kb_item_markers(kb_render.render_item(after_item)),
        "warnings": [],
        "anchor": _kb_anchor(resolved),
    }


def _kb_price_set_apply(resolved):
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    if kb_render.render_item(item) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    item["price"] = resolved["price"]
    if resolved["discounted"]:
        item["discounted"] = resolved["discounted"]
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return item


def _find_kb_item(entries, resolved):
    coords = (resolved["_topic_idx"], resolved["_section_idx"], resolved["_item_idx"])
    return next((e for e in entries if (e["_topic_idx"], e["_section_idx"], e["_item_idx"]) == coords), None)


def _kb_anchor(resolved):
    return {
        "kind": "kb_item",
        "topic_idx": resolved["_topic_idx"],
        "section_idx": resolved["_section_idx"],
        "item_idx": resolved["_item_idx"],
    }


# ============================================================
# kb_hours_set
# ============================================================

def _kb_hours_set_validate(params, ctx):
    entries, allowed = ctx
    item = _require_index(params, "item_index", entries, allowed, "לא נמצא פריט שעות מתאים.")
    value = _require_str(params, "value", "לא צוינו שעות.")
    if not _TIME_RANGE_RE.match(value):
        raise AgentValidationError('פורמט השעות לא תקין (למשל 06:00-18:00).')
    return {
        "_topic_idx": item["_topic_idx"],
        "_section_idx": item["_section_idx"],
        "_item_idx": item["_item_idx"],
        "fingerprint": item["fingerprint"],
        "label": item["label"],
        "value": value,
    }


def _kb_hours_set_preview(resolved, ctx):
    entries, _ = ctx
    item = _find_kb_item(entries, resolved)
    if item is None:
        raise AgentValidationError("הפריט כבר לא קיים.")
    # Same reasoning as _kb_price_set_preview: render "after" through
    # kb_render.render_item so it's byte-comparable with "before" and a
    # genuine no-op is actually caught, instead of always looking changed
    # because of a formatting mismatch (missing "* " prefix).
    after_item = {"type": "hours", "label": item["label"], "value": resolved["value"]}
    return {
        "before": _strip_kb_item_markers(item["fingerprint"]),
        "after": _strip_kb_item_markers(kb_render.render_item(after_item)),
        "warnings": [],
        "anchor": _kb_anchor(resolved),
    }


def _kb_hours_set_apply(resolved):
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    if kb_render.render_item(item) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    item["value"] = resolved["value"]
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return item


# ============================================================
# kb_text_set — "edit the rules"
# ============================================================

def _kb_text_set_validate(params, ctx):
    entries, allowed = ctx
    item = _require_index(params, "item_index", entries, allowed, "לא נמצא סעיף מתאים ברשימה שהוצגה.")
    text = _require_str(params, "text", "לא צוין תוכן לעדכון.")
    return {
        "_topic_idx": item["_topic_idx"],
        "_section_idx": item["_section_idx"],
        "_item_idx": item["_item_idx"],
        "fingerprint": item["fingerprint"],
        "text": text,
    }


def _kb_text_set_preview(resolved, ctx):
    entries, _ = ctx
    item = _find_kb_item(entries, resolved)
    before = item["fingerprint"] if item else resolved["fingerprint"]
    return {
        "before": before,
        "after": f'* {resolved["text"]}',
        "warnings": [],
        "anchor": _kb_anchor(resolved),
    }


def _kb_text_set_apply(resolved):
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    if kb_render.render_item(item) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    item["text"] = resolved["text"]
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return item


# ============================================================
# kb_text_add
# ============================================================

def _kb_text_add_validate(params, ctx):
    entries, allowed = ctx
    section = _require_index(params, "section_index", entries, allowed, "לא נמצא סעיף מתאים.")
    text = _require_str(params, "text", "לא צוין תוכן להוספה.")
    return {"_topic_idx": section["_topic_idx"], "_section_idx": section["_section_idx"], "text": text}


def _kb_text_add_preview(resolved, ctx):
    entries, _ = ctx
    section = next(
        (e for e in entries if (e["_topic_idx"], e["_section_idx"]) == (resolved["_topic_idx"], resolved["_section_idx"])),
        None,
    )
    label = f'{section["topic"]} / {" / ".join(section["headers"]) or "כללי"}' if section else "הסעיף"
    return {
        "before": f'(שורה חדשה תתווסף ל{label})',
        "after": f'* {resolved["text"]}',
        "warnings": [],
        "anchor": {"kind": "kb_item_new", "topic_idx": resolved["_topic_idx"], "section_idx": resolved["_section_idx"]},
    }


def _kb_text_add_apply(resolved):
    kb = kb_render.load_kb()
    section = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]
    new_item = {"type": "text", "text": resolved["text"]}
    section["items"].append(new_item)
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return new_item


# ============================================================
# kb_section_header_set
# ============================================================
# Replaces a section's headers wholesale with a single header string — 26 of
# 27 non-empty sections in the real KB have exactly one header line; the one
# 2-line exception (בריכה / מחירון...) is left to the manual UI, which edits
# each header line separately, since a single free-text field is what a
# natural-language request can actually describe. An empty header is
# rejected via _require_str: kb_render.render_topic() writes headers as bare
# lines, and dumb_bot/rule_bot.py's parse_sections() — the reader the
# member-facing bot actually uses — treats a blank line as nothing at all.
# A section left with no header wouldn't error; its items would silently
# get absorbed into whichever section renders above it in the .txt file.

def _kb_section_header_set_validate(params, ctx):
    entries, allowed = ctx
    section = _require_index(params, "section_index", entries, allowed, "לא נמצא סעיף מתאים.")
    header = _require_str(params, "header", "לא צוינה כותרת חדשה.")
    return {
        "_topic_idx": section["_topic_idx"],
        "_section_idx": section["_section_idx"],
        "topic_title": section["topic"],
        "before_headers": section["headers"],
        "header": header,
    }


def _kb_section_header_set_preview(resolved, ctx):
    before = " / ".join(resolved["before_headers"]) or "כללי"
    return {
        "before": f'{resolved["topic_title"]} / {before}',
        "after": f'{resolved["topic_title"]} / {resolved["header"]}',
        "warnings": [],
        "anchor": {"kind": "kb_section", "topic_idx": resolved["_topic_idx"], "section_idx": resolved["_section_idx"]},
    }


def _kb_section_header_set_apply(resolved):
    kb = kb_render.load_kb()
    section = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]
    section["headers"] = [resolved["header"]]
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return {"headers": section["headers"]}


# ============================================================
# kb_section_add
# ============================================================
# A brand-new section is always created with a header and no items — never
# staged blank to be named later, for the same reason kb_section_header_set
# rejects an empty header above: an unnamed section is invisible/broken to
# the member-facing bot the moment it has content, not an error anywhere.

def _kb_section_add_validate(params, ctx):
    entries, allowed = ctx
    topic = _require_index(params, "topic_index", entries, allowed, "לא נמצא נושא מתאים.")
    header = _require_str(params, "header", "לא צוינה כותרת לקטגוריה החדשה.")
    return {"_topic_idx": topic["index"], "topic_title": topic["title"], "header": header}


def _kb_section_add_preview(resolved, ctx):
    return {
        "before": f'(קטגוריה חדשה תתווסף תחת {resolved["topic_title"]})',
        "after": resolved["header"],
        "warnings": [],
        "anchor": {"kind": "kb_section_new", "topic_idx": resolved["_topic_idx"]},
    }


def _kb_section_add_apply(resolved):
    kb = kb_render.load_kb()
    new_section = {"headers": [resolved["header"]], "items": []}
    kb["topics"][resolved["_topic_idx"]]["sections"].append(new_section)
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return new_section


# ============================================================
# kb_section_delete — whole category, including every item in it
# ============================================================
# The manual UI's equivalent is drag-to-delete (no confirm dialog there
# either — see KnowledgeBase.jsx's delete zone), so this mirrors
# kb_item_delete's staleness guard exactly rather than adding a second
# safety net: capture the headers at propose time, re-verify at apply time,
# refuse if the KB moved since — that's the check that matters, not an
# extra click.

def _kb_section_delete_validate(params, ctx):
    entries, allowed = ctx
    section = _require_index(params, "section_index", entries, allowed, "לא נמצא סעיף מתאים למחיקה.")
    return {
        "_topic_idx": section["_topic_idx"],
        "_section_idx": section["_section_idx"],
        "topic_title": section["topic"],
        "headers": section["headers"],
    }


def _kb_section_delete_preview(resolved, ctx):
    before = " / ".join(resolved["headers"]) or "כללי"
    return {
        "before": f'{resolved["topic_title"]} / {before}',
        "after": "(הקטגוריה תימחק, כולל כל הפריטים בתוכה)",
        "warnings": [],
        "anchor": {"kind": "kb_section", "topic_idx": resolved["_topic_idx"], "section_idx": resolved["_section_idx"]},
    }


def _kb_section_delete_apply(resolved):
    kb = kb_render.load_kb()
    sections = kb["topics"][resolved["_topic_idx"]]["sections"]
    idx = resolved["_section_idx"]
    if not (0 <= idx < len(sections)) or sections[idx]["headers"] != resolved["headers"]:
        raise ValueError("הסעיף השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    removed = sections.pop(idx)
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return removed


# ============================================================
# kb_item_delete — across all kinds
# ============================================================

def _kb_item_delete_validate(params, ctx):
    entries, allowed = ctx
    item = _require_index(params, "item_index", entries, allowed, "לא נמצא פריט מתאים למחיקה.")
    return {
        "_topic_idx": item["_topic_idx"],
        "_section_idx": item["_section_idx"],
        "_item_idx": item["_item_idx"],
        "fingerprint": item["fingerprint"],
    }


def _kb_item_delete_preview(resolved, ctx):
    entries, _ = ctx
    item = _find_kb_item(entries, resolved)
    before = item["fingerprint"] if item else resolved["fingerprint"]
    return {
        "before": before,
        "after": "(הפריט יימחק)",
        "warnings": [],
        "anchor": _kb_anchor(resolved),
    }


def _kb_item_delete_apply(resolved):
    kb = kb_render.load_kb()
    items = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"]
    idx = resolved["_item_idx"]
    if not (0 <= idx < len(items)) or kb_render.render_item(items[idx]) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    removed = items.pop(idx)
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return removed


# ============================================================
# schedule_day_set
# ============================================================

import datetime  # noqa: E402


def _ctx_has_schedule(ctx):
    return bool(ctx and (ctx.get("current") or ctx.get("next")))


def _month_for_date(ctx, date_iso):
    """Resolves which of the two loaded months (ctx={"current":.., "next":..},
    see agent_context.schedule_summary) a date belongs to. Raises naming the
    months that ARE available, so the model's next answer can suggest one."""
    available = []
    for month in (ctx.get("current"), ctx.get("next")):
        if month is None:
            continue
        available.append(f'{month["hebrew_month"]} {month["year"]} ({month["start_date"]} עד {month["end_date"]})')
        if month["start_date"] <= date_iso <= month["end_date"]:
            return month
    raise AgentValidationError(
        "התאריך מחוץ לחודשים הטעונים."
        + (f' חודשים זמינים: {" / ".join(available)}.' if available else " אין לוח זמנים טעון.")
    )


def _ctx_month_by_key(ctx, month_key):
    for month in (ctx.get("current"), ctx.get("next")):
        if month and month["start_date"][:7] == month_key:
            return month
    return None


def _schedule_day_set_validate(params, ctx):
    if not _ctx_has_schedule(ctx):
        raise AgentValidationError("אין לוח זמנים טעון.")
    try:
        parsed = datetime.date.fromisoformat(str(params.get("date")))
    except (TypeError, ValueError):
        raise AgentValidationError("תאריך לא תקין (יש לציין תאריך מלא, למשל 2026-09-12).")
    month = _month_for_date(ctx, parsed.isoformat())
    closed = bool(params.get("closed", False))
    pool = params.get("pool")
    gym = params.get("gym")
    note = params.get("note")
    note = str(note).strip() or None if note else None
    if pool is not None:
        pool = str(pool).strip() or None
    if gym is not None:
        gym = str(gym).strip() or None
    if not closed:
        for label, val in (("שעות בריכה", pool), ("שעות חדר כושר", gym)):
            if val and not _TIME_RANGE_RE.match(val):
                raise AgentValidationError(f'{label} בפורמט לא תקין (למשל 06:00-22:00).')
    return {
        "date": parsed.isoformat(), "closed": closed, "pool": pool, "gym": gym, "note": note,
        "events": _parse_entries(params.get("events"), "אירועים"),
        "separate": _parse_entries(params.get("separate"), "רחצה נפרדת"),
        "announcements": _parse_entries(params.get("announcements"), "הודעות"),
        "_weekday": parsed.weekday(),
        "_month_key": month["start_date"][:7],
    }


def _build_day_set_entry(resolved):
    """The exception dict schedule_day_set would write — shared between
    preview (to compute a hypothetical 'after' state) and apply (to actually
    write it), so they can never drift apart. `note` is a convenience alias
    for a one-off announcement when the model doesn't separately fill
    `announcements` — schedule_render._resolve_day only ever reads
    `announcements`, so folding it in here (rather than persisting a bare
    `note` key) keeps preview and the post-publish KB text in agreement."""
    entry = {"closed": True} if resolved["closed"] else {}
    if not resolved["closed"]:
        if resolved["pool"]:
            entry["pool"] = resolved["pool"]
        if resolved["gym"]:
            entry["gym"] = resolved["gym"]
    announcements = resolved["announcements"]
    if announcements is None and resolved["note"]:
        announcements = [{"label": resolved["note"]}]
    for key, value in (
        ("announcements", announcements), ("separate", resolved["separate"]), ("events", resolved["events"]),
    ):
        if value is not None:
            entry[key] = value
    return entry


def _render_day_state(state):
    """Compact one-line summary of a schedule_render._resolve_day() result,
    for the agent's before/after preview (distinct from schedule_render's
    own _day_line, which renders full KB prose — this is a staff-facing
    diff, not bot-facing content, so it doesn't need to match it verbatim)."""
    if state.get("closed"):
        if state.get("announcements"):
            return "סגור — " + "; ".join(schedule_render._join_entries(state["announcements"]))
        return "סגור"
    parts = [f'בריכה {state.get("pool") or "—"}', f'חדר כושר {state.get("gym") or "—"}']
    if state.get("announcements"):
        parts.insert(0, "; ".join(schedule_render._join_entries(state["announcements"])))
    if state.get("separate"):
        parts.append("רחצה נפרדת - " + ", ".join(schedule_render._join_entries(state["separate"])))
    elif state.get("separate_explicit"):
        parts.append("אין רחצה נפרדת")
    if state.get("events"):
        parts.append("; ".join(schedule_render._join_entries(state["events"])))
    return " · ".join(parts)


def _day_before_after(resolved, ctx, new_entry):
    date = datetime.date.fromisoformat(resolved["date"])
    month = _ctx_month_by_key(ctx, resolved["_month_key"]) or {}
    weekly_defaults = month.get("weekly_defaults", {})
    exceptions = month.get("exceptions", {})
    anchor_iso = month.get("alternation_anchor")

    before_state = schedule_render._resolve_day(date, weekly_defaults, exceptions, anchor_iso)
    hypothetical = dict(exceptions)
    hypothetical[resolved["date"]] = new_entry
    after_state = schedule_render._resolve_day(date, weekly_defaults, hypothetical, anchor_iso)

    weekday_name = bot_core._HEBREW_WEEKDAYS[resolved["_weekday"]]
    day_label = f'יום {weekday_name} {resolved["date"]}'
    return f'{day_label}: {_render_day_state(before_state)}', f'{day_label}: {_render_day_state(after_state)}'


def _schedule_day_set_preview(resolved, ctx):
    before, after = _day_before_after(resolved, ctx, _build_day_set_entry(resolved))
    return {
        "before": before,
        "after": after,
        "warnings": ["הלוח נשמר כטיוטה — יש לפרסם כדי שהבוט יתעדכן"],
        "anchor": {"kind": "schedule_day", "date": resolved["date"]},
    }


def _schedule_day_set_apply(resolved):
    schedule = schedule_render.load_schedule(month_key=resolved["_month_key"])
    if schedule is None:
        raise ValueError("הלוח כבר לא קיים — נסח את הבקשה מחדש.")
    exceptions = schedule.setdefault("exceptions", {})
    entry = _build_day_set_entry(resolved)
    exceptions[resolved["date"]] = entry
    schedule_render.save_schedule(schedule)
    return entry


# ============================================================
# schedule_day_reset
# ============================================================

def _schedule_day_reset_validate(params, ctx):
    if not _ctx_has_schedule(ctx):
        raise AgentValidationError("אין לוח זמנים טעון.")
    try:
        parsed = datetime.date.fromisoformat(str(params.get("date")))
    except (TypeError, ValueError):
        raise AgentValidationError("תאריך לא תקין.")
    month = _month_for_date(ctx, parsed.isoformat())
    if parsed.isoformat() not in month.get("exceptions", {}):
        raise AgentValidationError("אין חריגה קיימת בתאריך הזה לאיפוס.")
    return {"date": parsed.isoformat(), "_weekday": parsed.weekday(), "_month_key": month["start_date"][:7]}


def _schedule_day_reset_preview(resolved, ctx):
    date = datetime.date.fromisoformat(resolved["date"])
    month = _ctx_month_by_key(ctx, resolved["_month_key"]) or {}
    weekly_defaults = month.get("weekly_defaults", {})
    exceptions = month.get("exceptions", {})
    anchor_iso = month.get("alternation_anchor")

    before_state = schedule_render._resolve_day(date, weekly_defaults, exceptions, anchor_iso)
    after_state = schedule_render._resolve_day(date, weekly_defaults, {k: v for k, v in exceptions.items() if k != resolved["date"]}, anchor_iso)

    weekday_name = bot_core._HEBREW_WEEKDAYS[resolved["_weekday"]]
    day_label = f'יום {weekday_name} {resolved["date"]}'
    return {
        "before": f'{day_label}: {_render_day_state(before_state)}',
        "after": f'{day_label}: ברירת מחדל — {_render_day_state(after_state)}',
        "warnings": ["הלוח נשמר כטיוטה — יש לפרסם כדי שהבוט יתעדכן"],
        "anchor": {"kind": "schedule_day", "date": resolved["date"]},
    }


def _schedule_day_reset_apply(resolved):
    schedule = schedule_render.load_schedule(month_key=resolved["_month_key"])
    if schedule is None:
        raise ValueError("הלוח כבר לא קיים.")
    exceptions = schedule.get("exceptions", {})
    if resolved["date"] not in exceptions:
        raise ValueError("החריגה כבר לא קיימת — נסח את הבקשה מחדש.")
    del exceptions[resolved["date"]]
    schedule_render.save_schedule(schedule)
    return {"date": resolved["date"]}


# ============================================================
# schedule_weekly_default_set
# ============================================================

def _schedule_weekly_default_set_validate(params, ctx):
    # Scoped to the current month only — a weekly default is the recurring
    # pattern, and changing it a month ahead of time (before staff have even
    # started using that month) is a rarer, more deliberate action than a
    # specific date/event on next month's table. Do that from the dashboard
    # directly on the month in question if it's ever needed.
    if not ctx.get("current"):
        raise AgentValidationError("אין לוח זמנים טעון לחודש הנוכחי.")
    name = params.get("weekday_name")
    if name not in _NAME_TO_WEEKDAY:
        raise AgentValidationError("שם היום לא זוהה. יש לציין יום בעברית (ראשון עד שבת).")
    weekday = _NAME_TO_WEEKDAY[name]
    pool = params.get("pool")
    gym = params.get("gym")
    if pool is not None:
        pool = str(pool).strip() or None
    if gym is not None:
        gym = str(gym).strip() or None
    for label, val in (("שעות בריכה", pool), ("שעות חדר כושר", gym)):
        if val and not _TIME_RANGE_RE.match(val):
            raise AgentValidationError(f'{label} בפורמט לא תקין (למשל 06:00-22:00).')
    events = _parse_entries(params.get("events"), "אירועים")
    separate = _parse_entries(params.get("separate"), "רחצה נפרדת")
    announcements = _parse_entries(params.get("announcements"), "הודעות")
    if pool is None and gym is None and events is None and separate is None and announcements is None:
        raise AgentValidationError("לא צוינו שעות או קטגוריות לעדכון.")
    return {
        "weekday": weekday, "weekday_name": name, "pool": pool, "gym": gym,
        "events": events, "separate": separate, "announcements": announcements,
        "_month_key": ctx["current"]["start_date"][:7],
    }


def _schedule_weekly_default_set_preview(resolved, ctx):
    default = ctx["current"]["weekly_defaults"].get(str(resolved["weekday"]), {})
    after_default = dict(default)
    if resolved["pool"]:
        after_default["pool"] = resolved["pool"]
    if resolved["gym"]:
        after_default["gym"] = resolved["gym"]
    for key in ("events", "separate", "announcements"):
        if resolved[key] is not None:
            after_default[key] = resolved[key]

    before = _render_day_state({**default, "closed": False, **{f"{k}_explicit": bool(default.get(k)) for k in ("events", "separate", "announcements")}})
    after = _render_day_state({**after_default, "closed": False, **{f"{k}_explicit": bool(after_default.get(k)) for k in ("events", "separate", "announcements")}})
    return {
        "before": f'{resolved["weekday_name"]}: {before}',
        "after": f'{resolved["weekday_name"]}: {after}',
        "warnings": ["הלוח נשמר כטיוטה — יש לפרסם כדי שהבוט יתעדכן"],
        "anchor": {"kind": "weekly_default", "weekday": resolved["weekday"]},
    }


def _schedule_weekly_default_set_apply(resolved):
    schedule = schedule_render.load_schedule(month_key=resolved["_month_key"])
    if schedule is None:
        raise ValueError("הלוח כבר לא קיים.")
    defaults = schedule.setdefault("weekly_defaults", {})
    key = str(resolved["weekday"])
    entry = dict(defaults.get(key, {}))
    if resolved["pool"]:
        entry["pool"] = resolved["pool"]
    if resolved["gym"]:
        entry["gym"] = resolved["gym"]
    for field in ("events", "separate", "announcements"):
        if resolved[field] is not None:
            entry[field] = resolved[field]
    defaults[key] = entry
    schedule_render.save_schedule(schedule)
    return entry


# ============================================================
# schedule_day_entry_set — narrow single-category editor. Separate from
# schedule_day_set because a focused 3-field action (date/category/entries)
# is far more likely for a router LLM to fill correctly for a request like
# "תוסיף אירובי מים ביום שני 7:30-8:15" than the 8-field day_set action.
# ============================================================

_CATEGORY_TO_KEY = {"אירועים": "events", "רחצה נפרדת": "separate", "הודעות": "announcements"}


def _schedule_day_entry_set_validate(params, ctx):
    if not _ctx_has_schedule(ctx):
        raise AgentValidationError("אין לוח זמנים טעון.")
    try:
        parsed = datetime.date.fromisoformat(str(params.get("date")))
    except (TypeError, ValueError):
        raise AgentValidationError("תאריך לא תקין (יש לציין תאריך מלא, למשל 2026-09-12).")
    month = _month_for_date(ctx, parsed.isoformat())
    category = params.get("category")
    if category not in _CATEGORY_TO_KEY:
        raise AgentValidationError("קטגוריה לא זוהתה. יש לבחור אירועים / רחצה נפרדת / הודעות.")
    entries = _parse_entries(params.get("entries"), category) or []
    return {
        "date": parsed.isoformat(), "category": category, "key": _CATEGORY_TO_KEY[category],
        "entries": entries, "_weekday": parsed.weekday(), "_month_key": month["start_date"][:7],
    }


def _schedule_day_entry_set_preview(resolved, ctx):
    date = datetime.date.fromisoformat(resolved["date"])
    month = _ctx_month_by_key(ctx, resolved["_month_key"]) or {}
    weekly_defaults = month.get("weekly_defaults", {})
    exceptions = month.get("exceptions", {})
    anchor_iso = month.get("alternation_anchor")

    before_state = schedule_render._resolve_day(date, weekly_defaults, exceptions, anchor_iso)
    existing_entry = dict(exceptions.get(resolved["date"], {}))
    existing_entry[resolved["key"]] = resolved["entries"]
    hypothetical = dict(exceptions)
    hypothetical[resolved["date"]] = existing_entry
    after_state = schedule_render._resolve_day(date, weekly_defaults, hypothetical, anchor_iso)

    def render_category(state):
        entries = state.get(resolved["key"]) or []
        return "; ".join(schedule_render._join_entries(entries)) if entries else "אין"

    weekday_name = bot_core._HEBREW_WEEKDAYS[resolved["_weekday"]]
    day_label = f'יום {weekday_name} {resolved["date"]} — {resolved["category"]}'
    return {
        "before": f'{day_label}: {render_category(before_state)}',
        "after": f'{day_label}: {render_category(after_state)}',
        "warnings": ["הלוח נשמר כטיוטה — יש לפרסם כדי שהבוט יתעדכן"],
        "anchor": {"kind": "schedule_day", "date": resolved["date"]},
    }


def _schedule_day_entry_set_apply(resolved):
    schedule = schedule_render.load_schedule(month_key=resolved["_month_key"])
    if schedule is None:
        raise ValueError("הלוח כבר לא קיים — נסח את הבקשה מחדש.")
    exceptions = schedule.setdefault("exceptions", {})
    entry = dict(exceptions.get(resolved["date"], {}))
    if entry.get("closed"):
        raise ValueError("היום הזה מוגדר כסגור — יש לאפס את החריגה קודם.")
    entry[resolved["key"]] = resolved["entries"]
    exceptions[resolved["date"]] = entry
    schedule_render.save_schedule(schedule)
    return entry


# ============================================================
# schedule_publish
# ============================================================

def _schedule_publish_validate(params, ctx):
    # Scoped to the current calendar month, same reasoning as
    # schedule_weekly_default_set — "פרסם את הלוח" from a plain-text request
    # means the month in front of everyone right now. Publishing next month
    # early is a deliberate act done from its own tab in the dashboard.
    if not ctx.get("current"):
        raise AgentValidationError("אין לוח זמנים טעון לפרסום.")
    return {"_month_key": ctx["current"]["start_date"][:7]}


def _schedule_publish_preview(resolved, ctx):
    month = ctx["current"]
    return {
        "before": "הלוח הנוכחי אצל הבוט (לפני הפרסום)",
        "after": f'לוח {month["hebrew_month"]} {month["year"]} יפורסם ויעדכן את הבוט מיידית',
        "warnings": [],
        "anchor": {"kind": "schedule_publish"},
    }


def _schedule_publish_apply(resolved):
    try:
        path = schedule_render.publish_month(resolved["_month_key"])
    except ValueError:
        raise ValueError("אין לוח זמנים לפרסום.")
    return {"path": os.path.basename(path)}


# ============================================================
# complaint_assign / complaint_resolve / complaint_dismiss / complaint_edit_details
# ============================================================

def _complaint_assign_validate(params, ctx):
    entries, allowed = ctx
    c = _require_index(params, "complaint_index", entries, allowed, "לא נמצאה פנייה מתאימה.")
    given_name = _require_str(params, "customer_name", "לא צוין שם הלקוח לאימות הפנייה.")
    if not _names_match(given_name, c["name"]):
        raise AgentValidationError("שם הלקוח שצוין לא תואם את הפנייה שזוהתה — נסח את הבקשה מחדש.")
    assigned_to = params.get("assigned_to")
    assigned_to = str(assigned_to).strip() if assigned_to else "קבלה"
    return {"row": c["row"], "tab": c["tab"], "fingerprint": c["fingerprint"], "assigned_to": assigned_to, "_name": c["name"] or "—", "_details": c["details_short"]}


def _complaint_assign_preview(resolved, ctx):
    return {
        "before": f'{resolved["_name"]}: {resolved["_details"]} — פתוח',
        "after": f'{resolved["_name"]}: {resolved["_details"]} — הועבר לטיפול {resolved["assigned_to"]}',
        "warnings": [],
        "anchor": {"kind": "complaint", "row": resolved["row"], "month_tab": resolved["tab"]},
    }


def _complaint_assign_apply(resolved):
    current = _find_complaint_by_row(resolved["row"], tab=resolved["tab"])
    if current is None or agent_context.fingerprint_complaint(current) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    sheets_write.update_complaint(resolved["row"], tab=resolved["tab"], assigned_to=resolved["assigned_to"])
    return {"row": resolved["row"], "assigned_to": resolved["assigned_to"]}


def _complaint_resolve_validate(params, ctx):
    entries, allowed = ctx
    c = _require_index(params, "complaint_index", entries, allowed, "לא נמצאה פנייה מתאימה.")
    given_name = _require_str(params, "customer_name", "לא צוין שם הלקוח לאימות הפנייה.")
    if not _names_match(given_name, c["name"]):
        raise AgentValidationError("שם הלקוח שצוין לא תואם את הפנייה שזוהתה — נסח את הבקשה מחדש.")
    note = params.get("resolution_note")
    note = str(note).strip() if note else "טופל"
    return {"row": c["row"], "tab": c["tab"], "fingerprint": c["fingerprint"], "note": note, "_name": c["name"] or "—", "_details": c["details_short"]}


def _complaint_resolve_preview(resolved, ctx):
    return {
        "before": f'{resolved["_name"]}: {resolved["_details"]} — פתוח',
        "after": f'{resolved["_name"]}: {resolved["_details"]} — טופל ({resolved["note"]})',
        "warnings": [],
        "anchor": {"kind": "complaint", "row": resolved["row"], "month_tab": resolved["tab"]},
    }


def _complaint_resolve_apply(resolved):
    current = _find_complaint_by_row(resolved["row"], tab=resolved["tab"])
    if current is None or agent_context.fingerprint_complaint(current) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    sheets_write.update_complaint(resolved["row"], tab=resolved["tab"], resolution=resolved["note"], resolved_date=time.strftime("%d/%m"))
    return {"row": resolved["row"], "resolution": resolved["note"]}


def _complaint_dismiss_validate(params, ctx):
    entries, allowed = ctx
    c = _require_index(params, "complaint_index", entries, allowed, "לא נמצאה פנייה מתאימה.")
    given_name = _require_str(params, "customer_name", "לא צוין שם הלקוח לאימות הפנייה.")
    if not _names_match(given_name, c["name"]):
        raise AgentValidationError("שם הלקוח שצוין לא תואם את הפנייה שזוהתה — נסח את הבקשה מחדש.")
    reason = params.get("reason")
    reason = str(reason).strip() if reason else "לא פנייה אמיתית — נסגר"
    return {"row": c["row"], "tab": c["tab"], "fingerprint": c["fingerprint"], "reason": reason, "_name": c["name"] or "—", "_details": c["details_short"]}


def _complaint_dismiss_preview(resolved, ctx):
    return {
        "before": f'{resolved["_name"]}: {resolved["_details"]} — פתוח',
        "after": f'{resolved["_name"]}: {resolved["_details"]} — נסגר ({resolved["reason"]})',
        "warnings": [],
        "anchor": {"kind": "complaint", "row": resolved["row"], "month_tab": resolved["tab"]},
    }


def _complaint_dismiss_apply(resolved):
    current = _find_complaint_by_row(resolved["row"], tab=resolved["tab"])
    if current is None or agent_context.fingerprint_complaint(current) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    sheets_write.update_complaint(resolved["row"], tab=resolved["tab"], resolution=resolved["reason"], resolved_date=time.strftime("%d/%m"))
    return {"row": resolved["row"], "resolution": resolved["reason"]}


def _complaint_edit_details_validate(params, ctx):
    entries, allowed = ctx
    c = _require_index(params, "complaint_index", entries, allowed, "לא נמצאה פנייה מתאימה.")
    given_name = _require_str(params, "customer_name", "לא צוין שם הלקוח לאימות הפנייה.")
    if not _names_match(given_name, c["name"]):
        raise AgentValidationError("שם הלקוח שצוין לא תואם את הפנייה שזוהתה — נסח את הבקשה מחדש.")
    details = _require_str(params, "details", "לא צוין תוכן מעודכן לפנייה.")
    return {"row": c["row"], "tab": c["tab"], "fingerprint": c["fingerprint"], "details": details, "_name": c["name"] or "—", "_before_details": c["details_short"]}


def _complaint_edit_details_preview(resolved, ctx):
    return {
        "before": f'{resolved["_name"]}: {resolved["_before_details"]}',
        "after": f'{resolved["_name"]}: {resolved["details"]}',
        "warnings": [],
        "anchor": {"kind": "complaint", "row": resolved["row"], "month_tab": resolved["tab"]},
    }


def _complaint_edit_details_apply(resolved):
    current = _find_complaint_by_row(resolved["row"], tab=resolved["tab"])
    if current is None or agent_context.fingerprint_complaint(current) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    sheets_write.update_complaint(resolved["row"], tab=resolved["tab"], details=resolved["details"])
    return {"row": resolved["row"], "details": resolved["details"]}


# ============================================================
# complaint_create — the router has no destination for a "log a new
# complaint" request today (only actions over EXISTING open complaints), so
# that intent gets forced onto one of the mutators above and can silently
# overwrite a different customer's row. context=None and no index field
# means this action structurally cannot address (and so cannot overwrite)
# an existing row — it is the actual fix for that hazard, not just an
# addition alongside it.
# ============================================================

def _complaint_create_validate(params, ctx):
    name = _require_str(params, "customer_name", "לא צוין שם הלקוח.")
    phone = _require_str(params, "customer_phone", "לא צוין מספר טלפון.")
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) < 9:
        raise AgentValidationError("מספר הטלפון לא תקין.")
    details = _require_str(params, "details", "לא צוין תוכן הפנייה.")
    customer_id = params.get("customer_id")
    customer_id = str(customer_id).strip() if customer_id else ""
    topic = params.get("topic")
    topic = topic if topic in sheets_write.TOPICS else "אחר"
    return {
        "customer_name": name,
        "customer_phone": sheets_write._format_phone(phone),
        "customer_id": customer_id,
        "details": details,
        "topic": topic,
        "fingerprint": agent_context.fingerprint_complaint({"customer_name": name, "details": details}),
    }


def _complaint_create_preview(resolved, ctx):
    return {
        "before": "(אין פנייה כזו — תיווצר שורה חדשה בגיליון)",
        "after": f'{resolved["customer_name"]} · {resolved["customer_phone"]} · {resolved["topic"]} · {resolved["details"]}',
        "warnings": [],
        "anchor": {"kind": "complaint_new"},
    }


def _complaint_create_apply(resolved):
    # Idempotency: log_complaint() has no row to fingerprint (it doesn't
    # exist yet), so guard against a replayed approve by checking whether a
    # matching row already exists instead.
    for c in sheets_write.get_complaints():
        if agent_context.fingerprint_complaint(c) == resolved["fingerprint"]:
            raise ValueError("פנייה זהה כבר קיימת ברשימה — ייתכן שכבר נרשמה.")
    ok, detail = sheets_write.log_complaint(
        category=resolved["topic"], summary=resolved["details"], raw_input=resolved["details"], bot_reply="",
        customer_name=resolved["customer_name"], customer_id=resolved["customer_id"],
        customer_phone=resolved["customer_phone"], log_category=resolved["topic"], logged_by="קבלה",
    )
    if not ok:
        # Never report success on a local-fallback write — surface it as a
        # failure so staff know to check complaints_fallback.jsonl / retry,
        # rather than trusting a row that isn't actually in the Sheet yet.
        raise ValueError(f"הפנייה לא נשמרה בגיליון בפועל ({detail}) — יש לבדוק ולנסות שוב.")
    return {"customer_name": resolved["customer_name"], "logged": True}


# ============================================================
# complaint_color_rows / complaint_color_rule / complaint_color_clear
#
# App-side row coloring (08-16, see complaint_colors.py — colors never touch
# the Sheet). Two ways to color, matching how the request actually shapes up:
#
# - complaint_color_rows: a small, specific, hand-picked set the model has to
#   actually read and judge ("the pool complaint and the one about the
#   shower") — gets a real context of every complaint in the CURRENT month,
#   full fields including resolution/assigned_to/handled_by (not the
#   relevance-shortlisted top-15 the single-row mutators above use — that
#   shortlist ranks by name/details text, which is useless for "everyone
#   passed to רונית" since that phrase lives in resolution, not the name).
#   Scoped to one month specifically so this context never risks the
#   token-budget mistake documented in agent.py's own docstring.
#
# - complaint_color_rule: anything expressible as "field CONTAINS/EQUALS
#   value" ("everyone assigned to הנהלת חשבונות", "the pool complaints") —
#   the model never needs to see any rows at all here. It proposes a
#   condition; Python matches it against live data for the preview/apply,
#   the same "model never authors, code computes" split as every other
#   action in this file. This is what actually scales to "all visible
#   months" or "forever" without ever growing the prompt.
#
# complaint_color_clear undoes either kind by the same two paths.
# ============================================================

_COLOR_LABELS = {
    "orange": "כתום", "yellow": "צהוב", "green": "ירוק", "blue": "כחול",
    "red": "אדום", "purple": "סגול", "pink": "ורוד", "gray": "אפור",
}

# Free-text fields worth conditioning/judging on. Deliberately excludes
# date_raised/resolved_date (not useful for grouping) and row/tab/key
# (structural, not content).
COMPLAINT_COLOR_FIELDS = (
    "customer_name", "customer_id", "customer_phone", "topic",
    "details", "resolution", "assigned_to", "handled_by",
)

_SCOPE_LABEL = {
    "current_month": "בחודש הנוכחי",
    "all_visible": "בכל החודשים המוצגים",
    "forever": "כברירת מחדל קבועה מעכשיו",
}


def _color_norm(s):
    """Same folding convention as _names_match's norm() — kept separate
    since this one also needs to match complaint_colors.py's own semantics
    (conditions saved here are later re-evaluated client-side in
    Complaints.jsx's conditionMatches, which normalizes identically)."""
    return re.sub(r"\s+", " ", (s or "").strip()).casefold()


def _condition_matches(complaint, field, op, value):
    field_val = _color_norm(complaint.get(field, ""))
    if op == "not_empty":
        return bool(field_val)
    val = _color_norm(value)
    return field_val == val if op == "equals" else val in field_val


def _ctx_complaints_current_month_full(msg):
    """Every complaint in the current month, open or closed, full fields —
    not the shortlisted top-15 (see module docstring above). Re-indexed
    0..N-1 over just this subset so the indices shown to the model are
    contiguous, not sparse leftovers from the unfiltered list."""
    all_c = agent_context.complaints(open_only=False)
    current_tab = sheets_write.current_tab()
    entries = [c for c in all_c if c["tab"] == current_tab]
    for i, c in enumerate(entries):
        c["index"] = i
    return entries, {c["index"] for c in entries}


def _render_complaints_color_ctx(ctx):
    entries, _ = ctx
    if not entries:
        return "(אין פניות בחודש הנוכחי)"
    return "\n".join(
        f'{c["index"]} | {c["name"] or "—"} | {c["phone"] or "—"} | {c["topic"] or "אחר"} | {c["status"]} | '
        f'הועבר לטיפול: {c["assigned_to"] or "—"} | טופל ע"י: {c["handled_by"] or "—"} | '
        f'אופן טיפול: {c["resolution"] or "—"} | {c["details_short"]}'
        for c in entries
    )


def _parse_index_list(params, hint):
    raw = _require_str(params, "indices", hint)
    try:
        idxs = [int(x.strip()) for x in raw.split(",") if x.strip() != ""]
    except ValueError:
        raise AgentValidationError("רשימת האינדקסים לא תקינה — יש לציין מספרים מופרדים בפסיק.")
    if not idxs:
        raise AgentValidationError(hint)
    return idxs


def _pick_by_index(idxs, entries, allowed):
    picked = []
    for idx in idxs:
        if idx not in allowed:
            raise AgentValidationError("אחד מהאינדקסים שצוינו לא קיים ברשימה שהוצגה.")
        item = next((e for e in entries if e["index"] == idx), None)
        if item is None:
            raise AgentValidationError("אחד מהאינדקסים שצוינו לא קיים ברשימה שהוצגה.")
        picked.append(item)
    return picked


def _complaint_color_rows_validate(params, ctx):
    entries, allowed = ctx
    idxs = _parse_index_list(params, "לא צוינו פניות לצביעה.")
    picked = _pick_by_index(idxs, entries, allowed)
    color = params.get("color")
    if color not in complaint_colors.COLORS:
        raise AgentValidationError(f'צבע לא מוכר: "{color}".')
    return {"picked": picked, "color": color}


def _complaint_color_rows_preview(resolved, ctx):
    names = ", ".join(c["name"] or "—" for c in resolved["picked"])
    n = len(resolved["picked"])
    return {
        "before": f'{n} פניות ללא צביעה חדשה',
        "after": f'{n} פניות יסומנו בצבע {_COLOR_LABELS[resolved["color"]]}: {names}',
        "warnings": [],
        "anchor": {"kind": "complaint_color_rows"},
    }


def _complaint_color_rows_apply(resolved):
    data = complaint_colors.load()
    for c in resolved["picked"]:
        complaint_colors.set_manual(data, c["tab"], c["row"], resolved["color"])
    complaint_colors.save(data)
    return {"count": len(resolved["picked"]), "color": resolved["color"]}


def _matching_complaints(conditions, scope):
    """scope="forever" is handled by the caller (a rule doesn't snapshot a
    match set, it's re-evaluated live client-side) — this only ever
    computes an actual row set for current_month/all_visible, which is what
    apply() persists as one-off manual colors."""
    all_c = agent_context.complaints(open_only=False)
    if scope == "current_month":
        current_tab = sheets_write.current_tab()
        all_c = [c for c in all_c if c["tab"] == current_tab]
    return [c for c in all_c if all(_condition_matches(c, cond["field"], cond["op"], cond["value"]) for cond in conditions)]


def _build_color_conditions(params):
    field = _require_str(params, "field", "לא צוין שדה להתאמה.")
    if field not in COMPLAINT_COLOR_FIELDS:
        raise AgentValidationError(f'שדה לא מוכר: "{field}". אפשר: {", ".join(COMPLAINT_COLOR_FIELDS)}.')
    op = params.get("op")
    if op not in complaint_colors.OPS:
        raise AgentValidationError(f'סוג התאמה לא מוכר: "{op}".')
    value = params.get("value")
    if op != "not_empty" and not (isinstance(value, str) and value.strip()):
        raise AgentValidationError("לא צוין ערך להתאמה.")
    conditions = [{"field": field, "op": op, "value": (value or "").strip()}]

    field2 = params.get("field2")
    if field2:
        if field2 not in COMPLAINT_COLOR_FIELDS:
            raise AgentValidationError(f'שדה לא מוכר: "{field2}".')
        op2 = params.get("op2")
        if op2 not in complaint_colors.OPS:
            raise AgentValidationError(f'סוג התאמה לא מוכר: "{op2}".')
        value2 = params.get("value2")
        if op2 != "not_empty" and not (isinstance(value2, str) and value2.strip()):
            raise AgentValidationError("לא צוין ערך להתאמה עבור התנאי השני.")
        conditions.append({"field": field2, "op": op2, "value": (value2 or "").strip()})
    return conditions


def _complaint_color_rule_validate(params, ctx):
    conditions = _build_color_conditions(params)
    color = params.get("color")
    if color not in complaint_colors.COLORS:
        raise AgentValidationError(f'צבע לא מוכר: "{color}".')
    label = _require_str(params, "label", "לא צוין שם קצר לכלל (לתצוגה).")
    scope = params.get("scope")
    if scope not in _SCOPE_LABEL:
        raise AgentValidationError(
            "לא ברור ההיקף — לחודש הנוכחי בלבד, לכל החודשים המוצגים, או כברירת מחדל קבועה מעכשיו? יש לשאול לפני שממשיכים."
        )
    matches = _matching_complaints(conditions, "all_visible" if scope == "forever" else scope)
    return {"conditions": conditions, "color": color, "label": label, "scope": scope, "matches": matches}


def _complaint_color_rule_preview(resolved, ctx):
    n = len(resolved["matches"])
    sample = ", ".join((c["name"] or "—") for c in resolved["matches"][:5])
    more = f" ועוד {n - 5}" if n > 5 else ""
    cond_label = " וגם ".join(
        (f'{c["field"]} לא ריק' if c["op"] == "not_empty" else f'{c["field"]} {c["op"]} "{c["value"]}"')
        for c in resolved["conditions"]
    )
    warnings = []
    if n == 0:
        warnings.append(
            "לא נמצאו פניות תואמות כרגע — הכלל עדיין יישמר ויחול על פניות עתידיות." if resolved["scope"] == "forever"
            else "לא נמצאו פניות תואמות כרגע."
        )
    return {
        "before": "אין צביעה",
        "after": (
            f'{n} פניות יסומנו בצבע {_COLOR_LABELS[resolved["color"]]} ({cond_label}), {_SCOPE_LABEL[resolved["scope"]]}'
            + (f' — לדוגמה: {sample}{more}' if n else '')
        ),
        "warnings": warnings,
        "anchor": {"kind": "complaint_color_rule"},
    }


def _complaint_color_rule_apply(resolved):
    data = complaint_colors.load()
    if resolved["scope"] == "forever":
        rule = complaint_colors.new_rule(resolved["color"], resolved["label"], resolved["conditions"])
        data["rules"].append(rule)
    else:
        # Re-checked fresh against live data rather than trusting the
        # validate-time snapshot, in case complaints changed between
        # propose and approve — same staleness instinct as every mutator
        # above, just re-deriving a set instead of re-fingerprinting a row.
        for c in _matching_complaints(resolved["conditions"], resolved["scope"]):
            complaint_colors.set_manual(data, c["tab"], c["row"], resolved["color"])
    complaint_colors.save(data)
    return {"scope": resolved["scope"], "count": len(resolved["matches"])}


def _ctx_complaint_color_clear(msg):
    entries, allowed = _ctx_complaints_current_month_full(msg)
    return {"entries": entries, "allowed": allowed, "rules": complaint_colors.load()["rules"]}


def _render_complaint_color_clear_ctx(ctx):
    rows_block = _render_complaints_color_ctx((ctx["entries"], ctx["allowed"]))
    if ctx["rules"]:
        rules_block = "\n".join(f'"{r["label"]}" — צבע {_COLOR_LABELS[r["color"]]}' for r in ctx["rules"])
    else:
        rules_block = "(אין כללי צביעה פעילים)"
    return f"פניות החודש הנוכחי (לצביעה ידנית):\n{rows_block}\n\nכללי צביעה פעילים (לביטול):\n{rules_block}"


def _complaint_color_clear_validate(params, ctx):
    target = params.get("target")
    if target == "rows":
        idxs = _parse_index_list(params, "לא צוינו פניות להסרת צבע.")
        picked = _pick_by_index(idxs, ctx["entries"], ctx["allowed"])
        return {"target": "rows", "picked": picked}
    if target == "rule":
        label = _require_str(params, "rule_label", "לא צוין שם הכלל לביטול.")
        rule = next((r for r in ctx["rules"] if _names_match(label, r["label"])), None)
        if rule is None:
            raise AgentValidationError("לא נמצא כלל תואם לביטול ברשימת הכללים הפעילים.")
        return {"target": "rule", "rule": rule}
    raise AgentValidationError("לא צוין האם להסיר צבע מפניות ספציפיות או לבטל כלל.")


def _complaint_color_clear_preview(resolved, ctx):
    if resolved["target"] == "rows":
        names = ", ".join(c["name"] or "—" for c in resolved["picked"])
        n = len(resolved["picked"])
        return {
            "before": f"{n} פניות צבועות",
            "after": f"הצבע יוסר מ-{n} פניות: {names}",
            "warnings": [],
            "anchor": {"kind": "complaint_color_clear"},
        }
    rule = resolved["rule"]
    return {
        "before": f'כלל פעיל: "{rule["label"]}" (צבע {_COLOR_LABELS[rule["color"]]})',
        "after": f'הכלל "{rule["label"]}" יבוטל',
        "warnings": [],
        "anchor": {"kind": "complaint_color_clear"},
    }


def _complaint_color_clear_apply(resolved):
    data = complaint_colors.load()
    if resolved["target"] == "rows":
        for c in resolved["picked"]:
            complaint_colors.clear_manual(data, c["tab"], c["row"])
        complaint_colors.save(data)
        return {"cleared_rows": len(resolved["picked"])}
    data["rules"] = [r for r in data["rules"] if r["id"] != resolved["rule"]["id"]]
    complaint_colors.save(data)
    return {"cleared_rule": resolved["rule"]["label"]}


# ============================================================
# roster_* — the shift roster (משמרות קבלה), a management tool with no
# member-facing surface: needs_rebuild is always False here, these never
# touch the bot's knowledge base. Same "model never authors, code
# computes" split as everything else in this file — the model only ever
# supplies a worker name / date / cell value, the actual write is a plain
# dict assignment agent_actions performs itself.
# ============================================================

def _resolve_worker(roster, worker_name):
    matches = [w for w in roster["workers"] if _names_match(worker_name, w["name"])]
    if len(matches) != 1:
        raise AgentValidationError(f'לא ניתן לזהות בוודאות עובד/ת בשם "{worker_name}" — נסח/י עם השם המדויק.')
    return matches[0]


def _parse_roster_date(date_str):
    try:
        return datetime.date.fromisoformat(str(date_str))
    except (TypeError, ValueError):
        raise AgentValidationError("תאריך לא תקין (יש לציין תאריך מלא, למשל 2026-08-05).")


def _reject_if_past(date):
    """Shared by every single-cell roster write (set/clear/swap) — mirrors
    the dashboard grid's own past-day lock (Shifts.jsx), so the chat agent
    can't edit a day the UI itself already treats as frozen history."""
    if date.isoformat() < datetime.date.today().isoformat():
        raise AgentValidationError("אי אפשר לערוך משמרת ביום שכבר עבר — רק מהיום והלאה.")


def _cell_from_value(roster, value):
    value = (value or "").strip()
    if not value:
        raise AgentValidationError("יש לציין משמרת (מזהה) או שעה/תיאור חופשי.")
    slot_ids = {s["id"] for s in roster["shift_slots"]}
    return {"slot": value} if value in slot_ids else {"custom": value}


def _cell_text(cell, roster):
    return roster_render.resolve_cell_text(cell, roster_render.slots_by_id(roster)) or "—"


# ---- roster_cell_set ----

def _roster_cell_set_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    worker = _resolve_worker(roster, _require_str(params, "worker_name", "יש לציין שם עובד/ת."))
    date = _parse_roster_date(params.get("date"))
    _reject_if_past(date)
    cell = _cell_from_value(roster, params.get("value"))
    return {"worker_id": worker["id"], "worker_name": worker["name"], "date": date.isoformat(), "cell": cell}


def _roster_cell_set_preview(resolved, ctx):
    roster = ctx
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(resolved["date"])).isoformat()
    week = roster_render.get_week(roster, sunday)
    before_cell = week["assignments"].get(resolved["worker_id"], {}).get(resolved["date"])
    label = f'{resolved["worker_name"]} — {resolved["date"]}'
    return {
        "before": f'{label}: {_cell_text(before_cell, roster)}',
        "after": f'{label}: {_cell_text(resolved["cell"], roster)}',
        "warnings": [],
        "anchor": {"kind": "roster_cell", "worker_id": resolved["worker_id"], "date": resolved["date"]},
    }


def _roster_cell_set_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(resolved["date"])).isoformat()
    week = roster_render.get_week(roster, sunday)
    days = dict(week["assignments"].get(resolved["worker_id"], {}))
    days[resolved["date"]] = resolved["cell"]
    week = dict(week)
    week["assignments"] = {**week["assignments"], resolved["worker_id"]: days}
    roster = roster_render.set_week(roster, sunday, week)
    roster_render.save_roster(roster)
    return {"worker_id": resolved["worker_id"], "date": resolved["date"], "cell": resolved["cell"]}


# ---- roster_cell_clear ----

def _roster_cell_clear_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    worker = _resolve_worker(roster, _require_str(params, "worker_name", "יש לציין שם עובד/ת."))
    date = _parse_roster_date(params.get("date"))
    _reject_if_past(date)
    return {"worker_id": worker["id"], "worker_name": worker["name"], "date": date.isoformat()}


def _roster_cell_clear_preview(resolved, ctx):
    roster = ctx
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(resolved["date"])).isoformat()
    week = roster_render.get_week(roster, sunday)
    before_cell = week["assignments"].get(resolved["worker_id"], {}).get(resolved["date"])
    label = f'{resolved["worker_name"]} — {resolved["date"]}'
    return {
        "before": f'{label}: {_cell_text(before_cell, roster)}',
        "after": f'{label}: —',
        "warnings": [],
        "anchor": {"kind": "roster_cell", "worker_id": resolved["worker_id"], "date": resolved["date"]},
    }


def _roster_cell_clear_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(resolved["date"])).isoformat()
    week = roster_render.get_week(roster, sunday)
    days = dict(week["assignments"].get(resolved["worker_id"], {}))
    days.pop(resolved["date"], None)
    week = dict(week)
    week["assignments"] = {**week["assignments"], resolved["worker_id"]: days}
    roster = roster_render.set_week(roster, sunday, week)
    roster_render.save_roster(roster)
    return {"worker_id": resolved["worker_id"], "date": resolved["date"], "cleared": True}


# ---- roster_generate_week ----
# Bulk-fills a whole week's open shifts through the same code path the
# dashboard's "שיבוץ אוטומטי" button uses (roster_parse.parse_week ->
# roster_solver.solve_week — see those modules' docstrings), instead of the
# model hand-calling roster_cell_set once per open slot. That manual path is
# both slow (one LLM round-trip per cell) and unreliable for full-grid
# coverage — roster_solver.py's own docstring explains why a budget LLM
# can't be trusted to hold a whole grid's constraints, which is exactly the
# "forgot a lot of shifts" failure this replaces. Standing agent/UI-parity
# rule (sport-center-bot.md, set 2026-08-16): the dashboard already had this
# button; the agent didn't have the matching tool until now.

def _roster_generate_week_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    date = _parse_roster_date(params.get("date"))
    sunday_iso = roster_render.sunday_of(date).isoformat()
    week = roster_render.get_week(roster, sunday_iso)

    try:
        parsed = roster_parse.parse_week(roster, sunday_iso, week)
    except ValueError as e:
        raise AgentValidationError(str(e))

    if parsed["status"] == "questions":
        compiled = " · ".join(
            f'{q.get("worker_name") or q.get("worker_id", "")}: {q.get("question", "")}'
            for q in parsed["questions"]
        )
        raise AgentValidationError(
            "לפני שיבוץ אוטומטי יש להבהיר כמה הערות מעורפלות — "
            f"{compiled}. אפשר לעדכן את ההערות (roster_worker_note_set) ואז לבקש את השיבוץ שוב."
        )

    result = roster_solver.solve_week(
        roster, sunday_iso, constraints=parsed["constraints_solver"], locked=week["assignments"],
        book=schedule_render.load_book(),
    )
    return {"sunday_iso": sunday_iso, "result": result}


def _roster_generate_week_preview(resolved, ctx):
    roster = ctx
    sunday_iso = resolved["sunday_iso"]
    result = resolved["result"]
    week = roster_render.get_week(roster, sunday_iso)

    before_text = roster_render.render_week_text(roster, sunday_iso)
    next_week = dict(week, assignments=result["assignments"], solver_notes=result["solver_notes"])
    after_roster = roster_render.set_week(roster, sunday_iso, next_week)
    after_text = roster_render.render_week_text(after_roster, sunday_iso)

    warnings = [
        f'לא נמצא כיסוי ל-{u["weekday"]} {u["slot"]} — נדרשו {u["required"]}, שובצו {u["filled"]}.'
        for u in result["unfilled"]
    ] + [
        f'שיבוץ קיים סותר זמינות: {c["worker_id"]} ב-{c["date"]} ({c["slot"]}).'
        for c in result["conflicts"]
    ] + result["solver_notes"]

    return {
        "before": before_text, "after": after_text, "warnings": warnings,
        "anchor": {"kind": "roster_week", "sunday_iso": sunday_iso},
    }


def _roster_generate_week_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    sunday_iso = resolved["sunday_iso"]
    result = resolved["result"]
    week = roster_render.get_week(roster, sunday_iso)
    next_week = dict(week, assignments=result["assignments"], solver_notes=result["solver_notes"])
    roster = roster_render.set_week(roster, sunday_iso, next_week)
    roster_render.save_roster(roster)
    return {"sunday_iso": sunday_iso, "unfilled": result["unfilled"]}


# ---- roster_swap ----

def _roster_swap_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    worker_a = _resolve_worker(roster, _require_str(params, "worker_a_name", "יש לציין שם עובד/ת ראשון/ה."))
    worker_b = _resolve_worker(roster, _require_str(params, "worker_b_name", "יש לציין שם עובד/ת שני/ה."))
    if worker_a["id"] == worker_b["id"]:
        raise AgentValidationError("לא ניתן להחליף עובד/ת עם עצמו/ה.")
    date = _parse_roster_date(params.get("date"))
    _reject_if_past(date)
    return {
        "date": date.isoformat(),
        "worker_a_id": worker_a["id"], "worker_a_name": worker_a["name"],
        "worker_b_id": worker_b["id"], "worker_b_name": worker_b["name"],
    }


def _roster_swap_preview(resolved, ctx):
    roster = ctx
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(resolved["date"])).isoformat()
    week = roster_render.get_week(roster, sunday)
    cell_a = week["assignments"].get(resolved["worker_a_id"], {}).get(resolved["date"])
    cell_b = week["assignments"].get(resolved["worker_b_id"], {}).get(resolved["date"])
    before = f'{resolved["date"]} — {resolved["worker_a_name"]}: {_cell_text(cell_a, roster)} · {resolved["worker_b_name"]}: {_cell_text(cell_b, roster)}'
    after = f'{resolved["date"]} — {resolved["worker_a_name"]}: {_cell_text(cell_b, roster)} · {resolved["worker_b_name"]}: {_cell_text(cell_a, roster)}'
    return {
        "before": before,
        "after": after,
        "warnings": [],
        "anchor": {"kind": "roster_cell", "worker_id": resolved["worker_a_id"], "date": resolved["date"]},
    }


def _roster_swap_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(resolved["date"])).isoformat()
    week = roster_render.get_week(roster, sunday)
    date = resolved["date"]
    days_a = dict(week["assignments"].get(resolved["worker_a_id"], {}))
    days_b = dict(week["assignments"].get(resolved["worker_b_id"], {}))
    cell_a, cell_b = days_a.get(date), days_b.get(date)

    def _set_or_clear(days, value):
        if value is None:
            days.pop(date, None)
        else:
            days[date] = value

    _set_or_clear(days_a, cell_b)
    _set_or_clear(days_b, cell_a)
    week = dict(week)
    week["assignments"] = {**week["assignments"], resolved["worker_a_id"]: days_a, resolved["worker_b_id"]: days_b}
    roster = roster_render.set_week(roster, sunday, week)
    roster_render.save_roster(roster)
    return {"date": date, "worker_a_id": resolved["worker_a_id"], "worker_b_id": resolved["worker_b_id"]}


# ---- roster_worker_note_set ----
# Sets a worker's GENERAL (permanent) notes — the weekly note has a direct
# input in the UI already, so the agent's value-add here is the standing
# preference (e.g. "לא יכול לפני 16:00"), not the one-off weekly line.

def _roster_worker_note_set_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    worker = _resolve_worker(roster, _require_str(params, "worker_name", "יש לציין שם עובד/ת."))
    notes = params.get("notes")
    notes = notes.strip() if isinstance(notes, str) else ""
    return {"worker_id": worker["id"], "worker_name": worker["name"], "notes": notes}


def _roster_worker_note_set_preview(resolved, ctx):
    roster = ctx
    worker = next(w for w in roster["workers"] if w["id"] == resolved["worker_id"])
    return {
        "before": f'{resolved["worker_name"]} — הערות קבועות: {worker.get("general_notes") or "—"}',
        "after": f'{resolved["worker_name"]} — הערות קבועות: {resolved["notes"] or "—"}',
        "warnings": [],
        "anchor": {"kind": "roster_worker", "worker_id": resolved["worker_id"]},
    }


def _roster_worker_note_set_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    roster = dict(roster)
    roster["workers"] = [
        {**w, "general_notes": resolved["notes"]} if w["id"] == resolved["worker_id"] else w
        for w in roster["workers"]
    ]
    roster_render.save_roster(roster)
    return {"worker_id": resolved["worker_id"], "notes": resolved["notes"]}


# ---- roster_rule_add / roster_rule_set / roster_rule_delete ----
# Roster-WIDE policy, not tied to any one worker — the standing rules the
# manager holds in her head when building a week (e.g. "don't schedule דנה
# and מאיה together"), kept as a LIST of individual rules rather than one
# free-text blob — mirrors how KB items work (kb_item_new/kb_text_set/
# kb_item_delete), so the manual UI can add/edit/delete one rule at a time.
# Distinct from roster_worker_note_set above, which is one worker's own
# preferences — a message naming two workers by a shared rule belongs here.

def _roster_rule_add_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    return {"text": _require_str(params, "text", "יש לציין את תוכן הכלל.")}


_ROSTER_RULE_STOPWORDS = {
    "לא", "את", "של", "עם", "יחד", "גם", "כל", "יום", "ימים", "תמיד", "לעולם",
    "באותו", "ביום", "לפני", "אחרי", "צריך", "צריכה", "מישהו", "מישהי",
    "עובד", "עובדת", "עובדים", "ניסיון", "שעות", "בוקר", "צהריים", "ערב",
    "לילה", "שישי", "שבת", "ראשון", "שני", "שלישי", "רביעי", "חמישי",
    "שבוע", "סוף", "סופש", "לשבץ", "לעבוד", "מנוחה", "חופש", "החלפה",
    "להחליף", "ביחד", "אחד", "אחת", "שתי", "הנחיה", "כלל", "מדיניות",
    "מנהל", "מנהלת", "כאשר", "אם", "או", "אבל", "רק", "כבר", "לעולם",
    "בשום", "אופן", "פנים", "אין", "יש", "תוסיף", "הוסף", "להוסיף",
}


def _unmatched_worker_name_warnings(text, ctx):
    roster = ctx if isinstance(ctx, dict) else None
    if not roster:
        return []
    known = {(w.get("name") or "").strip() for w in roster.get("workers", [])}
    known.discard("")
    tokens = re.findall(r"[א-ת]{2,}", text)
    unknown = []
    for tok in tokens:
        # "ומאיה" (conjunction ו + מאיה) etc. — strip one leading prefix
        # letter before giving up on a match.
        stripped = tok[1:] if len(tok) > 2 and tok[0] in "והלבכמש" else None
        if (
            tok in known or stripped in known
            or tok in _ROSTER_RULE_STOPWORDS or stripped in _ROSTER_RULE_STOPWORDS
            or tok in unknown
        ):
            continue
        unknown.append(tok)
    if not unknown:
        return []
    names = "', '".join(unknown)
    return [f"השם/המילה '{names}' לא נמצא/ו ברשימת העובדים הפעילים — ייתכן וזו טעות כתיב."]


def _roster_rule_add_preview(resolved, ctx):
    return {
        "before": "(אין)",
        "after": resolved["text"],
        "warnings": _unmatched_worker_name_warnings(resolved["text"], ctx),
        "anchor": {"kind": "roster_rule_new"},
    }


def _roster_rule_add_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    roster = dict(roster)
    roster["general_instructions"] = [*(roster.get("general_instructions") or []), resolved["text"]]
    roster_render.save_roster(roster)
    return {"text": resolved["text"]}


def _roster_rule_set_validate(params, ctx):
    entries, allowed = ctx
    item = _require_index(params, "rule_index", entries, allowed, "לא נמצא כלל מתאים.")
    text = _require_str(params, "text", "יש לציין את הטקסט המעודכן.")
    return {"index": item["index"], "before_text": item["text"], "text": text}


def _roster_rule_set_preview(resolved, ctx):
    return {
        "before": resolved["before_text"],
        "after": resolved["text"],
        "warnings": [],
        "anchor": {"kind": "roster_rule", "rule_index": resolved["index"]},
    }


def _roster_rule_set_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    rules = list(roster.get("general_instructions") or [])
    idx = resolved["index"]
    if not (0 <= idx < len(rules)) or rules[idx] != resolved["before_text"]:
        raise ValueError("הכלל השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    roster = dict(roster)
    rules[idx] = resolved["text"]
    roster["general_instructions"] = rules
    roster_render.save_roster(roster)
    return {"index": idx, "text": resolved["text"]}


def _roster_rule_delete_validate(params, ctx):
    entries, allowed = ctx
    item = _require_index(params, "rule_index", entries, allowed, "לא נמצא כלל מתאים למחיקה.")
    return {"index": item["index"], "text": item["text"]}


def _roster_rule_delete_preview(resolved, ctx):
    return {
        "before": resolved["text"],
        "after": "(הכלל יימחק)",
        "warnings": [],
        "anchor": {"kind": "roster_rule", "rule_index": resolved["index"]},
    }


def _roster_rule_delete_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    rules = list(roster.get("general_instructions") or [])
    idx = resolved["index"]
    if not (0 <= idx < len(rules)) or rules[idx] != resolved["text"]:
        raise ValueError("הכלל השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    roster = dict(roster)
    del rules[idx]
    roster["general_instructions"] = rules
    roster_render.save_roster(roster)
    return {"index": idx}


def _ctx_roster(msg):
    return roster_render.load_roster()


def _ctx_roster_rules(msg):
    roster = roster_render.load_roster()
    rules = roster.get("general_instructions") or [] if roster else []
    return [{"index": i, "text": r} for i, r in enumerate(rules)], None


def _render_roster_ctx(roster):
    if roster is None:
        return "אין טבלת משמרות טעונה."
    lines = []
    rules = roster.get("general_instructions") or []
    if rules:
        lines.append("הנחיות כלליות קיימות לשיבוץ: " + " · ".join(rules))
    lines.append("עובדי קבלה פעילים:")
    for w in roster["workers"]:
        if not w.get("active", True):
            continue
        suffix = f' (הערות קבועות: {w["general_notes"]})' if w.get("general_notes") else ""
        lines.append(f'- {w["name"]}{suffix}')
    lines.append("משמרות אפשריות: " + ", ".join(f'{s["label"]} ({s["time"]})' for s in roster["shift_slots"]))
    lines.append(
        "מזהי משמרת לפרמטר value בקריאות לכלים בלבד — אסור להזכיר אותם בשיחה עם הצוות, "
        "רק את השם בעברית: " + ", ".join(f'{s["label"]}={s["id"]}' for s in roster["shift_slots"])
    )
    return "\n".join(lines)


def _render_roster_rules_ctx(ctx):
    entries, _ = ctx
    if not entries:
        return "(אין הנחיות כלליות כרגע)"
    return "\n".join(f'{e["index"]} | {e["text"]}' for e in entries)


# ============================================================
# Context helpers (shape: (entries, allowed_indices) or raw value)
# ============================================================

def _ctx_notices(msg):
    return agent_context.notices(), None


def _ctx_kb_price(msg):
    return agent_context.kb_items(kind="price"), None


def _ctx_kb_hours(msg):
    return agent_context.kb_items(kind="hours"), None


def _ctx_kb_text_shortlisted(msg):
    return agent_context.shortlist(
        agent_context.kb_items(kind="text"), msg, text_of=agent_context.kb_item_text, k=20
    )


def _ctx_kb_sections(msg):
    return agent_context.kb_sections(), None


def _ctx_kb_topics(msg):
    return agent_context.kb_topics(), None


def _ctx_kb_any_shortlisted(msg):
    return agent_context.shortlist(
        agent_context.kb_items(kind=None), msg, text_of=agent_context.kb_item_text, k=20
    )


def _ctx_schedule(msg):
    return agent_context.schedule_summary()


def _ctx_complaints_shortlisted(msg):
    return agent_context.shortlist(
        agent_context.complaints(open_only=True), msg,
        text_of=lambda c: f'{c["name"]} {c["details"]}', k=15,
    )


def _render_notices_ctx(ctx):
    entries, _ = ctx
    return agent_context.render_notice_lines(entries)


def _render_kb_ctx(ctx):
    entries, _ = ctx
    return agent_context.render_kb_lines(entries)


def _render_kb_sections_ctx(ctx):
    entries, _ = ctx
    return agent_context.render_kb_section_lines(entries)


def _render_kb_topics_ctx(ctx):
    entries, _ = ctx
    return agent_context.render_kb_topic_lines(entries)


def _render_schedule_ctx(ctx):
    return agent_context.render_schedule_lines(ctx)


def _render_complaints_ctx(ctx):
    entries, _ = ctx
    return agent_context.render_complaint_lines(entries)


# ============================================================
# Registry
# ============================================================

ACTIONS = {
    "notice_create": Action(
        id="notice_create", label="הודעות מיוחדות", section="special",
        description="לפרסם הודעה זמנית/חריגה חדשה (סגירת מתקן, אירוע, הנחיית חירום)",
        examples=["תכתוב הודעה שהבריכה סגורה מחר לתחזוקה"],
        context=_ctx_notices, context_render=_render_notices_ctx,
        fields=[
            ("text", "str", True, "תוכן ההודעה בעברית, משפט ברור ומלא — תאריך מוחלט בפועל (למשל \"ביום חמישי, 21.08\"), לעולם לא \"מחר\"/\"היום\""),
            ("priority", "enum(high|normal)", False, "high לדחוף/דחוף, אחרת normal"),
            ("expires_on", "str", False, "תאריך תפוגה בפורמט YYYY-MM-DD — ההודעה תושבת אוטומטית אחריו. חובה כשההודעה מתייחסת לתאריך/תקופה מוגבלים"),
        ],
        validate=_notice_create_validate, preview=_notice_create_preview, apply=_notice_create_apply,
        needs_rebuild=True, destructive=False,
    ),
    "notice_update_text": Action(
        id="notice_update_text", label="הודעות מיוחדות", section="special",
        description="לעדכן את הנוסח של הודעה קיימת",
        examples=["תעדכן את ההודעה על הבריכה שהיא סגורה עד יום ראשון"],
        context=_ctx_notices, context_render=_render_notices_ctx,
        fields=[
            ("notice_index", "int", True, "אינדקס ההודעה מהרשימה"),
            ("text", "str", True, "הנוסח המעודכן, משפט ברור ומלא"),
        ],
        validate=_notice_update_text_validate, preview=_notice_update_text_preview, apply=_notice_update_text_apply,
        needs_rebuild=True, destructive=False,
    ),
    "notice_set_active": Action(
        id="notice_set_active", label="הודעות מיוחדות", section="special",
        description="להפעיל או להשבית הודעה קיימת (בלי למחוק אותה)",
        examples=["תבטל את ההודעה על מגרשי הטניס", "תפעיל שוב את ההודעה על הבריכה"],
        context=_ctx_notices, context_render=_render_notices_ctx,
        fields=[
            ("notice_index", "int", True, "אינדקס ההודעה מהרשימה"),
            ("active", "bool", True, "true להפעיל, false להשבית"),
        ],
        validate=_notice_set_active_validate, preview=_notice_set_active_preview, apply=_notice_set_active_apply,
        needs_rebuild=True, destructive=False,
    ),
    "notice_delete": Action(
        id="notice_delete", label="הודעות מיוחדות", section="special",
        description="למחוק הודעה קיימת לצמיתות",
        examples=["תמחק את ההודעה על מצב חירום"],
        context=_ctx_notices, context_render=_render_notices_ctx,
        fields=[("notice_index", "int", True, "אינדקס ההודעה מהרשימה")],
        validate=_notice_delete_validate, preview=_notice_delete_preview, apply=_notice_delete_apply,
        needs_rebuild=True, destructive=True,
    ),
    "notice_set_expiry": Action(
        id="notice_set_expiry", label="הודעות מיוחדות", section="special",
        description="לקבוע או לבטל תאריך תפוגה להודעה קיימת — ההודעה תושבת אוטומטית אחרי התאריך, בלי למחוק אותה",
        examples=["תשבית את ההודעה על הבריכה אחרי יום חמישי הקרוב", "תבטל את תאריך התפוגה של ההודעה על מגרשי הטניס"],
        context=_ctx_notices, context_render=_render_notices_ctx,
        fields=[
            ("notice_index", "int", True, "אינדקס ההודעה מהרשימה"),
            ("expires_on", "str", False, "תאריך תפוגה בפורמט YYYY-MM-DD, או ריק/לא צוין כדי לבטל תפוגה קיימת"),
        ],
        validate=_notice_set_expiry_validate, preview=_notice_set_expiry_preview, apply=_notice_set_expiry_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_price_set": Action(
        id="kb_price_set", label="מאגר ידע", section="kb",
        description="לעדכן מחיר (רגיל ו/או מוזל) של פריט קיים במאגר הידע",
        examples=["תעדכן את מחיר הכניסה החד פעמית לבריכה ל-45 שקל", "תשנה את מחיר המנוי החודשי במכון ל-165"],
        context=_ctx_kb_price, context_render=_render_kb_ctx,
        fields=[
            ("item_index", "int", True, "אינדקס הפריט מהרשימה"),
            ("price", "str", True, "המחיר החדש, ספרות בלבד"),
            ("discounted", "str", False, "מחיר מוזל חדש, ספרות בלבד, או לא לציין כדי להשאיר ללא שינוי"),
        ],
        validate=_kb_price_set_validate, preview=_kb_price_set_preview, apply=_kb_price_set_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_hours_set": Action(
        id="kb_hours_set", label="מאגר ידע", section="kb",
        description="לעדכן שעות פעילות קבועות (למשל שעות חדר כושר ביום שישי)",
        examples=["שעות חדר הכושר בשישי יהיו 6:00-16:00", "שעות החדכ בשישי יהיו 6:00-16:00"],
        context=_ctx_kb_hours, context_render=_render_kb_ctx,
        fields=[
            ("item_index", "int", True, "אינדקס פריט השעות מהרשימה"),
            ("value", "str", True, "השעות החדשות, בפורמט HH:MM-HH:MM"),
        ],
        validate=_kb_hours_set_validate, preview=_kb_hours_set_preview, apply=_kb_hours_set_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_text_set": Action(
        id="kb_text_set", label="מאגר ידע", section="kb",
        description="לתקן/לעדכן כלל או משפט קיים במאגר הידע (מדיניות, נהלים וכד')",
        examples=["תתקן את הכלל על גיל מינימלי בחדר כושר ל-16", "תעדכן בחדכ שהכניסה מגיל 14"],
        context=_ctx_kb_text_shortlisted, context_render=_render_kb_ctx,
        fields=[
            ("item_index", "int", True, "אינדקס השורה מהרשימה"),
            ("text", "str", True, "הנוסח המעודכן"),
        ],
        validate=_kb_text_set_validate, preview=_kb_text_set_preview, apply=_kb_text_set_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_text_add": Action(
        id="kb_text_add", label="מאגר ידע", section="kb",
        description="להוסיף שורה/כלל חדש לסעיף קיים במאגר הידע",
        examples=["תוסיף לכללי הבריכה שחובה כובע ים"],
        context=_ctx_kb_sections, context_render=_render_kb_sections_ctx,
        fields=[
            ("section_index", "int", True, "אינדקס הסעיף מהרשימה"),
            ("text", "str", True, "השורה החדשה"),
        ],
        validate=_kb_text_add_validate, preview=_kb_text_add_preview, apply=_kb_text_add_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_section_header_set": Action(
        id="kb_section_header_set", label="מאגר ידע", section="kb",
        description="לשנות את הכותרת של סעיף קיים במאגר הידע",
        examples=["תשנה את הכותרת של סעיף המחירון ל'מחירון 2026'", "תעדכן את כותרת נהלי הבריכה"],
        context=_ctx_kb_sections, context_render=_render_kb_sections_ctx,
        fields=[
            ("section_index", "int", True, "אינדקס הסעיף מהרשימה"),
            ("header", "str", True, "הכותרת החדשה, מלאה"),
        ],
        validate=_kb_section_header_set_validate, preview=_kb_section_header_set_preview,
        apply=_kb_section_header_set_apply, needs_rebuild=True, destructive=False,
    ),
    "kb_section_add": Action(
        id="kb_section_add", label="מאגר ידע", section="kb",
        description="להוסיף קטגוריה (סעיף) חדשה וריקה תחת נושא קיים במאגר הידע",
        examples=["תוסיף קטגוריה חדשה בבריכה בשם 'חוגי שחייה'", "תפתח סעיף חדש בחדר כושר לציוד אישי"],
        context=_ctx_kb_topics, context_render=_render_kb_topics_ctx,
        fields=[
            ("topic_index", "int", True, "אינדקס הנושא מהרשימה"),
            ("header", "str", True, "הכותרת של הקטגוריה החדשה"),
        ],
        validate=_kb_section_add_validate, preview=_kb_section_add_preview,
        apply=_kb_section_add_apply, needs_rebuild=True, destructive=False,
    ),
    "kb_section_delete": Action(
        id="kb_section_delete", label="מאגר ידע", section="kb",
        description="למחוק קטגוריה (סעיף) שלמה במאגר הידע, כולל כל הפריטים בתוכה",
        examples=["תמחק את הקטגוריה של חוגי שחייה", "תוריד את הסעיף על ציוד אישי בחדר כושר"],
        context=_ctx_kb_sections, context_render=_render_kb_sections_ctx,
        fields=[("section_index", "int", True, "אינדקס הסעיף למחיקה מהרשימה")],
        validate=_kb_section_delete_validate, preview=_kb_section_delete_preview,
        apply=_kb_section_delete_apply, needs_rebuild=True, destructive=True,
    ),
    "kb_item_delete": Action(
        id="kb_item_delete", label="מאגר ידע", section="kb",
        description="למחוק פריט קיים (מחיר, שעות, או שורת מדיניות) ממאגר הידע",
        examples=["תמחק את הסעיף על הנחת חייל בחדר כושר", "תוריד את ההנחה לחיילים במכון"],
        context=_ctx_kb_any_shortlisted, context_render=_render_kb_ctx,
        fields=[("item_index", "int", True, "אינדקס הפריט מהרשימה")],
        validate=_kb_item_delete_validate, preview=_kb_item_delete_preview, apply=_kb_item_delete_apply,
        needs_rebuild=True, destructive=True,
    ),
    "schedule_day_set": Action(
        id="schedule_day_set", label="טבלת שעות חודשית", section="hours",
        description="לקבוע חריגה/סגירה ליום ספציפי בלוח הזמנים הטעון (נשמר כטיוטה)",
        examples=["המרכז סגור ב-12 בספטמבר, ראש השנה", "ב-6.9 בבריכה תהיה רחצה נפרדת לנשים 13:00-15:00"],
        context=_ctx_schedule, context_render=_render_schedule_ctx,
        fields=[
            ("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD"),
            ("closed", "bool", False, "true אם המרכז סגור לגמרי באותו יום"),
            ("pool", "str", False, "שעות בריכה, פורמט HH:MM-HH:MM, אם רלוונטי"),
            ("gym", "str", False, "שעות חדר כושר, פורמט HH:MM-HH:MM, אם רלוונטי"),
            ("note", "str", False, "הערה חופשית ליום (מתויגת כהודעה), אם יש"),
            ("events", "str", False, 'אירועים ליום זה (אימוני שחייה, אירובי מים, קייטנה), פורמט "שם HH:MM-HH:MM; שם HH:MM-HH:MM" — מחרוזת ריקה מנקה, לא מצוין משאיר ללא שינוי'),
            ("separate", "str", False, 'רחצה נפרדת ליום זה, פורמט "נשים HH:MM-HH:MM, גברים HH:MM-HH:MM" — מחרוזת ריקה = אין רחצה נפרדת היום, לא מצוין משאיר ללא שינוי'),
            ("announcements", "str", False, 'הודעות/הערות ליום זה, פורמט "טקסט; טקסט" — מחרוזת ריקה מנקה, לא מצוין משאיר ללא שינוי'),
        ],
        validate=_schedule_day_set_validate, preview=_schedule_day_set_preview, apply=_schedule_day_set_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "schedule_day_reset": Action(
        id="schedule_day_reset", label="טבלת שעות חודשית", section="hours",
        description="לבטל חריגה קיימת ליום מסוים ולהחזיר אותו לברירת המחדל השבועית",
        examples=["תבטל את החריגה ל-12 בספטמבר"],
        context=_ctx_schedule, context_render=_render_schedule_ctx,
        fields=[("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD")],
        validate=_schedule_day_reset_validate, preview=_schedule_day_reset_preview, apply=_schedule_day_reset_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "schedule_weekly_default_set": Action(
        id="schedule_weekly_default_set", label="טבלת שעות חודשית", section="hours",
        description="לעדכן את שעות/אירועי ברירת המחדל השבועיים ליום קבוע (לא חריגה חד-פעמית)",
        examples=["שעות ברירת המחדל בימי שישי יהיו בריכה 6:00-17:00", "בכל יום שני יש אירובי מים 7:00-7:45"],
        context=_ctx_schedule, context_render=_render_schedule_ctx,
        fields=[
            ("weekday_name", "enum(ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת)", True, "שם היום בעברית"),
            ("pool", "str", False, "שעות בריכה, פורמט HH:MM-HH:MM"),
            ("gym", "str", False, "שעות חדר כושר, פורמט HH:MM-HH:MM"),
            ("events", "str", False, 'אירועים קבועים ליום זה, פורמט "שם HH:MM-HH:MM; שם HH:MM-HH:MM" — לא מצוין משאיר ללא שינוי'),
            ("separate", "str", False, 'רחצה נפרדת קבועה ליום זה — לא מצוין משאיר ללא שינוי'),
            ("announcements", "str", False, "הודעות קבועות ליום זה — לא מצוין משאיר ללא שינוי"),
        ],
        validate=_schedule_weekly_default_set_validate, preview=_schedule_weekly_default_set_preview,
        apply=_schedule_weekly_default_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "schedule_day_entry_set": Action(
        id="schedule_day_entry_set", label="טבלת שעות חודשית", section="hours",
        description='להוסיף/להחליף אירועים, רחצה נפרדת, או הודעות ליום ספציפי בקטגוריה אחת בלבד (נשמר כטיוטה) — מתאים יותר מ-schedule_day_set כשמדובר רק בקטגוריה אחת',
        examples=["תוסיף אירובי מים ביום שני 7:30-8:15", "בשישי הקרוב אין רחצה נפרדת"],
        context=_ctx_schedule, context_render=_render_schedule_ctx,
        fields=[
            ("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD"),
            ("category", "enum(אירועים|רחצה נפרדת|הודעות)", True, "הקטגוריה לעדכון"),
            ("entries", "str", True, 'פורמט "שם HH:MM-HH:MM; שם HH:MM-HH:MM" — מחרוזת ריקה מנקה את הקטגוריה לגמרי'),
        ],
        validate=_schedule_day_entry_set_validate, preview=_schedule_day_entry_set_preview,
        apply=_schedule_day_entry_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "schedule_publish": Action(
        id="schedule_publish", label="טבלת שעות חודשית", section="hours",
        description="לפרסם את הלוח הטעון ולעדכן את הבוט (אחרי שהחריגות כבר נשמרו כטיוטה)",
        examples=["תפרסם את לוח הזמנים"],
        context=_ctx_schedule, context_render=_render_schedule_ctx,
        fields=[],
        validate=_schedule_publish_validate, preview=_schedule_publish_preview, apply=_schedule_publish_apply,
        needs_rebuild=True, destructive=False,
    ),
    "complaint_assign": Action(
        id="complaint_assign", label="פניות ציבור", section="complaints",
        description="להעביר פנייה פתוחה קיימת לטיפול הקבלה או גורם מסוים",
        examples=["תעביר את הפנייה של מאיה נוח לטיפול הקבלה"],
        context=_ctx_complaints_shortlisted, context_render=_render_complaints_ctx,
        fields=[
            ("complaint_index", "int", True, "אינדקס הפנייה מהרשימה"),
            ("customer_name", "str", True, "שם הלקוח של הפנייה, כפי שמופיע ברשימה — לאימות שזו אכן הפנייה הנכונה"),
            ("assigned_to", "str", False, "שם הגורם שהפנייה מועברת אליו לטיפול, ברירת מחדל קבלה"),
        ],
        validate=_complaint_assign_validate, preview=_complaint_assign_preview, apply=_complaint_assign_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_resolve": Action(
        id="complaint_resolve", label="פניות ציבור", section="complaints",
        description="לסמן פנייה פתוחה קיימת כטופלה",
        examples=["תסגור את הפנייה על המים הקרים, טופל", "התלונה של יוסי על החדכ טופלה"],
        context=_ctx_complaints_shortlisted, context_render=_render_complaints_ctx,
        fields=[
            ("complaint_index", "int", True, "אינדקס הפנייה מהרשימה"),
            ("customer_name", "str", True, "שם הלקוח של הפנייה, כפי שמופיע ברשימה — לאימות שזו אכן הפנייה הנכונה"),
            ("resolution_note", "str", False, "תיאור קצר של אופן הטיפול"),
        ],
        validate=_complaint_resolve_validate, preview=_complaint_resolve_preview, apply=_complaint_resolve_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_dismiss": Action(
        id="complaint_dismiss", label="פניות ציבור", section="complaints",
        description="לדחות/לסגור פנייה קיימת שאינה פנייה אמיתית — זו הדרך למחוק פנייה מהרשימה הפתוחה",
        examples=["תמחק את הפנייה הזאת, זו לא פנייה אמיתית"],
        context=_ctx_complaints_shortlisted, context_render=_render_complaints_ctx,
        fields=[
            ("complaint_index", "int", True, "אינדקס הפנייה מהרשימה"),
            ("customer_name", "str", True, "שם הלקוח של הפנייה, כפי שמופיע ברשימה — לאימות שזו אכן הפנייה הנכונה"),
            ("reason", "str", False, "הסיבה לדחייה"),
        ],
        validate=_complaint_dismiss_validate, preview=_complaint_dismiss_preview, apply=_complaint_dismiss_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_edit_details": Action(
        id="complaint_edit_details", label="פניות ציבור", section="complaints",
        description="לתקן/לעדכן את תיאור הפנייה (פירוט הפנייה) של פנייה קיימת",
        examples=["תתקן את הפירוט בפנייה של דנה — היא התלוננה על המקלחות"],
        context=_ctx_complaints_shortlisted, context_render=_render_complaints_ctx,
        fields=[
            ("complaint_index", "int", True, "אינדקס הפנייה מהרשימה"),
            ("customer_name", "str", True, "שם הלקוח של הפנייה, כפי שמופיע ברשימה — לאימות שזו אכן הפנייה הנכונה"),
            ("details", "str", True, "הפירוט המעודכן"),
        ],
        validate=_complaint_edit_details_validate, preview=_complaint_edit_details_preview,
        apply=_complaint_edit_details_apply, needs_rebuild=False, destructive=False,
    ),
    "complaint_create": Action(
        id="complaint_create", label="פניות ציבור", section="complaints",
        description="לפתוח/לרשום פנייה חדשה שאינה קיימת עדיין — לא לשימוש על פנייה קיימת",
        examples=["תפתח פנייה ליוסי כהן, 054-1234567, מבקש לבטל מנוי", "תרשום תלונה חדשה על התור הארוך בקבלה"],
        context=None, context_render=None,
        fields=[
            ("customer_name", "str", True, "שם הלקוח"),
            ("customer_phone", "str", True, "מספר טלפון הלקוח"),
            ("customer_id", "str", False, "מספר לקוח או ת.ז, אם צוין"),
            ("details", "str", True, "תיאור הפנייה"),
            ("topic", 'enum(חד"כ|בריכה|אחר)', False, 'תחום הפנייה — ברירת מחדל "אחר"'),
        ],
        validate=_complaint_create_validate, preview=_complaint_create_preview, apply=_complaint_create_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_color_rows": Action(
        id="complaint_color_rows", label="פניות ציבור", section="complaints",
        description="לצבוע פנייה אחת או כמה פניות ספציפיות מהחודש הנוכחי בצבע, לפי שיפוט חופשי (למשל מי שהועבר לגורם מסוים)",
        examples=["תצבע את הפנייה של דנה בכתום", "תסמן בירוק את הפנייה על הבריכה ואת זו על המקלחות"],
        context=_ctx_complaints_current_month_full, context_render=_render_complaints_color_ctx,
        fields=[
            ("indices", "str", True, "אינדקסים של הפניות לצביעה מהרשימה, מופרדים בפסיק (למשל \"0,3,7\")"),
            ("color", f'enum({"|".join(complaint_colors.COLORS)})', True, "הצבע לצביעה"),
        ],
        validate=_complaint_color_rows_validate, preview=_complaint_color_rows_preview, apply=_complaint_color_rows_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "complaint_color_rule": Action(
        id="complaint_color_rule", label="פניות ציבור", section="complaints",
        description=(
            "לצבוע פניות לפי תנאי על שדה (למשל תחום, אופן טיפול, מי מטפל) — לא לבחירה ידנית של פניות ספציפיות. "
            "אם ההיקש (חודש נוכחי / כל החודשים / קבוע מעכשיו) לא נאמר בבירור בבקשה, יש לשאול לפני שממשיכים, לא לנחש."
        ),
        examples=[
            "תצבע את כל הפניות שהופנו לרונית מהנהלת חשבונות בכתום",
            "תצבע את כל פניות הבריכה בכחול, כברירת מחדל מעכשיו",
            "תצבע את פניות חדר הכושר בירוק החודש",
        ],
        context=None, context_render=None,
        fields=[
            ("field", f'enum({"|".join(COMPLAINT_COLOR_FIELDS)})', True, "השדה להתאמה"),
            ("op", "enum(contains|equals|not_empty)", True, "סוג ההתאמה — מכיל / שווה בדיוק / לא ריק"),
            ("value", "str", False, "הערך להתאמה (לא נדרש עבור not_empty)"),
            ("field2", f'enum({"|".join(COMPLAINT_COLOR_FIELDS)})', False, "שדה לתנאי שני, אופציונלי (רק אם הבקשה דורשת שני תנאים יחד)"),
            ("op2", "enum(contains|equals|not_empty)", False, "סוג ההתאמה עבור התנאי השני"),
            ("value2", "str", False, "הערך להתאמה עבור התנאי השני"),
            ("color", f'enum({"|".join(complaint_colors.COLORS)})', True, "הצבע לצביעה"),
            ("label", "str", True, "שם קצר לתיאור הכלל בעברית, לתצוגה (למשל \"הנהלת חשבונות\")"),
            ("scope", "enum(current_month|all_visible|forever)", True,
             "היקף הצביעה: לחודש הנוכחי בלבד, לכל החודשים המוצגים כרגע (חד-פעמי), או כברירת מחדל קבועה שתחול גם על פניות עתידיות. "
             "אם לא נאמר בבירור — לשאול, לא לנחש."),
        ],
        validate=_complaint_color_rule_validate, preview=_complaint_color_rule_preview, apply=_complaint_color_rule_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "complaint_color_clear": Action(
        id="complaint_color_clear", label="פניות ציבור", section="complaints",
        description="להסיר צביעה מפנייה/פניות ספציפיות מהחודש הנוכחי, או לבטל כלל צביעה קיים",
        examples=["תוריד את הצבע מהפנייה של דנה", "תבטל את כלל הצביעה על הנהלת חשבונות"],
        context=_ctx_complaint_color_clear, context_render=_render_complaint_color_clear_ctx,
        fields=[
            ("target", "enum(rows|rule)", True, "האם להסיר צבע מפניות ספציפיות (rows) או לבטל כלל קיים (rule)"),
            ("indices", "str", False, "אינדקסים של פניות להסרת צבע, מופרדים בפסיק — רק אם target=rows"),
            ("rule_label", "str", False, "שם/תיאור הכלל לביטול, כפי שמופיע ברשימת הכללים הפעילים — רק אם target=rule"),
        ],
        validate=_complaint_color_clear_validate, preview=_complaint_color_clear_preview, apply=_complaint_color_clear_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_cell_set": Action(
        id="roster_cell_set", label="משמרות קבלה", section="shifts",
        description="לשבץ עובד/ת למשמרת ביום ספציפי בטבלת המשמרות",
        examples=["תשבץ את דביר ליום שלישי למשמרת ערב", "איתי במשמרת מזנון ביום רביעי"],
        context=_ctx_roster, context_render=_render_roster_ctx,
        fields=[
            ("worker_name", "str", True, "שם העובד/ת"),
            ("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD"),
            ("value", "str", True, 'מזהה משמרת (morning/mid/evening וכו׳) אם מתאים, אחרת שעה חופשית ("15:00-20:30") או תיאור ("מזנון")'),
        ],
        validate=_roster_cell_set_validate, preview=_roster_cell_set_preview, apply=_roster_cell_set_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_cell_clear": Action(
        id="roster_cell_clear", label="משמרות קבלה", section="shifts",
        description="להסיר שיבוץ קיים של עובד/ת ביום ספציפי",
        examples=["תמחק את המשמרת של נועם בשישי", "מנשה לא עובד/ת בשבת השבוע"],
        context=_ctx_roster, context_render=_render_roster_ctx,
        fields=[
            ("worker_name", "str", True, "שם העובד/ת"),
            ("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD"),
        ],
        validate=_roster_cell_clear_validate, preview=_roster_cell_clear_preview, apply=_roster_cell_clear_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_generate_week": Action(
        id="roster_generate_week", label="משמרות קבלה", section="shifts",
        description=(
            "לשבץ אוטומטית את כל המשמרות הפתוחות בשבוע נתון, על סמך דרישות הכיסוי, הערות העובדים וההנחיות "
            "הכלליות — משבץ בפועל דרך הסולבר הדטרמיניסטי הקיים (אותו מנוע שמפעיל כפתור השיבוץ האוטומטי בלוח "
            "המשמרות), לא בונה שיבוץ תא-אחר-תא בעצמו. משמרות שכבר משובצות באותו שבוע נשמרות כמות שהן. אם "
            "הערה של עובד/ת מעורפלת מדי, יוחזר צורך בהבהרה במקום ניחוש."
        ),
        examples=["תשבץ אוטומטית את השבוע הבא", "תמלא את כל המשמרות הפתוחות השבוע", "תשלים את הטבלה של השבוע הזה"],
        context=_ctx_roster, context_render=_render_roster_ctx,
        fields=[("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD, בתוך השבוע לשיבוץ")],
        validate=_roster_generate_week_validate, preview=_roster_generate_week_preview,
        apply=_roster_generate_week_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_swap": Action(
        id="roster_swap", label="משמרות קבלה", section="shifts",
        description="להחליף בין המשמרות של שני עובדים באותו יום",
        examples=["תחליף בין נתן לדביר ביום רביעי", "תחליף את המשמרות של איתי ומאיה בשבת"],
        context=_ctx_roster, context_render=_render_roster_ctx,
        fields=[
            ("worker_a_name", "str", True, "שם העובד/ת הראשון/ה"),
            ("worker_b_name", "str", True, "שם העובד/ת השני/ה"),
            ("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD"),
        ],
        validate=_roster_swap_validate, preview=_roster_swap_preview, apply=_roster_swap_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_worker_note_set": Action(
        id="roster_worker_note_set", label="משמרות קבלה", section="shifts",
        description="לעדכן את ההעדפות הקבועות (התמידיות, לא רק לשבוע אחד) של עובד/ת",
        examples=['תעדכן שאיתי לא יכול לפני 16:00 בגלל עבודה במשרד', 'תוסיף לדביר שהוא מעדיף משמרות בוקר'],
        context=_ctx_roster, context_render=_render_roster_ctx,
        fields=[
            ("worker_name", "str", True, "שם העובד/ת"),
            ("notes", "str", True, "הטקסט המלא והמעודכן של ההעדפות הקבועות (מחליף את הקיים, לא מוסיף שורה)"),
        ],
        validate=_roster_worker_note_set_validate, preview=_roster_worker_note_set_preview,
        apply=_roster_worker_note_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_rule_add": Action(
        id="roster_rule_add", label="משמרות קבלה", section="shifts",
        description=(
            "להוסיף כלל/הנחיה כללית חדשה לשיבוץ משמרות — מדיניות של המנהל/ת שלא שייכת לעובד/ת "
            "ספציפי/ת אחד/ת, כולל כללים בין שני עובדים (למשל \"לא לשבץ את דנה ומאיה יחד\"). "
            "לא מתאים לבקשה על ההעדפות הקבועות של עובד/ת בודד/ת — לזה יש roster_worker_note_set."
        ),
        examples=['תוסיף הנחיה שלא לשבץ את דנה ומאיה יחד', 'תוסיף כלל שביום שישי צריך תמיד מישהו עם ניסיון'],
        context=_ctx_roster, context_render=_render_roster_ctx,
        fields=[("text", "str", True, "תוכן הכלל, משפט אחד")],
        validate=_roster_rule_add_validate, preview=_roster_rule_add_preview,
        apply=_roster_rule_add_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_rule_set": Action(
        id="roster_rule_set", label="משמרות קבלה", section="shifts",
        description="לערוך כלל קיים מתוך רשימת ההנחיות הכלליות לשיבוץ משמרות",
        examples=['תעדכן את הכלל על דנה ומאיה שזה רק בימי שישי', 'תשנה את הכלל הראשון בהנחיות הכלליות'],
        context=_ctx_roster_rules, context_render=_render_roster_rules_ctx,
        fields=[
            ("rule_index", "int", True, "האינדקס של הכלל לעריכה, מתוך הרשימה שהוצגה"),
            ("text", "str", True, "הטקסט המעודכן של הכלל"),
        ],
        validate=_roster_rule_set_validate, preview=_roster_rule_set_preview,
        apply=_roster_rule_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_rule_delete": Action(
        id="roster_rule_delete", label="משמרות קבלה", section="shifts",
        description="למחוק כלל קיים מתוך רשימת ההנחיות הכלליות לשיבוץ משמרות",
        examples=['תמחק את הכלל על דנה ומאיה, זה כבר לא רלוונטי', 'תוריד את הכלל הראשון בהנחיות הכלליות'],
        context=_ctx_roster_rules, context_render=_render_roster_rules_ctx,
        fields=[("rule_index", "int", True, "האינדקס של הכלל למחיקה, מתוך הרשימה שהוצגה")],
        validate=_roster_rule_delete_validate, preview=_roster_rule_delete_preview,
        apply=_roster_rule_delete_apply, needs_rebuild=False, destructive=True, gated=False,
    ),
}


def public_catalog():
    """The action list exposed to the frontend (chips) and the router prompt
    — never includes internal callables."""
    return [
        {"id": a.id, "label": a.label, "section": a.section, "description": a.description, "examples": a.examples}
        for a in ACTIONS.values()
    ]
