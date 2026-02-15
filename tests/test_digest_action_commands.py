"""Tests for digest code check-off commands."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from src.cortex_agent import Memory, MemoryStatus, MemoryType, _memory_store
from src.main import app
from src.services.cortex.digest_action_service import issue_digest_codes


_EST = timezone(timedelta(hours=-5))
_CHAT_ID = 5240954069


def _telegram_payload(text: str) -> dict:
    return {
        "message": {
            "chat": {"id": _CHAT_ID},
            "text": text,
        }
    }


def _create_pending_task(task_id: str, text: str) -> None:
    memory = Memory(
        id=task_id,
        text=text,
        memory_type=MemoryType.TASK,
        status=MemoryStatus.PENDING,
        confidence=0.9,
        entities={},
        created_at=datetime.now(_EST).isoformat(),
    )
    _memory_store[task_id] = memory


def test_tick_marks_task_done_from_digest_code():
    _create_pending_task("task-1", "Pay rent")
    issue_digest_codes(
        chat_id=_CHAT_ID,
        tasks=[{"id": "task-1", "text": "Pay rent"}],
        bills=[],
        now=datetime(2026, 2, 14, 8, 0, tzinfo=_EST),
    )

    sent_messages: list[str] = []
    with patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/tick T1"))

    assert response.status_code == 200
    assert "Applied:" in sent_messages[-1]
    assert "T1 [task]" in sent_messages[-1]
    assert _memory_store["task-1"].status == MemoryStatus.DONE


def test_paid_marks_bill_from_digest_code():
    issue_digest_codes(
        chat_id=_CHAT_ID,
        tasks=[],
        bills=[{"account": "CIBC Visa", "due_date": "2026-02-14"}],
        now=datetime(2026, 2, 14, 8, 0, tzinfo=_EST),
    )

    sent_messages: list[str] = []
    with patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/paid B1"))

    assert response.status_code == 200
    assert "Applied:" in sent_messages[-1]
    assert "B1 [bill]" in sent_messages[-1]


def test_tick_supports_mixed_task_and_bill_codes():
    _create_pending_task("task-2", "Submit expense report")
    issue_digest_codes(
        chat_id=_CHAT_ID,
        tasks=[{"id": "task-2", "text": "Submit expense report"}],
        bills=[{"account": "Amex Gold", "due_date": "2026-02-15"}],
        now=datetime(2026, 2, 14, 8, 0, tzinfo=_EST),
    )

    sent_messages: list[str] = []
    with patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/tick T1 B1"))

    assert response.status_code == 200
    assert "T1 [task]" in sent_messages[-1]
    assert "B1 [bill]" in sent_messages[-1]


def test_invalid_or_expired_codes_are_rejected():
    sent_messages: list[str] = []
    with patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/tick Z9"))

    assert response.status_code == 200
    assert "Not applied:" in sent_messages[-1]
    assert "code not found" in sent_messages[-1]


def test_reused_code_is_rejected_after_successful_apply():
    _create_pending_task("task-3", "Finalize tax notes")
    issue_digest_codes(
        chat_id=_CHAT_ID,
        tasks=[{"id": "task-3", "text": "Finalize tax notes"}],
        bills=[],
        now=datetime(2026, 2, 14, 8, 0, tzinfo=_EST),
    )

    sent_messages: list[str] = []
    with patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append(text)):
        with app.test_client() as client:
            first_response = client.post("/telegram", json=_telegram_payload("/tick T1"))
            second_response = client.post("/telegram", json=_telegram_payload("/tick T1"))

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert "Applied:" in sent_messages[-2]
    assert "already used" in sent_messages[-1]
