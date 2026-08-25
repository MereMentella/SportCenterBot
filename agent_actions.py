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
    def __init__(self, id, label, section, description, examples,
                 fields, validate, preview, apply, needs_rebuild=False, destructive=False, gated=True):
        self.id = id
        self.label = label
        self.section = section
        self.description = description
        self.examples = examples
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
    expires_on = params.get("expires_on")
    if expires_on not in (None, ""):
        expires_on = _validate_iso_date(expires_on, "תאריך תפוגה לא תקין (פורמט YYYY-MM-DD).")
        if expires_on < datetime.date.today().isoformat():
            raise AgentValidationError("תאריך התפוגה כבר עבר — יש לציין תאריך עתידי.")
    else:
        expires_on = None
    return {"text": text, "expires_on": expires_on}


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
    notice = notices_render.new_notice(resolved["text"], True, resolved["expires_on"])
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
    label = params.get("label")
    label = str(label).strip() if label else item["label"]
    # "discounted" not in params at all -> leave alone / auto-re-peg (the
    # pre-existing behavior below). "" explicitly -> a real clear, distinct
    # from that — this is the fix for a real gap: the old code treated
    # omitted and "" identically (`discounted or None`), so there was no
    # way to actually remove an existing discount through the agent at all.
    clear_discount = False
    if "discounted" in params:
        raw = params["discounted"]
        discounted = str(raw).strip() if raw else ""
        if discounted and not discounted.isdigit():
            raise AgentValidationError("מחיר ההנחה חייב להיות מספר.")
        if not discounted:
            clear_discount = True
    else:
        discounted = None
        # No explicit discounted value from the model, but this row already
        # tracks a discount — re-peg it to the new price rather than leaving
        # a stale 10%-off-the-old-price number sitting there (the exact bug
        # this was fixed for on the manual-edit side; the agent path had it
        # too).
        if item.get("discounted") is not None:
            discounted = _peg_discount(price)
    return {
        "_topic_idx": item["_topic_idx"],
        "_section_idx": item["_section_idx"],
        "_item_idx": item["_item_idx"],
        "fingerprint": item["fingerprint"],
        "label": label,
        "price": price,
        "discounted": discounted,
        "clear_discount": clear_discount,
    }


def _kb_price_set_preview(resolved, ctx):
    entries, _ = ctx
    item = _find_kb_item(entries, resolved)
    if item is None:
        raise AgentValidationError("הפריט כבר לא קיים.")
    after_discounted = None if resolved["clear_discount"] else (resolved["discounted"] or item.get("discounted"))
    # Render "after" through the same function as "before" (item["fingerprint"]
    # is kb_render.render_item(item)) rather than hand-building a differently
    # formatted string — otherwise a genuine no-op (same price, same discount)
    # never string-matches "before" and agent.py's before==after guard never
    # catches it, so the model ends up proposing a change that changes nothing.
    after_item = {"type": "price", "label": resolved["label"], "price": resolved["price"], "discounted": after_discounted}
    return {
        "before": kb_render.strip_item_markers(item["fingerprint"]),
        "after": kb_render.strip_item_markers(kb_render.render_item(after_item)),
        "warnings": [],
        "anchor": _kb_anchor(resolved),
    }


def _kb_price_set_apply(resolved):
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    if kb_render.render_item(item) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    item["price"] = resolved["price"]
    item["label"] = resolved["label"]
    if resolved["clear_discount"]:
        item.pop("discounted", None)
    elif resolved["discounted"]:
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
    label = params.get("label")
    label = str(label).strip() if label else item["label"]
    return {
        "_topic_idx": item["_topic_idx"],
        "_section_idx": item["_section_idx"],
        "_item_idx": item["_item_idx"],
        "fingerprint": item["fingerprint"],
        "label": label,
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
    after_item = {"type": "hours", "label": resolved["label"], "value": resolved["value"]}
    return {
        "before": kb_render.strip_item_markers(item["fingerprint"]),
        "after": kb_render.strip_item_markers(kb_render.render_item(after_item)),
        "warnings": [],
        "anchor": _kb_anchor(resolved),
    }


def _kb_hours_set_apply(resolved):
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    if kb_render.render_item(item) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    item["value"] = resolved["value"]
    item["label"] = resolved["label"]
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
# kb_item_add
#
# 2026-08-25 (Phase 6): renamed from kb_text_add and widened to every real
# item type (text/hours/price/tiered_price) — the UI can add all four via
# NEW_ITEM_TYPES; the agent could only ever add a bare text line.
# ============================================================

def _kb_item_add_validate(params, ctx):
    entries, allowed = ctx
    section = _require_index(params, "section_index", entries, allowed, "לא נמצא סעיף מתאים.")
    kind = params.get("type") or "text"
    if kind == "text":
        text = _require_str(params, "text", "לא צוין תוכן להוספה.")
        item = {"type": "text", "text": text}
    elif kind == "hours":
        label = _require_str(params, "label", "לא צוינה תווית לפריט השעות.")
        value = _require_str(params, "value", "לא צוינו שעות.")
        if not _TIME_RANGE_RE.match(value):
            raise AgentValidationError('פורמט השעות לא תקין (למשל 06:00-18:00).')
        item = {"type": "hours", "label": label, "value": value}
    elif kind == "price":
        label = _require_str(params, "label", "לא צוינה תווית לפריט המחיר.")
        price = str(params.get("price", "")).strip()
        if not price.isdigit():
            raise AgentValidationError("המחיר חייב להיות מספר.")
        item = {"type": "price", "label": label, "price": price}
        discounted = params.get("discounted")
        if discounted:
            discounted = str(discounted).strip()
            if not discounted.isdigit():
                raise AgentValidationError("מחיר ההנחה חייב להיות מספר.")
            item["discounted"] = discounted
    elif kind == "tiered_price":
        label = _require_str(params, "label", "לא צוינה תווית לפריט.")
        try:
            base = int(params.get("base"))
            unit_price = int(params.get("unit_price"))
            min_units = int(params.get("min_units"))
            max_units = int(params.get("max_units"))
        except (TypeError, ValueError):
            raise AgentValidationError("base/unit_price/min_units/max_units חייבים להיות מספרים שלמים.")
        unit_singular = _require_str(params, "unit_label_singular", "לא צוינה יחידת מידה ליחיד.")
        unit_plural = _require_str(params, "unit_label_plural", "לא צוינה יחידת מידה לרבים.")
        item = {
            "type": "tiered_price", "label": label, "base": base, "unit_price": unit_price,
            "min_units": min_units, "max_units": max_units,
            "unit_label_singular": unit_singular, "unit_label_plural": unit_plural,
        }
    else:
        raise AgentValidationError(f'סוג פריט לא מוכר: "{kind}". אפשר: text, hours, price, tiered_price.')
    return {"_topic_idx": section["_topic_idx"], "_section_idx": section["_section_idx"], "item": item}


def _kb_item_add_preview(resolved, ctx):
    entries, _ = ctx
    section = next(
        (e for e in entries if (e["_topic_idx"], e["_section_idx"]) == (resolved["_topic_idx"], resolved["_section_idx"])),
        None,
    )
    label = f'{section["topic"]} / {" / ".join(section["headers"]) or "כללי"}' if section else "הסעיף"
    rendered = kb_render.strip_item_markers(kb_render.render_item(resolved["item"]))
    if isinstance(rendered, list):
        rendered = " · ".join(rendered)
    return {
        "before": f'(שורה חדשה תתווסף ל{label})',
        "after": rendered,
        "warnings": [],
        "anchor": {"kind": "kb_item_new", "topic_idx": resolved["_topic_idx"], "section_idx": resolved["_section_idx"]},
    }


def _kb_item_add_apply(resolved):
    kb = kb_render.load_kb()
    section = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]
    section["items"].append(resolved["item"])
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    return resolved["item"]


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
    # header_index omitted (the common case — 26/27 real sections have
    # exactly one header line): replace wholesale, same as before. Given:
    # edit only that one line, leaving the section's other header lines
    # untouched — the fix for a real gap where a genuinely multi-header
    # section (e.g. בריכה / מחירון...) always collapsed to a single line.
    header_index = params.get("header_index")
    if header_index is not None:
        if not isinstance(header_index, int) or not (0 <= header_index < len(section["headers"])):
            raise AgentValidationError("אינדקס הכותרת לא תקין.")
    return {
        "_topic_idx": section["_topic_idx"],
        "_section_idx": section["_section_idx"],
        "topic_title": section["topic"],
        "before_headers": section["headers"],
        "header": header,
        "header_index": header_index,
    }


def _kb_section_header_set_preview(resolved, ctx):
    before = " / ".join(resolved["before_headers"]) or "כללי"
    if resolved["header_index"] is not None:
        after_headers = list(resolved["before_headers"])
        after_headers[resolved["header_index"]] = resolved["header"]
    else:
        after_headers = [resolved["header"]]
    return {
        "before": f'{resolved["topic_title"]} / {before}',
        "after": f'{resolved["topic_title"]} / {" / ".join(after_headers)}',
        "warnings": [],
        "anchor": {"kind": "kb_section", "topic_idx": resolved["_topic_idx"], "section_idx": resolved["_section_idx"]},
    }


def _kb_section_header_set_apply(resolved):
    kb = kb_render.load_kb()
    section = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]
    if resolved["header_index"] is not None:
        if resolved["header_index"] >= len(section["headers"]):
            raise ValueError("הכותרות השתנו מאז ההצעה — נסח את הבקשה מחדש.")
        headers = list(section["headers"])
        headers[resolved["header_index"]] = resolved["header"]
        section["headers"] = headers
    else:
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
    # "other" (agent_context.schedule_summary's 2026-08-25 addition) covers
    # any further loaded month beyond current/next — a published future
    # month or one kept around from the past.
    return (ctx.get("other") or {}).get(month_key)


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
    # month_key omitted -> current month, same default as before (the
    # deliberate choice stays: changing a recurring pattern a month ahead
    # is rarer/more deliberate than a specific date on next month's table).
    # Given explicitly, targets any loaded month (current/next/other) —
    # 2026-08-25 (Phase 6), closing that gap without overturning the default.
    month_key = params.get("month_key")
    if month_key:
        month = _ctx_month_by_key(ctx, month_key)
        if month is None:
            raise AgentValidationError(f'החודש {month_key} אינו טעון — יש לבדוק עם get_schedule אילו חודשים קיימים.')
    else:
        month = ctx.get("current")
        if month is None:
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
    # separate_b (the alternate-week list) is weekly-default-only — an
    # exception never carries it (schedule_render.WEEKLY_ONLY_KEYS).
    separate_b = _parse_entries(params.get("separate_b"), "רחצה נפרדת (שבוע ב׳)")
    if pool is None and gym is None and events is None and separate is None and announcements is None and separate_b is None:
        raise AgentValidationError("לא צוינו שעות או קטגוריות לעדכון.")
    return {
        "weekday": weekday, "weekday_name": name, "pool": pool, "gym": gym,
        "events": events, "separate": separate, "announcements": announcements, "separate_b": separate_b,
        "_month_key": month["start_date"][:7],
    }


def _schedule_weekly_default_set_preview(resolved, ctx):
    month = _ctx_month_by_key(ctx, resolved["_month_key"]) or ctx.get("current") or {}
    default = month.get("weekly_defaults", {}).get(str(resolved["weekday"]), {})
    after_default = dict(default)
    if resolved["pool"]:
        after_default["pool"] = resolved["pool"]
    if resolved["gym"]:
        after_default["gym"] = resolved["gym"]
    for key in ("events", "separate", "announcements", "separate_b"):
        if resolved.get(key) is not None:
            after_default[key] = resolved[key]

    before = _render_day_state({**default, "closed": False, **{f"{k}_explicit": bool(default.get(k)) for k in ("events", "separate", "announcements")}})
    after = _render_day_state({**after_default, "closed": False, **{f"{k}_explicit": bool(after_default.get(k)) for k in ("events", "separate", "announcements")}})

    # separate_b isn't part of the shared _render_day_state renderer (an
    # exception never has it, so that function has no reason to know about
    # it) — appended here only, the one caller where it's ever meaningful.
    if resolved["separate_b"] is not None or default.get("separate_b"):
        b_before = default.get("separate_b")
        b_after = after_default.get("separate_b")
        b_before_text = ", ".join(schedule_render._join_entries(b_before)) if b_before else "אין"
        b_after_text = ", ".join(schedule_render._join_entries(b_after)) if b_after else "אין"
        before += f' · רחצה נפרדת (שבוע ב׳): {b_before_text}'
        after += f' · רחצה נפרדת (שבוע ב׳): {b_after_text}'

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
    for field in ("events", "separate", "announcements", "separate_b"):
        if resolved.get(field) is not None:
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
    # month_key omitted -> current calendar month, same default as before
    # ("פרסם את הלוח" from a plain-text request means the month in front of
    # everyone right now). Given explicitly, publishes any loaded month —
    # 2026-08-25 (Phase 6) — the UI already has a publish button per month
    # tab; this closes the matching gap on the agent side.
    month_key = params.get("month_key")
    if month_key:
        if _ctx_month_by_key(ctx, month_key) is None:
            raise AgentValidationError(f'החודש {month_key} אינו טעון — יש לבדוק עם get_schedule אילו חודשים קיימים.')
        return {"_month_key": month_key}
    if not ctx.get("current"):
        raise AgentValidationError("אין לוח זמנים טעון לפרסום.")
    return {"_month_key": ctx["current"]["start_date"][:7]}


def _schedule_publish_preview(resolved, ctx):
    month = _ctx_month_by_key(ctx, resolved["_month_key"]) or ctx["current"]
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
# schedule_toggle_alternation
#
# 2026-08-25 (Phase 6): mirrors MonthlyHours.jsx's own toggleAlternationWeek
# button exactly — advance alternation_anchor by 7 days, which flips which
# week is "A" vs "B" for every week-alternating רחצה נפרדת default (the
# alternation is computed relative to this anchor mod 2 weeks). Direct
# write like every other schedule draft action (gated=False) — per Itay:
# same process as the UI button, no extra ceremony.
# ============================================================

def _schedule_toggle_alternation_validate(params, ctx):
    month_key = params.get("month_key")
    if month_key:
        month = _ctx_month_by_key(ctx, month_key)
        if month is None:
            raise AgentValidationError(f'החודש {month_key} אינו טעון — יש לבדוק עם get_schedule אילו חודשים קיימים.')
    else:
        month = ctx.get("current")
        if month is None:
            raise AgentValidationError("אין לוח זמנים טעון לחודש הנוכחי.")
    anchor = month.get("alternation_anchor")
    if not anchor:
        raise AgentValidationError("אין חילופי שבועות מוגדרים לחודש הזה — אין מה להחליף.")
    new_anchor = (datetime.date.fromisoformat(anchor) + datetime.timedelta(days=7)).isoformat()
    return {"_month_key": month["start_date"][:7], "before_anchor": anchor, "after_anchor": new_anchor}


def _schedule_toggle_alternation_preview(resolved, ctx):
    return {
        "before": f'עוגן שבוע א׳: {resolved["before_anchor"]}',
        "after": f'עוגן שבוע א׳: {resolved["after_anchor"]} (השבועות המתחלפים ברחצה נפרדת הופכים)',
        "warnings": ["הלוח נשמר כטיוטה — יש לפרסם כדי שהבוט יתעדכן"],
        "anchor": {"kind": "schedule_alternation"},
    }


def _schedule_toggle_alternation_apply(resolved):
    schedule = schedule_render.load_schedule(month_key=resolved["_month_key"])
    if schedule is None:
        raise ValueError("הלוח כבר לא קיים.")
    schedule["alternation_anchor"] = resolved["after_anchor"]
    schedule_render.save_schedule(schedule)
    return {"alternation_anchor": resolved["after_anchor"]}


# ============================================================
# complaint_resolve / complaint_update / complaint_delete
#
# 2026-08-25 (Phase 4): complaint_assign/complaint_dismiss/
# complaint_edit_details were removed — each was one field of, or a
# default of, complaint_update/complaint_resolve, and folding them in
# keeps the tool count from ballooning while adding real capability
# (bulk, every editable column, delete, reopening). complaint_resolve
# stays distinct because it stamps resolved_date and has real logic beyond
# a plain field write.
#
# All three below share the same bulk shape: `indices` is a CSV
# ("5" is a legal one-element list — same convention complaint_color_rows
# already established), and the single-row customer_name identity check
# only applies (and is only REQUIRED) when exactly one index is given —
# it can't mean anything for N rows, and bulk must not weaken the
# single-row guarantee that already existed.
#
# The replacement safety property for bulk, since a single name can't
# verify N rows: EVERY target is re-fingerprinted at apply() time, ALL of
# them, BEFORE any write happens — batch fingerprint, all-or-nothing. This
# is strictly stronger than the old name-match guard, not weaker: it
# asserts byte-identity with what was actually shown and approved, not
# merely that the model named the customer plausibly.
# ============================================================

def _resolve_complaint_targets(params, ctx, hint):
    entries, allowed = ctx
    idxs = _parse_index_list(params, hint)
    picked = _pick_by_index(idxs, entries, allowed)
    if len(picked) == 1:
        given_name = _require_str(params, "customer_name", "לא צוין שם הלקוח לאימות הפנייה.")
        if not _names_match(given_name, picked[0]["customer_name"]):
            raise AgentValidationError("שם הלקוח שצוין לא תואם את הפנייה שזוהתה — נסח את הבקשה מחדש.")
    return [
        {
            "row": c["row"], "tab": c["tab"], "fingerprint": c["fingerprint"],
            "_name": c["customer_name"] or "—", "_details": c["details_short"],
        }
        for c in picked
    ]


def _revalidate_targets_or_raise(targets):
    """The batch-fingerprint check: every target re-fetched and compared
    BEFORE any write in the batch happens. Must run to completion first —
    interleaving a check with a write (especially delete, which shifts
    rows) could invalidate a later target's fingerprint mid-batch and abort
    partway through a change that's already partly applied."""
    for t in targets:
        current = _find_complaint_by_row(t["row"], tab=t["tab"])
        if current is None or agent_context.fingerprint_complaint(current) != t["fingerprint"]:
            raise ValueError(f'המידע השתנה מאז ההצעה עבור "{t["_name"]}" — נסח את הבקשה מחדש.')


def _complaint_resolve_validate(params, ctx):
    targets = _resolve_complaint_targets(params, ctx, "לא נמצאה פנייה מתאימה.")
    note = params.get("resolution_note")
    note = str(note).strip() if note else "טופל"
    return {"targets": targets, "note": note}


def _complaint_resolve_preview(resolved, ctx):
    targets, note = resolved["targets"], resolved["note"]
    n = len(targets)
    if n == 1:
        t = targets[0]
        return {
            "before": f'{t["_name"]}: {t["_details"]}',
            "after": f'{t["_name"]}: {t["_details"]} — טופל ({note})',
            "warnings": [],
            "anchor": {"kind": "complaint", "row": t["row"], "month_tab": t["tab"]},
        }
    names = ", ".join(t["_name"] for t in targets[:25])
    more = f" ועוד {n - 25}" if n > 25 else ""
    return {
        "before": f'{n} פניות: {names}{more}',
        "after": f'{n} פניות יסומנו כטופלו ({note}): {names}{more}',
        "warnings": [f"פעולה על {n} פניות בבת אחת"] if n > 5 else [],
        "anchor": {"kind": "complaint_resolve"},
    }


def _complaint_resolve_apply(resolved):
    targets = resolved["targets"]
    _revalidate_targets_or_raise(targets)
    today = time.strftime("%d/%m")
    for t in targets:
        sheets_write.update_complaint(t["row"], tab=t["tab"], resolution=resolved["note"], resolved_date=today)
    return {"count": len(targets), "resolution": resolved["note"]}


def _complaint_update_validate(params, ctx):
    targets = _resolve_complaint_targets(params, ctx, "לא נמצאו פניות מתאימות.")
    fields = {}
    for key in sheets_write.EDITABLE_COLUMN_KEYS:
        # customer_name doubles as the identity-verification param above,
        # so the NEW value for that one column needs a distinct name.
        param_key = "new_customer_name" if key == "customer_name" else key
        if param_key in params:
            value = params[param_key]
            fields[key] = str(value).strip() if isinstance(value, str) else value
    if "topic" in fields and fields["topic"] not in sheets_write.TOPICS:
        raise AgentValidationError(f'תחום לא מוכר: "{fields["topic"]}". אפשר: {", ".join(sheets_write.TOPICS)}.')
    if not fields:
        raise AgentValidationError("לא צוין אף שדה לעדכון.")
    entries, _ = ctx
    by_row = {(c["row"], c["tab"]): c for c in entries}
    for t in targets:
        old = by_row[(t["row"], t["tab"])]
        t["_old"] = {k: old.get(k, "") for k in fields}
    return {"targets": targets, "fields": fields}


def _complaint_update_preview(resolved, ctx):
    targets, fields = resolved["targets"], resolved["fields"]
    n = len(targets)

    def _label(k):
        return COMPLAINT_FIELD_LABELS.get(k, k)

    if n == 1:
        t = targets[0]
        before = " | ".join(f'{_label(k)}: {t["_old"].get(k) or "—"}' for k in fields)
        after = " | ".join(f'{_label(k)}: {v or "(ריק)"}' for k, v in fields.items())
        warnings = ["הפנייה תיפתח מחדש (אופן הטיפול נמחק)"] if fields.get("resolution") == "" else []
        return {
            "before": f'{t["_name"]} — {before}',
            "after": f'{t["_name"]} — {after}',
            "warnings": warnings,
            "anchor": {"kind": "complaint", "row": t["row"], "month_tab": t["tab"]},
        }
    names = ", ".join(t["_name"] for t in targets[:25])
    more = f" ועוד {n - 25}" if n > 25 else ""
    changes = ", ".join(f'{_label(k)}: {v or "(ריק)"}' for k, v in fields.items())
    warnings = [f"פעולה על {n} פניות בבת אחת"] if n > 5 else []
    if fields.get("resolution") == "":
        warnings.append(f"{n} הפניות ייפתחו מחדש (אופן הטיפול יימחק)")
    return {
        "before": f'{n} פניות: {names}{more}',
        "after": f'עדכון ({changes}) עבור {n} פניות: {names}{more}',
        "warnings": warnings,
        "anchor": {"kind": "complaint_update"},
    }


def _complaint_update_apply(resolved):
    targets, fields = resolved["targets"], resolved["fields"]
    _revalidate_targets_or_raise(targets)
    for t in targets:
        sheets_write.update_complaint(t["row"], tab=t["tab"], raw=True, **fields)
    return {"count": len(targets), "fields": fields}


def _complaint_delete_validate(params, ctx):
    targets = _resolve_complaint_targets(params, ctx, "לא נמצאו פניות למחיקה.")
    return {"targets": targets}


def _complaint_delete_preview(resolved, ctx):
    targets = resolved["targets"]
    n = len(targets)
    # destructive=True — every affected row is enumerated regardless of
    # length; approving an N-row delete means actually seeing N names, not
    # just a count.
    lines = "\n".join(f'- {t["_name"]} ({t["_details"]})' for t in targets)
    warnings = [f"פעולה בלתי הפיכה על {n} פניות"] if n > 1 else []
    return {
        "before": f'{n} פני' + ("ה קיימת" if n == 1 else "ות קיימות") + f':\n{lines}',
        "after": "(הפנייה תימחק לצמיתות)" if n == 1 else f"({n} הפניות יימחקו לצמיתות)",
        "warnings": warnings,
        "anchor": {"kind": "complaint", "row": targets[0]["row"], "month_tab": targets[0]["tab"]} if n == 1 else {"kind": "complaint_delete"},
    }


def _complaint_delete_apply(resolved):
    targets = resolved["targets"]
    _revalidate_targets_or_raise(targets)
    # Descending row order WITHIN EACH TAB — sheets_write.delete_complaint_row
    # uses deleteDimension, which shifts every row below the deleted one up
    # by one. Ascending order would target the wrong row from the second
    # delete onward within the same tab; different tabs don't interact.
    by_tab = {}
    for t in targets:
        by_tab.setdefault(t["tab"], []).append(t["row"])
    colors = complaint_colors.load()
    for tab, rows in by_tab.items():
        for row in sorted(rows, reverse=True):
            sheets_write.delete_complaint_row(tab, row)
            complaint_colors.shift_after_delete(colors, tab, row)
    complaint_colors.save(colors)
    return {"count": len(targets)}


def _complaint_duplicate_validate(params, ctx):
    entries, allowed = ctx
    c = _require_index(params, "complaint_index", entries, allowed, "לא נמצאה פנייה מתאימה לשכפול.")
    given_name = _require_str(params, "customer_name", "לא צוין שם הלקוח לאימות הפנייה.")
    if not _names_match(given_name, c["customer_name"]):
        raise AgentValidationError("שם הלקוח שצוין לא תואם את הפנייה שזוהתה — נסח את הבקשה מחדש.")
    new_date = _validate_iso_date(params.get("new_date"), "תאריך חדש לא תקין (פורמט YYYY-MM-DD).")
    return {
        "row": c["row"], "tab": c["tab"], "fingerprint": c["fingerprint"], "new_date": new_date,
        "_name": c["customer_name"] or "—", "_details": c["details_short"],
        "_source": {
            "customer_name": c["customer_name"], "customer_id": c["customer_id"],
            "customer_phone": c["customer_phone"], "details": c["details"], "topic": c["topic"],
        },
    }


def _complaint_duplicate_preview(resolved, ctx):
    src = resolved["_source"]
    return {
        "before": f'{resolved["_name"]}: {resolved["_details"]}',
        "after": f'שכפול ל-{resolved["new_date"]}: {src["customer_name"]} · {src["customer_phone"] or "—"} · {src["topic"]} · {src["details"]} (פתוחה, לא מטופלת)',
        "warnings": [],
        "anchor": {"kind": "complaint_new"},
    }


def _complaint_duplicate_apply(resolved):
    # Same staleness instinct as every complaint mutator — the source row
    # must still be what was previewed, or the copy could carry stale data.
    current = _find_complaint_by_row(resolved["row"], tab=resolved["tab"])
    if current is None or agent_context.fingerprint_complaint(current) != resolved["fingerprint"]:
        raise ValueError("המידע השתנה מאז ההצעה — נסח את הבקשה מחדש.")
    src = resolved["_source"]
    target = datetime.date.fromisoformat(resolved["new_date"])
    # Deliberately doesn't copy assigned_to/handled_by/resolution/
    # resolved_date — matches DuplicateDialog's own "prior handling state
    # isn't copied" behavior in the UI (Complaints.jsx): a duplicate always
    # lands fresh-open, since create_complaint has no such params at all.
    result = sheets_write.create_complaint(
        target, customer_name=src["customer_name"], customer_id=src["customer_id"],
        customer_phone=src["customer_phone"], details=src["details"], topic=src["topic"], logged_by="קבלה",
    )
    return {"row": result.get("row"), "new_date": resolved["new_date"]}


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
    """2026-08-25: switched from sheets_write.log_complaint (the member-bot
    auto-logging path — always today, logged_by hardcoded "קבלה", no
    assigned_to, phone required) to sheets_write.create_complaint — the
    same function app.py's POST /api/complaints (the staff UI's create AND
    duplicate dialogs) already calls. This is what makes the agent's create
    action match what a human can do in the UI: any date, optional phone,
    settable logged_by/assigned_to at creation time."""
    name = _require_str(params, "customer_name", "לא צוין שם הלקוח.")
    details = _require_str(params, "details", "לא צוין תוכן הפנייה.")
    phone = params.get("customer_phone")
    phone = str(phone).strip() if phone else ""
    if phone:
        digits = "".join(c for c in phone if c.isdigit())
        if len(digits) < 9:
            raise AgentValidationError("מספר הטלפון לא תקין.")
        phone = sheets_write._format_phone(phone)
    customer_id = params.get("customer_id")
    customer_id = str(customer_id).strip() if customer_id else ""
    topic = params.get("topic")
    topic = topic if topic in sheets_write.TOPICS else "אחר"
    assigned_to = params.get("assigned_to")
    assigned_to = str(assigned_to).strip() if assigned_to else ""
    logged_by = params.get("logged_by")
    logged_by = str(logged_by).strip() if logged_by else "קבלה"
    date_raw = params.get("date")
    date = _validate_iso_date(date_raw) if date_raw else datetime.date.today().isoformat()
    return {
        "customer_name": name, "customer_phone": phone, "customer_id": customer_id,
        "details": details, "topic": topic, "assigned_to": assigned_to, "logged_by": logged_by,
        "date": date,
        "fingerprint": agent_context.fingerprint_complaint({"customer_name": name, "details": details}),
    }


def _complaint_create_preview(resolved, ctx):
    extra = f' · הועבר לטיפול: {resolved["assigned_to"]}' if resolved["assigned_to"] else ""
    return {
        "before": "(אין פנייה כזו — תיווצר שורה חדשה בגיליון)",
        "after": (
            f'{resolved["date"]} · {resolved["customer_name"]} · {resolved["customer_phone"] or "—"} · '
            f'{resolved["topic"]} · {resolved["details"]}{extra}'
        ),
        "warnings": [],
        "anchor": {"kind": "complaint_new"},
    }


def _complaint_create_apply(resolved):
    # Idempotency check is scoped to today only — create_complaint() can
    # now target any month, including one whose tab doesn't exist yet
    # (it creates it), so there's no cheap way to dedupe-check an arbitrary
    # future/past month without first creating a tab just to look inside
    # it. Today is the one case this was ever cheap and correct for.
    if resolved["date"] == datetime.date.today().isoformat():
        for c in sheets_write.get_complaints():
            if agent_context.fingerprint_complaint(c) == resolved["fingerprint"]:
                raise ValueError("פנייה זהה כבר קיימת ברשימה — ייתכן שכבר נרשמה.")
    target = datetime.date.fromisoformat(resolved["date"])
    result = sheets_write.create_complaint(
        target, customer_name=resolved["customer_name"], customer_id=resolved["customer_id"],
        customer_phone=resolved["customer_phone"], details=resolved["details"], topic=resolved["topic"],
        logged_by=resolved["logged_by"], assigned_to=resolved["assigned_to"],
    )
    return {"customer_name": resolved["customer_name"], "row": result.get("row"), "logged": True}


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

# Hebrew labels for the internal field keys above — used so a color-rule
# preview reads as a sentence a human wrote ("הועבר לטיפול מכיל..."), not
# an internal condition dump ("assigned_to contains..."). Both the model
# and the staff-facing proposal card see this text.
COMPLAINT_FIELD_LABELS = {
    "customer_name": "שם לקוח", "customer_id": "מספר לקוח/ת.ז", "customer_phone": "טלפון",
    "topic": "תחום", "details": "תוכן הפנייה", "resolution": "אופן הטיפול",
    "assigned_to": "הועבר לטיפול", "handled_by": 'טופל ע"י',
}

COLOR_OP_LABELS = {"contains": "מכיל", "equals": "שווה בדיוק ל", "not_empty": "לא ריק"}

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
    names = ", ".join(c["customer_name"] or "—" for c in resolved["picked"])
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
    sample = ", ".join((c["customer_name"] or "—") for c in resolved["matches"][:5])
    more = f" ועוד {n - 5}" if n > 5 else ""
    cond_label = " וגם ".join(
        (
            f'{COMPLAINT_FIELD_LABELS[c["field"]]} {COLOR_OP_LABELS["not_empty"]}'
            if c["op"] == "not_empty" else
            f'{COMPLAINT_FIELD_LABELS[c["field"]]} {COLOR_OP_LABELS[c["op"]]} "{c["value"]}"'
        )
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
        names = ", ".join(c["customer_name"] or "—" for c in resolved["picked"])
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

def _parse_roster_answers(raw):
    """"שאלה1|תשובה1;;שאלה2|תשובה2" -> roster_parse.parse_week's answers
    shape ([{"question","answer"}, ...]) — the flat-string encoding every
    multi-value field param in this registry uses (fields are limited to
    str/int/bool/enum, no nesting/arrays, to keep a 70B model's JSON
    honest). The dashboard's own QuestionsPanel collects the same pairs
    through real form fields; this is the agent's equivalent round-trip."""
    if not raw:
        return None
    answers = []
    for pair in str(raw).split(";;"):
        pair = pair.strip()
        if not pair:
            continue
        if "|" not in pair:
            raise AgentValidationError('פורמט answers לא תקין — יש להשתמש ב"שאלה|תשובה", זוגות מופרדים ב-;; .')
        q, a = pair.split("|", 1)
        answers.append({"question": q.strip(), "answer": a.strip()})
    return answers or None


def _roster_generate_week_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    date = _parse_roster_date(params.get("date"))
    sunday_iso = roster_render.sunday_of(date).isoformat()
    week = roster_render.get_week(roster, sunday_iso)
    answers = _parse_roster_answers(params.get("answers"))

    try:
        parsed = roster_parse.parse_week(roster, sunday_iso, week, answers=answers)
    except ValueError as e:
        raise AgentValidationError(str(e))

    if parsed["status"] == "questions":
        workers = roster_render.workers_by_id(roster)
        compiled = " · ".join(
            f'{q.get("worker_name") or workers.get(q.get("worker_id"), {}).get("name") or "עובד/ת"}: {q.get("question", "")}'
            for q in parsed["questions"]
        )
        # 2026-08-25 (Phase 6): the dashboard's own QuestionsPanel collects
        # answers and re-runs the same solver call — this closes the gap on
        # the agent side too, instead of forcing a permanent-notes edit for
        # what might be a one-off clarification.
        raise AgentValidationError(
            "לפני שיבוץ אוטומטי יש להבהיר כמה הערות מעורפלות — "
            f'{compiled}. יש לשאול את הצוות ולקרוא שוב לכלי הזה עם answers (פורמט "שאלה|תשובה", '
            'זוגות מופרדים ב-;;), או לעדכן את ההערות הקבועות של העובד/ת אם מדובר במידע קבוע.'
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

    slots = roster_render.slots_by_id(roster)
    workers = roster_render.workers_by_id(roster)

    def _slot_label(slot_id):
        return slots.get(slot_id, {}).get("label", slot_id)

    def _worker_name(worker_id):
        return workers.get(worker_id, {}).get("name", worker_id)

    # Reaches BOTH the staff-facing proposal card and the model's own tool-
    # result text (agent.py folds `warnings` into the reply) — raw slot ids
    # (morning/mid/evening) and worker ids here would be the same leak class
    # already fixed once in get_roster's snapshot (agent_tools.py), just via
    # a different code path.
    warnings = [
        f'לא נמצא כיסוי ל-{u["weekday"]} {_slot_label(u["slot"])} — נדרשו {u["required"]}, שובצו {u["filled"]}.'
        for u in result["unfilled"]
    ] + [
        f'שיבוץ קיים סותר זמינות: {_worker_name(c["worker_id"])} ב-{c["date"]} ({_slot_label(c["slot"])}).'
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


# ---- roster_weekly_note_set / roster_week_clear ----
# 2026-08-25 (Phase 6): weekly_notes (the per-week "הערות לשבוע" column —
# this week's specific availability, distinct from a worker's PERMANENT
# general_notes above) had no agent action at all — roster_parse.py
# consumes exactly this column, so the agent could read it (Phase 5's
# get_roster) but never write it.

def _roster_weekly_note_set_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    roster = ctx
    worker = _resolve_worker(roster, _require_str(params, "worker_name", "יש לציין שם עובד/ת."))
    date = _parse_roster_date(params.get("date"))
    sunday_iso = roster_render.sunday_of(date).isoformat()
    notes = params.get("notes")
    notes = notes.strip() if isinstance(notes, str) else ""
    return {"worker_id": worker["id"], "worker_name": worker["name"], "sunday_iso": sunday_iso, "notes": notes}


def _roster_weekly_note_set_preview(resolved, ctx):
    roster = ctx
    week = roster_render.get_week(roster, resolved["sunday_iso"])
    before = (week.get("weekly_notes") or {}).get(resolved["worker_id"], "")
    return {
        "before": f'{resolved["worker_name"]} — הערה לשבוע {resolved["sunday_iso"]}: {before or "—"}',
        "after": f'{resolved["worker_name"]} — הערה לשבוע {resolved["sunday_iso"]}: {resolved["notes"] or "—"}',
        "warnings": [],
        "anchor": {"kind": "roster_week", "sunday_iso": resolved["sunday_iso"]},
    }


def _roster_weekly_note_set_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    week = roster_render.get_week(roster, resolved["sunday_iso"])
    notes = dict(week.get("weekly_notes") or {})
    notes[resolved["worker_id"]] = resolved["notes"]
    week = dict(week, weekly_notes=notes)
    roster = roster_render.set_week(roster, resolved["sunday_iso"], week)
    roster_render.save_roster(roster)
    return {"worker_id": resolved["worker_id"], "sunday_iso": resolved["sunday_iso"], "notes": resolved["notes"]}


def _roster_week_clear_validate(params, ctx):
    if ctx is None:
        raise AgentValidationError("אין טבלת משמרות טעונה.")
    date = _parse_roster_date(params.get("date"))
    sunday_iso = roster_render.sunday_of(date).isoformat()
    week_end = datetime.date.fromisoformat(sunday_iso) + datetime.timedelta(days=6)
    if week_end < datetime.date.today():
        raise AgentValidationError("אי אפשר לנקות שבוע שכבר עבר לגמרי.")
    include_notes = bool(params.get("include_notes"))
    return {"sunday_iso": sunday_iso, "include_notes": include_notes}


def _roster_week_clear_preview(resolved, ctx):
    roster = ctx
    before_text = roster_render.render_week_text(roster, resolved["sunday_iso"])
    notes_suffix = " כולל הערות השבוע" if resolved["include_notes"] else " (הערות השבוע נשארות)"
    return {
        "before": before_text,
        "after": f'(כל השיבוצים לשבוע {resolved["sunday_iso"]} יימחקו{notes_suffix})',
        "warnings": ["פעולה בלתי הפיכה על שבוע שלם"],
        "anchor": {"kind": "roster_week", "sunday_iso": resolved["sunday_iso"]},
    }


def _roster_week_clear_apply(resolved):
    roster = roster_render.load_roster()
    if roster is None:
        raise ValueError("טבלת המשמרות כבר לא קיימת — נסח את הבקשה מחדש.")
    week = {"status": "draft", "weekly_notes": {}, "assignments": {}, "solver_notes": [], "unfilled": [], "conflicts": []}
    if not resolved["include_notes"]:
        existing = roster_render.get_week(roster, resolved["sunday_iso"])
        week["weekly_notes"] = dict(existing.get("weekly_notes") or {})
    roster = roster_render.set_week(roster, resolved["sunday_iso"], week)
    roster_render.save_roster(roster)
    return {"sunday_iso": resolved["sunday_iso"]}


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


# ============================================================
# Registry
#
# Context wiring removed 2026-08-25 (Phase 0): every action's live context
# comes from agent_tools.context_for_action / ACTION_NAMESPACE, which
# reimplements this against agent_context's public API independently of
# this registry. The (context=, context_render=) kwargs and the _ctx_*/
# _render_*_ctx helpers that used to sit here were never called by
# anything — see agent_tools.py's module docstring (~:18-39) for why the
# duplication was a real hazard (it already caused one misdiagnosis).
# ============================================================

ACTIONS = {
    "notice_create": Action(
        id="notice_create", label="הודעות מיוחדות", section="special",
        description="לפרסם הודעה זמנית/חריגה חדשה (סגירת מתקן, אירוע, הנחיית חירום)",
        examples=["תכתוב הודעה שהבריכה סגורה מחר לתחזוקה"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("text", "str", True, "תוכן ההודעה בעברית, משפט ברור ומלא — תאריך מוחלט בפועל (למשל \"ביום חמישי, 21.08\"), לעולם לא \"מחר\"/\"היום\""),
            ("expires_on", "str", False, "תאריך תפוגה בפורמט YYYY-MM-DD — ההודעה תושבת אוטומטית אחריו. חובה כשההודעה מתייחסת לתאריך/תקופה מוגבלים"),
        ],
        validate=_notice_create_validate, preview=_notice_create_preview, apply=_notice_create_apply,
        needs_rebuild=True, destructive=False,
    ),
    "notice_update_text": Action(
        id="notice_update_text", label="הודעות מיוחדות", section="special",
        description="לעדכן את הנוסח של הודעה קיימת",
        examples=["תעדכן את ההודעה על הבריכה שהיא סגורה עד יום ראשון"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[("notice_index", "int", True, "אינדקס ההודעה מהרשימה")],
        validate=_notice_delete_validate, preview=_notice_delete_preview, apply=_notice_delete_apply,
        needs_rebuild=True, destructive=True,
    ),
    "notice_set_expiry": Action(
        id="notice_set_expiry", label="הודעות מיוחדות", section="special",
        description="לקבוע או לבטל תאריך תפוגה להודעה קיימת — ההודעה תושבת אוטומטית אחרי התאריך, בלי למחוק אותה",
        examples=["תשבית את ההודעה על הבריכה אחרי יום חמישי הקרוב", "תבטל את תאריך התפוגה של ההודעה על מגרשי הטניס"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("item_index", "int", True, "אינדקס הפריט מהרשימה"),
            ("price", "str", True, "המחיר החדש, ספרות בלבד"),
            ("discounted", "str", False, 'מחיר מוזל חדש, ספרות בלבד; מחרוזת ריקה ("") מבטלת הנחה קיימת; לא לציין כדי להשאיר ללא שינוי'),
            ("label", "str", False, "תווית מעודכנת לפריט, אם משנים אותה — לא לציין כדי להשאיר כפי שהיא"),
        ],
        validate=_kb_price_set_validate, preview=_kb_price_set_preview, apply=_kb_price_set_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_hours_set": Action(
        id="kb_hours_set", label="מאגר ידע", section="kb",
        description="לעדכן שעות פעילות קבועות (למשל שעות חדר כושר ביום שישי)",
        examples=["שעות חדר הכושר בשישי יהיו 6:00-16:00", "שעות החדכ בשישי יהיו 6:00-16:00"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("item_index", "int", True, "אינדקס פריט השעות מהרשימה"),
            ("value", "str", True, "השעות החדשות, בפורמט HH:MM-HH:MM"),
            ("label", "str", False, "תווית מעודכנת לפריט, אם משנים אותה — לא לציין כדי להשאיר כפי שהיא"),
        ],
        validate=_kb_hours_set_validate, preview=_kb_hours_set_preview, apply=_kb_hours_set_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_text_set": Action(
        id="kb_text_set", label="מאגר ידע", section="kb",
        description="לתקן/לעדכן כלל או משפט קיים במאגר הידע (מדיניות, נהלים וכד')",
        examples=["תתקן את הכלל על גיל מינימלי בחדר כושר ל-16", "תעדכן בחדכ שהכניסה מגיל 14"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("item_index", "int", True, "אינדקס השורה מהרשימה"),
            ("text", "str", True, "הנוסח המעודכן"),
        ],
        validate=_kb_text_set_validate, preview=_kb_text_set_preview, apply=_kb_text_set_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_item_add": Action(
        id="kb_item_add", label="מאגר ידע", section="kb",
        description="להוסיף פריט חדש לסעיף קיים במאגר הידע — כלל/שורת טקסט (ברירת מחדל), או פריט מחיר/שעות/מחיר מדורג לפי type",
        examples=["תוסיף לכללי הבריכה שחובה כובע ים", "תוסיף פריט מחיר חדש: כניסת אורח, 60 שקל"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("section_index", "int", True, "אינדקס הסעיף מהרשימה"),
            ("type", "enum(text|hours|price|tiered_price)", False, "סוג הפריט להוספה — ברירת מחדל text"),
            ("text", "str", False, "תוכן השורה — נדרש כש-type=text"),
            ("label", "str", False, "תווית הפריט — נדרש עבור hours/price/tiered_price"),
            ("value", "str", False, "שעות בפורמט HH:MM-HH:MM — נדרש כש-type=hours"),
            ("price", "str", False, "מחיר, ספרות בלבד — נדרש כש-type=price"),
            ("discounted", "str", False, "מחיר מוזל, ספרות בלבד — אופציונלי עבור type=price"),
            ("base", "int", False, "מחיר בסיס — נדרש כש-type=tiered_price"),
            ("unit_price", "int", False, "תוספת מחיר ליחידה — נדרש כש-type=tiered_price"),
            ("min_units", "int", False, "מספר יחידות מינימלי — נדרש כש-type=tiered_price"),
            ("max_units", "int", False, "מספר יחידות מקסימלי — נדרש כש-type=tiered_price"),
            ("unit_label_singular", "str", False, "יחידת מידה ליחיד (למשל \"חודש\") — נדרש כש-type=tiered_price"),
            ("unit_label_plural", "str", False, "יחידת מידה לרבים (למשל \"חודשים\") — נדרש כש-type=tiered_price"),
        ],
        validate=_kb_item_add_validate, preview=_kb_item_add_preview, apply=_kb_item_add_apply,
        needs_rebuild=True, destructive=False,
    ),
    "kb_section_header_set": Action(
        id="kb_section_header_set", label="מאגר ידע", section="kb",
        description="לשנות את הכותרת של סעיף קיים במאגר הידע — כברירת מחדל מחליף את כל הכותרות בכותרת אחת; header_index משנה רק שורת כותרת ספציפית בסעיף עם כמה שורות כותרת",
        examples=["תשנה את הכותרת של סעיף המחירון ל'מחירון 2026'", "תעדכן את כותרת נהלי הבריכה"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("section_index", "int", True, "אינדקס הסעיף מהרשימה"),
            ("header", "str", True, "הכותרת החדשה"),
            ("header_index", "int", False, "אינדקס שורת הכותרת הספציפית לשינוי (0=הראשונה) — לא לציין כדי להחליף את כל הכותרות בכותרת אחת"),
        ],
        validate=_kb_section_header_set_validate, preview=_kb_section_header_set_preview,
        apply=_kb_section_header_set_apply, needs_rebuild=True, destructive=False,
    ),
    "kb_section_add": Action(
        id="kb_section_add", label="מאגר ידע", section="kb",
        description="להוסיף קטגוריה (סעיף) חדשה וריקה תחת נושא קיים במאגר הידע",
        examples=["תוסיף קטגוריה חדשה בבריכה בשם 'חוגי שחייה'", "תפתח סעיף חדש בחדר כושר לציוד אישי"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[("section_index", "int", True, "אינדקס הסעיף למחיקה מהרשימה")],
        validate=_kb_section_delete_validate, preview=_kb_section_delete_preview,
        apply=_kb_section_delete_apply, needs_rebuild=True, destructive=True,
    ),
    "kb_item_delete": Action(
        id="kb_item_delete", label="מאגר ידע", section="kb",
        description="למחוק פריט קיים (מחיר, שעות, או שורת מדיניות) ממאגר הידע",
        examples=["תמחק את הסעיף על הנחת חייל בחדר כושר", "תוריד את ההנחה לחיילים במכון"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[("item_index", "int", True, "אינדקס הפריט מהרשימה")],
        validate=_kb_item_delete_validate, preview=_kb_item_delete_preview, apply=_kb_item_delete_apply,
        needs_rebuild=True, destructive=True,
    ),
    "schedule_day_set": Action(
        id="schedule_day_set", label="טבלת שעות חודשית", section="hours",
        description="לקבוע חריגה/סגירה ליום ספציפי בלוח הזמנים הטעון (נשמר כטיוטה)",
        examples=["המרכז סגור ב-12 בספטמבר, ראש השנה", "ב-6.9 בבריכה תהיה רחצה נפרדת לנשים 13:00-15:00"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD")],
        validate=_schedule_day_reset_validate, preview=_schedule_day_reset_preview, apply=_schedule_day_reset_apply,
        needs_rebuild=False, destructive=False, gated=False,
    ),
    "schedule_weekly_default_set": Action(
        id="schedule_weekly_default_set", label="טבלת שעות חודשית", section="hours",
        description="לעדכן את שעות/אירועי ברירת המחדל השבועיים ליום קבוע (לא חריגה חד-פעמית)",
        examples=["שעות ברירת המחדל בימי שישי יהיו בריכה 6:00-17:00", "בכל יום שני יש אירובי מים 7:00-7:45"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("weekday_name", "enum(ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת)", True, "שם היום בעברית"),
            ("pool", "str", False, "שעות בריכה, פורמט HH:MM-HH:MM"),
            ("gym", "str", False, "שעות חדר כושר, פורמט HH:MM-HH:MM"),
            ("events", "str", False, 'אירועים קבועים ליום זה, פורמט "שם HH:MM-HH:MM; שם HH:MM-HH:MM" — לא מצוין משאיר ללא שינוי'),
            ("separate", "str", False, 'רחצה נפרדת קבועה ליום זה (שבוע א׳ אם יש חילופי שבועות) — לא מצוין משאיר ללא שינוי'),
            ("separate_b", "str", False, "רחצה נפרדת לשבוע ב׳ החלופי, אם יש חילופי שבועות ליום זה — לא מצוין משאיר ללא שינוי"),
            ("announcements", "str", False, "הודעות קבועות ליום זה — לא מצוין משאיר ללא שינוי"),
            ("month_key", "str", False, "חודש היעד, פורמט YYYY-MM — ברירת מחדל: החודש הנוכחי"),
        ],
        validate=_schedule_weekly_default_set_validate, preview=_schedule_weekly_default_set_preview,
        apply=_schedule_weekly_default_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "schedule_day_entry_set": Action(
        id="schedule_day_entry_set", label="טבלת שעות חודשית", section="hours",
        description="להוסיף/להחליף אירועים, רחצה נפרדת, או הודעות ליום ספציפי בקטגוריה אחת בלבד (נשמר כטיוטה) — מתאים כשמדובר רק בקטגוריה אחת, בלי לגעת בקטגוריות האחרות של אותו יום",
        examples=["תוסיף אירובי מים ביום שני 7:30-8:15", "בשישי הקרוב אין רחצה נפרדת"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("month_key", "str", False, "חודש לפרסום, פורמט YYYY-MM — ברירת מחדל: החודש הנוכחי"),
        ],
        validate=_schedule_publish_validate, preview=_schedule_publish_preview, apply=_schedule_publish_apply,
        needs_rebuild=True, destructive=False,
    ),
    "schedule_toggle_alternation": Action(
        id="schedule_toggle_alternation", label="טבלת שעות חודשית", section="hours",
        description="להחליף איזה שבוע (א׳/ב׳) פעיל לרחצה נפרדת מתחלפת בחודש — אותה פעולה שמפעיל כפתור החילוף בלוח השעות",
        examples=["תהפוך את השבועות המתחלפים לרחצה נפרדת"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[("month_key", "str", False, "חודש היעד, פורמט YYYY-MM — ברירת מחדל: החודש הנוכחי")],
        validate=_schedule_toggle_alternation_validate, preview=_schedule_toggle_alternation_preview,
        apply=_schedule_toggle_alternation_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "complaint_resolve": Action(
        id="complaint_resolve", label="פניות ציבור", section="complaints",
        description="לסמן פנייה אחת או כמה פניות כטופלו",
        examples=["תסגור את הפנייה על המים הקרים, טופל", "התלונה של יוסי על החדכ טופלה", "תסמן כטופלו את כל הפניות שמצאת"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("indices", "str", True, "אינדקס אחד או כמה, מופרדים בפסיק (למשל \"5\" או \"0,3,7\") — רק פניות שהוצגו בתוצאות search_complaints"),
            ("customer_name", "str", False, "שם הלקוח, כפי שמופיע ברשימה — חובה רק כשמצוין אינדקס יחיד, לאימות שזו אכן הפנייה הנכונה"),
            ("resolution_note", "str", False, "תיאור קצר של אופן הטיפול"),
        ],
        validate=_complaint_resolve_validate, preview=_complaint_resolve_preview, apply=_complaint_resolve_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_update": Action(
        id="complaint_update", label="פניות ציבור", section="complaints",
        description=(
            "לעדכן שדה אחד או כמה בפנייה אחת או כמה פניות בבת אחת — כולל להעביר לטיפול, לתקן פרטי לקוח/תוכן/תחום, "
            "או לפתוח מחדש פנייה סגורה (resolution=\"\" מוחק את אופן הטיפול ופותח אותה מחדש)."
        ),
        examples=[
            "תעביר את הפנייה של מאיה נוח לטיפול הקבלה", "תתקן את הפירוט בפנייה של דנה — היא התלוננה על המקלחות",
            "תפתח מחדש את הפנייה של יוסי, לא באמת טופל",
        ],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("indices", "str", True, "אינדקס אחד או כמה, מופרדים בפסיק — רק פניות שהוצגו בתוצאות search_complaints"),
            ("customer_name", "str", False, "שם הלקוח, כפי שמופיע ברשימה — חובה רק כשמצוין אינדקס יחיד, לאימות שזו אכן הפנייה הנכונה"),
            ("new_customer_name", "str", False, "שם לקוח מתוקן, אם משנים אותו"),
            ("customer_id", "str", False, "מספר לקוח/ת.ז מתוקן"),
            ("customer_phone", "str", False, "טלפון מתוקן"),
            ("logged_by", "str", False, "מי רשם/ה את הפנייה, אם משנים"),
            ("details", "str", False, "תיאור/פירוט הפנייה המעודכן"),
            ("topic", 'enum(חד"כ|בריכה|אחר)', False, "תחום מעודכן"),
            ("assigned_to", "str", False, "למי הפנייה מועברת לטיפול"),
            ("handled_by", "str", False, "מי טיפל בפועל"),
            ("resolution", "str", False, "אופן הטיפול — מחרוזת ריקה מוחקת ופותחת את הפנייה מחדש"),
            ("resolved_date", "str", False, "תאריך הטיפול, פורמט DD/MM"),
        ],
        validate=_complaint_update_validate, preview=_complaint_update_preview, apply=_complaint_update_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_delete": Action(
        id="complaint_delete", label="פניות ציבור", section="complaints",
        description="למחוק פנייה אחת או כמה פניות לצמיתות מהגיליון (מגובה בתיעוד נסתר לפני המחיקה) — פעולה בלתי הפיכה, שונה מ\"טופל\"/\"נדחה\"",
        examples=["תמחק את הפנייה הזאת", "תמחק את כל הפניות מהחודש שעבר שהועברו לברוך"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("indices", "str", True, "אינדקס אחד או כמה, מופרדים בפסיק — רק פניות שהוצגו בתוצאות search_complaints"),
            ("customer_name", "str", False, "שם הלקוח, כפי שמופיע ברשימה — חובה רק כשמצוין אינדקס יחיד, לאימות שזו אכן הפנייה הנכונה"),
        ],
        validate=_complaint_delete_validate, preview=_complaint_delete_preview, apply=_complaint_delete_apply,
        needs_rebuild=False, destructive=True,
    ),
    "complaint_duplicate": Action(
        id="complaint_duplicate", label="פניות ציבור", section="complaints",
        description="לשכפל פנייה קיימת לתאריך/חודש אחר — יוצר פנייה חדשה פתוחה עם אותם פרטי לקוח ותוכן, בלי להעתיק מצב טיפול קיים",
        examples=["תשכפל את הפנייה של יוסי ל-15 בספטמבר"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("complaint_index", "int", True, "אינדקס הפנייה המקורית מהרשימה"),
            ("customer_name", "str", True, "שם הלקוח של הפנייה, כפי שמופיע ברשימה — לאימות שזו אכן הפנייה הנכונה"),
            ("new_date", "str", True, "התאריך החדש לשכפול, פורמט YYYY-MM-DD"),
        ],
        validate=_complaint_duplicate_validate, preview=_complaint_duplicate_preview, apply=_complaint_duplicate_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_create": Action(
        id="complaint_create", label="פניות ציבור", section="complaints",
        description="לפתוח/לרשום פנייה חדשה שאינה קיימת עדיין — לא לשימוש על פנייה קיימת",
        examples=["תפתח פנייה ליוסי כהן, 054-1234567, מבקש לבטל מנוי", "תרשום תלונה חדשה על התור הארוך בקבלה"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("customer_name", "str", True, "שם הלקוח"),
            ("customer_phone", "str", False, "מספר טלפון הלקוח, אם ידוע"),
            ("customer_id", "str", False, "מספר לקוח או ת.ז, אם צוין"),
            ("details", "str", True, "תיאור הפנייה"),
            ("topic", 'enum(חד"כ|בריכה|אחר)', False, 'תחום הפנייה — ברירת מחדל "אחר"'),
            ("date", "str", False, "תאריך הפנייה בפורמט YYYY-MM-DD — ברירת מחדל היום"),
            ("logged_by", "str", False, 'מי רשם/ה את הפנייה — ברירת מחדל "קבלה"'),
            ("assigned_to", "str", False, "למי הפנייה מועברת לטיפול כבר בפתיחה, אם ידוע"),
        ],
        validate=_complaint_create_validate, preview=_complaint_create_preview, apply=_complaint_create_apply,
        needs_rebuild=False, destructive=False,
    ),
    "complaint_color_rows": Action(
        id="complaint_color_rows", label="פניות ציבור", section="complaints",
        description="לצבוע פנייה אחת או כמה פניות ספציפיות מהחודש הנוכחי בצבע, לפי שיפוט חופשי (למשל מי שהועבר לגורם מסוים)",
        examples=["תצבע את הפנייה של דנה בכתום", "תסמן בירוק את הפנייה על הבריכה ואת זו על המקלחות"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("date", "str", True, "תאריך מלא בפורמט YYYY-MM-DD, בתוך השבוע לשיבוץ"),
            ("answers", "str", False, 'הבהרות שהצוות נתן לשאלות קודמות מהכלי הזה, פורמט "שאלה|תשובה", זוגות מופרדים ב-;; — לא לציין בפעם הראשונה'),
        ],
        validate=_roster_generate_week_validate, preview=_roster_generate_week_preview,
        apply=_roster_generate_week_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_swap": Action(
        id="roster_swap", label="משמרות קבלה", section="shifts",
        description="להחליף בין המשמרות של שני עובדים באותו יום",
        examples=["תחליף בין נתן לדביר ביום רביעי", "תחליף את המשמרות של איתי ומאיה בשבת"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("worker_name", "str", True, "שם העובד/ת"),
            ("notes", "str", True, "הטקסט המלא והמעודכן של ההעדפות הקבועות (מחליף את הקיים, לא מוסיף שורה)"),
        ],
        validate=_roster_worker_note_set_validate, preview=_roster_worker_note_set_preview,
        apply=_roster_worker_note_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_weekly_note_set": Action(
        id="roster_weekly_note_set", label="משמרות קבלה", section="shifts",
        description='לעדכן את ההערה של עובד/ת לשבוע ספציפי בלבד (זמינות חד-פעמית לשבוע הזה) — שונה מהעדפות קבועות',
        examples=['תוסיף לנתן הערה שהשבוע הוא לא יכול ביום שלישי', 'תעדכן שודים בשבוע הבא בחופש'],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("worker_name", "str", True, "שם העובד/ת"),
            ("date", "str", True, "תאריך כלשהו בשבוע הרלוונטי, פורמט YYYY-MM-DD"),
            ("notes", "str", True, "טקסט ההערה לשבוע זה (מחליף את הקיים לאותו שבוע, לא מוסיף שורה)"),
        ],
        validate=_roster_weekly_note_set_validate, preview=_roster_weekly_note_set_preview,
        apply=_roster_weekly_note_set_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_week_clear": Action(
        id="roster_week_clear", label="משמרות קבלה", section="shifts",
        description="לנקות את כל השיבוצים בשבוע שלם בבת אחת (פעולה בלתי הפיכה)",
        examples=["תנקה את כל השיבוצים של השבוע הבא, נתחיל מחדש"],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[
            ("date", "str", True, "תאריך כלשהו בשבוע לניקוי, פורמט YYYY-MM-DD"),
            ("include_notes", "bool", False, "האם למחוק גם את הערות השבוע (ברירת מחדל: לא, רק שיבוצים)"),
        ],
        validate=_roster_week_clear_validate, preview=_roster_week_clear_preview,
        apply=_roster_week_clear_apply, needs_rebuild=False, destructive=True,
    ),
    "roster_rule_add": Action(
        id="roster_rule_add", label="משמרות קבלה", section="shifts",
        description=(
            "להוסיף כלל/הנחיה כללית חדשה לשיבוץ משמרות — מדיניות של המנהל/ת שלא שייכת לעובד/ת "
            "ספציפי/ת אחד/ת, כולל כללים בין שני עובדים (למשל \"לא לשבץ את דנה ומאיה יחד\"). "
            "לא מתאים לבקשה על ההעדפות הקבועות של עובד/ת בודד/ת (למשל \"איתי מעדיף בקרים\") — "
            "לזה יש כלי נפרד שמעדכן את הפרופיל הקבוע של אותו/ה עובד/ת."
        ),
        examples=['תוסיף הנחיה שלא לשבץ את דנה ומאיה יחד', 'תוסיף כלל שביום שישי צריך תמיד מישהו עם ניסיון'],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
        fields=[("text", "str", True, "תוכן הכלל, משפט אחד")],
        validate=_roster_rule_add_validate, preview=_roster_rule_add_preview,
        apply=_roster_rule_add_apply, needs_rebuild=False, destructive=False, gated=False,
    ),
    "roster_rule_set": Action(
        id="roster_rule_set", label="משמרות קבלה", section="shifts",
        description="לערוך כלל קיים מתוך רשימת ההנחיות הכלליות לשיבוץ משמרות",
        examples=['תעדכן את הכלל על דנה ומאיה שזה רק בימי שישי', 'תשנה את הכלל הראשון בהנחיות הכלליות'],
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
        # context wiring removed 2026-08-25 (Phase 0) - dead, see agent_tools.context_for_action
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
