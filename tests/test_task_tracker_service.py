"""Tests for task tracker sheet service."""

from src.services.cortex.task_tracker_service import (
    clear_task_tracker_store,
    extract_spreadsheet_id,
    get_tracker_binding,
    set_tracker_sheet,
)


def test_extract_spreadsheet_id_from_url_and_raw_id():
    url = "https://docs.google.com/spreadsheets/d/1sy4HQwqA2IUJ8HS5jKM1O80j_8SG5RLbvXgRx2YqXYo/edit#gid=0"
    sid = extract_spreadsheet_id(url)
    assert sid == "1sy4HQwqA2IUJ8HS5jKM1O80j_8SG5RLbvXgRx2YqXYo"

    raw = "1sy4HQwqA2IUJ8HS5jKM1O80j_8SG5RLbvXgRx2YqXYo"
    assert extract_spreadsheet_id(raw) == raw


def test_set_tracker_sheet_rejects_invalid_id():
    clear_task_tracker_store()
    result = set_tracker_sheet("u1", "not-a-sheet")

    assert result["ok"] is False
    assert "Invalid spreadsheet" in result["error"]


def test_binding_uses_default_when_not_set():
    clear_task_tracker_store()
    binding = get_tracker_binding("u1")

    assert "spreadsheet_id" in binding
    assert "sheet_name" in binding
