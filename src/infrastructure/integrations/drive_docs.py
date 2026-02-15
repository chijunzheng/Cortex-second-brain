"""Google Docs conversation mirror for human-readable memory persistence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import re
from typing import Optional

from .drive_auth import get_drive_status, get_google_service


_EST = timezone(timedelta(hours=-5))
_DRIVE_ROOT = os.environ.get("DRIVE_MEMORY_ROOT", "Cortex Memory")
_MAX_DEPTH = int(os.environ.get("DRIVE_MEMORY_MAX_DEPTH", "3"))

_mock_docs_users: set[str] = set()
_mock_docs_store: dict[str, dict[str, str]] = {}


def clear_drive_docs_store() -> None:
    _mock_docs_users.clear()
    _mock_docs_store.clear()


def enable_mock_drive_docs(user_id: str) -> None:
    _mock_docs_users.add(str(user_id))


def get_mock_drive_docs(user_id: str) -> dict[str, str]:
    return dict(_mock_docs_store.get(str(user_id), {}))


def _safe_name(name: str, fallback: str = "untitled") -> str:
    raw = (name or "").strip()
    if not raw:
        raw = fallback
    cleaned = re.sub(r"[\\/:*?\"<>|]+", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:120] or fallback


def _infer_memory_area(user_message: str, assistant_response: str) -> str:
    text = f"{user_message}\n{assistant_response}".lower()
    rules = [
        ("Finance", ("income", "spending", "expense", "budget", "dashboard", "cashflow", "tax")),
        ("Work", ("meeting", "project", "deadline", "client", "team")),
        ("Health", ("workout", "meal", "sleep", "doctor", "health")),
        ("Home", ("kitchen", "inventory", "fridge", "pantry", "house")),
    ]
    for area, keywords in rules:
        if any(word in text for word in keywords):
            return area
    return "General"


def choose_constrained_doc_path(
    user_message: str,
    assistant_response: str,
    *,
    timestamp: Optional[datetime] = None,
    root: str = _DRIVE_ROOT,
    max_depth: int = _MAX_DEPTH,
) -> dict:
    """
    Choose a constrained path under a fixed root.

    Path shape (default):
    Cortex Memory/<Area>/<YYYY-MM>/YYYY-MM-DD Cortex Chat
    """
    now = (timestamp or datetime.now(_EST)).astimezone(_EST)
    area = _infer_memory_area(user_message, assistant_response)

    folder_parts = [
        _safe_name(root, "Cortex Memory"),
        _safe_name(area, "General"),
        now.strftime("%Y-%m"),
    ]

    # Cap nested path depth for safety.
    folder_parts = folder_parts[: max(1, max_depth)]
    if len(folder_parts) == 1:
        folder_parts.append(now.strftime("%Y-%m"))

    doc_title = _safe_name(f"{now.strftime('%Y-%m-%d')} Cortex Chat")

    return {
        "folder_parts": folder_parts,
        "doc_title": doc_title,
        "path": "/".join(folder_parts + [doc_title]),
        "timestamp": now.isoformat(),
    }


def _format_turn_block(
    user_message: str,
    assistant_response: str,
    *,
    timestamp: Optional[datetime] = None,
    tags: Optional[list[str]] = None,
) -> str:
    now = (timestamp or datetime.now(_EST)).astimezone(_EST)
    ts = now.strftime("%Y-%m-%d %H:%M:%S EST")

    user_text = (user_message or "").strip() or "(empty)"
    assistant_text = (assistant_response or "").strip() or "(empty)"

    block = [
        "",
        f"## {ts}",
        f"User: {user_text}",
        f"Assistant: {assistant_text}",
    ]
    if tags:
        cleaned = [t.strip() for t in tags if str(t).strip()]
        if cleaned:
            block.append(f"Tags: {', '.join(cleaned[:12])}")
    block.append("---")
    block.append("")
    return "\n".join(block)


def _mock_append(user_id: str, path: str, block: str) -> dict:
    store = _mock_docs_store.setdefault(str(user_id), {})
    current = store.get(path, "")
    store[path] = f"{current}{block}"
    return {
        "ok": True,
        "path": path,
        "document_id": f"mock::{path}",
        "document_url": "",
        "mock": True,
    }


def _find_folder(drive_service, parent_id: str, folder_name: str) -> Optional[str]:
    safe_name = folder_name.replace("'", "\\'")
    query = (
        "mimeType='application/vnd.google-apps.folder' "
        f"and name='{safe_name}' and trashed=false and '{parent_id}' in parents"
    )
    result = (
        drive_service.files()
        .list(q=query, fields="files(id,name)", pageSize=20, corpora="user")
        .execute()
    )
    files = result.get("files", []) or []
    return str(files[0].get("id")) if files else None


def _create_folder(drive_service, parent_id: str, folder_name: str) -> str:
    payload = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
        "parents": [parent_id],
    }
    created = drive_service.files().create(body=payload, fields="id,name").execute()
    return str(created.get("id"))


def _ensure_folder_chain(drive_service, folder_parts: list[str]) -> str:
    parent_id = "root"
    for part in folder_parts:
        existing = _find_folder(drive_service, parent_id, part)
        if existing:
            parent_id = existing
        else:
            parent_id = _create_folder(drive_service, parent_id, part)
    return parent_id


def _find_doc_in_folder(drive_service, folder_id: str, title: str) -> Optional[str]:
    safe_title = title.replace("'", "\\'")
    query = (
        "mimeType='application/vnd.google-apps.document' "
        f"and name='{safe_title}' and trashed=false and '{folder_id}' in parents"
    )
    result = (
        drive_service.files()
        .list(q=query, fields="files(id,name)", pageSize=20, corpora="user")
        .execute()
    )
    files = result.get("files", []) or []
    return str(files[0].get("id")) if files else None


def _create_doc_in_folder(drive_service, docs_service, folder_id: str, title: str) -> str:
    created = docs_service.documents().create(body={"title": title}).execute()
    document_id = str(created.get("documentId"))

    file_meta = drive_service.files().get(fileId=document_id, fields="parents").execute()
    old_parents = ",".join(file_meta.get("parents", []) or [])

    drive_service.files().update(
        fileId=document_id,
        addParents=folder_id,
        removeParents=old_parents,
        fields="id,parents",
    ).execute()
    return document_id


def _append_to_doc(docs_service, document_id: str, text: str) -> None:
    doc = docs_service.documents().get(documentId=document_id).execute()
    content = doc.get("body", {}).get("content", []) or []
    if not content:
        insert_index = 1
    else:
        insert_index = max(1, int(content[-1].get("endIndex", 1)) - 1)

    docs_service.documents().batchUpdate(
        documentId=document_id,
        body={
            "requests": [
                {
                    "insertText": {
                        "location": {"index": insert_index},
                        "text": text,
                    }
                }
            ]
        },
    ).execute()


def mirror_chat_turn_to_google_doc(
    user_id: str,
    user_message: str,
    assistant_response: str,
    *,
    tags: Optional[list[str]] = None,
    timestamp: Optional[datetime] = None,
) -> dict:
    """
    Mirror one completed chat turn into a Google Doc under Cortex Memory/.

    This function is intentionally non-throwing to keep chat path resilient.
    """
    uid = str(user_id or "").strip()
    if not uid:
        return {"ok": False, "error": "user_id is required"}

    plan = choose_constrained_doc_path(
        user_message=user_message,
        assistant_response=assistant_response,
        timestamp=timestamp,
        root=_DRIVE_ROOT,
        max_depth=_MAX_DEPTH,
    )
    block = _format_turn_block(
        user_message=user_message,
        assistant_response=assistant_response,
        timestamp=timestamp,
        tags=tags,
    )

    if uid in _mock_docs_users:
        return _mock_append(uid, plan["path"], block)

    status = get_drive_status(uid)
    if not status.get("connected"):
        return {"ok": False, "error": "Drive not connected", "path": plan["path"]}

    drive_service = get_google_service(uid, "drive", "v3")
    docs_service = get_google_service(uid, "docs", "v1")
    if drive_service is None or docs_service is None:
        return {"ok": False, "error": "Drive or Docs API unavailable", "path": plan["path"]}

    try:
        folder_id = _ensure_folder_chain(drive_service, plan["folder_parts"])
        document_id = _find_doc_in_folder(drive_service, folder_id, plan["doc_title"])
        if not document_id:
            document_id = _create_doc_in_folder(
                drive_service=drive_service,
                docs_service=docs_service,
                folder_id=folder_id,
                title=plan["doc_title"],
            )

        _append_to_doc(docs_service, document_id, block)

        return {
            "ok": True,
            "path": plan["path"],
            "document_id": document_id,
            "document_url": f"https://docs.google.com/document/d/{document_id}/edit",
            "mock": False,
        }
    except Exception as e:
        return {"ok": False, "error": str(e), "path": plan["path"]}
