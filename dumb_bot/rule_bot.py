"""
rule_bot.py

The ₪500 tier: a rule-based Telegram bot with zero AI. Reads its own local
knowledge_base/ (a manually-maintained copy, not Drive-synced — this bot's
menu structure is code, so only editing the code can change what it serves)
via a two-level topic/section menu plus a Hebrew keyword matcher, so every
answer is a short, specific excerpt rather than a whole KB file. Fully
standalone from the smart bot (bot_core/drive_sync/app.py) — its own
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

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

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

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO, and Telegram's URLs carry the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

KNOWLEDGE_BASE_FOLDER = os.path.join(os.path.dirname(__file__), "knowledge_base")
RECEPTION_PHONE = "08-6223399"


def load_file(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return None

# Words that don't point at a topic on their own, so they never score a match.
STOPWORDS = {
    "מה", "מתי", "איך", "כמה", "איפה", "האם", "יש", "אין", "של", "על", "עם",
    "אני", "לי", "זה", "או", "גם", "רק", "כל", "אם", "את", "אתם", "שלום",
    "תודה", "בבקשה", "אפשר", "רוצה", "צריך", "פתוח", "סגור", "שעות",
}

# Generic price-intent words: not topic-specific, but bias toward whichever
# section of the matched topic is actually about pricing.
PRICE_WORDS = {"עולה", "עלות", "עלה", "מחיר", "מחירון"}

# Opening-hours intent. Read from the raw message (several are stopwords), and
# bias toward the "שעות" section of a topic the message already points at.
HOURS_WORDS = {
    "שעות", "שעה", "מתי", "פתוח", "פתוחה", "פתוחים", "פותח", "פותחים", "נפתח",
    "נפתחת", "סגור", "סגורה", "סגורים", "סוגר", "סוגרים", "נסגר", "נסגרת",
}

# A message made only of these words is small talk, not a question.
GREETING_WORDS = {
    "שלום", "היי", "הי", "הלו", "אהלן", "היוש", "בוקר", "ערב", "צהריים",
    "צהרים", "לילה", "טוב", "מה", "נשמע", "קורה", "שלומך", "שלומכם",
    "hi", "hello", "hey",
    "תודה", "תודות", "רבה", "סבבה", "אוקי", "אוקיי", "מעולה", "אחלה",
    "ok", "thanks", "thank", "you",
}
THANKS_WORDS = {"תודה", "תודות", "רבה", "סבבה", "אוקי", "אוקיי", "מעולה", "אחלה", "ok", "thanks", "thank"}

# topic keyword -> word(s) of the KB topic title or section header it points at.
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
    "טנס": "טניס",
    # A plain "מנוי" is a pool/gym price question, left to token scoring (which
    # ties them and asks which one). Renewal is the app section's job.
    "לחדש": "מנויים",
    "מחדשים": "מנויים",
    "חידוש": "מנויים",
    "להאריך": "מנויים",
    # Discounts live inside each facility's price list.
    "הנחה": "מחירון",
    "הנחות": "מחירון",
    "חייל": "מחירון",
    "חיילים": "מחירון",
    "חיילת": "מחירון",
    "סטודנט": "מחירון",
    "סטודנטים": "מחירון",
    "סטודנטית": "מחירון",
    "אזרח": "מחירון",
    "ותיק": "מחירון",
    "ותיקים": "מחירון",
    "פנסיונר": "מחירון",
    "גמלאי": "מחירון",
    "מילואים": "מחירון",
    "נכה": "מחירון",
    "נכים": "מחירון",
    # The app's QR code is the chip's replacement at the gates, so a forgotten
    # or lost chip lands there.
    "צ'יפ": "מידע אישי",
    "ציפ": "מידע אישי",
    "מאמן": "נהלי חדר כושר",
    "מאמנת": "נהלי חדר כושר",
    "מאמנים": "נהלי חדר כושר",
    "אימון": "נהלי חדר כושר",
    "אימונים": "נהלי חדר כושר",
    # "Is the roof open?" is about the pool rules, not opening hours.
    "גג": "נהלי בריכה",
    "מקורה": "נהלי בריכה",
    "טמפרטורה": "נהלי בריכה",
    "טמפרטורת": "נהלי בריכה",
    "חימום": "נהלי בריכה",
    "מחוממת": "נהלי בריכה",
    "פעוטות": "מתקנים",
    "פעוטים": "מתקנים",
    "פעוט": "מתקנים",
    "תינוק": "מתקנים",
    "תינוקות": "מתקנים",
    # The swimming association, water park and therapy pool are reached
    # through פרטי קשר.
    "אקדמיה": "קשר",
    "איגוד": "קשר",
    "אגודה": "קשר",
    "אגודת": "קשר",
    "פארק": "קשר",
    "טיפולית": "קשר",
    # Kids' classes are the swimming association's, but through the title's
    # plain word "פרטי" rather than the stronger "קשר", so a gym-class
    # question (חוגים בחדר כושר) still goes to the gym.
    "חוג": "פרטי",
    "חוגים": "פרטי",
    "חוגי": "פרטי",
    # Cancelling or freezing is done through reception.
    "ביטול": "קשר",
    "לבטל": "קשר",
    "מבטלים": "קשר",
    "בטל": "קשר",
    "הקפאה": "קשר",
    "להקפיא": "קשר",
    "מקפיאים": "קשר",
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
    "מנעול": "מתקנים",
    "מנעולים": "מתקנים",
    "מלתחות": "מתקנים",
    "מלתחה": "מתקנים",
    "מקלחת": "מתקנים",
    "מקלחות": "מתקנים",
}

# Typo tolerance (one edit) only for the facility and topic names members
# actually misspell. Every other keyword must match exactly: they're many and
# short, and one edit turns ordinary words into them (נשים→נכים, לחדר→לחדש,
# זוגי→חוגי).
FUZZY_KEYS = {
    "בריכה", "שחיה", "שחייה", "כושר", "מכון", "סטודיו", "טניס", "מגרש",
    "אפליקציה", "התחברות", "להתחבר", "סיסמה", "טלפון", "לוקרים", "מלתחות", "מקלחות",
}

# Action/intent targets outrank plain topic nouns, so "how do I cancel a
# membership" routes to the contact details, not the membership price list.
INTENT_TARGETS = {"קשר", "תמיכה"}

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

# chat_id -> {button label: (topic_i, section_j)} offered by the last "which
# one did you mean?" reply. One-shot: cleared by the next message.
choices = {}


def normalize(text):
    """Lowercase-equivalent for Hebrew: strip niqqud/punctuation, fold final
    letters. Geresh/gershayim and quote marks are dropped rather than spaced,
    so צ'יפ / צ׳יפ stay one word (ציפ) instead of splitting into צ + יפ."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(FINAL_LETTERS)
    text = re.sub(r"['\"`׳״‘’“”]", "", text)
    return re.sub(r"[^\w\s]", " ", text).lower()


# Fold the lookup tables through the same normalization as incoming text,
# so final-letter forms (ם/ן/...) compare equal.
STOPWORDS = {normalize(w).strip() for w in STOPWORDS}
SYNONYMS = {normalize(k).strip(): v for k, v in SYNONYMS.items()}
PRICE_WORDS = {normalize(w).strip() for w in PRICE_WORDS}
FUZZY_KEYS = {normalize(w).strip() for w in FUZZY_KEYS}
HOURS_WORDS = {normalize(w).strip() for w in HOURS_WORDS}
GREETING_WORDS = {normalize(w).strip() for w in GREETING_WORDS}
THANKS_WORDS = {normalize(w).strip() for w in THANKS_WORDS}


def tokenize(text):
    """Content words. Bare numbers are dropped: in the KB they're prices and
    times, so "ילד בן 8" would otherwise match the "8" in "8,950"."""
    return [w for w in normalize(text).split() if w and w not in STOPWORDS and not w.isdigit()]


def _has_phrase(phrase, text):
    """Whole-word containment of an already-normalized phrase, so a target like
    "הנחות" matches the header "הנחות" but not "והנחות" inside another one."""
    return f" {' '.join(phrase.split())} " in f" {' '.join(text.split())} "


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

    A file that marks its sections with "##" lines works differently: only
    "##" lines start a section (a button), and any other non-bullet line is a
    sub-label inside the current section (e.g. "רחצה נפרדת:" inside the price
    list), rendered bold.
    """
    text = raw_text.lstrip("﻿").strip()
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return "", []

    page_title = lines[0].lstrip("#").strip()
    rest = lines[1:]
    explicit_sections = any(l.startswith("##") for l in rest)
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
        elif raw.startswith("*") or explicit_sections:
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
    folder = KNOWLEDGE_BASE_FOLDER
    if not os.path.isdir(folder):
        return result
    for filename in sorted(os.listdir(folder)):
        if not filename.endswith(".txt"):
            continue
        if filename.startswith("לוח_זמנים"):
            continue
        content = load_file(os.path.join(folder, filename))
        if not content:
            continue
        stem = filename[: -len(".txt")]
        page_title, sections = parse_sections(content)
        title = page_title or stem.replace("_", " ")
        parsed_sections = [
            {
                "header": header,
                "body": body,
                # Prefix-stripped forms too (הטיפולית -> טיפולית), so a bare
                # word the member types meets the KB's prefixed one.
                "tokens": {v for w in tokenize(header + " " + body) for v in _variants(w)},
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
    FUZZY_KEYS key one edit away (בריחה→בריכה, penalty 1). Returns (target,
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
            if key in FUZZY_KEYS and _levenshtein(variant, key) <= 1:
                return target, 1
    return None, 0


def _hours_intent(user_text):
    return any(v in HOURS_WORDS for w in normalize(user_text).split() for v in _variants(w))


def _rank(user_text):
    """Scores every section against the message. Returns [(topic_i,
    best_section_j, score)] for every topic that scored, best first."""
    words = tokenize(user_text)
    if not words:
        return []

    # Parenthetical clarifiers (e.g. "(בריכה + חדר כושר)") shouldn't let a
    # combo topic's title outscore the dedicated topic they're clarifying.
    title_cores = [normalize(re.sub(r"\(.*?\)", "", t["title"])).strip() for t in topics]
    # Targets that name a topic, not one section. A keyword aimed at one
    # section (משפחתי -> מנויים שנתיים) outweighs the generic price bonus plus
    # a common word; a topic keyword that merely also appears in another
    # topic's header (טניס in the app's booking section) doesn't.
    topic_targets = {
        target for target in set(SYNONYMS.values())
        if any(_has_phrase(normalize(target).strip(), core) for core in title_cores)
    }

    resolved = {word: _resolve_target(word) for word in set(words)}
    hours = _hours_intent(user_text)

    scores = {}
    for ti, topic in enumerate(topics):
        title_core = title_cores[ti]
        for si, section in enumerate(topic["sections"]):
            header = normalize(section["header"])
            score = 0
            for word in words:
                target, penalty = resolved[word]
                if target:
                    nt = normalize(target).strip()
                    if nt and _has_phrase(nt, title_core):
                        score += (6 if target in INTENT_TARGETS else 4) - penalty
                    elif nt and _has_phrase(nt, header):
                        score += (5 if target in INTENT_TARGETS else 3 if target in topic_targets else 4) - penalty
                if any(v in section["tokens"] for v in _variants(word)):
                    score += 1
                if word in PRICE_WORDS and "מחיר" in header:
                    score += 2
            # Only within a topic the message already points at: a bare "when
            # is it open" names no facility, and clarify_options handles it.
            if score and hours and _has_phrase("שעות", header):
                score += 3
            if score:
                scores[(ti, si)] = score

    ranked = []
    for ti in {ti for ti, _ in scores}:
        si = max(range(len(topics[ti]["sections"])), key=lambda s: (scores.get((ti, s), -1), -s))
        ranked.append((ti, si, scores[(ti, si)]))
    ranked.sort(key=lambda r: (-r[2], r[0]))
    return ranked


def match_section(user_text):
    """Returns (topic_i, section_j) of the single best-matching section, or
    None if there's no hit or the top two *topics* tie (ambiguous). Ties
    between sections within the same topic are not ambiguous — the topic
    is what the user is actually deciding between."""
    ranked = _rank(user_text)
    if not ranked:
        return None
    if len(ranked) > 1 and ranked[0][2] == ranked[1][2]:
        return None
    return ranked[0][:2]


def clarify_options(user_text):
    """For a message match_section can't settle: the (topic_i, section_j)
    candidates worth offering as "which one did you mean?" buttons — the tied
    top topics, or every facility's hours for a bare "when are you open".
    [] when nothing is worth offering (then it's the plain fallback)."""
    ranked = _rank(user_text)
    if not ranked:
        if not _hours_intent(user_text):
            return []
        options = []
        for ti, topic in enumerate(topics):
            for si, section in enumerate(topic["sections"]):
                if _has_phrase("שעות", normalize(section["header"])):
                    options.append((ti, si))
                    break
        return options
    top = ranked[0][2]
    tied = [(ti, si) for ti, si, score in ranked if score == top]
    if top < 2 or not 2 <= len(tied) <= 4:
        return []
    return tied


def section_text(topic_i, section_j):
    """Renders one section as Markdown. KB bullets use a literal '*', which
    Telegram's Markdown parser would treat as an (often unmatched) bold
    marker, so they're swapped for a plain bullet character first.

    Single-section topics (e.g. פרטי קשר, מתקנים כלליים) have no meaningful
    header/title distinction — the lone section header just echoes the topic
    title — so they render under the title alone rather than "title — title"."""
    topic = topics[topic_i]
    section = topic["sections"][section_j]
    lines = []
    for line in section["body"].split("\n"):
        if line.startswith("*"):
            lines.append("• " + line[1:].lstrip())
        elif line.endswith(":"):
            if lines:
                lines.append("")
            lines.append(f"*{line}*")
        else:
            lines.append(line)
    body = "\n".join(lines)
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
CLARIFY_TEXT = "למה הכוונה? בחרו: 👇"
GREETING_TEXT = "שלום! 👋\n" + MENU_TEXT
THANKS_TEXT = "בשמחה! 😊\nאם יש עוד שאלה, בחרו נושא:"
NON_TEXT_TEXT = (
    "אני עונה רק על הודעות כתובות. 🙂\n"
    f"אפשר לבחור נושא מהתפריט, או לפנות לקבלה: {RECEPTION_PHONE}"
)


async def send_typed(context, chat_id, text, reply_markup):
    """Shows the Telegram 'typing…' indicator for a beat before replying, so
    a menu tap feels like a live conversation rather than an instant lookup."""
    await context.bot.send_chat_action(chat_id=chat_id, action="typing")
    await asyncio.sleep(random.uniform(*TYPING_DELAY_RANGE))
    await context.bot.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="Markdown"
    )


async def send_section(context, chat_id, topic_i, section_j):
    if len(topics[topic_i]["sections"]) == 1:
        sessions[chat_id] = None
        await send_typed(context, chat_id, section_text(topic_i, 0), topic_keyboard())
    else:
        sessions[chat_id] = topic_i
        await send_typed(context, chat_id, section_text(topic_i, section_j), section_keyboard(topic_i))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = None
    choices.pop(chat_id, None)
    welcome = "שלום! ברוכים הבאים לבוט המידע של מרכז הספורט. 🏊‍♂️🎾\n" + MENU_TEXT
    await send_typed(context, chat_id, welcome, topic_keyboard())


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    sessions[chat_id] = None
    choices.pop(chat_id, None)
    await send_typed(context, chat_id, MENU_TEXT, topic_keyboard())


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_text = (update.message.text or "").strip()
    if not user_text:
        return

    # A tap on one of the "which one did you mean?" buttons answers the
    # section that was offered. Any other message drops the offer.
    offered = choices.pop(chat_id, None)
    if offered and user_text in offered:
        await send_section(context, chat_id, *offered[user_text])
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

    words = normalize(user_text).split()
    if words and all(w in GREETING_WORDS for w in words):
        sessions[chat_id] = None
        text = THANKS_TEXT if any(w in THANKS_WORDS for w in words) else GREETING_TEXT
        await send_typed(context, chat_id, text, topic_keyboard())
        return

    match = match_section(user_text)
    if match:
        await send_section(context, chat_id, *match)
        return

    sessions[chat_id] = None
    options = clarify_options(user_text)
    if options:
        # Labelled by topic title alone: the tied candidates are always from
        # different topics, and the section is implied by the question.
        choices[chat_id] = {topics[ti]["title"]: (ti, si) for ti, si in options}
        rows = [[KeyboardButton(label)] for label in choices[chat_id]]
        rows.append([KeyboardButton(HOME_LABEL)])
        await send_typed(context, chat_id, CLARIFY_TEXT, ReplyKeyboardMarkup(rows, resize_keyboard=True))
        return

    await send_typed(context, chat_id, FALLBACK_TEXT, topic_keyboard())


async def handle_non_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Voice notes, photos, stickers, files: say so and show the menu, rather
    than leaving the member with no reply at all."""
    chat_id = update.effective_chat.id
    sessions[chat_id] = None
    choices.pop(chat_id, None)
    await send_typed(context, chat_id, NON_TEXT_TEXT, topic_keyboard())


def main():
    global topics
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
    application.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & ~filters.TEXT & ~filters.COMMAND & ~filters.StatusUpdate.ALL,
            handle_non_text,
        )
    )

    print("=" * 60)
    section_count = sum(len(t["sections"]) for t in topics)
    print(f"Rule-based Sport Center Bot started — {len(topics)} topics, {section_count} sections.")
    print("Knowledge base is local and static — edit dumb_bot/knowledge_base/*.txt and restart to update it.")
    print("Bot is now listening for messages... Press Ctrl+C to exit.")
    print("=" * 60)

    application.run_polling()


if __name__ == "__main__":
    main()
