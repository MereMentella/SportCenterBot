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
_TAB_CACHE_TTL_SECONDS = 3600

HEBREW_MONTHS = [
    "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
    "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
]


def _resolve_tab(service):
    """Picks the tab to append to, mirroring the real פניות ציבור file's
    tab-per-month convention. Priority: explicit COMPLAINTS_SHEET_TAB if it
    exists on the spreadsheet → the current Hebrew month's tab (tolerating the
    file's naming drift, e.g. 'יולי 26' vs 'יולי 2026') → create a new tab for
    the current month, with the header row, if neither exists.
    Cached per process for _TAB_CACHE_TTL_SECONDS (a month rollover shouldn't
    need a process restart to pick up the new month's tab); raises on API
    failure so log_complaint() falls back to the local JSONL.

    Deliberately does NOT fall back to "the last tab" anymore — that silently
    dumped complaints into whatever sheet happened to be last (which is how
    a stray dev tab absorbed real complaint data during testing). A missing
    month tab now gets created on demand instead of complaints landing
    somewhere unexpected."""
    global _resolved_tab, _resolved_tab_at
    if _resolved_tab and _resolved_tab_at and (time.time() - _resolved_tab_at) < _TAB_CACHE_TTL_SECONDS:
        return _resolved_tab

    meta = service.spreadsheets().get(spreadsheetId=COMPLAINTS_SHEET_ID).execute()
    titles = [s["properties"]["title"] for s in meta["sheets"]]

    if COMPLAINTS_SHEET_TAB and COMPLAINTS_SHEET_TAB in titles:
        _resolved_tab = COMPLAINTS_SHEET_TAB
        _resolved_tab_at = time.time()
        return _resolved_tab

    now = datetime.datetime.now()
    month = HEBREW_MONTHS[now.month - 1]
    year_variants = (str(now.year), str(now.year % 100))
    for title in titles:
        t = title.strip()
        if t.startswith(month) and t[len(month):].strip() in year_variants:
            _resolved_tab = title
            _resolved_tab_at = time.time()
            return _resolved_tab

    new_title = f"{month} {now.year % 100}"
    _create_month_tab(service, new_title)
    _resolved_tab = new_title
    _resolved_tab_at = time.time()
    return _resolved_tab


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
    "details", "topic", "assigned_date", "handled_by", "resolution", "resolved_date",
]

# COLUMN_KEYS is positionally A→K — derive letters from it so the column
# layout has exactly one source of truth (previously update_complaint()
# hardcoded H/I/J/K separately from this list).
_COLUMN_LETTER = {key: chr(ord("A") + i) for i, key in enumerate(COLUMN_KEYS)}


def get_complaints():
    """Reads the current tab's rows into dicts keyed by COLUMN_KEYS, each carrying
    its real 1-indexed sheet row number (row 1 is the header) so a PATCH can write
    back to the exact same row. Raises on any failure — the caller decides how to
    surface that (unlike log_complaint, there's no local-file fallback to read from
    reliably, since a failed write there is possible mid-append)."""
    service = _get_service()
    tab = _resolve_tab(service)
    result = service.spreadsheets().values().get(
        spreadsheetId=COMPLAINTS_SHEET_ID, range=f"'{tab}'!A2:K1000"
    ).execute()
    rows = result.get("values", [])
    complaints = []
    for i, row in enumerate(rows):
        padded = row + [""] * (len(COLUMN_KEYS) - len(row))
        record = dict(zip(COLUMN_KEYS, padded))
        if not any(record.values()):
            continue
        record["row"] = i + 2
        complaints.append(record)
    return complaints


def update_complaint(row, *, handled_by=None, resolution=None, resolved_date=None,
                      assigned_date=None, details=None, topic=None):
    """Writes back into one existing row of the פניות ציבור sheet. Only the
    columns passed as keyword args are touched — everything else in the row
    is left alone. "" is a legal value (e.g. clearing resolution/resolved_date
    to reopen a complaint); only None is treated as "don't touch this column".

    row must be a real 1-indexed data row (2..1000, matching the A2:K1000
    range get_complaints() reads) — row 1 is the Hebrew header row."""
    if not isinstance(row, int) or not (2 <= row <= 1000):
        raise ValueError(f"row must be an int in [2, 1000] (got {row!r}) — row 1 is the header")

    fields = {
        "assigned_date": assigned_date,
        "handled_by": handled_by,
        "resolution": resolution,
        "resolved_date": resolved_date,
        "details": details,
        "topic": topic,
    }

    service = _get_service()
    tab = _resolve_tab(service)
    updates = [
        (f"'{tab}'!{_COLUMN_LETTER[key]}{row}", value)
        for key, value in fields.items()
        if value is not None
    ]
    if not updates:
        return
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=COMPLAINTS_SHEET_ID,
        body={
            "valueInputOption": "USER_ENTERED",
            "data": [{"range": rng, "values": [[val]]} for rng, val in updates],
        },
    ).execute()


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
    if log_category not in ('חד"כ', "בריכה", "אחר"):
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
            service.spreadsheets().values().append(
                spreadsheetId=COMPLAINTS_SHEET_ID,
                range=f"'{tab}'!A:K",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": [row]},
            ).execute()
            return True, "Logged to Sheets"
        except Exception as e:
            last_error = e
            if attempt < MAX_RETRIES:
                time.sleep(1.5 * (attempt + 1))

    _append_fallback(row)
    return False, f"Sheets write failed after {MAX_RETRIES + 1} attempts ({last_error}); saved locally to complaints_fallback.jsonl"
