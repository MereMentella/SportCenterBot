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

HEBREW_MONTHS = [
    "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
    "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
]


def _resolve_tab(service):
    """Picks the tab to append to, mirroring the real פניות ציבור file's
    tab-per-month convention. Priority: explicit COMPLAINTS_SHEET_TAB if it
    exists on the spreadsheet → the current Hebrew month's tab (tolerating the
    file's naming drift, e.g. 'יולי 26' vs 'יולי 2026') → the last tab.
    Cached per process; raises on API failure so log_complaint() falls back
    to the local JSONL."""
    global _resolved_tab
    if _resolved_tab:
        return _resolved_tab

    meta = service.spreadsheets().get(spreadsheetId=COMPLAINTS_SHEET_ID).execute()
    titles = [s["properties"]["title"] for s in meta["sheets"]]

    if COMPLAINTS_SHEET_TAB and COMPLAINTS_SHEET_TAB in titles:
        _resolved_tab = COMPLAINTS_SHEET_TAB
        return _resolved_tab

    now = datetime.datetime.now()
    month = HEBREW_MONTHS[now.month - 1]
    year_variants = (str(now.year), str(now.year % 100))
    for title in titles:
        t = title.strip()
        if t.startswith(month) and t[len(month):].strip() in year_variants:
            _resolved_tab = title
            return _resolved_tab

    _resolved_tab = titles[-1]
    return _resolved_tab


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


def update_complaint(row, handled_by=None, resolution=None, resolved_date=None, assigned_date=None):
    """Writes back into the resolution columns (H-K) of one existing row —
    the same columns a human filling out the פניות ציבור form by hand would use.
    Only the columns passed are touched; the rest of the row is left alone."""
    service = _get_service()
    tab = _resolve_tab(service)
    updates = []
    if assigned_date is not None:
        updates.append((f"'{tab}'!H{row}", assigned_date))
    if handled_by is not None:
        updates.append((f"'{tab}'!I{row}", handled_by))
    if resolution is not None:
        updates.append((f"'{tab}'!J{row}", resolution))
    if resolved_date is not None:
        updates.append((f"'{tab}'!K{row}", resolved_date))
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
):
    """
    Appends one row, shaped like the real פניות ציבור form, to the Complaints
    sheet. Returns (ok: bool, detail: str) — ok=False still means the complaint
    was saved, just to the local fallback file rather than Sheets, so the
    caller can surface a "saved, but..." note.

    `category` is the bot's internal 7-way category (kept for the fallback
    log); the sheet's תחום column uses `log_category` (חד"כ/בריכה/אחר),
    falling back to a mapping from `category` if the model didn't set it.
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
        BOT_AUTHOR,                                 # שם הקופאי\המטפל — always the bot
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
