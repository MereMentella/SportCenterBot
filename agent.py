"""
agent.py

The staff "AI agent panel" backend. Turns a free-text staff request into a
reviewable proposal (never applied directly) — the frontend renders it as an
inline before/after suggestion at the exact spot the change would land, and
only an explicit approve triggers apply().

Two-stage prompting, both against agent_actions.ACTIONS (see that module's
docstring for why the registry exists):

  Stage A — router: staff message + today's date + one line per registered
  action (id, Hebrew description, example). No context data. Picks an action
  id, or returns "unsupported" immediately — costing one LLM call, not two,
  for anything the system can't do.

  Stage B — params: staff message + today's date + ONLY the context that one
  action declares (agent_actions.Action.context) + that action's field
  schema. Returns just the parameters.

  This split matters because the Groq TPM budget is shared with the member
  chat's /ask path — a single prompt carrying every action's schema AND every
  context list at once is exactly the kind of oversized call that broke /ask
  once already (two schedule files loaded at the same time). Keeping each
  call scoped to one action keeps every call small regardless of how many
  actions the registry grows to.

The model never authors "before"/"after" — Action.preview() computes both
from live data, so a proposal can never show a fabricated current state (the
old single-prompt design did exactly that for notices). Dates and entity
matches the model reasoned about land in that computed preview too, which
doubles as the human-checkable validation layer before anything is applied.

Approved proposals are opaque ids (_PENDING), never raw targets/values —
apply() re-fetches the pending entry, hands it straight to the action's own
apply(), which re-verifies identity itself (fingerprint/still-exists) before
writing. The browser never gets to supply a target or a value directly.
"""

import datetime
import json
import time
import uuid

import agent_actions
import bot_core

_GLOSSARY = """מונחים וקיצורים נפוצים בצוות (זהה אותם כפי שהם, אל תתייחס אליהם כלא מובנים):
חד"כ / חדכ / מכון / גים = חדר כושר · שחייה / מסלולים = בריכה · פנייה / תלונה = פניות ציבור · לוח / טבלת שעות = לוח זמנים חודשי"""

_ROUTER_PROMPT = """את/ה עוזר/ת AI לצוות הקבלה במרכז ספורט בישראל. חבר/ת צוות הקליד/ה בעברית את הבקשה הבאה:

"{staff_message}"

היום: {today}

{glossary}

בחר/י את הפעולה המתאימה ביותר מתוך הרשימה הבאה (מזהה — תיאור — דוגמאות), והשב/י אך ורק ב-JSON יחיד, ללא הסבר נוסף:

{catalog}

אם אף פעולה לא מתאימה בבירור (בקשה מעורפלת, לא קשורה למערכת, או חסר מידע לזהות פעולה), השב/י:
{{"action": "unsupported", "reason": "<הסבר קצר בעברית>"}}

אחרת השב/י:
{{"action": "<אחד המזהים למעלה, בדיוק כפי שכתוב>"}}

רק אובייקט JSON אחד, שום דבר אחר."""

_PARAMS_PROMPT = """חבר/ת צוות הקליד/ה: "{staff_message}"

היום: {today}

{glossary}

זיהית שזו בקשת "{action_id}" ({action_description}). המידע האמיתי והעדכני הרלוונטי:

{context_block}

מלא/י את השדות הבאים כ-JSON יחיד, בהתבסס אך ורק על המידע האמיתי למעלה (בחר/י אינדקסים רק מהרשימה שהוצגה, לעולם אל תמציא/י אינדקס):

{fields_block}

השב/י אך ורק ב-JSON עם השדות למעלה (בדיוק באותם שמות), ללא הסבר נוסף. אם לא ניתן למלא בביטחון, השב/י:
{{"action": "unsupported", "reason": "<הסבר קצר בעברית>"}}"""

_PENDING = {}
_PENDING_TTL_SECONDS = 900
_PENDING_MAX = 50


def _today_str():
    today = datetime.date.today()
    day = bot_core._HEBREW_WEEKDAYS[today.weekday()]
    return f"יום {day}, {today.day:02d}.{today.month:02d}.{today.year}"


def _render_catalog():
    lines = []
    for a in agent_actions.ACTIONS.values():
        if a.examples:
            examples = " / ".join(f'"{ex}"' for ex in a.examples)
            lines.append(f'{a.id} — {a.description} — לדוגמה: {examples}')
        else:
            lines.append(f'{a.id} — {a.description}')
    return "\n".join(lines)


def _render_fields(fields):
    lines = []
    for name, typ, required, hint in fields:
        req = "חובה" if required else "אופציונלי"
        lines.append(f'- "{name}" ({typ}, {req}): {hint}')
    return "\n".join(lines) if lines else "(אין שדות נוספים)"


def _unsupported(reason):
    return {"action": "unsupported", "reason": reason or "לא ניתן היה לזהות את הבקשה."}


def _evict_expired():
    now = time.time()
    expired = [pid for pid, entry in _PENDING.items() if now - entry["created_at"] > _PENDING_TTL_SECONDS]
    for pid in expired:
        _PENDING.pop(pid, None)


def _store_pending(action_id, resolved):
    _evict_expired()
    if len(_PENDING) >= _PENDING_MAX:
        oldest_id = min(_PENDING, key=lambda pid: _PENDING[pid]["created_at"])
        _PENDING.pop(oldest_id, None)
    proposal_id = uuid.uuid4().hex
    _PENDING[proposal_id] = {"action_id": action_id, "resolved": resolved, "created_at": time.time()}
    return proposal_id


def list_actions():
    return agent_actions.public_catalog()


def propose(staff_message):
    """Two-stage propose: route to an action, then fill its parameters.
    Any model mistake anywhere in this pipeline (bad JSON, unknown action,
    failed validation) returns the same clean {"action":"unsupported",...}
    shape — never raises, so the caller (app.py) never has to turn a model
    slip-up into a 502."""
    today = _today_str()

    router_prompt = _ROUTER_PROMPT.format(
        staff_message=staff_message, today=today, glossary=_GLOSSARY, catalog=_render_catalog()
    )
    try:
        routed = json.loads(bot_core.judge_json(router_prompt))
    except (ValueError, TypeError):
        return _unsupported("לא הצלחתי להבין את הבקשה. נסה לנסח אותה מחדש.")

    action_id = routed.get("action")
    if action_id == "unsupported" or action_id not in agent_actions.ACTIONS:
        return _unsupported(routed.get("reason"))

    action = agent_actions.ACTIONS[action_id]
    ctx = action.build_context(staff_message)

    if action.fields:
        params_prompt = _PARAMS_PROMPT.format(
            staff_message=staff_message,
            today=today,
            glossary=_GLOSSARY,
            action_id=action.id,
            action_description=action.description,
            context_block=action.render_context(ctx),
            fields_block=_render_fields(action.fields),
        )
        try:
            params = json.loads(bot_core.judge_json(params_prompt))
        except (ValueError, TypeError):
            return _unsupported("לא הצלחתי לנסח את הפרטים לפעולה הזו. נסה שוב.")
        if params.get("action") == "unsupported":
            return _unsupported(params.get("reason"))
    else:
        params = {}

    try:
        resolved = action.validate(params, ctx)
        preview = action.preview(resolved, ctx)
    except agent_actions.AgentValidationError as e:
        return _unsupported(str(e))

    proposal_id = _store_pending(action.id, resolved)
    return {
        "proposal_id": proposal_id,
        "action": action.id,
        "label": action.label,
        "section": action.section,
        "anchor": preview.get("anchor"),
        "before": preview["before"],
        "after": preview["after"],
        "warnings": preview.get("warnings", []),
        "destructive": action.destructive,
    }


def apply(proposal_id):
    """Executes an already-approved proposal by its opaque id. Raises
    ValueError (→ 400 in app.py) for anything the staff member should be
    told in Hebrew: an expired/replayed id, or the action's own apply()
    refusing because the underlying data moved since propose()."""
    _evict_expired()
    entry = _PENDING.pop(proposal_id, None)
    if entry is None:
        raise ValueError("ההצעה פגה או כבר בוצעה. נסח את הבקשה מחדש.")

    action = agent_actions.ACTIONS[entry["action_id"]]
    result = action.apply(entry["resolved"])
    return result, action.needs_rebuild
