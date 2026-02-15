"""Regression tests for Telegram PDF webhook idempotency."""

from unittest.mock import patch

from src.main import app
from src.task_queue import build_pdf_task_id


def _payload(update_id: int, message_id: int, caption: str = "#reprocess") -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "chat": {"id": 5240954069},
            "caption": caption,
            "document": {
                "file_id": "doc-abc",
                "file_name": "statement.pdf",
                "mime_type": "application/pdf",
            },
        },
    }


def test_duplicate_update_is_ignored_before_pdf_processing():
    with (
        patch("src.telegram_bot.is_pdf_document", return_value=True),
        patch("src.app.routes.webhooks.should_use_async_pdf", return_value=False),
        patch("src.app.routes.webhooks.claim_update_once", side_effect=[True, False]),
        patch("src.app.routes.webhooks.process_pdf_document") as process_pdf_mock,
    ):
        with app.test_client() as client:
            response_1 = client.post("/telegram", json=_payload(update_id=1001, message_id=10))
            response_2 = client.post("/telegram", json=_payload(update_id=1001, message_id=10))

    assert response_1.status_code == 200
    assert response_2.status_code == 200
    process_pdf_mock.assert_called_once()


def test_new_reprocess_message_still_processes_once_per_update():
    with (
        patch("src.telegram_bot.is_pdf_document", return_value=True),
        patch("src.app.routes.webhooks.should_use_async_pdf", return_value=False),
        patch("src.app.routes.webhooks.claim_update_once", side_effect=[True, True]),
        patch("src.app.routes.webhooks.process_pdf_document") as process_pdf_mock,
    ):
        with app.test_client() as client:
            response_1 = client.post("/telegram", json=_payload(update_id=2001, message_id=20))
            response_2 = client.post("/telegram", json=_payload(update_id=2002, message_id=21))

    assert response_1.status_code == 200
    assert response_2.status_code == 200
    assert process_pdf_mock.call_count == 2


def test_task_id_is_stable_per_update_identity():
    first = build_pdf_task_id("u:777")
    second = build_pdf_task_id("u:777")
    third = build_pdf_task_id("u:778")

    assert first is not None
    assert first == second
    assert first != third
