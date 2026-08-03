"""Renders data/schedule.json — weekly defaults + only the days that differ —
into a knowledge_base/לוח_זמנים_*.txt file in the exact grammar rule_bot.py and
bot_core.py already parse (see knowledge_base/לוח_זמנים_יולי_2026.txt for the
hand-authored precedent this mirrors). Filenames keep the לוח_זמנים prefix so
rule_bot.build_index() keeps excluding them from L1 (see rule_bot.py:222) —
schedules are date-specific and L2-only.

v2 model: each day (weekly default or exception) can additionally carry
`events` (אירועים — swim training, water aerobics, camps), `separate`
(רחצה נפרדת — gendered separate-bathing windows) and `announcements`
(whole-day notes) as lists of {"label", "time"?} entries. A key absent from
an exception inherits the weekday default; a key present — including an
empty list — replaces it outright, which is how "אין רחצה נפרדת" (an
explicit negative, not just "nothing to say") is expressed. The rendered
prose here is mechanical and simplified relative to the hand-authored
original (no "לקהל"/"בערב" qualifiers, no folding pool hours into the
separate-bathing sentence on fridays) — it preserves the same facts for the
model to read, it does not attempt to reproduce the original's exact prose.
"""

import datetime
import json
import os
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEDULE_JSON = os.path.join(BASE_DIR, "data", "schedule.json")
KB_FOLDER = os.path.join(BASE_DIR, "knowledge_base")

# Matches bot_core._HEBREW_WEEKDAYS exactly (Python weekday(): Mon=0..Sun=6).
HEBREW_WEEKDAYS = {6: "ראשון", 0: "שני", 1: "שלישי", 2: "רביעי", 3: "חמישי", 4: "שישי", 5: "שבת"}
HEBREW_MONTHS = [
    "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
    "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
]

# The three v2 list categories, in the order they render.
LIST_KEYS = ("announcements", "separate", "events")
_TIME_RE = re.compile(r"^\d{1,2}:\d{2}-\d{1,2}:\d{2}$")


def load_schedule(path=SCHEDULE_JSON):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return normalize_schedule(json.load(handle))


def save_schedule(schedule, path=SCHEDULE_JSON):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(schedule, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def normalize_schedule(schedule):
    """Pure migration to the v2 shape — safe to call on old or new data.
    Fills the three list keys (as None = "not set here, inherit") on every
    weekly default and exception, and folds a legacy free-text `note` into
    `separate` (if it matches the old "רחצה נפרדת - ..." convention) or
    `announcements` (anything else). Never touches disk."""
    if schedule is None:
        return None
    schedule = dict(schedule)
    schedule.setdefault("version", 2)

    def _fill_list_keys(entry):
        entry = dict(entry)
        for key in LIST_KEYS:
            entry.setdefault(key, None)
        return entry

    def _migrate_exception(entry):
        entry = _fill_list_keys(entry)
        note = entry.pop("note", None)
        if not note:
            return entry
        m = re.match(r"^רחצה נפרדת\s*-\s*(.+)$", note)
        if m and entry.get("separate") is None:
            parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
            separate = []
            for part in parts:
                tm = re.match(r"^(.+?)\s+(\d{1,2}:\d{2}-\d{1,2}:\d{2})$", part)
                if tm:
                    separate.append({"label": tm.group(1).strip(), "time": tm.group(2)})
                else:
                    separate.append({"label": part})
            entry["separate"] = separate
        elif entry.get("announcements") is None:
            entry["announcements"] = [{"label": note}]
        return entry

    schedule["weekly_defaults"] = {
        k: _fill_list_keys(v) for k, v in schedule.get("weekly_defaults", {}).items()
    }
    schedule["exceptions"] = {
        k: _migrate_exception(v) for k, v in schedule.get("exceptions", {}).items()
    }
    return schedule


def default_schedule_for_month(year, month, weekly_defaults=None):
    """Pre-fills a month from the given (or a sane fallback) weekly default
    hours — the starting point staff then only need to edit exceptions on."""
    first = datetime.date(year, month, 1)
    next_month = datetime.date(year + (month == 12), (month % 12) + 1, 1)
    last = next_month - datetime.timedelta(days=1)
    weekly_defaults = weekly_defaults or {
        "6": {"pool": "06:00-22:00", "gym": "06:00-22:00"},
        "0": {"pool": "06:00-22:00", "gym": "06:00-22:00"},
        "1": {"pool": "06:00-22:00", "gym": "06:00-22:00"},
        "2": {"pool": "06:00-22:00", "gym": "06:00-22:00"},
        "3": {"pool": "06:00-22:00", "gym": "06:00-22:00"},
        "4": {"pool": "06:00-17:00", "gym": "06:00-18:00"},
        "5": {"pool": "08:00-17:00", "gym": "08:00-22:00"},
    }
    return normalize_schedule({
        "hebrew_month": HEBREW_MONTHS[month - 1],
        "year": year,
        "start_date": first.isoformat(),
        "end_date": last.isoformat(),
        "weekly_defaults": weekly_defaults,
        "exceptions": {},
    })


def _join_label_time(entry):
    return f'{entry["label"]} {entry["time"]}' if entry.get("time") else entry["label"]


def _join_entries(entries):
    """Groups consecutive same-label entries (e.g. two separate אירובי מים
    time slots) into one 'label t1 ו-t2' clause, matching how the
    hand-authored original joins repeated same-day sessions; a run of
    differently-labeled entries stays one clause each."""
    clauses = []
    i = 0
    while i < len(entries):
        label = entries[i]["label"]
        times = [entries[i]["time"]] if entries[i].get("time") else []
        j = i + 1
        while j < len(entries) and entries[j]["label"] == label:
            if entries[j].get("time"):
                times.append(entries[j]["time"])
            j += 1
        clauses.append(f'{label} ' + " ו-".join(times) if times else label)
        i = j
    return clauses


def _resolve_day(date, weekly_defaults, exceptions):
    """Merges a day's weekly default with any exception override. For the
    three list categories: a key absent from the exception inherits the
    weekday default; a key present (including `[]`) replaces it outright —
    `..._explicit` flags which happened, since "[] because nothing was set"
    and "[] because it was explicitly cleared" render differently (the
    latter is how "אין רחצה נפרדת" is expressed)."""
    weekday = date.weekday()
    default = weekly_defaults.get(str(weekday), {})
    exc = exceptions.get(date.isoformat(), {})

    if exc.get("closed"):
        return {"closed": True, "announcements": exc.get("announcements") or []}

    resolved = {
        "closed": False,
        "pool": exc.get("pool", default.get("pool", "")),
        "gym": exc.get("gym", default.get("gym", "")),
    }
    for key in LIST_KEYS:
        if exc.get(key) is not None:
            resolved[key] = exc[key]
            resolved[f"{key}_explicit"] = True
        else:
            resolved[key] = default.get(key) or []
            resolved[f"{key}_explicit"] = False
    return resolved


def _day_line(date, weekly_defaults, exceptions):
    weekday = date.weekday()
    label = HEBREW_WEEKDAYS[weekday]
    day_str = f"{date.day}.{date.month}"
    prefix = f"* יום {label} {day_str}:"
    resolved = _resolve_day(date, weekly_defaults, exceptions)

    if resolved["closed"]:
        if resolved["announcements"]:
            body = "; ".join(_join_entries(resolved["announcements"]))
        else:
            body = "המרכז סגור"
        return f"{prefix} {body}."

    clauses = []
    if resolved["announcements"]:
        clauses.append("; ".join(_join_entries(resolved["announcements"])))
    if resolved["pool"]:
        clauses.append(f'בריכה {resolved["pool"]}')
    if resolved["gym"]:
        clauses.append(f'חדר כושר {resolved["gym"]}')
    if resolved["separate"]:
        clauses.append("רחצה נפרדת - " + ", ".join(_join_entries(resolved["separate"])))
    elif resolved["separate_explicit"]:
        clauses.append("אין רחצה נפרדת")
    if resolved["events"]:
        clauses.append("; ".join(_join_entries(resolved["events"])))

    return f"{prefix} " + ". ".join(clauses) + "."


def render_schedule_text(schedule):
    start = datetime.date.fromisoformat(schedule["start_date"])
    end = datetime.date.fromisoformat(schedule["end_date"])
    weekly_defaults = schedule["weekly_defaults"]
    exceptions = schedule.get("exceptions", {})

    lines = [f"לוח זמנים חודשי - בריכה {schedule['hebrew_month']} {schedule['year']} 🗓️", "כללי"]
    lines.append(
        f"* זהו לוח הזמנים החודשי המעודכן. הוא גובר על שעות הפעילות הרגילות "
        f"לכל התקופה שהוא מכסה: {start.day}.{start.month}.{start.year} עד {end.day}.{end.month}.{end.year}."
    )

    # Sunday-aligned week blocks, clipped to [start, end] at both ends.
    # weekday(): Mon=0..Sun=6, so days-since-the-preceding-Sunday = (weekday+1)%7.
    aligned_start = start - datetime.timedelta(days=(start.weekday() + 1) % 7)
    block_start = aligned_start
    while block_start <= end:
        week_days = [
            d for d in (block_start + datetime.timedelta(days=i) for i in range(7))
            if start <= d <= end
        ]
        block_start += datetime.timedelta(days=7)
        if not week_days:
            continue
        lines.append("")
        lines.append(f"שבוע {week_days[0].day}.{week_days[0].month}-{week_days[-1].day}.{week_days[-1].month}")
        for d in week_days:
            lines.append(_day_line(d, weekly_defaults, exceptions))

    return "\r\n".join(lines)


def filename_for(schedule):
    return f"לוח_זמנים_{schedule['hebrew_month']}_{schedule['year']}.txt"


def render_to_kb(schedule=None, folder=KB_FOLDER):
    """Publishes the schedule and enforces that exactly one לוח_זמנים_* file
    is ever live — a second one (e.g. a stale month Drive resurrects, since
    drive_sync.sync_all() never deletes) overflows the model's token budget
    and breaks /ask. See bot_core.load_knowledge_base_folder() for the
    read-side half of this guard."""
    schedule = schedule or load_schedule()
    target_name = filename_for(schedule)
    if os.path.isdir(folder):
        for existing in os.listdir(folder):
            if existing.startswith("לוח_זמנים") and existing != target_name:
                os.remove(os.path.join(folder, existing))
    path = os.path.join(folder, target_name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("﻿" + render_schedule_text(schedule))
    return path
