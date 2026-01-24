"""
Google Sheets Sync

Handles synchronization of memory metadata to Google Sheets
for visual management and audit logging.

Architecture:
- Google Sheets stores plain text (human-readable master index)
- Firestore stores vector embeddings (for semantic search)
- 1:1 mapping: every memory goes to both stores
"""

import os
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

# Check environment
_USE_REAL_SHEETS = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_SPREADSHEET_ID = os.environ.get("CORTEX_SPREADSHEET_ID", "")

# Sheet configuration
SHEET_TEXT_MAX_LENGTH = 5000  # Store full text up to 5000 chars
LOG_INPUT_MAX_LENGTH = 100
MASTER_INDEX_SHEET = "Master_Index"
SYSTEM_LOGS_SHEET = "_System_Logs"
RECEIPTS_SHEET = "Receipts"
TRANSACTIONS_SHEET = "Transactions"
BUDGETS_SHEET = "Budgets"
PROCESSED_FILES_SHEET = "_Processed_Files"

# Receipt categories for auto-detection
RECEIPT_CATEGORIES = [
    "Food & Dining",
    "Groceries",
    "Transportation",
    "Shopping",
    "Entertainment",
    "Bills & Utilities",
    "Healthcare",
    "Travel",
    "Other"
]

# Lazy-loaded sheets service
_sheets_service = None

# In-memory stores for development/testing
_sheets_store: list[dict] = []
_logs_store: list[dict] = []
_processed_files_store: set[str] = set()  # Track processed file hashes

# Error simulation for testing
_simulate_sheets_failure: bool = False
_sheets_retry_queue: list[dict] = []


class SheetsError(Exception):
    """Exception raised when Sheets operation fails."""
    pass


def _get_sheets_service():
    """
    Get or create the Google Sheets API service.

    Uses Application Default Credentials (ADC) which work automatically
    on Cloud Run with the compute service account.
    """
    global _sheets_service

    if _sheets_service is None and _USE_REAL_SHEETS:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build
        import google.auth

        # Use ADC (works on Cloud Run)
        credentials, project = google.auth.default(
            scopes=['https://www.googleapis.com/auth/spreadsheets']
        )

        _sheets_service = build('sheets', 'v4', credentials=credentials)

    return _sheets_service


def _ensure_spreadsheet_setup():
    """
    Ensure the spreadsheet has the required sheets (Master_Index, _System_Logs, Receipts).
    Creates them if they don't exist.
    """
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        return

    service = _get_sheets_service()
    if not service:
        return

    try:
        # Get existing sheets
        spreadsheet = service.spreadsheets().get(
            spreadsheetId=_SPREADSHEET_ID
        ).execute()

        existing_sheets = {
            sheet['properties']['title']
            for sheet in spreadsheet.get('sheets', [])
        }

        requests = []

        # Create Master_Index if missing
        if MASTER_INDEX_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': MASTER_INDEX_SHEET}
                }
            })

        # Create _System_Logs if missing
        if SYSTEM_LOGS_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': SYSTEM_LOGS_SHEET}
                }
            })

        # Create Receipts if missing
        if RECEIPTS_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': RECEIPTS_SHEET}
                }
            })

        # Create Transactions if missing (unified financial tracker)
        if TRANSACTIONS_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': TRANSACTIONS_SHEET}
                }
            })

        # Create Budgets if missing
        if BUDGETS_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': BUDGETS_SHEET}
                }
            })

        # Create _Processed_Files if missing (for duplicate detection)
        if PROCESSED_FILES_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': PROCESSED_FILES_SHEET}
                }
            })

        if requests:
            service.spreadsheets().batchUpdate(
                spreadsheetId=_SPREADSHEET_ID,
                body={'requests': requests}
            ).execute()

            # Add headers to new sheets
            _add_headers_if_needed()

    except Exception as e:
        print(f"[Sheets] Setup error: {e}")


def _add_headers_if_needed():
    """Add header rows to sheets if they're empty."""
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        return

    service = _get_sheets_service()
    if not service:
        return

    try:
        # Check if Master_Index has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{MASTER_INDEX_SHEET}!A1:K1"
        ).execute()

        if not result.get('values'):
            # Add Master_Index headers with enhanced columns including Link for media
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{MASTER_INDEX_SHEET}!A1:L1",
                valueInputOption='RAW',
                body={'values': [[
                    'ID', 'Date', 'Type', 'Domain', 'Summary', 'Text',
                    'Status', 'Priority', 'Entities', 'Tags', 'Expires', 'Link'
                ]]}
            ).execute()

        # Check if _System_Logs has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{SYSTEM_LOGS_SHEET}!A1:E1"
        ).execute()

        if not result.get('values'):
            # Add _System_Logs headers
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{SYSTEM_LOGS_SHEET}!A1:E1",
                valueInputOption='RAW',
                body={'values': [['Timestamp', 'Input', 'Action', 'Confidence', 'Latency']]}
            ).execute()

        # Check if Receipts has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{RECEIPTS_SHEET}!A1:D1"
        ).execute()

        if not result.get('values'):
            # Add Receipts headers
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{RECEIPTS_SHEET}!A1:D1",
                valueInputOption='RAW',
                body={'values': [['Date', 'Store', 'Total', 'Category']]}
            ).execute()

        # Check if Transactions has headers (unified financial tracker)
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{TRANSACTIONS_SHEET}!A1:J1"
        ).execute()

        if not result.get('values'):
            # Add Transactions headers - unified schema for receipts, bank, CC statements
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{TRANSACTIONS_SHEET}!A1:J1",
                valueInputOption='RAW',
                body={'values': [[
                    'Date', 'Description', 'Amount', 'Category', 'Source',
                    'Account', 'Tags', 'Receipt_Link', 'Matched', 'Notes'
                ]]}
            ).execute()

        # Check if Budgets has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{BUDGETS_SHEET}!A1:C1"
        ).execute()

        if not result.get('values'):
            # Add Budgets headers
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{BUDGETS_SHEET}!A1:C1",
                valueInputOption='RAW',
                body={'values': [['Category', 'Monthly_Budget', 'Alert_Threshold']]}
            ).execute()

        # Check if _Processed_Files has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{PROCESSED_FILES_SHEET}!A1:D1"
        ).execute()

        if not result.get('values'):
            # Add _Processed_Files headers
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{PROCESSED_FILES_SHEET}!A1:D1",
                valueInputOption='RAW',
                body={'values': [['File_Hash', 'Filename', 'Processed_At', 'Account']]}
            ).execute()

    except Exception as e:
        print(f"[Sheets] Header setup error: {e}")


# =============================================================================
# Test Utilities
# =============================================================================

def simulate_sheets_failure(enabled: bool = True) -> None:
    """Enable/disable simulated Sheets failures for testing."""
    global _simulate_sheets_failure
    _simulate_sheets_failure = enabled


def clear_sheets_retry_queue() -> None:
    """Clear the Sheets retry queue."""
    global _sheets_retry_queue
    _sheets_retry_queue = []


def get_sheets_retry_queue() -> list[dict]:
    """Get the current Sheets retry queue."""
    return _sheets_retry_queue


def clear_sheets_store() -> None:
    """Clear the in-memory sheets store (for testing)."""
    global _sheets_store
    _sheets_store = []


def get_sheets_store() -> list[dict]:
    """Get the in-memory sheets store (for testing)."""
    return _sheets_store


def count_sheets_rows(prefix: str | None = None) -> int:
    """Count rows in sheets, optionally filtered by ID prefix."""
    if prefix is None:
        return len(_sheets_store)
    return sum(1 for row in _sheets_store if row.get("ID", "").startswith(prefix))


def get_all_sheet_ids(prefix: str | None = None) -> list[str]:
    """Get all memory IDs from sheets."""
    if prefix is None:
        return [row.get("ID", "") for row in _sheets_store]
    return [row.get("ID", "") for row in _sheets_store if row.get("ID", "").startswith(prefix)]


def clear_logs_store() -> None:
    """Clear the in-memory logs store (for testing)."""
    global _logs_store
    _logs_store = []


def get_logs_store() -> list[dict]:
    """Get the in-memory logs store (for testing)."""
    return _logs_store


# =============================================================================
# Main API Functions
# =============================================================================

def append_to_master_index(memory, allow_retry: bool = True) -> bool:
    """
    Append a new row to the Master_Index sheet with enhanced columns.

    In production: Appends to real Google Sheets
    In development: Appends to in-memory store

    Columns: ID, Date, Type, Domain, Summary, Text, Status, Priority, Entities, Tags, Expires

    Args:
        memory: The Memory object to add
        allow_retry: If True and sync fails, queue for retry

    Returns:
        True if successful

    Raises:
        SheetsError: If sync fails and retry is not allowed
    """
    global _simulate_sheets_failure, _sheets_retry_queue

    # Check for simulated failure (testing)
    if _simulate_sheets_failure:
        if allow_retry:
            _sheets_retry_queue.append({
                "operation": "append",
                "memory": memory,
                "timestamp": time.time()
            })
        raise SheetsError("Simulated Sheets sync failure")

    # Store full text (truncated only if very long)
    full_text = memory.text[:SHEET_TEXT_MAX_LENGTH] if len(memory.text) > SHEET_TEXT_MAX_LENGTH else memory.text

    # Get status value
    status_value = memory.status.value if hasattr(memory.status, "value") else memory.status

    # Get domain value (new field)
    domain_value = "General"  # Default
    if hasattr(memory, 'domain') and memory.domain:
        domain_value = memory.domain.value if hasattr(memory.domain, 'value') else str(memory.domain)

    # Get summary (new field)
    summary_value = ""
    if hasattr(memory, 'summary') and memory.summary:
        summary_value = memory.summary[:100]  # Max 100 chars for summary column

    # Get priority (new field)
    priority_value = "Medium"  # Default
    if hasattr(memory, 'metadata') and memory.metadata:
        if isinstance(memory.metadata, dict):
            priority_value = memory.metadata.get('priority', 'Medium')
        elif hasattr(memory.metadata, 'priority'):
            priority_value = memory.metadata.priority.value if hasattr(memory.metadata.priority, 'value') else str(memory.metadata.priority)

    # Get expiration date (new field)
    expires_value = ""
    if hasattr(memory, 'metadata') and memory.metadata:
        if isinstance(memory.metadata, dict):
            expires_value = memory.metadata.get('expires_at', '') or ''
        elif hasattr(memory.metadata, 'expires_at'):
            expires_value = memory.metadata.expires_at or ''

    # Format entities as readable string
    entities_str = ""
    tags_str = ""
    if memory.entities:
        entities_dict = memory.entities if isinstance(memory.entities, dict) else {}
        parts = []
        for key, value in entities_dict.items():
            if key == 'tags':
                # Tags go in their own column
                if isinstance(value, list):
                    tags_str = ", ".join(str(v) for v in value)
                else:
                    tags_str = str(value)
            elif isinstance(value, list):
                parts.append(f"{key}: {', '.join(str(v) for v in value)}")
            elif isinstance(value, dict):
                # Handle nested dicts (like extracted entities)
                parts.append(f"{key}: {str(value)[:50]}")
            else:
                parts.append(f"{key}: {value}")
        entities_str = "; ".join(parts)

    # Get gcs_uri link (for media files)
    link_value = ""
    if hasattr(memory, 'gcs_uri') and memory.gcs_uri:
        link_value = memory.gcs_uri

    row_data = {
        "ID": memory.id,
        "Date": memory.created_at,
        "Type": memory.memory_type.value,
        "Domain": domain_value,
        "Summary": summary_value,
        "Text": full_text,
        "Status": status_value,
        "Priority": priority_value,
        "Entities": entities_str,
        "Tags": tags_str,
        "Expires": expires_value,
        "Link": link_value,
    }

    # Production: Use real Google Sheets API
    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            _ensure_spreadsheet_setup()

            # Insert at top (row 2) instead of appending at bottom
            values = [
                row_data["ID"],
                row_data["Date"],
                row_data["Type"],
                row_data["Domain"],
                row_data["Summary"],
                row_data["Text"],
                row_data["Status"],
                row_data["Priority"],
                row_data["Entities"],
                row_data["Tags"],
                row_data["Expires"],
                row_data["Link"],
            ]

            print(f"[Sheets] Inserting row for {row_data['ID']}: {row_data['Summary'] or row_data['Text'][:50]}...")

            success = _insert_row_at_top(MASTER_INDEX_SHEET, values, 12)  # 12 columns A-L

            if success:
                print(f"[Sheets] Successfully inserted {row_data['ID']} at top")
                return True
            else:
                raise SheetsError("Insert at top failed")

        except Exception as e:
            print(f"[Sheets] Insert error: {e}")
            if allow_retry:
                _sheets_retry_queue.append({
                    "operation": "append",
                    "memory": memory,
                    "timestamp": time.time()
                })
            raise SheetsError(f"Failed to insert to Sheets: {e}")

    # Development: Use in-memory store
    print(f"[Sheets-Dev] Storing {row_data['ID']}: {row_data['Summary'] or row_data['Text'][:50]}...")
    _sheets_store.append(row_data)
    return True


def update_master_index(memory_id: str, updates: dict) -> bool:
    """
    Update an existing row in Master_Index.

    Args:
        memory_id: The ID to find
        updates: Dictionary of column updates

    Returns:
        True if row was found and updated
    """
    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            service = _get_sheets_service()
            if not service:
                return False

            # Get all rows to find the one to update
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{MASTER_INDEX_SHEET}!A:F"
            ).execute()

            values = result.get('values', [])

            # Find row with matching ID (column A)
            for i, row in enumerate(values):
                if row and row[0] == memory_id:
                    # Update the row
                    # Map column names to indices
                    col_map = {'ID': 0, 'Date': 1, 'Type': 2, 'Preview': 3, 'Status': 4, 'Link': 5}

                    for key, value in updates.items():
                        if key in col_map:
                            col_idx = col_map[key]
                            while len(row) <= col_idx:
                                row.append('')
                            row[col_idx] = value

                    # Write back
                    service.spreadsheets().values().update(
                        spreadsheetId=_SPREADSHEET_ID,
                        range=f"{MASTER_INDEX_SHEET}!A{i+1}:F{i+1}",
                        valueInputOption='RAW',
                        body={'values': [row]}
                    ).execute()

                    return True

            return False

        except Exception as e:
            print(f"[Sheets] Update error: {e}")
            return False

    # Development: Use in-memory store
    for row in _sheets_store:
        if row.get("ID") == memory_id:
            for key, value in updates.items():
                row[key] = value
            return True
    return False


def delete_from_master_index(memory_id: str) -> bool:
    """
    Remove a row from Master_Index.

    Args:
        memory_id: The ID to remove

    Returns:
        True if row was found and deleted
    """
    global _sheets_store

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            service = _get_sheets_service()
            if not service:
                return False

            # Get spreadsheet to find sheet ID
            spreadsheet = service.spreadsheets().get(
                spreadsheetId=_SPREADSHEET_ID
            ).execute()

            sheet_id = None
            for sheet in spreadsheet.get('sheets', []):
                if sheet['properties']['title'] == MASTER_INDEX_SHEET:
                    sheet_id = sheet['properties']['sheetId']
                    break

            if sheet_id is None:
                return False

            # Get all rows to find the one to delete
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{MASTER_INDEX_SHEET}!A:A"
            ).execute()

            values = result.get('values', [])

            # Find row index with matching ID
            for i, row in enumerate(values):
                if row and row[0] == memory_id:
                    # Delete the row
                    service.spreadsheets().batchUpdate(
                        spreadsheetId=_SPREADSHEET_ID,
                        body={
                            'requests': [{
                                'deleteDimension': {
                                    'range': {
                                        'sheetId': sheet_id,
                                        'dimension': 'ROWS',
                                        'startIndex': i,
                                        'endIndex': i + 1
                                    }
                                }
                            }]
                        }
                    ).execute()
                    return True

            return False

        except Exception as e:
            print(f"[Sheets] Delete error: {e}")
            return False

    # Development: Use in-memory store
    for i, row in enumerate(_sheets_store):
        if row.get("ID") == memory_id:
            _sheets_store.pop(i)
            return True
    return False


def log_action(input_text: str, action: str, confidence: float, latency_ms: int) -> bool:
    """
    Log an action to the _System_Logs sheet.

    Args:
        input_text: The user's raw input (truncated)
        action: What happened (e.g., "Saved to Tasks")
        confidence: The classification confidence
        latency_ms: Processing time in milliseconds

    Returns:
        True if successful
    """
    # Use EST timezone (UTC-5)
    est = timezone(timedelta(hours=-5))
    timestamp_est = datetime.now(est).strftime("%Y-%m-%d %H:%M:%S EST")

    log_entry = {
        "Timestamp": timestamp_est,
        "Input": input_text[:LOG_INPUT_MAX_LENGTH],
        "Action": action,
        "Confidence": f"{confidence:.2f}",
        "Latency": latency_ms,
    }

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            _ensure_spreadsheet_setup()

            # Insert at top (row 2) instead of appending at bottom
            values = [
                log_entry["Timestamp"],
                log_entry["Input"],
                log_entry["Action"],
                log_entry["Confidence"],
                log_entry["Latency"],
            ]

            _insert_row_at_top(SYSTEM_LOGS_SHEET, values, 5)  # 5 columns A-E
            return True

        except Exception as e:
            print(f"[Sheets] Log error: {e}")
            # Don't fail on log errors, just continue

    # Also store in memory (for development or as backup)
    _logs_store.append(log_entry)
    return True


# In-memory store for receipts (development/testing)
_receipts_store: list[dict] = []


def append_receipt(date: str, store: str, total: str, category: str) -> bool:
    """
    Append a receipt entry to the Receipts sheet.

    Args:
        date: Receipt date (e.g., "2026-01-22")
        store: Store/merchant name
        total: Total amount (e.g., "$45.67")
        category: Expense category (e.g., "Food & Dining")

    Returns:
        True if successful
    """
    receipt_entry = {
        "Date": date,
        "Store": store,
        "Total": total,
        "Category": category,
    }

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            _ensure_spreadsheet_setup()

            # Insert at top (row 2) instead of appending at bottom
            values = [
                receipt_entry["Date"],
                receipt_entry["Store"],
                receipt_entry["Total"],
                receipt_entry["Category"],
            ]

            print(f"[Sheets] Inserting receipt: {store} - {total}")

            success = _insert_row_at_top(RECEIPTS_SHEET, values, 4)  # 4 columns A-D

            if success:
                print(f"[Sheets] Receipt saved successfully at top")
                return True
            else:
                print(f"[Sheets] Receipt insert failed")
                return False

        except Exception as e:
            print(f"[Sheets] Receipt error: {e}")
            return False

    # Development: in-memory store
    _receipts_store.append(receipt_entry)
    print(f"[Sheets-Dev] Receipt stored: {store} - {total}")
    return True


def get_receipts_store() -> list[dict]:
    """Get the in-memory receipts store (for testing)."""
    return _receipts_store


def clear_receipts_store() -> None:
    """Clear the in-memory receipts store (for testing)."""
    global _receipts_store
    _receipts_store = []


def get_receipts_data(start_date: str | None = None, end_date: str | None = None) -> list[dict]:
    """
    Fetch receipt data from the Receipts sheet with optional date filtering.

    Args:
        start_date: Optional start date filter (YYYY-MM-DD format, inclusive)
        end_date: Optional end date filter (YYYY-MM-DD format, inclusive)

    Returns:
        List of receipt dictionaries with keys: Date, Store, Total, Category
    """
    receipts = []

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            service = _get_sheets_service()
            if not service:
                print("[Sheets] Could not get sheets service")
                return []

            # Fetch all receipt data (skip header row)
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{RECEIPTS_SHEET}!A2:D"
            ).execute()

            rows = result.get('values', [])
            print(f"[Sheets] Fetched {len(rows)} receipts from Sheets")

            for row in rows:
                # Handle rows with missing columns
                if len(row) < 4:
                    row.extend([''] * (4 - len(row)))

                receipt = {
                    "Date": row[0] if row[0] else "",
                    "Store": row[1] if row[1] else "",
                    "Total": row[2] if row[2] else "",
                    "Category": row[3] if row[3] else "Other",
                }
                receipts.append(receipt)

        except Exception as e:
            print(f"[Sheets] Error fetching receipts: {e}")
            return []
    else:
        # Development: use in-memory store
        receipts = list(_receipts_store)

    # Apply date filtering if specified
    if start_date or end_date:
        filtered = []
        for receipt in receipts:
            receipt_date = receipt.get("Date", "")
            if not receipt_date:
                continue

            # Parse receipt date (handle various formats)
            try:
                # Try YYYY-MM-DD format first
                if len(receipt_date) >= 10:
                    receipt_date_normalized = receipt_date[:10]
                else:
                    receipt_date_normalized = receipt_date

                # Check date range
                if start_date and receipt_date_normalized < start_date:
                    continue
                if end_date and receipt_date_normalized > end_date:
                    continue

                filtered.append(receipt)
            except (ValueError, IndexError):
                # If date parsing fails, skip this receipt for filtering
                continue

        receipts = filtered

    return receipts


def get_sheet_client():
    """Get the Google Sheets API service."""
    return _get_sheets_service()


def _get_sheet_id(service, sheet_name: str) -> int | None:
    """Get the sheet ID for a given sheet name."""
    try:
        spreadsheet = service.spreadsheets().get(
            spreadsheetId=_SPREADSHEET_ID
        ).execute()

        for sheet in spreadsheet.get('sheets', []):
            if sheet['properties']['title'] == sheet_name:
                return sheet['properties']['sheetId']
        return None
    except Exception:
        return None


def _insert_row_at_top(sheet_name: str, values: list, num_columns: int) -> bool:
    """
    Insert a new row at the top of a sheet (row 2, after header).

    This is more useful than appending to bottom because:
    - Most recent entries appear first
    - Easier to see recent activity without scrolling

    Args:
        sheet_name: Name of the sheet (e.g., "Master_Index")
        values: List of values to insert
        num_columns: Number of columns (for range calculation)

    Returns:
        True if successful
    """
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        return False

    service = _get_sheets_service()
    if not service:
        return False

    try:
        # Get the sheet ID
        sheet_id = _get_sheet_id(service, sheet_name)
        if sheet_id is None:
            return False

        # Step 1: Insert a blank row at row 2 (index 1, after header at index 0)
        service.spreadsheets().batchUpdate(
            spreadsheetId=_SPREADSHEET_ID,
            body={
                'requests': [{
                    'insertDimension': {
                        'range': {
                            'sheetId': sheet_id,
                            'dimension': 'ROWS',
                            'startIndex': 1,  # Row 2 (0-indexed)
                            'endIndex': 2
                        },
                        'inheritFromBefore': False
                    }
                }]
            }
        ).execute()

        # Step 2: Update the new row with data
        # Column letter for end (A=1, K=11, etc.)
        end_col = chr(ord('A') + num_columns - 1)
        service.spreadsheets().values().update(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{sheet_name}!A2:{end_col}2",
            valueInputOption='RAW',
            body={'values': [values]}
        ).execute()

        return True

    except Exception as e:
        print(f"[Sheets] Insert at top error: {e}")
        return False


# =============================================================================
# Unified Transactions (Phase A: Financial Tracker)
# =============================================================================

# In-memory stores for development/testing
_transactions_store: list[dict] = []
_budgets_store: list[dict] = []


def append_transaction(
    date: str,
    description: str,
    amount: float,
    category: str,
    source: str = "Manual",
    account: str = "",
    tags: str = "",
    receipt_link: str = "",
    matched: bool = False,
    notes: str = ""
) -> bool:
    """
    Append a transaction to the unified Transactions sheet.

    Args:
        date: Transaction date (YYYY-MM-DD)
        description: Merchant/payee name
        amount: Transaction amount (negative for expenses)
        category: Spending category
        source: Source type (Receipt, Bank, CC, Manual)
        account: Card/account name (e.g., "Chase", "Amex")
        tags: Comma-separated tags (e.g., "tax:business,recurring")
        receipt_link: GCS URI to receipt photo/PDF
        matched: TRUE if receipt matched to statement
        notes: Additional notes

    Returns:
        True if successful
    """
    transaction = {
        "Date": date,
        "Description": description,
        "Amount": amount if isinstance(amount, str) else f"{amount:.2f}",
        "Category": category,
        "Source": source,
        "Account": account,
        "Tags": tags,
        "Receipt_Link": receipt_link,
        "Matched": "TRUE" if matched else "FALSE",
        "Notes": notes,
    }

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            _ensure_spreadsheet_setup()

            values = [
                transaction["Date"],
                transaction["Description"],
                transaction["Amount"],
                transaction["Category"],
                transaction["Source"],
                transaction["Account"],
                transaction["Tags"],
                transaction["Receipt_Link"],
                transaction["Matched"],
                transaction["Notes"],
            ]

            print(f"[Sheets] Inserting transaction: {description} - ${amount}")

            success = _insert_row_at_top(TRANSACTIONS_SHEET, values, 10)  # 10 columns A-J

            if success:
                print(f"[Sheets] Transaction saved successfully")
                return True
            else:
                print(f"[Sheets] Transaction insert failed")
                return False

        except Exception as e:
            print(f"[Sheets] Transaction error: {e}")
            return False

    # Development: in-memory store
    _transactions_store.append(transaction)
    print(f"[Sheets-Dev] Transaction stored: {description} - ${amount}")
    return True


def append_transactions_batch(transactions: list[dict]) -> tuple[int, int]:
    """
    Batch insert multiple transactions to Sheets with minimal API calls.

    This is MUCH more efficient than calling append_transaction() in a loop:
    - Single call: 2 API requests total (insert rows + update values)
    - Per-item calls: 2N API requests (N = number of transactions)

    Args:
        transactions: List of transaction dicts with keys:
            date, description, amount, category, source, account,
            tags, receipt_link, matched, notes

    Returns:
        Tuple of (successful_count, failed_count)
    """
    if not transactions:
        return (0, 0)

    print(f"[Sheets] Batch inserting {len(transactions)} transactions...")

    # Prepare values for all transactions
    all_values = []
    for tx in transactions:
        amount = tx.get("amount", 0)
        amount_str = amount if isinstance(amount, str) else f"{amount:.2f}"
        values = [
            tx.get("date", ""),
            tx.get("description", ""),
            amount_str,
            tx.get("category", "Other"),
            tx.get("source", "Manual"),
            tx.get("account", ""),
            tx.get("tags", ""),
            tx.get("receipt_link", ""),
            "TRUE" if tx.get("matched") else "FALSE",
            tx.get("notes", ""),
        ]
        all_values.append(values)

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        # Development: store in memory
        for i, tx in enumerate(transactions):
            _transactions_store.append({
                "Date": all_values[i][0],
                "Description": all_values[i][1],
                "Amount": all_values[i][2],
                "Category": all_values[i][3],
                "Source": all_values[i][4],
                "Account": all_values[i][5],
                "Tags": all_values[i][6],
                "Receipt_Link": all_values[i][7],
                "Matched": all_values[i][8],
                "Notes": all_values[i][9],
            })
        print(f"[Sheets-Dev] Batch stored {len(transactions)} transactions in memory")
        return (len(transactions), 0)

    # Production: Batch insert to Sheets
    try:
        _ensure_spreadsheet_setup()
        service = _get_sheets_service()
        if not service:
            print("[Sheets] No service available for batch insert")
            return (0, len(transactions))

        # Get the sheet ID
        sheet_id = _get_sheet_id(service, TRANSACTIONS_SHEET)
        if sheet_id is None:
            print(f"[Sheets] Could not find sheet: {TRANSACTIONS_SHEET}")
            return (0, len(transactions))

        num_rows = len(all_values)

        # Step 1: Insert N blank rows at row 2 (after header) - SINGLE API call
        print(f"[Sheets] Inserting {num_rows} blank rows...")
        service.spreadsheets().batchUpdate(
            spreadsheetId=_SPREADSHEET_ID,
            body={
                'requests': [{
                    'insertDimension': {
                        'range': {
                            'sheetId': sheet_id,
                            'dimension': 'ROWS',
                            'startIndex': 1,  # Row 2 (0-indexed)
                            'endIndex': 1 + num_rows
                        },
                        'inheritFromBefore': False
                    }
                }]
            }
        ).execute()

        # Step 2: Update all rows at once - SINGLE API call
        # Rows are inserted in reverse order (newest first at top)
        # So we reverse the values to maintain chronological order in the list
        end_col = 'J'  # 10 columns (A-J)
        end_row = 1 + num_rows  # Row 2 to Row N+1

        print(f"[Sheets] Writing {num_rows} rows of data...")
        service.spreadsheets().values().update(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{TRANSACTIONS_SHEET}!A2:{end_col}{end_row}",
            valueInputOption='RAW',
            body={'values': all_values}
        ).execute()

        print(f"[Sheets] Batch insert complete: {num_rows} transactions saved")
        return (num_rows, 0)

    except Exception as e:
        print(f"[Sheets] Batch insert error: {e}")
        import traceback
        traceback.print_exc()
        return (0, len(transactions))


def get_transactions(
    start_date: str | None = None,
    end_date: str | None = None,
    source: str | None = None,
    category: str | None = None,
    account: str | None = None
) -> list[dict]:
    """
    Fetch transactions from the Transactions sheet with optional filtering.

    Args:
        start_date: Optional start date filter (YYYY-MM-DD, inclusive)
        end_date: Optional end date filter (YYYY-MM-DD, inclusive)
        source: Filter by source (Receipt, Bank, CC, Manual)
        category: Filter by category
        account: Filter by account name

    Returns:
        List of transaction dictionaries
    """
    transactions = []

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            service = _get_sheets_service()
            if not service:
                print("[Sheets] Could not get sheets service")
                return []

            # Fetch all transaction data (skip header row)
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{TRANSACTIONS_SHEET}!A2:J"
            ).execute()

            rows = result.get('values', [])
            print(f"[Sheets] Fetched {len(rows)} transactions from Sheets")

            for row in rows:
                # Handle rows with missing columns
                while len(row) < 10:
                    row.append('')

                transactions.append({
                    "Date": row[0],
                    "Description": row[1],
                    "Amount": row[2],
                    "Category": row[3],
                    "Source": row[4],
                    "Account": row[5],
                    "Tags": row[6],
                    "Receipt_Link": row[7],
                    "Matched": row[8],
                    "Notes": row[9],
                })

        except Exception as e:
            print(f"[Sheets] Error fetching transactions: {e}")
            return []
    else:
        # Development: use in-memory store
        transactions = list(_transactions_store)

    # Apply filters
    filtered = []
    for t in transactions:
        # Date filter
        t_date = t.get("Date", "")[:10] if t.get("Date") else ""
        if start_date and t_date < start_date:
            continue
        if end_date and t_date > end_date:
            continue

        # Source filter
        if source and t.get("Source", "").lower() != source.lower():
            continue

        # Category filter
        if category and t.get("Category", "").lower() != category.lower():
            continue

        # Account filter
        if account and t.get("Account", "").lower() != account.lower():
            continue

        filtered.append(t)

    return filtered


def update_transaction_matched(
    date: str,
    amount: float,
    matched: bool = True,
    receipt_link: str = ""
) -> bool:
    """
    Update a transaction's matched status and receipt link.

    Args:
        date: Transaction date (YYYY-MM-DD)
        amount: Transaction amount (for identification)
        matched: Whether the transaction is matched to a receipt
        receipt_link: Optional link to the matching receipt

    Returns:
        True if update successful
    """
    global _transactions_store

    print(f"[Sheets] Updating transaction matched: {date} ${amount} -> matched={matched}")

    if not _USE_REAL_SHEETS:
        # Update in-memory store
        for tx in _transactions_store:
            if tx.get("Date") == date and abs(float(tx.get("Amount", 0)) - amount) < 0.01:
                tx["Matched"] = matched
                if receipt_link:
                    tx["Receipt_Link"] = receipt_link
                print(f"[Sheets] Updated in-memory transaction: {tx.get('Description')}")
                return True
        print(f"[Sheets] Transaction not found in store")
        return False

    # Production: Update in Google Sheets
    try:
        service = _get_sheets_service()
        if not service:
            return False

        # Find the row with this transaction
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{TRANSACTIONS_SHEET}!A:J"
        ).execute()

        rows = result.get("values", [])

        for i, row in enumerate(rows[1:], start=2):  # Skip header, start at row 2
            if len(row) >= 3:
                row_date = row[0] if len(row) > 0 else ""
                row_amount = float(row[2]) if len(row) > 2 and row[2] else 0

                if row_date == date and abs(row_amount - amount) < 0.01:
                    # Update columns I (Matched) and H (Receipt_Link)
                    update_range = f"{TRANSACTIONS_SHEET}!H{i}:I{i}"
                    update_values = [[receipt_link, "TRUE" if matched else "FALSE"]]

                    service.spreadsheets().values().update(
                        spreadsheetId=_SPREADSHEET_ID,
                        range=update_range,
                        valueInputOption="RAW",
                        body={"values": update_values}
                    ).execute()

                    print(f"[Sheets] Updated transaction row {i}")
                    return True

        print(f"[Sheets] Transaction not found in sheet")
        return False

    except Exception as e:
        print(f"[Sheets] Update error: {e}")
        return False


def get_transactions_store() -> list[dict]:
    """Get the in-memory transactions store (for testing)."""
    return _transactions_store


def clear_transactions_store() -> None:
    """Clear the in-memory transactions store (for testing)."""
    global _transactions_store
    _transactions_store = []


# =============================================================================
# Budget Management
# =============================================================================

def set_budget(category: str, monthly_budget: float, alert_threshold: int = 80) -> bool:
    """
    Set or update a budget for a category.

    Args:
        category: Spending category
        monthly_budget: Monthly budget amount
        alert_threshold: Percentage at which to trigger alert (default 80%)

    Returns:
        True if successful
    """
    budget = {
        "Category": category,
        "Monthly_Budget": str(monthly_budget),
        "Alert_Threshold": str(alert_threshold),
    }

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            _ensure_spreadsheet_setup()
            service = _get_sheets_service()
            if not service:
                return False

            # Check if category already exists
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{BUDGETS_SHEET}!A2:C"
            ).execute()

            rows = result.get('values', [])
            row_index = None
            for i, row in enumerate(rows):
                if row and row[0].lower() == category.lower():
                    row_index = i + 2  # +2 for header and 1-indexing
                    break

            values = [[category, str(monthly_budget), str(alert_threshold)]]

            if row_index:
                # Update existing row
                service.spreadsheets().values().update(
                    spreadsheetId=_SPREADSHEET_ID,
                    range=f"{BUDGETS_SHEET}!A{row_index}:C{row_index}",
                    valueInputOption='RAW',
                    body={'values': values}
                ).execute()
                print(f"[Sheets] Updated budget for {category}: ${monthly_budget}")
            else:
                # Append new row
                service.spreadsheets().values().append(
                    spreadsheetId=_SPREADSHEET_ID,
                    range=f"{BUDGETS_SHEET}!A:C",
                    valueInputOption='RAW',
                    body={'values': values}
                ).execute()
                print(f"[Sheets] Created budget for {category}: ${monthly_budget}")

            return True

        except Exception as e:
            print(f"[Sheets] Budget error: {e}")
            return False

    # Development: in-memory store
    # Check if exists and update
    for i, b in enumerate(_budgets_store):
        if b["Category"].lower() == category.lower():
            _budgets_store[i] = budget
            print(f"[Sheets-Dev] Updated budget: {category} - ${monthly_budget}")
            return True

    _budgets_store.append(budget)
    print(f"[Sheets-Dev] Created budget: {category} - ${monthly_budget}")
    return True


def get_budgets() -> list[dict]:
    """
    Fetch all budgets from the Budgets sheet.

    Returns:
        List of budget dictionaries with Category, Monthly_Budget, Alert_Threshold
    """
    budgets = []

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            service = _get_sheets_service()
            if not service:
                return []

            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{BUDGETS_SHEET}!A2:C"
            ).execute()

            rows = result.get('values', [])
            for row in rows:
                while len(row) < 3:
                    row.append('')

                budgets.append({
                    "Category": row[0],
                    "Monthly_Budget": row[1],
                    "Alert_Threshold": row[2] or "80",
                })

        except Exception as e:
            print(f"[Sheets] Error fetching budgets: {e}")
            return []
    else:
        budgets = list(_budgets_store)

    return budgets


def delete_budget(category: str) -> bool:
    """
    Delete a budget for a category.

    Args:
        category: Category to delete budget for

    Returns:
        True if successful
    """
    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        try:
            service = _get_sheets_service()
            if not service:
                return False

            # Find the row
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{BUDGETS_SHEET}!A2:A"
            ).execute()

            rows = result.get('values', [])
            row_index = None
            for i, row in enumerate(rows):
                if row and row[0].lower() == category.lower():
                    row_index = i + 2
                    break

            if row_index:
                # Clear the row
                service.spreadsheets().values().clear(
                    spreadsheetId=_SPREADSHEET_ID,
                    range=f"{BUDGETS_SHEET}!A{row_index}:C{row_index}"
                ).execute()
                print(f"[Sheets] Deleted budget for {category}")
                return True

            return False

        except Exception as e:
            print(f"[Sheets] Delete budget error: {e}")
            return False

    # Development: in-memory
    global _budgets_store
    original_len = len(_budgets_store)
    _budgets_store = [b for b in _budgets_store if b["Category"].lower() != category.lower()]
    return len(_budgets_store) < original_len


def get_budgets_store() -> list[dict]:
    """Get the in-memory budgets store (for testing)."""
    return _budgets_store


def clear_budgets_store() -> None:
    """Clear the in-memory budgets store (for testing)."""
    global _budgets_store
    _budgets_store = []


# =============================================================================
# Tax Categorization (Phase F)
# =============================================================================

def update_transaction_tags(
    date: str,
    amount: float,
    new_tags: str
) -> bool:
    """
    Update a transaction's Tags column.

    Finds a transaction by date and amount, then updates its Tags field.
    The new_tags value replaces any existing tags.

    Args:
        date: Transaction date (YYYY-MM-DD)
        amount: Transaction amount (for identification)
        new_tags: Comma-separated tags to set (replaces existing)

    Returns:
        True if update successful, False otherwise
    """
    global _transactions_store

    print(f"[Sheets] Updating transaction tags: {date} ${amount} -> tags='{new_tags}'")

    if not _USE_REAL_SHEETS:
        # Update in-memory store
        for tx in _transactions_store:
            tx_date = tx.get("Date", "")[:10] if tx.get("Date") else ""
            try:
                tx_amount = float(tx.get("Amount", 0))
            except (ValueError, TypeError):
                tx_amount = 0.0

            if tx_date == date and abs(tx_amount - amount) < 0.01:
                tx["Tags"] = new_tags
                print(f"[Sheets] Updated in-memory transaction tags: {tx.get('Description')}")
                return True
        print(f"[Sheets] Transaction not found in store for tags update")
        return False

    # Production: Update in Google Sheets
    try:
        service = _get_sheets_service()
        if not service:
            return False

        # Find the row with this transaction
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{TRANSACTIONS_SHEET}!A:J"
        ).execute()

        rows = result.get("values", [])

        for i, row in enumerate(rows[1:], start=2):  # Skip header, start at row 2
            if len(row) >= 3:
                row_date = row[0][:10] if len(row) > 0 and row[0] else ""
                try:
                    row_amount = float(row[2]) if len(row) > 2 and row[2] else 0
                except (ValueError, TypeError):
                    row_amount = 0.0

                if row_date == date and abs(row_amount - amount) < 0.01:
                    # Update column G (Tags) - column index 7 in 1-based
                    update_range = f"{TRANSACTIONS_SHEET}!G{i}"
                    update_values = [[new_tags]]

                    service.spreadsheets().values().update(
                        spreadsheetId=_SPREADSHEET_ID,
                        range=update_range,
                        valueInputOption="RAW",
                        body={"values": update_values}
                    ).execute()

                    print(f"[Sheets] Updated transaction tags row {i}")
                    return True

        print(f"[Sheets] Transaction not found in sheet for tags update")
        return False

    except Exception as e:
        print(f"[Sheets] Update tags error: {e}")
        return False


# =============================================================================
# Processed Files Tracking (Duplicate Detection)
# =============================================================================

def is_file_processed(file_hash: str) -> bool:
    """
    Check if a file has been SUCCESSFULLY processed.

    Args:
        file_hash: SHA256 hash of the file content

    Returns:
        True if file was successfully processed (status=completed), False otherwise
        Returns False if status is "processing" (allows retry of crashed jobs)
    """
    global _processed_files_store

    print(f"[Sheets] Checking if file hash exists: {file_hash[:16]}...")

    if not _USE_REAL_SHEETS:
        # Check in-memory store (simple check for dev)
        return file_hash in _processed_files_store

    # Production: Check in Google Sheets with status
    try:
        service = _get_sheets_service()
        if not service:
            # FAIL-SAFE: Assume processed to prevent duplicate processing
            print(f"[Sheets] No service available, assuming file processed (fail-safe)")
            return True

        _ensure_spreadsheet_setup()

        # Get columns A (hash) and E (status)
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{PROCESSED_FILES_SHEET}!A:E"
        ).execute()

        rows = result.get("values", [])

        for row in rows[1:]:  # Skip header
            if not row:
                continue
            row_hash = row[0] if len(row) > 0 else ""
            row_status = row[4] if len(row) > 4 else "completed"  # Default to completed for old entries

            if row_hash == file_hash:
                if row_status == "processing":
                    # Previous attempt crashed - allow retry
                    print(f"[Sheets] File found with status=processing, allowing retry: {file_hash[:16]}...")
                    return False
                else:
                    # Status is "completed" - already processed
                    print(f"[Sheets] File already processed (status={row_status}): {file_hash[:16]}...")
                    return True

        return False

    except Exception as e:
        # FAIL-SAFE: On ANY error (including 429 rate limits), assume file was processed
        # This prevents duplicate processing storms. User can resend file if needed.
        print(f"[Sheets] Error checking processed file: {e}")
        print(f"[Sheets] FAIL-SAFE: Assuming file processed to prevent duplicates")
        return True


def record_processed_file(
    file_hash: str,
    filename: str,
    account: str = "",
    status: str = "processing"
) -> bool:
    """
    Record that a file is being processed (status=processing).
    Call mark_file_completed() after successful processing.

    Args:
        file_hash: SHA256 hash of the file content
        filename: Original filename
        account: Account name (e.g., "Chase", "Cathay")
        status: Processing status ("processing" or "completed")

    Returns:
        True if recorded successfully
    """
    global _processed_files_store

    print(f"[Sheets] Recording file (status={status}): {filename} ({file_hash[:16]}...)")

    timestamp = datetime.now(timezone(timedelta(hours=-5))).strftime("%Y-%m-%d %H:%M:%S")

    if not _USE_REAL_SHEETS:
        # Add to in-memory store
        _processed_files_store.add(file_hash)
        print(f"[Sheets] Recorded in memory: {filename}")
        return True

    # Production: Add to Google Sheets with Status column (E)
    try:
        service = _get_sheets_service()
        if not service:
            return False

        _ensure_spreadsheet_setup()

        # Columns: A=Hash, B=Filename, C=Timestamp, D=Account, E=Status
        values = [[file_hash, filename, timestamp, account, status]]

        service.spreadsheets().values().append(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{PROCESSED_FILES_SHEET}!A:E",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": values}
        ).execute()

        print(f"[Sheets] Recorded file (status={status}): {filename}")
        return True

    except Exception as e:
        print(f"[Sheets] Error recording processed file: {e}")
        return False


def mark_file_completed(file_hash: str) -> bool:
    """
    Mark a file as successfully processed (status=completed).
    Call this after successful processing to prevent future retries.

    Args:
        file_hash: SHA256 hash of the file content

    Returns:
        True if updated successfully
    """
    print(f"[Sheets] Marking file as completed: {file_hash[:16]}...")

    if not _USE_REAL_SHEETS:
        # In dev mode, just log
        print(f"[Sheets] Dev mode: file marked as completed")
        return True

    # Production: Find and update the row
    try:
        service = _get_sheets_service()
        if not service:
            return False

        _ensure_spreadsheet_setup()

        # Find the row with this hash
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{PROCESSED_FILES_SHEET}!A:E"
        ).execute()

        rows = result.get("values", [])

        for i, row in enumerate(rows):
            if row and row[0] == file_hash:
                # Found the row - update status in column E (index 4)
                row_num = i + 1  # Sheets is 1-indexed
                update_range = f"{PROCESSED_FILES_SHEET}!E{row_num}"

                service.spreadsheets().values().update(
                    spreadsheetId=_SPREADSHEET_ID,
                    range=update_range,
                    valueInputOption="RAW",
                    body={"values": [["completed"]]}
                ).execute()

                print(f"[Sheets] File marked as completed: {file_hash[:16]}...")
                return True

        print(f"[Sheets] Warning: File hash not found to mark completed: {file_hash[:16]}...")
        return False

    except Exception as e:
        print(f"[Sheets] Error marking file completed: {e}")
        return False


def get_file_hash(file_bytes: bytes) -> str:
    """
    Calculate SHA256 hash of file content.

    Args:
        file_bytes: Raw file content

    Returns:
        SHA256 hash as hex string
    """
    import hashlib
    return hashlib.sha256(file_bytes).hexdigest()
