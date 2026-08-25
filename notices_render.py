"""Renders data/notices.json into special_instructions.txt — the override hook
bot_core.build_model() already reads (see bot_core.py:173). Only active notices
are rendered; the file is bot_core's signal that an override applies at all, so
when no notice is active it must not exist.
"""

import datetime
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


def sweep_expired(notices, today=None):
    """Pure — flips 'active' False on any notice whose expires_on has
    passed (active through expires_on inclusive). Returns (notices, changed)
    so callers can skip a write when nothing moved. No expires_on = never
    expires."""
    today = today or datetime.date.today().isoformat()
    changed = False
    swept = []
    for n in notices:
        expires_on = n.get("expires_on")
        if n.get("active") and expires_on and expires_on < today:
            n = dict(n, active=False)
            changed = True
        swept.append(n)
    return swept, changed


def load_swept(path=NOTICES_JSON):
    """load_notices() plus the expiry sweep, persisting the flip if
    anything changed — the self-healing choke point every reader should
    use instead of load_notices() directly, so an expired notice can never
    be read back as still active."""
    notices = load_notices(path)
    notices, changed = sweep_expired(notices)
    if changed:
        save_notices(notices, path)
    return notices


def render_special_instructions(notices=None, path=SPECIAL_INSTRUCTIONS_PATH):
    notices = notices if notices is not None else load_notices()
    notices, changed = sweep_expired(notices)
    if changed:
        save_notices(notices)
    active = [n for n in notices if n["active"]]
    if not active:
        if os.path.exists(path):
            os.remove(path)
        return None
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n\n".join(n["text"] for n in active))
    return path


def reactivating_clears_stale_expiry(notice, new_active, today=None):
    """True when turning this notice on would otherwise be silently undone
    by the next expiry sweep (sweep_expired) — its expires_on has already
    passed. The caller should clear expires_on in that case, or "activate"
    looks like it did nothing: it flips on, the very next read flips it
    back off, and nothing about that is visible to whoever clicked it."""
    if not new_active:
        return False
    today = today or datetime.date.today().isoformat()
    expires_on = notice.get("expires_on")
    return bool(expires_on and expires_on < today)


def new_notice(text, active=True, expires_on=None):
    # priority (deleted 2026-08-25) never affected render_special_instructions
    # above — only n["text"] is ever written to the bot-facing file — so
    # this was purely cosmetic: the UI hardcoded 'high' on every create and
    # never let staff change it, and the field is confirmed unused before
    # removal, not guessed. Older notices in data/notices.json may still
    # carry a stale "priority" key from before this — harmless, ignored.
    return {
        "id": uuid.uuid4().hex[:8],
        "text": text,
        "active": active,
        "expires_on": expires_on,
        "created_at": time.strftime("%Y-%m-%d %H:%M"),
    }
