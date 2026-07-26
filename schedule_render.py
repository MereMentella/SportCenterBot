"""Renders data/schedule.json — weekly defaults + only the days that differ —
into a knowledge_base/לוח_זמנים_*.txt file in the exact grammar rule_bot.py and
bot_core.py already parse (see knowledge_base/לוח_זמנים_יולי_2026.txt for the
hand-authored precedent this mirrors). Filenames keep the לוח_זמנים prefix so
rule_bot.build_index() keeps excluding them from L1 (see rule_bot.py:222) —
schedules are date-specific and L2-only.
"""

import datetime
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEDULE_JSON = os.path.join(BASE_DIR, "data", "schedule.json")
KB_FOLDER = os.path.join(BASE_DIR, "knowledge_base")

# Matches bot_core._HEBREW_WEEKDAYS exactly (Python weekday(): Mon=0..Sun=6).
HEBREW_WEEKDAYS = {6: "ראשון", 0: "שני", 1: "שלישי", 2: "רביעי", 3: "חמישי", 4: "שישי", 5: "שבת"}
HEBREW_MONTHS = [
    "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
    "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
]


def load_schedule(path=SCHEDULE_JSON):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def save_schedule(schedule, path=SCHEDULE_JSON):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(schedule, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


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
    return {
        "hebrew_month": HEBREW_MONTHS[month - 1],
        "year": year,
        "start_date": first.isoformat(),
        "end_date": last.isoformat(),
        "weekly_defaults": weekly_defaults,
        "exceptions": {},
    }


def _day_line(date, weekly_defaults, exceptions):
    weekday = date.weekday()
    label = HEBREW_WEEKDAYS[weekday]
    day_str = f"{date.day}.{date.month}"
    exc = exceptions.get(date.isoformat(), {})

    if exc.get("closed"):
        note = exc.get("note", "המרכז סגור")
        return f"* יום {label} {day_str}: {note}."

    default = weekly_defaults.get(str(weekday), {})
    pool = exc.get("pool", default.get("pool", ""))
    gym = exc.get("gym", default.get("gym", ""))
    parts = []
    if pool:
        parts.append(f"בריכה {pool}")
    if gym:
        parts.append(f"חדר כושר {gym}")
    line = f"* יום {label} {day_str}: " + ". ".join(parts) + "."
    if exc.get("note"):
        line += f" {exc['note']}"
    return line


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

    day = start
    while day <= end:
        week_start = day
        week_days = []
        for _ in range(7):
            if day > end:
                break
            week_days.append(day)
            day += datetime.timedelta(days=1)
        week_end = week_days[-1]
        lines.append("")
        lines.append(f"שבוע {week_start.day}.{week_start.month}-{week_end.day}.{week_end.month}")
        for d in week_days:
            lines.append(_day_line(d, weekly_defaults, exceptions))

    return "\r\n".join(lines)


def filename_for(schedule):
    return f"לוח_זמנים_{schedule['hebrew_month']}_{schedule['year']}.txt"


def render_to_kb(schedule=None, folder=KB_FOLDER):
    schedule = schedule or load_schedule()
    path = os.path.join(folder, filename_for(schedule))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("﻿" + render_schedule_text(schedule))
    return path
