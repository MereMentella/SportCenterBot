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
   namespaces built via agent_context._shortlist(), where `allowed` really is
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

# action id -> namespace name, or None for a context-free action. This is
# the live source of truth for what context each action's validate()/
# preview() receives — agent_actions.py used to carry a parallel `context=`
# wiring per action, but agent_tools.context_for_action (below) was always
# what actually ran; the dead duplicate was removed 2026-08-25 (Phase 0).
ACTION_NAMESPACE = {
    "notice_create": "notices",
    "notice_update_text": "notices",
    "notice_set_active": "notices",
    "notice_delete": "notices",
    "notice_set_expiry": "notices",
    "kb_price_set": "kb_price",
    "kb_hours_set": "kb_hours",
    "kb_text_set": "kb_text",
    "kb_item_add": "kb_sections",
    "kb_section_header_set": "kb_sections",
    "kb_section_add": "kb_topics",
    "kb_section_delete": "kb_sections",
    "kb_item_delete": "kb_any",
    "schedule_day_set": "schedule",
    "schedule_day_reset": "schedule",
    "schedule_weekly_default_set": "schedule",
    "schedule_day_entry_set": "schedule",
    "schedule_publish": "schedule",
    "schedule_toggle_alternation": "schedule",
    "complaint_resolve": "complaints",
    "complaint_update": "complaints",
    "complaint_delete": "complaints",
    "complaint_duplicate": "complaints",
    "complaint_create": None,
    "complaint_color_rows": "complaints_month",
    "complaint_color_rule": None,
    "complaint_color_clear": "complaint_color_clear",
    "roster_cell_set": "roster",
    "roster_cell_clear": "roster",
    "roster_swap": "roster",
    "roster_worker_note_set": "roster",
    "roster_weekly_note_set": "roster",
    "roster_week_clear": "roster",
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

# Namespaces built via agent_context._shortlist() — the only ones where
# `allowed` is a real subset, so the only ones that require a prior
# matching read-tool call in this session rather than a fresh rebuild.
_SHORTLISTED_NAMESPACES = {"kb_text", "kb_any", "complaints"}

_SHORTLISTED_HINT = {
    "kb_text": "יש לחפש קודם עם search_kb (הפריט חייב להיות מסוג טקסט) לפני עריכת פריט טקסט.",
    "kb_any": "יש לחפש קודם עם search_kb לפני מחיקת פריט.",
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


def _render_roster_snapshot(date_iso=None):
    """Workers/rules/shift-slot reference, coverage requirements, and one or
    two weeks' grids (the week containing `date_iso`, or this+next week if
    omitted) — what get_roster() hands the model to actually consult about
    shifts, ported from agent.py's prior _render_roster_advice_context /
    agent_actions._render_roster_ctx.

    2026-08-25 (Phase 5): the worker list used to require BOTH active=True
    AND a non-empty general_notes to appear at all — an active worker with
    no standing notes (and no shifts yet that week, since render_week_text
    also omits empty rows) was invisible everywhere, even though
    roster_cell_set needs their exact name to target them. Now every active
    worker is listed; coverage requirements, this week's per-worker notes,
    and any stored unfilled/conflict findings from the last
    roster_generate_week run are surfaced too — the agent used to be able
    to WRITE all of this without ever being able to read it back."""
    roster = roster_render.load_roster()
    if roster is None:
        return "אין טבלת משמרות טעונה."
    lines = []
    rules = roster.get("general_instructions") or []
    if rules:
        lines.append("הנחיות כלליות:")
        lines.extend(f"- {r}" for r in rules)

    lines.append("עובדי קבלה פעילים:")
    for w in roster["workers"]:
        if not w.get("active", True):
            continue
        suffix = f' (הערות קבועות: {w["general_notes"]})' if w.get("general_notes") else ""
        lines.append(f'- {w["name"]}{suffix}')

    slots_map = roster_render.slots_by_id(roster)
    workers_map = roster_render.workers_by_id(roster)
    lines.append("משמרות אפשריות: " + ", ".join(f'{s["label"]} ({s["time"]})' for s in roster["shift_slots"]))
    lines.append(
        "מזהי משמרת לפרמטר value בקריאות לכלים בלבד — אסור להזכיר אותם בשיחה עם הצוות, "
        "רק את השם בעברית: " + ", ".join(f'{s["label"]}={s["id"]}' for s in roster["shift_slots"])
    )

    coverage = roster.get("coverage") or {}
    if coverage:
        lines.append("דרישות כיסוי (מספר עובדים נדרש, לפי יום ומשמרת):")
        for wd_str, reqs in sorted(coverage.items(), key=lambda kv: int(kv[0])):
            wd_name = roster_render.HEBREW_WEEKDAYS.get(int(wd_str), wd_str)
            parts = ", ".join(f'{slots_map.get(r["slot"], {}).get("label", r["slot"])}: {r["count"]}' for r in reqs)
            lines.append(f'  {wd_name}: {parts}')

    if date_iso:
        sundays = [roster_render.sunday_of(datetime.date.fromisoformat(date_iso)).isoformat()]
    else:
        today = datetime.date.today()
        sundays = [
            roster_render.sunday_of(today).isoformat(),
            roster_render.sunday_of(today + datetime.timedelta(days=7)).isoformat(),
        ]
    for sunday_iso in sundays:
        week = roster_render.get_week(roster, sunday_iso)
        lines.append(roster_render.render_week_text(roster, sunday_iso))
        notes = {wid: n for wid, n in (week.get("weekly_notes") or {}).items() if n}
        if notes:
            lines.append(f'  הערות לשבוע זה ({sunday_iso}):')
            for wid, note in notes.items():
                lines.append(f'    {workers_map.get(wid, {}).get("name", wid)}: {note}')
        for u in week.get("unfilled") or []:
            slot_label = slots_map.get(u["slot"], {}).get("label", u["slot"])
            lines.append(f'  לא מכוסה ({sunday_iso}): {u["weekday"]} {slot_label} — נדרשו {u["required"]}, שובצו {u["filled"]}.')
        for c in week.get("conflicts") or []:
            worker_name = workers_map.get(c["worker_id"], {}).get("name", c["worker_id"])
            slot_label = slots_map.get(c["slot"], {}).get("label", c["slot"])
            lines.append(f'  התנגשות זמינות ({sunday_iso}): {worker_name} ב-{c["date"]} ({slot_label}).')
    return "\n".join(lines)


def _run_search_kb(args, session):
    """Always ranks the FULL corpus — `kind` boosts a matching item's score,
    it never filters the corpus before ranking runs. That used to be the
    other way around (kind=price/hours discarded `query` and dumped only
    structured items of that type), which is exactly what hid a free-text
    price (tennis, an annual subscription) from "what's the price of X" —
    an item's TYPE no longer decides whether a real text match can surface
    it. For honest, complete enumeration ("what prices exist") use
    list_kb_items instead — ranking a corpus is a different operation from
    listing it, and this tool now only does the former."""
    query = (args.get("query") or "").strip()
    kind = args.get("kind") or "any"
    boost_kind = kind if kind in ("price", "hours", "text") else None
    boost = (lambda e, k=boost_kind: e["kind"] == k) if boost_kind else None
    entries, actionable, matched = agent_context._shortlist(
        agent_context.kb_items(kind=None), query, k=agent_context.KB_SEARCH_K, boost=boost,
    )
    # kb_text_set may only ever target a genuinely text-kind item (its
    # apply() writes item["text"] unconditionally) — narrow what's merged
    # into "kb_text" to that subset of what was actually shown, even though
    # the search itself now always ranks the whole corpus so a text item
    # can surface regardless of which `kind` was asked for.
    text_entries = [e for e in entries if e["kind"] == "text"]
    text_actionable = actionable & {e["index"] for e in text_entries}
    _merge_shown(session, "kb_any", entries, actionable)
    _merge_shown(session, "kb_text", text_entries, text_actionable)
    prefix = ""
    if query and matched == 0:
        prefix = (
            "לא נמצאה התאמה מדויקת לחיפוש — מוצגים פריטים כלליים בלבד, "
            "לא ניתן לפעול עליהם ישירות בלי חיפוש שמניב התאמה.\n\n"
        )
    return {"text": prefix + agent_context.render_kb_lines(entries)}


def _run_list_kb_items(args, session):
    """Honest, complete enumeration of one structured kind — the counterpart
    to search_kb's ranked lookup. Also surfaces items of OTHER types whose
    rendered text matches a currency/time-range marker (deterministic regex
    over kb_render.render_item's own output, not a prompt guess), so a
    free-text price/hours entry is never silently missing from "what
    prices/hours exist" — the fix, in code instead of prompt text, for a
    bug that recurred three times."""
    kind = args.get("kind")
    if kind not in ("price", "hours"):
        return {"text": 'kind חייב להיות "price" או "hours".'}
    typed, other = agent_context.kb_items_with_hints(kind)
    parts = [agent_context.render_kb_lines(typed)]
    if other:
        label = (
            'פריטים נוספים שיש בהם סכום בש"ח בטקסט חופשי (לא פריט מחיר מובנה) — ראוי לבדוק אם רלוונטי:'
            if kind == "price" else
            "פריטים נוספים שיש בהם טווח שעות בטקסט חופשי (לא פריט שעות מובנה) — ראוי לבדוק אם רלוונטי:"
        )
        parts.append(label)
        parts.append(agent_context.render_kb_lines(other))
    return {"text": "\n\n".join(parts)}


def _run_list_notices(args, session):
    return {"text": agent_context.render_notice_lines(agent_context.notices())}


def _run_list_kb_sections(args, session):
    return {"text": agent_context.render_kb_section_lines(agent_context.kb_sections())}


def _run_list_kb_topics(args, session):
    return {"text": agent_context.render_kb_topic_lines(agent_context.kb_topics())}


def _run_search_complaints(args, session):
    """month/status/assigned_to/topic are EXACT structural filters, applied
    in agent_context.complaints() before any ranking — the fix for "delete
    last month's complaints assigned to Baruch," which needs a complete,
    addressable result set, not a ranked top-k guess (and used to be
    unanswerable at all: the old ranking-only search scored on customer
    name + details alone, and never let a caller narrow by month or by the
    assignment field in the first place). Closed complaints are stamped
    into session["shown"] the same as open ones now — every complaint
    mutator stays gated, so a human still approves before anything real
    happens; this only lets the model find a closed row to begin with."""
    query = (args.get("query") or "").strip()
    include_closed = bool(args.get("include_closed"))
    month = (args.get("month") or "").strip() or None
    status = (args.get("status") or "").strip() or None
    assigned_to = (args.get("assigned_to") or "").strip() or None
    topic = (args.get("topic") or "").strip() or None
    has_exact_filter = bool(month or status or assigned_to or topic)

    pool = agent_context.complaints(
        open_only=not include_closed and not has_exact_filter,
        month=month, status=status, assigned_to=assigned_to, topic=topic,
    )

    if has_exact_filter and not query:
        # An exact filter with no fuzzy query IS the complete result set —
        # every row it returns is actionable, not just whichever rows
        # happened to rank into the top-k of an unrelated list (see
        # agent_context._shortlist's actionable/padding split).
        entries = pool[: agent_context.COMPLAINTS_SEARCH_K]
        actionable = {e["index"] for e in entries}
        matched = len(pool)
    else:
        entries, actionable, matched = agent_context._shortlist(pool, query, k=agent_context.COMPLAINTS_SEARCH_K)

    _merge_shown(session, "complaints", entries, actionable)

    prefix = ""
    if has_exact_filter and matched > agent_context.COMPLAINTS_SEARCH_K:
        prefix = (
            f"נמצאו {matched} פניות תואמות, מוצגות {agent_context.COMPLAINTS_SEARCH_K} הראשונות — "
            "יש לצמצם לפי חודש/סטטוס נוסף כדי לפעול על כל התוצאות.\n\n"
        )
    elif query and matched == 0 and not has_exact_filter:
        prefix = (
            "לא נמצאה התאמה מדויקת לחיפוש — מוצגות הפניות האחרונות בלבד, "
            "לא ניתן לפעול עליהן ישירות בלי חיפוש שמניב התאמה.\n\n"
        )
    return {"text": prefix + agent_context.render_complaint_lines(entries)}


def _run_list_complaint_months(args, session):
    months = sheets_write.list_months()
    if not months:
        return {"text": "(אין חודשים זמינים)"}
    return {"text": "\n".join(
        f'{m["key"]} | {m["hebrew_month"]} {m["year"]}' + (" — החודש הנוכחי" if m["is_current"] else "")
        for m in months
    )}


def _run_list_complaint_colors(args, session):
    entries = _complaints_month_entries()
    rows_block = agent_context.render_complaint_lines(entries)
    rules = complaint_colors.load()["rules"]
    # No rule id shown — complaint_color_clear(target="rule") resolves a
    # rule by its Hebrew label (fuzzy match), never by id, so the id was
    # never actually needed here; showing it was a pure leak of an internal
    # uuid. Color mapped through the same Hebrew labels the color-rule
    # preview uses, instead of the raw English color code.
    rules_block = (
        "\n".join(f'"{r["label"]}" — צבע {agent_actions._COLOR_LABELS.get(r["color"], r["color"])}' for r in rules)
        if rules else "(אין כללי צביעה פעילים)"
    )
    return {"text": f"פניות החודש הנוכחי (לצביעה):\n{rows_block}\n\nכללי צביעה פעילים:\n{rules_block}"}


def _run_get_schedule(args, session):
    return {"text": agent_context.render_schedule_lines(agent_context.schedule_summary())}


def _run_get_roster(args, session):
    return {"text": _render_roster_snapshot(args.get("date"))}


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
        "description": "חיפוש מדורג במאגר הידע (מחירים, שעות, מדיניות) — מחפש בכל הפריטים תמיד, כולל טקסט חופשי, לא רק פריטים מובְנים מסוג kind; kind רק מעדיף (לא מסנן) פריטים מאותו סוג. לשאלה על פריט/נושא ספציפי. לשאלת \"אילו מחירים/שעות קיימים\" (רשימה מלאה, לא חיפוש ממוקד) — יש להשתמש ב-list_kb_items במקום, שנותן רשימה שלמה ומדויקת כולל התאמות בטקסט חופשי.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "מונח חיפוש בעברית"},
                "kind": {"type": "string", "enum": ["price", "hours", "text", "any"], "description": "סוג הפריטים להעדיף בדירוג (לא לסנן); ברירת מחדל any"},
            },
            "required": ["query"],
        },
    },
    "list_kb_items": {
        "name": "list_kb_items",
        "description": "רשימה מלאה וכנה של כל פריטי המחיר או השעות במאגר הידע, כולל פריטים מסוג אחר (בד\"כ טקסט חופשי) שמוזכר בהם סכום/טווח שעות — לשימוש בשאלת \"אילו מחירים/שעות קיימים בכלל\", לא לחיפוש ממוקד (לזה יש search_kb).",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["price", "hours"], "description": "הסוג לרשימה מלאה"},
            },
            "required": ["kind"],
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
        "description": "חיפוש בפניות ציבור — סורק את כל השדות (כולל למי הועברה לטיפול, מי טיפל, ואופן הטיפול, לא רק שם/תוכן). month/status/assigned_to/topic הם סינון מדויק, לא דירוג — שילוב שלהם בלי query מחזיר את כל הפניות התואמות במדויק (עד 60), כולן ניתנות לפעולה, לא רק ניחוש מתוך רשימה מדורגת. status אחד מ-open/assigned/handled/dismissed. month בפורמט YYYY-MM.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "מונח חיפוש חופשי (שם לקוח, טלפון, נושא, תוכן, גם הועבר לטיפול/טופל ע\"י/אופן טיפול) — אפשר להשאיר ריק כשמסננים לפי month/status/assigned_to/topic בלבד"},
                "include_closed": {"type": "boolean", "description": "האם לכלול גם פניות טופלו/נדחו בחיפוש חופשי (ברירת מחדל: לא) — לא נדרש כש-status מצוין במפורש"},
                "month": {"type": "string", "description": "סינון מדויק לחודש ספציפי, פורמט YYYY-MM"},
                "status": {"type": "string", "enum": ["open", "assigned", "handled", "dismissed"], "description": "סינון מדויק לפי סטטוס"},
                "assigned_to": {"type": "string", "description": "סינון מדויק לפי מי שהפנייה הועברה לטיפולו (התאמה חלקית)"},
                "topic": {"type": "string", "enum": ["חד\"כ", "בריכה", "אחר"], "description": "סינון מדויק לפי תחום"},
            },
            "required": ["query"],
        },
    },
    "list_complaint_colors": {
        "name": "list_complaint_colors", "description": "פניות החודש הנוכחי עם האינדקס שלהן, וכללי הצביעה הפעילים — לפני צביעה ידנית או ביטול כלל.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "list_complaint_months": {
        "name": "list_complaint_months", "description": "רשימת החודשים הזמינים בגיליון הפניות (מפתח YYYY-MM וחודש בעברית) — לצורך הפרמטר month ב-search_complaints.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "get_schedule": {
        "name": "get_schedule", "description": "לוח הזמנים (בריכה/חדר כושר) לחודש הנוכחי והבא — ברירות מחדל שבועיות וחריגות.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "get_roster": {
        "name": "get_roster",
        "description": "טבלת משמרות הקבלה — עובדים פעילים, הנחיות כלליות, דרישות כיסוי, ושיבוץ השבוע (הנוכחי והבא כברירת מחדל, או שבוע ספציפי דרך date). השתמש/י בזה כדי לייעץ או לענות על שאלות שיבוץ, לא רק לפני שינוי.",
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "תאריך כלשהו בשבוע המבוקש, פורמט YYYY-MM-DD — ברירת מחדל: השבוע הנוכחי והבא"},
            },
            "required": [],
        },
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
    "list_kb_items": _run_list_kb_items,
    "list_notices": _run_list_notices,
    "list_kb_sections": _run_list_kb_sections,
    "list_kb_topics": _run_list_kb_topics,
    "search_complaints": _run_search_complaints,
    "list_complaint_colors": _run_list_complaint_colors,
    "list_complaint_months": _run_list_complaint_months,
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
