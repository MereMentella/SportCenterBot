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


# ============================================================
# v2.1 — week-alternating רחצה נפרדת (2026-08-16)
# ============================================================

def test_normalize_fills_separate_b_and_anchor_defaults():
    migrated = schedule_render.normalize_schedule(
        {"hebrew_month": "x", "year": 2026, "start_date": "2026-01-01", "end_date": "2026-01-01",
         "weekly_defaults": {"6": {"pool": "06:00-22:00"}}, "exceptions": {}}
    )
    assert migrated["weekly_defaults"]["6"]["separate_b"] is None
    assert migrated["alternation_anchor"] is None
    # idempotent with the new key present, same as test_normalize_is_idempotent_and_pure
    assert schedule_render.normalize_schedule(migrated) == migrated


def test_no_anchor_means_no_alternation():
    """No anchor at all is the only thing that fully disables alternation —
    separate applies every week, exactly as before v2.1."""
    weekly_defaults = {"6": {"separate": [{"label": "נשים", "time": "13:00-15:00"}], "separate_b": None}}
    sunday_b = datetime.date(2026, 7, 5)
    resolved = schedule_render._resolve_day(sunday_b, weekly_defaults, {})
    assert resolved["separate"] == [{"label": "נשים", "time": "13:00-15:00"}]


def test_separate_b_absent_auto_mirrors_by_default():
    """2026-08-16: alternation is the automatic default, not opt-in — an
    anchor plus only `separate` filled in is enough. Week B, with no
    separate_b stored, must resolve to a live gender-mirror of `separate`,
    not the unmirrored value and not an empty result."""
    weekly_defaults = {"6": {"separate": [{"label": "נשים", "time": "13:00-15:00"}], "separate_b": None}}
    sunday_a = datetime.date(2026, 6, 28)
    sunday_b = datetime.date(2026, 7, 5)
    anchor = "2026-06-28"

    resolved_a = schedule_render._resolve_day(sunday_a, weekly_defaults, {}, anchor)
    assert resolved_a["separate"] == [{"label": "נשים", "time": "13:00-15:00"}]

    resolved_b = schedule_render._resolve_day(sunday_b, weekly_defaults, {}, anchor)
    assert resolved_b["separate"] == [{"label": "גברים", "time": "13:00-15:00"}]


def test_separate_absent_auto_mirrors_symmetrically_from_separate_b():
    """The fallback works in the other direction too — filling in only
    separate_b (e.g. staff happened to edit a week-B day first) must still
    produce a sensible week-A value via mirror, not an empty result."""
    weekly_defaults = {"6": {"separate": None, "separate_b": [{"label": "גברים", "time": "13:00-15:00"}]}}
    sunday_a = datetime.date(2026, 6, 28)
    anchor = "2026-06-28"
    resolved_a = schedule_render._resolve_day(sunday_a, weekly_defaults, {}, anchor)
    assert resolved_a["separate"] == [{"label": "נשים", "time": "13:00-15:00"}]


def test_explicit_separate_b_is_frozen_not_overwritten_by_mirror():
    """Once separate_b has been explicitly saved — even to a value that
    deliberately isn't a clean mirror of separate, e.g. a one-off manual
    correction — it must win outright over the live-mirror fallback. This
    is the "won't be mirrored from the modified version" guarantee: editing
    one week's value must never silently clobber the other week's already-
    stored value."""
    weekly_defaults = {
        "6": {
            "separate": [{"label": "נשים", "time": "13:00-15:00"}],
            "separate_b": [{"label": "גברים", "time": "14:00-16:00"}],  # deliberately not a pure time-mirror
        }
    }
    anchor = "2026-06-28"
    resolved_b = schedule_render._resolve_day(datetime.date(2026, 7, 5), weekly_defaults, {}, anchor)
    assert resolved_b["separate"] == [{"label": "גברים", "time": "14:00-16:00"}]


def test_mirror_gender_entries_only_swaps_known_gender_labels():
    entries = [
        {"label": "נשים", "time": "13:00-15:00"},
        {"label": "גברים", "time": "19:00-22:00"},
        {"label": "קייטנת שחייה", "time": "08:30-13:00"},
    ]
    mirrored = schedule_render._mirror_gender_entries(entries)
    assert mirrored == [
        {"label": "גברים", "time": "13:00-15:00"},
        {"label": "נשים", "time": "19:00-22:00"},
        {"label": "קייטנת שחייה", "time": "08:30-13:00"},
    ]


def test_week_alternation_flips_gender_by_parity():
    weekly_defaults = {
        "6": {  # ראשון
            "separate": [{"label": "נשים", "time": "13:00-15:00"}],
            "separate_b": [{"label": "גברים", "time": "13:00-15:00"}],
        }
    }
    anchor = "2026-06-28"  # a Sunday, defined as week A
    cases = [
        ("2026-06-28", "נשים"),  # week A
        ("2026-07-05", "גברים"),  # week B
        ("2026-07-12", "נשים"),  # week A
        ("2026-07-19", "גברים"),  # week B
        ("2026-07-26", "נשים"),  # week A
        ("2026-08-02", "גברים"),  # week B
    ]
    for date_iso, expected_label in cases:
        date = datetime.date.fromisoformat(date_iso)
        resolved = schedule_render._resolve_day(date, weekly_defaults, {}, anchor)
        assert resolved["separate"][0]["label"] == expected_label, date_iso

    # A weekday in the same calendar week as a Sunday must share its parity.
    monday_after_b_sunday = datetime.date(2026, 7, 6)
    assert schedule_render.week_parity(monday_after_b_sunday, anchor) == 1

    # Dates before the anchor still resolve to a valid, consistent parity.
    before_anchor = datetime.date(2026, 6, 21)
    assert schedule_render.week_parity(before_anchor, anchor) in (0, 1)
    assert schedule_render.week_parity(before_anchor, anchor) == 1  # one week before an A week is a B week


def test_exception_separate_overrides_alternating_default_entirely():
    """An exception's `separate` (even []) still wins outright over either
    week's default — alternation only touches which default applies, not
    the exception-overrides-default rule itself."""
    weekly_defaults = {
        "6": {
            "separate": [{"label": "נשים", "time": "13:00-15:00"}],
            "separate_b": [{"label": "גברים", "time": "13:00-15:00"}],
        }
    }
    exceptions = {"2026-07-05": {"separate": []}}  # week B Sunday, explicitly cleared
    resolved = schedule_render._resolve_day(datetime.date(2026, 7, 5), weekly_defaults, exceptions, "2026-06-28")
    assert resolved["separate"] == []
    assert resolved["separate_explicit"] is True


def test_render_schedule_text_reflects_alternation():
    schedule = schedule_render.normalize_schedule({
        "hebrew_month": "יולי", "year": 2026,
        "start_date": "2026-06-28", "end_date": "2026-07-11",
        "weekly_defaults": {
            "6": {
                "separate": [{"label": "נשים", "time": "13:00-15:00"}],
                "separate_b": [{"label": "גברים", "time": "13:00-15:00"}],
            }
        },
        "exceptions": {},
        "alternation_anchor": "2026-06-28",
    })
    text = schedule_render.render_schedule_text(schedule)
    lines = {l.split(":", 1)[0].strip(): l for l in text.split("\r\n") if l.startswith("*")}
    assert "נשים" in lines["* יום ראשון 28.6"]  # week A
    assert "גברים" in lines["* יום ראשון 5.7"]  # week B


def test_pdf_source_weeks_reproduce_exact_alternation():
    """Regression against the real club sheet (~/Downloads/לוח_פעילות_
    בריכה_יולי_2026_מעודכן.pdf, extracted via `pdftotext -bbox-layout`):
    ראשון alternates נשים/גברים 13:00-15:00 across these exact 6 weeks, in
    this exact order, from anchor 2026-06-28."""
    weekly_defaults = {
        "6": {
            "separate": [{"label": "נשים", "time": "13:00-15:00"}],
            "separate_b": [{"label": "גברים", "time": "13:00-15:00"}],
        }
    }
    anchor = "2026-06-28"
    pdf_weeks = [
        ("2026-06-28", "נשים"), ("2026-07-05", "גברים"), ("2026-07-12", "נשים"),
        ("2026-07-19", "גברים"), ("2026-07-26", "נשים"), ("2026-08-02", "גברים"),
    ]
    for date_iso, expected in pdf_weeks:
        resolved = schedule_render._resolve_day(datetime.date.fromisoformat(date_iso), weekly_defaults, {}, anchor)
        assert resolved["separate"][0]["label"] == expected, date_iso
