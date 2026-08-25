"""
agent_sanitize.py

Backstop against an internal identifier reaching a human in the AI agent
panel — action ids (e.g. "complaint_dismiss"), read-tool names, roster
shift-slot ids ("morning"/"mid"/"evening"), color codes, and complaint
field keys/operators. Applies ONLY to text that flows toward a human — the
final chat reply, and a proposal's before/after/warnings (both the staff-
facing card and the tool-result text echoing it back to the model). NEVER
to a read-tool result: the model genuinely needs raw slot ids and indices
there to make its next tool call, and sanitizing that would break the
tool-calling contract, not protect anyone.

This is a backstop, not the fix. Every known SOURCE of a leak (agent.py's
unknown-tool-name message, roster_generate_week's coverage warnings, the
complaint color-rule preview, list_complaint_colors' rule listing) was
fixed at its origin first (2026-08-25) — see each module's comments from
that date. This module exists for whatever source hasn't been found yet;
a hit here is a bug report about that source, not a normal, expected
occurrence — see the logged warning on every replacement.

Numeric indices ("פריט אינדקס 51") are deliberately OUT OF SCOPE. No regex
can tell an internal list index apart from a legitimate price, row count,
or date, and mangling one of those would be worse than the leak it's
guarding against. That stays a system-prompt rule (agent.py's
_SYSTEM_PROMPT), which has held on its own since it was written — don't
"complete" this module later by adding a number pattern.
"""

import logging
import re

import agent_actions
import agent_tools
import roster_render

logger = logging.getLogger(__name__)

_STRIP = object()  # sentinel: remove the term entirely, not swap it for a label

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def terms_present_in(text):
    """ASCII-identifier-shaped tokens the STAFF MEMBER themselves typed in
    their own message this turn. If they ask "מה זה morning?", echoing it
    back in the reply is a direct answer to their question, not a leak —
    this is what keeps sanitize() from mangling a term the human introduced
    themselves, which is the main source of false positives (a color word,
    a slot name that also happens to be an ordinary English word)."""
    return set(_WORD_RE.findall(text or ""))


def _vocabulary():
    """Rebuilt from live registries on every call — never hand-maintained,
    the same instinct as agent_context.haystack(): a new action, read tool,
    shift slot, or color is covered automatically the moment it exists,
    with no second list to remember to extend."""
    terms = {}
    for action_id in agent_actions.ACTIONS:
        terms[action_id] = _STRIP
    for tool_name in agent_tools.READ_TOOL_SCHEMAS:
        terms[tool_name] = _STRIP
    try:
        roster = roster_render.load_roster()
        if roster:
            for s in roster.get("shift_slots", []):
                terms.setdefault(s["id"], f'משמרת {s["label"]}')
    except Exception:
        pass  # best-effort — a roster read failure must never break sanitizing
    terms.update(agent_actions._COLOR_LABELS)
    terms.update(agent_actions.COMPLAINT_FIELD_LABELS)
    terms.update(agent_actions.COLOR_OP_LABELS)
    return terms


def sanitize(text, where, allow=frozenset()):
    """Strips/replaces any vocabulary term found in `text`, skipping terms
    in `allow` (see terms_present_in). `where` is a short tag identifying
    the call site (e.g. "final_reply", "proposal_after") — logged with
    every hit so recurrence is traceable to a specific source."""
    if not text:
        return text
    active = {k: v for k, v in _vocabulary().items() if k not in allow}
    if not active:
        return text
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(k) for k in sorted(active, key=len, reverse=True)) + r")(?![A-Za-z0-9_])"
    )

    def _replace(m):
        term = m.group(0)
        repl = active[term]
        window = text[max(0, m.start() - 20): m.end() + 20]
        logger.warning(f"agent_sanitize: replaced {term!r} in {where!r} — context: ...{window}...")
        return "" if repl is _STRIP else repl

    result = pattern.sub(_replace, text)
    if result != text:
        # A STRIP can leave a dangling wrapper behind a removed term —
        # "(complaint_dismiss)" -> "()", "`morning`" -> "``" — clean the
        # common cases instead of shipping a visibly broken parenthetical.
        result = re.sub(r"\(\s*\)", "", result)
        result = re.sub(r"``", "", result)
        result = re.sub(r"[ \t]{2,}", " ", result)
        result = result.strip()
    return result


def sanitize_list(items, where, allow=frozenset()):
    return [sanitize(item, where, allow) for item in items] if items else items
