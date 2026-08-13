"""
roster_parse.py

Converts free-text worker notes (general_notes on the worker + this week's
weekly_notes) into structured scheduling constraints for roster_solver.py.
The model never assigns anyone to anything here — same "model never
authors, code computes" split agent.py/agent_actions.py already use for the
staff action panel. This module's only output is a typed constraint list per
worker (each entry carries a `quote` — the exact source sentence it came
from, for the manager to sanity-check before trusting it) plus, when a note
is genuinely ambiguous, a clarifying question instead of a guess.

Two-call shape:
  1st call, answers=None    -> either "ready" (drop straight into the
                                solver) or "questions" (surface to the
                                manager, but still include every constraint
                                that WAS clear — don't block the clear 90%
                                on the ambiguous 10%).
  2nd call, answers=[...]   -> the manager's answers are appended verbatim
                                as a clarifications block; same prompt
                                shape otherwise, so the model re-derives the
                                full constraint set rather than patching one
                                in isolation.
"""

import datetime
import json

import bot_core
import roster_render
import roster_solver

_CONSTRAINT_TYPES = """- {"type": "unavailable_date", "date": "YYYY-MM-DD", "quote": "..."}
- {"type": "unavailable_slot", "slot": "<slot id>", "quote": "..."}
- {"type": "unavailable_slot_date", "date": "YYYY-MM-DD", "slot": "<slot id>", "quote": "..."}
- {"type": "preferred_date", "date": "YYYY-MM-DD", "quote": "..."}
- {"type": "preferred_slot", "slot": "<slot id>", "quote": "..."}
- {"type": "max_shifts", "count": <int>, "quote": "..."}
- {"type": "min_shifts", "count": <int>, "quote": "..."}"""

_PROMPT = """את/ה עוזר/ת AI שמסייע/ת למנהל/ת מרכז ספורט לבנות טבלת משמרות שבועית לצוות הקבלה.

היום: {today}

השבוע לשיבוץ: {week_label}

משמרות אפשריות (מזהה — שם — שעות):
{slots_block}

{general_block}הערות לכל עובד/ת — "קבועות" הן העדפות תמידיות (לא רק לשבוע הזה), "השבוע" היא ההערה שהמנהל/ת הקליד/ה עכשיו:

{workers_block}
{answers_block}
המשימה שלך: לתרגם את ההערות החופשיות לעיל לרשימת אילוצים מובנית לכל עובד/ת. קוד נפרד (לא את/ה) ישבץ בפועל את הטבלה על סמך האילוצים — אל תשבצ/י בעצמך אף משמרת, ואל תמציא/י תאריך או משמרת שלא נאמרו במפורש או משתמעים בבירור. ההנחיות הכלליות (אם יש) הן הקשר נוסף לתרגום הערות העובדים — תרגם/י מהן רק מה שמתאים לסוגי האילוצים המוגדרים למטה (למשל "עד 3 משמרות בשבוע לכולם" -> max_shifts לכל עובד/ת); כלל שאין לו סוג אילוץ מתאים (למשל "לא לשבץ שני עובדים מסוימים יחד") אינו ניתן לתרגום כאן — התעלם/י ממנו, אל תמצי/אי אילוץ קרוב שלא באמת אומר את אותו הדבר.

סוגי אילוצים אפשריים, כל אחד חייב "quote" — המשפט המדויק (או קטע ממנו) שממנו הסקת את האילוץ:
{constraint_types}

אם הערה של עובד/ת מעורפלת מדי לתרגום בטוח (לא ברור לאיזה תאריך/משמרת הכוונה, או יש סתירה), אל תנחש/י — הוסיפ/י שאלת הבהרה עבור אותו/ה עובד/ת במקום להמציא אילוץ.

השב/י אך ורק ב-JSON יחיד בפורמט הבא, ללא הסבר נוסף:
{{
  "status": "ready" | "questions",
  "questions": [{{"worker_id": "...", "worker_name": "...", "question": "..."}}],
  "constraints": {{"<worker_id>": [<אילוץ>, ...]}}
}}

"status" הוא "questions" אם יש לפחות שאלת הבהרה אחת, אחרת "ready". גם כש-status הוא "questions", כלול/י ב-"constraints" כל אילוץ שכבר ברור בביטחון — אין צורך לחכות לתשובות כדי לכלול את השאר."""


def _slots_block(roster):
    return "\n".join(f'- {s["id"]} — {s["label"]} — {s["time"]}' for s in roster["shift_slots"]) or "(אין משמרות מוגדרות)"


def _general_block(roster):
    rules = roster.get("general_instructions") or []
    if not rules:
        return ""
    lines = "\n".join(f'- {r}' for r in rules)
    return f'הנחיות כלליות מהמנהל/ת לשיבוץ (לא ספציפיות לעובד/ת אחד/ת):\n{lines}\n\n'


def _workers_block(roster, week):
    lines = []
    for w in roster["workers"]:
        if not w.get("active", True):
            continue
        weekly = week["weekly_notes"].get(w["id"], "").strip()
        general = (w.get("general_notes") or "").strip()
        if not weekly and not general:
            continue
        lines.append(f'- {w["id"]} ({w["name"]})')
        lines.append(f'  קבועות: {general or "אין"}')
        lines.append(f'  השבוע: {weekly or "אין הערה השבוע"}')
    return "\n".join(lines) if lines else "(אין הערות פעילות לשבוע הזה)"


def _answers_block(answers):
    if not answers:
        return ""
    lines = ["\nהבהרות שניתנו על ידי המנהל/ת בעקבות שאלות קודמות:"]
    for item in answers:
        q = (item.get("question") or "").strip()
        a = (item.get("answer") or "").strip()
        if not a:
            continue
        lines.append(f"- ש: {q}\n  ת: {a}")
    return "\n".join(lines) + "\n"


def _to_solver_constraints(raw_constraints_by_worker):
    solver = {}
    for worker_id, items in (raw_constraints_by_worker or {}).items():
        c = roster_solver.default_constraints()
        for item in items or []:
            t = item.get("type")
            if t == "unavailable_date" and item.get("date"):
                c["unavailable_dates"].add(item["date"])
            elif t == "unavailable_slot" and item.get("slot"):
                c["unavailable_slots"].add(item["slot"])
            elif t == "unavailable_slot_date" and item.get("date") and item.get("slot"):
                c["unavailable_slot_dates"].add((item["date"], item["slot"]))
            elif t == "preferred_date" and item.get("date"):
                c["preferred_dates"].add(item["date"])
            elif t == "preferred_slot" and item.get("slot"):
                c["preferred_slots"].add(item["slot"])
            elif t == "max_shifts" and item.get("count") is not None:
                c["max_shifts"] = int(item["count"])
            elif t == "min_shifts" and item.get("count") is not None:
                c["min_shifts"] = int(item["count"])
        solver[worker_id] = c
    return solver


def parse_week(roster, sunday_iso, week, answers=None):
    """Returns {"status", "questions", "constraints_display", "constraints_solver"}.
    Raises ValueError on any malformed/unparseable model reply — the caller
    (app.py) turns that into a clean Hebrew 502, same pattern as
    agent.propose()'s infra-failure branch."""
    dates = roster_render.week_dates(sunday_iso)
    week_label = f"{dates[0].day}.{dates[0].month}–{dates[-1].day}.{dates[-1].month}.{dates[-1].year}"
    today = datetime.date.today()

    prompt = _PROMPT.format(
        today=f"{today.day}.{today.month}.{today.year}",
        week_label=week_label,
        slots_block=_slots_block(roster),
        general_block=_general_block(roster),
        workers_block=_workers_block(roster, week),
        answers_block=_answers_block(answers),
        constraint_types=_CONSTRAINT_TYPES,
    )

    try:
        raw = bot_core.judge_json(prompt)
        parsed = json.loads(raw)
    except (ValueError, TypeError) as e:
        raise ValueError("לא הצלחתי לפרש את ההערות. נסה לנסח אותן מחדש.") from e

    questions = parsed.get("questions") or []
    raw_constraints = parsed.get("constraints") or {}
    status = parsed.get("status")
    if status not in ("ready", "questions"):
        status = "questions" if questions else "ready"

    return {
        "status": status,
        "questions": questions,
        "constraints_display": raw_constraints,
        "constraints_solver": _to_solver_constraints(raw_constraints),
    }
