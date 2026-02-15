"""Tests for digest check-in behavior and route wiring."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from src.cortex_agent import Memory, MemoryStatus, MemoryType, _memory_store
from src.main import app
from src.services.cortex.digest_service import build_checkin_nudge


_EST = timezone(timedelta(hours=-5))
_CHAT_ID = 5240954069


def _create_overdue_task(task_id: str = "task-overdue") -> None:
    now = datetime(2026, 2, 14, 9, 0, tzinfo=_EST)
    overdue = "2026-02-01"
    memory = Memory(
        id=task_id,
        text="Overdue follow-up",
        memory_type=MemoryType.TASK,
        status=MemoryStatus.PENDING,
        confidence=0.9,
        entities={"due_date": overdue},
        created_at=now.isoformat(),
    )
    _memory_store[task_id] = memory


def test_checkin_respects_quiet_hours(monkeypatch):
    _create_overdue_task()
    monkeypatch.setenv("DIGEST_CHECKIN_ENABLED", "true")
    monkeypatch.setenv("DIGEST_QUIET_HOURS", "21:00-08:00")

    with patch("src.sheets_sync.get_upcoming_bills", return_value=[]):
        should_send, message, meta = build_checkin_nudge(
            chat_id=_CHAT_ID,
            now=datetime(2026, 2, 12, 22, 15, tzinfo=_EST),
        )

    assert should_send is False
    assert message == ""
    assert meta["reason"] == "quiet_hours"


def test_checkin_respects_weekday_daily_limit(monkeypatch):
    _create_overdue_task()
    monkeypatch.setenv("DIGEST_CHECKIN_ENABLED", "true")
    monkeypatch.setenv("DIGEST_QUIET_HOURS", "23:00-05:00")

    with patch("src.sheets_sync.get_upcoming_bills", return_value=[]):
        first = build_checkin_nudge(chat_id=_CHAT_ID, now=datetime(2026, 2, 12, 9, 0, tzinfo=_EST))
        second = build_checkin_nudge(chat_id=_CHAT_ID, now=datetime(2026, 2, 12, 11, 0, tzinfo=_EST))
        third = build_checkin_nudge(chat_id=_CHAT_ID, now=datetime(2026, 2, 12, 13, 0, tzinfo=_EST))

    assert first[0] is True
    assert second[0] is True
    assert third[0] is False
    assert third[2]["reason"] == "daily_limit"


def test_checkin_noop_without_actionable_trigger(monkeypatch):
    monkeypatch.setenv("DIGEST_CHECKIN_ENABLED", "true")
    monkeypatch.setenv("DIGEST_QUIET_HOURS", "23:00-05:00")

    with patch("src.sheets_sync.get_upcoming_bills", return_value=[]):
        should_send, message, meta = build_checkin_nudge(
            chat_id=_CHAT_ID,
            now=datetime(2026, 2, 12, 10, 0, tzinfo=_EST),
        )

    assert should_send is False
    assert message == ""
    assert meta["reason"] == "no_trigger"


def test_checkin_idempotency_prevents_duplicate_hourly_send(monkeypatch):
    _create_overdue_task()
    monkeypatch.setenv("DIGEST_CHECKIN_ENABLED", "true")
    monkeypatch.setenv("DIGEST_QUIET_HOURS", "23:00-05:00")

    with patch("src.sheets_sync.get_upcoming_bills", return_value=[]):
        first = build_checkin_nudge(chat_id=_CHAT_ID, now=datetime(2026, 2, 12, 10, 5, tzinfo=_EST))
        second = build_checkin_nudge(chat_id=_CHAT_ID, now=datetime(2026, 2, 12, 10, 25, tzinfo=_EST))

    assert first[0] is True
    assert second[0] is False
    assert second[2]["reason"] == "duplicate_window"


def test_digest_checkin_route_sends_when_builder_requests_send():
    sent_messages: list[str] = []

    with (
        patch(
            "src.services.cortex.digest_service.build_checkin_nudge",
            return_value=(True, "Check-in body", {"reason": "sent"}),
        ),
        patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)),
    ):
        with app.test_client() as client:
            response = client.post("/digest/checkin")

    assert response.status_code == 200
    assert response.get_json()["status"] == "sent"
    assert sent_messages == ["Check-in body"]


def test_digest_checkin_route_skips_when_builder_says_no_send():
    sent_messages: list[str] = []

    with (
        patch(
            "src.services.cortex.digest_service.build_checkin_nudge",
            return_value=(False, "", {"reason": "no_trigger"}),
        ),
        patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)),
    ):
        with app.test_client() as client:
            response = client.post("/digest/checkin")

    assert response.status_code == 200
    assert response.get_json()["status"] == "skipped"
    assert sent_messages == []
