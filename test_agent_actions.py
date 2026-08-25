"""
test_agent_actions.py

Pure unit tests over agent_actions.py's validate()/preview()/apply() — no
LLM call, no network, runs in under a second. This is the only part of the
agent design that can silently rot as actions are added, so it's the one
piece worth a real regression suite (mirrors the test_rule_bot.py precedent
for L1). Uses temp copies of the real data files so a test run never
touches the actual KB/notices/schedule on disk.
"""

import datetime
import json
import os
import shutil
import tempfile

import pytest

import agent_actions
import kb_render
import notices_render
import roster_render
import schedule_render


def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _future_date_iso(days_ahead=1):
    """A date guaranteed not to trip agent_actions._reject_if_past — the
    roster tests below exercise clear/swap/set logic, not date-boundary
    logic, so they need *some* editable date, not a specific real one (the
    real seed data's own dates all march into the past as days pass)."""
    return (datetime.date.today() + datetime.timedelta(days=days_ahead)).isoformat()


def _seed_worker_notes(worker_id, notes):
    """Writes a worker's general_notes directly into the sandboxed
    roster.json copy, bypassing agent_actions — so a test asserting on the
    "before" state doesn't depend on whatever real staff happened to write
    for that worker in production (which drifts as Itay's own live testing
    edits real seed data, same instinct as _seed_roster_cell above)."""
    roster = roster_render.load_roster()
    workers = [dict(w, general_notes=notes) if w["id"] == worker_id else w for w in roster["workers"]]
    roster = dict(roster, workers=workers)
    roster_render.save_roster(roster)


def _seed_roster_cell(worker_id, date_iso, cell):
    """Writes one assignment directly into the sandboxed roster.json copy,
    bypassing agent_actions — for tests that need a specific pre-existing
    cell on a date that isn't (and, being in the future, can't be) in the
    real seed data. Mirrors agent_actions._roster_cell_set_apply's own
    read-modify-write shape."""
    roster = roster_render.load_roster()
    sunday_iso = roster_render.sunday_of(datetime.date.fromisoformat(date_iso)).isoformat()
    week = roster_render.get_week(roster, sunday_iso)
    days = dict(week["assignments"].get(worker_id, {}))
    days[date_iso] = cell
    week = dict(week)
    week["assignments"] = {**week["assignments"], worker_id: days}
    roster = roster_render.set_week(roster, sunday_iso, week)
    roster_render.save_roster(roster)


def _schedule_ctx():
    """The {"current":.., "next":..} shape every schedule_* action's real
    validate()/preview() expects in production (see agent_actions._ctx_has_
    schedule / _month_for_date, and agent_tools._fresh_context("schedule")
    -> agent_context.schedule_summary(), which builds this same shape).

    Deliberately NOT agent_context.schedule_summary() itself: that function
    calls schedule_render.load_book() with its default (real, unpatched)
    path, so using it here would make these tests depend on whatever the
    real data/schedule.json happens to contain right now — precisely the
    live-data fragility this suite exists to avoid (test_agent_coverage.py
    generalizes this principle). Building the same shape from the
    sandboxed schedule_render.load_schedule() keeps everything scoped to
    the temp copy the `sandbox` fixture set up."""
    month = schedule_render.load_schedule()
    return {"current": month, "next": None}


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
    roster_path = os.path.join(tmp, "roster.json")

    real_data_dir = os.path.join(os.path.dirname(__file__), "data")
    shutil.copy(os.path.join(real_data_dir, "kb.json"), kb_path)
    shutil.copy(os.path.join(real_data_dir, "notices.json"), notices_path)
    shutil.copy(os.path.join(real_data_dir, "schedule.json"), schedule_path)
    shutil.copy(os.path.join(real_data_dir, "roster.json"), roster_path)

    monkeypatch.setattr(kb_render, "load_kb", lambda path=kb_path: _load_json(path))
    monkeypatch.setattr(kb_render, "save_kb", lambda kb, path=kb_path: _save_json(kb, path))
    monkeypatch.setattr(kb_render, "render_all", lambda **kwargs: [])

    monkeypatch.setattr(notices_render, "load_notices", lambda path=notices_path: _load_json(path)["notices"])
    monkeypatch.setattr(notices_render, "save_notices", lambda notices, path=notices_path: _save_json({"notices": notices}, path))
    monkeypatch.setattr(notices_render, "render_special_instructions", lambda **kwargs: None)

    # load_schedule/save_schedule are flat single-month wrappers over the
    # real multi-month "book" shape (schedule_render.load_book/save_book +
    # get_month/set_month) — schedule.json stopped being a flat single-month
    # file a while ago. A naive raw-JSON monkeypatch here (as KB/notices use
    # above) would hand every test the whole book instead of one month's
    # dict, so ctx["current"]["start_date"] etc. would KeyError. Delegate to the real
    # book-level functions instead, only redirecting the path, so this
    # fixture tracks whatever load_schedule's real resolution logic does.
    def _sandboxed_load_schedule(month_key=None, path=schedule_path):
        book = schedule_render.load_book(path)
        if month_key:
            return schedule_render.get_month(book, month_key)
        published = sorted(book.get("published") or [])
        if not published:
            return None
        return schedule_render.get_month(book, published[0])

    def _sandboxed_save_schedule(schedule, path=schedule_path):
        key = schedule_render._month_key(schedule)
        book = schedule_render.load_book(path)
        book = schedule_render.set_month(book, key, schedule)
        schedule_render.save_book(book, path)

    monkeypatch.setattr(schedule_render, "load_schedule", _sandboxed_load_schedule)
    monkeypatch.setattr(schedule_render, "save_schedule", _sandboxed_save_schedule)

    monkeypatch.setattr(roster_render, "load_roster", lambda path=roster_path: roster_render.normalize_roster(_load_json(path)))
    monkeypatch.setattr(roster_render, "save_roster", lambda roster, path=roster_path: _save_json(roster, path))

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
    allowed = {"kb", "complaints", "referrals", "hours", "special", "shifts"}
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


def test_notice_create_apply_appends(sandbox):
    a = action("notice_create")
    resolved = a.validate({"text": "בדיקה"}, ([], None))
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
    entries = [{"index": 0, "id": "x", "active": True, "text": "t"}]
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
    # "before" carries the same content as the real fingerprint, minus the
    # "* "/"." bot-file markers stripped for a human-facing proposal card
    # (see kb_render.strip_item_markers, moved here from agent_actions.py
    # 2026-08-25 so agent_context.render_kb_lines can share it too) — not
    # the raw fingerprint verbatim.
    assert preview["before"] == kb_render.strip_item_markers(items[0]["fingerprint"])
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
    ctx = _schedule_ctx()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": "1999-01-01", "closed": True}, ctx)


def test_schedule_day_set_rejects_bad_date_format(sandbox):
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": "not-a-date"}, ctx)


def test_schedule_day_set_rejects_bad_time_format(sandbox):
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": ctx["current"]["start_date"], "pool": "6am-10pm"}, ctx)


def test_schedule_day_set_apply_is_draft_only(sandbox):
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"date": ctx["current"]["start_date"], "closed": True, "note": "test"}, ctx)
    assert a.needs_rebuild is False
    a.apply(resolved)
    updated = schedule_render.load_schedule()
    assert updated["exceptions"][ctx["current"]["start_date"]]["closed"] is True


def test_schedule_day_set_events_and_separate_apply(sandbox):
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    resolved = a.validate({
        "date": ctx["current"]["start_date"],
        "events": "אימוני שחייה 16:00-22:00; אירובי מים 07:00-07:45",
        "separate": "נשים 13:00-15:00",
    }, ctx)
    a.apply(resolved)
    entry = schedule_render.load_schedule()["exceptions"][ctx["current"]["start_date"]]
    assert entry["events"] == [{"label": "אימוני שחייה", "time": "16:00-22:00"}, {"label": "אירובי מים", "time": "07:00-07:45"}]
    assert entry["separate"] == [{"label": "נשים", "time": "13:00-15:00"}]


def test_schedule_day_set_empty_string_clears_category_explicitly(sandbox):
    """An empty string means "אין רחצה נפרדת" — an explicit negative, not
    "field not touched" (that's what omitting the param entirely means)."""
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"date": ctx["current"]["start_date"], "separate": ""}, ctx)
    assert resolved["separate"] == []
    a.apply(resolved)
    entry = schedule_render.load_schedule()["exceptions"][ctx["current"]["start_date"]]
    assert entry["separate"] == []


def test_schedule_day_set_omitted_field_leaves_category_untouched(sandbox):
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"date": ctx["current"]["start_date"], "pool": "07:00-20:00"}, ctx)
    assert resolved["separate"] is None
    assert resolved["events"] is None


def test_schedule_day_set_note_folds_into_announcements(sandbox):
    """note is a convenience alias — schedule_render only ever reads
    `announcements`, so a plain note must land there, not as a bare `note`
    key the renderer would silently ignore."""
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"date": ctx["current"]["start_date"], "closed": True, "note": "חג"}, ctx)
    a.apply(resolved)
    entry = schedule_render.load_schedule()["exceptions"][ctx["current"]["start_date"]]
    assert entry.get("announcements") == [{"label": "חג"}]
    assert "note" not in entry


def test_schedule_day_set_preview_reflects_new_categories(sandbox):
    a = action("schedule_day_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"date": ctx["current"]["start_date"], "events": "אירובי מים 07:00-07:45"}, ctx)
    preview = a.preview(resolved, ctx)
    assert "אירובי מים" in preview["after"]
    assert "07:00-07:45" in preview["after"]


# ---------- schedule_weekly_default_set ----------

def test_schedule_weekly_default_set_rejects_bad_weekday_name(sandbox):
    a = action("schedule_weekly_default_set")
    ctx = _schedule_ctx()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"weekday_name": "Someday", "pool": "06:00-20:00"}, ctx)


def test_schedule_weekly_default_set_requires_at_least_one_field(sandbox):
    a = action("schedule_weekly_default_set")
    ctx = _schedule_ctx()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"weekday_name": "ראשון"}, ctx)


def test_schedule_weekly_default_set_accepts_events_only():
    """A weekly default update naming only a recurring event, no pool/gym
    hours, must be accepted — this is exactly the "every Monday there's
    water aerobics" case, which has no hours to set at all."""
    a = action("schedule_weekly_default_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"weekday_name": "שני", "events": "אירובי מים 07:00-07:45"}, ctx)
    assert resolved["events"] == [{"label": "אירובי מים", "time": "07:00-07:45"}]


def test_schedule_weekly_default_set_events_apply(sandbox):
    a = action("schedule_weekly_default_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"weekday_name": "שני", "events": "אירובי מים 07:00-07:45"}, ctx)
    a.apply(resolved)
    entry = schedule_render.load_schedule()["weekly_defaults"]["0"]
    assert entry["events"] == [{"label": "אירובי מים", "time": "07:00-07:45"}]


# ---------- schedule_day_entry_set ----------

def test_schedule_day_entry_set_rejects_unknown_category():
    a = action("schedule_day_entry_set")
    ctx = _schedule_ctx()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"date": ctx["current"]["start_date"], "category": "משהו אחר", "entries": "x"}, ctx)


def test_schedule_day_entry_set_apply_writes_only_that_category(sandbox):
    a = action("schedule_day_entry_set")
    ctx = _schedule_ctx()
    resolved = a.validate(
        {"date": ctx["current"]["start_date"], "category": "אירועים", "entries": "אימוני שחייה 16:00-22:00"}, ctx
    )
    a.apply(resolved)
    entry = schedule_render.load_schedule()["exceptions"][ctx["current"]["start_date"]]
    assert entry["events"] == [{"label": "אימוני שחייה", "time": "16:00-22:00"}]
    # schedule_render.normalize_schedule's v2 contract always fills every
    # LIST_KEYS entry, using None (not key-absence) for "not set here" — so
    # "only that category was written" means the others are None, not gone.
    assert entry.get("separate") is None and entry.get("announcements") is None


def test_schedule_day_entry_set_empty_entries_clears_category(sandbox):
    a = action("schedule_day_entry_set")
    ctx = _schedule_ctx()
    resolved = a.validate({"date": ctx["current"]["start_date"], "category": "רחצה נפרדת", "entries": ""}, ctx)
    assert resolved["entries"] == []
    a.apply(resolved)
    entry = schedule_render.load_schedule()["exceptions"][ctx["current"]["start_date"]]
    assert entry["separate"] == []


def test_schedule_day_entry_set_rejects_on_closed_day(sandbox):
    a = action("schedule_day_entry_set")
    ctx = _schedule_ctx()
    day_a = action("schedule_day_set")
    day_a.apply(day_a.validate({"date": ctx["current"]["start_date"], "closed": True}, ctx))
    with pytest.raises(ValueError):
        a.apply(a.validate({"date": ctx["current"]["start_date"], "category": "אירועים", "entries": "x 10:00-11:00"}, ctx))


# ---------- complaint actions (mocked sheets_write, no network) ----------

@pytest.fixture
def fake_complaints(monkeypatch):
    rows = [
        {"row": 5, "customer_name": "בדיקה", "customer_phone": "050-0000000",
         "topic": "בריכה", "details": "תקלה כלשהי", "resolution": "",
         "month_tab": "אוגוסט 26", "month_key": "2026-08"},
    ]
    # agent_context.complaints() now draws from get_all_complaints() (every
    # month, not just the current tab — see its docstring); apply-time
    # staleness rechecks still go through get_complaints(tab=...) for one
    # specific tab, which is why both are mocked here.
    monkeypatch.setattr("sheets_write.get_all_complaints", lambda: rows)
    monkeypatch.setattr("sheets_write.get_complaints", lambda tab=None: rows)

    calls = []

    def fake_update(row, **kwargs):
        calls.append((row, kwargs))

    monkeypatch.setattr("sheets_write.update_complaint", fake_update)
    return rows, calls


def _complaint_ctx(rows):
    """allowed is a real set of every entry's index — matches what
    _run_search_complaints actually builds in production (agent_tools.py's
    _merge_shown), not None. _pick_by_index (used by every bulk complaint
    action since 2026-08-25) has no None-shortcut the old single-index
    _require_index had, so a test ctx must look like the real thing."""
    import agent_context
    entries = agent_context.complaints(open_only=True)
    return entries, {e["index"] for e in entries}


def test_complaint_resolve_apply_writes_resolution(fake_complaints):
    rows, calls = fake_complaints
    a = action("complaint_resolve")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"indices": "0", "customer_name": "בדיקה", "resolution_note": "טופל בטלפון"}, (entries, allowed))
    a.apply(resolved)
    assert calls[-1][0] == 5
    assert calls[-1][1]["resolution"] == "טופל בטלפון"


def test_complaint_resolve_bulk_writes_every_target(fake_complaints):
    """Regression guard for the batch shape itself — a CSV of indices must
    write every one of them, not just the first."""
    rows, calls = fake_complaints
    # fake_complaints seeds only one open row; add a second so bulk has
    # something real to iterate over.
    rows.append({
        "row": 6, "customer_name": "בדיקה שנייה", "customer_phone": "050-1111111",
        "topic": "בריכה", "details": "תקלה נוספת", "resolution": "",
        "month_tab": "אוגוסט 26", "month_key": "2026-08",
    })
    a = action("complaint_resolve")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"indices": "0,1", "resolution_note": "טופל"}, (entries, allowed))
    a.apply(resolved)
    written_rows = {c[0] for c in calls}
    assert written_rows == {5, 6}


def test_complaint_update_writes_assigned_to_not_a_date(fake_complaints):
    """assigned_to holds a name (who it was passed to) — repurposed 08-16
    from a date column that duplicated date_raised. Regression guard against
    silently reverting to a timestamp stamp."""
    rows, calls = fake_complaints
    a = action("complaint_update")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"indices": "0", "customer_name": "בדיקה", "assigned_to": "רונית"}, (entries, allowed))
    a.apply(resolved)
    assert calls[-1][0] == 5
    assert calls[-1][1]["assigned_to"] == "רונית"
    assert "assigned_date" not in calls[-1][1]


def test_complaint_update_reopens_via_empty_resolution(fake_complaints):
    """resolution="" is an explicit clear (reopen), distinct from omitting
    the field entirely (leave untouched) — same None-vs-"" convention the
    schedule actions already use."""
    rows, calls = fake_complaints
    a = action("complaint_update")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"indices": "0", "customer_name": "בדיקה", "resolution": ""}, (entries, allowed))
    assert resolved["fields"] == {"resolution": ""}
    a.apply(resolved)
    assert calls[-1][1]["resolution"] == ""


def test_complaint_update_requires_at_least_one_field(fake_complaints):
    rows, calls = fake_complaints
    a = action("complaint_update")
    entries, allowed = _complaint_ctx(rows)
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"indices": "0", "customer_name": "בדיקה"}, (entries, allowed))


def test_complaint_resolve_rejects_name_mismatch(fake_complaints):
    """The core guard against the misrouting hazard: an index that's
    technically 'allowed' (it was shown to the model) but paired with a
    name that doesn't match the actual row must still be rejected."""
    rows, calls = fake_complaints
    a = action("complaint_resolve")
    entries, allowed = _complaint_ctx(rows)
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"indices": "0", "customer_name": "מישהו אחר לגמרי"}, (entries, allowed))


def test_complaint_apply_detects_staleness(fake_complaints, monkeypatch):
    rows, calls = fake_complaints
    a = action("complaint_resolve")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"indices": "0", "customer_name": "בדיקה"}, (entries, allowed))
    # Row content changed since propose (customer complained about something else).
    monkeypatch.setattr("sheets_write.get_complaints", lambda tab=None: [
        {"row": 5, "customer_name": "בדיקה", "customer_phone": "050-0000000",
         "topic": "בריכה", "details": "תקלה אחרת לגמרי", "resolution": "",
         "month_tab": "אוגוסט 26", "month_key": "2026-08"},
    ])
    with pytest.raises(ValueError):
        a.apply(resolved)


def test_complaint_delete_requires_name_for_single_row(fake_complaints):
    rows, calls = fake_complaints
    a = action("complaint_delete")
    entries, allowed = _complaint_ctx(rows)
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"indices": "0"}, (entries, allowed))


def test_complaint_delete_apply_descending_row_order_within_tab(monkeypatch):
    """The row-shift landmine: deleteDimension shifts every row below the
    deleted one up by one, so a batch delete must go highest-row-first
    within a tab or the second delete targets the wrong row."""
    rows = [
        {"row": 5, "customer_name": "א", "customer_phone": "050", "topic": "בריכה",
         "details": "x", "resolution": "", "month_tab": "אוגוסט 26", "month_key": "2026-08"},
        {"row": 8, "customer_name": "ב", "customer_phone": "051", "topic": "בריכה",
         "details": "y", "resolution": "", "month_tab": "אוגוסט 26", "month_key": "2026-08"},
    ]
    monkeypatch.setattr("sheets_write.get_all_complaints", lambda: rows)
    monkeypatch.setattr("sheets_write.get_complaints", lambda tab=None: rows)
    deleted = []
    monkeypatch.setattr("sheets_write.delete_complaint_row", lambda tab, row: deleted.append(row))
    monkeypatch.setattr("complaint_colors.load", lambda: {"rules": [], "manual": {}})
    monkeypatch.setattr("complaint_colors.save", lambda data: None)
    monkeypatch.setattr("complaint_colors.shift_after_delete", lambda data, tab, row: None)

    import agent_context
    a = action("complaint_delete")
    entries = agent_context.complaints(open_only=True)
    allowed = {e["index"] for e in entries}
    resolved = a.validate({"indices": "0,1"}, (entries, allowed))
    a.apply(resolved)
    assert deleted == [8, 5]  # highest row first


def test_complaint_update_details_can_be_cleared(fake_complaints):
    """Unlike the old complaint_edit_details (which required non-empty
    text), complaint_update treats every field the same way — an explicit
    empty value is a valid, deliberate clear, consistent across all 10
    editable columns rather than special-casing details."""
    rows, calls = fake_complaints
    a = action("complaint_update")
    entries, allowed = _complaint_ctx(rows)
    resolved = a.validate({"indices": "0", "customer_name": "בדיקה", "details": "   "}, (entries, allowed))
    assert resolved["fields"]["details"] == ""


# ---------- complaint_create ----------

def test_complaint_create_requires_valid_phone():
    a = action("complaint_create")
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"customer_name": "יוסי", "customer_phone": "123", "details": "רוצה לבטל מנוי"}, None)


def test_complaint_create_preview_shows_no_existing_row():
    a = action("complaint_create")
    resolved = a.validate(
        {"customer_name": "יוסי כהן", "customer_phone": "054-1234567", "details": "רוצה לבטל מנוי"}, None
    )
    preview = a.preview(resolved, None)
    assert "אין פנייה כזו" in preview["before"]
    assert "יוסי כהן" in preview["after"]


def test_complaint_create_apply_calls_create_complaint(monkeypatch):
    """2026-08-25: switched from sheets_write.log_complaint (member-bot
    auto-logging path) to sheets_write.create_complaint — the same
    function the staff UI's create/duplicate dialogs already call
    (app.py's POST /api/complaints), so the agent's create action gets
    date/logged_by/assigned_to for free, matching what a human can do."""
    a = action("complaint_create")
    resolved = a.validate(
        {"customer_name": "יוסי כהן", "customer_phone": "054-1234567", "details": "רוצה לבטל מנוי"}, None
    )
    monkeypatch.setattr("sheets_write.get_complaints", lambda: [])
    calls = []
    monkeypatch.setattr(
        "sheets_write.create_complaint",
        lambda target, **kwargs: (calls.append((target, kwargs)), {"month_key": "2026-08", "month_tab": "אוגוסט 26", "row": 9})[1],
    )
    result = a.apply(resolved)
    assert result["logged"] is True
    assert result["row"] == 9
    assert calls[0][1]["logged_by"] == "קבלה"
    assert calls[0][1]["customer_name"] == "יוסי כהן"


def test_complaint_create_defaults_to_todays_date(monkeypatch):
    a = action("complaint_create")
    resolved = a.validate(
        {"customer_name": "יוסי כהן", "customer_phone": "054-1234567", "details": "רוצה לבטל מנוי"}, None
    )
    assert resolved["date"] == datetime.date.today().isoformat()


def test_complaint_create_accepts_explicit_date_and_assigned_to(monkeypatch):
    a = action("complaint_create")
    resolved = a.validate({
        "customer_name": "יוסי כהן", "details": "רוצה לבטל מנוי",
        "date": "2026-09-15", "assigned_to": "ברוך",
    }, None)
    assert resolved["date"] == "2026-09-15"
    assert resolved["assigned_to"] == "ברוך"
    assert resolved["customer_phone"] == ""  # optional now, matching the UI


def test_complaint_create_apply_raises_on_sheets_failure(monkeypatch):
    """Never report success on a failed write — apply() must raise so the
    UI shows a failure, not a false 'logged' confirmation."""
    a = action("complaint_create")
    resolved = a.validate(
        {"customer_name": "יוסי כהן", "customer_phone": "054-1234567", "details": "רוצה לבטל מנוי"}, None
    )
    monkeypatch.setattr("sheets_write.get_complaints", lambda: [])

    def _raise(target, **kwargs):
        raise RuntimeError("network error")

    monkeypatch.setattr("sheets_write.create_complaint", _raise)
    with pytest.raises(RuntimeError):
        a.apply(resolved)


def test_complaint_create_apply_rejects_duplicate(monkeypatch):
    a = action("complaint_create")
    resolved = a.validate(
        {"customer_name": "בדיקה", "customer_phone": "054-1234567", "details": "תקלה כלשהי"}, None
    )
    # A row with this exact name+details combination already exists.
    monkeypatch.setattr("sheets_write.get_complaints", lambda: [
        {"row": 5, "customer_name": "בדיקה", "customer_phone": "050-0000000",
         "topic": "בריכה", "details": "תקלה כלשהי", "resolution": ""},
    ])
    with pytest.raises(ValueError):
        a.apply(resolved)


# ---------- complaint_color_rule ----------

def test_complaint_color_rule_matches_on_every_declared_field(fake_complaints):
    """Regression test for a real bug found 2026-08-25: COMPLAINT_COLOR_FIELDS
    declares "customer_name"/"customer_id"/"customer_phone", but
    agent_context.complaints() used to emit "name"/"phone" (and never
    customer_id at all) — so _condition_matches's complaint.get(field, "")
    silently returned "" for 3 of the 8 declared fields, matching zero rows
    while the browser's own rule engine (reading the raw API record, where
    customer_name does exist) colored them correctly. Phase 0 fixed this by
    building complaints() entries from sheets_write.COLUMN_KEYS directly —
    this test would have failed (n=0) against the pre-fix shape."""
    rows, _ = fake_complaints
    a = action("complaint_color_rule")
    for field, value in (("customer_name", "בדיקה"), ("customer_phone", "050-0000000")):
        resolved = a.validate(
            {"field": field, "op": "contains", "value": value,
             "color": "orange", "label": "בדיקה", "scope": "all_visible"},
            None,
        )
        assert len(resolved["matches"]) == 1, f"field={field!r} matched {len(resolved['matches'])} rows, expected 1"
        preview = a.preview(resolved, None)
        assert "לא נמצאו פניות תואמות" not in "".join(preview["warnings"])


# ---------- roster_cell_set / roster_cell_clear / roster_swap / roster_worker_note_set ----------

def test_roster_cell_set_resolves_slot_and_applies(sandbox):
    date = _future_date_iso()
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_name": "נתן", "date": date, "value": "evening"}, ctx)
    assert resolved["cell"] == {"slot": "evening"}
    preview = a.preview(resolved, ctx)
    assert "evening" not in preview["after"]  # rendered as the resolved time, not the raw slot id
    assert "16:00-22:00" in preview["after"]
    assert a.needs_rebuild is False
    a.apply(resolved)
    updated = roster_render.load_roster()
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(date)).isoformat()
    week = roster_render.get_week(updated, sunday)
    assert week["assignments"]["w_natan"][date] == {"slot": "evening"}


def test_roster_cell_set_free_text_becomes_custom(sandbox):
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_name": "מאיה", "date": _future_date_iso(), "value": "מזנון"}, ctx)
    assert resolved["cell"] == {"custom": "מזנון"}


def test_roster_cell_set_rejects_unknown_worker(sandbox):
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"worker_name": "לא קיים", "date": "2026-08-08", "value": "morning"}, ctx)


def test_roster_cell_set_rejects_bad_date(sandbox):
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"worker_name": "נתן", "date": "not-a-date", "value": "morning"}, ctx)


def test_roster_cell_set_rejects_empty_value(sandbox):
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"worker_name": "נתן", "date": _future_date_iso(), "value": ""}, ctx)


def test_roster_cell_set_rejects_past_date(sandbox):
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"worker_name": "נתן", "date": "2020-01-01", "value": "morning"}, ctx)


def test_roster_cell_set_anchor_shape(sandbox):
    date = _future_date_iso()
    a = action("roster_cell_set")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_name": "נתן", "date": date, "value": "evening"}, ctx)
    preview = a.preview(resolved, ctx)
    assert preview["anchor"] == {"kind": "roster_cell", "worker_id": "w_natan", "date": date}


def test_roster_cell_clear_removes_existing_assignment(sandbox):
    date = _future_date_iso()
    _seed_roster_cell("w_natan", date, {"slot": "morning"})
    a = action("roster_cell_clear")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_name": "נתן", "date": date}, ctx)
    preview = a.preview(resolved, ctx)
    assert "05:45-10:00" in preview["before"]
    a.apply(resolved)
    updated = roster_render.load_roster()
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(date)).isoformat()
    week = roster_render.get_week(updated, sunday)
    assert date not in week["assignments"]["w_natan"]


def test_roster_cell_clear_on_empty_cell_is_idempotent(sandbox):
    # Far enough out that no real seed/live-test data could plausibly exist
    # there yet — the app's own UI never even lets you navigate past next
    # week (Shifts.jsx's minSunday/maxSunday), so this date is guaranteed
    # untouched.
    date = _future_date_iso(days_ahead=120)
    a = action("roster_cell_clear")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_name": "אריאל", "date": date}, ctx)
    preview = a.preview(resolved, ctx)
    assert preview["before"].endswith("—")
    a.apply(resolved)  # should not raise even though there was nothing to remove


def test_roster_swap_exchanges_both_cells(sandbox):
    # Seeded rather than relying on real seed data at a fixed real date —
    # the original hardcoded 2026-08-02 aged into the past and started
    # tripping _reject_if_past; _future_date_iso keeps this test about swap
    # logic, not date-boundary logic (see _future_date_iso's docstring).
    date = _future_date_iso()
    _seed_roster_cell("w_menashe", date, {"slot": "mid"})
    _seed_roster_cell("w_andrea", date, {"slot": "evening"})
    a = action("roster_swap")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_a_name": "מנשה", "worker_b_name": "אנדרה", "date": date}, ctx)
    a.apply(resolved)
    updated = roster_render.load_roster()
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(date)).isoformat()
    week = roster_render.get_week(updated, sunday)
    assert week["assignments"]["w_menashe"][date] == {"slot": "evening"}
    assert week["assignments"]["w_andrea"][date] == {"slot": "mid"}


def test_roster_swap_with_one_empty_side_clears_the_other(sandbox):
    date = _future_date_iso(days_ahead=120)  # אריאל side must be genuinely empty
    _seed_roster_cell("w_natan", date, {"slot": "morning"})
    a = action("roster_swap")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_a_name": "נתן", "worker_b_name": "אריאל", "date": date}, ctx)
    a.apply(resolved)
    updated = roster_render.load_roster()
    sunday = roster_render.sunday_of(datetime.date.fromisoformat(date)).isoformat()
    week = roster_render.get_week(updated, sunday)
    assert date not in week["assignments"]["w_natan"]
    assert week["assignments"]["w_ariel"][date] == {"slot": "morning"}


def test_roster_swap_rejects_same_worker_twice(sandbox):
    a = action("roster_swap")
    ctx = roster_render.load_roster()
    with pytest.raises(agent_actions.AgentValidationError):
        a.validate({"worker_a_name": "נתן", "worker_b_name": "נתן", "date": "2026-08-02"}, ctx)


def test_roster_worker_note_set_replaces_general_notes(sandbox):
    _seed_worker_notes("w_dvir", "")  # explicit empty precondition, not ambient seed data
    a = action("roster_worker_note_set")
    ctx = roster_render.load_roster()
    resolved = a.validate({"worker_name": "דביר", "notes": "מעדיף משמרות בוקר בלבד"}, ctx)
    preview = a.preview(resolved, ctx)
    assert preview["before"].endswith("—")
    assert "מעדיף משמרות בוקר בלבד" in preview["after"]
    a.apply(resolved)
    updated = roster_render.load_roster()
    dvir = next(w for w in updated["workers"] if w["id"] == "w_dvir")
    assert dvir["general_notes"] == "מעדיף משמרות בוקר בלבד"


def test_roster_worker_note_set_does_not_touch_other_workers(sandbox):
    a = action("roster_worker_note_set")
    ctx = roster_render.load_roster()
    itay_before = next(w for w in ctx["workers"] if w["id"] == "w_itay")["general_notes"]
    resolved = a.validate({"worker_name": "דביר", "notes": "עדכון"}, ctx)
    a.apply(resolved)
    updated = roster_render.load_roster()
    itay_after = next(w for w in updated["workers"] if w["id"] == "w_itay")["general_notes"]
    assert itay_after == itay_before


def test_roster_actions_never_need_rebuild(sandbox):
    for action_id in ("roster_cell_set", "roster_cell_clear", "roster_swap", "roster_worker_note_set"):
        assert agent_actions.ACTIONS[action_id].needs_rebuild is False


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
