"""
Regression tests for duplicate PDF reprocess retries.
"""

from unittest.mock import patch

from src.main import _process_pdf_document


def _statement_result() -> dict:
    return {
        "type": "credit_card_statement",
        "account": "Neo Financial",
        "transactions_saved": 1,
        "duplicates_skipped": 0,
        "total_charges": 123.45,
        "total_credits": 0.0,
        "net_total": 123.45,
        "categories": [("Other", 123.45)],
    }


def test_reprocess_retry_is_skipped_while_file_is_in_flight():
    sent_messages: list[str] = []

    with (
        patch("src.telegram_bot.is_pdf_document", return_value=True),
        patch("src.telegram_bot.download_document", return_value=(b"pdf-bytes", "statement.pdf", "application/pdf")),
        patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text: sent_messages.append(text)),
        patch("src.sheets_sync.get_file_hash", return_value="abc123"),
        patch("src.sheets_sync.is_file_processing", return_value=True),
        patch("src.sheets_sync.is_file_processed", return_value=True),
        patch("src.sheets_sync.record_processed_file") as record_mock,
        patch("src.sheets_sync.mark_file_completed") as complete_mock,
        patch("src.sheets_sync.log_action"),
        patch("src.cortex_agent.detect_pdf_type"),
        patch("src.cortex_agent.process_credit_card_statement") as process_cc_mock,
    ):
        _process_pdf_document(12345, {"mime_type": "application/pdf", "file_id": "doc-1"}, "#reprocess")

    process_cc_mock.assert_not_called()
    record_mock.assert_not_called()
    complete_mock.assert_not_called()
    assert any("already being processed" in msg.lower() for msg in sent_messages)


def test_reprocess_still_runs_when_file_is_not_in_flight():
    sent_messages: list[str] = []

    with (
        patch("src.telegram_bot.is_pdf_document", return_value=True),
        patch("src.telegram_bot.download_document", return_value=(b"pdf-bytes", "statement.pdf", "application/pdf")),
        patch("src.telegram_bot.send_message", side_effect=lambda _chat_id, text: sent_messages.append(text)),
        patch("src.sheets_sync.get_file_hash", return_value="abc123"),
        patch("src.sheets_sync.is_file_processing", return_value=False),
        patch("src.sheets_sync.is_file_processed", return_value=True),
        patch("src.sheets_sync.record_processed_file", return_value=True) as record_mock,
        patch("src.sheets_sync.mark_file_completed", return_value=True) as complete_mock,
        patch("src.sheets_sync.log_action"),
        patch(
            "src.cortex_agent.detect_pdf_type",
            return_value={"type": "credit_card_statement", "account_name": "Neo Financial"},
        ),
        patch("src.cortex_agent.process_credit_card_statement", return_value=_statement_result()) as process_cc_mock,
    ):
        _process_pdf_document(12345, {"mime_type": "application/pdf", "file_id": "doc-1"}, "#reprocess")

    process_cc_mock.assert_called_once()
    record_mock.assert_called_once()
    complete_mock.assert_called_once_with("abc123")
    assert any("Credit Card Statement Processed!" in msg for msg in sent_messages)
