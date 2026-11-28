#!/usr/bin/env python3
"""Generates whatsapp_worker/test/golden.json from dumb_bot/rule_bot.py."""

import json
import sys
from pathlib import Path

WORKER_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = WORKER_DIR.parent
DUMB_BOT_DIR = REPO_ROOT / "dumb_bot"
OUT_PATH = WORKER_DIR / "test" / "golden.json"

sys.path.insert(0, str(DUMB_BOT_DIR))
import rule_bot  # noqa: E402


FUZZY_INPUTS = [
    "מתי הבריכה פתוחה",
    "לא מגיע לי קוד באפליקציה",
    "שעות חדר כושר",
    "כמה עולה מגרש טניס",
    "יש לוקרים?",
    "מה הטלפון של הקבלה",
    "בריחה",
    "מגרש טניט",
    "איך מבטלים מנוי",
    "מה מזג האוויר מחר",
]

ROUTING_INPUTS = [
    "מתי הבריכה פתוחה",
    "שעות בריכה",
    "עד מתי הבריכה פתוחה היום",
    "מתי חדר הכושר נפתח",
    "שעות חדר כושר",
    "כמה עולה כניסה לבריכה",
    "מחיר רחצה נפרדת",
    "מנוי משולב לבריכה",
    "שכחתי את הצ'יפ שלי",
    "איבדתי את הצ׳יפ",
    "אפשר להביא מאמן אישי",
    "מאמן אישי",
    "בריכת פעוטות",
    "בריכה טיפולית",
    "פארק המים",
    "לוקר",
    "יש מקלחות",
    "יש חוגים לילדים?",
    "חוגים בחדר כושר",
    "טנס",
    "איך מחדשים מנוי",
    "רוצה לבטל מנוי",
    "שעות רחצה נפרדת לנשים",
    "מאיזה גיל אפשר להיכנס לחדר כושר",
    "הבריכה מקורה? הגג פתוח?",
    "ילד בן 8 יכול לבוא לבריכה לבד",
]

CLARIFY_INPUTS = [
    "כמה עולה מנוי",
    "מחיר מנוי חודשי",
    "יש הנחה לחיילים",
    "הנחה לאזרח ותיק",
    "יש הנחה לסטודנטים",
    "תושב חוץ",
    "כמה עולה מנוי משולב",
    "מנוי שנתי זוגי",
    "מתי פתוח",
]

INLINE_CLARIFY_TAP_INPUTS = [
    "כמה עולה מנוי",
    "יש הנחה לחיילים",
]

INLINE_GREETING_INPUTS = [
    "שלום",
    "היי",
    "בוקר טוב",
    "תודה",
    "תודה רבה!",
]

EXTRA_INPUTS = [
    "מתי הבריכה פתוחה",
    "היי",
    "שלום",
    "תודה רבה",
    "?",
    "מחיר",
    "כמה עולה",
    "שעות",
    "מתי פתוח",
    "123",
    "בריחה",
    "אפליקצייה",
    "hello",
    "ילד בן 8",
    "צ׳יפ",
    "צ'יפ",
    "הבריכה",
    "ומחירון",
]


def classify_greeting(text):
    words = rule_bot.normalize(text).split()
    if words and all(w in rule_bot.GREETING_WORDS for w in words):
        return "thanks" if any(w in rule_bot.THANKS_WORDS for w in words) else "greeting"
    return None


def main():
    rule_bot.topics = rule_bot.build_index()

    topics_out = [
        {
            "title": t["title"],
            "sections": [{"header": s["header"], "body": s["body"]} for s in t["sections"]],
        }
        for t in rule_bot.topics
    ]

    section_texts = [
        [rule_bot.section_text(ti, si) for si in range(len(t["sections"]))]
        for ti, t in enumerate(rule_bot.topics)
    ]

    raw_inputs = (
        [t["title"] for t in rule_bot.topics]
        + [s["header"] for t in rule_bot.topics for s in t["sections"]]
        + FUZZY_INPUTS
        + ROUTING_INPUTS
        + CLARIFY_INPUTS
        + INLINE_CLARIFY_TAP_INPUTS
        + INLINE_GREETING_INPUTS
        + EXTRA_INPUTS
    )
    inputs = list(dict.fromkeys(raw_inputs))

    cases = []
    for q in inputs:
        m = rule_bot.match_section(q)
        c = rule_bot.clarify_options(q)
        cases.append(
            {
                "input": q,
                "match": list(m) if m is not None else None,
                "clarify": [list(pair) for pair in c],
                "greeting": classify_greeting(q),
            }
        )

    golden = {
        "topics": topics_out,
        "section_texts": section_texts,
        "cases": cases,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(golden, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Wrote {OUT_PATH} ({len(topics_out)} topics, {len(cases)} cases)")


if __name__ == "__main__":
    main()
