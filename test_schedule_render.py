"""
test_schedule_render.py

Regression guard for schedule_render.py's v2 model: the merge/inherit rule,
Sunday-aligned week grouping, and the migration from the old free-text
`note` field. No LLM, no network, runs in under a second.

Note on scope: this checks that the FACTS from the real, hand-authored
knowledge_base/לוח_זמנים_יולי_2026.txt (git history: commit b8aabf4) survive
the v2 model and renderer — not that the rendered prose is byte-identical to
it. The original is genuinely irregular hand-authored text ("בריכה לקהל",
"בערב רחצה נפרדת", Friday's pool hours folded into the separate-bathing
sentence) that a generic field-driven renderer isn't meant to reproduce
verbatim; it only needs to carry the same times and labels for the model to
read, since this text is LLM context, not something machine-parsed.
"""

import datetime

import schedule_render


def _july_schedule():
    """A hand-built v2 fragment covering 28.6-23.7, using the exact facts
    from the real July file for the days this test checks."""
    weekly_defaults = {
        "6": {"pool": "06:00-22:00", "gym": "06:00-22:00", "announcements": None, "separate": None, "events": None},
        "0": {"pool": "06:00-22:00", "gym": "06:00-22:00", "announcements": None, "separate": None, "events": None},
        "1": {"pool": "06:00-22:00", "gym": "06:00-22:00", "announcements": None, "separate": None, "events": None},
        "2": {"pool": "06:00-22:00", "gym": "06:00-22:00", "announcements": None, "separate": None, "events": None},
        "3": {"pool": "06:00-22:00", "gym": "06:00-22:00", "announcements": None, "separate": None, "events": None},
        "4": {"pool": "06:00-17:00", "gym": "06:00-18:00", "announcements": None, "separate": None, "events": None},
        "5": {"pool": "08:00-17:00", "gym": "08:00-22:00", "announcements": None, "separate": None, "events": None},
    }
    exceptions = {
        # Sunday 28.6 — separate bathing + one swim-training window.
        "2026-06-28": {
            "pool": "15:30-22:00",
            "separate": [{"label": "נשים", "time": "13:00-15:00"}],
            "events": [{"label": "אימוני שחייה", "time": "16:00-22:00"}],
        },
        # Thursday 2.7 — a same-day announcement, two water-aerobics slots
        # (real file joins them with "ו-"), plus swim training.
        "2026-07-02": {
            "announcements": [{"label": 'צום י"ז בתמוז'}],
            "events": [
                {"label": "אירובי מים", "time": "07:30-08:15"},
                {"label": "אירובי מים", "time": "08:15-09:00"},
                {"label": "אימוני שחייה", "time": "15:30-22:00"},
            ],
        },
        # Wednesday 15.7 — explicit "no separate bathing this week".
        "2026-07-15": {
            "announcements": [{"label": "ימי בין המצרים"}],
            "separate": [],
            "events": [
                {"label": "קייטנת שחייה", "time": "08:30-13:00"},
                {"label": "אימוני שחייה", "time": "06:00-07:30"},
            ],
        },
        # Thursday 23.7 — closed for a fast day.
        "2026-07-23": {"closed": True, "announcements": [{"label": 'צום ט\' באב - המרכז סגור'}]},
    }
    return schedule_render.normalize_schedule({
        "hebrew_month": "יולי",
        "year": 2026,
        "start_date": "2026-06-28",
        "end_date": "2026-07-23",
        "weekly_defaults": weekly_defaults,
        "exceptions": exceptions,
    })


def _rendered_lines():
    schedule = _july_schedule()
    text = schedule_render.render_schedule_text(schedule)
    return {line.split(":", 1)[0].strip(): line for line in text.split("\r\n") if line.startswith("*")}


def test_sunday_aligned_week_blocks():
    schedule = _july_schedule()
    text = schedule_render.render_schedule_text(schedule)
    week_headers = [l for l in text.split("\r\n") if l.startswith("שבוע")]
    assert week_headers[0] == "שבוע 28.6-4.7", "first block should start exactly on the range's own Sunday"
    assert week_headers[1] == "שבוע 5.7-11.7"


def test_separate_bathing_and_event_preserved():
    line = _rendered_lines()["* יום ראשון 28.6"]
    assert "15:30-22:00" in line  # pool override survived
    assert "נשים" in line and "13:00-15:00" in line  # separate-bathing entry survived
    assert "אימוני שחייה" in line and "16:00-22:00" in line  # event survived


def test_same_day_announcement_and_joined_time_slots():
    line = _rendered_lines()["* יום חמישי 2.7"]
    assert 'צום י"ז בתמוז' in line
    assert "07:30-08:15" in line and "08:15-09:00" in line
    # two same-label entries in the same category join into one clause
    assert line.count("אירובי מים") == 1


def test_explicit_no_separate_bathing_renders_as_negative():
    line = _rendered_lines()["* יום רביעי 15.7"]
    assert "אין רחצה נפרדת" in line
    assert "קייטנת שחייה" in line and "08:30-13:00" in line


def test_closed_day_renders_announcement_not_generic_closed_text():
    line = _rendered_lines()["* יום חמישי 23.7"]
    assert "צום ט' באב" in line
    assert "המרכז סגור" in line


def test_normalize_migrates_legacy_separate_note():
    legacy = {"pool": "06:00-22:00", "gym": "06:00-22:00", "note": "רחצה נפרדת - נשים 13:00-15:00"}
    migrated = schedule_render.normalize_schedule(
        {"hebrew_month": "x", "year": 2026, "start_date": "2026-01-01", "end_date": "2026-01-01",
         "weekly_defaults": {}, "exceptions": {"2026-01-01": legacy}}
    )
    entry = migrated["exceptions"]["2026-01-01"]
    assert "note" not in entry
    assert entry["separate"] == [{"label": "נשים", "time": "13:00-15:00"}]


def test_normalize_migrates_legacy_plain_note_to_announcement():
    legacy = {"closed": True, "note": "ראש השנה - המרכז סגור"}
    migrated = schedule_render.normalize_schedule(
        {"hebrew_month": "x", "year": 2026, "start_date": "2026-01-01", "end_date": "2026-01-01",
         "weekly_defaults": {}, "exceptions": {"2026-01-01": legacy}}
    )
    entry = migrated["exceptions"]["2026-01-01"]
    assert "note" not in entry
    assert entry["announcements"] == [{"label": "ראש השנה - המרכז סגור"}]


def test_normalize_is_idempotent_and_pure():
    original = _july_schedule()
    import copy
    snapshot = copy.deepcopy(original)
    twice = schedule_render.normalize_schedule(schedule_render.normalize_schedule(original))
    assert twice == schedule_render.normalize_schedule(original)
    assert original == snapshot, "normalize_schedule must not mutate its input"
