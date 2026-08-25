"""
roster_solver.py

Pure, deterministic assignment of workers to shift slots for one week of
data/roster.json. No LLM, no I/O — takes structured constraints (produced by
roster_parse.py from free-text notes) and fills the grid against coverage
requirements for each date (roster.json's static `coverage` table by
default, or derived from real facility hours when a schedule book is passed
— see the `book` param below and roster_coverage.py).

Why this is separate from roster_parse.py: the model (via roster_parse.py)
converts free text into constraints and never assigns anyone to anything
itself — the same "model never authors, code computes" principle
agent_actions.py already uses (see that module's docstring: "preview() ...
ALL computed from live data — never model-authored prose"). A 12-worker x
7-day grid with hard constraints (coverage, unavailability, max/min shifts)
is exactly the kind of consistency a budget LLM cannot be trusted to hold
across a whole table; a deterministic solver can, and its behavior is
unit-testable in a way a model's isn't.

Constraint shape, per worker_id (see `default_constraints()`):
  unavailable_dates      set[str] (ISO)      — fully blocked that day
  unavailable_slots      set[str] (slot id)  — blocked in that slot every day
  unavailable_slot_dates set[(str, str)]     — blocked in that slot on that date
  preferred_dates        set[str] (ISO)      — soft preference
  preferred_slots        set[str] (slot id)  — soft preference
  max_shifts             int | None          — hard cap for the week
  min_shifts             int | None          — soft target (used to rank
                                                candidates, never forces an
                                                assignment coverage doesn't
                                                call for)

`locked` cells (existing manual assignments, e.g. from a prior draft or a
manager's hand edit) are preserved as-is and count toward coverage and
toward each worker's shift count — the solver only fills what's still open.
A locked cell that violates its own worker's constraints is never removed
(a human put it there deliberately) but is surfaced as a conflict.

Output is always one of three explicit signals, never a silent guess:
  assignments  — worker_id -> {date_iso: cell}, locked + newly filled
  unfilled     — coverage requirements that could not be met at all
  conflicts    — locked cells that contradict that worker's own constraints
  solver_notes — soft misses (e.g. a worker stayed under their min_shifts
                 because there wasn't enough open coverage to give them more)
"""

import datetime

import roster_coverage
import roster_render


def default_constraints():
    return {
        "unavailable_dates": set(),
        "unavailable_slots": set(),
        "unavailable_slot_dates": set(),
        "preferred_dates": set(),
        "preferred_slots": set(),
        "max_shifts": None,
        "min_shifts": None,
    }


def _worker_unavailable(worker_id, date_iso, slot_id, constraints):
    c = constraints.get(worker_id, {})
    if date_iso in c.get("unavailable_dates", ()):
        return True
    if slot_id in c.get("unavailable_slots", ()):
        return True
    if (date_iso, slot_id) in c.get("unavailable_slot_dates", ()):
        return True
    return False


def _find_conflicts(assignments, constraints):
    """Locked/pre-existing cells that violate that worker's own constraints
    — reported, never silently dropped or overridden."""
    conflicts = []
    for worker_id, days in assignments.items():
        for date_iso, cell in days.items():
            slot_id = cell.get("slot") if cell else None
            if slot_id is None:
                continue  # a "custom" cell (one-off time/label) has no slot to check
            if _worker_unavailable(worker_id, date_iso, slot_id, constraints):
                conflicts.append({
                    "worker_id": worker_id,
                    "date": date_iso,
                    "slot": slot_id,
                    "reason": "השיבוץ הקיים סותר את זמינות העובד/ת שצוינה",
                })
    return conflicts


def solve_week(roster, sunday_iso, constraints=None, locked=None, today=None, book=None):
    """Returns {"assignments", "unfilled", "conflicts", "solver_notes"}.
    Deterministic given the same `today` (defaults to the real current date —
    pass one explicitly for reproducible tests): ties break on worker id,
    never on dict/set iteration order.

    Never fills a date before `today` — matches the dashboard grid's own
    past-day lock (Shifts.jsx) and the single-cell agent actions' matching
    guard (agent_actions._reject_if_past): the past can't be retroactively
    scheduled. A locked cell already sitting on a past date is left exactly
    as-is either way (see the `locked` handling below), just never reported
    as unfilled if it's empty — there's nothing actionable about it.

    `book` (2026-08-24, optional, default None): a schedule_render book
    (schedule_render.load_book()'s return value). When given, WHICH slots a
    date needs is derived from the real pool/gym opening hours that day
    (roster_coverage.required_coverage_for_date) instead of read straight
    from roster["coverage"] — closes the class of bug where Friday/Saturday
    evening had open facility hours but no shift requirement at all, because
    the static table never agreed with schedule.json. `book=None` (the
    default) reproduces the exact old behavior with zero I/O — every
    existing caller, and every test in test_roster_solver.py, is
    unaffected; only a caller that explicitly loads and passes a real book
    opts into hours-derived coverage. See roster_coverage.py's docstring for
    the full design rationale."""
    constraints = constraints or {}
    locked = locked or {}
    today = today or datetime.date.today()
    dates = [d for d in roster_render.week_dates(sunday_iso) if d >= today]
    active_workers = [w for w in roster["workers"] if w.get("active", True)]

    # assignments starts as a deep-ish copy of locked cells for every known worker.
    assignments = {w["id"]: dict(locked.get(w["id"], {})) for w in roster["workers"]}
    for worker_id, days in locked.items():
        assignments.setdefault(worker_id, dict(days))

    conflicts = _find_conflicts(assignments, constraints)
    unfilled = []
    coverage_warnings = list(roster_coverage.kb_hours_warnings(book))

    for date in dates:
        date_iso = date.isoformat()
        requirements, day_warnings = roster_coverage.required_coverage_for_date(roster, date, book)
        coverage_warnings.extend(day_warnings)
        for req in requirements:
            slot_id = req["slot"]
            count = req["count"]
            already = sum(
                1 for days in assignments.values() if days.get(date_iso, {}).get("slot") == slot_id
            )
            still_needed = count - already
            if still_needed <= 0:
                continue

            candidates = []
            for w in active_workers:
                worker_id = w["id"]
                if date_iso in assignments.get(worker_id, {}):
                    continue  # already booked that day — one shift per worker per day
                if _worker_unavailable(worker_id, date_iso, slot_id, constraints):
                    continue
                c = constraints.get(worker_id, default_constraints())
                current_count = len(assignments.get(worker_id, {}))
                if c.get("max_shifts") is not None and current_count >= c["max_shifts"]:
                    continue
                candidates.append((w, c, current_count))

            def _rank(item):
                w, c, current_count = item
                prefers = 0
                if date_iso in c.get("preferred_dates", ()):
                    prefers -= 2
                if slot_id in c.get("preferred_slots", ()):
                    prefers -= 1
                min_shifts = c.get("min_shifts")
                below_min = -1 if (min_shifts is not None and current_count < min_shifts) else 0
                return (prefers, below_min, current_count, w["id"])

            candidates.sort(key=_rank)
            chosen = candidates[:still_needed]
            for w, _, _ in chosen:
                assignments.setdefault(w["id"], {})[date_iso] = {"slot": slot_id}

            if len(chosen) < still_needed:
                unfilled.append({
                    "date": date_iso,
                    "weekday": roster_render.HEBREW_WEEKDAYS[date.weekday()],
                    "slot": slot_id,
                    "required": count,
                    "filled": already + len(chosen),
                })

    solver_notes = []
    for w in active_workers:
        c = constraints.get(w["id"])
        if not c or c.get("min_shifts") is None:
            continue
        actual = len(assignments.get(w["id"], {}))
        if actual < c["min_shifts"]:
            solver_notes.append(
                f'{w["name"]}: שובצ/ה ל-{actual} משמרות השבוע, פחות מהמינימום המבוקש ({c["min_shifts"]}) — לא היה מספיק כיסוי פתוח.'
            )

    return {
        "assignments": assignments,
        "unfilled": unfilled,
        "conflicts": conflicts,
        "solver_notes": coverage_warnings + solver_notes,
    }
