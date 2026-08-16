"""
complaint_colors.py

App-side row coloring for פניות ציבור — deliberately NOT written to the
Google Sheet. The direction for this feature (Itay, 08-16): the app is
replacing Drive, not decorating it, so new capability lives app-side only;
the Sheet stays exactly as the office already knows it. Same load/save
shape as notices_render.py.

Two kinds of color, resolved client-side (Complaints.jsx) against rows
already in memory — zero extra requests per row:

- manual: {month_tab: {row: color}} — one-off paints of specific rows,
  keyed by row number. shift_after_delete keeps these pointed at the right
  row when a row above them is deleted for real (sheets_write.delete_complaint_row
  shifts every row below up by one).
- rules: [{id, color, label, conditions, scope, created}] — standing rules
  the agent builds from free-text judgment (see agent_actions.py's
  complaint_color_rule) and re-applies to every complaint that matches,
  including ones created after the rule. `conditions` is a list of
  {field, op, value}, ANDed; `op` is "contains" | "equals" | "not_empty".

Resolution order (manual paint > newest matching rule > none) lives in the
frontend, since that's where the already-loaded rows are — this module is
only the source of truth on disk.
"""

import json
import os
import time
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
COLORS_JSON = os.path.join(BASE_DIR, "data", "complaint_colors.json")

# Matches the CSS tokens in frontend/src/index.css (--color-row-*). One
# source of truth for the whitelist would need this shared across the
# language boundary, which isn't worth the machinery here — keep these two
# lists in sync by hand if the palette ever changes.
COLORS = ("orange", "yellow", "green", "blue", "red", "purple", "pink", "gray")

OPS = ("contains", "equals", "not_empty")


def _validate_color(color):
    if color not in COLORS:
        raise ValueError(f"color must be one of {COLORS} (got {color!r})")


def load(path=COLORS_JSON):
    if not os.path.exists(path):
        return {"manual": {}, "rules": []}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("manual", {})
    data.setdefault("rules", [])
    return data


def save(data, path=COLORS_JSON):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def new_rule(color, label, conditions):
    """conditions: list of {"field": str, "op": one of OPS, "value": str}
    ("value" omitted/ignored for op="not_empty"). Validated shallowly here;
    the agent action layer is responsible for only ever proposing sane
    field names (see agent_actions.py's COMPLAINT_COLOR_FIELDS)."""
    _validate_color(color)
    for c in conditions:
        if c.get("op") not in OPS:
            raise ValueError(f"condition op must be one of {OPS} (got {c.get('op')!r})")
    return {
        "id": uuid.uuid4().hex[:8],
        "color": color,
        "label": label,
        "conditions": conditions,
        "created": time.strftime("%Y-%m-%d %H:%M"),
    }


def set_manual(data, month_tab, row, color):
    _validate_color(color)
    data["manual"].setdefault(month_tab, {})[str(row)] = color


def clear_manual(data, month_tab, row):
    data.get("manual", {}).get(month_tab, {}).pop(str(row), None)


def shift_after_delete(data, month_tab, deleted_row):
    """Call after sheets_write.delete_complaint_row: every row below the
    deleted one just shifted up by one in the real sheet, so any manual
    color keyed to a row number below it must move with it — otherwise the
    color drifts onto whatever complaint lands on that row number next.
    The deleted row's own color (if any) is dropped. No-op if that tab has
    no manual colors at all."""
    tab_colors = data.get("manual", {}).get(month_tab)
    if not tab_colors:
        return
    shifted = {}
    for row_str, color in tab_colors.items():
        row = int(row_str)
        if row < deleted_row:
            shifted[row_str] = color
        elif row > deleted_row:
            shifted[str(row - 1)] = color
        # row == deleted_row: dropped — that complaint no longer exists.
    data["manual"][month_tab] = shifted
