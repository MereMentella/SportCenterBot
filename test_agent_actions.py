"""
test_agent_actions.py

Pure unit tests over agent_actions.py's validate()/preview()/apply() — no
LLM call, no network, runs in under a second. This is the only part of the
agent design that can silently rot as actions are added, so it's the one
piece worth a real regression suite (mirrors the test_rule_bot.py precedent
for L1). Uses temp copies of the real data files so a test run never
touches the actual KB/notices/schedule on disk.
"""

import json
import os
import shutil
import tempfile

import pytest

import agent_actions
import kb_render
import notices_render
import schedule_render


def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_json(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


@pytest.fixture
def sandbox(monkeypatch):
    """Redirects kb_render/notices_render/schedule_render at fresh temp
    copies of the real data files, so tests can freely write without
    touching the actual app data.

    IMPORTANT: this replaces the load_*/save_* FUNCTIONS themselves, not
    just the module-level path constants. kb_render.load_kb(path=KB_JSON)
    (and the equivalent in notices_render/schedule_render) binds its default
    argument to KB_JSON's value at function-definition time — monkeypatching
    the module constant afterwards does not change an already-bound default,
    and agent_actions.py's own apply() functions call load_kb()/save_kb(kb)
    with no path argument at all. Replacing the callables is the only
    redirect that actually takes effect for those internal calls.
    render_all()/render_special_instructions() are no-op'd here since their
    only effect (writing knowledge_base/*.txt) isn't asserted on by any test
    below — only the JSON data files are."""
    tmp = tempfile.mkdtemp()
    kb_path = os.path.join(tmp, "kb.json")
    notices_path = os.path.join(tmp, "notices.json")
    schedule_path = os.path.join(tmp, "schedule.json")

    real_data_dir = os.path.join(os.path.dirname(__file__), "data")
    shutil.copy(os.path.join(real_data_dir, "kb.json"), kb_path)
    shutil.copy(os.path.join(real_data_dir, "notices.json"), notices_path)
    shutil.copy(os.path.join(real_data_dir, "schedule.json"), schedule_path)

    monkeypatch.setattr(kb_render, "load_kb", lambda path=kb_path: _load_json(path))
    monkeypatch.setattr(kb_render, "save_kb", lambda kb, path=kb_path: _save_json(kb, path))
    monkeypatch.setattr(kb_render, "render_all", lambda **kwargs: [])

    monkeypatch.setattr(notices_render, "load_notices", lambda path=notices_path: _load_json(path)["notices"])
    monkeypatch.setattr(notices_render, "save_notices", lambda notices, path=notices_path: _save_json({"notices": notices}, path))
    monkeypatch.setattr(notices_render, "render_special_instructions", lambda **kwargs: None)

    monkeypatch.setattr(schedule_render, "load_schedule", lambda path=schedule_path: _load_json(path))
    monkeypatch.setattr(schedule_render, "save_schedule", lambda schedule, path=schedule_path: _save_json(schedule, path))

    yield tmp
    shutil.rmtree(tmp, ignore_errors=True)


def action(action_id):
    return agent_actions.ACTIONS[action_id]


# ---------- Sandbox isolation itself (this exact class of bug already
# corrupted real data once during development — see the fixture's docstring) ----------

def test_sandbox_does_not_touch_real_data_files(sandbox):
    real_data_dir = os.path.join(os.path.dirname(__file__), "data")
    real_kb_path = os.path.join(real_data_dir, "kb.json")
    real_notices_path = os.path.join(real_data_dir, "notices.json")

    with open(real_kb_path, encoding="utf-8") as f:
        kb_before = f.read()
    with open(real_notices_path, encoding="utf-8") as f:
        notices_before = f.read()

    # Exercise apply() paths that write — the exact calls that leaked before.
    items = _kb_price_items()
    a = agent_actions.ACTIONS["kb_price_set"]
    resolved = a.validate({"item_index": items[0]["index"], "price": "999999"}, (items, None))
    a.apply(resolved)

    notice_a = agent_actions.ACTIONS["notice_create"]
    notice_a.apply(notice_a.validate({"text": "should never reach the real file"}, ([], None)))

    with open(real_kb_path, encoding="utf-8") as f:
        kb_after = f.read()
    with open(real_notices_path, encoding="utf-8") as f:
        notices_after = f.read()

    assert kb_before == kb_after, "kb_price_set leaked into the real data/kb.json"
    assert notices_before == notices_after, "notice_create leaked into the real data/notices.json"


# ---------- Registry shape ----------

def test_registry_sections_valid():
    allowed = {"kb", "complaints", "referrals", "hours", "special"}
    for a in agent_actions.ACTIONS.values():
        assert a.section in allowed, f"{a.id} has invalid section {a.section!r}"


def test_registry_ids_unique():
    ids = [a.id for a in agent_actions.ACTIONS.values()]
    assert len(ids) == len(set(ids))


def test_registry_every_action_has_example():
    for a in agent_actions.ACTIONS.values():
        assert len(a.examples) >= 1, f"{a.id} has no examples"


# ---------- notice_create ----------

def test_notice_create_validate_requires_text():
    a = action("notice_create")
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"text": ""}, (notices_render.load_notices(), None))


def test_notice_create_defaults_priority(sandbox):
    a = action("notice_create")
    ctx = ([], None)
    resolved = a.validate({"text": "משהו"}, ctx)
    assert resolved["priority"] == "normal"


def test_notice_create_apply_appends(sandbox):
    a = action("notice_create")
    resolved = a.validate({"text": "בדיקה", "priority": "high"}, ([], None))
    a.apply(resolved)
    notices = notices_render.load_notices()
    assert any(n["text"] == "בדיקה" and n["active"] for n in notices)


# ---------- notice_set_active / notice_delete / notice_update_text ----------

def test_notice_set_active_rejects_out_of_range_index(sandbox):
    a = action("notice_set_active")
    entries = notices_render.load_notices()
    ctx = ([{"index": i, **n} for i, n in enumerate(entries)], None)
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"notice_index": 999, "active": False}, ctx)


def test_notice_set_active_rejects_index_not_in_allowed_set():
    """Shortlisted contexts must reject an index the model was never shown,
    not merely one that's technically in range."""
    a = action("notice_set_active")
    entries = [{"index": 0, "id": "x", "active": True, "priority": "normal", "text": "t"}]
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"notice_index": 0, "active": False}, (entries, set()))  # 0 not in allowed set


def test_notice_set_active_apply_toggles(sandbox):
    a = action("notice_set_active")
    entries = notices_render.load_notices()
    ctx_entries = [{"index": i, **n} for i, n in enumerate(entries)]
    resolved = a.validate({"notice_index": 0, "active": False}, (ctx_entries, None))
    a.apply(resolved)
    updated = notices_render.load_notices()
    assert updated[0]["active"] is False


def test_notice_delete_apply_removes(sandbox):
    a = action("notice_delete")
    entries = notices_render.load_notices()
    ctx_entries = [{"index": i, **n} for i, n in enumerate(entries)]
    before_count = len(entries)
    resolved = a.validate({"notice_index": 0}, (ctx_entries, None))
    a.apply(resolved)
    assert len(notices_render.load_notices()) == before_count - 1


def test_notice_delete_apply_rejects_already_deleted(sandbox):
    a = action("notice_delete")
    entries = notices_render.load_notices()
    ctx_entries = [{"index": i, **n} for i, n in enumerate(entries)]
    resolved = a.validate({"notice_index": 0}, (ctx_entries, None))
    a.apply(resolved)
    with pytest.raises(ValueError):
        a.apply(resolved)  # already gone — must refuse, not silently no-op


# ---------- kb_price_set ----------

def _kb_price_items():
    import agent_context
    return agent_context.kb_items(kind="price")


def test_kb_price_set_rejects_non_numeric_price(sandbox):
    a = action("kb_price_set")
    items = _kb_price_items()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"item_index": items[0]["index"], "price": "forty"}, (items, None))


def test_kb_price_set_preview_shows_real_before(sandbox):
    a = action("kb_price_set")
    items = _kb_price_items()
    resolved = a.validate({"item_index": items[0]["index"], "price": "999"}, (items, None))
    preview = a.preview(resolved, (items, None))
    assert preview["before"] == items[0]["fingerprint"]
    assert "999" in preview["after"]


def test_kb_price_set_apply_detects_staleness(sandbox):
    a = action("kb_price_set")
    items = _kb_price_items()
    resolved = a.validate({"item_index": items[0]["index"], "price": "999"}, (items, None))
    # Mutate the underlying KB after propose, before apply.
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    item["price"] = "12345"
    kb_render.save_kb(kb)
    with pytest.raises(ValueError):
        a.apply(resolved)


def test_kb_price_set_apply_writes(sandbox):
    a = action("kb_price_set")
    items = _kb_price_items()
    resolved = a.validate({"item_index": items[0]["index"], "price": "999"}, (items, None))
    a.apply(resolved)
    kb = kb_render.load_kb()
    item = kb["topics"][resolved["_topic_idx"]]["sections"][resolved["_section_idx"]]["items"][resolved["_item_idx"]]
    assert item["price"] == "999"


# ---------- kb_hours_set ----------

def test_kb_hours_set_rejects_bad_format(sandbox):
    import agent_context
    a = action("kb_hours_set")
    items = agent_context.kb_items(kind="hours")
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"item_index": items[0]["index"], "value": "six to eight"}, (items, None))


def test_kb_hours_set_accepts_valid_format(sandbox):
    import agent_context
    a = action("kb_hours_set")
    items = agent_context.kb_items(kind="hours")
    resolved = a.validate({"item_index": items[0]["index"], "value": "07:00-19:00"}, (items, None))
    assert resolved["value"] == "07:00-19:00"


# ---------- schedule_day_set ----------

def test_schedule_day_set_rejects_out_of_range_date(sandbox):
    a = action("schedule_day_set")
    ctx = schedule_render.load_schedule()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": "1999-01-01", "closed": True}, ctx)


def test_schedule_day_set_rejects_bad_date_format(sandbox):
    a = action("schedule_day_set")
    ctx = schedule_render.load_schedule()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": "not-a-date"}, ctx)


def test_schedule_day_set_rejects_bad_time_format(sandbox):
    a = action("schedule_day_set")
    ctx = schedule_render.load_schedule()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": ctx["start_date"], "pool": "6am-10pm"}, ctx)


def test_schedule_day_set_apply_is_draft_only(sandbox):
    a = action("schedule_day_set")
    ctx = schedule_render.load_schedule()
    resolved = a.validate({"date": ctx["start_date"], "closed": True, "note": "test"}, ctx)
    assert a.needs_rebuild is False
    a.apply(resolved)
    updated = schedule_render.load_schedule()
    assert updated["exceptions"][ctx["start_date"]]["closed"] is True


# ---------- schedule_weekly_default_set ----------

def test_schedule_weekly_default_set_rejects_bad_weekday_name(sandbox):
    a = action("schedule_weekly_default_set")
    ctx = schedule_render.load_schedule()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"weekday_name": "Someday", "pool": "06:00-20:00"}, ctx)


def test_schedule_weekly_default_set_requires_at_least_one_field(sandbox):
    a = action("schedule_weekly_default_set")
    ctx = schedule_render.load_schedule()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"weekday_name": "ראשון"}, ctx)


# ---------- complaint actions (mocked sheets_write, no network) ----------

@pytest.fixture
def fake_complaints(monkeypatch):
    rows = [
        {"row": 5, "customer_name": "בדיקה", "customer_phone": "050-0000000",
         "topic": "בריכה", "details": "תקלה כלשהי", "resolution": ""},
    ]
    monkeypatch.setattr("sheets_write.get_complaints", lambda: rows)

    calls = []

    def fake_update(row, **kwargs):
        calls.append((row, kwargs))

    monkeypatch.setattr("sheets_write.update_complaint", fake_update)
    return rows, calls


def _complaint_ctx(rows):
    import agent_context
    return agent_context.complaints(open_only=True), None


def test_complaint_resolve_apply_writes_resolution(fake_complaints):
    rows, calls = fake_complaints
    a = action("complaint_resolve")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"complaint_index": 0, "resolution_note": "טופל בטלפון"}, (entries, allowed))
    a.apply(resolved)
    assert calls[-1][0] == 5
    assert calls[-1][1]["resolution"] == "טופל בטלפון"


def test_complaint_apply_detects_staleness(fake_complaints, monkeypatch):
    rows, calls = fake_complaints
    a = action("complaint_resolve")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"complaint_index": 0}, (entries, allowed))
    # Row content changed since propose (customer complained about something else).
    monkeypatch.setattr("sheets_write.get_complaints", lambda: [
        {"row": 5, "customer_name": "בדיקה", "customer_phone": "050-0000000",
         "topic": "בריכה", "details": "תקלה אחרת לגמרי", "resolution": ""},
    ])
    with pytest.raises(ValueError):
        a.apply(resolved)


def test_complaint_edit_details_requires_nonempty_text(fake_complaints):
    rows, calls = fake_complaints
    a = action("complaint_edit_details")
    entries, allowed = _complaint_ctx(rows)
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"complaint_index": 0, "details": "   "}, (entries, allowed))


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
