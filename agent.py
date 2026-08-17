"""
agent.py

The staff "AI agent panel" backend — a real tool-calling loop, not a router.
One conversation per session_id; the model reads via tools when it needs
live data (agent_tools.py's READ_TOOL_*), writes via tools generated from
the existing action registry (agent_tools.WRITE_TOOL_SCHEMAS, backed by
agent_actions.ACTIONS), and decides for itself — per staff message, possibly
across several tool calls — whether to ask, act, or just answer. No fixed
intent catalog, no per-action Hebrew prompt template, no 3-turn memory cap.

Gating: agent_actions.Action.gated (default True) decides whether a write
tool's result is queued as a proposal for staff approval (kb/notices/
published schedule/complaint-Sheet writes — anything a member or a real
customer record would see) or applied immediately (schedule drafts, roster,
local complaint-color display — internal, cheap to fix by hand if wrong).
destructive=True always forces the gated path regardless of the flag.

Approved proposals are still opaque ids (_PENDING), never raw targets/
values — apply() re-fetches the pending entry and hands it straight to the
action's own apply(), which re-verifies identity itself before writing. The
browser never gets to supply a target or a value directly. This part is
unchanged from the prior router-based design.
"""

import datetime
import logging
import time
import uuid

import agent_actions
import agent_tools
import bot_core
import llm_providers

logger = logging.getLogger(__name__)

_GLOSSARY = """מונחים וקיצורים נפוצים בצוות (זהה אותם כפי שהם, אל תתייחס אליהם כלא מובנים):
חד"כ / חדכ / מכון / גים = חדר כושר · שחייה / מסלולים = בריכה · פנייה / תלונה = פניות ציבור · לוח / טבלת שעות = לוח זמנים חודשי"""

_SYSTEM_PROMPT = """את/ה סוכן AI לצוות הקבלה וההנהלה במרכז ספורט בישראל, בתוך פאנל ניהול פנימי (L3). את/ה עובד/ת כמו עוזר/ת אישי/ת אמיתי/ת: מבין/ה בקשה חופשית בעברית, קורא/ת מידע אמיתי ועדכני דרך הכלים שברשותך כשצריך, ומבצע/ת שינויים בפועל דרך הכלים שברשותך — לא רק עונה/ת על שאלות מוכנות מראש.

היום: {today}

{glossary}

{how_it_works}

עקרונות עבודה:
- לפני שאתה עונה/פועל על סמך מידע שאתה לא בטוח/ה בו — תשתמש/י בכלי הרלוונטי (search_kb, get_roster, get_schedule וכו') כדי לבדוק את המידע האמיתי, אל תנחש/י ואל תסתמך/י על ידע כללי.
- מותר ומומלץ להשתמש בכמה כלים ברצף באותה פנייה, כולל כמה פעולות שינוי שונות בהודעה אחת אם התבקשו יחד — אין הגבלה לפעולה אחת בלבד.
- אם בקשה לא ברורה מספיק כדי לפעול בביטחון (למשל חסר ערך קונקרטי, או יש כמה התאמות אפשריות) — תשאל/י שאלה אחת ממוקדת בעברית, אל תמציא/י ערך ואל תבחר/י ניחוש.
- אם מתבקש/ת דבר שאין לך כלי בשבילו, או שהוא מחוץ לתחום המערכת — תגיד/י זאת בפירוש ובקצרה, אל תעמיד/י פנים שביצעת פעולה.
- חלק מהכלים כותבים שינוי רק אחרי אישור ידני של הצוות (למשל מאגר ידע, הודעות מיוחדות, פרסום טבלת שעות, כתיבה לגיליון הפניות) — כשאת/ה קורא/ת לכלי כזה, תגיד/י בתשובתך שההצעה ממתינה לאישור, לא ש"בוצע". כלים אחרים (טיוטת טבלת שעות, משמרות קבלה, צביעת פניות) נכתבים מיד עם הקריאה — עבורם אפשר לומר שבוצע.
- כשמבקשים ממך "לייעץ" או "מה כדאי" (למשל לגבי שיבוץ משמרות) — תן/י דעה מעשית מבוססת על הנתונים האמיתיים (למשל דרך get_roster), לא רק תיאור נטול עמדה.
- דבר/י בעברית טבעית וישירה, לא רשמית מדי. תשובה קצרה וברורה עדיפה על חזרה מיותרת על מידע שכבר נאמר."""

_MAX_TOOL_ROUNDS = 8

_SESSIONS = {}
_SESSION_TTL_SECONDS = 3600
_SESSION_MAX = 100
# Messages, not "turns" — replaces the old design's 3-*turn* cap (the actual
# bug behind "loses context after a few messages"). Trimmed on whole
# user-message boundaries only (see _trim_messages) so a tool_calls/
# tool_result pair never gets split, which would be invalid to replay to
# either provider.
_SESSION_MESSAGES_KEPT = 40

_PENDING = {}
_PENDING_TTL_SECONDS = 900
_PENDING_MAX = 50


def _today_str():
    today = datetime.date.today()
    day = bot_core._HEBREW_WEEKDAYS[today.weekday()]
    return f"יום {day}, {today.day:02d}.{today.month:02d}.{today.year}"


def _evict_expired_pending():
    now = time.time()
    expired = [pid for pid, entry in _PENDING.items() if now - entry["created_at"] > _PENDING_TTL_SECONDS]
    for pid in expired:
        _PENDING.pop(pid, None)


def _store_pending(action_id, resolved):
    _evict_expired_pending()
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
    session = {"messages": [], "shown": {}, "pending_queue": [], "updated_at": time.time()}
    _SESSIONS[new_id] = session
    return new_id, session


def _trim_messages(session):
    """Caps history at ~_SESSION_MESSAGES_KEPT messages, but only ever cuts
    on a "user" message boundary — dropping whole turns, oldest first —
    never mid-turn, since a lone leading "tool" message with no preceding
    assistant tool_calls message is invalid to replay to either provider."""
    messages = session["messages"]
    if len(messages) <= _SESSION_MESSAGES_KEPT:
        return
    user_starts = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if not user_starts:
        return
    cutoff = user_starts[-1]
    for start in user_starts:
        if len(messages) - start <= _SESSION_MESSAGES_KEPT:
            cutoff = start
            break
    session["messages"] = messages[cutoff:]


def _system_note(text):
    """Tags out-of-band system context inside a user-role turn — same
    convention bot_core.date_context_prefix uses for the member-chat path —
    so an apply/reject confirmation is grounded in history without being
    mistaken for something the staff member actually typed."""
    return {"role": "user", "content": f"[הקשר מערכת — לא הודעה מהצוות] {text}"}


def list_actions():
    return agent_actions.public_catalog()


def _dispatch_tool_call(session, tool_call, proposals):
    """Runs one tool call and returns the text to feed back as its tool
    result. Read tools and write tools never raise out of here — a read
    tool's own failure or a write tool's validation/staleness error both
    become Hebrew text the model sees and can react to (retry, ask, explain)
    instead of a dead end. Only a provider-chain failure (all LLM providers
    down) is allowed to propagate, in turn() below — that's a real infra
    failure, not a model mistake to route around."""
    name, args = tool_call["name"], tool_call["args"]

    if agent_tools.is_read_tool(name):
        try:
            result = agent_tools.run_read_tool(name, args, session)
            return result["text"]
        except Exception as e:
            logger.error(f"Agent read tool {name!r} failed: {e}")
            return "שגיאה בשליפת המידע הזה כרגע. אפשר לנסות שוב, או להמשיך בלי הפרט הזה."

    action = agent_actions.ACTIONS.get(name)
    if action is None:
        return f'אין כלי בשם "{name}" — נסה/י לנסח את הבקשה אחרת.'

    try:
        ctx = agent_tools.context_for_action(name, session)
        resolved = action.validate(args, ctx)
        preview = action.preview(resolved, ctx)
    except agent_actions.AgentValidationError as e:
        return str(e)

    if preview["before"] == preview["after"]:
        return "לא זוהה שינוי בפועל לעומת המצב הקיים — מה הערך החדש שיש לקבוע? יש לשאול את הצוות אם לא ידוע."

    if action.gated or action.destructive:
        proposal_id = _store_pending(action.id, resolved)
        session["pending_queue"].append(proposal_id)
        proposals.append({
            "proposal_id": proposal_id, "action": action.id, "label": action.label,
            "section": action.section, "anchor": preview.get("anchor"),
            "before": preview["before"], "after": preview["after"],
            "warnings": preview.get("warnings", []), "destructive": action.destructive,
        })
        return f'הצעה נוצרה וממתינה לאישור ידני של הצוות: {preview["after"]}'

    try:
        action.apply(resolved)
    except ValueError as e:
        return str(e)
    return f'בוצע מיידית (לא דרש אישור): {preview["after"]}'


def turn(staff_message, session_id=None):
    """Runs one staff message through the tool-calling loop until the model
    stops calling tools (a plain text reply) or _MAX_TOOL_ROUNDS is reached.
    Every round is one llm_providers.tool_chat call; a round can carry
    several tool calls (the model may act on more than one thing in a single
    message), each dispatched and fed back before the next round.

    Returns {"text", "proposals", "session_id"} — proposals is a list (empty
    on most turns) of gated write results awaiting approval via apply()."""
    session_id, session = _get_session(session_id)
    session["messages"].append({"role": "user", "content": staff_message})

    providers = bot_core.get_providers()
    system_prompt = _SYSTEM_PROMPT.format(
        today=_today_str(), glossary=_GLOSSARY, how_it_works=agent_tools._HOW_IT_WORKS,
    )
    tools = agent_tools.all_tool_schemas()

    proposals = []
    final_text = None

    for _ in range(_MAX_TOOL_ROUNDS):
        try:
            resp = llm_providers.tool_chat(providers, system_prompt, session["messages"], tools)
        except RuntimeError as e:
            logger.error(f"Agent tool_chat failed: {e}")
            final_text = "לא הצלחתי להתחבר לשירות ה-AI כרגע. נסה/י שוב בעוד רגע."
            break

        if not resp["tool_calls"]:
            final_text = resp["text"] or "לא הבנתי את הבקשה — אפשר לנסח אותה אחרת?"
            session["messages"].append({"role": "assistant", "content": final_text, "tool_calls": []})
            break

        session["messages"].append({
            "role": "assistant", "content": resp["text"], "tool_calls": resp["tool_calls"],
        })
        for tc in resp["tool_calls"]:
            result_text = _dispatch_tool_call(session, tc, proposals)
            session["messages"].append({
                "role": "tool", "tool_call_id": tc["id"], "name": tc["name"], "content": result_text,
            })
    else:
        final_text = (
            "הבקשה דורשת יותר צעדים ממה שאפשר להשלים בפנייה אחת — "
            "אפשר לפרק אותה לכמה הודעות, או לבדוק אם חלק כבר בוצע."
        )

    session["updated_at"] = time.time()
    _trim_messages(session)
    return {"text": final_text, "proposals": proposals, "session_id": session_id}


def apply(proposal_id, session_id=None):
    """Executes an already-approved proposal by its opaque id. Raises
    ValueError (-> 400 in app.py) for anything the staff member should be
    told in Hebrew: an expired/replayed id, or the action's own apply()
    refusing because the underlying data moved since propose(). Records a
    system-tagged confirmation into the session's history so a follow-up
    ("did that go through?") is grounded, and drops the id from the
    session's pending queue so a stale reject() can't target it."""
    _evict_expired_pending()
    entry = _PENDING.pop(proposal_id, None)
    if entry is None:
        raise ValueError("ההצעה פגה או כבר בוצעה. נסח את הבקשה מחדש.")

    action = agent_actions.ACTIONS[entry["action_id"]]
    result = action.apply(entry["resolved"])

    session = _SESSIONS.get(session_id) if session_id else None
    if session is not None:
        if proposal_id in session["pending_queue"]:
            session["pending_queue"].remove(proposal_id)
        session["messages"].append(_system_note(f'הצעה עבור "{action.label}" אושרה ובוצעה על ידי הצוות.'))
        session["updated_at"] = time.time()
    return result, action.needs_rebuild


def reject(session_id):
    """Rejects the head of the session's pending-proposal queue — the
    frontend only ever surfaces one proposal at a time (head-of-queue), so
    "reject" with no explicit id means "this one, the one currently shown."
    A session with nothing pending is a harmless no-op."""
    _evict_sessions()
    session = _SESSIONS.get(session_id)
    if not session or not session["pending_queue"]:
        return
    proposal_id = session["pending_queue"].pop(0)
    entry = _PENDING.pop(proposal_id, None)
    if entry is not None:
        action = agent_actions.ACTIONS.get(entry["action_id"])
        label = action.label if action else entry["action_id"]
        session["messages"].append(_system_note(f'הצעה עבור "{label}" נדחתה על ידי הצוות.'))
        session["updated_at"] = time.time()


def reset(session_id):
    """Explicit "start over" — wipes the conversation and drops every
    proposal still pending for this session from the global store too, so a
    stale id from before the reset can't be approved after the fact."""
    session = _SESSIONS.get(session_id)
    if session is None:
        return
    for proposal_id in session["pending_queue"]:
        _PENDING.pop(proposal_id, None)
    session["messages"] = []
    session["shown"] = {}
    session["pending_queue"] = []
    session["updated_at"] = time.time()
