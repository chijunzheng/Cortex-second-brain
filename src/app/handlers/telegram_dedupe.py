"""Telegram update idempotency helpers."""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional


_USE_REAL_FIRESTORE = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_FIRESTORE_PROJECT_ID = os.environ.get("PROJECT_ID", "")
_FIRESTORE_DATABASE = os.environ.get("FIRESTORE_DATABASE", "(default)")
_UPDATE_DEDUPE_COLLECTION = os.environ.get(
    "TELEGRAM_UPDATE_DEDUPE_COLLECTION",
    "telegram_update_dedupe",
)
_IN_MEMORY_TTL_SECONDS = int(os.environ.get("TELEGRAM_UPDATE_DEDUPE_TTL_SECONDS", "21600"))

_firestore_client = None
_in_memory_claims: dict[str, float] = {}


def _get_firestore_client():
    """Lazy init Firestore client for production idempotency claims."""
    global _firestore_client
    if _firestore_client is None and _USE_REAL_FIRESTORE:
        from google.cloud import firestore

        _firestore_client = firestore.Client(
            project=_FIRESTORE_PROJECT_ID or None,
            database=_FIRESTORE_DATABASE,
        )
    return _firestore_client


def _prune_in_memory_claims(now: Optional[float] = None) -> None:
    """Drop expired in-memory dedupe claims."""
    current = now if now is not None else time.time()
    expired = [key for key, ts in _in_memory_claims.items() if current - ts > _IN_MEMORY_TTL_SECONDS]
    for key in expired:
        _in_memory_claims.pop(key, None)


def _claim_in_memory(key: str) -> bool:
    """Claim key in local in-memory store (dev/test fallback)."""
    now = time.time()
    _prune_in_memory_claims(now)
    if key in _in_memory_claims:
        return False
    _in_memory_claims[key] = now
    return True


def build_pdf_update_identity(
    *,
    update_id: int | str | None,
    message_id: int | str | None,
    chat_id: int | str | None,
    file_id: str | None,
) -> Optional[str]:
    """
    Build deterministic identity for a Telegram PDF event.

    Prefer update_id since Telegram retries preserve it.
    """
    if update_id is not None and str(update_id).strip():
        return f"u:{str(update_id).strip()}"

    if message_id is None and not file_id:
        return None

    raw = f"{chat_id or ''}:{message_id or ''}:{file_id or ''}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"m:{digest}"


def claim_update_once(identity: Optional[str], *, stage: str = "webhook") -> bool:
    """
    Claim a Telegram update identity exactly once for a given stage.

    Returns:
        True on first claim, False if already claimed.
    """
    if not identity:
        return True

    key = f"{stage}:{identity}"
    if not _USE_REAL_FIRESTORE:
        return _claim_in_memory(key)

    try:
        client = _get_firestore_client()
        if not client:
            return _claim_in_memory(key)

        doc_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
        doc_ref = client.collection(_UPDATE_DEDUPE_COLLECTION).document(doc_id)
        now_utc = datetime.now(timezone.utc)
        expires_at = now_utc + timedelta(seconds=_IN_MEMORY_TTL_SECONDS)

        doc_ref.create(
            {
                "dedupe_key": key,
                "identity": identity,
                "stage": stage,
                "created_at": now_utc.isoformat(),
                "expires_at": expires_at.isoformat(),
            }
        )
        return True
    except Exception as e:
        try:
            from google.api_core.exceptions import AlreadyExists

            if isinstance(e, AlreadyExists):
                return False
        except Exception:
            if e.__class__.__name__ == "AlreadyExists":
                return False

        # Fail open on backend errors to avoid dropping new user requests.
        print(f"[Telegram] Dedupe backend error ({e.__class__.__name__}): {e}")
        return _claim_in_memory(key)


def clear_update_claims_store() -> None:
    """Clear in-memory dedupe claims (tests only)."""
    _in_memory_claims.clear()
