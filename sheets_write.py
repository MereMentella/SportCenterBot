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
