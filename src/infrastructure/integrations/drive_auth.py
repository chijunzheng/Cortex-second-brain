"""Google Drive OAuth and credential management."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone
from typing import Optional


DRIVE_TOKEN_COLLECTION = os.environ.get("DRIVE_TOKEN_COLLECTION", "drive_tokens")
DRIVE_OAUTH_STATE_COLLECTION = os.environ.get("DRIVE_OAUTH_STATE_COLLECTION", "drive_oauth_states")
DRIVE_OAUTH_REDIRECT_URI = os.environ.get("DRIVE_OAUTH_REDIRECT_URI", "").strip()
DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/presentations.readonly",
]

_USE_REAL_FIRESTORE = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_PROJECT_ID = os.environ.get("PROJECT_ID", "")
_FIRESTORE_DATABASE = os.environ.get("FIRESTORE_DATABASE", "(default)")

_token_store: dict[str, dict] = {}
_state_store: dict[str, dict] = {}

_firestore_client = None


def _get_firestore_client():
    global _firestore_client
    if _firestore_client is None and _USE_REAL_FIRESTORE:
        from google.cloud import firestore

        _firestore_client = firestore.Client(project=_PROJECT_ID, database=_FIRESTORE_DATABASE)
    return _firestore_client


def _oauth_client_config() -> dict:
    client_id = os.environ.get("DRIVE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("DRIVE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise ValueError("Drive OAuth client config missing. Set DRIVE_CLIENT_ID and DRIVE_CLIENT_SECRET.")
    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [],
        }
    }


def is_drive_oauth_configured() -> bool:
    return bool(os.environ.get("DRIVE_CLIENT_ID", "").strip() and os.environ.get("DRIVE_CLIENT_SECRET", "").strip())


def get_drive_oauth_config_status() -> dict:
    client_id_set = bool(os.environ.get("DRIVE_CLIENT_ID", "").strip())
    client_secret_set = bool(os.environ.get("DRIVE_CLIENT_SECRET", "").strip())
    return {
        "oauth_configured": client_id_set and client_secret_set,
        "client_id_set": client_id_set,
        "client_secret_set": client_secret_set,
        "redirect_uri": DRIVE_OAUTH_REDIRECT_URI or None,
    }


def clear_drive_auth_stores() -> None:
    _token_store.clear()
    _state_store.clear()


def save_drive_tokens(user_id: str, token_payload: dict) -> None:
    if not user_id:
        return
    payload = {**token_payload, "updated_at": datetime.now(timezone.utc).isoformat()}
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            client.collection(DRIVE_TOKEN_COLLECTION).document(str(user_id)).set(payload, merge=True)
            return
    _token_store[str(user_id)] = payload


def get_drive_tokens(user_id: str) -> Optional[dict]:
    if not user_id:
        return None
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            doc = client.collection(DRIVE_TOKEN_COLLECTION).document(str(user_id)).get()
            if doc.exists:
                return doc.to_dict()
    return _token_store.get(str(user_id))


def _save_oauth_state(state: str, user_id: str, redirect_uri: str) -> None:
    payload = {
        "user_id": str(user_id),
        "redirect_uri": redirect_uri,
        "created_at_epoch": int(time.time()),
    }
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            client.collection(DRIVE_OAUTH_STATE_COLLECTION).document(state).set(payload, merge=True)
            return
    _state_store[state] = payload


def _pop_oauth_state(state: str) -> Optional[dict]:
    if not state:
        return None
    if _USE_REAL_FIRESTORE:
        client = _get_firestore_client()
        if client:
            ref = client.collection(DRIVE_OAUTH_STATE_COLLECTION).document(state)
            doc = ref.get()
            if doc.exists:
                payload = doc.to_dict()
                ref.delete()
                return payload
            return None
    return _state_store.pop(state, None)


def build_oauth_authorization_url(user_id: str, redirect_uri: str) -> dict:
    if not is_drive_oauth_configured():
        status = get_drive_oauth_config_status()
        return {
            "ok": False,
            "error": (
                "Drive OAuth is not configured on the server. "
                "Missing DRIVE_CLIENT_ID and/or DRIVE_CLIENT_SECRET."
            ),
            "oauth_status": status,
        }
    try:
        from google_auth_oauthlib.flow import Flow
    except Exception as e:
        return {"ok": False, "error": f"OAuth dependency unavailable: {e}"}

    try:
        state = str(uuid.uuid4())
        flow = Flow.from_client_config(_oauth_client_config(), scopes=DRIVE_SCOPES)
        flow.redirect_uri = redirect_uri
        authorization_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            state=state,
        )
        _save_oauth_state(state, user_id, redirect_uri)
        return {"ok": True, "authorization_url": authorization_url, "state": state}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def exchange_oauth_code(code: str, state: str, redirect_uri: str | None = None) -> dict:
    try:
        from google_auth_oauthlib.flow import Flow
    except Exception as e:
        return {"ok": False, "error": f"OAuth dependency unavailable: {e}"}

    saved_state = _pop_oauth_state(state)
    if not saved_state:
        return {"ok": False, "error": "Invalid or expired OAuth state."}

    user_id = str(saved_state.get("user_id", ""))
    callback_uri = redirect_uri or str(saved_state.get("redirect_uri", "")).strip()

    try:
        flow = Flow.from_client_config(_oauth_client_config(), scopes=DRIVE_SCOPES)
        flow.redirect_uri = callback_uri
        flow.fetch_token(code=code)
        creds = flow.credentials
        save_drive_tokens(
            user_id,
            {
                "token": creds.token,
                "refresh_token": creds.refresh_token,
                "token_uri": creds.token_uri,
                "client_id": creds.client_id,
                "client_secret": creds.client_secret,
                "scopes": list(creds.scopes or DRIVE_SCOPES),
                "expiry": creds.expiry.isoformat() if creds.expiry else None,
            },
        )
        return {"ok": True, "user_id": user_id, "scopes": list(creds.scopes or DRIVE_SCOPES)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def get_user_credentials(user_id: str):
    token_payload = get_drive_tokens(user_id)
    if not token_payload:
        return None
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
    except Exception:
        return None

    try:
        creds = Credentials(
            token=token_payload.get("token"),
            refresh_token=token_payload.get("refresh_token"),
            token_uri=token_payload.get("token_uri"),
            client_id=token_payload.get("client_id"),
            client_secret=token_payload.get("client_secret"),
            scopes=token_payload.get("scopes") or DRIVE_SCOPES,
        )
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            save_drive_tokens(
                user_id,
                {
                    **token_payload,
                    "token": creds.token,
                    "expiry": creds.expiry.isoformat() if creds.expiry else None,
                    "scopes": list(creds.scopes or DRIVE_SCOPES),
                },
            )
        return creds
    except Exception:
        return None


def get_google_service(user_id: str, api_name: str, api_version: str):
    creds = get_user_credentials(user_id)
    if creds is None:
        return None
    try:
        from googleapiclient.discovery import build

        return build(api_name, api_version, credentials=creds, cache_discovery=False)
    except Exception:
        return None


def get_drive_status(user_id: str) -> dict:
    oauth_status = get_drive_oauth_config_status()
    payload = get_drive_tokens(user_id)
    if not payload:
        if not oauth_status["oauth_configured"]:
            message = (
                "Google Drive is not connected. "
                "Google Drive OAuth is not configured on the server "
                "(DRIVE_CLIENT_ID/DRIVE_CLIENT_SECRET missing)."
            )
        else:
            message = "Google Drive is not connected. Run /drive connect."
        return {
            "connected": False,
            "message": message,
            "last_sync": None,
            **oauth_status,
        }

    return {
        "connected": True,
        "message": "Google Drive connected.",
        "scopes": payload.get("scopes") or [],
        "token_expiry": payload.get("expiry"),
        "last_sync": payload.get("last_sync"),
        **oauth_status,
    }
