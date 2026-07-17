"""
llm_providers.py

Multi-provider LLM fallback for the main chat bot, same pattern as triggAIr's
FallbackLlmClient: try providers in order, any failure (quota, network,
malformed reply) hands off to the next one silently. Groq and Cerebras are
free-tier and OpenAI-API-compatible; Gemini stays last since its free quota
(20 req/day) is precious.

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

DEFAULT_ORDER = ["groq", "cerebras", "gemini"]

PROVIDER_SPECS = {
    "groq": {
        "env_key": "GROQ_API_KEY",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
    },
    "cerebras": {
        "env_key": "CEREBRAS_API_KEY",
        "kind": "openai",
        "base_url": "https://api.cerebras.ai/v1",
        "model": "gpt-oss-120b",
    },
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "kind": "gemini",
        "model": "gemini-2.5-flash-lite",
    },
}


def _build_client(spec):
    api_key = os.environ.get(spec["env_key"])
    if not api_key:
        return None
    if spec["kind"] == "openai":
        return OpenAI(api_key=api_key, base_url=spec["base_url"])
    return genai.Client(api_key=api_key)


def configure(order=None):
    """Builds one client per available provider (skips missing keys), in
    fallback order. Raises RuntimeError if none are configured."""
    order = order or [
        p.strip() for p in os.environ.get("PROVIDER_FALLBACK_ORDER", "").split(",") if p.strip()
    ] or DEFAULT_ORDER

    providers = []
    for name in order:
        spec = PROVIDER_SPECS.get(name)
        if not spec:
            continue
        client = _build_client(spec)
        if client is not None:
            providers.append((name, spec, client))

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
