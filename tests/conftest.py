"""
Pytest Configuration and Fixtures

Provides shared fixtures for Cortex tests.
"""

import os
from typing import Generator

import pytest


@pytest.fixture(autouse=True)
def cleanup_stores():
    """
    Clear in-memory stores before and after each test.

    This ensures test isolation - one test's data doesn't
    affect another test's results. (H003 fix)
    """
    from src.firestore_client import (
        clear_memory_store,
        clear_deleted_store,
        clear_retry_queue,
        simulate_firestore_failure,
    )
    from src.sheets_sync import (
        clear_logs_store,
        clear_sheets_store,
        clear_sheets_retry_queue,
        simulate_sheets_failure,
    )
    from src.agent import clear_conversation_context, clear_rate_limiter
    from src.app.handlers.telegram_dedupe import clear_update_claims_store
    from src.cortex_agent import _memory_store
    from src.services.cortex.digest_action_service import clear_digest_action_store
    from src.services.cortex.digest_service import clear_checkin_history
    from src.infrastructure.integrations.drive_auth import clear_drive_auth_stores
    from src.services.cortex.drive_kb_service import clear_drive_kb_stores
    from src.infrastructure.integrations.drive_docs import clear_drive_docs_store
    from src.services.cortex.task_tracker_service import clear_task_tracker_store

    clear_memory_store()
    clear_deleted_store()
    clear_retry_queue()
    clear_sheets_store()
    clear_logs_store()
    clear_sheets_retry_queue()
    clear_conversation_context()
    clear_rate_limiter()
    clear_update_claims_store()
    _memory_store.clear()
    clear_digest_action_store()
    clear_checkin_history()
    clear_drive_auth_stores()
    clear_drive_kb_stores()
    clear_drive_docs_store()
    clear_task_tracker_store()
    simulate_firestore_failure(False)
    simulate_sheets_failure(False)
    yield
    clear_memory_store()
    clear_deleted_store()
    clear_retry_queue()
    clear_sheets_store()
    clear_logs_store()
    clear_sheets_retry_queue()
    clear_conversation_context()
    clear_rate_limiter()
    clear_update_claims_store()
    _memory_store.clear()
    clear_digest_action_store()
    clear_checkin_history()
    clear_drive_auth_stores()
    clear_drive_kb_stores()
    clear_drive_docs_store()
    clear_task_tracker_store()
    simulate_firestore_failure(False)
    simulate_sheets_failure(False)


@pytest.fixture
def test_memory_text() -> str:
    """Sample memory text for testing."""
    return "TEST_MEMORY_12345_VERIFY_ME"


@pytest.fixture
def sample_task_inputs() -> list[str]:
    """Sample inputs that should be classified as Task."""
    return [
        "Buy milk",
        "Call dentist tomorrow",
        "Pay electric bill",
        "Remind me to call Sarah",
    ]


@pytest.fixture
def sample_event_inputs() -> list[str]:
    """Sample inputs that should be classified as Event."""
    return [
        "Doctor appointment March 15",
        "Mom's birthday next week",
        "Team meeting at 3pm",
    ]


@pytest.fixture
def sample_inventory_inputs() -> list[str]:
    """Sample inputs that should be classified as Inventory."""
    return [
        "Fridge: eggs, milk, cheese",
        "Pantry has rice, pasta, beans",
        "Running low on coffee",
    ]


@pytest.fixture
def sample_note_inputs() -> list[str]:
    """Sample inputs that should be classified as Note."""
    return [
        "John said budget is approved",
        "Password hint: favorite pet",
        "Meeting takeaway: focus on Q2",
    ]


@pytest.fixture
def sample_memory_inputs() -> list[str]:
    """Sample inputs that should be classified as Memory."""
    return [
        "Emma took her first steps today!",
        "Amazing sunset at the beach",
        "Family dinner was wonderful",
    ]


@pytest.fixture
def sample_project_inputs() -> list[str]:
    """Sample inputs that should be classified as Project."""
    return [
        "Starting kitchen renovation project",
        "New project: Learn Spanish",
        "Q1 product launch planning",
    ]


@pytest.fixture
def sample_idea_inputs() -> list[str]:
    """Sample inputs that should be classified as Idea."""
    return [
        "What if we tried meal prepping?",
        "App idea: grocery list tracker",
        "Gift idea for mom: cooking class",
    ]


@pytest.fixture
def ambiguous_inputs() -> list[str]:
    """Sample inputs with low confidence scores."""
    return [
        "Blueberries",
        "X",
        "...",
    ]
