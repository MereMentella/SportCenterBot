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

v2.1 adds week-alternation for weekly defaults only: a weekday default may
carry `separate_b`, an alternate רחצה נפרדת list used on "week B" instead of
`separate`. Which week is which is decided by `alternation_anchor` (an ISO
date of some Sunday that starts a week A) stored on the month. Both are
optional and only ever apply to weekly defaults — an exception has no
"other week" to alternate with, so exceptions never carry `separate_b`.
Real-world precedent: the club's separate-bathing schedule keeps fixed time
slots but flips which gender gets which slot every other week.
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
# v2.1: weekly-default-only fields — never meaningful on an exception, so
# kept out of LIST_KEYS (which normalize_schedule also fills on exceptions).
WEEKLY_ONLY_KEYS = ("separate_b",)
_TIME_RE = re.compile(r"^\d{1,2}:\d{2}-\d{1,2}:\d{2}$")


def _month_key(schedule):
    return schedule["start_date"][:7]


def month_key_for(date):
    return f"{date.year:04d}-{date.month:02d}"


def normalize_book(raw):
    """Migrates any on-disk shape (pre-v2 flat, v2 flat, v3-single-published,
    or v3-multi-published) to the current v3 book shape {"version": 3,
    "months": {"YYYY-MM": <flat month>}, "published": [key, ...]}.
    `published` is a LIST — every month is independently published or not,
    there is no longer a single exclusive "the" published month (2026-08-10:
    both the current and next month's hours are meant to be visible to the
    bot at once; only an unpublished month is hidden from it). A bare string
    from an earlier session's single-key shape is wrapped for compatibility.
    Pure, disk-free — safe on old, new, or hand-edited data."""
    if raw is None:
        return {"version": 3, "months": {}, "published": []}
    if "months" in raw:
        months = {k: normalize_schedule(v) for k, v in raw.get("months", {}).items()}
        published_raw = raw.get("published")
        if isinstance(published_raw, str):
            published_raw = [published_raw] if published_raw else []
        published = [k for k in (published_raw or []) if k in months]
        return {"version": 3, "months": months, "published": published}
    # Legacy flat single-month file (v1/v2) — the one month it holds becomes
    # both the sole entry and the published one, so every existing caller's
    # behavior is unchanged when there's nothing to switch between yet.
    month = normalize_schedule(raw)
    key = _month_key(month)
    return {"version": 3, "months": {key: month}, "published": [key]}


def load_book(path=SCHEDULE_JSON):
    if not os.path.exists(path):
        return {"version": 3, "months": {}, "published": []}
    with open(path, encoding="utf-8") as handle:
        return normalize_book(json.load(handle))


def save_book(book, path=SCHEDULE_JSON):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(book, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def get_month(book, key):
    return book.get("months", {}).get(key)


def set_month(book, key, month):
    book = dict(book)
    months = dict(book.get("months", {}))
    months[key] = normalize_schedule(month)
    book["months"] = months
    return book


def ensure_months(book, today=None):
    """Guarantees the calendar-current and next month both exist, copying
    weekly_defaults forward from the most recently added month (or the
    built-in fallback if there's nothing on disk yet). Returns (book,
    changed) — pure, disk-free; callers persist only when changed is True.
    Called lazily on every /api/schedule* read so a month rollover needs no
    cron: the first request after midnight on the 1st just creates it."""
    today = today or datetime.date.today()
    changed = False
    for offset in (0, 1):
        month_num = today.month - 1 + offset
        year = today.year + month_num // 12
        month = month_num % 12 + 1
        key = f"{year:04d}-{month:02d}"
        if get_month(book, key) is None:
            source_key = max(book.get("months", {}), default=None)
            source_month = book["months"][source_key] if source_key else None
            source_defaults = source_month["weekly_defaults"] if source_month else None
            source_anchor = source_month.get("alternation_anchor") if source_month else None
            book = set_month(book, key, default_schedule_for_month(
                year, month, weekly_defaults=source_defaults, alternation_anchor=source_anchor,
            ))
            changed = True
    if not book.get("published") and book.get("months"):
        book = dict(book)
        book["published"] = [sorted(book["months"])[0]]
        changed = True
    return book, changed


def publish_month(month_key, path=SCHEDULE_JSON):
    """Publishes one month to the bot's knowledge base — writes/overwrites
    that month's own KB file and marks it published, without touching any
    sibling month's file. Publishing month A only ever exchanges A's own
    content for A's newer content; a B that's already published stays
    published and untouched, which is the whole point of moving away from a
    single exclusive "the" published month (2026-08-10 decision — both the
    current and next month's hours should be visible to the bot whenever
    each has been deliberately published). Only files that don't belong to
    any currently-known month get cleaned up here (a stray Drive-resurrected
    old file, still real risk — drive_sync.sync_all() never deletes).
    Shared by the dashboard's Publish button and the AI agent's
    schedule_publish action so the two paths can never drift apart."""
    book = load_book(path)
    schedule = get_month(book, month_key)
    if schedule is None:
        raise ValueError("No schedule for that month.")
    keep_filenames = {filename_for(m) for m in book.get("months", {}).values()}
    result_path = render_to_kb(schedule, keep_filenames=keep_filenames)
    book = dict(book)
    published = list(book.get("published") or [])
    if month_key not in published:
        published.append(month_key)
    book["published"] = published
    save_book(book, path)
    return result_path


def load_schedule(month_key=None, path=SCHEDULE_JSON):
    """Flat single-month read — unchanged shape/contract for every existing
    caller. No month_key given -> the earliest published month, for callers
    that just want *a* schedule and don't care which (arbitrary but
    deterministic; most such callers now pass an explicit month_key)."""
    book = load_book(path)
    if month_key:
        return get_month(book, month_key)
    published = sorted(book.get("published") or [])
    if not published:
        return None
    return get_month(book, published[0])


def save_schedule(schedule, path=SCHEDULE_JSON):
    """Flat single-month write — the schedule's own start_date says which
    month slot it belongs to, so callers don't need to pass a key."""
    key = _month_key(schedule)
    book = load_book(path)
    book = set_month(book, key, schedule)
    save_book(book, path)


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

    def _fill_weekly_default_keys(entry):
        entry = _fill_list_keys(entry)
        for key in WEEKLY_ONLY_KEYS:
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
        k: _fill_weekly_default_keys(v) for k, v in schedule.get("weekly_defaults", {}).items()
    }
    schedule.setdefault("alternation_anchor", None)
    schedule["exceptions"] = {
        k: _migrate_exception(v) for k, v in schedule.get("exceptions", {}).items()
    }
    return schedule


def default_schedule_for_month(year, month, weekly_defaults=None, alternation_anchor=None):
    """Pre-fills a month from the given (or a sane fallback) weekly default
    hours — the starting point staff then only need to edit exceptions on.
    `alternation_anchor` carries the רחצה נפרדת week-A/B anchor forward too,
    so parity stays continuous across a month rollover (see ensure_months)."""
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
        "alternation_anchor": alternation_anchor,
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


def week_parity(date, anchor_iso):
    """0 = "week A", 1 = "week B" — which side of the two-week רחצה נפרדת
    alternation `date` falls on, relative to `anchor_iso` (an ISO date of
    some Sunday defined to be week A). Compares Sunday-of-week to
    Sunday-of-week so any weekday in the same calendar week gets the same
    parity. `//` and `%` on Python ints are floor-based, so this is correct
    for dates before the anchor too — never returns a negative parity."""
    if not anchor_iso:
        return 0
    sunday = date - datetime.timedelta(days=(date.weekday() + 1) % 7)
    anchor = datetime.date.fromisoformat(anchor_iso)
    anchor_sunday = anchor - datetime.timedelta(days=(anchor.weekday() + 1) % 7)
    weeks = (sunday - anchor_sunday).days // 7
    return weeks % 2


_GENDER_MIRROR = {"גברים": "נשים", "נשים": "גברים"}


def _mirror_gender_entries(entries):
    """Swaps גברים/נשים in each entry's label, keeping times and any
    non-gender label untouched — the "week B is just week A with the
    genders swapped" rule staff described, computed rather than requiring
    a second hand-typed copy."""
    return [{**e, "label": _GENDER_MIRROR.get(e["label"], e["label"])} for e in entries]


def effective_weekday_default(weekly_defaults, date, anchor_iso=None):
    """The weekday's default dict, with `separate` resolved for whichever of
    the two alternating weeks `date` falls on (2026-08-16: alternation is
    now the automatic default, not opt-in).

    `separate` (week A) and `separate_b` (week B) are two independently
    stored slots — either can be null, meaning "not explicitly set, derive
    it from the other one." Whichever slot the current week points at wins
    outright if it's been explicitly set; only when it's still null does
    this fall back to a live gender-mirror of the OTHER slot. Once a slot
    has been explicitly saved (even to the same values a mirror would have
    produced), it's frozen — editing the other slot afterward never
    silently overwrites it. No anchor at all means no alternation:
    `separate` applies every week, exactly as before v2.1."""
    default = weekly_defaults.get(str(date.weekday()), {})
    is_b = week_parity(date, anchor_iso) == 1
    primary = default.get("separate_b") if is_b else default.get("separate")
    if primary is None:
        other = default.get("separate") if is_b else default.get("separate_b")
        primary = _mirror_gender_entries(other) if other is not None else None
    if primary is not None:
        default = {**default, "separate": primary}
    return default


def _resolve_day(date, weekly_defaults, exceptions, anchor_iso=None):
    """Merges a day's weekly default with any exception override. For the
    three list categories: a key absent from the exception inherits the
    weekday default; a key present (including `[]`) replaces it outright —
    `..._explicit` flags which happened, since "[] because nothing was set"
    and "[] because it was explicitly cleared" render differently (the
    latter is how "אין רחצה נפרדת" is expressed). `anchor_iso` (the month's
    `alternation_anchor`) picks week A vs week B for רחצה נפרדת — see
    effective_weekday_default."""
    default = effective_weekday_default(weekly_defaults, date, anchor_iso)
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


def _day_line(date, weekly_defaults, exceptions, anchor_iso=None):
    weekday = date.weekday()
    label = HEBREW_WEEKDAYS[weekday]
    day_str = f"{date.day}.{date.month}"
    prefix = f"* יום {label} {day_str}:"
    resolved = _resolve_day(date, weekly_defaults, exceptions, anchor_iso)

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
    anchor_iso = schedule.get("alternation_anchor")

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
            lines.append(_day_line(d, weekly_defaults, exceptions, anchor_iso))

    return "\r\n".join(lines)


def filename_for(schedule):
    return f"לוח_זמנים_{schedule['hebrew_month']}_{schedule['year']}.txt"


def render_to_kb(schedule=None, folder=KB_FOLDER, keep_filenames=None):
    """Writes one month's schedule text into the KB folder. Multiple months
    can legitimately coexist there now (2026-08-10: current + next both
    publishable independently) — what still isn't legitimate is a stray
    file belonging to no known month, which is exactly what a Drive
    resurrection of an old, deleted month would look like
    (drive_sync.sync_all() never deletes). `keep_filenames`, when given, is
    the full allowlist of every known month's filename (see publish_month);
    anything לוח_זמנים_*-prefixed NOT in that set gets removed. Omitted ->
    falls back to the old single-file-exclusive behavior, for any caller
    that still wants it."""
    schedule = schedule or load_schedule()
    target_name = filename_for(schedule)
    keep = keep_filenames if keep_filenames is not None else {target_name}
    if os.path.isdir(folder):
        for existing in os.listdir(folder):
            if existing.startswith("לוח_זמנים") and existing not in keep:
                os.remove(os.path.join(folder, existing))
    path = os.path.join(folder, target_name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("﻿" + render_schedule_text(schedule))
    return path
