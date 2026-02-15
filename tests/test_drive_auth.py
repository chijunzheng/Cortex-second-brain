"""Tests for Drive OAuth token storage/status helpers."""

from src.infrastructure.integrations.drive_auth import (
    clear_drive_auth_stores,
    get_drive_status,
    get_drive_tokens,
    save_drive_tokens,
)


def test_drive_status_disconnected_when_no_token():
    clear_drive_auth_stores()

    status = get_drive_status("u1")

    assert status["connected"] is False
    assert "not connected" in status["message"].lower()


def test_drive_token_storage_and_status():
    clear_drive_auth_stores()

    save_drive_tokens(
        "u1",
        {
            "token": "abc",
            "refresh_token": "refresh",
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": "cid",
            "client_secret": "secret",
            "scopes": ["https://www.googleapis.com/auth/drive"],
            "expiry": "2026-03-01T00:00:00+00:00",
            "last_sync": "2026-02-15T01:02:03+00:00",
        },
    )

    token_payload = get_drive_tokens("u1")
    status = get_drive_status("u1")

    assert token_payload is not None
    assert token_payload["token"] == "abc"
    assert status["connected"] is True
    assert status["last_sync"] == "2026-02-15T01:02:03+00:00"
    assert "drive" in " ".join(status.get("scopes", []))
