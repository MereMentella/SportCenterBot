"""
agent.py

The staff "AI agent panel" backend. Turns a free-text staff request into a
reviewable proposal (never applied directly) — the frontend renders it as an
inline before/after suggestion at the exact spot the change would land, and
only an explicit approve triggers apply().

Two-stage prompting, both against agent_actions.ACTIONS (see that module's
docstring for why the registry exists):

  Stage A — router: staff message + today's date + one line per registered
  action (id, Hebrew description, example). No context data. Picks an action
  id, or returns "unsupported" immediately — costing one LLM call, not two,
  for anything the system can't do.

  Stage B — params: staff message + today's date + ONLY the context that one
  action declares (agent_actions.Action.context) + that action's field
  schema. Returns just the parameters.

  This split matters because the Groq TPM budget is shared with the member
  chat's /ask path — a single prompt carrying every action's schema AND every
  context list at once is exactly the kind of oversized call that broke /ask
  once already (two schedule files loaded at the same time). Keeping each
  call scoped to one action keeps every call small regardless of how many
  actions the registry grows to.

The model never authors "before"/"after" — Action.preview() computes both
from live data, so a proposal can never show a fabricated current state (the
old single-prompt design did exactly that for notices). Dates and entity
matches the model reasoned about land in that computed preview too, which
doubles as the human-checkable validation layer before anything is applied.

Approved proposals are opaque ids (_PENDING), never raw targets/values —
apply() re-fetches the pending entry, hands it straight to the action's own
apply(), which re-verifies identity itself (fingerprint/still-exists) before
writing. The browser never gets to supply a target or a value directly.
"""

import datetime
import json
import os
import time
import uuid

import agent_actions
import bot_core
import drive_sync
import kb_render
import notices_render
import roster_render
import schedule_render
import sheets_write

_GLOSSARY = """מונחים וקיצורים נפוצים בצוות (זהה אותם כפי שהם, אל תתייחס אליהם כלא מובנים):
חד"כ / חדכ / מכון / גים = חדר כושר · שחייה / מסלולים = בריכה · פנייה / תלונה = פניות ציבור · לוח / טבלת שעות = לוח זמנים חודשי"""

_ROUTER_PROMPT = """את/ה עוזר/ת AI לצוות הקבלה במרכז ספורט בישראל. חבר/ת צוות הקליד/ה בעברית את הבקשה הבאה:

"{staff_message}"

היום: {today}

{glossary}

{memory_block}בחר/י את הפעולה המתאימה ביותר מתוך הרשימה הבאה (מזהה — תיאור — דוגמאות), והשב/י אך ורק ב-JSON יחיד, ללא הסבר נוסף:

{catalog}

אם ההודעה היא שאלה כללית, בקשה להסביר איך המערכת עובדת, או בקשת עזרה באבחון בעיה טכנית (ולא בקשה לשנות נתון קונקרטי), השב/י:
{{"action": "assistant_qa"}}
חשוב: הבחן/י בין בקשה לבצע פעולה ("תפרסם", "תעדכן", "תבטל") לבין שאלה עליה ("האם פורסם?", "מה המצב?", "האם יש..."). ניסוח בלשון שאלה על מצב קיים הוא תמיד assistant_qa, גם אם קיימת פעולה בעלת שם דומה — לעולם אל תבחר/י פעולה שמבצעת שינוי בתגובה לשאלה.

אם ההודעה היא בקשת עצה או רעיונות לגבי החלטת שיבוץ משמרות — לא בקשה לבצע שינוי קונקרטי, ולא שאלה על מצב קיים, אלא התלבטות או בעיה שהמנהל/ת רוצה עזרה לחשוב עליה (למשל "לא בטוח/ה איך לשבץ את השבוע הזה", "יש התנגשות בזמינות, מה כדאי לעשות", "יש רעיון למי לשים ביום שישי?"), השב/י:
{{"action": "roster_advice"}}

אם אף פעולה לא מתאימה בבירור ואינה שאלה/בקשת עזרה/בקשת עצה כאמור (בקשה מעורפלת לגמרי, או לא קשורה למערכת בכלל), השב/י:
{{"action": "unsupported", "reason": "<הסבר קצר בעברית>"}}

אחרת השב/י:
{{"action": "<אחד המזהים למעלה, בדיוק כפי שכתוב>"}}

אם זו תיקון או המשך ישיר של ההצעה האחרונה שמופיעה למעלה (ראה/י "שיחה קודמת"), החזר/י את אותו מזהה פעולה בדיוק, עם דגל נוסף:
{{"action": "<אותו מזהה כמו ההצעה האחרונה>", "refines_previous": true}}

רק אובייקט JSON אחד, שום דבר אחר."""

_PARAMS_PROMPT = """חבר/ת צוות הקליד/ה: "{staff_message}"

היום: {today}

{glossary}

{conversation_block}זיהית שזו בקשת "{action_id}" ({action_description}). המידע האמיתי והעדכני הרלוונטי:

{context_block}

{carried_block}מלא/י את השדות הבאים כ-JSON יחיד, בהתבסס אך ורק על המידע האמיתי למעלה (בחר/י אינדקסים רק מהרשימה שהוצגה, לעולם אל תמציא/י אינדקס). שעה/טווח שעות שנכתב בקיצור (למשל "8-15" או "8 עד 15") — נרמל/י לפורמט HH:MM-HH:MM (כאן: "08:00-15:00"), אל תדחה/י אותו כלא מובן:

{fields_block}

השב/י אך ורק ב-JSON עם השדות למעלה (בדיוק באותם שמות), ללא הסבר נוסף.

אם לא ניתן למלא שדה שהבקשה נסובה סביבו בביטחון — קודם בדוק/י אם הוא כבר הוזכר בשיחה למעלה (למשל מתקן/תאריך/שעה שנקבעו בהצעה קודמת באותה שיחה); רק אם הוא באמת לא ניתן להסקה משם וגם לא מהמידע הקיים, אל תמלא/י ערך משלך — השב/י:
{{"action": "clarify", "question": "<שאלה קצרה וממוקדת בעברית, שאלה אחת בלבד>", "known": {{<שדות שכן ידועים בוודאות, אם יש>}}}}

אם ההודעה הנוכחית זונחת או מבטלת את הבקשה כולה (למשל "עזוב", "תשכח מזה", "לא משנה", "לא צריך יותר"), השב/י בדיוק:
{{"action": "abandon_task"}}

אחרת, אם הבקשה כולה לא מובנת או לא שייכת לפעולה הזו, השב/י:
{{"action": "unsupported", "reason": "<הסבר קצר בעברית>"}}"""

_CANCEL_ACTION_ID = "cancel_pending"
_ASK_ACTION_ID = "assistant_qa"
_ROSTER_ADVICE_ACTION_ID = "roster_advice"

# Fixed facts about how this system actually behaves — the model must
# answer troubleshooting/explanation questions grounded in these, not in
# whatever seems plausible. Keep this in sync if the publish/save behavior
# of any surface changes.
_HOW_IT_WORKS = """איך המערכת עובדת (עובדות קבועות, לשימוש בהסברים):
- עריכת מאגר הידע (עמוד "מאגר ידע", עריכה ידנית) — משתנה מיידית עם השמירה, הבוט הציבורי מתעדכן מיד.
- הודעות מיוחדות — משתנות מיידית עם היצירה/העדכון, ללא צורך בפרסום נפרד.
- טבלת שעות חודשית — כל שינוי (כולל דרך סוכן ה-AI) נשמר כטיוטה בלבד; הבוט הציבורי לא רואה אותו עד לחיצה על "פרסם" בעמוד הטבלה.
- סוכן ה-AI (הצ'אט הזה) לעולם לא כותב שינוי בעצמו — כל הצעה מוצגת לאישור ידני של הצוות לפני שהיא נכתבת בפועל.
- הבוט הציבורי (טלגרם) קורא מקובץ מאגר ידע מקומי שמתעדכן אוטומטית מהמקורות הנ"ל; אין לו תלות ישירה בדפדפן הזה."""

_ANSWER_PROMPT = """את/ה עוזר/ת AI לצוות הקבלה במרכז ספורט בישראל. חבר/ת צוות שאל/ה:

"{staff_message}"

היום: {today}

{glossary}

{status_block}

{how_it_works}

ענה/י בעברית, ישיר וברור, בהתבסס אך ורק על העובדות למעלה. אם משהו לא ידוע לך מהעובדות (למשל האם תהליך מסוים באמת רץ כרגע, או סיבה לתקלה שאין לך גישה אליה), אמור/י זאת במפורש והפנה/י למה שכדאי לבדוק — לעולם אל תנחש/י סיבה. אם השאלה בעצם מבקשת שינוי נתון קונקרטי, הפנה/י את הצוות לנסח זאת כבקשת שינוי רגילה (למשל "עדכן שעות..."). השב/י אך ורק ב-JSON יחיד:
{{"answer": "<התשובה בעברית>"}}"""

# Deliberately NOT the same shape as _ANSWER_PROMPT above: assistant_qa is
# contracted to state only known facts and decline rather than guess —
# brainstorming is the opposite instruction, so it gets its own prompt
# rather than a branch bolted onto that one. Also includes recent turn
# history (assistant_qa doesn't) since "like a regular chatbot" implies
# follow-ups, which a cold-start prompt handles badly.
_ROSTER_ADVICE_PROMPT = """את/ה עוזר/ת AI לצוות הקבלה במרכז ספורט בישראל, ומסייע/ת למנהל/ת בהחלטות שיבוץ משמרות. חבר/ת צוות כתב/ה:

"{staff_message}"

היום: {today}

{glossary}

{recent_turns}נתוני המשמרות האמיתיים והעדכניים:

{roster_block}

תפקידך: להציע פתרונות או כיוונים מעשיים, מבוססים על הנתונים למעלה — לא רק לתאר עובדות, ולא להימנע מלהביע דעה. אם חסר מידע להצעה בטוחה, ציין/י זאת אך עדיין הצע/י כיוון סביר על סמך מה שכן ידוע. אין לך יכולת לבצע שינוי בפועל בשיבוץ — אם הפתרון שהצעת דורש שינוי אמיתי, הפנה/י את הצוות לנסח אותו כבקשת שינוי רגילה (למשל "תעדכן ש..."). השב/י אך ורק ב-JSON יחיד:
{{"answer": "<התשובה בעברית>"}}"""


def _render_system_status():
    """Best-effort, honest snapshot of real content state for the assistant
    to answer from — counts and facts only, never inferred process health
    (this app has no visibility into whether telegram_bot.py is alive, and
    guessing about that is exactly the wrong failure mode for a demo). Each
    source is independently wrapped so one failing lookup just drops that
    line instead of losing the whole status block."""
    lines = []
    try:
        kb = kb_render.load_kb()
        topics = kb.get("topics", []) if kb else []
        items = sum(len(s.get("items", [])) for t in topics for s in t.get("sections", []))
        lines.append(f"מאגר ידע: {len(topics)} נושאים, {items} פריטים.")
    except Exception:
        pass
    try:
        notices = notices_render.load_notices()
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
        # Status facts only, not per-day assignments — that level of detail
        # is roster_advice's job (_render_roster_advice_context below), and
        # putting it here too would blur the split between "state a fact"
        # and "help decide something" that keeping these as separate router
        # buckets exists to preserve.
        roster = roster_render.load_roster()
        if roster:
            active = sum(1 for w in roster["workers"] if w.get("active", True))
            rule_count = len(roster.get("general_instructions") or [])
            gi = f"{rule_count} הנחיות כלליות מוגדרות" if rule_count else "אין הנחיות כלליות"
            lines.append(f'משמרות קבלה: {active} עובדים פעילים מתוך {len(roster["workers"])}. {gi}.')
    except Exception:
        pass
    return "מצב נוכחי (עובדתי, נכון לרגע זה):\n" + ("\n".join(lines) if lines else "(לא זמין מידע נוסף כרגע)")


def _answer_question(session, session_id, staff_message, today):
    """The assistant_qa path — a genuine question or troubleshooting request,
    not a data change. One LLM call, grounded in _render_system_status() and
    _HOW_IT_WORKS; never touches open_task/last_proposal since answering
    doesn't start or continue a task."""
    prompt = _ANSWER_PROMPT.format(
        staff_message=staff_message, today=today, glossary=_GLOSSARY,
        status_block=_render_system_status(), how_it_works=_HOW_IT_WORKS,
    )
    try:
        result = _parse_json_object(bot_core.judge_json(prompt))
        answer = result.get("answer") or "לא הצלחתי לנסח תשובה. אפשר לנסח את השאלה מחדש?"
    except (ValueError, TypeError):
        answer = "לא הצלחתי לענות על השאלה כרגע. נסה שוב."
    _record_turn(session, staff_message, f"answer: {answer[:80]}")
    return {"action": "answer", "answer": answer, "session_id": session_id}


def _render_recent_turns(session):
    """Just the turn history, no last_proposal — used by roster_advice so a
    follow-up reads as a continuation of the conversation, without pulling
    in last_proposal machinery that's about a different kind of task (a
    structured edit, not advice)."""
    if session is None or not session["turns"]:
        return ""
    lines = ["שיחה קודמת (מהישנה לחדשה):"]
    for t in session["turns"]:
        lines.append(f'  - צוות: "{t["staff"]}" -> {t["outcome"]}')
    return "\n".join(lines) + "\n\n"


def _render_roster_advice_context():
    """Grounding for roster_advice — real roster data, not the fixed status
    block assistant_qa uses. Bounded to the current + next week via
    render_week_text(), the same two weeks the roster UI itself lets a
    manager touch (see Shifts.jsx's minSunday/maxSunday) — matches this
    module's own concern about oversized prompts (see module docstring)."""
    roster = roster_render.load_roster()
    if roster is None:
        return "אין טבלת משמרות טעונה."

    today = datetime.date.today()
    this_sunday = roster_render.sunday_of(today).isoformat()
    next_sunday = roster_render.sunday_of(today + datetime.timedelta(days=7)).isoformat()

    lines = []
    rules = roster.get("general_instructions") or []
    if rules:
        lines.append("הנחיות כלליות:")
        lines.extend(f"- {r}" for r in rules)
    for w in roster["workers"]:
        if w.get("active", True) and w.get("general_notes"):
            lines.append(f"- {w['name']}: {w['general_notes']}")
    lines.append(roster_render.render_week_text(roster, this_sunday))
    lines.append(roster_render.render_week_text(roster, next_sunday))
    return "\n".join(lines)


def _advise_roster(session, session_id, staff_message, today):
    """The roster_advice path — a scheduling dilemma or a request for
    suggestions, not a data change and not a status question. Grounded in
    real roster data (_render_roster_advice_context), not the fixed status
    block, and includes recent turn history so a follow-up reads as a
    continuation. Never touches open_task/last_proposal — same as
    _answer_question, answering doesn't start or continue a structured
    task."""
    prompt = _ROSTER_ADVICE_PROMPT.format(
        staff_message=staff_message, today=today, glossary=_GLOSSARY,
        recent_turns=_render_recent_turns(session),
        roster_block=_render_roster_advice_context(),
    )
    try:
        result = _parse_json_object(bot_core.judge_json(prompt))
        answer = result.get("answer") or "לא הצלחתי לנסח תשובה. אפשר לנסח את השאלה מחדש?"
    except (ValueError, TypeError):
        answer = "לא הצלחתי לענות כרגע. נסה שוב."
    _record_turn(session, staff_message, f"advice: {answer[:80]}")
    return {"action": "answer", "answer": answer, "session_id": session_id}


_PENDING = {}
_PENDING_TTL_SECONDS = 900
_PENDING_MAX = 50

# One open agent panel = one session. Reception PCs stay open all day, so the
# TTL is generous — this isn't per-request state, it's "what task is the
# staff member mid-way through right now." Same eviction shape as _PENDING
# (oldest-first once full) so the two stores don't need separate logic.
_SESSIONS = {}
_SESSION_TTL_SECONDS = 3600
_SESSION_MAX = 100
_SESSION_TURNS_KEPT = 3

_STATUS_HE = {"pending": "ממתינה לאישור", "rejected": "נדחתה", "cancelled": "בוטלה", "applied": "בוצעה"}


def _today_str():
    today = datetime.date.today()
    day = bot_core._HEBREW_WEEKDAYS[today.weekday()]
    return f"יום {day}, {today.day:02d}.{today.month:02d}.{today.year}"


def _render_catalog():
    lines = []
    for a in agent_actions.ACTIONS.values():
        if a.examples:
            examples = " / ".join(f'"{ex}"' for ex in a.examples)
            lines.append(f'{a.id} — {a.description} — לדוגמה: {examples}')
        else:
            lines.append(f'{a.id} — {a.description}')
    return "\n".join(lines)


def _render_fields(fields):
    lines = []
    for name, typ, required, hint in fields:
        req = "חובה" if required else "אופציונלי"
        lines.append(f'- "{name}" ({typ}, {req}): {hint}')
    return "\n".join(lines) if lines else "(אין שדות נוספים)"


def _unsupported(reason):
    return {"action": "unsupported", "reason": reason or "לא ניתן היה לזהות את הבקשה."}


def _parse_json_object(raw):
    """Parses the first JSON object in `raw`, tolerating trailing garbage
    after it (observed: the router occasionally echoes a stray closing
    brace after a valid object when the prompt shows two example response
    shapes, e.g. the plain-action vs. refines_previous forms). A strict
    json.loads would reject the whole response over one extra `}`; this
    only cares that a valid object starts at the first `{`."""
    raw = raw.strip()
    start = raw.find("{")
    if start == -1:
        raise ValueError("no JSON object found")
    obj, _ = json.JSONDecoder().raw_decode(raw, start)
    return obj


def _evict_expired():
    now = time.time()
    expired = [pid for pid, entry in _PENDING.items() if now - entry["created_at"] > _PENDING_TTL_SECONDS]
    for pid in expired:
        _PENDING.pop(pid, None)


def _store_pending(action_id, resolved):
    _evict_expired()
    if len(_PENDING) >= _PENDING_MAX:
        oldest_id = min(_PENDING, key=lambda pid: _PENDING[pid]["created_at"])
        _PENDING.pop(oldest_id, None)
    proposal_id = uuid.uuid4().hex
    _PENDING[proposal_id] = {"action_id": action_id, "resolved": resolved, "created_at": time.time()}
    return proposal_id


def _evict_sessions():
    now = time.time()
    expired = [sid for sid, s in _SESSIONS.items() if now - s["updated_at"] > _SESSION_TTL_SECONDS]
    for sid in expired:
        _SESSIONS.pop(sid, None)


def _get_session(session_id):
    """Resolves an existing session or opens a new one. A missing/unknown
    session_id (new panel, evicted, or none sent at all) always gets a fresh
    session rather than an error — memory is a convenience, never a
    precondition for the agent working at all."""
    _evict_sessions()
    if session_id and session_id in _SESSIONS:
        return session_id, _SESSIONS[session_id]
    if len(_SESSIONS) >= _SESSION_MAX:
        oldest_id = min(_SESSIONS, key=lambda sid: _SESSIONS[sid]["updated_at"])
        _SESSIONS.pop(oldest_id, None)
    new_id = session_id or uuid.uuid4().hex
    session = {"turns": [], "last_proposal": None, "open_task": None, "updated_at": time.time()}
    _SESSIONS[new_id] = session
    return new_id, session


def _record_turn(session, staff_message, outcome):
    session["turns"].append({"staff": staff_message, "outcome": outcome})
    session["turns"] = session["turns"][-_SESSION_TURNS_KEPT:]
    session["updated_at"] = time.time()


def _set_last_proposal(session, action_id, label, resolved, before, after, status):
    session["last_proposal"] = {
        "action_id": action_id, "label": label, "resolved": resolved,
        "before": before, "after": after, "status": status,
    }
    session["updated_at"] = time.time()


def _clear_task(session_id):
    """Full wipe — for reset() only ("start over" should genuinely forget
    everything). apply() uses _complete_task below instead: an approved
    change landing is not a reason to forget the conversation that led to
    it, and erasing turns here is what let a real follow-up ("add that to
    the schedule too") arrive at a cold session with no memory of the pool,
    the date, or the hours just established two messages earlier."""
    session = _SESSIONS.get(session_id)
    if session is not None:
        session["last_proposal"] = None
        session["open_task"] = None
        session["turns"] = []
        session["updated_at"] = time.time()


def _complete_task(session_id):
    """Ends the current task on a successful apply — clears open_task (there
    is none once applied) and marks last_proposal "applied" rather than
    discarding it, but deliberately keeps turns. A follow-up referencing
    what was just done (a different action, so _render_carried's
    refines_previous path doesn't cover it) still needs _render_conversation
    to see it. refines_previous itself stays safe: the router is shown the
    proposal's status is "applied", not "pending", and only re-triggers
    the same action when the model explicitly says so — an unrelated next
    message isn't silently reinterpreted as a correction to something
    already done."""
    session = _SESSIONS.get(session_id)
    if session is not None:
        if session["last_proposal"]:
            session["last_proposal"]["status"] = "applied"
        session["open_task"] = None
        session["updated_at"] = time.time()


def _set_open_task(session, action_id, original_message, known, question):
    """An open_task means stage-B identified the right action but couldn't
    fill a field the request was actually about — it's waiting on a plain-
    text answer, not a correction to something already proposed (that's
    last_proposal's job). While this is set, propose() skips routing
    entirely: the next message is the answer, not a new request."""
    session["open_task"] = {
        "action_id": action_id, "original_message": original_message,
        "known": known or {}, "question": question,
    }
    session["updated_at"] = time.time()


def _clear_open_task(session):
    if session is not None:
        session["open_task"] = None


def _public_fields(resolved):
    """Strips validate()'s private bookkeeping keys (e.g. schedule_day_set's
    "_weekday") before a resolved dict is carried into a prompt as "known"
    values — those keys are for our own code, never for the model."""
    return {k: v for k, v in (resolved or {}).items() if not k.startswith("_") and v is not None}


def _render_memory(session):
    """Builds the Hebrew memory block injected into the router prompt.
    Empty string when there's nothing to remember, so a first message
    produces a byte-identical prompt to the no-memory version — no
    regression on the common case."""
    if session is None:
        return ""
    lines = []
    if session["turns"]:
        lines.append("שיחה קודמת (מהישנה לחדשה):")
        for t in session["turns"]:
            lines.append(f'  - צוות: "{t["staff"]}" -> {t["outcome"]}')
    lp = session["last_proposal"]
    if lp:
        status_he = _STATUS_HE.get(lp["status"], lp["status"])
        lines.append(
            f'הצעה אחרונה: פעולה "{lp["action_id"]}" ({lp["label"]}) — '
            f'לפני: {lp["before"]} — אחרי: {lp["after"]} — סטטוס: {status_he}'
        )
        lines.append(
            'אם הבקשה הנוכחית מתקנת או ממשיכה את ההצעה הזו (למשל "התכוונתי X", '
            '"לא, תעשה Y במקום"), החזר/י את אותו מזהה פעולה עם "refines_previous": true.'
        )
        if lp["status"] == "pending":
            lines.append(
                'אם הבקשה הנוכחית מבטלת את ההצעה הממתינה (למשל "לא, בטל את זה", '
                f'"עזוב", "תשכח מזה"), החזר/י בדיוק: {{"action": "{_CANCEL_ACTION_ID}"}}'
            )
    if not lines:
        return ""
    return "\n".join(lines) + "\n\n"


def _render_conversation(session):
    """Facts-only counterpart to _render_memory, for the PARAMS stage
    (stage B) rather than the router. Deliberately not a reuse of
    _render_memory: that block carries router-only directives
    (refines_previous, cancel_pending) that make no sense once an action is
    already chosen and would just confuse a params-filling call. This is
    what lets "add that to the schedule too" resolve the facility/date/hours
    from a notice proposed two turns earlier instead of asking again —
    without this, propose()'s params call for a NEWLY routed action (one
    that differs from last_proposal, so _render_carried's refines_previous
    path doesn't apply) got no conversation context at all."""
    if session is None:
        return ""
    lines = []
    if session["turns"]:
        lines.append("שיחה קודמת בסשן הזה (מהישנה לחדשה) — יכולה להכיל עובדות רלוונטיות שכבר נקבעו:")
        for t in session["turns"]:
            lines.append(f'  - צוות: "{t["staff"]}" -> {t["outcome"]}')
    lp = session["last_proposal"]
    if lp:
        status_he = _STATUS_HE.get(lp["status"], lp["status"])
        lines.append(f'הצעה אחרונה בשיחה: {lp["label"]} — לפני: {lp["before"]} — אחרי: {lp["after"]} — סטטוס: {status_he}')
    if not lines:
        return ""
    return "\n".join(lines) + "\n\n"


def _render_carried(values, note):
    """Renders a "here's what's already fixed" block for the params prompt.
    Used two ways: refines_previous carries the prior resolved params (so a
    correction like "התכוונתי 8-17" fills a delta, not a fresh extraction
    that loses every field the correction didn't mention), and open_task
    continuation carries whatever stage-B already managed to extract before
    it had to ask. Empty string when there's nothing to carry, so a plain
    first message's prompt is unaffected."""
    if not values:
        return ""
    lines = "\n".join(f'  "{k}": {v!r}' for k, v in values.items())
    if not lines:
        return ""
    return f"{note}\n{lines}\n\n"


def list_actions():
    return agent_actions.public_catalog()


def _finish_action(session, session_id, staff_message, action, ctx, params):
    """Runs validate -> preview -> no-op guard -> store for a fully-formed
    params dict, regardless of whether it came from a fresh stage-B call or
    from completing an open_task continuation — both converge here. Clears
    open_task either way: success moves the task into last_proposal, and a
    validation failure gives up on it rather than leaving it stuck open."""
    try:
        resolved = action.validate(params, ctx)
        preview = action.preview(resolved, ctx)
    except agent_actions.AgentValidationError as e:
        _clear_open_task(session)
        _record_turn(session, staff_message, f"unsupported: {e}")
        return {**_unsupported(str(e)), "session_id": session_id}

    if preview["before"] == preview["after"]:
        # Every required field validated clean, but nothing in the result
        # actually differs from live data — the request named a field to
        # change without saying what to change it to, and the model copied
        # the current value across instead of leaving it blank. Ask instead
        # of silently proposing a no-op change, and keep the task open so
        # the answer (e.g. "9-16") completes it directly next turn.
        question = "לא זוהה שינוי בפועל — מה הערך החדש שיש לקבוע?"
        _set_open_task(session, action.id, staff_message, _public_fields(resolved), question)
        _record_turn(session, staff_message, f"clarify: no-op ({action.id})")
        return {"action": "clarify", "question": question, "session_id": session_id}

    _clear_open_task(session)
    proposal_id = _store_pending(action.id, resolved)
    _set_last_proposal(
        session, action.id, action.label, resolved, preview["before"], preview["after"], "pending"
    )
    _record_turn(session, staff_message, f'הצעה: {action.label} — {preview["after"]}')
    return {
        "proposal_id": proposal_id,
        "action": action.id,
        "label": action.label,
        "section": action.section,
        "anchor": preview.get("anchor"),
        "before": preview["before"],
        "after": preview["after"],
        "warnings": preview.get("warnings", []),
        "destructive": action.destructive,
        "session_id": session_id,
    }


def _dispatch_stage_b(session, session_id, staff_message, action, ctx, params):
    """Interprets stage-B's response, which is now one of four shapes:
    real field params (-> _finish_action), a clarifying question (-> opens
    or re-opens a task), an abandonment ("עזוב"/"תשכח מזה"), or a plain
    unsupported. The clarify/abandon shapes only make sense as an answer to
    something the model itself asked (or as bailing on the whole request),
    so both always clear/set open_task explicitly rather than relying on
    the caller to know which state it's in."""
    kind = params.get("action")

    if kind == "clarify":
        question = params.get("question") or "אפשר לפרט את הבקשה?"
        known = _public_fields(params.get("known") or {})
        _set_open_task(session, action.id, staff_message, known, question)
        _record_turn(session, staff_message, f"clarify: {question}")
        return {"action": "clarify", "question": question, "session_id": session_id}

    if kind == "abandon_task":
        _clear_open_task(session)
        _record_turn(session, staff_message, "abandoned")
        return {"action": "abandoned", "message": "הבקשה בוטלה.", "session_id": session_id}

    if kind == "unsupported":
        _clear_open_task(session)
        _record_turn(session, staff_message, f'unsupported: {params.get("reason", "")}')
        return {**_unsupported(params.get("reason")), "session_id": session_id}

    return _finish_action(session, session_id, staff_message, action, ctx, params)


def _continue_open_task(session, session_id, staff_message, today, open_task):
    """Resumes a task stage-B previously asked a question about. Routing is
    skipped entirely — the action is already known — so this message is
    always interpreted as an answer to `open_task["question"]`, merged with
    whatever fields were already known. staff_message alone (e.g. "9-16")
    would be too little context for stage-B on its own; the prompt gets the
    original request and the question too."""
    action = agent_actions.ACTIONS.get(open_task["action_id"])
    if action is None:
        _clear_open_task(session)
        _record_turn(session, staff_message, "unsupported: open task action missing")
        return {**_unsupported("הבקשה הקודמת כבר לא זמינה. נסח אותה מחדש."), "session_id": session_id}

    combined_message = (
        f'הבקשה המקורית: "{open_task["original_message"]}" | '
        f'השאלה שנשאלה: "{open_task["question"]}" | תשובת הצוות: "{staff_message}"'
    )
    ctx = action.build_context(combined_message)
    params_prompt = _PARAMS_PROMPT.format(
        staff_message=combined_message,
        today=today,
        glossary=_GLOSSARY,
        conversation_block=_render_conversation(session),
        action_id=action.id,
        action_description=action.description,
        context_block=action.render_context(ctx),
        carried_block=_render_carried(
            open_task["known"],
            "זו המשך של בקשה קודמת שטרם הושלמה. הערכים הידועים עד כה הם "
            "(אל תמציא/י ערכים נוספים מעבר למה שהתשובה הנוכחית מספקת):",
        ),
        fields_block=_render_fields(action.fields),
    )
    try:
        params = _parse_json_object(bot_core.judge_json(params_prompt))
    except (ValueError, TypeError):
        _clear_open_task(session)
        _record_turn(session, staff_message, "unsupported: המשך נכשל")
        return {**_unsupported("לא הצלחתי להבין את התשובה. נסה לנסח מחדש את הבקשה המקורית."), "session_id": session_id}

    return _dispatch_stage_b(session, session_id, staff_message, action, ctx, params)


def propose(staff_message, session_id=None):
    """Two-stage propose: route to an action, then fill its parameters.
    Any model mistake anywhere in this pipeline (bad JSON, unknown action,
    failed validation) returns the same clean {"action":"unsupported",...}
    shape — never raises, so the caller (app.py) never has to turn a model
    slip-up into a 502.

    session_id threads per-task memory through: the last proposal (so a
    correction like "התכוונתי 8-17" resolves as a delta, not a fresh
    extraction), an open_task waiting on a clarifying answer (see
    _continue_open_task), and a short turn window (phrasing context for the
    router). A missing/unknown session_id still works exactly as before —
    memory is additive, never required."""
    today = _today_str()
    session_id, session = _get_session(session_id)

    open_task = session.get("open_task")
    if open_task:
        return _continue_open_task(session, session_id, staff_message, today, open_task)

    router_prompt = _ROUTER_PROMPT.format(
        staff_message=staff_message, today=today, glossary=_GLOSSARY,
        memory_block=_render_memory(session), catalog=_render_catalog(),
    )
    try:
        routed = _parse_json_object(bot_core.judge_json(router_prompt))
    except (ValueError, TypeError):
        _record_turn(session, staff_message, "unsupported: JSON לא תקין")
        return {**_unsupported("לא הצלחתי להבין את הבקשה. נסה לנסח אותה מחדש."), "session_id": session_id}

    action_id = routed.get("action")

    if action_id == _CANCEL_ACTION_ID:
        had_pending = bool(session["last_proposal"] and session["last_proposal"]["status"] == "pending")
        if session["last_proposal"]:
            session["last_proposal"]["status"] = "cancelled"
        _record_turn(session, staff_message, "cancelled" if had_pending else "cancel ללא הצעה ממתינה")
        return {
            "action": "cancelled",
            "message": "ההצעה בוטלה." if had_pending else "לא הייתה הצעה ממתינה לביטול.",
            "session_id": session_id,
        }

    if action_id == _ASK_ACTION_ID:
        return _answer_question(session, session_id, staff_message, today)

    if action_id == _ROSTER_ADVICE_ACTION_ID:
        return _advise_roster(session, session_id, staff_message, today)

    if action_id == "unsupported" or action_id not in agent_actions.ACTIONS:
        _record_turn(session, staff_message, f'unsupported: {routed.get("reason", "")}')
        return {**_unsupported(routed.get("reason")), "session_id": session_id}

    refines_previous = bool(routed.get("refines_previous"))
    action = agent_actions.ACTIONS[action_id]
    ctx = action.build_context(staff_message)

    if not action.fields:
        return _finish_action(session, session_id, staff_message, action, ctx, {})

    lp = session["last_proposal"]
    carried = _public_fields(lp["resolved"]) if (refines_previous and lp and lp["action_id"] == action_id) else None
    params_prompt = _PARAMS_PROMPT.format(
        staff_message=staff_message,
        today=today,
        glossary=_GLOSSARY,
        conversation_block=_render_conversation(session),
        action_id=action.id,
        action_description=action.description,
        context_block=action.render_context(ctx),
        carried_block=_render_carried(
            carried,
            "זו תיקון או המשך של הצעה קודמת לאותה פעולה. הערכים הקודמים היו "
            "(שמור/י על כל ערך שלא שונה במפורש):",
        ),
        fields_block=_render_fields(action.fields),
    )
    try:
        params = _parse_json_object(bot_core.judge_json(params_prompt))
    except (ValueError, TypeError):
        _record_turn(session, staff_message, "unsupported: ניסוח פרטים נכשל")
        return {**_unsupported("לא הצלחתי לנסח את הפרטים לפעולה הזו. נסה שוב."), "session_id": session_id}

    return _dispatch_stage_b(session, session_id, staff_message, action, ctx, params)


def apply(proposal_id, session_id=None):
    """Executes an already-approved proposal by its opaque id. Raises
    ValueError (→ 400 in app.py) for anything the staff member should be
    told in Hebrew: an expired/replayed id, or the action's own apply()
    refusing because the underlying data moved since propose().

    Marks the task complete on success (see _complete_task) — the change
    landed, so there's no pending proposal or open question left, but the
    conversation itself is kept: a follow-up referencing what was just done
    ("add that to the schedule too") needs it."""
    _evict_expired()
    entry = _PENDING.pop(proposal_id, None)
    if entry is None:
        raise ValueError("ההצעה פגה או כבר בוצעה. נסח את הבקשה מחדש.")

    action = agent_actions.ACTIONS[entry["action_id"]]
    result = action.apply(entry["resolved"])
    if session_id:
        _complete_task(session_id)
    return result, action.needs_rebuild


def reject(session_id):
    """Marks the pending proposal rejected without discarding task memory —
    unlike apply(), a rejection is usually followed by a correction, and the
    router needs the rejected proposal to resolve it against."""
    _evict_sessions()
    session = _SESSIONS.get(session_id)
    if session and session["last_proposal"]:
        session["last_proposal"]["status"] = "rejected"
        session["updated_at"] = time.time()


def reset(session_id):
    """Explicit "start over" — clears task memory only. Mirrors bot_core's
    /reset for the member-facing chat (app.py's AskRequest/session_id path);
    same idea, separate store, since the agent panel is a distinct surface
    from member chat sessions."""
    _clear_task(session_id)
