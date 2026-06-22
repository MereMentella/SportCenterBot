"""
drive_sync.py

Pulls content from a shared Google Drive folder (Docs + Sheets) into the
local knowledge_base/ folder as plain .txt files. Tracks each file's
modifiedTime so it only re-downloads files that actually changed.
"""

import os
import json
import re
# pyrefly: ignore [missing-import]
from google.oauth2 import service_account
# pyrefly: ignore [missing-import]
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
]

SERVICE_ACCOUNT_FILE = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
DRIVE_FOLDER_ID = os.environ.get("DRIVE_FOLDER_ID")

LOCAL_KB_FOLDER = "knowledge_base"
STATE_FILE = "sync_state.json"

GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
GOOGLE_SHEET_MIME = "application/vnd.google-apps.spreadsheet"


def _get_credentials():
    return service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=SCOPES
    )


def _sanitize_filename(name):
    cleaned = re.sub(r"[^\w\s\-\u0590-\u05FF]", "_", name, flags=re.UNICODE)
    cleaned = cleaned.strip().replace(" ", "_")
    return cleaned + ".txt"


def _load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _export_doc_text(drive_service, file_id):
    result = drive_service.files().export(fileId=file_id, mimeType="text/plain").execute()
    return result.decode("utf-8") if isinstance(result, bytes) else result


def _export_sheet_tab(sheets_service, spreadsheet_id, sheet_title):
    result = sheets_service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=sheet_title
    ).execute()
    rows = result.get("values", [])
    if not rows:
        return f"## {sheet_title}\n(אין נתונים בגיליון זה)"

    header = rows[0]
    lines = [f"## {sheet_title}"]
    for row in rows[1:]:
        if not any(str(cell).strip() for cell in row):
            continue
        parts = []
        for i, cell in enumerate(row):
            label = header[i] if i < len(header) else f"עמודה {i + 1}"
            if str(cell).strip():
                parts.append(f"{label}: {cell}")
        if parts:
            lines.append("* " + " | ".join(parts))
    return "\n".join(lines)


def _export_sheet_all_tabs(sheets_service, spreadsheet_id):
    meta = sheets_service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    tab_titles = [s["properties"]["title"] for s in meta.get("sheets", [])]
    sections = [_export_sheet_tab(sheets_service, spreadsheet_id, title) for title in tab_titles]
    return "\n\n".join(sections)


def sync_all():
    """
    Checks the Drive folder for changes and downloads anything new/changed
    into knowledge_base/. Returns True if anything changed, False otherwise.
    """
    if not DRIVE_FOLDER_ID:
        print("⚠️  DRIVE_FOLDER_ID not set in .env — skipping Drive sync.")
        return False

    if not os.path.exists(SERVICE_ACCOUNT_FILE):
        print(f"⚠️  {SERVICE_ACCOUNT_FILE} not found — skipping Drive sync.")
        return False

    creds = _get_credentials()
    drive_service = build("drive", "v3", credentials=creds)
    sheets_service = build("sheets", "v4", credentials=creds)

    os.makedirs(LOCAL_KB_FOLDER, exist_ok=True)
    state = _load_state()
    changed = False

    response = drive_service.files().list(
        q=f"'{DRIVE_FOLDER_ID}' in parents and trashed = false",
        fields="files(id, name, mimeType, modifiedTime)",
    ).execute()
    files = response.get("files", [])

    seen_filenames = set()

    for f in files:
        file_id = f["id"]
        name = f["name"]
        mime = f["mimeType"]
        modified = f["modifiedTime"]

        if mime not in (GOOGLE_DOC_MIME, GOOGLE_SHEET_MIME):
            continue

        local_filename = _sanitize_filename(name)
        seen_filenames.add(local_filename)

        if state.get(file_id, {}).get("modifiedTime") == modified:
            continue

        try:
            if mime == GOOGLE_DOC_MIME:
                text = _export_doc_text(drive_service, file_id)
            else:
                text = _export_sheet_all_tabs(sheets_service, file_id)
        except Exception as e:
            print(f"   ⚠️  Failed to sync '{name}': {e}")
            continue

        local_path = os.path.join(LOCAL_KB_FOLDER, local_filename)
        with open(local_path, "w", encoding="utf-8") as out:
            out.write(text.strip())

        state[file_id] = {"name": name, "modifiedTime": modified, "filename": local_filename}
        changed = True
        print(f"   🔄 Synced: {name} → {local_filename}")

    known_filenames = {entry["filename"] for entry in state.values()}
    stale = known_filenames - seen_filenames
    if stale:
        print(f"   ℹ️  No longer present in Drive (left in place locally): {stale}")

    _save_state(state)
    return changed
