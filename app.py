"""
app.py

FastAPI backend for the staff web app. Reuses bot_core.py and drive_sync.py
unchanged — same model-building logic as telegram_bot.py, just served over
HTTP instead of polling Telegram. Every model reply is structured JSON
(bot_core.BotReply); when it comes back unresolved and flagged as an actual
complaint, this endpoint logs it to Sheets via sheets_write.py.
"""

import asyncio
import datetime
import logging
import os
import sys
import threading
import time
import uuid

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

import agent
import agent_context
import bot_core
import complaint_colors
import drive_sync
import kb_render
import notices_render
import roster_parse
import roster_render
import roster_solver
import schedule_render
import sheets_write

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

SYNC_INTERVAL_SECONDS = 300  # matches telegram_bot.py

model = None
sessions = {}
# /ask and /reset are sync routes (see ask()'s comment), so Starlette runs
# them on worker threads and two members can be mid-request at once. This
# guards the dict itself — creating/replacing an entry, and iterating it in
# rebuild_model() while a request is adding one. It deliberately does NOT
# cover the LLM call: holding it across a 3-10s turn would re-serialize
# exactly what moving off the event loop was meant to unblock. Per-session
# serialization isn't needed — one member is one session, and their own turns
# are already sequential.
_SESSIONS_LOCK = threading.Lock()


def initialize_gemini():
    global model
    try:
        bot_core.configure_providers()
    except RuntimeError as e:
        print(f"Error: {e}")
        sys.exit(1)

    print("Loading bot files...")

    try:
        model = bot_core.build_model()
    except Exception as e:
        print(f"Error building model on startup: {e}")
        sys.exit(1)

    print("Model initialized successfully.")


def rebuild_model():
    """Rebuilds the model from knowledge_base/*.txt and refreshes every active
    session onto it. Shared by the Drive-sync loop and the KB-editing API —
    both change the same files on disk and need the same follow-up.

    Swaps each session's system instruction in place (update_system_instruction)
    rather than starting a fresh chat — the same approach telegram_bot.py
    already uses — so a staff edit approved mid-conversation doesn't wipe a
    member's in-flight chat history."""
    global model
    new_model = bot_core.build_model()
    model = new_model
    with _SESSIONS_LOCK:
        active = list(sessions.values())  # snapshot: /ask may add one mid-loop
    refreshed = 0
    for session in active:
        session.update_system_instruction(model.system_instruction)
        refreshed += 1
    logger.info(f"Model rebuilt. {refreshed} active session(s) updated with new knowledge.")


async def periodic_knowledge_sync():
    """Background loop: re-syncs Drive and rebuilds the model when it changes."""
    while True:
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)
        try:
            changed = drive_sync.sync_all()
        except Exception as e:
            logger.error(f"Drive sync failed: {e}")
            continue

        if not changed:
            continue

        logger.info("Knowledge base changed in Drive — rebuilding model...")
        try:
            rebuild_model()
        except Exception as e:
            logger.error(f"Rebuild failed after Drive sync, keeping previous model: {e}")


app = FastAPI(title="Sport Center Staff Assistant")

# No auth yet — restrict this to the actual frontend origin once deployed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup():
    try:
        drive_sync.sync_all()
    except Exception as e:
        print(f"⚠️  Initial Drive sync failed, using local files as-is: {e}")

    notices_render.render_special_instructions()
    initialize_gemini()
    try:
        _load_ensure_months()  # materializes current+next month on disk at boot, not just on first request
    except Exception as e:
        logger.error(f"Schedule month bootstrap failed: {e}")
    asyncio.create_task(periodic_knowledge_sync())


class AskRequest(BaseModel):
    message: str
    session_id: str | None = None
    staff_name: str | None = None


class AskResponse(BaseModel):
    reply: str
    session_id: str
    resolved: bool
    is_complaint: bool
    category: str
    logged_to_sheets: bool | None = None
    log_detail: str | None = None


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest):
    # Deliberately sync (`def`, not `async def`): chat.send_message() is a
    # blocking call that waits on the model for seconds, and under `async def`
    # it blocked the whole event loop for that entire time — every other
    # request on the server, not just this member's. Starlette runs a sync
    # route on a worker thread instead. Same reasoning and same fix as
    # /api/agent got on 2026-08-20; this route was missed then and only
    # caught on 2026-08-25 while measuring L2 latency.
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="message must not be empty")

    session_id = req.session_id or str(uuid.uuid4())

    with _SESSIONS_LOCK:
        if session_id not in sessions:
            sessions[session_id] = model.start_chat()
            logger.info(f"Session created for {session_id}")
        chat = sessions[session_id]

    try:
        response = chat.send_message(bot_core.date_context_prefix(req.message))
    except Exception as e:
        logger.error(f"Error calling Gemini API for session {session_id}: {e}")
        raise HTTPException(status_code=502, detail="Error contacting the assistant. Please try again shortly.")

    try:
        parsed = bot_core.parse_reply(response.text)
    except ValueError as e:
        logger.error(f"Malformed structured reply for session {session_id}: {e}")
        raise HTTPException(status_code=502, detail="The assistant returned an unexpected response. Please try again.")

    logged_to_sheets = None
    log_detail = None
    # complaint_ready gates the write: while the bot is still collecting intake
    # details (customer name/phone) mid-conversation, don't log a partial row.
    if not parsed.resolved and parsed.is_complaint and parsed.complaint_ready:
        logged_to_sheets, log_detail = sheets_write.log_complaint(
            category=parsed.category,
            summary=parsed.complaint_summary,
            raw_input=req.message,
            bot_reply=parsed.reply,
            customer_name=parsed.customer_name,
            customer_id=parsed.customer_id,
            customer_phone=parsed.customer_phone,
            log_category=parsed.log_category,
        )
        logger.info(f"Complaint logged for session {session_id}: ok={logged_to_sheets} ({log_detail})")

    return AskResponse(
        reply=parsed.reply,
        session_id=session_id,
        resolved=parsed.resolved,
        is_complaint=parsed.is_complaint,
        category=parsed.category,
        logged_to_sheets=logged_to_sheets,
        log_detail=log_detail,
    )


@app.post("/reset", response_model=AskResponse)
def reset(req: AskRequest):
    session_id = req.session_id or str(uuid.uuid4())
    with _SESSIONS_LOCK:
        sessions[session_id] = model.start_chat()
    logger.info(f"Session reset for {session_id}")
    return AskResponse(reply="", session_id=session_id, resolved=True, is_complaint=False, category="אחר")


@app.get("/health")
async def health():
    return {"status": "ok", "model_loaded": model is not None}


class AgentRequest(BaseModel):
    staff_message: str
    session_id: str | None = None


class AgentApplyRequest(BaseModel):
    proposal_id: str
    session_id: str | None = None


class AgentSessionRequest(BaseModel):
    session_id: str


@app.get("/api/agent/actions")
async def agent_actions_list():
    return agent.list_actions()


@app.post("/api/agent")
def agent_propose(req: AgentRequest):
    # Deliberately a plain (non-async) route: Starlette then runs it in a
    # worker thread instead of on the event loop, so a same-session
    # /api/agent/reset call sent while this is still mid-flight can
    # actually execute concurrently and stop it — see agent.py's
    # _STATE_LOCK docstring. An async def here calling agent.turn()'s
    # blocking LLM call directly would freeze the whole event loop for the
    # duration, and reset() could never preempt anything.
    try:
        return agent.turn(req.staff_message, req.session_id)
    except Exception as e:
        # agent.turn() already turns every model/tool mistake it can
        # attribute to a specific cause into Hebrew text or a validation
        # error inside the loop — reaching this branch means an actual
        # infra failure (all LLM providers down, a context builder hitting
        # a real I/O error), not something a model slip-up caused.
        logger.error(f"Agent turn failed: {e}")
        raise HTTPException(status_code=502, detail="הסוכן לא הצליח להשיב. נסה שוב.")


@app.post("/api/agent/reject")
async def agent_reject(req: AgentSessionRequest):
    # Rejects the head of the session's pending-proposal queue — the
    # conversation itself is kept (unlike reset) so a follow-up correction
    # still has full context to work from.
    agent.reject(req.session_id)
    return {"status": "ok"}


@app.post("/api/agent/reset")
async def agent_reset(req: AgentSessionRequest):
    agent.reset(req.session_id)
    return {"status": "ok"}


def _current_month_key():
    return schedule_render.month_key_for(datetime.date.today())


def _load_ensure_months():
    """Every schedule read goes through this — guarantees the current and
    next month both exist (no cron needed for rollover: the first request
    after midnight on the 1st just creates the new month), and persists
    only when something was actually missing."""
    book = schedule_render.load_book()
    book, changed = schedule_render.ensure_months(book)
    if changed:
        schedule_render.save_book(book)
    return book


@app.get("/api/schedule")
async def get_schedule():
    # Back-compat shape: the current calendar month, flat. New callers use
    # /api/schedule/months + /api/schedule/{month_key} to see and edit both.
    book = _load_ensure_months()
    schedule = schedule_render.get_month(book, _current_month_key())
    if schedule is None:
        raise HTTPException(status_code=404, detail="No schedule created yet")
    return schedule


@app.put("/api/schedule")
async def put_schedule(schedule: dict):
    schedule_render.save_schedule(schedule_render.normalize_schedule(schedule))
    # Deliberately NOT written into knowledge_base/ automatically — publishing a
    # schedule the bot relies on is a distinct, deliberate action (see /publish),
    # not something that should happen on every keystroke-driven save.
    return {"status": "ok"}


@app.get("/api/schedule/months")
async def get_schedule_months():
    book = _load_ensure_months()
    current_key = _current_month_key()
    published_keys = set(book.get("published") or [])
    return [
        {
            "key": key,
            "hebrew_month": month["hebrew_month"],
            "year": month["year"],
            "is_published": key in published_keys,
            "is_current": key == current_key,
        }
        for key, month in sorted(book.get("months", {}).items())
    ]


class SchedulePublishRequest(BaseModel):
    month_key: str


@app.post("/api/schedule/publish")
async def publish_schedule(req: SchedulePublishRequest):
    try:
        path = schedule_render.publish_month(req.month_key)
        rebuild_model()
    except ValueError:
        raise HTTPException(status_code=404, detail="No schedule to publish")
    except Exception as e:
        logger.error(f"Schedule publish failed: {e}")
        raise HTTPException(status_code=502, detail="הפרסום נכשל. בדוק את הלוג.")
    return {"status": "ok", "path": os.path.basename(path)}


@app.get("/api/schedule/export")
async def export_schedule(month: str | None = None):
    book = _load_ensure_months()
    schedule = schedule_render.get_month(book, month or _current_month_key())
    if schedule is None:
        raise HTTPException(status_code=404, detail="No schedule to export")
    text = schedule_render.render_schedule_text(schedule)
    filename = schedule_render.filename_for(schedule)
    # Content-Disposition headers must be latin-1; the Hebrew filename needs the
    # RFC 5987 filename*= form (a plain ASCII fallback name covers old clients).
    from urllib.parse import quote
    disposition = f"attachment; filename=schedule.txt; filename*=UTF-8''{quote(filename)}"
    return PlainTextResponse(text, headers={"Content-Disposition": disposition})


@app.get("/api/schedule/{month_key}")
async def get_schedule_month(month_key: str):
    # Registered after the literal /months, /publish, /export routes above —
    # FastAPI matches path routes in registration order, and this catch-all
    # would otherwise swallow those.
    book = _load_ensure_months()
    schedule = schedule_render.get_month(book, month_key)
    if schedule is None:
        raise HTTPException(status_code=404, detail="No schedule for that month")
    return schedule


@app.put("/api/schedule/{month_key}")
async def put_schedule_month(month_key: str, schedule: dict):
    # month_key is a URL convenience, not the source of truth — the schedule
    # dict's own start_date decides which slot it's saved into (see
    # schedule_render.save_schedule), same as the bare PUT above.
    schedule_render.save_schedule(schedule_render.normalize_schedule(schedule))
    return {"status": "ok"}


@app.post("/api/agent/apply")
async def agent_apply(req: AgentApplyRequest):
    try:
        result, needs_rebuild = agent.apply(req.proposal_id, req.session_id)
    except ValueError as e:
        # An expired/replayed proposal id, or the action's own staleness
        # check refusing because the underlying data moved since propose() —
        # both are things to tell the staff member in Hebrew, not a 502.
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Agent apply failed: {e}")
        raise HTTPException(status_code=502, detail="השינוי לא בוצע. נסה שוב.")

    if needs_rebuild:
        try:
            rebuild_model()
        except Exception as e:
            logger.error(f"Rebuild failed after agent apply: {e}")
            raise HTTPException(status_code=502, detail="נשמר, אך הבוט נכשל בטעינה מחדש. בדוק את הלוג.")

    return {"status": "ok", "result": result}


@app.get("/api/roster")
async def get_roster():
    roster = roster_render.load_roster()
    if roster is None:
        raise HTTPException(status_code=404, detail="No roster created yet")
    return roster


@app.put("/api/roster")
async def put_roster(roster: dict):
    # Roster edits (workers, slots, coverage) never touch the bot's knowledge
    # base — staff shifts are internal, needs_rebuild is never true here.
    roster_render.save_roster(roster_render.normalize_roster(roster))
    return {"status": "ok"}


@app.get("/api/roster/week/{sunday}")
async def get_roster_week(sunday: str):
    roster = roster_render.load_roster()
    if roster is None:
        raise HTTPException(status_code=404, detail="No roster created yet")
    return roster_render.get_week(roster, sunday)


@app.put("/api/roster/week/{sunday}")
async def put_roster_week(sunday: str, week: dict):
    roster = roster_render.load_roster()
    if roster is None:
        raise HTTPException(status_code=404, detail="No roster created yet")
    roster = roster_render.set_week(roster, sunday, week)
    roster_render.save_roster(roster)
    return {"status": "ok"}


class RosterGenerateAnswer(BaseModel):
    question: str
    answer: str


class RosterGenerateRequest(BaseModel):
    answers: list[RosterGenerateAnswer] | None = None


@app.post("/api/roster/week/{sunday}/generate")
def generate_roster_week(sunday: str, req: RosterGenerateRequest):
    # Sync for the same reason as /ask above — roster_parse.parse_week() sends
    # a real (blocking) Gemini call, so under `async def` the dashboard's
    # auto-fill button froze the entire backend for its duration. Found by
    # checking for siblings of the /ask bug rather than waiting for it to be
    # reported separately.
    roster = roster_render.load_roster()
    if roster is None:
        raise HTTPException(status_code=404, detail="No roster created yet")
    week = roster_render.get_week(roster, sunday)

    try:
        answers = [a.model_dump() for a in req.answers] if req.answers else None
        parsed = roster_parse.parse_week(roster, sunday, week, answers=answers)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Roster parse failed: {e}")
        raise HTTPException(status_code=502, detail="הסוכן לא הצליח לנתח את ההערות. נסה שוב.")

    if parsed["status"] == "questions":
        return {
            "status": "questions",
            "questions": parsed["questions"],
            "constraints": parsed["constraints_display"],
        }

    result = roster_solver.solve_week(
        roster, sunday, constraints=parsed["constraints_solver"], locked=week["assignments"],
        book=schedule_render.load_book(),
    )
    next_week = dict(week)
    next_week["assignments"] = result["assignments"]
    next_week["solver_notes"] = result["solver_notes"]
    roster = roster_render.set_week(roster, sunday, next_week)
    roster_render.save_roster(roster)

    return {
        "status": "draft",
        "assignments": result["assignments"],
        "unfilled": result["unfilled"],
        "conflicts": result["conflicts"],
        "solver_notes": result["solver_notes"],
        "constraints": parsed["constraints_display"],
    }


@app.get("/api/roster/week/{sunday}/export")
async def export_roster_week(sunday: str):
    roster = roster_render.load_roster()
    if roster is None:
        raise HTTPException(status_code=404, detail="No roster created yet")
    text = roster_render.render_week_text(roster, sunday)
    filename = roster_render.filename_for(sunday)
    from urllib.parse import quote
    disposition = f"attachment; filename=roster.txt; filename*=UTF-8''{quote(filename)}"
    return PlainTextResponse(text, headers={"Content-Disposition": disposition})


@app.get("/api/kb")
async def get_kb():
    return kb_render.load_kb()


@app.put("/api/kb")
async def put_kb(kb: dict):
    kb_render.save_kb(kb)
    kb_render.render_all(kb=kb)
    try:
        rebuild_model()
    except Exception as e:
        logger.error(f"Rebuild failed after KB edit: {e}")
        raise HTTPException(status_code=502, detail="Saved, but the assistant failed to reload. Check the server log.")
    return {"status": "ok"}


class NoticeIn(BaseModel):
    text: str
    active: bool = True
    expires_on: str | None = None  # YYYY-MM-DD, or None = never expires


class NoticePatch(BaseModel):
    text: str | None = None
    active: bool | None = None
    expires_on: str | None = None
    # exclude_none below means "expires_on omitted" and "expires_on
    # explicitly cleared" both arrive as None — this flag disambiguates an
    # intentional clear from "don't touch the field".
    clear_expiry: bool = False


def _apply_notices():
    """Re-renders special_instructions.txt and reloads the model — the same
    follow-up a KB edit needs, since both change what build_model() reads."""
    notices_render.render_special_instructions()
    try:
        rebuild_model()
    except Exception as e:
        logger.error(f"Rebuild failed after notice change: {e}")
        raise HTTPException(status_code=502, detail="Saved, but the assistant failed to reload. Check the server log.")


@app.get("/api/notices")
async def list_notices():
    return notices_render.load_swept()


@app.post("/api/notices")
async def create_notice(body: NoticeIn):
    notices = notices_render.load_notices()
    notice = notices_render.new_notice(body.text, body.active, body.expires_on)
    notices.append(notice)
    notices_render.save_notices(notices)
    _apply_notices()
    return notice


@app.patch("/api/notices/{notice_id}")
async def patch_notice(notice_id: str, body: NoticePatch):
    notices = notices_render.load_notices()
    for notice in notices:
        if notice["id"] == notice_id:
            fields = body.model_dump(exclude_none=True, exclude={"clear_expiry"})
            # Reactivating a notice past its own expiry date would otherwise
            # get silently flipped back off by the next expiry sweep — the
            # "הפעל" button would visibly do nothing. Clear the stale date
            # so activation actually takes, unless this same request is
            # itself setting a new expires_on.
            cleared_stale_expiry = (
                fields.get("active") is True
                and "expires_on" not in fields
                and not body.clear_expiry
                and notices_render.reactivating_clears_stale_expiry(notice, True)
            )
            if cleared_stale_expiry:
                fields["expires_on"] = None
            for field, value in fields.items():
                notice[field] = value
            if body.clear_expiry:
                notice["expires_on"] = None
            notices_render.save_notices(notices)
            _apply_notices()
            return {**notice, "cleared_stale_expiry": cleared_stale_expiry}
    raise HTTPException(status_code=404, detail="Notice not found")


@app.delete("/api/notices/{notice_id}")
async def delete_notice(notice_id: str):
    notices = notices_render.load_notices()
    remaining = [n for n in notices if n["id"] != notice_id]
    if len(remaining) == len(notices):
        raise HTTPException(status_code=404, detail="Notice not found")
    notices_render.save_notices(remaining)
    _apply_notices()
    return {"status": "ok"}


# If a 6th action needs its own field, convert this to a Pydantic
# discriminated union instead of adding another optional field.
class ComplaintAction(BaseModel):
    action: str  # "assign" | "handled" | "dismiss" | "edit" | "update"
    note: str | None = None
    handled_by: str | None = None
    details: str | None = None
    fields: dict[str, str] | None = None  # action="update"


class ComplaintCreate(BaseModel):
    customer_name: str = ""
    customer_id: str = ""
    customer_phone: str = ""
    details: str = ""
    topic: str = "אחר"
    date: str  # ISO "YYYY-MM-DD" — the only place a year exists; column D has none
    logged_by: str | None = None
    assigned_to: str = ""


# Registered before /api/complaints/{row} — same reasoning as the schedule
# routes above: a literal path segment must be declared ahead of a
# path-parameter route it could otherwise collide with.
@app.get("/api/complaints/months")
async def get_complaint_months():
    try:
        return sheets_write.list_months()
    except Exception as e:
        logger.error(f"Failed to list complaint months: {e}")
        raise HTTPException(status_code=502, detail="Could not read the פניות ציבור sheet. Check the server log.")


@app.get("/api/complaints")
async def list_complaints(scope: str = "month", month: str | None = None):
    try:
        if scope == "all":
            return sheets_write.get_all_complaints()
        tab = sheets_write.tab_for_key(month) if month else None
        return sheets_write.get_complaints(tab=tab)
    except Exception as e:
        logger.error(f"Failed to read complaints: {e}")
        raise HTTPException(status_code=502, detail="Could not read the פניות ציבור sheet. Check the server log.")


@app.post("/api/complaints")
async def create_complaint(body: ComplaintCreate):
    """Serves both the duplicate feature and manual creation. The target
    month comes only from `date` — column D (date_raised) has no year, so
    the year the row lands under is decided here, once, at creation time."""
    if body.topic not in sheets_write.TOPICS:
        raise HTTPException(status_code=400, detail=f"topic must be one of {sheets_write.TOPICS}")
    try:
        target = datetime.datetime.strptime(body.date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="date must be an ISO date, e.g. 2026-08-15")

    try:
        return sheets_write.create_complaint(
            target,
            customer_name=body.customer_name,
            customer_id=body.customer_id,
            customer_phone=body.customer_phone,
            details=body.details,
            topic=body.topic,
            logged_by=body.logged_by,
            assigned_to=body.assigned_to,
        )
    except Exception as e:
        logger.error(f"Failed to create complaint: {e}")
        raise HTTPException(status_code=502, detail="Could not write to the פניות ציבור sheet. Check the server log.")


@app.patch("/api/complaints/{row}")
async def patch_complaint(row: int, body: ComplaintAction, month: str | None = None):
    today = time.strftime("%d/%m")
    try:
        tab = sheets_write.tab_for_key(month) if month else None
        if body.action == "assign":
            sheets_write.update_complaint(row, tab=tab, assigned_to=body.handled_by or "קבלה")
        elif body.action == "handled":
            sheets_write.update_complaint(row, tab=tab, resolution=body.note or "טופל", resolved_date=today)
        elif body.action == "dismiss":
            sheets_write.update_complaint(row, tab=tab, resolution=body.note or "לא פנייה אמיתית — נסגר", resolved_date=today)
        elif body.action == "edit":
            text = (body.details or "").strip()
            if not text:
                raise HTTPException(status_code=400, detail="details must not be empty for action=edit")
            sheets_write.update_complaint(row, tab=tab, details=text)
        elif body.action == "update":
            fields = body.fields or {}
            if "date_raised" in fields:
                raise HTTPException(
                    status_code=400,
                    detail="date_raised can't be edited directly — it decides the month tab. Duplicate to a new date instead.",
                )
            unknown = set(fields) - set(sheets_write.EDITABLE_COLUMN_KEYS)
            if unknown:
                raise HTTPException(status_code=400, detail=f"unknown field(s): {sorted(unknown)}")
            if "topic" in fields and fields["topic"] not in sheets_write.TOPICS:
                raise HTTPException(status_code=400, detail=f"topic must be one of {sheets_write.TOPICS}")
            sheets_write.update_complaint(row, tab=tab, raw=True, **fields)
        else:
            raise HTTPException(status_code=400, detail="action must be assign, handled, dismiss, edit, or update")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update complaint row {row}: {e}")
        raise HTTPException(status_code=502, detail="Could not write to the פניות ציבור sheet. Check the server log.")
    return {"status": "ok"}


@app.delete("/api/complaints/{row}")
async def delete_complaint(row: int, month: str | None = None, expect: str | None = None):
    """expect is agent_context.fingerprint_complaint's output for the row the
    client thinks it's deleting — reusing the agent's own staleness check
    rather than inventing a second identity notion. Refuses (409) if the row
    has changed since the client last saw it, e.g. another staff member's
    edit landed first."""
    try:
        tab = sheets_write.tab_for_key(month) if month else sheets_write.current_tab()
        current = next((c for c in sheets_write.get_complaints(tab=tab) if c["row"] == row), None)
        if current is None:
            raise HTTPException(status_code=404, detail="Complaint not found")
        if expect is not None and agent_context.fingerprint_complaint(current) != expect:
            raise HTTPException(status_code=409, detail="המידע השתנה מאז הבקשה — רענן ונסה שוב")
        sheets_write.delete_complaint_row(tab, row)
        # The sheet just shifted every row below `row` up by one — any
        # manual row color keyed to this tab needs to follow, or it drifts
        # onto whatever complaint lands on the old row number next.
        colors = complaint_colors.load()
        complaint_colors.shift_after_delete(colors, tab, row)
        complaint_colors.save(colors)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete complaint row {row}: {e}")
        raise HTTPException(status_code=502, detail="Could not write to the פניות ציבור sheet. Check the server log.")
    return {"status": "ok"}


# Direct CRUD for the UI's own color controls (08-16: color picker on
# create/edit, the rules-manager dialog) — none of this needs a round trip
# through the agent. What stays agent-only (see agent_actions.py's
# complaint_color_rows/_rule) is *picking which rows/condition* — the free-
# text judgment over resolution/assigned_to that only the model can do.
# Once a color or a rule already exists, setting/editing/removing it is
# plain CRUD like every other direct endpoint in this file.
@app.get("/api/complaints/colors")
async def get_complaint_colors():
    return complaint_colors.load()


class ComplaintColorSet(BaseModel):
    month_tab: str
    row: int
    color: str | None = None  # None/"" clears any manual color on this row


@app.put("/api/complaints/colors/manual")
async def set_complaint_color(body: ComplaintColorSet):
    data = complaint_colors.load()
    if body.color:
        if body.color not in complaint_colors.COLORS:
            raise HTTPException(status_code=400, detail=f"color must be one of {complaint_colors.COLORS}")
        complaint_colors.set_manual(data, body.month_tab, body.row, body.color)
    else:
        complaint_colors.clear_manual(data, body.month_tab, body.row)
    complaint_colors.save(data)
    return {"status": "ok"}


class ComplaintColorCondition(BaseModel):
    field: str
    op: str
    value: str = ""


class ComplaintColorRulePatch(BaseModel):
    color: str
    label: str
    conditions: list[ComplaintColorCondition]


@app.post("/api/complaints/colors/rules")
async def create_complaint_color_rule(body: ComplaintColorRulePatch):
    if body.color not in complaint_colors.COLORS:
        raise HTTPException(status_code=400, detail=f"color must be one of {complaint_colors.COLORS}")
    if not body.conditions:
        raise HTTPException(status_code=400, detail="conditions must not be empty")
    conditions = [c.model_dump() for c in body.conditions]
    for c in conditions:
        if c["op"] not in complaint_colors.OPS:
            raise HTTPException(status_code=400, detail=f"op must be one of {complaint_colors.OPS}")
    data = complaint_colors.load()
    rule = complaint_colors.new_rule(body.color, body.label, conditions)
    data["rules"].append(rule)
    complaint_colors.save(data)
    return rule


@app.patch("/api/complaints/colors/rules/{rule_id}")
async def update_complaint_color_rule(rule_id: str, body: ComplaintColorRulePatch):
    data = complaint_colors.load()
    rule = next((r for r in data["rules"] if r["id"] == rule_id), None)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    if body.color not in complaint_colors.COLORS:
        raise HTTPException(status_code=400, detail=f"color must be one of {complaint_colors.COLORS}")
    if not body.conditions:
        raise HTTPException(status_code=400, detail="conditions must not be empty")
    conditions = [c.model_dump() for c in body.conditions]
    for c in conditions:
        if c["op"] not in complaint_colors.OPS:
            raise HTTPException(status_code=400, detail=f"op must be one of {complaint_colors.OPS}")
    rule["color"] = body.color
    rule["label"] = body.label
    rule["conditions"] = conditions
    complaint_colors.save(data)
    return rule


@app.delete("/api/complaints/colors/rules/{rule_id}")
async def delete_complaint_color_rule(rule_id: str):
    data = complaint_colors.load()
    remaining = [r for r in data["rules"] if r["id"] != rule_id]
    if len(remaining) == len(data["rules"]):
        raise HTTPException(status_code=404, detail="Rule not found")
    data["rules"] = remaining
    complaint_colors.save(data)
    return {"status": "ok"}
