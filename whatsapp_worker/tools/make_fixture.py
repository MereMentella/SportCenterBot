#!/usr/bin/env python3
"""Builds whatsapp_worker/test/fixtures/content.txt from ../dumb_bot/knowledge_base/*.txt."""

import os
import sys
from pathlib import Path

WORKER_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = WORKER_DIR.parent
DUMB_BOT_DIR = REPO_ROOT / "dumb_bot"
KB_DIR = DUMB_BOT_DIR / "knowledge_base"
OUT_PATH = WORKER_DIR / "test" / "fixtures" / "content.txt"

sys.path.insert(0, str(DUMB_BOT_DIR))
import rule_bot  # noqa: E402


def main():
    blocks = []
    for filename in sorted(os.listdir(KB_DIR)):
        if not filename.endswith(".txt"):
            continue
        if filename.startswith("לוח_זמנים"):
            continue
        content = rule_bot.load_file(str(KB_DIR / filename))
        if not content:
            continue
        lines = content.lstrip("\ufeff").split("\n")
        lines[0] = "# " + lines[0].lstrip("\ufeff#").strip()
        blocks.append("\n".join(lines))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text("\n\n".join(blocks) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {OUT_PATH} ({len(blocks)} topics)")


if __name__ == "__main__":
    main()
