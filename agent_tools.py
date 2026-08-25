"""
agent_tools.py

Bridges agent_actions.ACTIONS (the existing validate/preview/apply registry)
and agent_context.py's read-only data builders to llm_providers.tool_chat's
native function-calling contract. Two tool families:

- WRITE tools: one per agent_actions.Action, JSON-Schema-generated from its
  `fields` — no changes to agent_actions.py needed for this. Calling one
  runs validate() -> preview(); agent.py's loop decides gate-vs-apply from
  the action's `gated` flag.
- READ tools: thin wrappers over agent_context.py's data builders, letting
  the model look things up mid-reasoning instead of being handed one
  pre-chosen context by a router (the old design's core limitation). "Consult
  me about shifts" becomes: the model calls get_roster(), reads it, replies —
  not a hand-built intent bucket.

Context resolution for write tools, at dispatch time (see context_for_action
below), splits into three cases:

1. context=None (complaint_create, complaint_color_rule) — no context needed.
2. A *fresh* rebuild directly from agent_context/roster_render/sheets_write,
   ignoring session state entirely. Covers every namespace where an index
   into the shown list is either absent (schedule, roster — raw dicts, no
   indices) or unrestricted (allowed=None: any in-range index is accepted
   because the FULL list was the one built, not a subset — kb_price,
   kb_hours, kb_sections, kb_topics, notices, complaints_month, roster_rules,
   complaint_color_clear). Staleness is still caught at apply() time by each
   action's own fingerprint/existence check.
3. A *session-stamped* subset (kb_text, kb_any, complaints) — the three
   namespaces built via agent_context.shortlist(), where `allowed` really is
   a restricted subset of a larger corpus. These require the model to have
   actually called the matching read tool (search_kb / search_complaints) in
   this session first — that's the port of the old design's "was this index
   actually shown" guarantee (agent_actions._require_index), now keyed by a
   read-tool call instead of a single pre-chosen router context. Repeated
   searches accumulate (union) rather than replace, since indices are stable
   across calls (see agent_context.py's module docstring) — a result shown
   by an earlier search stays valid even after a second, different search.
"""

import datetime
import os

import agent_actions
import agent_context
import complaint_colors
import drive_sync
import kb_render
import notices_render
import roster_render
import schedule_render
import sheets_write

# ============================================================
# Write tools — JSON Schema generated from agent_actions.ACTIONS
# ============================================================

_TYPE_MAP = {"str": "string", "int": "integer", "bool": "boolean"}


def _field_schema(type_str):
    if type_str.startswith("enum(") and type_str.endswith(")"):
        return {"type": "string", "enum": type_str[5:-1].split("|")}
    return {"type": _TYPE_MAP.get(type_str, "string")}


def _action_tool_schema(action):
    properties, required = {}, []
    for name, typ, req, hint in action.fields:
        schema = _field_schema(typ)
        schema["description"] = hint
        properties[name] = schema
        if req:
            required.append(name)
    description = action.description
    if action.examples:
        description += " לדוגמה: " + " / ".join(f'"{ex}"' for ex in action.examples)
    return {
        "name": action.id,
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }


WRITE_TOOL_SCHEMAS = {a.id: _action_tool_schema(a) for a in agent_actions.ACTIONS.values()}

# action id -> namespace name, or None for context=None actions. Mirrors
# agent_actions.ACTIONS' own `context=` wiring 1:1 — see that module's
# registry for the source of truth this was built from.
ACTION_NAMESPACE = {
    "notice_create": "notices",
    "notice_update_text": "notices",
    "notice_set_active": "notices",
    "notice_delete": "notices",
    "notice_set_expiry": "notices",
    "kb_price_set": "kb_price",
    "kb_hours_set": "kb_hours",
    "kb_text_set": "kb_text",
    "kb_text_add": "kb_sections",
    "kb_section_header_set": "kb_sections",
    "kb_section_add": "kb_topics",
    "kb_section_delete": "kb_sections",
    "kb_item_delete": "kb_any",
    "schedule_day_set": "schedule",
    "schedule_day_reset": "schedule",
    "schedule_weekly_default_set": "schedule",
    "schedule_day_entry_set": "schedule",
    "schedule_publish": "schedule",
    "complaint_assign": "complaints",
    "complaint_resolve": "complaints",
    "complaint_dismiss": "complaints",
    "complaint_edit_details": "complaints",
    "complaint_create": None,
    "complaint_color_rows": "complaints_month",
    "complaint_color_rule": None,
    "complaint_color_clear": "complaint_color_clear",
    "roster_cell_set": "roster",
    "roster_cell_clear": "roster",
    "roster_swap": "roster",
    "roster_worker_note_set": "roster",
    "roster_rule_add": "roster",
    "roster_generate_week": "roster",
    "roster_rule_set": "roster_rules",
    "roster_rule_delete": "roster_rules",
}

# Registering an action in agent_actions.ACTIONS but forgetting it here used
# to fail *silently and misleadingly*: .get() returned None, which is the
# legitimate encoding for "this action needs no context," so the action's own
# validate() received ctx=None and raised its generic "no data loaded" error.
# That reads like broken/missing DATA to whoever sees it (staff and model
# alike) when the truth is a missing line in this dict — it cost a real
# misdiagnosis on 2026-08-24. A missing key is always a wiring bug, never a
# valid state, so fail loudly at import instead of at some later chat turn.
_UNMAPPED_ACTIONS = set(agent_actions.ACTIONS) - set(ACTION_NAMESPACE)
if _UNMAPPED_ACTIONS:
    raise RuntimeError(
        "agent_tools.ACTION_NAMESPACE is missing entries for: "
        + ", ".join(sorted(_UNMAPPED_ACTIONS))
        + ". Every action in agent_actions.ACTIONS needs a namespace here "
        "(or an explicit None for a context-free action)."
    )

# Namespaces built via agent_context.shortlist() — the only ones where
# `allowed` is a real subset, so the only ones that require a prior
# matching read-tool call in this session rather than a fresh rebuild.
_SHORTLISTED_NAMESPACES = {"kb_text", "kb_any", "complaints"}

_SHORTLISTED_HINT = {
    "kb_text": 'יש לחפש קודם עם search_kb (kind="text" או "any") לפני עריכת פריט טקסט.',
    "kb_any": 'יש לחפש קודם עם search_kb (kind="any") לפני מחיקת פריט.',
    "complaints": "יש לחפש קודם עם search_complaints לפני פעולה על פנייה.",
}


def _complaints_month_entries():
    """Every complaint in the current month, open or closed, reindexed
    0..N-1 over just this subset — same shape agent_actions._ctx_complaints_
    current_month_full built, reimplemented here against agent_context's
    public API rather than reaching into agent_actions' private helpers."""
    all_c = agent_context.complaints(open_only=False)
    current_tab = sheets_write.current_tab()
    entries = [c for c in all_c if c["tab"] == current_tab]
    for i, c in enumerate(entries):
        c["index"] = i
    return entries


def _fresh_context(namespace):
    if namespace == "notices":
        return agent_context.notices(), None
    if namespace == "kb_price":
        return agent_context.kb_items(kind="price"), None
    if namespace == "kb_hours":
        return agent_context.kb_items(kind="hours"), None
    if namespace == "kb_sections":
        return agent_context.kb_sections(), None
    if namespace == "kb_topics":
        return agent_context.kb_topics(), None
    if namespace == "schedule":
        return agent_context.schedule_summary()
    if namespace == "complaints_month":
        entries = _complaints_month_entries()
        return entries, {c["index"] for c in entries}
    if namespace == "complaint_color_clear":
        entries = _complaints_month_entries()
        return {"entries": entries, "allowed": {c["index"] for c in entries}, "rules": complaint_colors.load()["rules"]}
    if namespace == "roster":
        return roster_render.load_roster()
    if namespace == "roster_rules":
        roster = roster_render.load_roster()
        rules = roster.get("general_instructions") or [] if roster else []
        return [{"index": i, "text": r} for i, r in enumerate(rules)], None
    raise KeyError(f"unknown namespace: {namespace}")


def context_for_action(action_id, session):
    """Resolves the ctx a write tool's validate()/preview() needs, per the
    three cases in this module's docstring. Raises AgentValidationError
    (same type validate() itself raises) for a shortlisted namespace with no
    matching prior read-tool call — the loop turns that into a tool-result
    error exactly like any other validation failure, so the model just calls
    the read tool and retries rather than hitting a dead end."""
    namespace = ACTION_NAMESPACE.get(action_id)
    if namespace is None:
        return None
    if namespace not in _SHORTLISTED_NAMESPACES:
        return _fresh_context(namespace)
    shown = session.setdefault("shown", {}).get(namespace)
    if shown is None:
        raise agent_actions.AgentValidationError(_SHORTLISTED_HINT[namespace])
    return shown


def _merge_shown(session, namespace, entries, allowed):
    """Accumulates a shortlist() result into session["shown"][namespace] —
    union of entries (deduped by index) and allowed indices, so a second,
    differently-worded search doesn't invalidate what an earlier search
    already showed the model."""
    store = session.setdefault("shown", {})
    prev = store.get(namespace)
    if prev is None:
        store[namespace] = (entries, set(allowed))
        return
    prev_entries, prev_allowed = prev
    seen = {e["index"] for e in prev_entries}
    merged_entries = list(prev_entries) + [e for e in entries if e["index"] not in seen]
    store[namespace] = (merged_entries, prev_allowed | set(allowed))


# ============================================================
# Read tools
# ============================================================

_HOW_IT_WORKS = """איך המערכת עובדת (עובדות קבועות, לשימוש בהסברים):
- עריכת מאגר הידע (עמוד "מאגר ידע", עריכה ידנית) — משתנה מיידית עם השמירה, הבוט הציבורי מתעדכן מיד.
- הודעות מיוחדות — משתנות מיידית עם היצירה/העדכון, ללא צורך בפרסום נפרד.
- טבלת שעות חודשית — כל שינוי (כולל דרך סוכן ה-AI) נשמר כטיוטה בלבד; הבוט הציבורי לא רואה אותו עד לחיצה על "פרסם" בעמוד הטבלה.
- סוכן ה-AI (הצ'אט הזה) כותב שינויים בפעולות "בטוחות" (לוח זמנים בטיוטה, משמרות, צביעת פניות) ישירות; שינויים שמשפיעים על מה שהבוט הציבורי או פניות אמיתיות מציגים (מאגר ידע, הודעות, טבלת שעות בפרסום, כתיבה לגיליון הפניות) מוצגים כהצעה לאישור ידני של הצוות לפני שהם נכתבים בפועל.
- הבוט הציבורי (טלגרם) קורא מקובץ מאגר ידע מקומי שמתעדכן אוטומטית מהמקורות הנ"ל; אין לו תלות ישירה בדפדפן הזה."""


def _render_system_status():
    """Best-effort, honest snapshot of real content state — counts and
    facts only, never inferred process health. Each source is independently
    wrapped so one failing lookup just drops that line. Ported unchanged
    from agent.py's prior implementation."""
    lines = []
    try:
        kb = kb_render.load_kb()
        topics = kb.get("topics", []) if kb else []
        items = sum(len(s.get("items", [])) for t in topics for s in t.get("sections", []))
        lines.append(f"מאגר ידע: {len(topics)} נושאים, {items} פריטים.")
    except Exception:
        pass
    try:
        notices = notices_render.load_swept()
        active = [n for n in notices if n.get("active")]
        lines.append(f"הודעות מיוחדות: {len(active)} פעילות מתוך {len(notices)} בסה\"כ.")
        for n in active[:5]:
            lines.append(f'  - {n.get("text", "")}')
    except Exception:
        pass
    try:
        complaints = sheets_write.get_complaints()
        open_count = sum(1 for c in complaints if not c.get("resolution"))
        lines.append(f"פניות ציבור: {open_count} פתוחות מתוך {len(complaints)}.")
    except Exception:
        pass
    try:
        book = schedule_render.load_book()
        months = book.get("months", {})
        published_keys = set(book.get("published") or [])
        if months:
            parts = []
            for key, month in sorted(months.items()):
                exceptions = len(month.get("exceptions", {}))
                tag = " — מפורסם אצל הבוט כרגע" if key in published_keys else " — טיוטה, עדיין לא פורסם"
                parts.append(
                    f'{month.get("hebrew_month")} {month.get("year")} '
                    f'({month.get("start_date")} עד {month.get("end_date")}), {exceptions} חריגות{tag}'
                )
            lines.append("טבלת שעות — לוחות טעונים:\n  " + "\n  ".join(parts))
        else:
            lines.append("טבלת שעות: אין לוח זמנים טעון.")
    except Exception:
        pass
    try:
        if os.path.exists(drive_sync.STATE_FILE):
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(drive_sync.STATE_FILE))
            lines.append(f'סנכרון אחרון מול Drive (לפי חותמת הקובץ): {mtime.strftime("%d.%m.%Y %H:%M")}.')
    except Exception:
        pass
    try:
        roster = roster_render.load_roster()
        if roster:
            active = sum(1 for w in roster["workers"] if w.get("active", True))
            rule_count = len(roster.get("general_instructions") or [])
            gi = f"{rule_count} הנחיות כלליות מוגדרות" if rule_count else "אין הנחיות כלליות"
            lines.append(f'משמרות קבלה: {active} עובדים פעילים מתוך {len(roster["workers"])}. {gi}.')
    except Exception:
        pass
    return "מצב נוכחי (עובדתי, נכון לרגע זה):\n" + ("\n".join(lines) if lines else "(לא זמין מידע נוסף כרגע)")


def _render_roster_snapshot():
    """Workers/rules/shift-slot reference plus the current+next week grids —
    what get_roster() hands the model to actually consult about shifts,
    ported from agent.py's prior _render_roster_advice_context /
    agent_actions._render_roster_ctx."""
    roster = roster_render.load_roster()
    if roster is None:
        return "אין טבלת משמרות טעונה."
    lines = []
    rules = roster.get("general_instructions") or []
    if rules:
        lines.append("הנחיות כלליות:")
        lines.extend(f"- {r}" for r in rules)
    for w in roster["workers"]:
        if w.get("active", True) and w.get("general_notes"):
            lines.append(f"- {w['name']}: {w['general_notes']}")
    lines.append("משמרות אפשריות: " + ", ".join(f'{s["label"]} ({s["time"]})' for s in roster["shift_slots"]))
    lines.append(
        "מזהי משמרת לפרמטר value בקריאות לכלים בלבד — אסור להזכיר אותם בשיחה עם הצוות, "
        "רק את השם בעברית: " + ", ".join(f'{s["label"]}={s["id"]}' for s in roster["shift_slots"])
    )
    today = datetime.date.today()
    this_sunday = roster_render.sunday_of(today).isoformat()
    next_sunday = roster_render.sunday_of(today + datetime.timedelta(days=7)).isoformat()
    lines.append(roster_render.render_week_text(roster, this_sunday))
    lines.append(roster_render.render_week_text(roster, next_sunday))
    return "\n".join(lines)


def _run_search_kb(args, session):
    query = (args.get("query") or "").strip()
    kind = args.get("kind") or "any"
    if kind == "price":
        entries = agent_context.kb_items(kind="price")
        return {"text": agent_context.render_kb_lines(entries)}
    if kind == "hours":
        entries = agent_context.kb_items(kind="hours")
        return {"text": agent_context.render_kb_lines(entries)}
    kb_kind = None if kind == "any" else "text"
    namespace = "kb_any" if kind == "any" else "kb_text"
    entries, allowed = agent_context.shortlist(
        agent_context.kb_items(kind=kb_kind), query, text_of=agent_context.kb_item_text, k=20
    )
    _merge_shown(session, namespace, entries, allowed)
    return {"text": agent_context.render_kb_lines(entries)}


def _run_list_notices(args, session):
    return {"text": agent_context.render_notice_lines(agent_context.notices())}


def _run_list_kb_sections(args, session):
    return {"text": agent_context.render_kb_section_lines(agent_context.kb_sections())}


def _run_list_kb_topics(args, session):
    return {"text": agent_context.render_kb_topic_lines(agent_context.kb_topics())}


def _run_search_complaints(args, session):
    query = (args.get("query") or "").strip()
    include_closed = bool(args.get("include_closed"))
    entries, allowed = agent_context.shortlist(
        agent_context.complaints(open_only=not include_closed), query,
        text_of=lambda c: f'{c["name"]} {c["details"]}', k=15,
    )
    if not include_closed:
        _merge_shown(session, "complaints", entries, allowed)
    return {"text": agent_context.render_complaint_lines(entries)}


def _run_list_complaint_colors(args, session):
    entries = _complaints_month_entries()
    rows_block = agent_context.render_complaint_lines(entries)
    rules = complaint_colors.load()["rules"]
    rules_block = (
        "\n".join(f'{r["id"]} | "{r["label"]}" — צבע {r["color"]}' for r in rules)
        if rules else "(אין כללי צביעה פעילים)"
    )
    return {"text": f"פניות החודש הנוכחי (לצביעה):\n{rows_block}\n\nכללי צביעה פעילים:\n{rules_block}"}


def _run_get_schedule(args, session):
    return {"text": agent_context.render_schedule_lines(agent_context.schedule_summary())}


def _run_get_roster(args, session):
    return {"text": _render_roster_snapshot()}


def _run_list_roster_rules(args, session):
    roster = roster_render.load_roster()
    rules = roster.get("general_instructions") or [] if roster else []
    if not rules:
        return {"text": "(אין הנחיות כלליות כרגע)"}
    return {"text": "\n".join(f"{i} | {r}" for i, r in enumerate(rules))}


def _run_get_system_status(args, session):
    return {"text": _render_system_status()}


def _run_how_it_works(args, session):
    return {"text": _HOW_IT_WORKS}


READ_TOOL_SCHEMAS = {
    "search_kb": {
        "name": "search_kb",
        "description": "חיפוש במאגר הידע (מחירים, שעות, מדיניות). kind=price/hours מחזיר את כל רשימת הפריטים המובְנים מאותו סוג בלבד (query מתעלם) — לא כל מחיר במאגר הידע נשמר כפריט מחיר נפרד, חלקם (למשל מנוי שנתי במסגרת סעיף משולב) כתובים כטקסט חופשי בתוך סעיף. אם kind=price/hours לא הניב תשובה לשאלה — יש לנסות גם kind=text או any עם מונחי החיפוש הרלוונטיים לפני שאומרים שהמידע לא קיים במאגר.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "מונח חיפוש בעברית (לא נדרש עבור kind=price/hours)"},
                "kind": {"type": "string", "enum": ["price", "hours", "text", "any"], "description": "סוג הפריטים לחיפוש; ברירת מחדל any"},
            },
            "required": ["query"],
        },
    },
    "list_notices": {
        "name": "list_notices", "description": "רשימת כל ההודעות המיוחדות (פעילות ולא פעילות) עם האינדקס שלהן.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "list_kb_sections": {
        "name": "list_kb_sections", "description": "רשימת כל הסעיפים במאגר הידע (נושא + כותרות) — לבחירת יעד להוספת שורה/מחיקת סעיף.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "list_kb_topics": {
        "name": "list_kb_topics", "description": "רשימת כל הנושאים במאגר הידע — לבחירת יעד להוספת סעיף חדש.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "search_complaints": {
        "name": "search_complaints",
        "description": "חיפוש בפניות ציבור. include_closed=true מציג גם פניות שטופלו, אך לא ניתן לפעול (assign/resolve/dismiss/edit) על פנייה שנמצאה כך — לצורך זה יש לחפש שוב בלי include_closed.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "מונח חיפוש (שם לקוח, טלפון, נושא, תוכן)"},
                "include_closed": {"type": "boolean", "description": "האם לכלול גם פניות שטופלו (ברירת מחדל: לא)"},
            },
            "required": ["query"],
        },
    },
    "list_complaint_colors": {
        "name": "list_complaint_colors", "description": "פניות החודש הנוכחי עם האינדקס שלהן, וכללי הצביעה הפעילים — לפני צביעה ידנית או ביטול כלל.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "get_schedule": {
        "name": "get_schedule", "description": "לוח הזמנים (בריכה/חדר כושר) לחודש הנוכחי והבא — ברירות מחדל שבועיות וחריגות.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "get_roster": {
        "name": "get_roster", "description": "טבלת משמרות הקבלה — עובדים, הנחיות כלליות, ושיבוץ השבוע הנוכחי והבא. השתמש/י בזה כדי לייעץ או לענות על שאלות שיבוץ, לא רק לפני שינוי.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "list_roster_rules": {
        "name": "list_roster_rules", "description": "רשימת הכללים הכלליים לשיבוץ עם האינדקס שלהם — לפני עריכה/מחיקה של כלל.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "get_system_status": {
        "name": "get_system_status", "description": "תמונת מצב עובדתית של המערכת כרגע (מספרי פריטים, הודעות פעילות, פניות פתוחות, לוחות טעונים).",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "how_it_works": {
        "name": "how_it_works", "description": "עובדות קבועות על איך המערכת עובדת בפועל (פרסום, אישורים, סנכרון) — לשימוש בהסברים לצוות.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

READ_TOOL_RUNNERS = {
    "search_kb": _run_search_kb,
    "list_notices": _run_list_notices,
    "list_kb_sections": _run_list_kb_sections,
    "list_kb_topics": _run_list_kb_topics,
    "search_complaints": _run_search_complaints,
    "list_complaint_colors": _run_list_complaint_colors,
    "get_schedule": _run_get_schedule,
    "get_roster": _run_get_roster,
    "list_roster_rules": _run_list_roster_rules,
    "get_system_status": _run_get_system_status,
    "how_it_works": _run_how_it_works,
}


def all_tool_schemas():
    return list(READ_TOOL_SCHEMAS.values()) + list(WRITE_TOOL_SCHEMAS.values())


def is_read_tool(name):
    return name in READ_TOOL_RUNNERS


def run_read_tool(name, args, session):
    return READ_TOOL_RUNNERS[name](args or {}, session)
