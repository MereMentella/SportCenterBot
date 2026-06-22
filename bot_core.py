"""
bot_core.py

Shared logic for building the Gemini model from local files.
Used by both telegram_bot.py and interactive_bot.py so they never drift apart again.
"""

import os
# pyrefly: ignore [missing-import]
import google.generativeai as genai

KNOWLEDGE_BASE_FOLDER = "knowledge_base"
MODEL_NAME = "gemini-2.5-flash-lite"


def load_file(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return None


def load_knowledge_base_folder():
    """Reads every .txt file in knowledge_base/ and merges them into one string."""
    sections = []
    if os.path.isdir(KNOWLEDGE_BASE_FOLDER):
        for filename in sorted(os.listdir(KNOWLEDGE_BASE_FOLDER)):
            if filename.endswith(".txt"):
                content = load_file(os.path.join(KNOWLEDGE_BASE_FOLDER, filename))
                if content:
                    sections.append(f"## {filename}\n{content}")
    return "\n\n".join(sections)


def configure_gemini(api_key):
    genai.configure(api_key=api_key)


def build_model():
    """
    Builds a fresh Gemini model from the current contents of system_prompt.txt,
    special_instructions.txt (local-only, NOT synced from Drive), and the
    knowledge_base/ folder (synced from Drive). Raises RuntimeError on failure —
    caller decides whether that's fatal.
    """
    system_prompt = load_file("system_prompt.txt")
    if not system_prompt:
        raise RuntimeError("system_prompt.txt not found or empty.")

    injected_sections = []

    special = load_file("special_instructions.txt")
    if special:
        injected_sections.append(
            f"## SPECIAL INSTRUCTIONS (OVERRIDE EVERYTHING BELOW)\n{special}"
        )
        print("   ✅ special_instructions.txt loaded — override active")
    else:
        print("   ℹ️  No special_instructions.txt found — running in normal mode")

    kb_content = load_knowledge_base_folder()
    if not kb_content:
        raise RuntimeError(
            f"'{KNOWLEDGE_BASE_FOLDER}/' folder is empty or missing — "
            "refusing to build a model with no knowledge base."
        )

    full_knowledge = ""
    if injected_sections:
        full_knowledge += "\n\n".join(injected_sections) + "\n\n"
    full_knowledge += kb_content

    full_system_instruction = f"{system_prompt}\n\nKNOWLEDGE BASE:\n{full_knowledge}"

    return genai.GenerativeModel(
        model_name=MODEL_NAME,
        system_instruction=full_system_instruction,
    )
