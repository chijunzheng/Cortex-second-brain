"""
Google Sheets Sync

Handles synchronization of memory metadata to Google Sheets
for visual management and audit logging.

For TDD testing, this module uses an in-memory store that can be
swapped out for actual Google Sheets API when credentials are available.
"""

from typing import Optional

from .agent import Memory

# WARNING: In-memory store for TDD testing only. NOT thread-safe.
# Production must use actual Google Sheets API with proper error handling.
# Structure: list of row dictionaries with columns: ID, Date, Type, Preview, Status, Link
SHEET_PREVIEW_LENGTH = 50  # Max characters for sheet preview column
_sheets_store: list[dict] = []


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


def append_to_master_index(memory: Memory) -> bool:
    """
    Append a new row to the Master_Index sheet.

    Columns: ID, Date, Type, Preview, Status, Link

    For TDD testing, this appends to an in-memory store.
    In production, this will append to a Google Sheet.

    Args:
        memory: The memory to add

    Returns:
        True if successful
    """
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

    Args:
        memory_id: The ID to find
        updates: Dictionary of column updates

    Returns:
        True if successful
    """
    # TODO: Implement Sheets update
    # F021: Edit memory (sheets sync)
    raise NotImplementedError("Sheets update not yet implemented")


def delete_from_master_index(memory_id: str) -> bool:
    """
    Remove a row from Master_Index.

    Args:
        memory_id: The ID to remove

    Returns:
        True if successful
    """
    # TODO: Implement Sheets delete
    # F022: Delete memory (sheets sync)
    raise NotImplementedError("Sheets delete not yet implemented")


def log_action(
    input_text: str, action: str, confidence: float, latency_ms: int
) -> bool:
    """
    Log an action to the _System_Logs sheet.

    Args:
        input_text: The user's raw input
        action: What happened (e.g., "Saved to Tasks")
        confidence: The classification confidence
        latency_ms: Processing time in milliseconds

    Returns:
        True if successful
    """
    # TODO: Implement system logging
    # F015: System logging
    raise NotImplementedError("System logging not yet implemented")


def get_sheet_client():
    """
    Get an authenticated Google Sheets API client.

    Returns:
        Google Sheets API service object
    """
    # TODO: Implement Sheets client initialization
    raise NotImplementedError("Sheets client not yet implemented")
