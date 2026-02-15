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
TRANSACTIONS_SHEET = "Transactions"
BUDGETS_SHEET = "Budgets"
BILLS_SHEET = "Bills"
PROCESSED_FILES_SHEET = "_Processed_Files"
MERCHANT_CATEGORIES_SHEET = "_Merchant_Categories"
MONTHLY_SUMMARY_SHEET = "_Monthly_Summary"
DAILY_SPENDING_SHEET = "_Daily_Spending"
INVENTORY_SHEET = "Inventory"
INVENTORY_PENDING_SHEET = "_Inventory_Pending"
ITEM_CATALOG_SHEET = "_Item_Catalog"
PROCESSED_FILE_PROCESSING_TTL_MINUTES = int(
    os.environ.get("PROCESSED_FILE_PROCESSING_TTL_MINUTES", "30")
)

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
_processed_files_store: dict[str, str] = {}  # Hash -> status for dev/testing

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

        # Create Bills if missing (for CC bill tracking and reminders)
        if BILLS_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': BILLS_SHEET}
                }
            })

        # Create _Processed_Files if missing (for duplicate detection)
        if PROCESSED_FILES_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': PROCESSED_FILES_SHEET}
                }
            })

        # Create _Merchant_Categories if missing (auto-learn merchant->category)
        if MERCHANT_CATEGORIES_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': MERCHANT_CATEGORIES_SHEET}
                }
            })

        # Create _Monthly_Summary if missing (Looker Studio dashboard)
        if MONTHLY_SUMMARY_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': MONTHLY_SUMMARY_SHEET}
                }
            })

        # Create _Daily_Spending if missing (Looker Studio dashboard)
        if DAILY_SPENDING_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': DAILY_SPENDING_SHEET}
                }
            })

        # Create Inventory if missing (canonical household inventory state)
        if INVENTORY_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': INVENTORY_SHEET}
                }
            })

        # Create _Inventory_Pending if missing (receipt-derived pending updates)
        if INVENTORY_PENDING_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': INVENTORY_PENDING_SHEET}
                }
            })

        # Create _Item_Catalog if missing (normalized item metadata)
        if ITEM_CATALOG_SHEET not in existing_sheets:
            requests.append({
                'addSheet': {
                    'properties': {'title': ITEM_CATALOG_SHEET}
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

        # Check if Bills has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{BILLS_SHEET}!A1:G1"
        ).execute()

        if not result.get('values'):
            # Add Bills headers - for CC bill tracking and payment reminders
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{BILLS_SHEET}!A1:G1",
                valueInputOption='RAW',
                body={'values': [[
                    'Account', 'Due_Date', 'Amount_Owing', 'Minimum_Payment',
                    'Statement_Date', 'Status', 'Paid_Date'
                ]]}
            ).execute()

        # Check if _Processed_Files has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{PROCESSED_FILES_SHEET}!A1:E1"
        ).execute()

        headers = result.get('values', [])
        if not headers or len(headers[0]) < 5:
            # Add _Processed_Files headers
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{PROCESSED_FILES_SHEET}!A1:E1",
                valueInputOption='RAW',
                body={'values': [['File_Hash', 'Filename', 'Processed_At', 'Account', 'Status']]}
            ).execute()

        # Check if _Merchant_Categories has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{MERCHANT_CATEGORIES_SHEET}!A1:D1"
        ).execute()

        if not result.get('values'):
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{MERCHANT_CATEGORIES_SHEET}!A1:D1",
                valueInputOption='RAW',
                body={'values': [['Merchant_Name', 'Category', 'Frequency', 'Last_Seen']]}
            ).execute()

        # Check if _Monthly_Summary has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{MONTHLY_SUMMARY_SHEET}!A1:G1"
        ).execute()

        if not result.get('values'):
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{MONTHLY_SUMMARY_SHEET}!A1:G1",
                valueInputOption='RAW',
                body={'values': [[
                    'Month', 'Category', 'Total_Spent', 'Transaction_Count',
                    'Avg_Transaction', 'Budget', 'Budget_Remaining'
                ]]}
            ).execute()

        # Check if _Daily_Spending has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{DAILY_SPENDING_SHEET}!A1:C1"
        ).execute()

        if not result.get('values'):
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{DAILY_SPENDING_SHEET}!A1:C1",
                valueInputOption='RAW',
                body={'values': [['Date', 'Category', 'Daily_Total']]}
            ).execute()

        # Check if Inventory has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{INVENTORY_SHEET}!A1:J1"
        ).execute()

        if not result.get('values'):
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{INVENTORY_SHEET}!A1:J1",
                valueInputOption='RAW',
                body={'values': [[
                    'Item', 'Normalized', 'Category', 'Location', 'Status',
                    'Last_Bought', 'Last_Confirmed', 'Confidence', 'Source', 'Notes'
                ]]}
            ).execute()

        # Check if _Inventory_Pending has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{INVENTORY_PENDING_SHEET}!A1:L1"
        ).execute()

        if not result.get('values'):
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{INVENTORY_PENDING_SHEET}!A1:L1",
                valueInputOption='RAW',
                body={'values': [[
                    'Pending_ID', 'Receipt_ID', 'Date', 'Store', 'Action', 'Raw_Item',
                    'Normalized', 'Suggested_Category', 'Suggested_Location', 'Status',
                    'Applied_At', 'Notes'
                ]]}
            ).execute()

        # Check if _Item_Catalog has headers
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{ITEM_CATALOG_SHEET}!A1:H1"
        ).execute()

        if not result.get('values'):
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{ITEM_CATALOG_SHEET}!A1:H1",
                valueInputOption='RAW',
                body={'values': [[
                    'Normalized', 'Canonical_Item', 'Category', 'Default_Location',
                    'Is_Inventory', 'Confidence', 'User_Locked', 'Last_Seen'
                ]]}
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
    global _sheets_store, _inventory_store, _inventory_pending_store, _item_catalog_store
    _sheets_store = []
    _inventory_store = []
    _inventory_pending_store = []
    _item_catalog_store = []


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
_inventory_store: list[dict] = []
_inventory_pending_store: list[dict] = []
_item_catalog_store: list[dict] = []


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
    # Format amount as $CAD currency
    if isinstance(amount, str):
        amount_str = amount if amount.startswith("$") else f"${amount}"
    else:
        amount_str = f"${amount:.2f}"

    transaction = {
        "Date": date,
        "Description": description,
        "Amount": amount_str,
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
        # Format as $CAD currency
        if isinstance(amount, str):
            amount_str = amount if amount.startswith("$") else f"${amount}"
        else:
            amount_str = f"${amount:.2f}"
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
        # Reverse values so newest transactions appear first (descending chronological order)
        # Statement processors return transactions in chronological order (oldest first)
        # Reversing puts newest at row 2 (top of data)
        reversed_values = list(reversed(all_values))
        end_col = 'J'  # 10 columns (A-J)
        end_row = 1 + num_rows  # Row 2 to Row N+1

        print(f"[Sheets] Writing {num_rows} rows of data (newest first)...")
        service.spreadsheets().values().update(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{TRANSACTIONS_SHEET}!A2:{end_col}{end_row}",
            valueInputOption='RAW',
            body={'values': reversed_values}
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


def find_matching_cc_transaction(
    store_name: str,
    amount: float,
    receipt_date: str,
    days_tolerance: int = 5
) -> dict | None:
    """
    Find a CC/Bank transaction that matches a receipt.

    Matching logic:
    1. Date within days_tolerance (CC transactions may post days later)
    2. Amount matches (within $0.50 tolerance for tips/rounding)
    3. Store name fuzzy match (contains check)

    Args:
        store_name: Store name from receipt (e.g., "Costco")
        amount: Receipt total amount (positive, will be matched against negative CC charge)
        receipt_date: Receipt date (YYYY-MM-DD)
        days_tolerance: Days before/after receipt date to search

    Returns:
        Matching transaction dict or None if not found
    """
    from datetime import datetime, timedelta

    print(f"[Matching] Looking for CC match: {store_name} ${amount} on {receipt_date}")

    # Calculate date range
    try:
        receipt_dt = datetime.strptime(receipt_date, "%Y-%m-%d")
        start_date = (receipt_dt - timedelta(days=days_tolerance)).strftime("%Y-%m-%d")
        end_date = (receipt_dt + timedelta(days=days_tolerance)).strftime("%Y-%m-%d")
    except ValueError:
        print(f"[Matching] Invalid date format: {receipt_date}")
        return None

    # Get transactions in date range (CC and Bank sources)
    transactions = get_transactions(start_date=start_date, end_date=end_date)

    # Normalize store name for matching
    store_lower = store_name.lower().strip()
    # Extract first word for broader matching (e.g., "Costco" from "Costco Wholesale")
    store_first_word = store_lower.split()[0] if store_lower else ""

    for tx in transactions:
        # Only match against CC or Bank transactions (not receipts)
        source = tx.get("Source", "").lower()
        if source not in ("cc", "bank"):
            continue

        # Skip already matched transactions
        if str(tx.get("Matched", "")).upper() == "TRUE":
            continue

        # Amount matching: receipt is positive, CC charge is negative
        # Allow $0.50 tolerance for tips or rounding
        tx_amount_str = str(tx.get("Amount", "0"))
        try:
            tx_amount = float(tx_amount_str.replace("$", "").replace(",", "").strip())
        except ValueError:
            continue

        # CC charges are typically negative, receipt totals are positive
        # Match if absolute values are close
        if abs(abs(tx_amount) - abs(amount)) > 0.50:
            continue

        # Store name matching (fuzzy)
        tx_desc = tx.get("Description", "").lower()

        # Check if store name appears in transaction description
        # OR if first word matches (handles "Costco" matching "COSTCO WHOLESALE #546")
        if store_lower in tx_desc or store_first_word in tx_desc or tx_desc in store_lower:
            print(f"[Matching] Found match: {tx.get('Description')} ${tx_amount} on {tx.get('Date')}")
            return tx

    print(f"[Matching] No matching CC transaction found")
    return None


def mark_transaction_as_matched(
    date: str,
    description: str,
    amount: float,
    receipt_id: str = ""
) -> bool:
    """
    Mark a specific transaction as matched to a receipt.

    Args:
        date: Transaction date
        description: Transaction description (for identification)
        amount: Transaction amount
        receipt_id: Receipt ID to link

    Returns:
        True if successfully marked
    """
    print(f"[Matching] Marking as matched: {description} on {date}")

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        # Development: update in-memory
        for tx in _transactions_store:
            tx_amount = float(str(tx.get("Amount", "0")).replace("$", "").replace(",", "").strip())
            if (tx.get("Date") == date and
                tx.get("Description") == description and
                abs(tx_amount - amount) < 0.01):
                tx["Matched"] = "TRUE"
                tx["Notes"] = f"Matched to {receipt_id}" if receipt_id else "Matched to receipt"
                return True
        return False

    try:
        service = _get_sheets_service()
        if not service:
            return False

        # Find and update the row
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{TRANSACTIONS_SHEET}!A:J"
        ).execute()

        rows = result.get("values", [])

        for i, row in enumerate(rows[1:], start=2):  # Skip header
            if len(row) < 3:
                continue

            row_date = row[0] if row else ""
            row_desc = row[1] if len(row) > 1 else ""
            row_amount_str = row[2] if len(row) > 2 else "0"

            try:
                row_amount = float(str(row_amount_str).replace("$", "").replace(",", "").strip())
            except ValueError:
                continue

            if (row_date == date and
                row_desc == description and
                abs(row_amount - amount) < 0.01):
                # Update Matched column (I) and Notes column (J)
                notes = f"Matched to {receipt_id}" if receipt_id else "Matched to receipt"
                update_range = f"{TRANSACTIONS_SHEET}!I{i}:J{i}"
                update_values = [["TRUE", notes]]

                service.spreadsheets().values().update(
                    spreadsheetId=_SPREADSHEET_ID,
                    range=update_range,
                    valueInputOption="RAW",
                    body={"values": update_values}
                ).execute()

                print(f"[Matching] Marked row {i} as matched")
                return True

        print(f"[Matching] Transaction not found for marking")
        return False

    except Exception as e:
        print(f"[Matching] Error marking transaction: {e}")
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
# Inventory (Sheet-Canonical State)
# =============================================================================

def _inventory_timestamp() -> str:
    """Generate a local timestamp string used by inventory records."""
    return datetime.now(timezone(timedelta(hours=-5))).strftime("%Y-%m-%d %H:%M:%S")


def get_inventory_store() -> list[dict]:
    """Get the in-memory inventory store (for testing)."""
    return _inventory_store


def clear_inventory_store() -> None:
    """Clear the in-memory inventory store (for testing)."""
    global _inventory_store
    _inventory_store = []


def get_inventory_pending_store() -> list[dict]:
    """Get the in-memory inventory pending store (for testing)."""
    return _inventory_pending_store


def clear_inventory_pending_store() -> None:
    """Clear the in-memory inventory pending store (for testing)."""
    global _inventory_pending_store
    _inventory_pending_store = []


def get_item_catalog_store() -> list[dict]:
    """Get the in-memory item catalog store (for testing)."""
    return _item_catalog_store


def clear_item_catalog_store() -> None:
    """Clear the in-memory item catalog store (for testing)."""
    global _item_catalog_store
    _item_catalog_store = []


def upsert_item_catalog_entry(
    normalized: str,
    canonical_item: str,
    category: str,
    default_location: str,
    is_inventory: bool = True,
    confidence: float = 0.8,
    user_locked: bool = False,
    last_seen: str = ""
) -> bool:
    """
    Upsert an item catalog mapping by normalized key.

    Args:
        normalized: Canonical normalized key
        canonical_item: Human-friendly item name
        category: Category like produce/dairy/household
        default_location: Suggested location such as fridge/pantry/freezer
        is_inventory: Whether this should be tracked in inventory
        confidence: Classification confidence score
        user_locked: If true, downstream logic can avoid overwriting
        last_seen: Optional timestamp
    """
    normalized_key = normalized.strip().lower()
    if not normalized_key:
        return False

    entry = {
        "Normalized": normalized_key,
        "Canonical_Item": canonical_item.strip(),
        "Category": category.strip() or "other",
        "Default_Location": default_location.strip() or "other",
        "Is_Inventory": "TRUE" if is_inventory else "FALSE",
        "Confidence": f"{confidence:.2f}",
        "User_Locked": "TRUE" if user_locked else "FALSE",
        "Last_Seen": last_seen or _inventory_timestamp(),
    }

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        for i, existing in enumerate(_item_catalog_store):
            if existing.get("Normalized", "").lower() == normalized_key:
                _item_catalog_store[i] = entry
                return True
        _item_catalog_store.append(entry)
        return True

    try:
        _ensure_spreadsheet_setup()
        service = _get_sheets_service()
        if not service:
            return False

        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{ITEM_CATALOG_SHEET}!A2:H"
        ).execute()
        rows = result.get("values", [])

        row_index = None
        for i, row in enumerate(rows):
            row_key = row[0].strip().lower() if row and row[0] else ""
            if row_key == normalized_key:
                row_index = i + 2
                break

        values = [[
            entry["Normalized"],
            entry["Canonical_Item"],
            entry["Category"],
            entry["Default_Location"],
            entry["Is_Inventory"],
            entry["Confidence"],
            entry["User_Locked"],
            entry["Last_Seen"],
        ]]

        if row_index:
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{ITEM_CATALOG_SHEET}!A{row_index}:H{row_index}",
                valueInputOption="RAW",
                body={"values": values}
            ).execute()
        else:
            _insert_row_at_top(ITEM_CATALOG_SHEET, values[0], 8)

        return True
    except Exception as e:
        print(f"[Inventory] Catalog upsert error: {e}")
        return False


def get_item_catalog_entry(normalized: str) -> dict | None:
    """Get a catalog entry by normalized key."""
    normalized_key = normalized.strip().lower()
    if not normalized_key:
        return None

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        for entry in _item_catalog_store:
            if entry.get("Normalized", "").lower() == normalized_key:
                return dict(entry)
        return None

    try:
        service = _get_sheets_service()
        if not service:
            return None
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{ITEM_CATALOG_SHEET}!A2:H"
        ).execute()
        rows = result.get("values", [])
        for row in rows:
            while len(row) < 8:
                row.append("")
            if row[0].strip().lower() == normalized_key:
                return {
                    "Normalized": row[0],
                    "Canonical_Item": row[1],
                    "Category": row[2],
                    "Default_Location": row[3],
                    "Is_Inventory": row[4],
                    "Confidence": row[5],
                    "User_Locked": row[6],
                    "Last_Seen": row[7],
                }
    except Exception as e:
        print(f"[Inventory] Catalog fetch error: {e}")
    return None


def append_inventory_pending(
    pending_id: str,
    receipt_id: str,
    date: str,
    store: str,
    action: str,
    raw_item: str,
    normalized: str,
    suggested_category: str,
    suggested_location: str,
    status: str = "PENDING",
    applied_at: str = "",
    notes: str = ""
) -> bool:
    """Append a pending inventory update row."""
    row = {
        "Pending_ID": pending_id,
        "Receipt_ID": receipt_id,
        "Date": date,
        "Store": store,
        "Action": action,
        "Raw_Item": raw_item,
        "Normalized": normalized,
        "Suggested_Category": suggested_category,
        "Suggested_Location": suggested_location,
        "Status": status,
        "Applied_At": applied_at,
        "Notes": notes,
    }

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        _inventory_pending_store.append(row)
        return True

    try:
        _ensure_spreadsheet_setup()
        values = [
            row["Pending_ID"],
            row["Receipt_ID"],
            row["Date"],
            row["Store"],
            row["Action"],
            row["Raw_Item"],
            row["Normalized"],
            row["Suggested_Category"],
            row["Suggested_Location"],
            row["Status"],
            row["Applied_At"],
            row["Notes"],
        ]
        return _insert_row_at_top(INVENTORY_PENDING_SHEET, values, 12)
    except Exception as e:
        print(f"[Inventory] Pending append error: {e}")
        return False


def get_inventory_pending(
    receipt_id: str | None = None,
    status: str | None = None,
    suggested_location: str | None = None
) -> list[dict]:
    """Fetch pending inventory updates with optional filters."""
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        rows = list(_inventory_pending_store)
    else:
        rows = []
        try:
            service = _get_sheets_service()
            if not service:
                return []
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{INVENTORY_PENDING_SHEET}!A2:L"
            ).execute()
            values = result.get("values", [])
            for row in values:
                while len(row) < 12:
                    row.append("")
                rows.append({
                    "Pending_ID": row[0],
                    "Receipt_ID": row[1],
                    "Date": row[2],
                    "Store": row[3],
                    "Action": row[4],
                    "Raw_Item": row[5],
                    "Normalized": row[6],
                    "Suggested_Category": row[7],
                    "Suggested_Location": row[8],
                    "Status": row[9],
                    "Applied_At": row[10],
                    "Notes": row[11],
                })
        except Exception as e:
            print(f"[Inventory] Pending fetch error: {e}")
            return []

    filtered = []
    for row in rows:
        if receipt_id and row.get("Receipt_ID", "") != receipt_id:
            continue
        if status and row.get("Status", "").upper() != status.upper():
            continue
        if suggested_location and row.get("Suggested_Location", "").lower() != suggested_location.lower():
            continue
        filtered.append(row)
    return filtered


def set_inventory_pending_status_by_receipt(
    receipt_id: str,
    status: str,
    notes: str = ""
) -> int:
    """Set status for all pending updates belonging to a receipt."""
    status_upper = status.upper()
    applied_at = _inventory_timestamp() if status_upper in {"APPLIED", "SKIPPED"} else ""
    updated = 0

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        for row in _inventory_pending_store:
            if row.get("Receipt_ID", "") != receipt_id:
                continue
            row["Status"] = status_upper
            row["Applied_At"] = applied_at
            if notes:
                row["Notes"] = notes
            updated += 1
        return updated

    try:
        service = _get_sheets_service()
        if not service:
            return 0

        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{INVENTORY_PENDING_SHEET}!A2:L"
        ).execute()
        rows = result.get("values", [])
        for i, row in enumerate(rows, start=2):
            row_receipt = row[1] if len(row) > 1 else ""
            if row_receipt != receipt_id:
                continue
            current_notes = row[11] if len(row) > 11 else ""
            next_notes = notes or current_notes
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{INVENTORY_PENDING_SHEET}!J{i}:L{i}",
                valueInputOption="RAW",
                body={"values": [[status_upper, applied_at, next_notes]]}
            ).execute()
            updated += 1
    except Exception as e:
        print(f"[Inventory] Pending status update error: {e}")
        return 0

    return updated


def upsert_inventory_item(
    item: str,
    normalized: str,
    category: str,
    location: str,
    status: str = "IN_STOCK",
    last_bought: str = "",
    last_confirmed: str = "",
    confidence: float = 0.9,
    source: str = "",
    notes: str = ""
) -> bool:
    """Upsert canonical inventory state by normalized key."""
    normalized_key = normalized.strip().lower()
    if not normalized_key:
        return False

    row = {
        "Item": item.strip() or normalized_key,
        "Normalized": normalized_key,
        "Category": category.strip() or "other",
        "Location": location.strip() or "other",
        "Status": status.strip().upper() or "IN_STOCK",
        "Last_Bought": last_bought.strip(),
        "Last_Confirmed": last_confirmed.strip() or _inventory_timestamp(),
        "Confidence": f"{confidence:.2f}",
        "Source": source.strip(),
        "Notes": notes.strip(),
    }

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        for i, existing in enumerate(_inventory_store):
            if existing.get("Normalized", "").lower() == normalized_key:
                merged = dict(existing)
                merged.update(row)
                _inventory_store[i] = merged
                return True
        _inventory_store.append(row)
        return True

    try:
        _ensure_spreadsheet_setup()
        service = _get_sheets_service()
        if not service:
            return False

        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{INVENTORY_SHEET}!A2:J"
        ).execute()
        rows = result.get("values", [])

        row_index = None
        for i, existing in enumerate(rows):
            key = existing[1].strip().lower() if len(existing) > 1 and existing[1] else ""
            if key == normalized_key:
                row_index = i + 2
                break

        values = [[
            row["Item"],
            row["Normalized"],
            row["Category"],
            row["Location"],
            row["Status"],
            row["Last_Bought"],
            row["Last_Confirmed"],
            row["Confidence"],
            row["Source"],
            row["Notes"],
        ]]

        if row_index:
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{INVENTORY_SHEET}!A{row_index}:J{row_index}",
                valueInputOption="RAW",
                body={"values": values}
            ).execute()
        else:
            _insert_row_at_top(INVENTORY_SHEET, values[0], 10)
        return True
    except Exception as e:
        print(f"[Inventory] Upsert error: {e}")
        return False


def get_inventory(location: str | None = None, statuses: list[str] | None = None) -> list[dict]:
    """Fetch canonical inventory with optional location/status filtering."""
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        rows = list(_inventory_store)
    else:
        rows = []
        try:
            service = _get_sheets_service()
            if not service:
                return []
            result = service.spreadsheets().values().get(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{INVENTORY_SHEET}!A2:J"
            ).execute()
            values = result.get("values", [])
            for row in values:
                while len(row) < 10:
                    row.append("")
                rows.append({
                    "Item": row[0],
                    "Normalized": row[1],
                    "Category": row[2],
                    "Location": row[3],
                    "Status": row[4],
                    "Last_Bought": row[5],
                    "Last_Confirmed": row[6],
                    "Confidence": row[7],
                    "Source": row[8],
                    "Notes": row[9],
                })
        except Exception as e:
            print(f"[Inventory] Fetch error: {e}")
            return []

    statuses_upper = {s.upper() for s in statuses} if statuses else None
    filtered = []
    for row in rows:
        if location and row.get("Location", "").lower() != location.lower():
            continue
        row_status = row.get("Status", "").upper()
        if statuses_upper and row_status not in statuses_upper:
            continue
        filtered.append(row)
    return filtered


def mark_inventory_status(
    normalized: str,
    status: str,
    notes: str = "",
    source: str = "manual"
) -> bool:
    """Update an inventory item's status while refreshing Last_Confirmed."""
    existing = get_inventory_item(normalized)
    if not existing:
        return False

    merged_notes = existing.get("Notes", "")
    if notes:
        merged_notes = f"{merged_notes}; {notes}".strip("; ")

    try:
        confidence_value = float(existing.get("Confidence", 0.8))
    except (TypeError, ValueError):
        confidence_value = 0.8

    return upsert_inventory_item(
        item=existing.get("Item", normalized),
        normalized=normalized,
        category=existing.get("Category", "other"),
        location=existing.get("Location", "other"),
        status=status.upper(),
        last_bought=existing.get("Last_Bought", ""),
        last_confirmed=_inventory_timestamp(),
        confidence=confidence_value,
        source=source or existing.get("Source", ""),
        notes=merged_notes
    )


def get_inventory_item(normalized: str) -> dict | None:
    """Get one inventory item by normalized key."""
    normalized_key = normalized.strip().lower()
    if not normalized_key:
        return None
    for row in get_inventory():
        if row.get("Normalized", "").lower() == normalized_key:
            return row
    return None


def apply_inventory_snapshot(location: str, items: list[str], source: str = "manual") -> dict:
    """
    Reconcile a location snapshot.

    Rules:
    - Items in snapshot become IN_STOCK.
    - Existing IN_STOCK items in the same location but missing from snapshot become OUT.
    """
    location_key = location.strip().lower()
    snapshot_items = []
    for item in items:
        cleaned = item.strip().lower()
        if cleaned and cleaned not in snapshot_items:
            snapshot_items.append(cleaned)

    existing_rows = get_inventory(location=location_key)
    existing_by_key = {r.get("Normalized", "").lower(): r for r in existing_rows}

    upserted = 0
    marked_out = 0

    for normalized in snapshot_items:
        existing = existing_by_key.get(normalized)
        category = existing.get("Category", "other") if existing else "other"
        notes = existing.get("Notes", "") if existing else ""
        item_name = existing.get("Item", normalized.title()) if existing else normalized.title()
        if upsert_inventory_item(
            item=item_name,
            normalized=normalized,
            category=category,
            location=location_key,
            status="IN_STOCK",
            last_bought=existing.get("Last_Bought", "") if existing else "",
            last_confirmed=_inventory_timestamp(),
            confidence=float(existing.get("Confidence", 0.9)) if existing else 0.9,
            source=source,
            notes=notes
        ):
            upserted += 1

    for normalized, existing in existing_by_key.items():
        if normalized in snapshot_items:
            continue
        if existing.get("Status", "").upper() != "IN_STOCK":
            continue
        if mark_inventory_status(normalized, "OUT", notes="Snapshot reconciliation", source=source):
            marked_out += 1

    return {
        "location": location_key,
        "snapshot_count": len(snapshot_items),
        "upserted": upserted,
        "marked_out": marked_out
    }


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

def _get_file_processing_state(file_hash: str) -> str:
    """
    Resolve latest processed-file state.

    Returns:
        "missing"     -> no recent processed-file record for this hash
        "processing"  -> in-flight processing record (within TTL)
        "completed"   -> completed or fail-safe state
    """
    global _processed_files_store

    if not _USE_REAL_SHEETS:
        status = _processed_files_store.get(file_hash)
        if status == "processing":
            return "processing"
        if status is not None:
            return "completed"
        return "missing"

    try:
        service = _get_sheets_service()
        if not service:
            print("[Sheets] No service available, assuming file processed (fail-safe)")
            return "completed"

        _ensure_spreadsheet_setup()

        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{PROCESSED_FILES_SHEET}!A:E"
        ).execute()

        rows = result.get("values", [])

        latest_status = None
        latest_timestamp = ""
        for row in reversed(rows[1:]):  # Skip header, prefer most recent entry
            if not row:
                continue
            row_hash = row[0] if len(row) > 0 else ""
            row_status = row[4] if len(row) > 4 else "completed"  # Default for old rows

            if row_hash == file_hash:
                latest_status = row_status
                latest_timestamp = row[2] if len(row) > 2 else ""
                break

        if latest_status is None:
            return "missing"

        if latest_status == "processing":
            if latest_timestamp:
                try:
                    processed_at = datetime.strptime(
                        latest_timestamp,
                        "%Y-%m-%d %H:%M:%S"
                    ).replace(tzinfo=timezone(timedelta(hours=-5)))
                    now = datetime.now(timezone(timedelta(hours=-5)))
                    age_seconds = (now - processed_at).total_seconds()
                    ttl_seconds = PROCESSED_FILE_PROCESSING_TTL_MINUTES * 60

                    if age_seconds < ttl_seconds:
                        print(
                            f"[Sheets] File found with status=processing ({int(age_seconds)}s old), "
                            f"skipping retry: {file_hash[:16]}..."
                        )
                        return "processing"

                    print(
                        f"[Sheets] Processing entry stale ({int(age_seconds)}s old), allowing retry: "
                        f"{file_hash[:16]}..."
                    )
                    return "missing"
                except ValueError:
                    print(
                        f"[Sheets] Could not parse processing timestamp '{latest_timestamp}', "
                        f"assuming in-flight: {file_hash[:16]}..."
                    )
                    return "processing"

            print(f"[Sheets] Processing timestamp missing, assuming in-flight: {file_hash[:16]}...")
            return "processing"

        print(f"[Sheets] File already processed (status={latest_status}): {file_hash[:16]}...")
        return "completed"

    except Exception as e:
        # Fail-safe to prevent duplicate processing storms on transient API failures.
        print(f"[Sheets] Error checking processed file: {e}")
        print("[Sheets] FAIL-SAFE: Assuming file processed to prevent duplicates")
        return "completed"


def is_file_processing(file_hash: str) -> bool:
    """
    Check if file is currently in-flight processing (status=processing within TTL).
    """
    print(f"[Sheets] Checking if file is in-flight: {file_hash[:16]}...")
    return _get_file_processing_state(file_hash) == "processing"


def is_file_processed(file_hash: str) -> bool:
    """
    Check if file should be treated as already handled.

    Returns True for both in-flight processing and completed states,
    so callers can prevent duplicate work and retry storms.
    """
    print(f"[Sheets] Checking if file hash exists: {file_hash[:16]}...")
    return _get_file_processing_state(file_hash) != "missing"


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
        _processed_files_store[file_hash] = status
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
        # In dev mode, update in-memory status
        _processed_files_store[file_hash] = "completed"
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

        row_num = None
        for i in range(len(rows) - 1, -1, -1):
            row = rows[i]
            if row and row[0] == file_hash:
                # Found the latest row - update status in column E (index 4)
                row_num = i + 1  # Sheets is 1-indexed
                break

        if row_num is not None:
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


# =============================================================================
# Bill Tracking Functions
# =============================================================================

def save_bill(
    account: str,
    due_date: str,
    amount_owing: float,
    minimum_payment: float = 0.0,
    statement_date: str = ""
) -> bool:
    """
    Save or update a credit card bill for tracking and reminders.

    If a bill already exists for this account with status 'pending', it updates it.
    Otherwise creates a new entry.

    Args:
        account: Credit card account name (e.g., "NEO Financial", "CIBC Visa")
        due_date: Payment due date (YYYY-MM-DD)
        amount_owing: Total amount owed
        minimum_payment: Minimum payment required
        statement_date: Statement closing date (YYYY-MM-DD)

    Returns:
        True if successful
    """
    from datetime import datetime

    print(f"[Bills] Saving bill: {account} - ${amount_owing} due {due_date}")

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        print(f"[Bills-Dev] Bill saved in dev mode: {account}")
        return True

    try:
        _ensure_spreadsheet_setup()
        service = _get_sheets_service()
        if not service:
            print("[Bills] No service available")
            return False

        # Check if there's an existing pending bill for this account
        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{BILLS_SHEET}!A2:G"
        ).execute()

        rows = result.get('values', [])
        existing_row = None

        for idx, row in enumerate(rows):
            if len(row) >= 6:
                row_account = row[0]
                row_status = row[5] if len(row) > 5 else "pending"
                if row_account.lower() == account.lower() and row_status.lower() == "pending":
                    existing_row = idx + 2  # +2 for header and 0-index
                    break

        values = [
            account,
            due_date,
            f"${amount_owing:.2f}",
            f"${minimum_payment:.2f}",
            statement_date or datetime.now().strftime("%Y-%m-%d"),
            "pending",
            ""  # Paid_Date empty
        ]

        if existing_row:
            # Update existing bill
            service.spreadsheets().values().update(
                spreadsheetId=_SPREADSHEET_ID,
                range=f"{BILLS_SHEET}!A{existing_row}:G{existing_row}",
                valueInputOption='RAW',
                body={'values': [values]}
            ).execute()
            print(f"[Bills] Updated existing bill for {account}")
        else:
            # Insert new bill at top (after header)
            success = _insert_row_at_top(BILLS_SHEET, values, 7)
            if success:
                print(f"[Bills] New bill saved for {account}")
            else:
                print(f"[Bills] Failed to save bill for {account}")
                return False

        return True

    except Exception as e:
        print(f"[Bills] Error saving bill: {e}")
        return False


def get_upcoming_bills(days_ahead: int = 7) -> list[dict]:
    """
    Get bills that are due within the specified number of days.

    Args:
        days_ahead: Number of days to look ahead (default 7)

    Returns:
        List of bill dictionaries with account, due_date, amount_owing, etc.
    """
    from datetime import datetime, timedelta

    bills = []
    today = datetime.now().date()
    cutoff = today + timedelta(days=days_ahead)

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        return bills

    try:
        service = _get_sheets_service()
        if not service:
            return []

        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{BILLS_SHEET}!A2:G"
        ).execute()

        rows = result.get('values', [])
        print(f"[Bills] Checking {len(rows)} bills for upcoming due dates")

        for row in rows:
            if len(row) < 6:
                continue

            account = row[0]
            due_date_str = row[1]
            amount_owing = row[2] if len(row) > 2 else "$0.00"
            minimum_payment = row[3] if len(row) > 3 else "$0.00"
            statement_date = row[4] if len(row) > 4 else ""
            status = row[5] if len(row) > 5 else "pending"

            # Skip paid bills
            if status.lower() == "paid":
                continue

            # Parse due date
            try:
                due_date = datetime.strptime(due_date_str, "%Y-%m-%d").date()
            except ValueError:
                continue

            # Check if within range (including overdue)
            if due_date <= cutoff:
                days_until = (due_date - today).days
                if days_until < 0:
                    urgency = "OVERDUE"
                elif days_until == 0:
                    urgency = "DUE TODAY"
                elif days_until == 1:
                    urgency = "DUE TOMORROW"
                elif days_until <= 3:
                    urgency = "DUE SOON"
                else:
                    urgency = f"Due in {days_until} days"

                bills.append({
                    "account": account,
                    "due_date": due_date_str,
                    "days_until": days_until,
                    "urgency": urgency,
                    "amount_owing": amount_owing,
                    "minimum_payment": minimum_payment,
                    "statement_date": statement_date,
                    "status": status
                })

        # Sort by due date (most urgent first)
        bills.sort(key=lambda x: x["days_until"])
        print(f"[Bills] Found {len(bills)} upcoming bills")

        return bills

    except Exception as e:
        print(f"[Bills] Error fetching bills: {e}")
        return []


def mark_bill_paid(account: str, paid_date: str = "") -> bool:
    """
    Mark a bill as paid.

    Args:
        account: Credit card account name
        paid_date: Date payment was made (defaults to today)

    Returns:
        True if successful
    """
    from datetime import datetime

    if not paid_date:
        paid_date = datetime.now().strftime("%Y-%m-%d")

    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        print(f"[Bills-Dev] Bill marked paid: {account}")
        return True

    try:
        service = _get_sheets_service()
        if not service:
            return False

        result = service.spreadsheets().values().get(
            spreadsheetId=_SPREADSHEET_ID,
            range=f"{BILLS_SHEET}!A2:G"
        ).execute()

        rows = result.get('values', [])

        for idx, row in enumerate(rows):
            if len(row) >= 1:
                row_account = row[0]
                row_status = row[5] if len(row) > 5 else "pending"

                if row_account.lower() == account.lower() and row_status.lower() == "pending":
                    # Update status and paid date
                    row_num = idx + 2
                    service.spreadsheets().values().update(
                        spreadsheetId=_SPREADSHEET_ID,
                        range=f"{BILLS_SHEET}!F{row_num}:G{row_num}",
                        valueInputOption='RAW',
                        body={'values': [["paid", paid_date]]}
                    ).execute()
                    print(f"[Bills] Marked {account} as paid on {paid_date}")
                    return True

        print(f"[Bills] No pending bill found for {account}")
        return False

    except Exception as e:
        print(f"[Bills] Error marking bill paid: {e}")
        return False
