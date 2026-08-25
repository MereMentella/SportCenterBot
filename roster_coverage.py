"""
roster_coverage.py

Derives WHICH shift slots a given date actually needs, from the real
facility opening hours in data/schedule.json — instead of roster.json's
`coverage` dict being the only source of truth for that question.

Why this exists (2026-08-24): `coverage` was hand-maintained and never
touched schedule.json. Pool and gym close at different times on Friday and
Saturday (gym stays open later both days), and the static table only ever
had morning+mid on those two days — six hours of open gym on Saturday had
no shift requirement at all. Itay's instruction: fix the class of bug, not
just Saturday — no open facility hour should go unstaffed, without hand-
maintaining a second copy of the opening-hours table to do it.

Design boundary (deliberate): this module only answers "which slots, and
what's left uncovered by any slot" — it never decides HOW MANY people per
slot (that stays staffing policy, read from roster.json's `coverage` as a
per-slot count table) and never assigns anyone to anything (that's
roster_solver.py). Same "derive, don't duplicate" split the rest of this
codebase already uses (roster_parse.py extracts constraints but never
assigns; agent_actions.py computes preview()s from live data, never from
model-authored prose).

Source of truth = schedule.json's pool + gym hours (Itay's call, 2026-08-24
— it's what staff actively maintain, and the KB's own prose already tells
the member bot to prefer it over the KB's static hours text). Tennis is
excluded on purpose, not an oversight: the courts don't need on-site staff.

Failure mode is always "fall back to the static table, never worse than
today" — a missing month, a malformed hour string, or no book at all all
degrade to exactly the old behavior (roster_solver.solve_week's `book=None`
default), never to an empty or crashing result.
"""

import re

import kb_render
import schedule_render

_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")

# KB's three day-classes (בריכה.txt / חדר_כושר.txt "hours" items) map onto
# these weekday-key sets — see roster_render.py's weekday convention
# (Python date.weekday(), Mon="0"..Sun="6", matches schedule.json exactly).
_KB_LABEL_TO_WEEKDAYS = {
    "ימים א'-ה'": ["6", "0", "1", "2", "3"],  # Sun..Thu
    "יום ו'": ["4"],  # Fri
    "שבת": ["5"],  # Sat
}


def _to_minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def parse_range(text):
    """"06:00-22:00" -> (360, 1320). Tolerates unpadded hours ("8:00") since
    schedule.json's `separate`/`events` entries genuinely contain them and
    nothing enforces padding on pool/gym either. Returns None for
    empty/malformed/non-positive-length input rather than raising — a bad
    hour string must degrade this feature, never take the roster down."""
    if not text:
        return None
    m = _TIME_RE.match(text)
    if not m:
        return None
    lo = _to_minutes(f"{m.group(1)}:{m.group(2)}")
    hi = _to_minutes(f"{m.group(3)}:{m.group(4)}")
    return (lo, hi) if hi > lo else None


def _subtract_intervals(window, covered):
    """window minus the union of covered -> list of leftover (lo, hi) gaps,
    each already clipped to window. Standard sweep; covered need not be
    sorted or non-overlapping coming in."""
    lo, hi = window
    gaps = []
    cursor = lo
    for s, e in sorted(iv for iv in covered if iv[1] > iv[0]):
        s, e = max(s, lo), min(e, hi)
        if s > cursor:
            gaps.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < hi:
        gaps.append((cursor, hi))
    return gaps


def _fmt_range(lo, hi):
    return f"{lo // 60:02d}:{lo % 60:02d}-{hi // 60:02d}:{hi % 60:02d}"


def resolve_day_status(date, book):
    """Returns one of three explicit states — never an overloaded None (that
    exact ambiguity, "no context" vs "genuinely missing", is what caused
    today's roster_generate_week wiring bug elsewhere in this session, and
    it's not repeated here on purpose):
      ("closed", None)       — the facility is shut this date, zero shifts needed.
      ("no_data", None)      — no book, no month for this date, or hours don't
                                parse. Caller's job to fall back to the static table.
      ("open", (lo, hi))     — real union open-window in minutes-since-midnight,
                                pool ∪ gym (tennis excluded — staff-free by design)."""
    if book is None:
        return "no_data", None
    month_key = schedule_render.month_key_for(date)
    month = schedule_render.get_month(book, month_key)
    if month is None:
        return "no_data", None
    resolved = schedule_render._resolve_day(
        date, month["weekly_defaults"], month["exceptions"], month.get("alternation_anchor")
    )
    if resolved.get("closed"):
        return "closed", None
    intervals = [iv for iv in (parse_range(resolved.get("pool")), parse_range(resolved.get("gym"))) if iv]
    if not intervals:
        return "no_data", None
    return "open", (min(a for a, _ in intervals), max(b for _, b in intervals))


def required_coverage_for_date(roster, date, book=None):
    """Returns ([{"slot", "count"}, ...], [warning_str, ...]) for one date.

    `book=None` (the default) reproduces roster.json's `coverage` dict
    exactly, with no warnings — this is what every caller that hasn't been
    updated to pass a real schedule book gets, including every existing
    test. Only a caller that explicitly loads and passes schedule_render's
    book opts into hours-derived coverage.

    Counts are never derived from hours — they're staffing policy, taken
    from roster["coverage"][weekday][slot] when that (weekday, slot) pair
    exists there, else defaulted to 1 (matches every existing weekday's
    uniform count-1 pattern)."""
    weekday_key = str(date.weekday())
    static = roster.get("coverage", {}).get(weekday_key, [])

    status, window = resolve_day_status(date, book)
    if status == "closed":
        return [], []
    if status == "no_data":
        warnings = [f"אין נתוני שעות פתיחה זמינים ל-{date.isoformat()} — נעשה שימוש בכיסוי הקבוע."] if book is not None else []
        return static, warnings

    lo, hi = window
    static_counts = {r["slot"]: r["count"] for r in static}
    required, covered = [], []
    for slot in roster.get("shift_slots", []):
        span = parse_range(slot.get("time", ""))
        if span is None:
            continue
        s_lo, s_hi = span
        if max(lo, s_lo) < min(hi, s_hi):  # overlaps the open window at all
            required.append({"slot": slot["id"], "count": static_counts.get(slot["id"], 1)})
            covered.append(span)

    warnings = []
    gaps = _subtract_intervals(window, covered)
    if gaps:
        gap_text = ", ".join(_fmt_range(lo_g, hi_g) for lo_g, hi_g in gaps)
        warnings.append(
            f"שעות פתיחה ב-{date.isoformat()} שאף משמרת מוגדרת לא מכסה: {gap_text} — צריך להגדיר משמרת חדשה, לא רק לשבץ."
        )
    return required, warnings


def kb_hours_warnings(book):
    """Cross-check only — never changes coverage, only surfaces a finding.
    Compares the KB's structured pool/gym hours (the only two topics using
    type="hours"; tennis is free text and out of scope, see module
    docstring) against schedule.json's weekly_defaults for the *current*
    month in `book`. A KB hour outside the schedule-derived window means a
    real staffed gap could exist that this module can't see, since the KB
    isn't consulted for coverage — worth a human's attention, not silent.

    Runs once per solve_week call (the KB's hours are inherently weekly,
    not per-date) rather than once per date in the 7-day loop."""
    if book is None:
        return []
    published = sorted(book.get("published") or [])
    if not published:
        return []
    month = schedule_render.get_month(book, published[0])
    if month is None:
        return []
    weekly = month.get("weekly_defaults", {})

    try:
        kb = kb_render.load_kb()
    except Exception:
        return []  # cross-check is best-effort; never let a KB read failure block scheduling

    warnings = []
    for topic in kb.get("topics", []):
        if topic.get("file") not in ("בריכה.txt", "חדר_כושר.txt"):
            continue
        facility = "בריכה" if topic["file"] == "בריכה.txt" else "חדר כושר"
        field = "pool" if topic["file"] == "בריכה.txt" else "gym"
        for section in topic.get("sections", []):
            for item in section.get("items", []):
                if item.get("type") != "hours":
                    continue
                kb_span = parse_range(item.get("value", ""))
                weekdays = _KB_LABEL_TO_WEEKDAYS.get(item.get("label"))
                if kb_span is None or not weekdays:
                    continue
                for wd in weekdays:
                    sched_span = parse_range((weekly.get(wd) or {}).get(field, ""))
                    if sched_span is None:
                        continue
                    if kb_span[0] < sched_span[0] or kb_span[1] > sched_span[1]:
                        warnings.append(
                            f'שעות {facility} במאגר הידע ("{item["label"]}": {item["value"]}) '
                            f"חורגות מלוח הזמנים החודשי ({_fmt_range(*sched_span)}) — כדאי לבדוק אילו שעות נכונות."
                        )
                        break  # one warning per KB item is enough, not one per weekday
    return warnings
