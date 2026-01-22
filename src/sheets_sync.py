"""
Google Sheets Sync

Handles synchronization of memory metadata to Google Sheets
for visual management and audit logging.

For TDD testing, this module uses an in-memory store that can be
swapped out for actual Google Sheets API when credentials are available.
"""

import time
from datetime import datetime, timezone
from typing import Optional

from .agent import Memory

# WARNING: In-memory store for TDD testing only. NOT thread-safe.
# Production must use actual Google Sheets API with proper error handling.
# Structure: list of row dictionaries with columns: ID, Date, Type, Preview, Status, Link
SHEET_PREVIEW_LENGTH = 50  # Max characters for sheet preview column
LOG_INPUT_MAX_LENGTH = 100  # Max characters for log input column
_sheets_store: list[dict] = []

# Error simulation for testing (F038)
_simulate_sheets_failure: bool = False

# Retry queue for failed Sheets operations
_sheets_retry_queue: list[dict] = []


class SheetsError(Exception):
    """Exception raised when Sheets operation fails."""

    pass


def simulate_sheets_failure(enabled: bool = True) -> None:
    """Enable/disable simulated Sheets failures for testing."""
    global _simulate_sheets_failure
    _simulate_sheets_failure = enabled


def clear_sheets_retry_queue() -> None:
    """Clear the Sheets retry queue. Used for test isolation."""
    global _sheets_retry_queue
    _sheets_retry_queue = []


def get_sheets_retry_queue() -> list[dict]:
    """Get the current Sheets retry queue. Used for test verification."""
    return _sheets_retry_queue

# In-memory store for system logs (TDD testing only)
# Structure: list of log entries with columns: Timestamp, Input, Action, Confidence, Latency
_logs_store: list[dict] = []


def clear_sheets_store() -> None:
    """
    Clear the in-memory sheets store. Used for test isolation.
    """
    global _sheets_store
    _sheets_store = []


def get_sheets_store() -> list[dict]:
    """
    Get the current sheets store. Used for test verification.

    Returns:
        The current sheets store as a list of row dictionaries
    """
    return _sheets_store


def count_sheets_rows(prefix: str | None = None) -> int:
    """
    Count rows in the sheets store, optionally filtered by ID prefix.

    Args:
        prefix: Optional prefix to filter memory IDs (e.g., "sync-test-")

    Returns:
        Number of rows matching the filter
    """
    if prefix is None:
        return len(_sheets_store)
    return sum(1 for row in _sheets_store if row.get("ID", "").startswith(prefix))


def get_all_sheet_ids(prefix: str | None = None) -> list[str]:
    """
    Get all memory IDs from sheets, optionally filtered by prefix.

    Args:
        prefix: Optional prefix to filter memory IDs

    Returns:
        List of memory IDs matching the filter
    """
    if prefix is None:
        return [row.get("ID", "") for row in _sheets_store]
    return [row.get("ID", "") for row in _sheets_store if row.get("ID", "").startswith(prefix)]


def clear_logs_store() -> None:
    """
    Clear the in-memory logs store. Used for test isolation.
    """
    global _logs_store
    _logs_store = []


def get_logs_store() -> list[dict]:
    """
    Get the current logs store. Used for test verification.

    Returns:
        The current logs store as a list of log entry dictionaries
    """
    return _logs_store


def append_to_master_index(memory: Memory, allow_retry: bool = True) -> bool:
    """
    Append a new row to the Master_Index sheet.

    Columns: ID, Date, Type, Preview, Status, Link

    For TDD testing, this appends to an in-memory store.
    In production, this will append to a Google Sheet.

    Args:
        memory: The memory to add
        allow_retry: If True and sync fails, queue for retry

    Returns:
        True if successful

    Raises:
        SheetsError: If sync fails and retry is not allowed
    """
    global _simulate_sheets_failure, _sheets_retry_queue

    # Check for simulated failure
    if _simulate_sheets_failure:
        # Queue for retry if enabled
        if allow_retry:
            _sheets_retry_queue.append(
                {"operation": "append", "memory": memory, "timestamp": time.time()}
            )
        raise SheetsError("Simulated Sheets sync failure")

    # Create preview (first SHEET_PREVIEW_LENGTH chars of content)
    preview = (
        memory.text[:SHEET_PREVIEW_LENGTH]
        if len(memory.text) > SHEET_PREVIEW_LENGTH
        else memory.text
    )

    # Get status value - handle both MemoryStatus enum and string
    status_value = (
        memory.status.value if hasattr(memory.status, "value") else memory.status
    )

    row = {
        "ID": memory.id,
        "Date": memory.created_at,
        "Type": memory.memory_type.value,
        "Preview": preview,
        "Status": status_value,
        "Link": memory.gcs_uri or "",
    }

    _sheets_store.append(row)
    return True


def update_master_index(memory_id: str, updates: dict) -> bool:
    """
    Update an existing row in Master_Index.

    For TDD testing, this updates the in-memory sheets store.
    In production, this will update the Google Sheet row.

    Args:
        memory_id: The ID to find
        updates: Dictionary of column updates (e.g., {"Preview": "new text...", "Type": "Task"})

    Returns:
        True if row was found and updated, False if not found
    """
    # Find the row with matching ID
    for row in _sheets_store:
        if row.get("ID") == memory_id:
            # Apply all updates to the row
            for key, value in updates.items():
                row[key] = value
            return True

    # Row not found
    return False


def delete_from_master_index(memory_id: str) -> bool:
    """
    Remove a row from Master_Index.

    For TDD testing, this removes from the in-memory sheets store.
    In production, this will delete the Google Sheet row.

    Args:
        memory_id: The ID to remove

    Returns:
        True if row was found and deleted, False if not found
    """
    global _sheets_store

    # Find and remove the row with matching ID
    for i, row in enumerate(_sheets_store):
        if row.get("ID") == memory_id:
            _sheets_store.pop(i)
            return True

    # Row not found
    return False


def log_action(
    input_text: str, action: str, confidence: float, latency_ms: int
) -> bool:
    """
    Log an action to the _System_Logs sheet.

    For TDD testing, this appends to an in-memory log store.
    In production, this will append to a Google Sheet tab.

    Args:
        input_text: The user's raw input (truncated to LOG_INPUT_MAX_LENGTH chars)
        action: What happened (e.g., "Saved to Tasks")
        confidence: The classification confidence (0.00 to 1.00)
        latency_ms: Processing time in milliseconds

    Returns:
        True if successful
    """
    # Create log entry with required columns
    log_entry = {
        "Timestamp": datetime.now(timezone.utc).isoformat(),
        "Input": input_text[:LOG_INPUT_MAX_LENGTH],  # Truncate long inputs
        "Action": action,
        "Confidence": f"{confidence:.2f}",
        "Latency": latency_ms,
    }

    _logs_store.append(log_entry)
    return True


def get_sheet_client():
    """
    Get an authenticated Google Sheets API client.

    Returns:
        Google Sheets API service object
    """
    # TODO: Implement Sheets client initialization
    raise NotImplementedError("Sheets client not yet implemented")
