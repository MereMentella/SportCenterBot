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

import json
import logging
import os
import re
import threading
import time
from types import SimpleNamespace

import httpx
# pyrefly: ignore [missing-import]
from google import genai
# pyrefly: ignore [missing-import]
from google.genai import types as genai_types
from openai import OpenAI

logger = logging.getLogger(__name__)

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
    "openrouter": {
        "env_key": "OPENROUTER_API_KEY",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        # Used by L2 only, through L2_MODEL_PLAN (which names the model).
        "model": None,
    },
    "openai": {
        "env_key": "OPENAI_API_KEY",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        # Last resort only, through L2_MODEL_PLAN (which names the model):
        # paid per message, so it runs only when every Gemini model failed.
        "model": None,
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
        # 2026-08-25: gemini-3.5-flash -> gemini-3.6-flash. Measured, same
        # key, same real L2 request (full system prompt + KB + BotReply
        # schema), alternating samples to control for contention:
        # 3.5-flash 11.18/10.23/10.96s vs 3.6-flash 3.58/3.97/3.20s — ~3x —
        # and 3.5-flash additionally 503'd/504'd outright on several calls
        # that day. L3's tool-calling path is faster on it too (1.70s for a
        # get_roster round). gemini-3.5-flash-lite was tested and rejected:
        # fastest on a one-fact question (1.88s) but 31.69s on a two-part one,
        # and it put two different Friday closing times in a single member
        # reply. gemini-3.7-flash 504'd on 4/4 attempts.
        # NOTE: 3.6-flash rejects thinking_budget=0 with a 400 — it accepts
        # thinking_level MINIMAL or LOW only. Every call site below therefore
        # uses thinking_level; don't reintroduce a budget here.
        "model": "gemini-3.6-flash",
    },
}

# L2 member chat and, since 2026-09-30, L3's agent (tool_chat). 2026-09-29,
# Itay's call: 3.5-flash first, after 3.6-flash answered two live test turns
# in a row with 503 "model is currently experiencing high demand". Each entry
# is (provider, model, retries): a 503 gets that many retries on the same model after
# a short pause, since these spikes are usually brief. Still failing, or out
# of quota on every key, or timed out, the turn moves to the next model,
# which has its own capacity and its own free-tier quota.
# gemini-3-flash-preview (added the same day): while 3.5/3.6/3.7/3.8-flash
# were all 503/504 at once, it answered in ~1.5s, and a real L2 exchange on
# it (full prompt + KB + notices) gave today's hours, the narrow-first
# pricing question and the soldier price from memory, all correct.
# openrouter/openai/gpt-4.1-mini (added the same day, first in line): a
# different company's servers, so a Gemini-wide capacity crunch like that
# day's doesn't take L2 down with it. Paid per message (~$0.006 at the L2
# prompt's size); OpenRouter's free models were tested and rejected that day
# (29s-2min answers, an empty reply, and "rate-limited upstream" on the
# rest). With no credit on the account it answers 402 in a fraction of a
# second and the turn moves on to Gemini.
# 2026-09-30, Itay's call: Gemini only 3.5-flash or newer, so
# gemini-3-flash-preview is out and gemini-3.8-flash is in. Order from that
# day's live timings: 3.6-flash answered every L2/L3 call (~3.3s / ~1.5-2.3s),
# 3.8-flash answered L3 (4.7s) but 503'd on L2, 3.5-flash 503'd on every call.
# 2026-10-05, Itay's call: OpenRouter out (its account has no credit and he
# won't pay a service he doesn't know). OpenAI direct (same gpt-4.1-mini, his
# own key with $5 prepaid) goes LAST: tried only after every Gemini model has
# failed on this turn. While those Gemini models sit in their 180s cooldown,
# _l2_plan_now() puts the ready OpenAI entry ahead of them, so the next turns
# don't wait out models that just failed. No OPENAI_API_KEY in .env = skipped.
L2_MODEL_PLAN = [
    ("gemini", "gemini-3.6-flash", 1),
    ("gemini", "gemini-3.8-flash", 0),
    ("gemini", "gemini-3.5-flash", 0),
    ("openai", "gpt-4.1-mini", 0),
]
_RETRY_PAUSE_SECONDS = 2
# A model that just answered 5xx or timed out is tried last (and without its
# retry) for this long, so only the first member after an outage waits out
# the failing models, not every member.
_MODEL_COOLDOWN_SECONDS = 180
_model_cooldown_until = {}


def _l2_plan_now():
    now = time.monotonic()
    with _cooldown_lock:
        snapshot = dict(_model_cooldown_until)
    ready = [(p, m, r) for p, m, r in L2_MODEL_PLAN if snapshot.get((p, m), 0.0) <= now]
    cooling = [(p, m, 0) for p, m, r in L2_MODEL_PLAN if snapshot.get((p, m), 0.0) > now]
    return ready + cooling


def _cool_model(provider, model):
    with _cooldown_lock:
        _model_cooldown_until[(provider, model)] = time.monotonic() + _MODEL_COOLDOWN_SECONDS


_l2_extra_providers_cache = None


def _l2_extra_providers(present):
    """Clients for the providers L2_MODEL_PLAN names beyond the shared chain
    (openai), built once, and only for those with a key in .env."""
    global _l2_extra_providers_cache
    if _l2_extra_providers_cache is None:
        names = []
        for p, _, _ in L2_MODEL_PLAN:
            if p not in present and p not in names and _keys_for(PROVIDER_SPECS[p]):
                names.append(p)
        _l2_extra_providers_cache = configure(names) if names else []
    return _l2_extra_providers_cache


def _provider_of(label):
    return label.split("#")[0]


# --- failure handling ------------------------------------------------------
# A 429 and a 5xx mean opposite things for a multi-key chain, and until
# 2026-08-25 all three loops in this file treated them identically (a blanket
# `except Exception: continue`). 429 is *this key's* quota, so the next key is
# worth trying. 503/504 is the model being unavailable to everyone, and every
# key here holds a key to the same model — falling through just pays the same
# 30s timeout once per key before failing anyway (measured that day: 4 keys x
# 30s ~= 2 minutes for a member to reach an error page).

_KEY_COOLDOWN_SECONDS = 60
_cooldown_until = {}
_cooldown_lock = threading.Lock()


_KEY_PATTERN = re.compile(r"(sk-[A-Za-z0-9]*-?|AIza)[A-Za-z0-9_\-*]{4,}")


def _err(name, model, e):
    """One failure line for the logs, with anything key-shaped scrubbed out:
    OpenAI's 401 message echoes the start of the key it was given."""
    return _KEY_PATTERN.sub("[key]", f"{name}/{model}: {type(e).__name__}: {str(e)[:200]}")


def _status_code(exc):
    """HTTP status off a provider SDK's exception, or None. google-genai puts
    it on .code, the OpenAI SDK on .status_code; a client-side timeout has
    neither."""
    for attr in ("code", "status_code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    return None


def _live_first(providers):
    """`providers` reordered so any key currently cooling off from a 429 sorts
    last, instead of every call restarting at a key that is known to be out of
    quota. (Backend logs from 2026-08-24 15:37 onward show 1-2 wasted 429
    round-trips before almost every answer — ~3.2s of one 9.86s agent turn.)

    Never drops a provider: a cooling key is still tried once the ready ones
    have failed, so a stale cooldown can't turn "all keys busy" into "no call
    attempted at all"."""
    now = time.monotonic()
    with _cooldown_lock:
        snapshot = dict(_cooldown_until)
    ready = [p for p in providers if snapshot.get(p[0], 0.0) <= now]
    cooling = [p for p in providers if snapshot.get(p[0], 0.0) > now]
    return ready + cooling


def _try_next_provider_after(name, exc):
    """Records what a failure implies for the rest of the chain and returns
    whether continuing to the next provider is worth the wait. See the block
    comment above for why 429 and 5xx diverge here."""
    status = _status_code(exc)
    if status == 429:
        with _cooldown_lock:
            _cooldown_until[name] = time.monotonic() + _KEY_COOLDOWN_SECONDS
        return True
    if status is not None and status >= 500:
        return False
    if isinstance(exc, httpx.TimeoutException):
        return False
    # Anything else (a 400, or a malformed reply the caller rejected) is
    # specific to this provider/model — keep the original fall-through.
    return True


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
        # An L2 reply (thinking + reply JSON) is well under this. Without a
        # cap, OpenRouter reserves credit for the model's maximum (65,536
        # tokens) and refuses the call on a small balance.
        max_tokens=2048,
        timeout=30,
    )
    return resp.choices[0].message.content


# gemini-3.8-flash rejects MINIMAL with a 400 (2026-09-30); LOW is its lowest.
_LOWEST_THINKING_LEVEL = {"gemini-3.8-flash": "LOW"}


def _thinking_level(model):
    return _LOWEST_THINKING_LEVEL.get(model, "MINIMAL")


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
            # 2026-08-24: this was the one Gemini call site left with
            # thinking on its (undocumented) default — one_shot_json and
            # tool_chat both turned it down, but this path answers real
            # member questions, so cutting it entirely risked quality on the
            # rare multi-part question. MINIMAL keeps a little reasoning.
            # 2026-08-25 follow-up: measuring this properly showed the
            # thinking level was never where L2's latency lived — the model
            # pin was (see PROVIDER_SPECS). MINIMAL stays because it's also
            # the lowest level gemini-3.6-flash accepts, but don't expect
            # seconds from tuning it.
            thinking_config=genai_types.ThinkingConfig(thinking_level=_thinking_level(spec["model"])),
        ),
    )
    return resp.text


def one_shot_json(providers, prompt):
    """Single-turn JSON completion over the L2 model plan (gemini 3.6 -> 3.8
    -> 3.5 -> OpenAI as the last resort, same per-model retry + 180s cooldown as the L2
    chat and L3 agent paths), for callers that need a raw (non-chat) call —
    the roster parser (roster_parse.parse_week) and run_tests.py's QA judge.
    Returns the raw text of the first model that answers; raises RuntimeError
    with every error if none do.

    2026-10-01: was a gemini-only loop that *broke* the chain on any 5xx, so
    a single 503 on gemini-3.6-flash (frequent "high demand") failed the whole
    call with no fallback — the roster auto-build errored on the first attempt
    and only worked on a retry once 3.6 recovered. Now shares tool_chat's plan
    walk, so a 503 on one model falls through to the next (and to OpenRouter)."""
    providers = providers + _l2_extra_providers({_provider_of(p[0]) for p in providers})
    errors = []
    for provider, model, retries in _l2_plan_now():
        keys = [p for p in providers if _provider_of(p[0]) == provider]
        if not keys:
            continue
        for attempt in range(1 + retries):
            if attempt:
                time.sleep(_RETRY_PAUSE_SECONDS)
            result, failure = _one_shot_json_keys(keys, model, prompt, errors)
            if result is not None:
                return result
            if failure != 503:
                break
        if failure in (503, "unavailable"):
            _cool_model(provider, model)
    raise RuntimeError("All LLM providers failed. " + " | ".join(errors))


def _one_shot_json_keys(keys, model, prompt, errors):
    """One pass over one provider's keys on one model, same (result, failure)
    contract as _tool_chat_keys — but for a single-turn JSON completion."""
    for name, spec, client in _live_first(keys):
        try:
            if spec["kind"] == "openai":
                resp = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    # Same OpenRouter credit-reservation cap as L2's call.
                    max_tokens=2048,
                    timeout=30,
                )
                return resp.choices[0].message.content, None
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=genai_types.GenerateContentConfig(
                    http_options=genai_types.HttpOptions(timeout=30000),
                    response_mime_type="application/json",
                    # Keep thinking as low as the model allows: every caller
                    # wants a short structured object, not reasoning, and
                    # invisible thinking tokens can eat the output budget and
                    # truncate the JSON mid-object. 3.8-flash needs LOW (it
                    # 400s on MINIMAL); _thinking_level handles that.
                    thinking_config=genai_types.ThinkingConfig(thinking_level=_thinking_level(model)),
                ),
            )
            return resp.text, None
        except Exception as e:
            errors.append(_err(name, model, e))
            if not _try_next_provider_after(name, e):
                return None, 503 if _status_code(e) == 503 else "unavailable"
    return None, None


def _gemini_contents(messages):
    """Internal message list -> Gemini Content list. Gemini has no "tool"
    role — a function result goes back as a "user"-role Content carrying a
    function_response Part (this is the documented Gemini convention, not a
    guess); an assistant turn with tool_calls becomes a "model"-role Content
    with one function_call Part per call (plus a text Part if the model also
    said something alongside the calls)."""
    contents = []
    for m in messages:
        role = m["role"]
        if role == "user":
            contents.append(genai_types.Content(role="user", parts=[genai_types.Part(text=m["content"])]))
        elif role == "tool":
            contents.append(genai_types.Content(role="user", parts=[
                genai_types.Part(function_response=genai_types.FunctionResponse(
                    id=m.get("tool_call_id"), name=m["name"], response={"result": m["content"]},
                ))
            ]))
        else:  # assistant
            parts = []
            for tc in m.get("tool_calls") or []:
                parts.append(genai_types.Part(
                    function_call=genai_types.FunctionCall(id=tc["id"], name=tc["name"], args=tc["args"]),
                    # Gemini 3 rejects a replayed function_call part in a
                    # multi-turn tool conversation without its original
                    # thought_signature, even with thinking disabled (400
                    # INVALID_ARGUMENT, confirmed live) — must round-trip the
                    # exact bytes the model returned, not merely reconstruct
                    # the call. Stashed under this provider-scoped key by
                    # _parse_gemini_tool_response below; absent for a
                    # tool_call replayed from a non-Gemini provider's turn.
                    thought_signature=tc.get("_gemini_thought_signature"),
                ))
            if m.get("content"):
                parts.append(genai_types.Part(text=m["content"]))
            contents.append(genai_types.Content(role="model", parts=parts))
    return contents


def _gemini_tools(tools):
    if not tools:
        return None
    return [genai_types.Tool(function_declarations=[
        genai_types.FunctionDeclaration(
            name=t["name"], description=t["description"], parameters=t["parameters"],
        )
        for t in tools
    ])]


def _parse_gemini_tool_response(resp, provider_name):
    parts = (resp.candidates[0].content.parts if resp.candidates and resp.candidates[0].content else None) or []
    tool_calls, text_chunks = [], []
    for i, part in enumerate(parts):
        if part.function_call is not None:
            fc = part.function_call
            tool_calls.append({
                # Gemini's FunctionCall.id is usually None for a single call;
                # synthesize a stable per-response id so downstream code (and
                # the "tool" message that answers it) always has one to key
                # on, matching OpenAI's shape where every call gets a real id.
                "id": fc.id or f"{provider_name}-{i}",
                "name": fc.name,
                "args": dict(fc.args) if fc.args else {},
                # Must be replayed verbatim on this call's Part if the
                # conversation continues — see _gemini_contents. None for
                # any other provider; harmless there, never read.
                "_gemini_thought_signature": part.thought_signature,
            })
        elif part.text and not part.thought:
            # part.thought=True marks an internal reasoning fragment, not
            # the reply — thinking_budget=0 usually suppresses these, but a
            # short thought part ("Thought"-style scratch text) was observed
            # slipping through anyway on at least one live call, prefixed
            # onto the real answer. Never show it regardless of budget.
            text_chunks.append(part.text)
    return {"text": "".join(text_chunks) or None, "tool_calls": tool_calls}


def _openai_messages(system_instruction, messages):
    out = [{"role": "system", "content": system_instruction}]
    for m in messages:
        role = m["role"]
        if role == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        elif role == "assistant" and m.get("tool_calls"):
            out.append({
                "role": "assistant",
                "content": m.get("content"),
                "tool_calls": [
                    {"id": tc["id"], "type": "function",
                     "function": {"name": tc["name"], "arguments": json.dumps(tc["args"])}}
                    for tc in m["tool_calls"]
                ],
            })
        else:
            out.append({"role": role, "content": m.get("content") or ""})
    return out


def _openai_tools(tools):
    if not tools:
        return None
    return [
        {"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["parameters"],
        }}
        for t in tools
    ]


def _parse_openai_tool_response(message):
    tool_calls = [
        {"id": tc.id, "name": tc.function.name, "args": json.loads(tc.function.arguments or "{}")}
        for tc in (message.tool_calls or [])
    ]
    return {"text": message.content, "tool_calls": tool_calls}


def tool_chat(providers, system_instruction, messages, tools):
    """Multi-turn, native tool-calling completion tried across the provider
    chain — the primitive the staff agent's tool loop runs on (agent.py).
    Unlike one_shot_json/FallbackChatSession, this never validates or parses
    JSON out of free text: tool calls come back as structured
    name+args from the provider's own function-calling machinery.

    `messages` is provider-agnostic: {"role": "user", "content": str} |
    {"role": "assistant", "content": str|None, "tool_calls": [{"id","name","args"}]} |
    {"role": "tool", "tool_call_id": str, "name": str, "content": str}.
    `tools` is a list of {"name", "description", "parameters": <JSON Schema>}.

    Returns {"provider": name, "text": str|None, "tool_calls": [...]} from
    the first provider that answers; raises RuntimeError with every
    provider's error if none do — same fail-loud contract as one_shot_json,
    since a silent empty result here would look like "the agent chose to say
    nothing" rather than "every provider is down"."""
    providers = providers + _l2_extra_providers({_provider_of(p[0]) for p in providers})
    errors = []
    for provider, model, retries in _l2_plan_now():
        keys = [p for p in providers if _provider_of(p[0]) == provider]
        if not keys:
            continue
        for attempt in range(1 + retries):
            if attempt:
                time.sleep(_RETRY_PAUSE_SECONDS)
            result, failure = _tool_chat_keys(keys, model, system_instruction, messages, tools, errors)
            if result is not None:
                return result
            if failure != 503:
                break
        if failure in (503, "unavailable"):
            _cool_model(provider, model)
    raise RuntimeError("All LLM providers failed. " + " | ".join(errors))


def _tool_chat_keys(keys, model, system_instruction, messages, tools, errors):
    """One pass over one provider's keys on one model, same (result, failure)
    contract as FallbackChatSession._try_keys."""
    for name, spec, client in _live_first(keys):
        try:
            if spec["kind"] == "openai":
                resp = client.chat.completions.create(
                    model=model,
                    messages=_openai_messages(system_instruction, messages),
                    tools=_openai_tools(tools),
                    # Same OpenRouter credit-reservation cap as L2's call.
                    max_tokens=2048,
                    timeout=30,
                )
                parsed = _parse_openai_tool_response(resp.choices[0].message)
            else:
                resp = client.models.generate_content(
                    model=model,
                    contents=_gemini_contents(messages),
                    config=genai_types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        http_options=genai_types.HttpOptions(timeout=30000),
                        tools=_gemini_tools(tools),
                        # Same truncation risk one_shot_json keeps thinking
                        # down for (see that function's comment) — a tool-call
                        # response is short and structured either way, so
                        # there's no reasoning payoff worth the output-budget
                        # risk here either. 2026-08-25: was thinking_budget=0,
                        # rejected with a 400 by gemini-3.6-flash.
                        thinking_config=genai_types.ThinkingConfig(thinking_level=_thinking_level(model)),
                    ),
                )
                parsed = _parse_gemini_tool_response(resp, name)
            logger.info(f"L3 provider answered: {name} ({model})")
            return {"provider": name, **parsed}, None
        except Exception as e:
            errors.append(_err(name, model, e))
            if not _try_next_provider_after(name, e):
                return None, 503 if _status_code(e) == 503 else "unavailable"
    return None, None


class FallbackChatSession:
    """Same .send_message(text) -> response.text interface bot_core's callers
    already use, but tries each configured provider in order per turn."""

    def __init__(self, providers, system_instruction, response_schema, parse_reply):
        self._providers = providers + _l2_extra_providers({_provider_of(p[0]) for p in providers})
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
        for provider, model, retries in _l2_plan_now():
            keys = [p for p in self._providers if _provider_of(p[0]) == provider]
            if not keys:
                continue
            for attempt in range(1 + retries):
                if attempt:
                    time.sleep(_RETRY_PAUSE_SECONDS)
                raw, failure = self._try_keys(keys, model, errors)
                if raw is not None:
                    return SimpleNamespace(text=raw)
                if failure != 503:
                    break
            if failure in (503, "unavailable"):
                _cool_model(provider, model)

        # Drop the failed user turn, so resending the question doesn't leave it
        # in the history twice (and turn_count() stays a whole number of turns).
        self._messages.pop()
        logger.error(f"L2: all providers failed — {' | '.join(errors)}")
        raise RuntimeError("All LLM providers failed. " + " | ".join(errors))

    def _try_keys(self, keys, model, errors):
        """One pass over one provider's keys on one model. Returns (raw, None) on
        success, or (None, failure): 503 when the model is busy (worth a
        retry), "unavailable" for any other 5xx or a timeout (not worth a
        retry, but the model should cool off), or None when the keys failed
        for their own reasons (quota, malformed reply)."""
        # 2026-08-24: logged to confirm/rule out a suspected hidden latency
        # multiplier — a thinking-truncated malformed reply counts as "this
        # provider failed" below and falls through to the next key, so one
        # truncation could mean up to len(self._providers) sequential
        # full-latency calls before a turn resolves. grep "L2 provider" on
        # the backend log to see which key actually answered, and how many
        # were tried first.
        for name, spec, client in _live_first(keys):
            spec = {**spec, "model": model}
            try:
                if spec["kind"] == "openai":
                    raw = _call_openai_compatible(client, spec, self._system_instruction, self._messages)
                else:
                    raw = _call_gemini(client, spec, self._system_instruction, self._messages, self._response_schema)

                self._parse_reply(raw)  # validate before accepting; malformed JSON counts as this provider failing
                self._messages.append({"role": "assistant", "content": raw})
                if errors:
                    logger.info(f"L2 provider fallthrough before success: {' | '.join(errors)}")
                logger.info(f"L2 provider answered: {name} ({spec['model']})")
                return raw, None
            except Exception as e:
                errors.append(_err(name, spec['model'], e))
                if not _try_next_provider_after(name, e):
                    return None, 503 if _status_code(e) == 503 else "unavailable"
        return None, None
