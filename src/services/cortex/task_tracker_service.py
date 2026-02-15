"""Task tracker Google Sheet integration (service-account editable)."""

from __future__ import annotations

from datetime import datetime, timezone
import os
import re
from typing import Optional


TRACKER_COLLECTION = os.environ.get("TASK_TRACKER_COLLECTION", "task_tracker_sheets")
DEFAULT_TRACKER_SPREADSHEET_ID = os.environ.get("TASK_TRACKER_SPREADSHEET_ID", "").strip()

_USE_REAL_FIRESTORE = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_PROJECT_ID = os.environ.get("PROJECT_ID", "")
_FIRESTORE_DATABASE = os.environ.get("FIRESTORE_DATABASE", "(default)")

_firestore_client = None
_bindings_store: dict[str, dict] = {}


def _get_firestore_client():
    global _firestore_client
    if _firestore_client is None and _USE_REAL_FIRESTORE:
        from google.cloud import firestore

        _firestore_client = firestore.Client(project=_PROJECT_ID, database=_FIRESTORE_DATABASE)
    return _firestore_client


def _get_sheets_service():
    try:
        import google.auth
        from googleapiclient.discovery import build

        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/spreadsheets"])
        return build("sheets", "v4", credentials=credentials, cache_discovery=False)
    except Exception:
        return None


def clear_task_tracker_store() -> None:
    _bindings_store.clear()


def extract_spreadsheet_id(value: str) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None

    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", raw)
    if match:
        return match.group(1)

    if re.fullmatch(r"[a-zA-Z0-9-_]{20,}", raw):
        return raw

    return None


def _save_binding(user_id: str, payload: dict) -> None:
    uid = str(user_id)
    data = {**payload, "updated_at": datetime.now(timezone.utc).isoformat()}
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            client.collection(TRACKER_COLLECTION).document(uid).set(data, merge=True)
            return
    _bindings_store[uid] = data


def _load_binding(user_id: str) -> dict:
    uid = str(user_id)
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            doc = client.collection(TRACKER_COLLECTION).document(uid).get()
            if doc.exists:
                return doc.to_dict() or {}
    return _bindings_store.get(uid, {})


def get_tracker_binding(user_id: str) -> dict:
    binding = _load_binding(user_id)
    spreadsheet_id = str(binding.get("spreadsheet_id", "") or "").strip() or DEFAULT_TRACKER_SPREADSHEET_ID
    sheet_name = str(binding.get("sheet_name", "") or "").strip()
    return {
        "spreadsheet_id": spreadsheet_id,
        "sheet_name": sheet_name,
    }


def _resolve_sheet_name(service, spreadsheet_id: str, requested: str = "") -> str:
    meta = service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    sheets = meta.get("sheets", []) or []
    names = [str(s.get("properties", {}).get("title", "")).strip() for s in sheets]
    names = [n for n in names if n]
    if not names:
        return "Sheet1"
    if requested and requested in names:
        return requested
    return names[0]


def set_tracker_sheet(user_id: str, spreadsheet_input: str, sheet_name: str = "") -> dict:
    spreadsheet_id = extract_spreadsheet_id(spreadsheet_input)
    if not spreadsheet_id:
        return {"ok": False, "error": "Invalid spreadsheet URL or ID."}

    service = _get_sheets_service()
    if service is None:
        return {"ok": False, "error": "Sheets API unavailable for this runtime."}

    try:
        resolved_sheet = _resolve_sheet_name(service, spreadsheet_id, requested=sheet_name)
        _save_binding(
            str(user_id),
            {
                "spreadsheet_id": spreadsheet_id,
                "sheet_name": resolved_sheet,
            },
        )
        return {
            "ok": True,
            "spreadsheet_id": spreadsheet_id,
            "sheet_name": resolved_sheet,
            "message": f"Tracker sheet connected: {spreadsheet_id} ({resolved_sheet})",
        }
    except Exception as e:
        return {"ok": False, "error": f"Could not access spreadsheet: {e}"}


def get_tracker_status(user_id: str) -> dict:
    binding = get_tracker_binding(str(user_id))
    spreadsheet_id = binding.get("spreadsheet_id", "")
    if not spreadsheet_id:
        return {
            "ok": False,
            "connected": False,
            "message": "Tracker sheet is not configured. Use /tracker set <sheet-url>",
        }

    service = _get_sheets_service()
    if service is None:
        return {"ok": False, "connected": False, "message": "Sheets API unavailable for this runtime."}

    try:
        meta = service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
        title = str(meta.get("properties", {}).get("title", "Untitled"))
        sheets = [
            str(s.get("properties", {}).get("title", "")).strip()
            for s in (meta.get("sheets", []) or [])
            if str(s.get("properties", {}).get("title", "")).strip()
        ]
        active_sheet = binding.get("sheet_name") or (sheets[0] if sheets else "Sheet1")

        values = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=f"{active_sheet}!A:A")
            .execute()
            .get("values", [])
        )
        row_count = max(0, len(values) - 1) if values else 0

        return {
            "ok": True,
            "connected": True,
            "spreadsheet_id": spreadsheet_id,
            "title": title,
            "sheets": sheets,
            "active_sheet": active_sheet,
            "row_count": row_count,
            "message": f"Tracker connected: {title} ({active_sheet})",
        }
    except Exception as e:
        return {
            "ok": False,
            "connected": False,
            "spreadsheet_id": spreadsheet_id,
            "message": f"Tracker access failed: {e}",
        }


def read_tracker_rows(user_id: str, range_name: str = "", limit: int = 20) -> dict:
    binding = get_tracker_binding(str(user_id))
    spreadsheet_id = binding.get("spreadsheet_id", "")
    if not spreadsheet_id:
        return {"ok": False, "error": "Tracker sheet is not configured. Use /tracker set <sheet-url>."}

    service = _get_sheets_service()
    if service is None:
        return {"ok": False, "error": "Sheets API unavailable for this runtime."}

    try:
        sheet_name = binding.get("sheet_name", "") or _resolve_sheet_name(service, spreadsheet_id)
        rng = range_name.strip()
        if not rng:
            rng = f"{sheet_name}!A1:Z{max(2, int(limit) + 1)}"
        elif "!" not in rng:
            rng = f"{sheet_name}!{rng}"

        values = service.spreadsheets().values().get(spreadsheetId=spreadsheet_id, range=rng).execute().get("values", [])
        return {
            "ok": True,
            "spreadsheet_id": spreadsheet_id,
            "sheet_name": sheet_name,
            "range": rng,
            "rows": values,
            "row_count": len(values),
        }
    except Exception as e:
        return {"ok": False, "error": f"Could not read tracker: {e}"}


def append_tracker_row(user_id: str, values: list[str], sheet_name: str = "") -> dict:
    binding = get_tracker_binding(str(user_id))
    spreadsheet_id = binding.get("spreadsheet_id", "")
    if not spreadsheet_id:
        return {"ok": False, "error": "Tracker sheet is not configured. Use /tracker set <sheet-url>."}

    service = _get_sheets_service()
    if service is None:
        return {"ok": False, "error": "Sheets API unavailable for this runtime."}

    clean_values = [str(v).strip() for v in (values or [])]
    if not any(clean_values):
        return {"ok": False, "error": "At least one non-empty value is required."}

    try:
        target_sheet = sheet_name.strip() or binding.get("sheet_name", "") or _resolve_sheet_name(service, spreadsheet_id)
        result = (
            service.spreadsheets()
            .values()
            .append(
                spreadsheetId=spreadsheet_id,
                range=f"{target_sheet}!A:Z",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": [clean_values]},
            )
            .execute()
        )
        _save_binding(str(user_id), {"spreadsheet_id": spreadsheet_id, "sheet_name": target_sheet})
        return {
            "ok": True,
            "spreadsheet_id": spreadsheet_id,
            "sheet_name": target_sheet,
            "updated_range": result.get("updates", {}).get("updatedRange", ""),
            "message": "Tracker row appended.",
        }
    except Exception as e:
        return {"ok": False, "error": f"Could not append row: {e}"}


def update_tracker_cell(user_id: str, cell: str, value: str, sheet_name: str = "") -> dict:
    binding = get_tracker_binding(str(user_id))
    spreadsheet_id = binding.get("spreadsheet_id", "")
    if not spreadsheet_id:
        return {"ok": False, "error": "Tracker sheet is not configured. Use /tracker set <sheet-url>."}

    service = _get_sheets_service()
    if service is None:
        return {"ok": False, "error": "Sheets API unavailable for this runtime."}

    target_cell = (cell or "").strip().upper()
    if not re.fullmatch(r"[A-Z]+\d+", target_cell):
        return {"ok": False, "error": "Cell must be in A1 format, e.g., B2."}

    try:
        target_sheet = sheet_name.strip() or binding.get("sheet_name", "") or _resolve_sheet_name(service, spreadsheet_id)
        rng = f"{target_sheet}!{target_cell}"
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=rng,
            valueInputOption="USER_ENTERED",
            body={"values": [[str(value)]]},
        ).execute()
        _save_binding(str(user_id), {"spreadsheet_id": spreadsheet_id, "sheet_name": target_sheet})
        return {
            "ok": True,
            "spreadsheet_id": spreadsheet_id,
            "sheet_name": target_sheet,
            "range": rng,
            "message": f"Updated {target_cell}.",
        }
    except Exception as e:
        return {"ok": False, "error": f"Could not update cell: {e}"}
