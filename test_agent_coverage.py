"""
test_agent_coverage.py

Regression guarantee for the shared-search-corpus design (agent_context.py's
haystack()/_shortlist(), agent_tools.py's search_kb/search_complaints/
list_kb_items) — no LLM, no network, runs in under a second.

Design principle: assert against SYNTHETIC/HYPOTHETICAL shapes, not just
today's real data. A test that only enumerates the 3 KB item types present
in the current data/kb.json passes forever and would never have caught the
free-text-pricing bug the first time, let alone the second or third — see
kb_render.py, agent_context.py, and agent_tools.py's 2026-08-25 comments for
the incident history (annual-subscription pricing, tennis pricing, and
complaint assignment fields were each invisible to search only because the
call site's own hand-picked field list didn't happen to include them).

This file exists so a FUTURE field or item type fails these tests loudly
instead of silently joining that list.
"""

import agent_actions
import agent_context
import agent_sanitize
import agent_tools
import kb_render
import roster_render
import sheets_write


# ---------- Complaints: every column is searchable and renderable ----------

def _sentinel_complaint_row(**overrides):
    row = {k: f"SENTINEL_{k}" for k in sheets_write.COLUMN_KEYS}
    row.update({"row": 5, "month_tab": "אוגוסט 26", "month_key": "2026-08"})
    row.update(overrides)
    return row


def test_every_real_complaint_column_is_searchable(monkeypatch):
    monkeypatch.setattr(sheets_write, "get_all_complaints", lambda: [_sentinel_complaint_row()])
    entries = agent_context.complaints(open_only=False)
    hay = agent_context.haystack(entries[0])
    for key in sheets_write.COLUMN_KEYS:
        assert f"SENTINEL_{key}" in hay, f"column {key!r} is invisible to the agent's search"


def test_every_real_complaint_column_reaches_the_model_renderer(monkeypatch):
    monkeypatch.setattr(sheets_write, "get_all_complaints", lambda: [_sentinel_complaint_row()])
    entries = agent_context.complaints(open_only=False)
    line = agent_context.render_complaint_lines(entries)
    for key in sheets_write.COLUMN_KEYS:
        # details is deliberately truncated to details_short (90 chars) in
        # the renderer — the sentinel value is short enough to survive that.
        assert f"SENTINEL_{key}" in line, f"column {key!r} doesn't reach render_complaint_lines"


def test_haystack_is_field_agnostic_not_a_hand_picked_list():
    """The by-construction guarantee: a column/field nobody has written
    yet, on a record shape haystack() has never seen, is still searchable —
    because haystack() derives from the record's own keys, not a list
    someone has to remember to extend."""
    record = {"index": 0, "some_future_column_nobody_added_yet": "SENTINEL_NEW"}
    assert "SENTINEL_NEW" in agent_context.haystack(record)


def test_haystack_excludes_only_structural_keys():
    record = {"index": 3, "row": 5, "tab": "x", "fingerprint": "* internal", "real_content": "SENTINEL"}
    hay = agent_context.haystack(record)
    assert "SENTINEL" in hay
    assert "internal" not in hay
    assert "3" not in hay.split() and "5" not in hay.split()


# ---------- KB: kind=price/hours never filters out a free-text match ----------

def _fake_kb(items_by_topic):
    return {
        "topics": [
            {"title": title, "file": f"{i}.txt", "sections": [{"headers": [], "items": items}]}
            for i, (title, items) in enumerate(items_by_topic.items())
        ]
    }


def test_search_kb_kind_price_still_surfaces_free_text_price(monkeypatch):
    """Anti-recurrence test — this exact bug shape shipped three times
    (annual-subscription pricing, tennis pricing, complaint assignment)
    because kind=price used to FILTER the corpus to structured price items
    before a query could ever reach a free-text item. Deterministic
    synthetic KB, not real data, so this doesn't silently stop testing the
    thing it exists to test if the real KB's content changes."""
    kb = _fake_kb({
        "מגרשי טניס": [
            {"type": "text", "text": "מחיר מיוחד למגרשי טניס: 20 ש\"ח לשעת משחק"},
        ],
        "בריכה": [
            {"type": "price", "label": "כניסה", "price": "45"},
        ],
    })
    monkeypatch.setattr(kb_render, "load_kb", lambda path=None: kb)
    result = agent_tools.run_read_tool("search_kb", {"query": "טניס", "kind": "price"}, {})
    assert "טניס" in result["text"], "kind=price hid a free-text price match on the exact query term"


def test_list_kb_items_surfaces_free_text_price_alongside_structured(monkeypatch):
    kb = _fake_kb({
        "מגרשי טניס": [{"type": "text", "text": "20 ש\"ח לשעת משחק"}],
        "בריכה": [{"type": "price", "label": "כניסה", "price": "45"}],
    })
    monkeypatch.setattr(kb_render, "load_kb", lambda path=None: kb)
    result = agent_tools.run_read_tool("list_kb_items", {"kind": "price"}, {})
    assert "45" in result["text"]
    assert "20" in result["text"]


def test_search_field_lists_live_in_exactly_one_place():
    """Crude on purpose — the failure mode being guarded against is
    'someone adds a new call site with its own hand-picked field list',
    and a source grep for the parameter that used to enable exactly that
    (shortlist's old `text_of=`) has zero false negatives for it."""
    src = ""
    for fname in ("agent_context.py", "agent_actions.py", "agent_tools.py", "agent.py"):
        with open(fname, encoding="utf-8") as f:
            src += f.read()
    assert "text_of=" not in src


# ---------- Padding vs. actionable ----------

def test_zero_signal_query_returns_no_actionable_indices():
    entries = [{"index": i, "text": f"פריט מספר {i}"} for i in range(5)]
    shown, actionable, matched = agent_context._shortlist(entries, "זזזזזזזזזזז שלא קיים בשום מקום", k=5)
    assert matched == 0
    assert actionable == set()
    assert len(shown) == 5  # still visible as a read answer, just not actionable


def test_a_real_match_is_actionable_but_padding_is_not():
    entries = [
        {"index": 0, "text": "מחיר כניסה לבריכה"},
        {"index": 1, "text": "שעות פתיחה של חדר כושר"},
    ]
    shown, actionable, matched = agent_context._shortlist(entries, "בריכה", k=5)
    assert matched == 1
    assert 0 in actionable
    assert 1 not in actionable  # padded in to fill k, never actually scored


def test_exact_complaint_filter_makes_every_result_actionable(monkeypatch):
    """The fix for the reported failure: "delete last month's complaints
    assigned to Baruch" needs a complete, addressable result set from one
    call, not a ranked top-k guess that might miss rows or include
    unrelated ones as if they'd been vetted."""
    rows = [
        {"row": 5, "customer_name": "א", "customer_phone": "050", "topic": "בריכה",
         "details": "x", "resolution": "טופל", "assigned_to": "ברוך",
         "month_tab": "יולי 26", "month_key": "2026-07"},
        {"row": 6, "customer_name": "ב", "customer_phone": "051", "topic": "בריכה",
         "details": "y", "resolution": "", "assigned_to": "מנשה",
         "month_tab": "יולי 26", "month_key": "2026-07"},
    ]
    monkeypatch.setattr(sheets_write, "get_all_complaints", lambda: rows)
    session = {}
    agent_tools.run_read_tool("search_complaints", {"query": "", "assigned_to": "ברוך"}, session)
    entries, actionable = session["shown"]["complaints"]
    assert len(entries) == 1
    assert entries[0]["customer_name"] == "א"
    assert actionable == {e["index"] for e in entries}


def test_search_complaints_closed_rows_are_stamped_as_shown(monkeypatch):
    """Closed complaints are findable now (2026-08-25) — every mutator
    stays gated, so this only affects what the model can find, not what it
    can silently change."""
    rows = [
        {"row": 5, "customer_name": "נסגר", "customer_phone": "050", "topic": "בריכה",
         "details": "x", "resolution": "טופל", "assigned_to": "",
         "month_tab": "אוגוסט 26", "month_key": "2026-08"},
    ]
    monkeypatch.setattr(sheets_write, "get_all_complaints", lambda: rows)
    session = {}
    result = agent_tools.run_read_tool("search_complaints", {"query": "נסגר", "include_closed": True}, session)
    assert "נסגר" in result["text"]
    entries, actionable = session["shown"]["complaints"]
    assert len(entries) == 1 and len(actionable) == 1


# ---------- Sanitizer vocabulary completeness ----------

def test_sanitizer_covers_every_action_id():
    vocab = agent_sanitize._vocabulary()
    missing = [a for a in agent_actions.ACTIONS if a not in vocab]
    assert not missing, f"action id(s) not in the sanitizer vocabulary: {missing}"


def test_sanitizer_covers_every_read_tool_name():
    vocab = agent_sanitize._vocabulary()
    missing = [t for t in agent_tools.READ_TOOL_SCHEMAS if t not in vocab]
    assert not missing, f"read tool name(s) not in the sanitizer vocabulary: {missing}"


def test_sanitizer_covers_every_real_shift_slot_id():
    roster = roster_render.load_roster()
    if not roster:
        return  # no roster data in this environment — nothing to check
    vocab = agent_sanitize._vocabulary()
    missing = [s["id"] for s in roster.get("shift_slots", []) if s["id"] not in vocab]
    assert not missing, f"shift slot id(s) not in the sanitizer vocabulary: {missing}"


def test_every_complaint_color_field_has_a_hebrew_label():
    missing = [f for f in agent_actions.COMPLAINT_COLOR_FIELDS if f not in agent_actions.COMPLAINT_FIELD_LABELS]
    assert not missing, f"complaint color field(s) with no Hebrew label: {missing}"


def test_sanitizer_strips_a_leaked_action_name():
    """The reported bug this whole module exists for (2026-08-25) was
    literally this shape — complaint_dismiss (since folded into
    complaint_update/complaint_resolve) quoted verbatim in a staff-facing
    reply. Tested here against a real, currently-registered action id
    (rebuilt from agent_actions.ACTIONS live) so this test keeps meaning
    something as the registry evolves, rather than asserting against a
    name that no longer exists."""
    action_id = next(iter(agent_actions.ACTIONS))
    text = f'אפשר להשתמש בכלי {action_id} כדי לבצע את זה.'
    result = agent_sanitize.sanitize(text, "test")
    assert action_id not in result
    assert "לבצע את זה" in result  # surrounding sentence still reads


def test_sanitizer_respects_terms_the_staff_member_typed():
    allow = agent_sanitize.terms_present_in("מה זה משמרת morning?")
    result = agent_sanitize.sanitize("משמרת morning מתחילה ב-6 בבוקר.", "test", allow)
    assert "morning" in result  # echoing back what they themselves asked about is correct


# ---------- Roster / schedule read-surface completeness (Phase 5) ----------

def test_get_roster_exposes_every_active_worker(monkeypatch):
    """2026-08-25: an active worker with no general_notes (and no shifts
    yet that week) used to be invisible to get_roster entirely, even
    though roster_cell_set needs their exact name to target them."""
    roster = {
        "workers": [
            {"id": "w_a", "name": "עובד א", "active": True, "general_notes": ""},
            {"id": "w_b", "name": "עובד ב", "active": True, "general_notes": "הערה קבועה"},
            {"id": "w_c", "name": "עובד ג", "active": False, "general_notes": ""},
        ],
        "shift_slots": [{"id": "morning", "label": "בוקר", "time": "06:00-14:00"}],
        "coverage": {},
        "weeks": {},
        "general_instructions": [],
    }
    monkeypatch.setattr(roster_render, "load_roster", lambda: roster)
    monkeypatch.setattr(
        roster_render, "get_week",
        lambda r, s: {"assignments": {}, "weekly_notes": {}, "unfilled": [], "conflicts": []},
    )
    text = agent_tools._render_roster_snapshot()
    assert "עובד א" in text  # active, no notes — used to be invisible
    assert "עובד ב" in text
    assert "עובד ג" not in text  # inactive — correctly still excluded


def test_get_roster_exposes_coverage_and_findings(monkeypatch):
    roster = {
        "workers": [{"id": "w_a", "name": "עובד א", "active": True, "general_notes": ""}],
        "shift_slots": [{"id": "morning", "label": "בוקר", "time": "06:00-14:00"}],
        "coverage": {"0": [{"slot": "morning", "count": 2}]},
        "weeks": {}, "general_instructions": [],
    }
    monkeypatch.setattr(roster_render, "load_roster", lambda: roster)
    monkeypatch.setattr(roster_render, "get_week", lambda r, s: {
        "assignments": {}, "weekly_notes": {"w_a": "לא זמין בבקרים"},
        "unfilled": [{"weekday": "שני", "slot": "morning", "required": 2, "filled": 1}],
        "conflicts": [{"worker_id": "w_a", "date": "2026-08-03", "slot": "morning"}],
    })
    text = agent_tools._render_roster_snapshot()
    assert "בוקר: 2" in text  # coverage requirement, human label not raw slot id
    assert "לא זמין בבקרים" in text and "עובד א" in text  # weekly note attributed to a name
    findings_lines = [l for l in text.splitlines() if "לא מכוסה" in l or "התנגשות" in l]
    assert findings_lines, "expected unfilled/conflict findings lines in the output"
    # slot id never shown raw in the findings text specifically — the
    # tool-parameter id=label mapping line elsewhere is deliberate and
    # explicitly marked "tool-parameter only, never say this in chat".
    assert not any("morning" in l for l in findings_lines)
    assert any("בוקר" in l for l in findings_lines)


def test_get_schedule_exposes_events_separate_announcements_and_anchor():
    """The agent could WRITE these categories (schedule_day_entry_set) but
    not read any of them back — it was authoring a schedule it couldn't
    see, which is backwards."""
    month = {
        "hebrew_month": "אוגוסט", "year": 2026, "start_date": "2026-08-01", "end_date": "2026-08-31",
        "weekly_defaults": {
            "0": {
                "pool": "06:00-22:00", "gym": "06:00-22:00",
                "events": [{"label": "אירובי מים", "time": "07:00-07:45"}],
                "separate": [], "separate_b": None, "announcements": None,
            },
        },
        "exceptions": {},
        "alternation_anchor": "2026-08-02",
    }
    text = agent_context._render_one_month("בדיקה", month)
    assert "אירובי מים" in text and "07:00-07:45" in text
    assert "רחצה נפרדת: אין" in text  # explicit [] surfaced as a real negative, not silently omitted
    assert "2026-08-02" in text  # alternation_anchor now surfaced


if __name__ == "__main__":
    import sys

    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
