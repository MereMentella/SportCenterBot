"""
roster_render.py

Load/save/normalize for data/roster.json — the weekly staff shift roster
(משמרות קבלה). Mirrors schedule_render.py's structure and conventions
(same weekday-key convention, same load/save/normalize/render/filename_for
shape) but this is a *separate* document: schedule.json is facility opening
hours (pool/gym) that feeds the member-facing bot's knowledge base; roster.json
is internal staff scheduling and never touches the bot's knowledge base or
build_model() — every roster write is needs_rebuild=False everywhere it's
referenced (app.py, agent_actions.py).

Weekday keys (coverage, and schedule_render's own convention): Python
date.weekday() — Mon=0..Sun=6 — as string keys. Matches
bot_core._HEBREW_WEEKDAYS / schedule_render.HEBREW_WEEKDAYS exactly.

A week is keyed by the ISO date of the Sunday that starts it (Sunday-aligned,
same as schedule_render.render_schedule_text's week grouping and
scheduleUtils.weekBlocksUTC on the frontend).

Cell model — a cell is one of:
  {"slot": "<shift_slots id>"}   resolves to that slot's label/time
  {"custom": "<free text>"}      a one-off time ("15:00-20:30") or a role
                                  label ("מזנון") exactly as it would appear
                                  on the printed sheet
  None / absent                   no assignment that day
The model (AI parse + solver) never invents an assignment shape outside
this — see roster_solver.py's own docstring for why.
"""

import datetime
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROSTER_JSON = os.path.join(BASE_DIR, "data", "roster.json")

# Matches schedule_render.HEBREW_WEEKDAYS / bot_core._HEBREW_WEEKDAYS exactly.
HEBREW_WEEKDAYS = {6: "ראשון", 0: "שני", 1: "שלישי", 2: "רביעי", 3: "חמישי", 4: "שישי", 5: "שבת"}

_EMPTY_WEEK = {"status": "draft", "weekly_notes": {}, "assignments": {}, "solver_notes": []}


def load_roster(path=ROSTER_JSON):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return normalize_roster(json.load(handle))


def save_roster(roster, path=ROSTER_JSON):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(roster, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def normalize_roster(roster):
    """Pure migration/defensive-fill — safe to call on old, new, or
    hand-edited data. Never touches disk."""
    if roster is None:
        return None
    roster = dict(roster)
    roster.setdefault("version", 1)
    # Roster-wide, not tied to any one worker — distinct from a worker's own
    # general_notes below. A list of individual rules (add/edit/delete one
    # at a time, mirroring KB items), not one free-text blob — a lone
    # leftover string is wrapped rather than dropped, defensive against any
    # hand-edited or pre-list-shape data.
    gi = roster.get("general_instructions")
    if isinstance(gi, str):
        roster["general_instructions"] = [gi] if gi.strip() else []
    elif isinstance(gi, list):
        roster["general_instructions"] = [str(r) for r in gi if str(r).strip()]
    else:
        roster["general_instructions"] = []

    workers = []
    for w in roster.get("workers", []):
        w = dict(w)
        w.setdefault("active", True)
        w.setdefault("general_notes", "")
        workers.append(w)
    roster["workers"] = workers

    slots = []
    for s in roster.get("shift_slots", []):
        slots.append(dict(s))
    roster["shift_slots"] = slots

    coverage = {}
    for weekday, entries in roster.get("coverage", {}).items():
        coverage[str(weekday)] = [dict(e) for e in entries]
    roster["coverage"] = coverage

    weeks = {}
    for sunday_iso, week in roster.get("weeks", {}).items():
        weeks[sunday_iso] = _normalize_week(week)
    roster["weeks"] = weeks

    return roster


def _normalize_week(week):
    week = dict(_EMPTY_WEEK, **(week or {}))
    week["weekly_notes"] = dict(week.get("weekly_notes") or {})
    week["assignments"] = {
        worker_id: dict(days or {}) for worker_id, days in (week.get("assignments") or {}).items()
    }
    week["solver_notes"] = list(week.get("solver_notes") or [])
    return week


def empty_week():
    return _normalize_week(None)


def get_week(roster, sunday_iso):
    """Read-only lookup — returns a normalized empty week if none exists yet
    for that Sunday, without mutating or persisting `roster`."""
    return _normalize_week(roster.get("weeks", {}).get(sunday_iso))


def set_week(roster, sunday_iso, week):
    roster = dict(roster)
    weeks = dict(roster.get("weeks", {}))
    weeks[sunday_iso] = _normalize_week(week)
    roster["weeks"] = weeks
    return roster


def sunday_of(date):
    """The ISO date of the Sunday that starts `date`'s week. Same formula as
    schedule_render.render_schedule_text's aligned_start: weekday() is
    Mon=0..Sun=6, so days-since-the-preceding-Sunday = (weekday()+1) % 7."""
    return date - datetime.timedelta(days=(date.weekday() + 1) % 7)


def week_dates(sunday_iso):
    """The 7 dates (Sun..Sat) for the week starting at sunday_iso."""
    start = datetime.date.fromisoformat(sunday_iso)
    return [start + datetime.timedelta(days=i) for i in range(7)]


def workers_by_id(roster):
    return {w["id"]: w for w in roster["workers"]}


def slots_by_id(roster):
    return {s["id"]: s for s in roster["shift_slots"]}


def resolve_cell_text(cell, slots_by_id_map):
    """The display string for one assignment cell — a slot resolves to its
    time range, a custom cell is shown exactly as typed (a one-off time or a
    role label like מזנון). Empty/missing cell -> ''."""
    if not cell:
        return ""
    if cell.get("slot"):
        slot = slots_by_id_map.get(cell["slot"])
        return slot["time"] if slot else cell["slot"]
    if cell.get("custom") is not None:
        return cell["custom"]
    return ""


def render_week_text(roster, sunday_iso):
    """Plain Hebrew text rendering of one week's roster — one line per
    worker, in the same "שם: יום תא/ריך משמרת, ..." shape used for the
    export endpoint and as the human-readable form fed to roster_parse.py's
    prompts. Workers with no assignments that week are omitted."""
    dates = week_dates(sunday_iso)
    slots_map = slots_by_id(roster)
    week = get_week(roster, sunday_iso)

    lines = [f"משמרות קבלה — שבוע {dates[0].day}.{dates[0].month}-{dates[-1].day}.{dates[-1].month}.{dates[-1].year}"]
    for worker in roster["workers"]:
        assignments = week["assignments"].get(worker["id"], {})
        if not assignments:
            continue
        parts = []
        for d in dates:
            iso = d.isoformat()
            cell = assignments.get(iso)
            if not cell:
                continue
            text = resolve_cell_text(cell, slots_map)
            parts.append(f"{HEBREW_WEEKDAYS[d.weekday()]} {text}")
        if parts:
            lines.append(f"{worker['name']}: " + ", ".join(parts))
    return "\r\n".join(lines)


def filename_for(sunday_iso):
    dates = week_dates(sunday_iso)
    return f"משמרות_קבלה_{dates[0].day}.{dates[0].month}-{dates[-1].day}.{dates[-1].month}.{dates[-1].year}.txt"
