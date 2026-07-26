"""Renders data/notices.json into special_instructions.txt — the override hook
bot_core.build_model() already reads (see bot_core.py:173). Only active notices
are rendered; the file is bot_core's signal that an override applies at all, so
when no notice is active it must not exist.
"""

import json
import os
import time
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NOTICES_JSON = os.path.join(BASE_DIR, "data", "notices.json")
SPECIAL_INSTRUCTIONS_PATH = os.path.join(BASE_DIR, "special_instructions.txt")


def load_notices(path=NOTICES_JSON):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)["notices"]


def save_notices(notices, path=NOTICES_JSON):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"notices": notices}, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def render_special_instructions(notices=None, path=SPECIAL_INSTRUCTIONS_PATH):
    notices = notices if notices is not None else load_notices()
    active = [n for n in notices if n["active"]]
    if not active:
        if os.path.exists(path):
            os.remove(path)
        return None
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n\n".join(n["text"] for n in active))
    return path


def new_notice(text, priority="normal", active=True):
    return {
        "id": uuid.uuid4().hex[:8],
        "text": text,
        "priority": priority,
        "active": active,
        "created_at": time.strftime("%Y-%m-%d %H:%M"),
    }
