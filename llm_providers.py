"""
llm_providers.py

Multi-provider LLM fallback for the main chat bot, same pattern as triggAIr's
FallbackLlmClient: try providers in order, any failure (quota, network,
malformed reply) hands off to the next one silently.

Gemini is primary (2026-08-04): stronger instruction-following than Groq's
llama-3.3-70b in real testing (it was over-including unrequested pricing
info and repeating already-stated details across turns) — Itay's call,
quota is no longer the deciding factor. Groq is the fallback.

This is only used for the chat-reply path (bot_core.BotModel.start_chat()).
run_tests.py's QA judge calls Gemini directly and is untouched.
"""

import os
from types import SimpleNamespace

# pyrefly: ignore [missing-import]
from google import genai
# pyrefly: ignore [missing-import]
from google.genai import types as genai_types
from openai import OpenAI

# deepseek intentionally excluded from the default order: the key
# authenticates but the account has no funded balance (402 Insufficient
# Balance as of 2026-08-04), and Itay isn't funding it — not "free tier"
# like the other two, it's metered and needs a card. Spec kept below so
# flipping it back on later is a one-line change to DEFAULT_ORDER, not a
# rewrite. Never add "deepseek" back to DEFAULT_ORDER without confirming
# the account is funded.
# 2026-08-05: groq's free tier can no longer serve this bot at all. One
# request = system prompt + KB ~= 8365 tokens against a hard 8000 TPM
# org-wide cap (verified from the full untruncated 413, not a grep). That's
# a *single* message over the per-MINUTE budget, so even one turn fails and
# two turns in a minute is hopeless. Not a prompt-size problem to trim
# around — the KB alone will only grow. Gemini-only until that changes.
DEFAULT_ORDER = ["gemini"]

PROVIDER_SPECS = {
    "deepseek": {
        "env_key": "DEEPSEEK_API_KEY",
        "kind": "openai",
        "base_url": "https://api.deepseek.com",
        # deepseek-chat = V3, the fast general model. deepseek-reasoner (R1)
        # is the "pro"/thinking model — not needed for KB Q&A + structured JSON.
        "model": "deepseek-chat",
    },
    "groq": {
        "env_key": "GROQ_API_KEY",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        # openai/gpt-oss-120b (2026-08-04) — Itay's real-conversation testing
        # found it noticeably better at instruction-following than
        # llama-3.3-70b (less over-inclusion, less repeating already-stated
        # info). Free-tier TPM cap on this Groq org is 8000 (an earlier
        # comment here said "8" — that was a misread of a truncated log
        # line, corrected after re-checking the raw error text). Baseline
        # payload (system prompt + KB) is ~6.7K tokens, so long conversations
        # can still 413 once history pushes a request over 8000 — accepted
        # tradeoff, falls through to gemini/llama on that turn rather than
        # failing the whole request.
        "model": "openai/gpt-oss-120b",
    },
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "kind": "gemini",
        # 2026-08-05: gemini-2.5-flash returns 404 "no longer available to
        # new users" on freshly created projects, and the original key's
        # free-tier quota for it was capped at 20 req/day/project (not the
        # ~1500/day figure that applies to current-gen models). Switched to
        # gemini-3.5-flash, current-gen, confirmed working on both the
        # original key and a brand-new-project key.
        "model": "gemini-3.5-flash",
    },
}


def _build_client(spec, api_key):
    if spec["kind"] == "openai":
        return OpenAI(api_key=api_key, base_url=spec["base_url"])
    return genai.Client(api_key=api_key)


def _keys_for(spec):
    """A provider's env var may hold several comma-separated keys (e.g.
    multiple free-tier Groq keys) to round-robin across for more effective
    quota — a 429 on one key falls through to the next before the next
    provider in the chain."""
    raw = os.environ.get(spec["env_key"], "")
    return [k.strip() for k in raw.split(",") if k.strip()]


def configure(order=None):
    """Builds one client per available provider key (skips missing keys), in
    fallback order — a provider with multiple comma-separated keys expands
    into one entry per key, tried consecutively. Raises RuntimeError if none
    are configured."""
    order = order or [
        p.strip() for p in os.environ.get("PROVIDER_FALLBACK_ORDER", "").split(",") if p.strip()
    ] or DEFAULT_ORDER

    providers = []
    for name in order:
        spec = PROVIDER_SPECS.get(name)
        if not spec:
            continue
        keys = _keys_for(spec)
        for i, api_key in enumerate(keys):
            label = name if len(keys) == 1 else f"{name}#{i + 1}"
            providers.append((label, spec, _build_client(spec, api_key)))

    if not providers:
        raise RuntimeError(
            "No LLM provider configured — set at least one of "
            + ", ".join(s["env_key"] for s in PROVIDER_SPECS.values())
            + " in .env."
        )
    return providers


_JSON_ONLY_REMINDER = (
    "REMINDER: reply with ONLY the JSON object described above — no text, "
    "headings, or markdown before or after it."
)


def _call_openai_compatible(client, spec, system_instruction, messages):
    resp = client.chat.completions.create(
        model=spec["model"],
        messages=(
            [{"role": "system", "content": system_instruction}]
            + messages
            + [{"role": "system", "content": _JSON_ONLY_REMINDER}]
        ),
        response_format={"type": "json_object"},
        timeout=30,
    )
    return resp.choices[0].message.content


def _call_gemini(client, spec, system_instruction, messages, response_schema):
    contents = [
        genai_types.Content(
            role=("model" if m["role"] == "assistant" else "user"),
            parts=[genai_types.Part(text=m["content"])],
        )
        for m in messages
    ]
    resp = client.models.generate_content(
        model=spec["model"],
        contents=contents,
        config=genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            http_options=genai_types.HttpOptions(timeout=30000),
            response_mime_type="application/json",
            response_schema=response_schema,
        ),
    )
    return resp.text


def one_shot_json(providers, prompt):
    """Single-turn JSON completion tried across the provider chain, for callers
    that need a raw (non-chat) call resilient to any one provider's quota —
    e.g. run_tests.py's QA judge. Returns the raw text of the first provider
    that answers; raises RuntimeError with all errors if none do."""
    errors = []
    for name, spec, client in providers:
        try:
            if spec["kind"] == "openai":
                resp = client.chat.completions.create(
                    model=spec["model"],
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    timeout=30,
                )
                return resp.choices[0].message.content
            resp = client.models.generate_content(
                model=spec["model"],
                contents=prompt,
                config=genai_types.GenerateContentConfig(
                    http_options=genai_types.HttpOptions(timeout=30000),
                    response_mime_type="application/json",
                    # gemini-3.5-flash thinks by default; on a long enough
                    # prompt (e.g. agent.py's clarify-continuation calls,
                    # which carry the original request + question + answer)
                    # invisible thinking tokens can eat enough of the output
                    # budget that resp.text comes back mid-JSON with no
                    # closing brace. Every one_shot_json caller wants a
                    # short structured object, not reasoning — turn thinking
                    # off outright rather than trimming prompts around it.
                    thinking_config=genai_types.ThinkingConfig(thinking_budget=0),
                ),
            )
            return resp.text
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {str(e)[:200]}")
            continue
    raise RuntimeError("All LLM providers failed. " + " | ".join(errors))


class FallbackChatSession:
    """Same .send_message(text) -> response.text interface bot_core's callers
    already use, but tries each configured provider in order per turn."""

    def __init__(self, providers, system_instruction, response_schema, parse_reply):
        self._providers = providers
        self._system_instruction = system_instruction
        self._response_schema = response_schema
        self._parse_reply = parse_reply
        self._messages = []

    def turn_count(self):
        """Number of completed user/assistant exchanges so far."""
        return len(self._messages) // 2

    def update_system_instruction(self, system_instruction):
        """Swap the system instruction (e.g. after a Drive KB refresh rebuilt
        the model) while keeping the accumulated conversation history — so a
        KB update never wipes an in-flight conversation's context."""
        self._system_instruction = system_instruction

    def rewind(self, turn_count):
        """Drops all turns after the given count, so a later send_message()
        continues as if those turns never happened — used when a Telegram
        message gets edited and the conversation needs to forget everything
        that came after it."""
        self._messages = self._messages[: turn_count * 2]

    def send_message(self, text):
        self._messages.append({"role": "user", "content": text})

        errors = []
        for name, spec, client in self._providers:
            try:
                if spec["kind"] == "openai":
                    raw = _call_openai_compatible(client, spec, self._system_instruction, self._messages)
                else:
                    raw = _call_gemini(client, spec, self._system_instruction, self._messages, self._response_schema)

                self._parse_reply(raw)  # validate before accepting; malformed JSON counts as this provider failing
                self._messages.append({"role": "assistant", "content": raw})
                return SimpleNamespace(text=raw)
            except Exception as e:
                errors.append(f"{name}: {type(e).__name__}: {str(e)[:200]}")
                continue

        # Don't record the failed user turn's reply — next send_message() will just retry all providers again.
        raise RuntimeError("All LLM providers failed. " + " | ".join(errors))
