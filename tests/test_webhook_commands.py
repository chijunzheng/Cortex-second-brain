"""Tests for command and NL behavior in webhook routes."""

from unittest.mock import patch

from src.main import app


def _telegram_payload(text: str) -> dict:
    return {
        "message": {
            "chat": {"id": 5240954069},
            "text": text,
        }
    }


def _chat_payload(text: str) -> dict:
    return {
        "message": {
            "text": text,
            "sender": {"name": "test_user"},
        }
    }


def test_dashboard_accepts_named_month():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.domain.finance.digests.spending_digest.generate_dashboard_summary",
            return_value={"month_label": "January 2026"},
        ) as dashboard_mock,
        patch(
            "src.domain.finance.digests.spending_digest.format_dashboard_telegram",
            return_value="dashboard body",
        ),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/dashboard january"))

    assert response.status_code == 200
    dashboard_mock.assert_called_once_with(
        months_included=1,
        start_date="2026-01-01",
        end_date="2026-01-31",
        period_label="January 2026",
        period_mode="single_month",
    )
    assert sent_messages[0][0] == "Building your dashboard..."
    assert sent_messages[1][0] == "dashboard body"


def test_dashboard_accepts_month_range():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.domain.finance.digests.spending_digest.generate_dashboard_summary",
            return_value={"month_label": "Jan 2026 - Mar 2026"},
        ) as dashboard_mock,
        patch(
            "src.domain.finance.digests.spending_digest.format_dashboard_telegram",
            return_value="dashboard range body",
        ),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/dashboard jan-mar 2026"))

    assert response.status_code == 200
    dashboard_mock.assert_called_once_with(
        months_included=3,
        start_date="2026-01-01",
        end_date="2026-03-31",
        period_label="Jan 2026 - Mar 2026",
        period_mode="range",
    )
    assert sent_messages[1][0] == "dashboard range body"


def test_spending_accepts_named_month():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.domain.finance.digests.spending_digest.generate_spending_digest",
            return_value={"period": "month", "period_label": "February 2026"},
        ) as spending_mock,
        patch(
            "src.domain.finance.digests.spending_digest.format_digest_telegram",
            return_value="spending body",
        ),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/spending february"))

    assert response.status_code == 200
    spending_mock.assert_called_once_with(
        period="month",
        start_date="2026-02-01",
        end_date="2026-02-28",
        period_label="February 2026",
        months_included=1,
    )
    assert sent_messages[0][0] == "Building your spending digest..."
    assert sent_messages[1][0] == "spending body"


def test_nl_income_query_is_handled_without_agent_fallback():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.domain.finance.digests.spending_digest.generate_dashboard_summary",
            return_value={
                "month_label": "January 2026",
                "income_total": 4000.0,
                "expense_total": 2500.0,
                "net_cashflow": 1500.0,
                "savings_rate": 37.5,
            },
        ) as dashboard_mock,
        patch("src.cortex_agent.process_message") as process_mock,
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("what's my income in january"))

    assert response.status_code == 200
    process_mock.assert_not_called()
    assert dashboard_mock.called
    assert "Income Summary (January 2026)" in sent_messages[0][0]
    assert "Income: $4,000.00" in sent_messages[0][0]


def test_telegram_capability_prompt_lists_extended_supported_commands():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch("src.cortex_agent.process_message") as process_mock,
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("list slash commands you support"))

    assert response.status_code == 200
    process_mock.assert_not_called()
    body = sent_messages[0][0]
    assert "/dashboard [period]" in body
    assert "/spending [period]" in body
    assert "/kb <query>" in body
    assert "/drive status" in body


def test_commands_slash_returns_catalog():
    sent_messages: list[tuple[str, str | None]] = []

    with patch(
        "src.telegram_bot.send_message",
        side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/commands"))

    assert response.status_code == 200
    body = sent_messages[0][0]
    assert "Supported / commands:" in body
    assert "/workout <data>" in body
    assert "/kb sync" in body


def test_telegram_agent_responses_use_markdown_parse_mode_with_readable_text():
    with (
        patch("src.cortex_agent.process_message", return_value="**bold** list item"),
        patch("src.sheets_sync.log_action"),
        patch("src.telegram_bot.send_message") as send_message_mock,
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("summarize my week"))

    assert response.status_code == 200
    send_message_mock.assert_called_once_with(5240954069, "bold list item", parse_mode="Markdown")


def test_chat_capability_prompt_lists_supported_commands():
    with patch("src.cortex_agent.process_message") as process_mock:
        with app.test_client() as client:
            response = client.post("/chat", json=_chat_payload("what can you do"))

    assert response.status_code == 200
    process_mock.assert_not_called()
    payload = response.get_json()
    assert "/dashboard [period]" in payload["text"]
    assert "/drive connect" in payload["text"]


def test_tracker_set_command_connects_sheet():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.services.cortex.task_tracker_service.set_tracker_sheet",
            return_value={"ok": True, "message": "Tracker sheet connected: abc (Sheet1)"},
        ) as set_mock,
    ):
        with app.test_client() as client:
            response = client.post(
                "/telegram",
                json=_telegram_payload("/tracker set https://docs.google.com/spreadsheets/d/abc/edit"),
            )

    assert response.status_code == 200
    set_mock.assert_called_once()
    assert "Tracker sheet connected" in sent_messages[0][0]


def test_tracker_status_command_reports_connection():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.services.cortex.task_tracker_service.get_tracker_status",
            return_value={
                "ok": True,
                "connected": True,
                "title": "Commitments",
                "active_sheet": "Sheet1",
                "row_count": 12,
                "spreadsheet_id": "abc",
            },
        ),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/tracker status"))

    assert response.status_code == 200
    assert "Tracker Status" in sent_messages[0][0]
    assert "Connected: yes" in sent_messages[0][0]
    assert "Rows: 12" in sent_messages[0][0]


def test_drive_ls_command_lists_items():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch(
            "src.services.cortex.drive_kb_service.list_drive_items",
            return_value={
                "ok": True,
                "items": [{"name": "Cortex Memory", "is_folder": True, "webViewLink": "https://drive.google.com/x"}],
            },
        ),
        patch("src.services.cortex.drive_kb_service.format_drive_items_for_telegram", return_value="Drive Items (1)"),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("/drive ls"))

    assert response.status_code == 200
    assert sent_messages[0][0] == "Drive Items (1)"


def test_nl_drive_structure_request_avoids_agent_fallback():
    sent_messages: list[tuple[str, str | None]] = []

    with (
        patch(
            "src.telegram_bot.send_message",
            side_effect=lambda _chat_id, text, parse_mode=None: sent_messages.append((text, parse_mode)),
        ),
        patch("src.cortex_agent.process_message") as process_mock,
        patch(
            "src.services.cortex.drive_kb_service.list_drive_items",
            return_value={"ok": True, "items": []},
        ),
        patch("src.services.cortex.drive_kb_service.format_drive_items_for_telegram", return_value="No Drive items found."),
    ):
        with app.test_client() as client:
            response = client.post("/telegram", json=_telegram_payload("what's my google drive folder structure"))

    assert response.status_code == 200
    process_mock.assert_not_called()
    assert sent_messages[0][0] == "No Drive items found."
