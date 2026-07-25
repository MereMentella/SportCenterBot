"""
rule_bot.py

The ₪500 tier: a rule-based Telegram bot with zero AI. Serves the same
Drive-synced knowledge_base/ as the smart bot, via a two-level topic/section
menu plus a Hebrew keyword matcher, so every answer is a short, specific
excerpt rather than a whole KB file. Runs standalone under its own
BotFather token (RULE_BOT_TOKEN) so it can live side by side with
telegram_bot.py.
"""

import os
import re
import sys
import random
import asyncio
import logging
import unicodedata

from dotenv import load_dotenv

load_dotenv()

# pyrefly: ignore [missing-import]
from telegram import KeyboardButton, ReplyKeyboardMarkup, Update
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

SYNC_INTERVAL_SECONDS = 300
RECEPTION_PHONE = "08-6223399"

# Words that don't point at a topic on their own, so they never score a match.
STOPWORDS = {
    "מה", "מתי", "איך", "כמה", "איפה", "האם", "יש", "אין", "של", "על", "עם",
    "אני", "לי", "זה", "או", "גם", "רק", "כל", "אם", "את", "אתם", "שלום",
    "תודה", "בבקשה", "אפשר", "רוצה", "צריך", "פתוח", "סגור", "שעות",
}

# Generic price-intent words: not topic-specific, but bias toward whichever
# section of the matched topic is actually about pricing.
PRICE_WORDS = {"עולה", "עלות", "עלה", "מחיר", "מחירון"}

# topic keyword -> substring of the KB filename it points at.
SYNONYMS = {
    "בריכה": "בריכה",
    "שחיה": "בריכה",
    "מים": "בריכה",
    "שחייה": "בריכה",
    "מכון": "חדר כושר",
    "כושר": "חדר כושר",
    "סטודיו": "חדר כושר",
    "טניס": "טניס",
    "מגרש": "טניס",
    "מנוי": "מנויים",
    "מנויים": "מנויים",
    "כרטיסיה": "מנויים",
    # Combined membership now lives as a section inside both בריכה and חדר כושר
    # (no standalone topic). "משולב" points at a word only that section's
    # header carries, so a combined-membership question lands on it rather than
    # tying between the two plain price lists.
    "משולב": "משולב",
    "משולבים": "משולב",
    "ביטול": "ביטולים",
    "לבטל": "ביטולים",
    "מבטלים": "ביטולים",
    "בטל": "ביטולים",
    "הקפאה": "ביטולים",
    "להקפיא": "ביטולים",
    "מקפיאים": "ביטולים",
    "טלפון": "קשר",
    "קבלה": "קשר",
    "מייל": "קשר",
    "אפליקציה": "תמיכה",
    "אפליקצית": "תמיכה",
    "קוד": "תמיכה",
    "סיסמה": "תמיכה",
    "להתחבר": "תמיכה",
    "התחברות": "תמיכה",
    "לוקר": "מתקנים",
    "לוקרים": "מתקנים",
    "מלתחות": "מתקנים",
    "מקלחת": "מתקנים",
    "מקלחות": "מתקנים",
}

# Action/intent targets outrank plain topic nouns, so "how do I cancel a
# membership" routes to cancellations, not the membership price list.
INTENT_TARGETS = {"ביטולים", "קשר", "תמיכה"}

PREFIX_LETTERS = "ובכלמשה"

FINAL_LETTERS = str.maketrans("ךםןףץ", "כמנפצ")

HOME_LABEL = "🏠 תפריט ראשי"
TYPING_DELAY_RANGE = (1.5, 2.8)

# Ordered list of topics, each: {"title", "sections": [{"header", "body", "tokens"}]}.
# Rebuilt on every Drive change.
topics = []

# chat_id -> topic index the user is currently browsing (or None at top level).
# Lets a tapped section-menu button be matched deterministically to the right
# topic even if two topics happen to share a section header string.
sessions = {}


def normalize(text):
    """Lowercase-equivalent for Hebrew: strip niqqud/punctuation, fold final letters."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(FINAL_LETTERS)
    return re.sub(r"[^\w\s]", " ", text)


# Fold the lookup tables through the same normalization as incoming text,
# so final-letter forms (ם/ן/...) compare equal.
STOPWORDS = {normalize(w).strip() for w in STOPWORDS}
SYNONYMS = {normalize(k).strip(): v for k, v in SYNONYMS.items()}
PRICE_WORDS = {normalize(w).strip() for w in PRICE_WORDS}


def tokenize(text):
    return [w for w in normalize(text).split() if w and w not in STOPWORDS]


def parse_sections(raw_text):
    """Splits one KB file into (page_title, [(header, body), ...]).

    Consecutive non-bullet lines form a header block (joined with " — " —
    handles labels split across lines, like "מחירון (...)" followed by a
    "ימים א'-ה':" sub-label). A '*' bullet line starts/continues the body of
    the current header. A lone non-bullet line encountered *after* the body
    already has bullets starts a new header block only if it looks like a
    label (short, or ends with ':'); otherwise it's a trailing continuation
    sentence appended to the current body. Covers both the header-per-block
    files and the flat bullet-list files in this KB.
    """
    text = raw_text.lstrip("﻿").strip()
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return "", []

    page_title = lines[0].lstrip("#").strip()
    rest = lines[1:]
    sections = []
    header = None
    body = []

    def flush():
        if header and body:
            sections.append((header, "\n".join(body)))

    def consume_header_block(start):
        parts = []
        j = start
        while j < len(rest) and not rest[j].startswith("*") and not rest[j].startswith("##"):
            parts.append(rest[j].rstrip(":").strip())
            j += 1
        return " — ".join(parts), j

    i = 0
    while i < len(rest):
        raw = rest[i]
        if raw.startswith("##"):
            flush()
            header = raw.lstrip("#").strip().rstrip(":").strip()
            body = []
            i += 1
        elif raw.startswith("*"):
            if header is None:
                header = page_title
            body.append(raw)
            i += 1
        elif not body:
            flush()
            header, i = consume_header_block(i)
            body = []
        elif raw.endswith(":") or len(raw) < 45:
            # A short/colon-ending line after the body has started looks like
            # a new label. Confirm by requiring a bullet right after the run
            # of label lines — otherwise it's a stray continuation sentence.
            candidate_header, j = consume_header_block(i)
            if j < len(rest) and rest[j].startswith("*"):
                flush()
                header = candidate_header
                body = []
                i = j
            else:
                body.append(raw)
                i += 1
        else:
            # A long, non-colon sentence after the body has started: a
            # trailing continuation of the current section (e.g. "see our
            # website for the current schedule").
            body.append(raw)
            i += 1
    flush()
    return page_title, sections


def build_index():
    """Reads knowledge_base/*.txt into the ordered topic/section list.

    Monthly schedule files (filename prefix "לוח_זמנים") are skipped: they are
    date-specific and serve the smart bot only. A rule bot can't resolve "today",
    and their per-day text is saturated with "בריכה"/"חדר כושר", which would tie
    the keyword matcher against the real facility topics and drop every hours
    question to fallback. The general recurring hours stay in each facility file.
    """
    result = []
    folder = bot_core.KNOWLEDGE_BASE_FOLDER
    if not os.path.isdir(folder):
        return result
    for filename in sorted(os.listdir(folder)):
        if not filename.endswith(".txt"):
            continue
        if filename.startswith("לוח_זמנים"):
            continue
        content = bot_core.load_file(os.path.join(folder, filename))
        if not content:
            continue
        stem = filename[: -len(".txt")]
        page_title, sections = parse_sections(content)
        title = page_title or stem.replace("_", " ")
        parsed_sections = [
            {
                "header": header,
                "body": body,
                "tokens": set(tokenize(header)) | set(tokenize(body)),
            }
            for header, body in sections
        ]
        if not parsed_sections:
            continue
        result.append({"title": title, "sections": parsed_sections})
    return result


def topic_keyboard():
    rows = [[KeyboardButton(topic["title"])] for topic in topics]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def section_keyboard(topic_i):
    rows = [[KeyboardButton(section["header"])] for section in topics[topic_i]["sections"]]
    rows.append([KeyboardButton(HOME_LABEL)])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def find_topic_by_title(text):
    for i, topic in enumerate(topics):
        if topic["title"] == text:
            return i
    return None


def find_section_by_header(topic_i, text):
    for j, section in enumerate(topics[topic_i]["sections"]):
        if section["header"] == text:
            return j
    return None


def _variants(word):
    """The word plus forms with up to two leading prepositional letters
    stripped (הבריכה -> בריכה), so prefixed words still match."""
    out = [word]
    w = word
    for _ in range(2):
        if len(w) > 3 and w[0] in PREFIX_LETTERS:
            w = w[1:]
            out.append(w)
    return out


def _levenshtein(a, b):
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 1:
        return 2  # only ever asked "is it ≤1?"; short-circuit anything wider
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _resolve_target(word):
    """Maps one user word to a topic target: an exact SYNONYMS hit on the word
    or a prefix-stripped variant (penalty 0), else a typo-tolerant match — a
    synonym key one edit away (בריחה→בריכה, penalty 1). Returns (target,
    penalty) or (None, 0). The 4-char floor keeps short words from fuzzing
    into unrelated topics."""
    for variant in _variants(word):
        target = SYNONYMS.get(variant)
        if target:
            return target, 0
    for variant in _variants(word):
        if len(variant) < 4:
            continue
        for key, target in SYNONYMS.items():
            if len(key) >= 4 and _levenshtein(variant, key) <= 1:
                return target, 1
    return None, 0


def match_section(user_text):
    """Returns (topic_i, section_j) of the single best-matching section, or
    None if there's no hit or the top two *topics* tie (ambiguous). Ties
    between sections within the same topic are not ambiguous — the topic
    is what the user is actually deciding between."""
    words = tokenize(user_text)
    if not words:
        return None

    resolved = {word: _resolve_target(word) for word in set(words)}

    scores = {}
    for ti, topic in enumerate(topics):
        # Parenthetical clarifiers (e.g. "(בריכה + חדר כושר)") shouldn't let a
        # combo topic's title outscore the dedicated topic they're clarifying.
        title_core = normalize(re.sub(r"\(.*?\)", "", topic["title"])).strip()
        for si, section in enumerate(topic["sections"]):
            score = 0
            for word in words:
                target, penalty = resolved[word]
                if target:
                    nt = normalize(target).strip()
                    if nt and nt in title_core:
                        score += (6 if target in INTENT_TARGETS else 4) - penalty
                    elif nt and nt in normalize(section["header"]):
                        score += (5 if target in INTENT_TARGETS else 3) - penalty
                if any(v in section["tokens"] for v in _variants(word)):
                    score += 1
                if word in PRICE_WORDS and "מחיר" in normalize(section["header"]):
                    score += 2
            if score:
                scores[(ti, si)] = score

    if not scores:
        return None

    def best_section(ti):
        best_si, best_score = None, -1
        for si in range(len(topics[ti]["sections"])):
            score = scores.get((ti, si), -1)
            if score > best_score:
                best_score = score
                best_si = si
        return best_si

    topic_best = {}
    for (ti, si), score in scores.items():
        if score > topic_best.get(ti, -1):
            topic_best[ti] = score
    ranked_topics = sorted(topic_best.items(), key=lambda kv: kv[1], reverse=True)
    if len(ranked_topics) > 1 and ranked_topics[0][1] == ranked_topics[1][1]:
        # A tie between topics is normally ambiguous → fallback. Exception: the
        # same duplicated section lives in two topics (the combined-membership
        # block sits in both בריכה and חדר כושר), so if both tied topics' best
        # section shares the same header, it's not really ambiguous — answer
        # from the first.
        t0, t1 = ranked_topics[0][0], ranked_topics[1][0]
        h0 = topics[t0]["sections"][best_section(t0)]["header"]
        h1 = topics[t1]["sections"][best_section(t1)]["header"]
        if h0 != h1:
            return None
    winning_topic = ranked_topics[0][0]
    return (winning_topic, best_section(winning_topic))


def section_text(topic_i, section_j):
    """Renders one section as Markdown. KB bullets use a literal '*', which
    Telegram's Markdown parser would treat as an (often unmatched) bold
    marker, so they're swapped for a plain bullet character first.

    Single-section topics (e.g. פרטי קשר, מתקנים כלליים) have no meaningful
    header/title distinction — the lone section header just echoes the topic
    title — so they render under the title alone rather than "title — title"."""
    topic = topics[topic_i]
    section = topic["sections"][section_j]
    body = "\n".join(
        "• " + line[1:].lstrip() if line.startswith("*") else line
        for line in section["body"].split("\n")
    )
    if len(topic["sections"]) == 1:
        heading = topic["title"]
    else:
        heading = f"{topic['title']} — {section['header']}"
    return f"*{heading}*\n\n{body}"


MENU_TEXT = "במה אפשר לעזור? בחרו נושא:"
FALLBACK_TEXT = (
    "לא מצאתי תשובה לשאלה הזאת. 🤔\n"
    f"אפשר לבחור נושא מהתפריט, או לפנות לקבלה: {RECEPTION_PHONE}\n\n" + MENU_TEXT
)


async def send_typed(context, chat_id, text, reply_markup):
    """Shows the Telegram 'typing…' indicator for a beat before replying, so
    a menu tap feels like a live conversation rather than an instant lookup."""
    await context.bot.send_chat_action(chat_id=chat_id, action="typing")
    await asyncio.sleep(random.uniform(*TYPING_DELAY_RANGE))
    await context.bot.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="Markdown"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = None
    welcome = "שלום! ברוכים הבאים לבוט המידע של מרכז הספורט. 🏊‍♂️🎾\n" + MENU_TEXT
    await send_typed(context, chat_id, welcome, topic_keyboard())


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = None
    await send_typed(context, chat_id, MENU_TEXT, topic_keyboard())


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_text = (update.message.text or "").strip()
    if not user_text:
        return

    # Reply-keyboard taps arrive as ordinary text messages that exactly match
    # a button's label — handle those deterministically before falling back
    # to fuzzy free-text matching.

    if user_text == HOME_LABEL:
        sessions[chat_id] = None
        await send_typed(context, chat_id, MENU_TEXT, topic_keyboard())
        return

    # Check the buttons actually in front of the user (their current topic's
    # sections) before a global topic-title match — a section header can
    # collide with another topic's exact name (e.g. a "combo membership"
    # section quoting the standalone "combo membership" topic's title), and
    # what's on screen should win over that coincidence.
    current_topic = sessions.get(chat_id)
    if current_topic is not None:
        section_j = find_section_by_header(current_topic, user_text)
        if section_j is not None:
            await send_typed(
                context,
                chat_id,
                section_text(current_topic, section_j),
                section_keyboard(current_topic),
            )
            return

    topic_i = find_topic_by_title(user_text)
    if topic_i is not None:
        # A single-section topic (פרטי קשר, מתקנים כלליים) has nothing to pick
        # between — show its content straight away instead of a one-button
        # "second menu", and drop back to the top level.
        if len(topics[topic_i]["sections"]) == 1:
            sessions[chat_id] = None
            await send_typed(context, chat_id, section_text(topic_i, 0), topic_keyboard())
            return
        sessions[chat_id] = topic_i
        await send_typed(
            context,
            chat_id,
            f"*{topics[topic_i]['title']}* — באיזה נושא?",
            section_keyboard(topic_i),
        )
        return

    match = match_section(user_text)
    if match:
        topic_i, section_j = match
        if len(topics[topic_i]["sections"]) == 1:
            sessions[chat_id] = None
            await send_typed(context, chat_id, section_text(topic_i, 0), topic_keyboard())
        else:
            sessions[chat_id] = topic_i
            await send_typed(context, chat_id, section_text(topic_i, section_j), section_keyboard(topic_i))
    else:
        sessions[chat_id] = None
        await send_typed(context, chat_id, FALLBACK_TEXT, topic_keyboard())


async def check_for_knowledge_updates(context: ContextTypes.DEFAULT_TYPE):
    global topics
    try:
        changed = drive_sync.sync_all()
    except Exception as e:
        logger.error(f"Drive sync failed: {e}")
        return
    if not changed:
        return
    topics = build_index()
    sessions.clear()
    logger.info(f"Knowledge base changed in Drive — index rebuilt ({len(topics)} topics).")


def main():
    global topics
    try:
        drive_sync.sync_all()
    except Exception as e:
        print(f"⚠️  Initial Drive sync failed, using local files as-is: {e}")

    topics = build_index()
    if not topics:
        print("Error: knowledge_base/ is empty — nothing to serve.")
        sys.exit(1)

    token = os.environ.get("RULE_BOT_TOKEN")
    if not token:
        print("Error: No Telegram bot token found. Set RULE_BOT_TOKEN in your .env file.")
        sys.exit(1)

    application = ApplicationBuilder().token(token).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("menu", menu_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    application.job_queue.run_repeating(
        check_for_knowledge_updates, interval=SYNC_INTERVAL_SECONDS, first=SYNC_INTERVAL_SECONDS
    )

    print("=" * 60)
    section_count = sum(len(t["sections"]) for t in topics)
    print(f"Rule-based Sport Center Bot started — {len(topics)} topics, {section_count} sections.")
    print(f"Checking Drive for knowledge base updates every {SYNC_INTERVAL_SECONDS} seconds.")
    print("Bot is now listening for messages... Press Ctrl+C to exit.")
    print("=" * 60)

    application.run_polling()


if __name__ == "__main__":
    main()
