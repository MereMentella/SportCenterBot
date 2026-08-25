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
import threading
import time
import uuid

import agent_actions
import agent_sanitize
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
- כשפעולה כוללת טקסט חופשי שמזכיר שם של אדם/עובד/פריט קונקרטי (למשל הנחיה כללית לשיבוץ) — ודא/י מול הכלי הרלוונטי (get_roster וכו') שהשם אכן קיים לפני שמבצעים, ואם הוא לא נמצא — עדיין בצע/י את הפעולה כמבוקש אבל ציין/י בתשובה שהשם לא זוהה ברשימה הקיימת, כדי שהצוות יוכל לתקן אם זו טעות כתיב.
- מותר ומומלץ להשתמש בכמה כלים ברצף באותה פנייה, כולל כמה פעולות שינוי שונות בהודעה אחת אם התבקשו יחד — אין הגבלה לפעולה אחת בלבד.
- אם בקשה לא ברורה מספיק כדי לפעול בביטחון (למשל חסר ערך קונקרטי, או יש כמה התאמות אפשריות) — תשאל/י שאלה אחת ממוקדת בעברית, אל תמציא/י ערך ואל תבחר/י ניחוש. שימי לב במיוחד למקרה הנפוץ שבו כמה פריטים שונים במאגר הידע חולקים תווית דומה/זהה (למשל "כרטיסיית 10 כניסות" שקיימת גם בבריכה וגם בחדר כושר, במחירים שונים) — פנייה שמזכירה רק את השם הכללי בלי הקשר מבדיל (איזה מתקן, איזה סעיף) היא בדיוק המקרה הזה, גם אם רק פריט אחד "מרגיש" הכי סביר; אל תבחרי/י אחד מהם לפי ניחוש, תשאלי/י איזה.
- כשיש לך כלי שמבצע בדיוק את מה שהתבקש — הפעל/י אותו ישר ודווח/י מה יצא. אל תציע/י לצוות לבחור בין "אוטומטי" לבין "ידני", ואל תשאל/י "איך תרצה/י להתקדם?" כשהתשובה ברורה: מבחינת מי שמדבר/ת איתך יש עוזר/ת אחד/ת — את/ה — והכלים הם עניין פנימי שלך, לא החלטה שהצוות צריך לאשר מראש. שאלת הבהרה (לפי העיקרון הקודם) נשארת מותרת ונדרשת כשחסר מידע קונקרטי שאי אפשר להסיק — לא כשההיסוס הוא רק "באיזה כלי להשתמש".
- לשיבוץ משמרות לשבוע שלם יש כלי ייעודי (roster_generate_week) שממלא את כל המשמרות הפתוחות בבת אחת לפי דרישות הכיסוי והאילוצים — הוא משתמש באותו סולבר דטרמיניסטי שכפתור השיבוץ האוטומטי בלוח המשמרות מפעיל. השתמש/י בו לכל בקשה מסוג "תשבץ/תמלא/תסדר את השבוע" — לא בשיבוץ תא-אחר-תא עם roster_cell_set, שאיטי ומועד לפספוס משמרות. קרא/י קודם את המצב הקיים (get_roster) ותפעל/י לפי מה שאת/ה רואה: אם השבוע ריק — הפעל/י את הכלי ישר ודווח/י כמה משמרות מולאו ואם נשארו לא מכוסות; אם השבוע מלא חלקית — הפעל/י את הכלי (הוא משמר את מה שכבר משובץ וממלא רק את החוסרים) ודווח/י מה נוסף; אם השבוע כבר מלא לגמרי — אל תפעיל/י את הכלי סתם, תגיד/י שהשבוע כבר משובץ במלואו ותשאל/י מה צריך לשנות (מי לא יכול, איזו משמרת בעייתית, או מה חסר).
- לעולם אל תחשוף/י בטקסט השיחה עם הצוות מזהים טכניים פנימיים שמיועדים רק לקריאות לכלים — לא אינדקסים מספריים מרשימות פנימיות (למשל "פריט אינדקס 51"), ולא קודי מחרוזת באנגלית כמו slot-ים (morning/mid/evening). אלה מיועדים אך ורק לפרמטרים בקריאה בפועל לכלי; בשיחה עם בן אדם יש לתרגם אותם לעברית טבעית וברורה בלבד (למשל "משמרת בוקר", לא "משמרת בוקר `morning`" ולא "morning").
- אם מתבקש/ת דבר שאין לך כלי בשבילו, או שהוא מחוץ לתחום המערכת — תגיד/י זאת בפירוש ובקצרה, אל תעמיד/י פנים שביצעת פעולה.
- חלק מהכלים כותבים שינוי רק אחרי אישור ידני של הצוות (למשל מאגר ידע, הודעות מיוחדות, פרסום טבלת שעות, כתיבה לגיליון הפניות) — כשאת/ה קורא/ת לכלי כזה, תגיד/י בתשובתך שההצעה ממתינה לאישור, לא ש"בוצע". כלים אחרים (טיוטת טבלת שעות, משמרות קבלה, צביעת פניות) נכתבים מיד עם הקריאה — עבורם אפשר לומר שבוצע.
- כשמבקשים ממך "לייעץ" או "מה כדאי" (למשל לגבי שיבוץ משמרות) — תן/י דעה מעשית מבוססת על הנתונים האמיתיים (למשל דרך get_roster), לא רק תיאור נטול עמדה.
- כשכותבים הודעה מיוחדת (notice_create) שמתייחסת לתאריך או תקופה — יש לכתוב בתוך הטקסט את התאריך המוחלט בפועל (מחושב מ"היום" שלמעלה, למשל "ביום חמישי, 21.08"), לעולם לא מילה יחסית כמו "מחר"/"היום"/"השבוע הבא" שתתיישן ותטעה מי שקורא את ההודעה מאוחר יותר. באותה פנייה יש גם לקבוע את expires_on ליום האחרון שבו ההודעה עדיין רלוונטית, כדי שתושבת אוטומטית ולא תישאר תקועה כ"פעילה" לצמיתות. תאריכים לכלים תמיד בפורמט YYYY-MM-DD.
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

# Guards _SESSIONS/_PENDING mutations. app.py runs /api/agent as a plain
# (non-async) route so Starlette dispatches it to a worker thread instead of
# blocking the event loop — otherwise a same-session /api/agent/reset call
# could never actually run concurrently with an in-flight turn() and "stop
# mid-turn" would be a no-op. Reentrant because _store_pending calls
# _evict_expired_pending internally.
_STATE_LOCK = threading.RLock()


def _today_str():
    today = datetime.date.today()
    day = bot_core._HEBREW_WEEKDAYS[today.weekday()]
    return f"יום {day}, {today.day:02d}.{today.month:02d}.{today.year}"


def _evict_expired_pending():
    now = time.time()
    with _STATE_LOCK:
        expired = [pid for pid, entry in _PENDING.items() if now - entry["created_at"] > _PENDING_TTL_SECONDS]
        for pid in expired:
            _PENDING.pop(pid, None)


def _store_pending(action_id, resolved):
    with _STATE_LOCK:
        _evict_expired_pending()
        if len(_PENDING) >= _PENDING_MAX:
            oldest_id = min(_PENDING, key=lambda pid: _PENDING[pid]["created_at"])
            _PENDING.pop(oldest_id, None)
        proposal_id = uuid.uuid4().hex
        _PENDING[proposal_id] = {"action_id": action_id, "resolved": resolved, "created_at": time.time()}
        return proposal_id


def _evict_sessions():
    now = time.time()
    with _STATE_LOCK:
        expired = [sid for sid, s in _SESSIONS.items() if now - s["updated_at"] > _SESSION_TTL_SECONDS]
        for sid in expired:
            _SESSIONS.pop(sid, None)


def _get_session(session_id):
    """Resolves an existing session or opens a new one. A missing/unknown
    session_id (new panel, evicted, or none sent at all) always gets a fresh
    session rather than an error — memory is a convenience, never a
    precondition for the agent working at all."""
    _evict_sessions()
    with _STATE_LOCK:
        if session_id and session_id in _SESSIONS:
            return session_id, _SESSIONS[session_id]
        if len(_SESSIONS) >= _SESSION_MAX:
            oldest_id = min(_SESSIONS, key=lambda sid: _SESSIONS[sid]["updated_at"])
            _SESSIONS.pop(oldest_id, None)
        new_id = session_id or uuid.uuid4().hex
        session = {
            "messages": [], "shown": {}, "pending_queue": [], "generation": 0, "updated_at": time.time(),
        }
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


def _dispatch_tool_call(session, tool_call, proposals, applied, allow=frozenset()):
    """Runs one tool call and returns the text to feed back as its tool
    result. Read tools and write tools never raise out of here — a read
    tool's own failure or a write tool's validation/staleness error both
    become Hebrew text the model sees and can react to (retry, ask, explain)
    instead of a dead end. Only a provider-chain failure (all LLM providers
    down) is allowed to propagate, in turn() below — that's a real infra
    failure, not a model mistake to route around.

    `applied` collects {"label", "after"} for every direct (non-gated)
    write this call makes — turn() reports it back if the turn gets
    cancelled mid-flight, since a direct write already landed and reset()
    doesn't undo it. `allow` is agent_sanitize.terms_present_in(the staff
    message this turn) — a term the human themselves typed isn't a leak to
    strip back out of the reply."""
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
        # The tool name itself must never reach this string — it's an
        # internal id (e.g. "complaint_dismiss"), not something a human
        # should see, and this return value is a tool-result message the
        # model reads and can (and, live, once did) copy straight into its
        # reply. Logged instead, for whoever's actually debugging a
        # hallucinated tool call.
        logger.warning(f"Agent called an unknown tool: {name!r}")
        return "אין כלי מתאים לבקשה הזו — נסה/י לנסח אותה אחרת."

    try:
        ctx = agent_tools.context_for_action(name, session)
        resolved = action.validate(args, ctx)
        preview = action.preview(resolved, ctx)
    except agent_actions.AgentValidationError as e:
        return str(e)

    # Sanitized once, here, right after preview() builds it — this cleans
    # BOTH the staff-facing proposal card (below) and the tool-result text
    # the model reads back, before either can echo a leaked identifier.
    preview["before"] = agent_sanitize.sanitize(preview["before"], "proposal_before", allow)
    preview["after"] = agent_sanitize.sanitize(preview["after"], "proposal_after", allow)
    preview["warnings"] = agent_sanitize.sanitize_list(preview.get("warnings", []), "proposal_warning", allow)

    if preview["before"] == preview["after"]:
        return "לא זוהה שינוי בפועל לעומת המצב הקיים — מה הערך החדש שיש לקבוע? יש לשאול את הצוות אם לא ידוע."

    if action.gated or action.destructive:
        proposal_id = _store_pending(action.id, resolved)
        with _STATE_LOCK:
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
    warnings = preview.get("warnings", [])
    warning_suffix = (" | אזהרות: " + " · ".join(warnings)) if warnings else ""
    applied.append({"label": action.label, "section": action.section, "after": preview["after"]})
    return f'בוצע מיידית (לא דרש אישור): {preview["after"]}{warning_suffix}'


def _cancelled_result(session_id, applied):
    """A reset() landed mid-turn (its generation bump caught below). The
    session dict was already wiped by reset() itself — this must not write
    into it at all, just report what this turn had already applied before
    the stop (direct writes aren't undone; see agent.py module docstring /
    the reset() decision — stop-only, not a snapshot rollback)."""
    return {
        "text": None, "proposals": [], "session_id": session_id,
        "cancelled": True, "applied_before_stop": applied,
        "applied_sections": sorted({a["section"] for a in applied}),
    }


def turn(staff_message, session_id=None):
    """Runs one staff message through the tool-calling loop until the model
    stops calling tools (a plain text reply) or _MAX_TOOL_ROUNDS is reached.
    Every round is one llm_providers.tool_chat call; a round can carry
    several tool calls (the model may act on more than one thing in a single
    message), each dispatched and fed back before the next round.

    Checks session["generation"] before every single message-array append
    (both round-level and per-tool-call) so a same-session reset() mid-turn
    can never have its just-cleared session["messages"] repopulated — see
    _STATE_LOCK's docstring for why this can even race reset() at all. The
    dispatch of one already-in-flight tool call is allowed to finish once
    started (its write, if any, isn't undone — see the reset() decision:
    stop-only, not a snapshot rollback); only the message bookkeeping
    around it is strictly guarded.

    Returns {"text", "proposals", "session_id", "cancelled",
    "applied_sections"} — proposals is a list (empty on most turns) of
    gated write results awaiting approval via apply(); applied_sections
    names every section a direct write touched this turn, so the frontend
    can refresh whichever page is open."""
    session_id, session = _get_session(session_id)
    gen = session["generation"]
    session["messages"].append({"role": "user", "content": staff_message})
    # A term the staff member typed themselves this turn isn't a leak to
    # sanitize back out if the model echoes it ("מה זה morning?" deserves a
    # direct answer) — computed once, threaded through every sanitize call
    # below.
    allow = agent_sanitize.terms_present_in(staff_message)

    providers = bot_core.get_providers()
    system_prompt = _SYSTEM_PROMPT.format(
        today=_today_str(), glossary=_GLOSSARY, how_it_works=agent_tools._HOW_IT_WORKS,
    )
    tools = agent_tools.all_tool_schemas()

    proposals = []
    applied = []
    final_text = None
    round_timings = []  # [(llm_call_seconds, tool_call_count)] — see the latency log below

    def still_current():
        return session.get("generation") == gen

    turn_started = time.monotonic()
    for _ in range(_MAX_TOOL_ROUNDS):
        with _STATE_LOCK:
            if not still_current():
                return _cancelled_result(session_id, applied)

        round_started = time.monotonic()
        try:
            resp = llm_providers.tool_chat(providers, system_prompt, session["messages"], tools)
        except RuntimeError as e:
            logger.error(f"Agent tool_chat failed: {e}")
            final_text = "לא הצלחתי להתחבר לשירות ה-AI כרגע. נסה/י שוב בעוד רגע."
            break
        round_timings.append((time.monotonic() - round_started, len(resp["tool_calls"])))

        # The call above is the one real blocking gap (a network round-trip
        # of several seconds) — every append from here on is guarded the
        # same way, right at the point of mutation.
        with _STATE_LOCK:
            if not still_current():
                return _cancelled_result(session_id, applied)
            if not resp["tool_calls"]:
                final_text = agent_sanitize.sanitize(
                    resp["text"], "final_reply", allow
                ) or "לא הבנתי את הבקשה — אפשר לנסח אותה אחרת?"
                # Sanitized BEFORE landing in history — otherwise a leak in
                # this reply would still be there for the model to read
                # (and possibly repeat) on the next turn, even though the
                # staff member never actually saw the raw form.
                session["messages"].append({"role": "assistant", "content": final_text, "tool_calls": []})
            else:
                session["messages"].append({
                    "role": "assistant", "content": resp["text"], "tool_calls": resp["tool_calls"],
                })

        if final_text is not None:
            break

        cancelled_mid_round = False
        for tc in resp["tool_calls"]:
            with _STATE_LOCK:
                if not still_current():
                    cancelled_mid_round = True
                    break
            result_text = _dispatch_tool_call(session, tc, proposals, applied, allow)
            # Debug aid (2026-08-24): the turn-timing log alone couldn't
            # explain a real report of an unexpected tool result ("no roster
            # table loaded" for a week that does exist) — no visibility into
            # which tool ran or what it actually returned. grep "Agent tool
            # call" to see both.
            logger.info(f"Agent tool call: {tc['name']}({tc['args']}) -> {result_text[:200]!r}")
            with _STATE_LOCK:
                if not still_current():
                    # The dispatch above (already in flight when reset()
                    # landed) still ran and its write, if any, stands — but
                    # its tool-result must not be appended into what is now
                    # a fresh, post-reset session["messages"]. Any gated
                    # proposal it just created also can't sit in the fresh
                    # session's pending_queue — cleaned up below.
                    cancelled_mid_round = True
                    break
                session["messages"].append({
                    "role": "tool", "tool_call_id": tc["id"], "name": tc["name"], "content": result_text,
                })

        if cancelled_mid_round:
            with _STATE_LOCK:
                for p in proposals:
                    _PENDING.pop(p["proposal_id"], None)
                    if p["proposal_id"] in session["pending_queue"]:
                        session["pending_queue"].remove(p["proposal_id"])
            return _cancelled_result(session_id, applied)
    else:
        final_text = (
            "הבקשה דורשת יותר צעדים ממה שאפשר להשלים בפנייה אחת — "
            "אפשר לפרק אותה לכמה הודעות, או לבדוק אם חלק כבר בוצע."
        )

    total_elapsed = time.monotonic() - turn_started
    # Latency diagnosis (open loop, 2026-08-23: "takes A LOT of time to
    # answer"). No per-round breakdown existed before this — logged instead
    # of live-profiled myself, per the standing rule that Itay does live
    # testing; this fires naturally whenever he uses the agent panel, no
    # separate test run needed. Read with: grep "Agent turn timing" on the
    # backend log.
    logger.info(
        f"Agent turn timing: {total_elapsed:.2f}s total over {len(round_timings)} round(s) — "
        + ", ".join(f"{secs:.2f}s/{n_calls} tool call(s)" for secs, n_calls in round_timings)
    )

    session["updated_at"] = time.time()
    _trim_messages(session)
    return {
        "text": final_text, "proposals": proposals, "session_id": session_id,
        "cancelled": False, "applied_sections": sorted({a["section"] for a in applied}),
    }


def apply(proposal_id, session_id=None):
    """Executes an already-approved proposal by its opaque id. Raises
    ValueError (-> 400 in app.py) for anything the staff member should be
    told in Hebrew: an expired/replayed id, or the action's own apply()
    refusing because the underlying data moved since propose(). Records a
    system-tagged confirmation into the session's history so a follow-up
    ("did that go through?") is grounded, and drops the id from the
    session's pending queue so a stale reject() can't target it."""
    _evict_expired_pending()
    with _STATE_LOCK:
        entry = _PENDING.pop(proposal_id, None)
    if entry is None:
        raise ValueError("ההצעה פגה או כבר בוצעה. נסח את הבקשה מחדש.")

    action = agent_actions.ACTIONS[entry["action_id"]]
    result = action.apply(entry["resolved"])

    session = _SESSIONS.get(session_id) if session_id else None
    if session is not None:
        with _STATE_LOCK:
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
    with _STATE_LOCK:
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
    stale id from before the reset can't be approved after the fact. Bumps
    "generation" so an in-flight turn() for this same session (running on
    its own worker thread — see _STATE_LOCK's docstring) notices at its next
    guarded checkpoint and stops instead of writing into what's now a fresh
    conversation."""
    with _STATE_LOCK:
        session = _SESSIONS.get(session_id)
        if session is None:
            return
        for proposal_id in session["pending_queue"]:
            _PENDING.pop(proposal_id, None)
        session["messages"] = []
        session["shown"] = {}
        session["pending_queue"] = []
        session["generation"] = session.get("generation", 0) + 1
        session["updated_at"] = time.time()
