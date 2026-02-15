"""Tests for Google Docs conversation mirror helpers."""

from src.infrastructure.integrations.drive_docs import (
    choose_constrained_doc_path,
    clear_drive_docs_store,
    enable_mock_drive_docs,
    get_mock_drive_docs,
    mirror_chat_turn_to_google_doc,
)


def test_choose_path_is_constrained_under_fixed_root():
    plan = choose_constrained_doc_path(
        user_message="what's my income in january",
        assistant_response="Income Summary...",
    )

    assert plan["path"].startswith("Cortex Memory/")
    assert len(plan["folder_parts"]) <= 3
    assert plan["doc_title"].endswith("Cortex Chat")


def test_mock_mode_appends_to_same_doc_path():
    clear_drive_docs_store()
    enable_mock_drive_docs("u1")

    first = mirror_chat_turn_to_google_doc("u1", "hello", "world")
    second = mirror_chat_turn_to_google_doc("u1", "second", "reply")

    assert first["ok"] is True
    assert second["ok"] is True
    assert first["path"] == second["path"]

    docs = get_mock_drive_docs("u1")
    content = docs[first["path"]]
    assert "User: hello" in content
    assert "Assistant: world" in content
    assert "User: second" in content
    assert "Assistant: reply" in content


def test_returns_error_when_drive_not_connected_but_does_not_throw():
    clear_drive_docs_store()

    result = mirror_chat_turn_to_google_doc("u2", "hello", "world")

    assert result["ok"] is False
    assert "Drive not connected" in result["error"]
