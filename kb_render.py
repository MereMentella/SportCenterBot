"""Renders the structured knowledge base (data/kb.json) into knowledge_base/*.txt.

The bots are unchanged: rule_bot.parse_sections() and bot_core.load_knowledge_base_folder()
keep reading plain text exactly as before. This module is the only writer of those files,
which is what makes a malformed KB impossible to produce from the dashboard.
"""

import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KB_JSON = os.path.join(BASE_DIR, "data", "kb.json")
KB_FOLDER = os.path.join(BASE_DIR, "knowledge_base")

SHEKEL = 'ש"ח'


def render_item(item):
    kind = item.get("type", "text")
    if kind == "hours":
        return f'* {item["label"]}: {item["value"]}'
    if kind == "price":
        base = f'* {item["label"]}: {item["price"]} {SHEKEL}'
        if item.get("discounted"):
            return f'{base} (עם הנחה: {item["discounted"]} {SHEKEL}).'
        return f"{base}."
    if kind == "tiered_price":
        # Staff edits only the base price + per-unit step; the bot needs an
        # exact figure for every unit count so it never has to interpolate a
        # customer's price itself. Expand to one line per unit here, once,
        # rather than making the bot do arithmetic at answer time.
        base = int(item["base"])
        step = int(item["unit_price"])
        lo, hi = int(item["min_units"]), int(item["max_units"])
        lines = []
        for n in range(lo, hi + 1):
            unit_word = item["unit_label_singular"] if n == 1 else item["unit_label_plural"]
            total = base + n * step
            lines.append(f'* {item["label"]} {n} {unit_word}: {total:,} {SHEKEL}.')
        return lines
    return f'* {item["text"]}'


def strip_item_markers(rendered):
    """render_item()'s output is formatted for the bot's own knowledge file
    (a leading '* ' bullet marker, a trailing '.'), not for human-facing
    prose in a staff-facing proposal card or the agent's own context.
    Applied identically wherever render_item's output needs to read as a
    sentence instead of a knowledge-file line — an identical transformation
    can never turn a real change into a false no-op or vice versa, so this
    is purely cosmetic, not a second source of truth. Handles tiered_price's
    list-of-lines shape too (render_item returns a list for that kind)."""
    if isinstance(rendered, list):
        return [strip_item_markers(r) for r in rendered]
    s = rendered[2:] if rendered.startswith("* ") else rendered
    return s[:-1] if s.endswith(".") else s


def render_topic(topic):
    lines = [topic["title"]]
    for section in topic["sections"]:
        lines.extend([""] * section.get("gap_before", 0))
        lines.extend(section.get("headers", []))
        for item in section["items"]:
            rendered = render_item(item)
            if isinstance(rendered, list):
                lines.extend(rendered)
            else:
                lines.append(rendered)
    return "﻿" + "\r\n".join(lines)


def load_kb(path=KB_JSON):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def save_kb(kb, path=KB_JSON):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(kb, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def render_all(target_folder=KB_FOLDER, kb=None):
    kb = kb or load_kb()
    os.makedirs(target_folder, exist_ok=True)
    written = []
    for topic in kb["topics"]:
        path = os.path.join(target_folder, topic["file"])
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(render_topic(topic))
        written.append(path)
    return written


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else KB_FOLDER
    for written_path in render_all(target):
        print(f"wrote {written_path}")
