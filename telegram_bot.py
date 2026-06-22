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

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

SYNC_INTERVAL_SECONDS = 300  # check Drive for changes every 5 minutes

model = None
sessions = {}


def initialize_gemini():
    """Startup-only: configures the API key and builds the first model. Exits on failure."""
    global model
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("Error: No API key found. Set GEMINI_API_KEY in your .env file.")
        sys.exit(1)

    bot_core.configure_gemini(api_key)
    print("Loading bot files...")

    try:
        model = bot_core.build_model()
    except Exception as e:
        print(f"Error building model on startup: {e}")
        sys.exit(1)

    print("Gemini Model initialized successfully.")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = model.start_chat()
    welcome_text = (
        "שלום! ברוך הבא לבוט של מרכז הספורט. 🏊‍♂️🎾\n"
        "אני כאן כדי לענות על כל השאלות שלך. כיצד אוכל לעזור לך היום?"
    )
    await update.message.reply_text(welcome_text)
    logger.info(f"Session started for chat_id {chat_id}")


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = model.start_chat()
    reset_text = "השיחה אותחלה מחדש בהצלחה! 🔄 כיצד אוכל לעזור לך כעת?"
    await update.message.reply_text(reset_text)
    logger.info(f"Session reset for chat_id {chat_id}")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_text = update.message.text

    if not user_text:
        return

    if chat_id not in sessions:
        sessions[chat_id] = model.start_chat()
        logger.info(f"Session auto-created for chat_id {chat_id}")

    chat = sessions[chat_id]

    try:
        await context.bot.send_chat_action(chat_id=chat_id, action="typing")
        response = chat.send_message(user_text, request_options={"timeout": 30})
        response_text = response.text.strip()
        await update.message.reply_text(response_text)
    except Exception as e:
        logger.error(f"Error calling Gemini API for chat_id {chat_id}: {e}")
        await update.message.reply_text("מצטער, אירעה שגיאה בחיבור לשרת. אנא נסה שוב בעוד מספר רגעים.")


async def check_for_knowledge_updates(context: ContextTypes.DEFAULT_TYPE):
    """Runs periodically. If Drive content changed, rebuilds the model and
    refreshes all active sessions to use the latest knowledge."""
    global model
    try:
        changed = drive_sync.sync_all()
    except Exception as e:
        logger.error(f"Drive sync failed: {e}")
        return

    if not changed:
        return

    logger.info("Knowledge base changed in Drive — rebuilding model...")
    try:
        new_model = bot_core.build_model()
    except Exception as e:
        logger.error(f"Rebuild failed after Drive sync, keeping previous model: {e}")
        return

    model = new_model
    refreshed = 0
    for chat_id in list(sessions.keys()):
        sessions[chat_id] = model.start_chat()
        refreshed += 1
    logger.info(f"Model rebuilt. {refreshed} active session(s) refreshed with new knowledge.")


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
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    application.job_queue.run_repeating(
        check_for_knowledge_updates, interval=SYNC_INTERVAL_SECONDS, first=SYNC_INTERVAL_SECONDS
    )

    print("=" * 60)
    print("Telegram Sport Center Bot has started successfully!")
    print(f"Checking Drive for knowledge base updates every {SYNC_INTERVAL_SECONDS} seconds.")
    print("Bot is now listening for messages... Press Ctrl+C to exit.")
    print("=" * 60)

    application.run_polling()


if __name__ == "__main__":
    main()
