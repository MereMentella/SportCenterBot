"""
app.py

FastAPI backend for the staff web app. Reuses bot_core.py and drive_sync.py
unchanged — same model-building logic as telegram_bot.py, just served over
HTTP instead of polling Telegram. Every model reply is structured JSON
(bot_core.BotReply); when it comes back unresolved and flagged as an actual
complaint, this endpoint logs it to Sheets via sheets_write.py.
"""

import asyncio
import logging
import os
import sys
import uuid

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import bot_core
import drive_sync
import sheets_write

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

SYNC_INTERVAL_SECONDS = 300  # matches telegram_bot.py

model = None
sessions = {}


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


async def periodic_knowledge_sync():
    """Background loop: re-syncs Drive and rebuilds the model when it changes."""
    global model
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
            new_model = bot_core.build_model()
        except Exception as e:
            logger.error(f"Rebuild failed after Drive sync, keeping previous model: {e}")
            continue

        model = new_model
        refreshed = 0
        for session_id in list(sessions.keys()):
            sessions[session_id] = model.start_chat()
            refreshed += 1
        logger.info(f"Model rebuilt. {refreshed} active session(s) refreshed with new knowledge.")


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

    initialize_gemini()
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
async def ask(req: AskRequest):
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="message must not be empty")

    session_id = req.session_id or str(uuid.uuid4())

    if session_id not in sessions:
        sessions[session_id] = model.start_chat()
        logger.info(f"Session created for {session_id}")

    chat = sessions[session_id]

    try:
        response = chat.send_message(req.message)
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
async def reset(req: AskRequest):
    session_id = req.session_id or str(uuid.uuid4())
    sessions[session_id] = model.start_chat()
    logger.info(f"Session reset for {session_id}")
    return AskResponse(reply="", session_id=session_id, resolved=True, is_complaint=False, category="אחר")


@app.get("/health")
async def health():
    return {"status": "ok", "model_loaded": model is not None}
