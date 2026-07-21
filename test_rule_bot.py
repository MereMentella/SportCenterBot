"""
test_rule_bot.py

Headless regression test for rule_bot.py. Drives the real handler functions
(start, menu_command, handle_message) with fake Telegram Update/Context
objects that record what would have been sent — no bot token, no network,
no live chat needed. Run after any change to rule_bot.py or knowledge_base/:

    python3 test_rule_bot.py
"""

import sys
import asyncio

import rule_bot

FAILS = []


def check(cond, desc):
    print(("PASS" if cond else "FAIL"), desc)
    if not cond:
        FAILS.append(desc)


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_chat_action(self, chat_id, action):
        pass

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
        self.sent.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})


class FakeChat:
    def __init__(self, chat_id):
        self.id = chat_id


class FakeMessage:
    def __init__(self, text):
        self.text = text


class FakeUpdate:
    def __init__(self, chat_id, text=None):
        self.effective_chat = FakeChat(chat_id)
        self.message = FakeMessage(text) if text is not None else None


class FakeContext:
    def __init__(self, bot):
        self.bot = bot


MAX_ANSWER_CHARS = 1200  # regression guard for the original "huge message" complaint


async def send(ctx, chat_id, text):
    await rule_bot.handle_message(FakeUpdate(chat_id, text), ctx)
    return ctx.bot.sent[-1]


async def main():
    rule_bot.topics = rule_bot.build_index()
    rule_bot.sessions.clear()
    rule_bot.TYPING_DELAY_RANGE = (0, 0)  # skip the real typing delay in tests

    check(len(rule_bot.topics) > 0, "knowledge_base/ produced at least one topic")

    bot = FakeBot()
    ctx = FakeContext(bot)
    chat_id = 1

    # /start
    await rule_bot.start(FakeUpdate(chat_id), ctx)
    start_reply = bot.sent[-1]
    check(rule_bot.MENU_TEXT in start_reply["text"], "/start shows the main menu text")
    check(
        isinstance(start_reply["reply_markup"], rule_bot.ReplyKeyboardMarkup),
        "/start uses a reply keyboard (real user-sent button taps)",
    )

    # Walk every topic -> every section: menu opens, header matches, answer is
    # short, no stray literal '*' bullets left over (would break Markdown).
    for topic in rule_bot.topics:
        title = topic["title"]
        reply = await send(ctx, chat_id, title)

        # Single-section topics (פרטי קשר, מתקנים כלליים) skip the second menu
        # and show their content straight away, under the title alone.
        if len(topic["sections"]) == 1:
            check(
                reply["text"].startswith(f"*{title}*"),
                f"single-section topic '{title}' shows its content directly (no second menu)",
            )
            check(
                len(reply["text"]) < MAX_ANSWER_CHARS,
                f"single-section topic '{title}' is short ({len(reply['text'])} chars)",
            )
            continue

        check(title in reply["text"], f"tapping topic '{title}' opens its section menu")

        for section in topic["sections"]:
            header = section["header"]
            reply = await send(ctx, chat_id, header)
            expected_prefix = f"*{title} — {header}*\n\n"
            check(
                reply["text"].startswith(expected_prefix),
                f"section [{title} / {header}] routes to its own content, not a lookalike elsewhere",
            )
            check(
                len(reply["text"]) < MAX_ANSWER_CHARS,
                f"section [{title} / {header}] is short ({len(reply['text'])} chars < {MAX_ANSWER_CHARS})",
            )
            body_only = reply["text"][len(expected_prefix):]
            check(
                "*" not in body_only,
                f"section [{title} / {header}] has no stray '*' left in the body (Markdown-safe)",
            )

        reply = await send(ctx, chat_id, rule_bot.HOME_LABEL)
        check(reply["text"] == rule_bot.MENU_TEXT, f"home button returns to main menu after '{title}'")

    # Free-text fuzzy matching: (query, expected substring in reply, or None for fallback)
    fuzzy_cases = [
        ("מתי הבריכה פתוחה", "בריכה"),
        ("כמה עולה מנוי משולב", "מנוי משולב"),
        ("לא מגיע לי קוד באפליקציה", "תמיכה"),
        ("שעות חדר כושר", "חדר כושר"),
        ("כמה עולה מגרש טניס", "מחיר"),
        ("יש לוקרים?", "לוקרים"),
        ("מה הטלפון של הקבלה", "פרטי קשר"),
        # Typo tolerance: one edit away from a real topic keyword still routes.
        ("בריחה", "בריכה"),
        ("מגרש טניט", "טניס"),
        # Cancellations/freezes were re-added to פרטי_קשר by Itay after the
        # initial QA pass removed them — this now correctly resolves again.
        ("איך מבטלים מנוי", "ביטולים"),
        ("מה מזג האוויר מחר", None),
        ("שלום", None),
    ]
    for q, expected in fuzzy_cases:
        rule_bot.sessions.clear()
        reply = await send(ctx, chat_id, q)
        if expected is None:
            check(reply["text"] == rule_bot.FALLBACK_TEXT, f"free text '{q}' -> fallback (no confident match)")
        else:
            check(expected in reply["text"], f"free text '{q}' -> reply mentions '{expected}'")

    # Session continuity: a fuzzy match should set the topic context so the
    # next section tap resolves without re-tapping the topic button.
    rule_bot.sessions.clear()
    await send(ctx, chat_id, "מתי הבריכה פתוחה")
    pool_topic = next(t for t in rule_bot.topics if t["title"].startswith("בריכה"))
    other_header = pool_topic["sections"][2]["header"]
    reply = await send(ctx, chat_id, other_header)
    check(
        other_header in reply["text"],
        "after a fuzzy match, tapping another section of the same topic resolves without retapping the topic",
    )

    # Two chats shouldn't share session/topic state.
    rule_bot.sessions.clear()
    await send(ctx, 100, "בריכה")
    await send(ctx, 200, "חדר כושר")
    check(rule_bot.sessions.get(100) != rule_bot.sessions.get(200), "different chats keep independent topic context")

    print()
    if FAILS:
        print(f"{len(FAILS)} FAILING CHECK(S):")
        for f in FAILS:
            print(f"  - {f}")
    else:
        print("ALL CHECKS PASSED")
    return len(FAILS)


if __name__ == "__main__":
    n = asyncio.run(main())
    sys.exit(1 if n else 0)
