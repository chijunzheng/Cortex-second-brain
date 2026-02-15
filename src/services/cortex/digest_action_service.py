"""Digest action code issuance, resolution, and apply helpers."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional


_EST = timezone(timedelta(hours=-5))
_COLLECTION = "digest_action_refs"
_TTL_HOURS = 48

# Dev/test in-memory fallback store.
# Key: ref_id, Value: reference document dict.
_ref_store: dict[str, dict[str, Any]] = {}


def _use_production() -> bool:
    return os.environ.get("ENVIRONMENT", "development").lower() == "production"


def _now_est() -> datetime:
    return datetime.now(_EST)


def _get_firestore_client():
    if not _use_production():
        return None
    try:
        from google.cloud import firestore

        project_id = os.environ.get("PROJECT_ID", "")
        database = os.environ.get("FIRESTORE_DATABASE", "(default)")
        return firestore.Client(project=project_id, database=database)
    except Exception as exc:
        print(f"[DigestAction] Firestore unavailable, using in-memory store: {exc}")
        return None


def _parse_iso_dt(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def build_bill_target_id(account: str, due_date: str = "") -> str:
    """Build stable target id for bill references."""
    account_key = (account or "").strip().lower()
    due_key = (due_date or "").strip()[:10]
    return f"{account_key}|{due_key}"


def _build_ref_id(chat_id: int, digest_id: str, code: str) -> str:
    return f"{chat_id}:{digest_id}:{code.upper()}"


def _save_ref(ref_doc: dict[str, Any]) -> None:
    ref_id = ref_doc["ref_id"]
    _ref_store[ref_id] = dict(ref_doc)

    client = _get_firestore_client()
    if not client:
        return
    try:
        client.collection(_COLLECTION).document(ref_id).set(ref_doc)
    except Exception as exc:
        print(f"[DigestAction] Failed to persist code ref {ref_id}: {exc}")


def _load_refs_for_code(chat_id: int, code: str) -> list[dict[str, Any]]:
    code_upper = (code or "").strip().upper()
    refs: list[dict[str, Any]] = []

    for doc in _ref_store.values():
        if str(doc.get("chat_id")) == str(chat_id) and str(doc.get("code", "")).upper() == code_upper:
            refs.append(dict(doc))

    client = _get_firestore_client()
    if client:
        try:
            query = (
                client.collection(_COLLECTION)
                .where("chat_id", "==", str(chat_id))
                .where("code", "==", code_upper)
            )
            for snap in query.stream():
                data = snap.to_dict() or {}
                if "ref_id" not in data:
                    data["ref_id"] = snap.id
                refs.append(data)
        except Exception as exc:
            print(f"[DigestAction] Failed to load refs for {code_upper}: {exc}")

    # Deduplicate by ref_id, keep latest version.
    by_id: dict[str, dict[str, Any]] = {}
    for item in refs:
        ref_id = item.get("ref_id", "")
        if not ref_id:
            continue
        by_id[ref_id] = item

    return list(by_id.values())


def _mark_ref_used(ref_doc: dict[str, Any]) -> None:
    ref_id = ref_doc.get("ref_id", "")
    if not ref_id:
        return

    used_at = _now_est().isoformat()

    if ref_id in _ref_store:
        _ref_store[ref_id]["used"] = True
        _ref_store[ref_id]["used_at"] = used_at

    client = _get_firestore_client()
    if client:
        try:
            client.collection(_COLLECTION).document(ref_id).update(
                {
                    "used": True,
                    "used_at": used_at,
                }
            )
        except Exception as exc:
            print(f"[DigestAction] Failed to mark ref used {ref_id}: {exc}")


def issue_digest_codes(
    chat_id: int,
    tasks: list[dict[str, Any]],
    bills: list[dict[str, Any]],
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Issue and persist digest codes for tasks and bills."""
    now_dt = now or _now_est()
    digest_id = now_dt.strftime("%Y%m%d%H%M%S") + f"-{uuid.uuid4().hex[:6]}"
    expires_at = (now_dt + timedelta(hours=_TTL_HOURS)).isoformat()

    task_codes: dict[str, str] = {}
    bill_codes: dict[str, str] = {}

    for idx, task in enumerate(tasks, start=1):
        task_id = str(task.get("id", "")).strip()
        if not task_id or task_id in task_codes:
            continue
        code = f"T{idx}"
        ref_id = _build_ref_id(chat_id, digest_id, code)
        _save_ref(
            {
                "ref_id": ref_id,
                "chat_id": str(chat_id),
                "digest_id": digest_id,
                "code": code,
                "target_type": "task",
                "target_id": task_id,
                "target_label": str(task.get("text", ""))[:160],
                "issued_at": now_dt.isoformat(),
                "expires_at": expires_at,
                "used": False,
                "used_at": None,
            }
        )
        task_codes[task_id] = code

    for idx, bill in enumerate(bills, start=1):
        account = str(bill.get("account", "")).strip()
        if not account:
            continue
        due_date = str(bill.get("due_date", "")).strip()[:10]
        bill_target = build_bill_target_id(account=account, due_date=due_date)
        if bill_target in bill_codes:
            continue
        code = f"B{idx}"
        ref_id = _build_ref_id(chat_id, digest_id, code)
        _save_ref(
            {
                "ref_id": ref_id,
                "chat_id": str(chat_id),
                "digest_id": digest_id,
                "code": code,
                "target_type": "bill",
                "target_id": bill_target,
                "target_label": f"{account} ({due_date})" if due_date else account,
                "bill_account": account,
                "bill_due_date": due_date,
                "issued_at": now_dt.isoformat(),
                "expires_at": expires_at,
                "used": False,
                "used_at": None,
            }
        )
        bill_codes[bill_target] = code

    return {
        "digest_id": digest_id,
        "task_codes": task_codes,
        "bill_codes": bill_codes,
        "expires_at": expires_at,
    }


def _resolve_latest_active_ref(chat_id: int, code: str) -> tuple[Optional[dict[str, Any]], str]:
    refs = _load_refs_for_code(chat_id=chat_id, code=code)
    if not refs:
        return None, "unknown_code"

    now_dt = _now_est()
    valid_refs: list[dict[str, Any]] = []

    for ref in refs:
        expires_at = _parse_iso_dt(str(ref.get("expires_at", "")))
        if ref.get("used"):
            continue
        if expires_at and expires_at < now_dt:
            continue
        valid_refs.append(ref)

    if not valid_refs:
        # Determine if this code exists but is no longer usable.
        if any(ref.get("used") for ref in refs):
            return None, "already_used"
        return None, "expired_code"

    valid_refs.sort(key=lambda item: str(item.get("issued_at", "")), reverse=True)
    return valid_refs[0], ""


def _apply_task_action(task_id: str) -> tuple[bool, str]:
    from ...cortex_agent import mark_task_done

    result = mark_task_done(task_id)
    if "error" in result:
        return False, result["error"]
    return True, result.get("message", "Task marked done")


def _apply_bill_action(account: str) -> tuple[bool, str]:
    from ...sheets_sync import mark_bill_paid

    if mark_bill_paid(account):
        return True, f"Marked {account} as paid"
    return False, f"No pending bill found for {account}"


def apply_digest_codes(chat_id: int, codes: list[str], mode: str = "mixed") -> dict[str, Any]:
    """Apply digest action codes and return deterministic outcome payload."""
    normalized: list[str] = []
    for code in codes:
        cleaned = (code or "").strip().upper().rstrip(",")
        if cleaned and cleaned not in normalized:
            normalized.append(cleaned)

    if not normalized:
        return {
            "applied": [],
            "failed": [{"code": "", "reason": "no_codes"}],
            "suggestion": "Send /tick T1 or /paid B1 using codes from your latest digest.",
        }

    allowed_types = {"task", "bill"}
    if mode == "task":
        allowed_types = {"task"}
    elif mode == "bill":
        allowed_types = {"bill"}

    applied: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for code in normalized:
        ref, reason = _resolve_latest_active_ref(chat_id=chat_id, code=code)
        if not ref:
            failed.append({"code": code, "reason": reason})
            continue

        target_type = str(ref.get("target_type", ""))
        if target_type not in allowed_types:
            failed.append({"code": code, "reason": "wrong_code_type"})
            continue

        if target_type == "task":
            ok, message = _apply_task_action(str(ref.get("target_id", "")))
        else:
            ok, message = _apply_bill_action(str(ref.get("bill_account", "")))

        if not ok:
            failed.append({"code": code, "reason": message})
            continue

        _mark_ref_used(ref)
        applied.append(
            {
                "code": code,
                "type": target_type,
                "target": str(ref.get("target_label", "")),
                "message": message,
            }
        )

    if failed and not applied:
        suggestion = "Use fresh codes from your latest daily digest."
    elif applied and failed:
        suggestion = "Completed what was valid. For failures, use newer codes from your latest digest."
    else:
        suggestion = "Keep momentum: clear the next highest-priority item next."

    return {
        "applied": applied,
        "failed": failed,
        "suggestion": suggestion,
    }


def clear_digest_action_store() -> None:
    """Clear in-memory code registry for tests."""
    _ref_store.clear()
