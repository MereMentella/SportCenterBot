"""
test_roster_solver.py

The important test file for roster_solver.py — coverage guarantees,
availability/max/min-shift honoring, and the hard rule that an impossible
week is *reported* as unfilled, never silently under-covered or faked.
No LLM, no network.
"""

import datetime

import roster_solver


def _solve(roster, sunday, **kwargs):
    """Wraps solve_week with today= pinned to `sunday` itself. Without this,
    solve_week's own past-date filter (added 2026-08-24, same session as
    this fix) silently drops every date in this file's fixed SUNDAY/MON/TUE
    week once real wall-clock time passes it — exactly the failure mode
    that broke this whole file the day it was written far enough in the
    past. This file tests the solver's assignment logic in isolation; it
    isn't testing the past-date lock (test_agent_actions.py's roster tests
    already cover that), so pinning `today` here is correct, not a
    workaround."""
    return roster_solver.solve_week(roster, sunday, today=datetime.date.fromisoformat(sunday), **kwargs)


def _roster(coverage, worker_ids):
    return {
        "workers": [{"id": wid, "name": wid, "active": True, "general_notes": ""} for wid in worker_ids],
        "shift_slots": [
            {"id": "morning", "label": "בוקר", "time": "05:45-10:00"},
            {"id": "evening", "label": "ערב", "time": "16:00-22:00"},
        ],
        "coverage": coverage,
        "weeks": {},
    }


# Sunday 2026-08-02: Sun=6, Mon=0, Tue=1, Wed=2, Thu=3, Fri=4, Sat=5.
SUNDAY = "2026-08-02"
MON = "2026-08-03"
TUE = "2026-08-04"


def test_coverage_satisfied_with_enough_workers():
    coverage = {"0": [{"slot": "morning", "count": 2}]}  # Monday needs 2
    roster = _roster(coverage, ["w1", "w2", "w3"])
    result = _solve(roster, SUNDAY)
    assert result["unfilled"] == []
    filled = [wid for wid, days in result["assignments"].items() if days.get(MON, {}).get("slot") == "morning"]
    assert len(filled) == 2


def test_worker_never_placed_in_unavailable_slot():
    coverage = {"0": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1", "w2"])
    constraints = {
        "w1": {**roster_solver.default_constraints(), "unavailable_slots": {"morning"}},
    }
    result = _solve(roster, SUNDAY, constraints=constraints)
    assert result["assignments"]["w1"].get(MON) is None
    assert result["assignments"]["w2"].get(MON) == {"slot": "morning"}


def test_worker_never_placed_on_unavailable_date():
    coverage = {"0": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1", "w2"])
    constraints = {
        "w1": {**roster_solver.default_constraints(), "unavailable_dates": {MON}},
    }
    result = _solve(roster, SUNDAY, constraints=constraints)
    assert result["assignments"]["w1"].get(MON) is None
    assert result["assignments"]["w2"].get(MON) == {"slot": "morning"}


def test_unavailable_slot_date_combo_is_specific():
    # w1 unavailable for "morning" only on TUE, still eligible on MON.
    coverage = {"0": [{"slot": "morning", "count": 1}], "1": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1"])
    constraints = {
        "w1": {**roster_solver.default_constraints(), "unavailable_slot_dates": {(TUE, "morning")}},
    }
    result = _solve(roster, SUNDAY, constraints=constraints)
    assert result["assignments"]["w1"].get(MON) == {"slot": "morning"}
    assert result["assignments"]["w1"].get(TUE) is None
    assert any(u["date"] == TUE and u["slot"] == "morning" for u in result["unfilled"])


def test_max_shifts_respected():
    # w1 has max_shifts=1; two days need coverage; w1 should only get one.
    coverage = {"0": [{"slot": "morning", "count": 1}], "1": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1"])
    constraints = {"w1": {**roster_solver.default_constraints(), "max_shifts": 1}}
    result = _solve(roster, SUNDAY, constraints=constraints)
    total_shifts = len(result["assignments"]["w1"])
    assert total_shifts == 1
    # the day it couldn't cover shows up as unfilled, not silently dropped
    assert len(result["unfilled"]) == 1


def test_min_shifts_soft_preference_ranks_below_min_worker_first():
    coverage = {"0": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1", "w2"])
    constraints = {
        "w1": {**roster_solver.default_constraints(), "min_shifts": 3},
        "w2": {**roster_solver.default_constraints()},
    }
    result = _solve(roster, SUNDAY, constraints=constraints)
    # w1 is below their min (0 < 3) so should be preferred over w2 with no preference.
    assert result["assignments"]["w1"].get(MON) == {"slot": "morning"}


def test_impossible_week_reported_as_unfilled_not_silently_undercovered():
    coverage = {"0": [{"slot": "morning", "count": 3}]}  # needs 3, only 1 worker exists
    roster = _roster(coverage, ["w1"])
    result = _solve(roster, SUNDAY)
    assert len(result["unfilled"]) == 1
    entry = result["unfilled"][0]
    assert entry["required"] == 3  # 3 required that slot, only 1 worker exists to fill it
    assert entry["filled"] == 1  # w1 fills one, 2 remain uncovered
    assert entry["date"] == MON
    assert entry["slot"] == "morning"
    # exactly one worker actually assigned — not faked up to 3
    filled = [wid for wid, days in result["assignments"].items() if days.get(MON, {}).get("slot") == "morning"]
    assert len(filled) == 1


def test_worker_not_double_booked_same_day():
    coverage = {"0": [{"slot": "morning", "count": 1}, {"slot": "evening", "count": 1}]}
    roster = _roster(coverage, ["w1"])  # only one worker for two slots same day
    result = _solve(roster, SUNDAY)
    days = result["assignments"]["w1"]
    # w1 can only hold one of the two slots that day
    assert (MON in days) != False  # got at least one
    assigned_slots_that_day = [c for d, c in [(MON, days.get(MON))] if c]
    assert len(assigned_slots_that_day) <= 1
    # the other requirement is reported unfilled
    assert len(result["unfilled"]) == 1


def test_locked_cells_preserved_and_counted_toward_coverage():
    coverage = {"0": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1", "w2"])
    locked = {"w2": {MON: {"slot": "morning"}}}
    result = _solve(roster, SUNDAY, locked=locked)
    assert result["assignments"]["w2"][MON] == {"slot": "morning"}
    # coverage already met by the locked cell — w1 should not also be assigned
    assert result["assignments"]["w1"].get(MON) is None
    assert result["unfilled"] == []


def test_locked_custom_cell_has_no_slot_and_is_ignored_by_coverage_count():
    coverage = {"0": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1", "w2"])
    locked = {"w2": {MON: {"custom": "מזנון"}}}  # a role label, not the "morning" slot
    result = _solve(roster, SUNDAY, locked=locked)
    # w2 is booked that day already (custom cell) so can't also fill morning —
    # w1 must be the one to fill the actual coverage requirement.
    assert result["assignments"]["w1"].get(MON) == {"slot": "morning"}
    assert result["unfilled"] == []


def test_conflict_detected_for_locked_cell_violating_own_unavailability():
    coverage = {}
    roster = _roster(coverage, ["w1"])
    locked = {"w1": {MON: {"slot": "morning"}}}
    constraints = {"w1": {**roster_solver.default_constraints(), "unavailable_dates": {MON}}}
    result = _solve(roster, SUNDAY, constraints=constraints, locked=locked)
    assert len(result["conflicts"]) == 1
    assert result["conflicts"][0]["worker_id"] == "w1"
    assert result["conflicts"][0]["date"] == MON
    # the conflicting cell is NOT removed — a human decides
    assert result["assignments"]["w1"][MON] == {"slot": "morning"}


def test_no_false_conflict_for_clean_locked_cell():
    coverage = {}
    roster = _roster(coverage, ["w1"])
    locked = {"w1": {MON: {"slot": "morning"}}}
    result = _solve(roster, SUNDAY, locked=locked)
    assert result["conflicts"] == []


def test_deterministic_output():
    coverage = {"0": [{"slot": "morning", "count": 2}]}
    roster = _roster(coverage, ["w3", "w1", "w2"])
    r1 = _solve(roster, SUNDAY)
    r2 = _solve(roster, SUNDAY)
    assert r1["assignments"] == r2["assignments"]
    assert r1["unfilled"] == r2["unfilled"]


def test_inactive_worker_never_assigned():
    coverage = {"0": [{"slot": "morning", "count": 1}]}
    roster = _roster(coverage, ["w1"])
    roster["workers"].append({"id": "w2", "name": "w2", "active": False, "general_notes": ""})
    result = _solve(roster, SUNDAY)
    assert "w2" not in result["assignments"] or result["assignments"]["w2"] == {}
