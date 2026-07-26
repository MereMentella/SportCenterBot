"""
agent.py

The staff "AI agent panel" backend: turns a free-text staff request into a
structured, reviewable proposal (never applied directly), which the frontend
shows as before/after for an explicit approve before anything is written.

Reuses bot_core.judge_json — the same one-shot JSON call already used by the
QA judge in run_tests.py — so this needs no new provider wiring.

Two target types for the demo: a special-instructions notice ("the tennis
courts are closed for renovations"), and a KB price change matched against
the *actual current* price items (never a free-form path the model invents),
so a hallucinated target simply can't apply.
"""

import json

import bot_core
import kb_render
import notices_render

PROPOSE_PROMPT = """You are an assistant helping reception staff at an Israeli sports center manage their internal system through natural language. A staff member typed the following request in Hebrew:

"{staff_message}"

Decide what kind of change this is, and respond with ONLY a JSON object (no markdown, no explanation outside the JSON) in exactly one of these three shapes:

1. If it's a special/temporary notice or override to post (e.g. a facility closed, an emergency instruction, a temporary policy change):
{{"target": "notice", "text": "<the notice text in Hebrew, written as a complete clear sentence for staff and the bot>", "priority": "high" or "normal", "before": "<one short line: what's currently posted, or 'אין הודעה פעילה כרגע'>", "after": "<one short line: what will be posted>"}}

2. If it's a request to change a specific price that matches one of these EXISTING price items (you must match to one of these exactly by index, never invent a new one):
{items_json}
Respond: {{"target": "kb_price", "item_index": <int index from the list above>, "new_price": "<new price as digits only, e.g. '200'>", "new_discounted": "<new discounted price as digits only, or null to leave unchanged>", "before": "<current label and price>", "after": "<label and new price>"}}

3. If the request doesn't clearly match either (too vague, asks for something else entirely, or you can't confidently match a price item):
{{"target": "unsupported", "reason": "<short explanation in Hebrew of why, or what's needed to clarify>"}}

Only ever return one JSON object, nothing else."""


def _flatten_price_items():
    """Every price item across the whole KB, in a stable order, so the model
    can pick one by index instead of describing a path it might get wrong."""
    kb = kb_render.load_kb()
    items = []
    for t_idx, topic in enumerate(kb["topics"]):
        for s_idx, section in enumerate(topic["sections"]):
            for i_idx, item in enumerate(section["items"]):
                if item.get("type") == "price":
                    items.append({
                        "index": len(items),
                        "topic": topic["title"],
                        "section": " ".join(section.get("headers", [])) or "כללי",
                        "label": item["label"],
                        "price": item["price"],
                        "discounted": item.get("discounted"),
                        "_topic_idx": t_idx,
                        "_section_idx": s_idx,
                        "_item_idx": i_idx,
                    })
    return items


def propose(staff_message):
    price_items = _flatten_price_items()
    public_items = [
        {k: v for k, v in item.items() if not k.startswith("_")}
        for item in price_items
    ]
    prompt = PROPOSE_PROMPT.format(
        staff_message=staff_message,
        items_json=json.dumps(public_items, ensure_ascii=False),
    )
    raw = bot_core.judge_json(prompt)
    proposal = json.loads(raw)

    if proposal.get("target") == "kb_price":
        idx = proposal.get("item_index")
        if idx is None or not (0 <= idx < len(price_items)):
            return {"target": "unsupported", "reason": "המודל בחר פריט מחיר לא תקין."}
        proposal["_match"] = price_items[idx]

    return proposal


def apply(proposal):
    """Executes an already-approved proposal (as returned by propose(), with
    the internal _match field intact for kb_price). Returns the same
    follow-up any KB/notice write needs, left to the caller (app.py) so
    model-rebuild error handling stays in one place."""
    target = proposal.get("target")

    if target == "notice":
        notices = notices_render.load_notices()
        notice = notices_render.new_notice(proposal["text"], proposal.get("priority", "normal"), True)
        notices.append(notice)
        notices_render.save_notices(notices)
        notices_render.render_special_instructions()
        return notice

    if target == "kb_price":
        match = proposal["_match"]
        kb = kb_render.load_kb()
        item = kb["topics"][match["_topic_idx"]]["sections"][match["_section_idx"]]["items"][match["_item_idx"]]
        item["price"] = proposal["new_price"]
        if proposal.get("new_discounted"):
            item["discounted"] = proposal["new_discounted"]
        kb_render.save_kb(kb)
        kb_render.render_all(kb=kb)
        return item

    raise ValueError(f"Cannot apply proposal with target={target!r}")
