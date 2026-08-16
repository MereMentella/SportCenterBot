"""
sheets_write.py

Appends complaint rows to a dedicated Google Sheet. Uses the same service
account file as drive_sync.py, but requests the read-write "spreadsheets"
scope instead of drive.readonly — the sheet just needs to be shared with
the service account's email as an Editor, no Drive-wide access required.

Never raises out of log_complaint(): on any failure (missing config, API
error, network issue) it falls back to appending the row to a local JSONL
file so a complaint is never silently lost.
"""

import datetime
import json
import os
import time

# pyrefly: ignore [missing-import]
from google.oauth2 import service_account
# pyrefly: ignore [missing-import]
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

SERVICE_ACCOUNT_FILE = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
COMPLAINTS_SHEET_ID = os.environ.get("COMPLAINTS_SHEET_ID")
COMPLAINTS_SHEET_TAB = os.environ.get("COMPLAINTS_SHEET_TAB", "Complaints")

FALLBACK_FILE = "complaints_fallback.jsonl"
MAX_RETRIES = 2

# Mirrors the real פניות ציבור sheet's column layout exactly (one tab per month,
# 11 columns), so this log can be repointed at — or copy-pasted into — the real
# sheet with no reshaping. Columns 8-11 are filled later by whoever resolves
# the פנייה, so we always leave them empty.
HEADER_ROW = [
    "שם הלקוח",
    "מספר לקוח/ ת.ז",
    "טלפון הלקוח",
    "תאריך הפניה",
    'שם הקופאי\\המטפל',
    "פירוט הפנייה/ תלונה",
    'חד"כ/ בריכה/ אחר',
    "הועברה לטיפול האחראי בתחומו בתאריך",
    'טופל ע"י',
    "אופן הטיפול",
    "תאריך הטיפול",
]

_service = None
_resolved_tab = None
_resolved_tab_at = None
_tabs_cache = None
_tabs_cache_at = None
_TAB_CACHE_TTL_SECONDS = 3600

# batchGet passes each range as a repeated query param; a spreadsheet with
# years of monthly tabs would eventually build a URL long enough to be
# rejected, so reads are chunked.
_BATCH_RANGE_LIMIT = 50

HEBREW_MONTHS = [
    "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
    "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
]

_MONTH_INDEX = {name: i + 1 for i, name in enumerate(HEBREW_MONTHS)}

# The key a pinned COMPLAINTS_SHEET_TAB reports instead of a real year-month.
# The env var defaults to "Complaints" (not empty), so any spreadsheet that
# actually has a tab by that name never uses the month convention at all —
# local dev and any pinned deployment both land here.
PINNED_KEY = "pinned"


def _parse_month_title(title):
    """'יולי 26' / 'יולי 2026' → (2026, 7). Anything else → None.

    Deliberately strict: the suffix must be exactly 2 or 4 digits and nothing
    else, so 'Complaints', 'גיליון1' and 'מרץ 26 עותק' are all rejected rather
    than being offered to staff as browsable months. Same instinct as the
    "never fall back to the last tab" note in _resolve_tab — a stray dev tab
    once absorbed real complaint data, and a loose parser here is the same
    class of mistake."""
    t = (title or "").strip()
    for name, number in _MONTH_INDEX.items():
        if not t.startswith(name):
            continue
        suffix = t[len(name):].strip()
        if not suffix.isdigit():
            continue
        if len(suffix) == 2:
            return 2000 + int(suffix), number
        if len(suffix) == 4:
            return int(suffix), number
    return None


def _is_tab_visible(t, now=None):
    """History doesn't matter operationally — only the current year is
    visible to the app, plus December of the previous year while we're
    still in January (so there's always at least one full past month to
    look back on, even on day 1). Self-maintaining, no stored state, no
    scheduled job: the same tab silently drops out of view the moment the
    year rolls past it. Pinned single-tab mode (see COMPLAINTS_SHEET_TAB)
    is always visible. Applied at read time only — _list_tabs, tab
    creation, and every write path are untouched, so nothing is ever
    deleted from the sheet; a hidden month is still there if opened
    directly in Drive."""
    if t["key"] == PINNED_KEY:
        return True
    now = now or datetime.datetime.now()
    if t["year"] == now.year:
        return True
    return now.month == 1 and t["year"] == now.year - 1 and t["month"] == 12


def _invalidate_tabs_cache():
    global _tabs_cache, _tabs_cache_at
    _tabs_cache = None
    _tabs_cache_at = None


def _list_tabs(service, force=False):
    """Every month tab on the spreadsheet, newest first, as
    {title, sheet_id, year, month, key}.

    Carries the *numeric* sheet_id because deleteDimension only accepts that —
    it will not take a tab title. Cached for _TAB_CACHE_TTL_SECONDS and
    invalidated explicitly whenever a tab is added or a row is deleted; the
    rows themselves are never cached (see get_complaints)."""
    global _tabs_cache, _tabs_cache_at
    if (
        not force
        and _tabs_cache is not None
        and _tabs_cache_at
        and (time.time() - _tabs_cache_at) < _TAB_CACHE_TTL_SECONDS
    ):
        return _tabs_cache

    meta = service.spreadsheets().get(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        fields="sheets.properties(title,sheetId)",
    ).execute()
    props = [s["properties"] for s in meta.get("sheets", [])]

    pinned = next(
        (p for p in props if COMPLAINTS_SHEET_TAB and p["title"] == COMPLAINTS_SHEET_TAB),
        None,
    )
    if pinned is not None:
        tabs = [{
            "title": pinned["title"], "sheet_id": pinned["sheetId"],
            "year": None, "month": None, "key": PINNED_KEY,
        }]
    else:
        tabs = []
        for p in props:
            parsed = _parse_month_title(p["title"])
            if parsed is None:
                continue
            year, month = parsed
            tabs.append({
                "title": p["title"], "sheet_id": p["sheetId"],
                "year": year, "month": month, "key": f"{year:04d}-{month:02d}",
            })
        tabs.sort(key=lambda t: t["key"], reverse=True)

    _tabs_cache = tabs
    _tabs_cache_at = time.time()
    return tabs


def _ensure_month_tab(service, year, month):
    """Returns the title of that month's tab, creating it if it doesn't exist.

    Deliberately does NOT touch _resolved_tab. That separation matters: this is
    reachable from the duplicate path, which can target any month, and writing
    e.g. July's title into _resolved_tab during August would silently repoint
    every subsequent bot-logged complaint at the wrong month for an hour."""
    tabs = _list_tabs(service)
    if tabs and tabs[0]["key"] == PINNED_KEY:
        return tabs[0]["title"]

    key = f"{year:04d}-{month:02d}"
    for t in tabs:
        if t["key"] == key:
            return t["title"]

    title = f"{HEBREW_MONTHS[month - 1]} {year % 100}"
    _create_month_tab(service, title)
    return title


def _tab_for_key(service, key):
    """month_key ('2026-08') → tab title. Raises on an unknown key rather than
    silently falling through to the current month, which would write into the
    wrong sheet."""
    for t in _list_tabs(service):
        if t["key"] == key:
            return t["title"]
    raise ValueError(f"unknown month key {key!r}")


def _key_for_tab(service, tab):
    for t in _list_tabs(service):
        if t["title"] == tab:
            return t["key"]
    parsed = _parse_month_title(tab)
    return f"{parsed[0]:04d}-{parsed[1]:02d}" if parsed else PINNED_KEY


def _resolve_tab(service):
    """The tab for *today* — what the bot appends to and what every existing
    caller gets when it doesn't name a tab. Priority is unchanged: an explicit
    COMPLAINTS_SHEET_TAB that exists on the spreadsheet → the current Hebrew
    month's tab (tolerating 'יולי 26' vs 'יולי 2026') → create it.

    Cached per process for _TAB_CACHE_TTL_SECONDS so a month rollover doesn't
    need a restart; raises on API failure so log_complaint() falls back to the
    local JSONL.

    Deliberately does NOT fall back to "the last tab" — that silently dumped
    complaints into whatever sheet happened to be last, which is how a stray
    dev tab absorbed real complaint data during testing."""
    global _resolved_tab, _resolved_tab_at
    if _resolved_tab and _resolved_tab_at and (time.time() - _resolved_tab_at) < _TAB_CACHE_TTL_SECONDS:
        return _resolved_tab

    now = datetime.datetime.now()
    _resolved_tab = _ensure_month_tab(service, now.year, now.month)
    _resolved_tab_at = time.time()
    return _resolved_tab


def current_tab():
    """Public accessor for today's tab — lets agent_actions record which month a
    proposal was built against without reaching into a private helper."""
    return _resolve_tab(_get_service())


def tab_for_key(key):
    """Public accessor: month_key ('2026-08') -> tab title. Raises on an
    unknown key rather than silently falling through to the current month,
    which would read/write the wrong sheet. Lets app.py resolve a ?month=
    query param without reaching into a private helper."""
    return _tab_for_key(_get_service(), key)


def _create_month_tab(service, title):
    """Creates a new tab for a month that doesn't exist yet, with the real
    פניות ציבור header row already in place, so the first complaint appended
    to it lands in row 2 like every other month — never mistaken for the
    header itself."""
    service.spreadsheets().batchUpdate(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        body={"requests": [{"addSheet": {"properties": {"title": title}}}]},
    ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        range=f"'{title}'!A1:K1",
        valueInputOption="USER_ENTERED",
        body={"values": [HEADER_ROW]},
    ).execute()
    _invalidate_tabs_cache()


def _get_service():
    global _service
    if _service is None:
        creds = service_account.Credentials.from_service_account_file(
            SERVICE_ACCOUNT_FILE, scopes=SCOPES
        )
        _service = build("sheets", "v4", credentials=creds)
    return _service


def _append_fallback(row):
    with open(FALLBACK_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(zip(HEADER_ROW, row)), ensure_ascii=False) + "\n")


# The פניות ציבור form's "who logged it" column (שם הקופאי\המטפל). This bot is
# always the author, so the column is stamped with this constant rather than a
# staff name — reception can see at a glance which rows the bot created.
BOT_AUTHOR = "בוט"


def _format_phone(phone):
    """Normalizes an Israeli phone number to '050-0000000' for the sheet.
    Leaves anything that doesn't look like a 10-digit local number as-is."""
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:]}"
    return phone


COLUMN_KEYS = [
    "customer_name", "customer_id", "customer_phone", "date_raised", "logged_by",
    "details", "topic", "assigned_to", "handled_by", "resolution", "resolved_date",
]

# The sheet's תחום column only ever holds one of these three. One source of
# truth for the whitelist — previously inlined only inside log_complaint().
TOPICS = ('חד"כ', "בריכה", "אחר")

# Columns date_raised decides which tab a row lives in, never a plain field
# write — see update_complaint's docstring. app.py's PATCH action="update"
# uses this to reject it explicitly instead of silently dropping it.
EDITABLE_COLUMN_KEYS = [k for k in COLUMN_KEYS if k != "date_raised"]

# COLUMN_KEYS is positionally A→K — derive letters from it so the column
# layout has exactly one source of truth (previously update_complaint()
# hardcoded H/I/J/K separately from this list).
_COLUMN_LETTER = {key: chr(ord("A") + i) for i, key in enumerate(COLUMN_KEYS)}


def _rows_to_records(rows, tab, key):
    """Shared by get_complaints and get_all_complaints so both parse identically
    — pads to COLUMN_KEYS width, drops fully-blank rows, stamps the real
    1-indexed row number plus which month tab/key the record came from."""
    complaints = []
    for i, row in enumerate(rows):
        padded = row + [""] * (len(COLUMN_KEYS) - len(row))
        record = dict(zip(COLUMN_KEYS, padded))
        if not any(record.values()):
            continue
        record["row"] = i + 2
        record["month_tab"] = tab
        record["month_key"] = key
        complaints.append(record)
    return complaints


def get_complaints(tab=None):
    """Reads one tab's rows into dicts keyed by COLUMN_KEYS, each carrying its
    real 1-indexed sheet row number (row 1 is the header) so a PATCH can write
    back to the exact same row, plus month_tab/month_key identifying which tab
    it came from. tab=None — the default, and every pre-existing caller's
    behavior — reads today's tab. Raises on any failure — the caller decides
    how to surface that (unlike log_complaint, there's no local-file fallback
    to read from reliably, since a failed write there is possible
    mid-append)."""
    service = _get_service()
    resolved_tab = tab or _resolve_tab(service)
    key = _key_for_tab(service, resolved_tab)
    result = service.spreadsheets().values().get(
        spreadsheetId=COMPLAINTS_SHEET_ID, range=f"'{resolved_tab}'!A2:K"
    ).execute()
    return _rows_to_records(result.get("values", []), resolved_tab, key)


def get_all_complaints():
    """Every *visible* month's complaints in one batchGet round-trip, in tab
    order (newest first — see _list_tabs). Backs the all-months dashboard
    view and the agent's search pool: search should be able to find an old
    complaint the same way the staff search bar can, without a per-tab read
    loop. Scoped to _is_tab_visible's current-year window, same as
    list_months() — the agent shouldn't reason over history the UI hides,
    and it also keeps this from ever going back to reading years of tabs on
    every call."""
    service = _get_service()
    tabs = [t for t in _list_tabs(service) if _is_tab_visible(t)]
    if not tabs:
        return []

    all_records = []
    for i in range(0, len(tabs), _BATCH_RANGE_LIMIT):
        chunk = tabs[i:i + _BATCH_RANGE_LIMIT]
        result = service.spreadsheets().values().batchGet(
            spreadsheetId=COMPLAINTS_SHEET_ID,
            ranges=[f"'{t['title']}'!A2:K" for t in chunk],
        ).execute()
        for t, value_range in zip(chunk, result.get("valueRanges", [])):
            all_records.extend(_rows_to_records(value_range.get("values", []), t["title"], t["key"]))
    return all_records


def list_months():
    """Month inventory for GET /api/complaints/months — newest first, each as
    {key, tab, hebrew_month, year, is_current}. Pinned-tab mode (see
    COMPLAINTS_SHEET_TAB) returns exactly one entry. Scoped to
    _is_tab_visible's current-year window — older tabs still exist on the
    sheet, they just don't show up here."""
    service = _get_service()
    tabs = [t for t in _list_tabs(service) if _is_tab_visible(t)]
    current = _resolve_tab(service)
    return [
        {
            "key": t["key"],
            "tab": t["title"],
            "hebrew_month": HEBREW_MONTHS[t["month"] - 1] if t["month"] else None,
            "year": t["year"],
            "is_current": t["title"] == current,
        }
        for t in tabs
    ]


def update_complaint(row, *, tab=None, handled_by=None, resolution=None, resolved_date=None,
                      assigned_to=None, details=None, topic=None,
                      customer_name=None, customer_id=None, customer_phone=None,
                      logged_by=None, raw=False):
    """Writes back into one existing row of the פניות ציבור sheet. Only the
    columns passed as keyword args are touched — everything else in the row
    is left alone. "" is a legal value (e.g. clearing resolution/resolved_date
    to reopen a complaint); only None is treated as "don't touch this column".

    tab=None — the default, and every pre-existing caller's behavior — writes
    to today's tab, so the agent's five actions and the original PATCH
    actions are unaffected by month browsing.

    date_raised is deliberately not an accepted keyword: it's what decides
    which tab a complaint lives in, so "editing" it is duplicate-to-a-new-date
    (a new row via append_complaint), never a write to this row.

    raw=True uses RAW instead of USER_ENTERED, so free-text edits starting
    with '=' or '+'/'-' aren't coerced into spreadsheet formulas — set by the
    new full-field "update" action, which opens all ten columns to arbitrary
    text. Existing single-field callers are left on USER_ENTERED unchanged.

    row must be a real 1-indexed data row (2+, matching the unbounded A2:K
    range get_complaints() reads) — row 1 is the Hebrew header row."""
    if not isinstance(row, int) or row < 2:
        raise ValueError(f"row must be an int >= 2 (got {row!r}) — row 1 is the header")

    fields = {
        "customer_name": customer_name,
        "customer_id": customer_id,
        "customer_phone": customer_phone,
        "logged_by": logged_by,
        "assigned_to": assigned_to,
        "handled_by": handled_by,
        "resolution": resolution,
        "resolved_date": resolved_date,
        "details": details,
        "topic": topic,
    }

    service = _get_service()
    resolved_tab = tab or _resolve_tab(service)
    updates = [
        (f"'{resolved_tab}'!{_COLUMN_LETTER[key]}{row}", value)
        for key, value in fields.items()
        if value is not None
    ]
    if not updates:
        return
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        body={
            "valueInputOption": "RAW" if raw else "USER_ENTERED",
            "data": [{"range": rng, "values": [[val]]} for rng, val in updates],
        },
    ).execute()


def append_complaint(tab, record, service=None):
    """Appends one full complaint row built from `record` (a dict over
    COLUMN_KEYS — missing keys become "") to `tab`, returning the new row's
    real 1-indexed sheet row number, parsed from the API's own echoed range
    rather than assumed. Shared by log_complaint (bot path, always today) and
    the duplicate/create API path (any month)."""
    service = service or _get_service()
    row_values = [record.get(key, "") for key in COLUMN_KEYS]
    result = service.spreadsheets().values().append(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        range=f"'{tab}'!A:K",
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body={"values": [row_values]},
    ).execute()
    updated_range = result["updates"]["updatedRange"]  # e.g. "'אוגוסט 26'!A5:K5"
    cell_ref = updated_range.split("!")[1].split(":")[0]
    return int("".join(c for c in cell_ref if c.isdigit()))


def create_complaint(date, *, customer_name="", customer_id="", customer_phone="",
                      details="", topic="אחר", logged_by=None, assigned_to=""):
    """Creates a brand-new, unresolved complaint row on the tab for `date` (a
    datetime.date/datetime — the only place a year exists, since column D has
    none), creating that month's tab first if it doesn't exist. Backs both
    the duplicate feature (copies who/what, always lands as fresh-open — but
    never assigned_to, see DuplicateDialog's own "prior handling state isn't
    copied" note) and manual creation, where assigned_to is a real optional
    field (08-16: staff can name who a manually-logged complaint is for at
    creation time, not just via a later assign action). Returns
    {month_key, month_tab, row}."""
    if topic not in TOPICS:
        raise ValueError(f"topic must be one of {TOPICS} (got {topic!r})")
    service = _get_service()
    tab = _ensure_month_tab(service, date.year, date.month)
    record = {
        "customer_name": customer_name,
        "customer_id": customer_id,
        "customer_phone": _format_phone(customer_phone),
        "date_raised": date.strftime("%d/%m"),
        "logged_by": logged_by or "קבלה",
        "details": details,
        "topic": topic,
        "assigned_to": assigned_to,
    }
    row = append_complaint(tab, record, service=service)
    return {"month_key": _key_for_tab(service, tab), "month_tab": tab, "row": row}


_DELETED_TAB = "_deleted"
_DELETED_HEADER = ["נמחק בתאריך", "טאב מקורי", "שורה מקורית"] + HEADER_ROW


def _ensure_deleted_tab(service):
    """Creates the hidden audit tab on first use. Not a month tab — its name
    never starts with a Hebrew month, so _parse_month_title excludes it from
    _list_tabs automatically; it never shows up as a browsable month."""
    meta = service.spreadsheets().get(
        spreadsheetId=COMPLAINTS_SHEET_ID, fields="sheets.properties(title)"
    ).execute()
    if any(s["properties"]["title"] == _DELETED_TAB for s in meta.get("sheets", [])):
        return
    service.spreadsheets().batchUpdate(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        body={"requests": [{"addSheet": {"properties": {"title": _DELETED_TAB, "hidden": True}}}]},
    ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        range=f"'{_DELETED_TAB}'!A1:N1",
        valueInputOption="USER_ENTERED",
        body={"values": [_DELETED_HEADER]},
    ).execute()


def delete_complaint_row(tab, row):
    """Removes a row for real via deleteDimension (shifts every row below it
    up by one), after copying its current values into the hidden _deleted
    tab with a timestamp — this is a public-complaints register that staff
    also open directly in Drive, so a delete should look and behave like a
    real delete, but "what happened to that complaint" should stay
    answerable rather than being gone with no trace.

    row must be >= 2 so the Hebrew header can never be deleted."""
    if not isinstance(row, int) or row < 2:
        raise ValueError(f"row must be an int >= 2 (got {row!r}) — row 1 is the header")

    service = _get_service()
    target = next((t for t in _list_tabs(service) if t["title"] == tab), None)
    if target is None:
        raise ValueError(f"unknown tab {tab!r}")

    existing = service.spreadsheets().values().get(
        spreadsheetId=COMPLAINTS_SHEET_ID, range=f"'{tab}'!A{row}:K{row}"
    ).execute()
    values = existing.get("values", [[]])
    row_values = values[0] if values else []
    padded = row_values + [""] * (len(COLUMN_KEYS) - len(row_values))

    _ensure_deleted_tab(service)
    service.spreadsheets().values().append(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        range=f"'{_DELETED_TAB}'!A:N",
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body={"values": [[datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), tab, str(row)] + padded]},
    ).execute()

    service.spreadsheets().batchUpdate(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        body={"requests": [{
            "deleteDimension": {
                "range": {
                    "sheetId": target["sheet_id"],
                    "dimension": "ROWS",
                    "startIndex": row - 1,
                    "endIndex": row,
                }
            }
        }]},
    ).execute()
    _invalidate_tabs_cache()


def log_complaint(
    category,
    summary,
    raw_input,
    bot_reply,
    customer_name="",
    customer_id="",
    customer_phone="",
    log_category="",
    logged_by=None,
):
    """
    Appends one row, shaped like the real פניות ציבור form, to the Complaints
    sheet. Returns (ok: bool, detail: str) — ok=False still means the complaint
    was saved, just to the local fallback file rather than Sheets, so the
    caller can surface a "saved, but..." note.

    `category` is the bot's internal 7-way category (kept for the fallback
    log); the sheet's תחום column uses `log_category` (חד"כ/בריכה/אחר),
    falling back to a mapping from `category` if the model didn't set it.

    `logged_by` overrides the שם הקופאי\\המטפל column, which otherwise always
    reads BOT_AUTHOR ("בוט") — the member-chat path (/ask) never passes this,
    so a bot-logged complaint keeps saying "בוט"; the staff-facing
    complaint_create agent action passes "קבלה" so a manually-logged row
    doesn't misattribute itself to the bot.
    """
    # Whitelist the sheet's 3-way תחום values; models sometimes garble חד"כ
    # (e.g. 'חדכה'), so anything invalid falls back to the internal category.
    if log_category not in TOPICS:
        log_category = {"חדר_כושר": 'חד"כ', "בריכה": "בריכה"}.get(category, "אחר")

    details = summary or raw_input

    row = [
        customer_name,                              # שם הלקוח
        customer_id,                                # מספר לקוח/ ת.ז
        _format_phone(customer_phone),              # טלפון הלקוח
        datetime.datetime.now().strftime("%d/%m"),  # תאריך הפניה (today, automatic)
        logged_by or BOT_AUTHOR,                    # שם הקופאי\המטפל
        details,                                    # פירוט הפנייה/ תלונה
        log_category,                               # חד"כ/ בריכה/ אחר
        "", "", "", "",                             # resolution cols — filled by whoever handles it
    ]

    if not COMPLAINTS_SHEET_ID:
        _append_fallback(row)
        return False, "COMPLAINTS_SHEET_ID not configured — saved locally to complaints_fallback.jsonl"

    if not os.path.exists(SERVICE_ACCOUNT_FILE):
        _append_fallback(row)
        return False, f"{SERVICE_ACCOUNT_FILE} not found — saved locally to complaints_fallback.jsonl"

    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            service = _get_service()
            tab = _resolve_tab(service)
            append_complaint(tab, dict(zip(COLUMN_KEYS, row)), service=service)
            return True, "Logged to Sheets"
        except Exception as e:
            last_error = e
            if attempt < MAX_RETRIES:
                time.sleep(1.5 * (attempt + 1))

    _append_fallback(row)
    return False, f"Sheets write failed after {MAX_RETRIES + 1} attempts ({last_error}); saved locally to complaints_fallback.jsonl"
