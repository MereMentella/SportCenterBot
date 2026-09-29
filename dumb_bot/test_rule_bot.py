"""
test_rule_bot.py

Headless regression test for rule_bot.py. Drives the real handler functions
(start, menu_command, handle_message) with fake Telegram Update/Context
objects that record what would have been sent — no bot token, no network,
no live chat needed. Run after any change to rule_bot.py or knowledge_base/:

    python3 test_rule_bot.py
"""

import re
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

    # Menu structure (Itay, 2026-09-29): one place per piece of information.
    def menu(prefix):
        topic = next((t for t in rule_bot.topics if t["title"].startswith(prefix)), None)
        return [s["header"] for s in topic["sections"]] if topic else None

    price = "מחירון (תושב חוץ - מחיר כפול)"
    check(menu("בריכה") == ["שעות פעילות", "נהלי בריכה", price], f"pool menu is hours / rules / one price list (got {menu('בריכה')})")
    check(menu("חדר כושר") == ["שעות פעילות", "נהלי חדר כושר", price], f"gym menu is hours / rules / one price list (got {menu('חדר כושר')})")
    check(len(menu("פרטי קשר") or []) == 1, "פרטי קשר is one tap, no second menu")
    check(len(menu("מתקנים כלליים") or []) == 1, "מתקנים כלליים is one tap, no second menu")
    kb_text = " ".join(s["body"] for t in rule_bot.topics for s in t["sections"])
    check("פיקדון" not in kb_text, "no chip-deposit info anywhere")
    for t in rule_bot.topics:
        check(any(ord(ch) > 0x2600 for ch in t["title"]), f"topic '{t['title']}' has an emoji")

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
            # Bold sub-labels (*רחצה נפרדת:*) are the only Markdown allowed in a body.
            body_only = re.sub(r"^\*[^*\n]+\*$", "", reply["text"][len(expected_prefix):], flags=re.M)
            check(
                "*" not in body_only,
                f"section [{title} / {header}] has no stray '*' left in the body (Markdown-safe)",
            )

        reply = await send(ctx, chat_id, rule_bot.HOME_LABEL)
        check(reply["text"] == rule_bot.MENU_TEXT, f"home button returns to main menu after '{title}'")

    # Free-text fuzzy matching: (query, expected substring in reply, or None for fallback)
    fuzzy_cases = [
        ("מתי הבריכה פתוחה", "בריכה"),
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
        ("איך מבטלים מנוי", "פרטי קשר"),
        ("מה מזג האוויר מחר", None),
    ]
    for q, expected in fuzzy_cases:
        rule_bot.sessions.clear()
        reply = await send(ctx, chat_id, q)
        if expected is None:
            check(reply["text"] == rule_bot.FALLBACK_TEXT, f"free text '{q}' -> fallback (no confident match)")
        else:
            check(expected in reply["text"], f"free text '{q}' -> reply mentions '{expected}'")

    # Exact routing: (query, topic title prefix, section header substring or
    # None when any section of the topic is fine). Asserts on the answer's
    # heading line, so landing on the right topic but the wrong section fails.
    routing_cases = [
        ("מתי הבריכה פתוחה", "בריכה", "שעות פעילות"),
        ("שעות בריכה", "בריכה", "שעות פעילות"),
        ("עד מתי הבריכה פתוחה היום", "בריכה", "שעות פעילות"),
        ("מתי חדר הכושר נפתח", "חדר כושר", "שעות פעילות"),
        ("שעות חדר כושר", "חדר כושר", "שעות פעילות"),
        ("כמה עולה כניסה לבריכה", "בריכה", "מחירון"),
        ("מחיר רחצה נפרדת", "בריכה", "מחירון"),
        ("מנוי משולב לבריכה", "בריכה", "מחירון"),
        ("שכחתי את הצ'יפ שלי", "תמיכה", "מידע אישי"),
        ("איבדתי את הצ׳יפ", "תמיכה", "מידע אישי"),
        ("אפשר להביא מאמן אישי", "חדר כושר", "נהלי חדר כושר"),
        ("מאמן אישי", "חדר כושר", "נהלי חדר כושר"),
        ("בריכת פעוטות", "מתקנים", None),
        ("בריכה טיפולית", "פרטי קשר", None),
        ("פארק המים", "פרטי קשר", None),
        ("לוקר", "מתקנים", None),
        ("יש מקלחות", "מתקנים", None),
        ("יש חוגים לילדים?", "פרטי קשר", None),
        ("חוגים בחדר כושר", "חדר כושר", None),
        ("טנס", "מגרשי טניס", None),
        ("איך מחדשים מנוי", "תמיכה", "מדיניות מנויים"),
        ("רוצה לבטל מנוי", "פרטי קשר", None),
        # One edit from a section keyword isn't a typo of it (לנשים/נכים, לחדר/לחדש).
        ("שעות רחצה נפרדת לנשים", "בריכה", "מחירון"),
        ("מאיזה גיל אפשר להיכנס לחדר כושר", "חדר כושר", "נהלי חדר כושר"),
        ("הבריכה מקורה? הגג פתוח?", "בריכה", "נהלי בריכה"),
        # Numbers in a question don't match prices ("8" vs "8,950").
        ("ילד בן 8 יכול לבוא לבריכה לבד", "בריכה", "נהלי בריכה"),
    ]
    for q, topic_prefix, header_part in routing_cases:
        rule_bot.sessions.clear()
        reply = await send(ctx, chat_id, q)
        heading = reply["text"].split("\n")[0]
        ok = heading.startswith(f"*{topic_prefix}") and (header_part is None or header_part in heading)
        check(ok, f"free text '{q}' -> [{topic_prefix} / {header_part}] (got '{heading}')")

    def button_labels(reply):
        return [b.text for row in reply["reply_markup"].keyboard for b in row if b.text != rule_bot.HOME_LABEL]

    # Ambiguous between facilities: ask which one, offering only the tied topics.
    clarify_cases = [
        ("כמה עולה מנוי", {"בריכה", "חדר כושר"}),
        ("מחיר מנוי חודשי", {"בריכה", "חדר כושר"}),
        ("יש הנחה לחיילים", {"בריכה", "חדר כושר"}),
        ("הנחה לאזרח ותיק", {"בריכה", "חדר כושר"}),
        ("יש הנחה לסטודנטים", {"בריכה", "חדר כושר"}),
        ("תושב חוץ", {"בריכה", "חדר כושר"}),
        ("כמה עולה מנוי משולב", {"בריכה", "חדר כושר"}),
        ("מנוי שנתי זוגי", {"בריכה", "חדר כושר"}),
        ("מתי פתוח", {"בריכה", "חדר כושר", "מגרשי טניס"}),
    ]
    for q, expected_topics in clarify_cases:
        rule_bot.sessions.clear()
        reply = await send(ctx, chat_id, q)
        labels = button_labels(reply) if reply["text"] == rule_bot.CLARIFY_TEXT else []
        got = {p for p in expected_topics if any(l.startswith(p) for l in labels)}
        check(
            got == expected_topics and len(labels) == len(expected_topics),
            f"free text '{q}' -> asks which of {sorted(expected_topics)} (got {labels})",
        )

    # Tapping a clarify choice answers the section that was tied, not the topic menu.
    for q, tap_prefix, header_part in [
        ("כמה עולה מנוי", "בריכה", "מחירון"),
        ("יש הנחה לחיילים", "חדר כושר", "מחירון"),
    ]:
        rule_bot.sessions.clear()
        reply = await send(ctx, chat_id, q)
        label = next((l for l in button_labels(reply) if l.startswith(tap_prefix)), None)
        reply = await send(ctx, chat_id, label) if label else {"text": ""}
        heading = reply["text"].split("\n")[0]
        check(
            heading.startswith(f"*{tap_prefix}") and header_part in heading,
            f"after '{q}', tapping '{tap_prefix}' answers [{tap_prefix} / {header_part}] (got '{heading}')",
        )
    # ...and the choice doesn't linger: the same button tapped later opens the topic menu.
    reply = await send(ctx, chat_id, label)
    check("באיזה נושא" in reply["text"], "a clarify choice is one-shot; a later tap opens the topic menu")

    # Greetings and thanks get a human reply, not "didn't find an answer".
    for q, expected_text in [
        ("שלום", rule_bot.GREETING_TEXT),
        ("היי", rule_bot.GREETING_TEXT),
        ("בוקר טוב", rule_bot.GREETING_TEXT),
        ("תודה", rule_bot.THANKS_TEXT),
        ("תודה רבה!", rule_bot.THANKS_TEXT),
    ]:
        rule_bot.sessions.clear()
        reply = await send(ctx, chat_id, q)
        check(reply["text"] == expected_text, f"'{q}' -> greeting/thanks reply, not fallback")

    # Voice notes, photos, stickers: an answer, never silence.
    await rule_bot.handle_non_text(FakeUpdate(chat_id), ctx)
    check(bot.sent[-1]["text"] == rule_bot.NON_TEXT_TEXT, "non-text message -> 'text only' reply with the menu")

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
