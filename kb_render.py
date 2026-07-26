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
    return f'* {item["text"]}'


def render_topic(topic):
    lines = [topic["title"]]
    for section in topic["sections"]:
        lines.extend([""] * section.get("gap_before", 0))
        lines.extend(section.get("headers", []))
        lines.extend(render_item(item) for item in section["items"])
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
