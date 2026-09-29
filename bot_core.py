"""
bot_core.py

Shared logic for building the Gemini model from local files.
Used by both telegram_bot.py and interactive_bot.py so they never drift apart again.
"""

import os
import datetime
from typing import Literal

# pyrefly: ignore [missing-import]
from google import genai
# pyrefly: ignore [missing-import]
from google.genai import types
from pydantic import BaseModel

import llm_providers
import schedule_render

KNOWLEDGE_BASE_FOLDER = "knowledge_base"
MODEL_NAME = "gemini-2.5-flash-lite"

_client = None
_providers = None

CATEGORIES = ["מחירים", "מנוי", "בריכה", "חדר_כושר", "טניס", "אפליקציה", "אחר"]

OUTPUT_FORMAT_INSTRUCTIONS = f"""
# OUTPUT FORMAT (CRITICAL — every reply must be a JSON object matching this shape)
You must always return a JSON object with exactly these fields, IN THIS ORDER:
- "thinking": your private scratchpad, never shown to anyone. Write it FIRST, before deciding any other field. One to three short lines, in English, covering only what this specific message needs: what the person is actually asking (including what they meant if it's a follow-up to the previous turn), which Knowledge Base section answers it and whether it genuinely covers the question, any condition attached to that fact that must travel with it, and — if you are about to say you don't have something — confirmation that you actually checked every section first. Keep it terse and factual; this is reasoning, not a draft of the answer. Never put the answer here.
- "reply": your natural-language answer to show the person, following every rule above.
- "resolved": true if "reply" fully answers the question using the Knowledge Base; false if it doesn't (e.g. the topic isn't covered, or a clarifying question was asked instead of an answer). A complaint is never resolved by you: on every turn where is_complaint is true, resolved is false, including the turn that completes intake and tells them the פנייה was logged. Logging it passes the issue to the office; it doesn't solve it.
- "is_complaint": only meaningful when resolved is false. true only once the member has shown they want this passed on to the office — expressing real dissatisfaction (annoyed, upset, "this isn't okay"), explicitly asking to file/log a פנייה or complaint, or asking to be escalated/connected to a person about the issue. false while they're still just troubleshooting a problem with you, even if it's currently unresolved and you've pointed them to reception as a fallback — offering the reception number/email is not the same as logging a complaint, and doing so does NOT make is_complaint true by itself. A routine question gap (a fact missing, no schedule file loaded) is also never a complaint.
- "category": your best-guess single category for this exchange, one of: {", ".join(CATEGORIES)}. Always fill this in, even when resolved is true.
- "complaint_summary": only when is_complaint is true — a short, neutral 1-2 sentence summary of the customer's issue, in Hebrew, suitable for a complaints log. Leave it an empty string in every other case.
- "customer_name", "customer_id", "customer_phone": customer-detail intake fields for the פניות ציבור log (see COMPLAINT INTAKE section). Fill each with what is known from the conversation so far; empty string when unknown or when is_complaint is false. customer_id is the member number or ת.ז if mentioned. Do NOT collect a staff-member name — the log always records the author as the bot.
- "log_category": only meaningful when is_complaint is true — exactly one of חד"כ, בריכה, אחר per the COMPLAINT INTAKE section. Empty string otherwise.
- "complaint_ready": only meaningful when is_complaint is true — false while you are still asking whether they want it passed on as a פנייה, or still asking for essential intake details (customer name/phone); true once they're captured or the person declines to add them. When is_complaint is false, always true.

Do not guess resolved=true just to avoid marking something unresolved, and do not mark something a complaint just because it's unresolved — an "I don't have that information" gap is not automatically a complaint, and neither is a still-being-troubleshot technical problem the member hasn't asked you to escalate. When in doubt about is_complaint, prefer false unless the member has actually signaled they want it logged/escalated, not merely that something isn't working.
"""


class BotReply(BaseModel):
    """Structured shape every reply must follow — see the OUTPUT FORMAT
    section appended to the system prompt in build_model()."""

    # Generated first, deliberately: a scratchpad the model fills before it
    # commits to reply/resolved/is_complaint, so the grounding and continuity
    # checks happen before the answer instead of being rationalized after it.
    # Never surfaced to a member — no caller reads it. Defaulted so a provider
    # that omits it (the OpenAI-compatible path has no schema enforcement)
    # still validates.
    thinking: str = ""
    reply: str
    resolved: bool
    is_complaint: bool
    category: Literal[tuple(CATEGORIES)]
    complaint_summary: str
    # פניות ציבור intake fields — defaults keep older/weaker models that omit
    # them from failing validation (omission = "log immediately", the old behavior).
    customer_name: str = ""
    customer_id: str = ""
    customer_phone: str = ""
    log_category: str = ""
    complaint_ready: bool = True


def parse_reply(response_text):
    """Parses a model response into a BotReply. Raises ValueError on malformed JSON
    so callers can decide how to degrade (e.g. show the raw text) rather than crash."""
    try:
        return BotReply.model_validate_json(response_text)
    except Exception as e:
        raise ValueError(f"Model did not return valid structured JSON: {e}") from e


def load_file(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return None


# weekday() is Mon=0..Sun=6; the center's week starts on Sunday.
_HEBREW_WEEKDAYS = {6: "ראשון", 0: "שני", 1: "שלישי", 2: "רביעי", 3: "חמישי", 4: "שישי", 5: "שבת"}


def date_context_prefix(user_text, today=None):
    """Prepends the current date to a member's message so the model can resolve
    'today'/'tomorrow'/'this Friday' against a loaded monthly schedule. The model
    has no clock otherwise. Marked as system context so it isn't treated as the
    member's words, and kept out of the stored user_text (logging + edit-rewind)."""
    today = today or datetime.date.today()
    day = _HEBREW_WEEKDAYS[today.weekday()]
    stamp = f"{today.day:02d}.{today.month:02d}.{today.year}"
    return (
        f"[הקשר מערכת — לא הודעה מהלקוח] התאריך היום: יום {day}, {stamp}. "
        f"כשהלקוח שואל על \"היום\", \"מחר\", \"מחרתיים\", \"השבת\", \"יום שישי הקרוב\" וכד', "
        f"חשב את היום המבוקש לפי תאריך זה, והעדף לוח זמנים חודשי טעון אם הוא מכסה את התאריך.\n"
        f"הודעת הלקוח:\n{user_text}"
    )


def load_knowledge_base_folder():
    """Reads every .txt file in knowledge_base/ and merges them into one string.

    Every currently-*published* month's לוח_זמנים_* file is included — as of
    2026-08-10 the bot can know about more than one month at once (current +
    next), each independently published or not; an unpublished month simply
    isn't in this allowlist yet. What's still excluded is a filename that
    doesn't belong to ANY published month — that's the guard against Drive
    resurrecting a stale, already-deleted schedule file (drive_sync.sync_all()
    never deletes) rather than against having two legitimate months at once.
    This is the read-side half of the guard; schedule_render.publish_month()
    is the write-side half.
    """
    book = schedule_render.load_book()
    published_filenames = {
        schedule_render.filename_for(schedule_render.get_month(book, key))
        for key in book.get("published", [])
        if schedule_render.get_month(book, key) is not None
    }

    sections = []
    if os.path.isdir(KNOWLEDGE_BASE_FOLDER):
        for filename in sorted(os.listdir(KNOWLEDGE_BASE_FOLDER)):
            if not filename.endswith(".txt"):
                continue
            if filename.startswith("לוח_זמנים") and filename not in published_filenames:
                continue
            content = load_file(os.path.join(KNOWLEDGE_BASE_FOLDER, filename))
            if content:
                sections.append(f"## {filename}\n{content}")
    return "\n\n".join(sections)


def configure_gemini(api_key):
    global _client
    _client = genai.Client(api_key=api_key)


def configure_providers():
    """Sets up the multi-provider fallback chain (Groq -> Cerebras -> Gemini, or
    PROVIDER_FALLBACK_ORDER from .env) used for the actual chat-reply path.
    Raises RuntimeError if no provider key is set."""
    global _providers
    _providers = llm_providers.configure()


def get_client():
    """Exposes the configured Gemini client for callers that need a raw (non-chat)
    Gemini call directly."""
    return _client


def judge_json(prompt):
    """Single-turn JSON completion over the provider fallback chain, for the
    test harness's QA judge — resilient to any one provider's quota."""
    if _providers is None:
        raise RuntimeError("No LLM providers configured — call configure_providers() first.")
    return llm_providers.one_shot_json(_providers, prompt)


def get_providers():
    """Exposes the configured provider chain for callers that need the raw
    multi-turn/tool-calling primitives in llm_providers.py directly (the
    staff agent's tool loop, agent.py) rather than the one-shot/chat-session
    wrappers above."""
    if _providers is None:
        raise RuntimeError("No LLM providers configured — call configure_providers() first.")
    return _providers


DEFAULT_TIMEOUT_MS = 30000


class BotModel:
    """Wraps the provider fallback chain + system instruction behind the same
    .start_chat() interface the old single-provider Gemini model had, so
    callers didn't need to change when the fallback chain was added.
    """

    def __init__(self, providers, system_instruction):
        self._providers = providers
        self._system_instruction = system_instruction

    @property
    def system_instruction(self):
        return self._system_instruction

    def start_chat(self):
        return llm_providers.FallbackChatSession(
            self._providers, self._system_instruction, BotReply, parse_reply
        )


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

    full_system_instruction = (
        f"{system_prompt}\n\nKNOWLEDGE BASE:\n{full_knowledge}\n\n{OUTPUT_FORMAT_INSTRUCTIONS}"
    )

    if _providers is None:
        raise RuntimeError("No LLM providers configured — call configure_providers() first.")
    return BotModel(_providers, full_system_instruction)
