"""Google Drive knowledge-base sync and retrieval service."""

from __future__ import annotations

from datetime import datetime, timezone
import io
import math
import os
import re
from typing import Optional

from ...infrastructure.integrations.drive_auth import (
    get_drive_status,
    get_drive_tokens,
    get_google_service,
    save_drive_tokens,
)


DRIVE_FILES_COLLECTION = os.environ.get("DRIVE_FILES_COLLECTION", "drive_files")
DRIVE_CHUNKS_COLLECTION = os.environ.get("DRIVE_CHUNKS_COLLECTION", "drive_chunks")
DRIVE_SYNC_STATE_COLLECTION = os.environ.get("DRIVE_SYNC_STATE_COLLECTION", "drive_sync_state")

_USE_REAL_FIRESTORE = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_PROJECT_ID = os.environ.get("PROJECT_ID", "")
_FIRESTORE_DATABASE = os.environ.get("FIRESTORE_DATABASE", "(default)")

_firestore_client = None
_drive_files_store: dict[str, dict] = {}
_drive_chunks_store: list[dict] = []
_drive_sync_state_store: dict[str, dict] = {}
_mock_drive_files_by_user: dict[str, list[dict]] = {}

_SUPPORTED_MIME_TYPES = {
    "application/vnd.google-apps.document",
    "application/vnd.google-apps.spreadsheet",
    "application/vnd.google-apps.presentation",
    "text/plain",
    "text/markdown",
    "application/pdf",
}

_SUPPORTED_EXTENSIONS = {".md", ".markdown", ".txt", ".pdf"}


def _get_firestore_client():
    global _firestore_client
    if _firestore_client is None and _USE_REAL_FIRESTORE:
        from google.cloud import firestore

        _firestore_client = firestore.Client(project=_PROJECT_ID, database=_FIRESTORE_DATABASE)
    return _firestore_client


def clear_drive_kb_stores() -> None:
    _drive_files_store.clear()
    _drive_chunks_store.clear()
    _drive_sync_state_store.clear()
    _mock_drive_files_by_user.clear()


def set_mock_drive_files(user_id: str, files: list[dict]) -> None:
    _mock_drive_files_by_user[str(user_id)] = list(files)


def _sync_state(user_id: str) -> dict:
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            doc = client.collection(DRIVE_SYNC_STATE_COLLECTION).document(str(user_id)).get()
            if doc.exists:
                return doc.to_dict()
    return _drive_sync_state_store.get(str(user_id), {})


def _save_sync_state(user_id: str, state: dict) -> None:
    payload = {**state, "updated_at": datetime.now(timezone.utc).isoformat()}
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            client.collection(DRIVE_SYNC_STATE_COLLECTION).document(str(user_id)).set(payload, merge=True)
            return
    _drive_sync_state_store[str(user_id)] = payload


def _store_file_metadata(user_id: str, file_meta: dict) -> None:
    key = f"{user_id}:{file_meta.get('id')}"
    payload = {
        "user_id": str(user_id),
        "id": file_meta.get("id"),
        "name": file_meta.get("name", ""),
        "mimeType": file_meta.get("mimeType", ""),
        "modifiedTime": file_meta.get("modifiedTime", ""),
        "webViewLink": file_meta.get("webViewLink", ""),
    }
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            client.collection(DRIVE_FILES_COLLECTION).document(key).set(payload, merge=True)
            return
    _drive_files_store[key] = payload


def _replace_chunks_for_file(user_id: str, file_id: str, chunks: list[dict]) -> None:
    global _drive_chunks_store
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            old = (
                client.collection(DRIVE_CHUNKS_COLLECTION)
                .where("user_id", "==", str(user_id))
                .where("file_id", "==", file_id)
                .stream()
            )
            batch = client.batch()
            for doc in old:
                batch.delete(doc.reference)
            for chunk in chunks:
                doc_ref = client.collection(DRIVE_CHUNKS_COLLECTION).document(chunk["chunk_id"])
                batch.set(doc_ref, chunk)
            batch.commit()
            return

    _drive_chunks_store = [
        c for c in _drive_chunks_store if not (c.get("user_id") == str(user_id) and c.get("file_id") == file_id)
    ]
    _drive_chunks_store.extend(chunks)


def _is_supported_drive_file(file_meta: dict) -> bool:
    mime = str(file_meta.get("mimeType", "") or "").strip()
    if mime in _SUPPORTED_MIME_TYPES:
        return True
    name = str(file_meta.get("name", "") or "").strip().lower()
    return any(name.endswith(ext) for ext in _SUPPORTED_EXTENSIONS)


def _list_drive_files(user_id: str, include_trashed: bool, page_size: int) -> list[dict]:
    mocked = _mock_drive_files_by_user.get(str(user_id))
    if mocked is not None:
        if include_trashed:
            return [f for f in mocked if _is_supported_drive_file(f)]
        return [f for f in mocked if not bool(f.get("trashed")) and _is_supported_drive_file(f)]

    drive_service = get_google_service(str(user_id), "drive", "v3")
    if drive_service is None:
        return []

    query = None
    if not include_trashed:
        query = "trashed=false"

    out: list[dict] = []
    page_token: Optional[str] = None
    target = int(page_size) if page_size is not None else 0
    capped = target > 0

    while True:
        response = (
            drive_service.files()
            .list(
                q=query,
                pageSize=1000,
                corpora="user",
                fields="nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink,trashed)",
                orderBy="modifiedTime desc",
                pageToken=page_token,
            )
            .execute()
        )

        files = response.get("files", []) or []
        for file_meta in files:
            if _is_supported_drive_file(file_meta):
                out.append(file_meta)
            if capped and len(out) >= target:
                return out

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return out


def _extract_doc_text(doc_payload: dict) -> str:
    parts: list[str] = []
    for block in doc_payload.get("body", {}).get("content", []):
        para = block.get("paragraph")
        if not para:
            continue
        for elem in para.get("elements", []):
            run = elem.get("textRun", {})
            text = run.get("content", "")
            if text:
                parts.append(text)
    return "".join(parts).strip()


def _extract_sheet_text(sheet_payload: dict) -> str:
    values = sheet_payload.get("values", []) or []
    lines = []
    for row in values:
        row_values = [str(v).strip() for v in row if str(v).strip()]
        if row_values:
            lines.append(" | ".join(row_values))
    return "\n".join(lines)


def _extract_slide_text(presentation: dict) -> str:
    lines: list[str] = []
    for slide in presentation.get("slides", []):
        for element in slide.get("pageElements", []):
            shape = element.get("shape", {})
            text = shape.get("text", {})
            for text_elem in text.get("textElements", []):
                run = text_elem.get("textRun", {})
                content = run.get("content", "")
                if content and content.strip():
                    lines.append(content.strip())
    return "\n".join(lines)


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader
    except Exception:
        return ""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        out: list[str] = []
        for page in reader.pages:
            text = page.extract_text() or ""
            if text.strip():
                out.append(text.strip())
        return "\n".join(out)
    except Exception:
        return ""


def _extract_file_text(user_id: str, file_meta: dict) -> str:
    if "text" in file_meta:
        return str(file_meta.get("text", "") or "")

    file_id = str(file_meta.get("id", ""))
    mime = str(file_meta.get("mimeType", ""))
    file_name = str(file_meta.get("name", "")).lower()
    if not file_id:
        return ""

    try:
        if mime == "application/vnd.google-apps.document":
            docs_service = get_google_service(str(user_id), "docs", "v1")
            if docs_service:
                payload = docs_service.documents().get(documentId=file_id).execute()
                return _extract_doc_text(payload)
        if mime == "application/vnd.google-apps.spreadsheet":
            sheets_service = get_google_service(str(user_id), "sheets", "v4")
            if sheets_service:
                payload = sheets_service.spreadsheets().values().get(spreadsheetId=file_id, range="A1:Z200").execute()
                return _extract_sheet_text(payload)
        if mime == "application/vnd.google-apps.presentation":
            slides_service = get_google_service(str(user_id), "slides", "v1")
            if slides_service:
                payload = slides_service.presentations().get(presentationId=file_id).execute()
                return _extract_slide_text(payload)

        if mime in {"text/plain", "text/markdown", "application/pdf"} or any(
            file_name.endswith(ext) for ext in (".md", ".markdown", ".txt", ".pdf")
        ):
            drive_service = get_google_service(str(user_id), "drive", "v3")
            if drive_service:
                data = drive_service.files().get_media(fileId=file_id).execute()
                if isinstance(data, bytes):
                    if mime == "application/pdf" or file_name.endswith(".pdf"):
                        return _extract_pdf_text(data)
                    return data.decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"[DriveKB] Extraction error for {file_id}: {e}")
    return ""


def _chunk_text(text: str, size: int = 1200, overlap: int = 100) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    chunks: list[str] = []
    i = 0
    while i < len(cleaned):
        chunk = cleaned[i : i + size].strip()
        if chunk:
            chunks.append(chunk)
        if i + size >= len(cleaned):
            break
        i += max(1, size - overlap)
    return chunks


def _embed_text(text: str) -> list[float]:
    try:
        from src.cortex_agent import generate_embedding

        emb = generate_embedding(text)
        if emb:
            return [float(v) for v in emb]
    except Exception:
        pass
    return []


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    dot = sum(a[i] * b[i] for i in range(n))
    ma = math.sqrt(sum(a[i] * a[i] for i in range(n)))
    mb = math.sqrt(sum(b[i] * b[i] for i in range(n)))
    if ma == 0 or mb == 0:
        return 0.0
    return dot / (ma * mb)


def sync_drive_knowledge(user_id: str, include_trashed: bool = False, page_size: int = 0) -> dict:
    status = get_drive_status(str(user_id))
    if not status.get("connected") and str(user_id) not in _mock_drive_files_by_user:
        return {"ok": False, "error": "Drive not connected. Run /drive connect first.", "synced_files": 0}

    files = _list_drive_files(str(user_id), include_trashed=include_trashed, page_size=page_size)
    state = _sync_state(str(user_id))
    watermark = str(state.get("modified_watermark", "") or "")
    to_sync = [f for f in files if not watermark or str(f.get("modifiedTime", "")) >= watermark]

    synced_files = 0
    synced_chunks = 0
    max_modified = watermark

    for file_meta in to_sync:
        file_id = str(file_meta.get("id", ""))
        if not file_id:
            continue
        text = _extract_file_text(str(user_id), file_meta)
        chunks_text = _chunk_text(text)

        _store_file_metadata(str(user_id), file_meta)
        chunk_docs = []
        for idx, chunk in enumerate(chunks_text):
            chunk_id = f"{user_id}:{file_id}:{idx}"
            chunk_docs.append(
                {
                    "chunk_id": chunk_id,
                    "user_id": str(user_id),
                    "file_id": file_id,
                    "file_name": str(file_meta.get("name", "")),
                    "webViewLink": str(file_meta.get("webViewLink", "")),
                    "index": idx,
                    "text": chunk,
                    "embedding": _embed_text(chunk),
                    "modifiedTime": str(file_meta.get("modifiedTime", "")),
                }
            )

        _replace_chunks_for_file(str(user_id), file_id, chunk_docs)
        synced_files += 1
        synced_chunks += len(chunk_docs)

        mt = str(file_meta.get("modifiedTime", "") or "")
        if mt and (not max_modified or mt > max_modified):
            max_modified = mt

    synced_at = datetime.now(timezone.utc).isoformat()
    _save_sync_state(
        str(user_id),
        {
            "modified_watermark": max_modified,
            "last_sync_count_files": synced_files,
            "last_sync_count_chunks": synced_chunks,
            "last_sync_at": synced_at,
        },
    )

    tokens = get_drive_tokens(str(user_id)) or {}
    if tokens:
        save_drive_tokens(
            str(user_id),
            {
                **tokens,
                "last_sync": synced_at,
                "last_sync_count_files": synced_files,
                "last_sync_count_chunks": synced_chunks,
            },
        )

    return {
        "ok": True,
        "synced_files": synced_files,
        "synced_chunks": synced_chunks,
        "watermark": max_modified,
        "message": f"Drive KB sync complete: {synced_files} files, {synced_chunks} chunks.",
    }


def get_drive_sync_state(user_id: str) -> dict:
    state = _sync_state(str(user_id))
    return {
        "modified_watermark": state.get("modified_watermark"),
        "last_sync_count_files": state.get("last_sync_count_files"),
        "last_sync_count_chunks": state.get("last_sync_count_chunks"),
        "last_sync_at": state.get("last_sync_at"),
    }


def _all_chunks_for_user(user_id: str) -> list[dict]:
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            docs = client.collection(DRIVE_CHUNKS_COLLECTION).where("user_id", "==", str(user_id)).stream()
            return [d.to_dict() for d in docs]
    return [c for c in _drive_chunks_store if c.get("user_id") == str(user_id)]


def _file_meta(user_id: str, file_id: str) -> dict:
    key = f"{user_id}:{file_id}"
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            doc = client.collection(DRIVE_FILES_COLLECTION).document(key).get()
            if doc.exists:
                return doc.to_dict()
    return _drive_files_store.get(key, {})


def search_drive_knowledge(user_id: str, query: str, limit: int = 5) -> dict:
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "Query is required.", "results": []}

    chunks = _all_chunks_for_user(str(user_id))
    if not chunks:
        return {"ok": True, "message": "No indexed Drive knowledge yet. Run /kb sync.", "results": []}

    query_terms = [t for t in re.split(r"\W+", query.lower()) if t]
    query_emb = _embed_text(query)
    scored = []
    for chunk in chunks:
        text = str(chunk.get("text", ""))
        lower = text.lower()
        keyword_score = sum(lower.count(term) for term in query_terms)
        semantic_score = _cosine(query_emb, [float(v) for v in chunk.get("embedding", [])]) if query_emb else 0.0
        score = keyword_score + semantic_score
        if score <= 0:
            continue
        scored.append((score, chunk))

    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for score, chunk in scored[:limit]:
        meta = _file_meta(str(user_id), str(chunk.get("file_id", "")))
        excerpt = str(chunk.get("text", ""))[:260].strip()
        out.append(
            {
                "score": round(float(score), 3),
                "file_id": chunk.get("file_id", ""),
                "file_name": meta.get("name") or chunk.get("file_name", "Unknown file"),
                "webViewLink": meta.get("webViewLink") or chunk.get("webViewLink", ""),
                "excerpt": excerpt,
                "citation": f"{meta.get('name') or chunk.get('file_name', 'Unknown file')}: {excerpt}",
            }
        )

    return {
        "ok": True,
        "query": query,
        "count": len(out),
        "results": out,
        "message": f"Found {len(out)} Drive knowledge result(s).",
    }


def format_kb_results_for_telegram(result: dict) -> str:
    if not result.get("results"):
        return result.get("message", "No results.")
    lines = [f"Drive KB Results ({result.get('query', '')})", ""]
    for idx, item in enumerate(result["results"], 1):
        lines.append(f"{idx}. {item.get('file_name', 'Unknown')}")
        if item.get("webViewLink"):
            lines.append(f"   Link: {item['webViewLink']}")
        lines.append(f"   {item.get('excerpt', '')}")
        lines.append("")
    return "\n".join(lines).strip()


def get_drive_file_excerpt(user_id: str, file_id: str, max_chars: int = 1200) -> dict:
    file_chunks = [c for c in _all_chunks_for_user(str(user_id)) if str(c.get("file_id", "")) == str(file_id)]
    if not file_chunks:
        return {"ok": False, "error": "No indexed content for that file id."}
    file_chunks.sort(key=lambda c: int(c.get("index", 0)))
    text = "\n".join(str(c.get("text", "")) for c in file_chunks).strip()
    meta = _file_meta(str(user_id), str(file_id))
    return {
        "ok": True,
        "file_id": str(file_id),
        "file_name": meta.get("name", ""),
        "webViewLink": meta.get("webViewLink", ""),
        "excerpt": text[:max_chars],
    }


def list_drive_items(
    user_id: str,
    query: str = "",
    folders_only: bool = False,
    include_trashed: bool = False,
    limit: int = 25,
) -> dict:
    drive_service = get_google_service(str(user_id), "drive", "v3")
    if drive_service is None:
        return {"ok": False, "error": "Drive not connected. Run /drive connect first.", "items": []}

    q_parts = []
    if not include_trashed:
        q_parts.append("trashed=false")
    if folders_only:
        q_parts.append("mimeType='application/vnd.google-apps.folder'")
    if query:
        safe = query.replace("'", "\\'")
        q_parts.append(f"name contains '{safe}'")
    q = " and ".join(q_parts) if q_parts else None

    try:
        response = (
            drive_service.files()
            .list(
                q=q,
                pageSize=max(1, min(int(limit or 25), 100)),
                corpora="user",
                fields="files(id,name,mimeType,modifiedTime,webViewLink,parents)",
                orderBy="folder,name,modifiedTime desc",
            )
            .execute()
        )
        files = response.get("files", []) or []
        items = []
        for f in files:
            mime = str(f.get("mimeType", "") or "")
            items.append(
                {
                    "id": str(f.get("id", "")),
                    "name": str(f.get("name", "")),
                    "mimeType": mime,
                    "is_folder": mime == "application/vnd.google-apps.folder",
                    "modifiedTime": str(f.get("modifiedTime", "")),
                    "webViewLink": str(f.get("webViewLink", "")),
                }
            )
        return {"ok": True, "count": len(items), "items": items}
    except Exception as e:
        return {"ok": False, "error": str(e), "items": []}


def format_drive_items_for_telegram(result: dict) -> str:
    if not result.get("ok"):
        return result.get("error", "Drive list failed.")
    items = result.get("items", []) or []
    if not items:
        return "No Drive items found."

    lines = [f"Drive Items ({len(items)})", ""]
    for idx, item in enumerate(items, 1):
        prefix = "📁" if item.get("is_folder") else "📄"
        lines.append(f"{idx}. {prefix} {item.get('name', 'Untitled')}")
        if item.get("webViewLink"):
            lines.append(f"   {item['webViewLink']}")
    return "\n".join(lines)
