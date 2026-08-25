"""
test_roster_coverage.py

Unit tests for roster_coverage.py — the 2026-08-24 fix for the class of bug
where roster.json's static `coverage` table could silently disagree with
real facility hours (Friday/Saturday had open gym hours with no shift
requirement at all). No LLM, no network, no real data files touched —
every book/roster here is a small hand-built fixture, same style as
test_roster_solver.py and test_schedule_render.py.
"""

import datetime

import roster_coverage

SLOTS = [
    {"id": "morning", "label": "בוקר", "time": "05:45-10:00"},
    {"id": "mid", "label": "אמצע", "time": "10:00-16:00"},
    {"id": "evening", "label": "ערב", "time": "16:00-22:00"},
]


def _roster(coverage=None):
    return {"shift_slots": SLOTS, "coverage": coverage or {}}


def _book(weekly_defaults, exceptions=None, month_key="2026-09"):
    return {
        "months": {
            month_key: {
                "weekly_defaults": weekly_defaults,
                "exceptions": exceptions or {},
                "alternation_anchor": None,
            }
        },
        "published": [month_key],
    }


# ---- parse_range ----

def test_parse_range_pads_and_unpadded_hours_the_same():
    assert roster_coverage.parse_range("06:00-22:00") == (360, 1320)
    assert roster_coverage.parse_range("8:00-10:00") == (480, 600)


def test_parse_range_rejects_malformed_and_empty():
    assert roster_coverage.parse_range("") is None
    assert roster_coverage.parse_range(None) is None
    assert roster_coverage.parse_range("closed") is None
    assert roster_coverage.parse_range("10:00-10:00") is None  # zero-length


# ---- required_coverage_for_date: the actual bug ----

def test_friday_gym_only_tail_now_requires_evening():
    """The real bug: Friday pool closes 17:00, gym closes 18:00 — evening
    (16:00-22:00) overlaps the gym-only tail and must now be required, even
    though the static table only ever had morning+mid on Fridays."""
    weekly = {"4": {"pool": "06:00-17:00", "gym": "06:00-18:00"}}
    book = _book(weekly)
    roster = _roster({"4": [{"slot": "morning", "count": 1}, {"slot": "mid", "count": 1}]})
    friday = datetime.date(2026, 9, 4)

    required, warnings = roster_coverage.required_coverage_for_date(roster, friday, book)

    assert {r["slot"] for r in required} == {"morning", "mid", "evening"}
    assert warnings == []  # the union window IS fully expressible by the 3 slots


def test_saturday_five_hour_gym_only_tail_now_requires_evening():
    weekly = {"5": {"pool": "08:00-17:00", "gym": "08:00-22:00"}}
    book = _book(weekly)
    roster = _roster({"5": [{"slot": "morning", "count": 1}, {"slot": "mid", "count": 1}]})
    saturday = datetime.date(2026, 9, 5)

    required, warnings = roster_coverage.required_coverage_for_date(roster, saturday, book)

    assert {r["slot"] for r in required} == {"morning", "mid", "evening"}


def test_count_comes_from_static_table_not_invented():
    """A slot required by hours but never seen in the static coverage table
    defaults to count 1 — but if the table DOES have an entry for that
    (weekday, slot), that count is respected, not overwritten."""
    weekly = {"4": {"pool": "06:00-17:00", "gym": "06:00-18:00"}}
    book = _book(weekly)
    roster = _roster({"4": [{"slot": "evening", "count": 2}]})  # deliberately unusual count
    friday = datetime.date(2026, 9, 4)

    required, _ = roster_coverage.required_coverage_for_date(roster, friday, book)
    evening = next(r for r in required if r["slot"] == "evening")
    assert evening["count"] == 2  # honored, not defaulted to 1


def test_closed_day_requires_nothing():
    weekly = {"4": {"pool": "06:00-17:00", "gym": "06:00-18:00"}}
    exceptions = {"2026-09-04": {"closed": True}}
    book = _book(weekly, exceptions)
    roster = _roster({"4": [{"slot": "morning", "count": 1}]})

    required, warnings = roster_coverage.required_coverage_for_date(roster, datetime.date(2026, 9, 4), book)
    assert required == []
    assert warnings == []


def test_unexpressible_gap_is_warned_not_silently_dropped():
    """Facility open past every slot's coverage -> the part of the day no
    shift definition can express must be surfaced, not silently ignored."""
    weekly = {"6": {"pool": "05:00-23:30", "gym": "05:00-23:30"}}  # opens before, closes after every slot
    book = _book(weekly)
    roster = _roster({})
    sunday = datetime.date(2026, 9, 6)

    required, warnings = roster_coverage.required_coverage_for_date(roster, sunday, book)
    assert len(warnings) == 1
    assert "05:00-05:45" in warnings[0]  # before the morning slot starts
    assert "22:00-23:30" in warnings[0]  # after the evening slot ends


# ---- fallback behavior: never worse than today ----

def test_book_none_reproduces_static_coverage_exactly_no_warnings():
    """The property every existing caller (and every test in
    test_roster_solver.py) depends on: book=None must be byte-identical to
    the pre-2026-08-24 behavior."""
    roster = _roster({"4": [{"slot": "morning", "count": 1}, {"slot": "mid", "count": 1}]})
    friday = datetime.date(2026, 9, 4)

    required, warnings = roster_coverage.required_coverage_for_date(roster, friday, book=None)
    assert {r["slot"] for r in required} == {"morning", "mid"}  # NOT evening — old behavior frozen
    assert warnings == []


def test_missing_month_falls_back_to_static_and_warns():
    book = _book({"4": {"pool": "06:00-17:00", "gym": "06:00-18:00"}}, month_key="2026-09")
    roster = _roster({"0": [{"slot": "morning", "count": 1}]})
    # a date whose month ("2027-06") isn't in the book at all
    far_future = datetime.date(2027, 6, 15)

    required, warnings = roster_coverage.required_coverage_for_date(roster, far_future, book)
    assert required == roster["coverage"].get(str(far_future.weekday()), [])
    assert len(warnings) == 1


def test_unparseable_hours_fall_back_to_static_and_warn():
    sunday = datetime.date(2026, 9, 6)
    weekday_key = str(sunday.weekday())  # "6" — Sunday, per roster_render.HEBREW_WEEKDAYS' convention
    weekly = {weekday_key: {"pool": "closed for renovation", "gym": ""}}
    book = _book(weekly, month_key="2026-09")
    roster = _roster({weekday_key: [{"slot": "morning", "count": 1}]})

    required, warnings = roster_coverage.required_coverage_for_date(roster, sunday, book)
    assert required == roster["coverage"][weekday_key]
    assert len(warnings) == 1


# ---- resolve_day_status: the explicit 3-state contract ----

def test_resolve_day_status_three_explicit_states():
    weekly = {"4": {"pool": "06:00-17:00", "gym": "06:00-18:00"}}
    exceptions = {"2026-09-11": {"closed": True}}
    book = _book(weekly, exceptions)

    assert roster_coverage.resolve_day_status(datetime.date(2026, 9, 4), book) == ("open", (360, 1080))
    assert roster_coverage.resolve_day_status(datetime.date(2026, 9, 11), book) == ("closed", None)
    assert roster_coverage.resolve_day_status(datetime.date(2026, 9, 4), None) == ("no_data", None)
    assert roster_coverage.resolve_day_status(datetime.date(2027, 1, 1), book) == ("no_data", None)
