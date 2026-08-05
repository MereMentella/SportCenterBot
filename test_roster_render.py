"""
test_roster_render.py

Regression guard for roster_render.py: normalize is safe/idempotent,
sunday_of/week_dates match schedule_render's Sunday-alignment convention,
cell resolution (slot vs custom vs empty), and render_week_text carries the
real facts from the seeded data/roster.json. No LLM, no network.
"""

import datetime

import roster_render


def _sample_roster():
    return roster_render.normalize_roster({
        "workers": [
            {"id": "w_a", "name": "א'"},
            {"id": "w_b", "name": "ב'", "general_notes": "לא לפני 16:00"},
        ],
        "shift_slots": [
            {"id": "morning", "label": "בוקר", "time": "05:45-10:00"},
            {"id": "evening", "label": "ערב", "time": "16:00-22:00"},
        ],
        "coverage": {"6": [{"slot": "morning", "count": 1}]},
        "weeks": {
            "2026-08-02": {
                "assignments": {
                    "w_a": {"2026-08-02": {"slot": "morning"}, "2026-08-04": {"custom": "מזנון"}},
                    "w_b": {"2026-08-03": {"custom": "16:00-21:00"}},
                },
            },
        },
    })


def test_normalize_fills_defaults():
    roster = roster_render.normalize_roster({"workers": [{"id": "w_a", "name": "א'"}]})
    assert roster["version"] == 1
    assert roster["workers"][0]["active"] is True
    assert roster["workers"][0]["general_notes"] == ""
    assert roster["shift_slots"] == []
    assert roster["coverage"] == {}
    assert roster["weeks"] == {}


def test_normalize_is_idempotent():
    once = _sample_roster()
    twice = roster_render.normalize_roster(once)
    assert once == twice


def test_normalize_none_passthrough():
    assert roster_render.normalize_roster(None) is None


def test_get_week_missing_returns_empty_not_error():
    roster = _sample_roster()
    week = roster_render.get_week(roster, "2099-01-04")
    assert week == roster_render.empty_week()
    assert week["assignments"] == {}


def test_get_week_existing():
    roster = _sample_roster()
    week = roster_render.get_week(roster, "2026-08-02")
    assert week["assignments"]["w_a"]["2026-08-02"] == {"slot": "morning"}


def test_set_week_does_not_mutate_original():
    roster = _sample_roster()
    new_week = roster_render.empty_week()
    new_week["assignments"] = {"w_a": {"2026-08-02": {"slot": "evening"}}}
    updated = roster_render.set_week(roster, "2026-08-02", new_week)
    # original untouched
    assert roster["weeks"]["2026-08-02"]["assignments"]["w_a"]["2026-08-02"] == {"slot": "morning"}
    # new roster has the update
    assert updated["weeks"]["2026-08-02"]["assignments"]["w_a"]["2026-08-02"] == {"slot": "evening"}


def test_sunday_of_matches_schedule_render_alignment():
    # Same formula as schedule_render.render_schedule_text's aligned_start.
    assert roster_render.sunday_of(datetime.date(2026, 8, 5)) == datetime.date(2026, 8, 2)  # Wed -> preceding Sun
    assert roster_render.sunday_of(datetime.date(2026, 8, 2)) == datetime.date(2026, 8, 2)  # Sun -> itself
    assert roster_render.sunday_of(datetime.date(2026, 8, 8)) == datetime.date(2026, 8, 2)  # Sat -> preceding Sun


def test_week_dates_is_sun_to_sat():
    dates = roster_render.week_dates("2026-08-02")
    assert len(dates) == 7
    assert dates[0] == datetime.date(2026, 8, 2)
    assert dates[-1] == datetime.date(2026, 8, 8)
    assert [d.weekday() for d in dates] == [6, 0, 1, 2, 3, 4, 5]


def test_resolve_cell_text_slot_custom_empty():
    roster = _sample_roster()
    slots = roster_render.slots_by_id(roster)
    assert roster_render.resolve_cell_text({"slot": "morning"}, slots) == "05:45-10:00"
    assert roster_render.resolve_cell_text({"custom": "מזנון"}, slots) == "מזנון"
    assert roster_render.resolve_cell_text({"custom": "16:00-21:00"}, slots) == "16:00-21:00"
    assert roster_render.resolve_cell_text(None, slots) == ""
    assert roster_render.resolve_cell_text({}, slots) == ""


def test_resolve_cell_text_unknown_slot_id_falls_back_to_id():
    roster = _sample_roster()
    slots = roster_render.slots_by_id(roster)
    assert roster_render.resolve_cell_text({"slot": "does_not_exist"}, slots) == "does_not_exist"


def test_render_week_text_carries_real_facts():
    roster = _sample_roster()
    text = roster_render.render_week_text(roster, "2026-08-02")
    assert "א'" in text
    assert "05:45-10:00" in text
    assert "מזנון" in text
    assert "ב'" in text
    assert "16:00-21:00" in text


def test_render_week_text_omits_workers_with_no_assignments():
    roster = _sample_roster()
    roster["workers"].append({"id": "w_c", "name": "ג'", "active": True, "general_notes": ""})
    text = roster_render.render_week_text(roster, "2026-08-02")
    assert "ג'" not in text


def test_filename_for():
    name = roster_render.filename_for("2026-08-02")
    assert name.startswith("משמרות_קבלה_")
    assert name.endswith(".txt")
    assert "2.8-8.8" in name
