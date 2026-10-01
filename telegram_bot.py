import asyncio
import os
import sys
import logging
from dotenv import load_dotenv

load_dotenv()

# pyrefly: ignore [missing-import]
from telegram import Update
# pyrefly: ignore [missing-import]
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import bot_core
import drive_sync
import schedule_render
import sheets_write

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO, and Telegram's URLs carry the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

SYNC_INTERVAL_SECONDS = 300  # check Drive for changes every 5 minutes
LOCAL_CHECK_INTERVAL_SECONDS = 15  # check local files (L3 edits) every 15 seconds

model = None
sessions = {}

# A member must never hit a dead end without a way to reach a person, even
# when every AI provider is down.
ERROR_REPLY = (
    "מצטער, לא הצלחתי לענות כרגע. אפשר לנסות שוב בעוד דקה, "
    "או לפנות לקבלה בטלפון 08-6223399 או במייל lobbysport1@gmail.com."
)
# chat_id -> {telegram message_id: chat.turn_count() just before that message's turn}
# lets an edit rewind the session to right before the edited message and regenerate.
turn_index = {}


def initialize_gemini():
    """Startup-only: configures the API key and builds the first model. Exits on failure."""
    global model, _local_fingerprint
    try:
        bot_core.configure_providers()
    except RuntimeError as e:
        print(f"Error: {e}")
        sys.exit(1)

    print("Loading bot files...")

    _local_fingerprint = _local_inputs_fingerprint()
    try:
        model = bot_core.build_model()
    except Exception as e:
        print(f"Error building model on startup: {e}")
        sys.exit(1)

    print("Model initialized successfully.")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = model.start_chat()
    turn_index[chat_id] = {}
    welcome_text = (
        "שלום! ברוך הבא לבוט של מרכז הספורט. 🏊‍♂️🎾\n"
        "אני כאן כדי לענות על כל השאלות שלך. כיצד אוכל לעזור לך היום?"
    )
    await update.message.reply_text(welcome_text)
    logger.info(f"Session started for chat_id {chat_id}")


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = model.start_chat()
    turn_index[chat_id] = {}
    reset_text = "השיחה אותחלה מחדש בהצלחה! 🔄 כיצד אוכל לעזור לך כעת?"
    await update.message.reply_text(reset_text)
    logger.info(f"Session reset for chat_id {chat_id}")


async def _keep_typing(context, chat_id):
    """Telegram's 'typing…' indicator auto-expires after ~5s, but a real
    reply (LLM call + provider fallbacks) can take much longer — resend it
    every 4s until cancelled, so the indicator stays up for the whole wait
    instead of vanishing mid-response and reading as if something broke."""
    try:
        while True:
            await context.bot.send_chat_action(chat_id=chat_id, action="typing")
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass


async def _process_turn(chat_id, message_id, user_text, message, context):
    """Sends user_text through the chat session and replies. Records this
    message's pre-turn index so a later edit can rewind here. Shared by
    fresh messages and (after rewinding) edited ones."""
    if chat_id not in sessions:
        sessions[chat_id] = model.start_chat()
        turn_index[chat_id] = {}
        logger.info(f"Session auto-created for chat_id {chat_id}")

    chat = sessions[chat_id]
    turn_index.setdefault(chat_id, {})[message_id] = chat.turn_count()

    typing_task = asyncio.create_task(_keep_typing(context, chat_id))
    try:
        # chat.send_message is a blocking network call (sync httpx/genai
        # clients under the hood) — run it off the event loop so the typing
        # refresh loop above actually gets to execute concurrently instead
        # of being blocked by it.
        response = await asyncio.to_thread(chat.send_message, bot_core.date_context_prefix(user_text))
        parsed = bot_core.parse_reply(response.text)
    except ValueError as e:
        logger.error(f"Malformed structured reply for chat_id {chat_id}: {e}")
        await message.reply_text(ERROR_REPLY)
        return
    except Exception as e:
        logger.error(f"Error calling Gemini API for chat_id {chat_id}: {e}")
        await message.reply_text(ERROR_REPLY)
        return
    finally:
        typing_task.cancel()

    await message.reply_text(parsed.reply)

    if not parsed.resolved and parsed.is_complaint and parsed.complaint_ready:
        ok, detail = sheets_write.log_complaint(
            category=parsed.category,
            summary=parsed.complaint_summary,
            raw_input=user_text,
            bot_reply=parsed.reply,
            customer_name=parsed.customer_name,
            customer_id=parsed.customer_id,
            customer_phone=parsed.customer_phone,
            log_category=parsed.log_category,
        )
        logger.info(f"Complaint logged for chat_id {chat_id}: ok={ok} ({detail})")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_text = update.message.text
    if not user_text:
        return
    await _process_turn(
        update.effective_chat.id, update.message.message_id, user_text, update.message, context
    )


async def handle_edited_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    message_id = update.edited_message.message_id
    user_text = update.edited_message.text

    if not user_text or chat_id not in sessions or message_id not in turn_index.get(chat_id, {}):
        await update.edited_message.reply_text(
            "לא הצלחתי לחזור להודעה הזו — אפשר לשלוח הודעה חדשה, או /reset כדי להתחיל שיחה מחדש."
        )
        return

    sessions[chat_id].rewind(turn_index[chat_id][message_id])
    logger.info(f"Rewound session for chat_id {chat_id} to before message {message_id} (edit)")
    await _process_turn(chat_id, message_id, user_text, update.edited_message, context)


def _local_inputs_fingerprint():
    """mtime + size of every local file build_model() reads. L3 writes these
    directly (KB edits, notices -> special_instructions.txt, publishing a
    schedule month in data/schedule.json), so a change here has to reach the
    bot without waiting for Drive."""
    paths = ["system_prompt.txt", "special_instructions.txt", schedule_render.SCHEDULE_JSON]
    if os.path.isdir(bot_core.KNOWLEDGE_BASE_FOLDER):
        paths += [
            os.path.join(bot_core.KNOWLEDGE_BASE_FOLDER, f)
            for f in sorted(os.listdir(bot_core.KNOWLEDGE_BASE_FOLDER))
            if f.endswith(".txt")
        ]
    fingerprint = []
    for path in paths:
        try:
            st = os.stat(path)
            fingerprint.append((path, st.st_mtime_ns, st.st_size))
        except FileNotFoundError:
            fingerprint.append((path, None, None))
    return tuple(fingerprint)


_local_fingerprint = None


async def check_for_local_updates(context: ContextTypes.DEFAULT_TYPE):
    """Runs every LOCAL_CHECK_INTERVAL_SECONDS. Rebuilds the model when a
    local knowledge file changed (an L3 edit)."""
    if _local_inputs_fingerprint() != _local_fingerprint:
        _rebuild_model("Local knowledge files changed")


async def check_for_knowledge_updates(context: ContextTypes.DEFAULT_TYPE):
    """Runs periodically. If Drive content changed, rebuilds the model and
    refreshes all active sessions to use the latest knowledge."""
    try:
        changed = drive_sync.sync_all()
    except Exception as e:
        logger.error(f"Drive sync failed: {e}")
        return

    if changed:
        _rebuild_model("Knowledge base changed in Drive")


def _rebuild_model(reason):
    global model, _local_fingerprint
    # Taken before the build, so a file written mid-build triggers one more.
    fingerprint = _local_inputs_fingerprint()
    logger.info(f"{reason} — rebuilding model...")
    try:
        new_model = bot_core.build_model()
    except Exception as e:
        logger.error(f"Rebuild failed, keeping previous model: {e}")
        return

    _local_fingerprint = fingerprint
    model = new_model
    refreshed = 0
    for chat_id in list(sessions.keys()):
        # Update the system instruction in place — keep the session's
        # accumulated history so a KB refresh doesn't wipe live conversations.
        sessions[chat_id].update_system_instruction(model.system_instruction)
        refreshed += 1
    logger.info(f"Model rebuilt. {refreshed} active session(s) updated with new knowledge (history preserved).")


def main():
    try:
        drive_sync.sync_all()
    except Exception as e:
        print(f"⚠️  Initial Drive sync failed, using local files as-is: {e}")

    initialize_gemini()

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("Error: No Telegram bot token found. Set TELEGRAM_BOT_TOKEN in your .env file.")
        sys.exit(1)

    application = ApplicationBuilder().token(token).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("reset", reset))
    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & ~filters.UpdateType.EDITED_MESSAGE,
            handle_message,
        )
    )
    application.add_handler(
        MessageHandler(filters.TEXT & filters.UpdateType.EDITED_MESSAGE, handle_edited_message)
    )

    application.job_queue.run_repeating(
        check_for_knowledge_updates, interval=SYNC_INTERVAL_SECONDS, first=SYNC_INTERVAL_SECONDS
    )
    application.job_queue.run_repeating(
        check_for_local_updates, interval=LOCAL_CHECK_INTERVAL_SECONDS, first=LOCAL_CHECK_INTERVAL_SECONDS
    )

    print("=" * 60)
    print("Telegram Sport Center Bot has started successfully!")
    print(f"Checking Drive for knowledge base updates every {SYNC_INTERVAL_SECONDS} seconds.")
    print(f"Checking local knowledge files (L3 edits) every {LOCAL_CHECK_INTERVAL_SECONDS} seconds.")
    print("Bot is now listening for messages... Press Ctrl+C to exit.")
    print("=" * 60)

    application.run_polling()


if __name__ == "__main__":
    main()
