"""
Dashboard Data Aggregation

Computes monthly and daily spending aggregations for Looker Studio dashboards.
Maintains two sheets:
- _Monthly_Summary: Category breakdown per month with budget info
- _Daily_Spending: Time-series spending per day per category

Both support incremental updates (after statement uploads) and full rebuilds.
"""

import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta

_USE_REAL_SHEETS = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_SPREADSHEET_ID = os.environ.get("CORTEX_SPREADSHEET_ID", "")

# Sheet names
MONTHLY_SUMMARY_SHEET = "_Monthly_Summary"
DAILY_SPENDING_SHEET = "_Daily_Spending"

# In-memory stores for development/testing
_monthly_summary_store: list[dict] = []
_daily_spending_store: list[dict] = []


# =============================================================================
# Full Rebuild
# =============================================================================

def rebuild_dashboard_data() -> dict:
    """
    Full rebuild of all dashboard aggregation sheets from Transactions data.

    Reads all transactions, recomputes monthly and daily aggregations,
    and overwrites the dashboard sheets.

    Returns:
        Dict with months_written, daily_rows_written counts
    """
    from ....sheets_sync import get_transactions, get_budgets

    print("[Dashboard] Starting full rebuild...")

    transactions = get_transactions()
    budgets = get_budgets()

    # Compute aggregations
    monthly = _aggregate_monthly(transactions, budgets)
    daily = _aggregate_daily(transactions)

    # Write to sheets
    months_written = _write_monthly_summary(monthly, full_replace=True)
    daily_written = _write_daily_spending(daily, full_replace=True)

    print(f"[Dashboard] Rebuild complete: {months_written} monthly rows, {daily_written} daily rows")

    return {
        "months_written": months_written,
        "daily_rows_written": daily_written,
        "total_transactions": len(transactions),
    }


# =============================================================================
# Incremental Update
# =============================================================================

def update_dashboard_incremental(new_transactions: list[dict]) -> dict:
    """
    Incrementally update dashboard sheets with newly-added transactions.

    More efficient than full rebuild — only touches affected months/days.

    Args:
        new_transactions: List of transaction dicts just saved to Sheets

    Returns:
        Dict with months_updated, daily_rows_updated counts
    """
    from ....sheets_sync import get_transactions, get_budgets

    if not new_transactions:
        return {"months_updated": 0, "daily_rows_updated": 0}

    print(f"[Dashboard] Incremental update with {len(new_transactions)} transactions...")

    # Determine affected date range
    dates = []
    for tx in new_transactions:
        date_str = tx.get("date", tx.get("Date", ""))[:10]
        if date_str:
            dates.append(date_str)

    if not dates:
        return {"months_updated": 0, "daily_rows_updated": 0}

    min_date = min(dates)
    max_date = max(dates)

    # For affected months, fetch ALL transactions in that range and recompute
    min_month = min_date[:7]  # YYYY-MM
    max_month = max_date[:7]

    # Expand to full month boundaries
    month_start = f"{min_month}-01"
    # End of max_month
    year, month = int(max_month[:4]), int(max_month[5:7])
    if month == 12:
        month_end_date = datetime(year + 1, 1, 1) - timedelta(days=1)
    else:
        month_end_date = datetime(year, month + 1, 1) - timedelta(days=1)
    month_end = month_end_date.strftime("%Y-%m-%d")

    # Fetch all transactions in the affected range
    affected_txs = get_transactions(start_date=month_start, end_date=month_end)
    budgets = get_budgets()

    # Recompute aggregations for affected range
    monthly = _aggregate_monthly(affected_txs, budgets)
    daily = _aggregate_daily(affected_txs)

    # Merge into existing sheets (replace only affected rows)
    months_updated = _write_monthly_summary(monthly, full_replace=False)
    daily_updated = _write_daily_spending(daily, full_replace=False)

    print(f"[Dashboard] Incremental update: {months_updated} monthly, {daily_updated} daily rows")

    return {
        "months_updated": months_updated,
        "daily_rows_updated": daily_updated,
    }


# =============================================================================
# Aggregation Logic
# =============================================================================

def _aggregate_monthly(
    transactions: list[dict],
    budgets: list[dict]
) -> list[dict]:
    """
    Aggregate transactions into monthly category summaries.

    Returns list of dicts with: Month, Category, Total_Spent, Transaction_Count,
    Avg_Transaction, Budget, Budget_Remaining
    """
    # Build budget lookup
    budget_map = {}
    for b in budgets:
        try:
            budget_map[b["Category"]] = float(b.get("Monthly_Budget", 0))
        except (ValueError, TypeError):
            pass

    # Aggregate by (month, category)
    monthly_data = defaultdict(lambda: {"total": 0.0, "count": 0})

    for tx in transactions:
        category = tx.get("Category", tx.get("category", "Other"))
        date_str = tx.get("Date", tx.get("date", ""))[:10]

        # Skip transfers and income for expense dashboard
        if category in ("Transfer", "Income"):
            continue

        amount = _parse_amount(tx.get("Amount", tx.get("amount", "0")))

        # We want expense amounts as positive
        expense_amount = abs(amount)
        if expense_amount == 0:
            continue

        # Skip bank deposits
        source = tx.get("Source", tx.get("source", ""))
        if amount > 0 and source.lower() == "bank":
            continue

        month = date_str[:7] if date_str else "Unknown"
        key = (month, category)
        monthly_data[key]["total"] += expense_amount
        monthly_data[key]["count"] += 1

    # Convert to list of dicts
    result = []
    for (month, category), data in sorted(monthly_data.items()):
        budget = budget_map.get(category, 0)
        avg = data["total"] / data["count"] if data["count"] > 0 else 0

        result.append({
            "Month": month,
            "Category": category,
            "Total_Spent": round(data["total"], 2),
            "Transaction_Count": data["count"],
            "Avg_Transaction": round(avg, 2),
            "Budget": round(budget, 2),
            "Budget_Remaining": round(budget - data["total"], 2) if budget > 0 else 0,
        })

    return result


def _aggregate_daily(transactions: list[dict]) -> list[dict]:
    """
    Aggregate transactions into daily category totals.

    Returns list of dicts with: Date, Category, Daily_Total
    """
    daily_data = defaultdict(float)

    for tx in transactions:
        category = tx.get("Category", tx.get("category", "Other"))
        date_str = tx.get("Date", tx.get("date", ""))[:10]

        # Skip transfers and income
        if category in ("Transfer", "Income"):
            continue

        amount = _parse_amount(tx.get("Amount", tx.get("amount", "0")))
        expense_amount = abs(amount)
        if expense_amount == 0:
            continue

        source = tx.get("Source", tx.get("source", ""))
        if amount > 0 and source.lower() == "bank":
            continue

        if date_str:
            key = (date_str, category)
            daily_data[key] += expense_amount

    result = []
    for (date, category), total in sorted(daily_data.items()):
        result.append({
            "Date": date,
            "Category": category,
            "Daily_Total": round(total, 2),
        })

    return result


def _parse_amount(amount_value) -> float:
    """Parse an amount value that may be string with $ prefix."""
    if isinstance(amount_value, (int, float)):
        return float(amount_value)

    if isinstance(amount_value, str):
        cleaned = amount_value.replace("$", "").replace(",", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return 0.0

    return 0.0


# =============================================================================
# Sheet Writing
# =============================================================================

def _write_monthly_summary(data: list[dict], full_replace: bool = True) -> int:
    """Write monthly summary data to sheet or memory store."""
    if not data:
        return 0

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        return _write_monthly_to_sheets(data, full_replace)

    # Development: in-memory store
    return _write_monthly_to_memory(data, full_replace)


def _write_monthly_to_memory(data: list[dict], full_replace: bool) -> int:
    """Write monthly data to in-memory store."""
    global _monthly_summary_store

    if full_replace:
        _monthly_summary_store = list(data)
    else:
        # Merge: replace rows with matching (Month, Category)
        existing_keys = {}
        for i, row in enumerate(_monthly_summary_store):
            key = (row["Month"], row["Category"])
            existing_keys[key] = i

        for row in data:
            key = (row["Month"], row["Category"])
            if key in existing_keys:
                _monthly_summary_store[existing_keys[key]] = row
            else:
                _monthly_summary_store.append(row)

    return len(data)


def _write_monthly_to_sheets(data: list[dict], full_replace: bool) -> int:
    """Write monthly summary data to _Monthly_Summary sheet."""
    from ....sheets_sync import _get_sheets_service, _SPREADSHEET_ID as SHEET_ID

    try:
        service = _get_sheets_service()
        if not service:
            return 0

        if full_replace:
            # Clear data rows (keep header)
            service.spreadsheets().values().clear(
                spreadsheetId=SHEET_ID,
                range=f"{MONTHLY_SUMMARY_SHEET}!A2:G"
            ).execute()

            # Write all rows
            rows = [
                [
                    d["Month"], d["Category"], d["Total_Spent"],
                    d["Transaction_Count"], d["Avg_Transaction"],
                    d["Budget"], d["Budget_Remaining"],
                ]
                for d in data
            ]

            if rows:
                service.spreadsheets().values().update(
                    spreadsheetId=SHEET_ID,
                    range=f"{MONTHLY_SUMMARY_SHEET}!A2:G{len(rows) + 1}",
                    valueInputOption="RAW",
                    body={"values": rows}
                ).execute()
        else:
            # Incremental: read existing, merge, write back
            result = service.spreadsheets().values().get(
                spreadsheetId=SHEET_ID,
                range=f"{MONTHLY_SUMMARY_SHEET}!A2:G"
            ).execute()

            existing_rows = result.get("values", [])
            existing_map = {}
            for i, row in enumerate(existing_rows):
                if len(row) >= 2:
                    key = (row[0], row[1])  # (Month, Category)
                    existing_map[key] = i

            # Build updated data
            for d in data:
                key = (d["Month"], d["Category"])
                row_values = [
                    d["Month"], d["Category"], d["Total_Spent"],
                    d["Transaction_Count"], d["Avg_Transaction"],
                    d["Budget"], d["Budget_Remaining"],
                ]

                if key in existing_map:
                    idx = existing_map[key]
                    existing_rows[idx] = row_values
                else:
                    existing_rows.append(row_values)

            # Clear and rewrite
            service.spreadsheets().values().clear(
                spreadsheetId=SHEET_ID,
                range=f"{MONTHLY_SUMMARY_SHEET}!A2:G"
            ).execute()

            if existing_rows:
                service.spreadsheets().values().update(
                    spreadsheetId=SHEET_ID,
                    range=f"{MONTHLY_SUMMARY_SHEET}!A2:G{len(existing_rows) + 1}",
                    valueInputOption="RAW",
                    body={"values": existing_rows}
                ).execute()

        return len(data)

    except Exception as e:
        print(f"[Dashboard] Error writing monthly summary: {e}")
        return 0


def _write_daily_spending(data: list[dict], full_replace: bool = True) -> int:
    """Write daily spending data to sheet or memory store."""
    if not data:
        return 0

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        return _write_daily_to_sheets(data, full_replace)

    return _write_daily_to_memory(data, full_replace)


def _write_daily_to_memory(data: list[dict], full_replace: bool) -> int:
    """Write daily data to in-memory store."""
    global _daily_spending_store

    if full_replace:
        _daily_spending_store = list(data)
    else:
        # Merge: replace rows with matching (Date, Category)
        existing_keys = {}
        for i, row in enumerate(_daily_spending_store):
            key = (row["Date"], row["Category"])
            existing_keys[key] = i

        for row in data:
            key = (row["Date"], row["Category"])
            if key in existing_keys:
                _daily_spending_store[existing_keys[key]] = row
            else:
                _daily_spending_store.append(row)

    return len(data)


def _write_daily_to_sheets(data: list[dict], full_replace: bool) -> int:
    """Write daily spending data to _Daily_Spending sheet."""
    from ....sheets_sync import _get_sheets_service, _SPREADSHEET_ID as SHEET_ID

    try:
        service = _get_sheets_service()
        if not service:
            return 0

        if full_replace:
            service.spreadsheets().values().clear(
                spreadsheetId=SHEET_ID,
                range=f"{DAILY_SPENDING_SHEET}!A2:C"
            ).execute()

            rows = [[d["Date"], d["Category"], d["Daily_Total"]] for d in data]

            if rows:
                service.spreadsheets().values().update(
                    spreadsheetId=SHEET_ID,
                    range=f"{DAILY_SPENDING_SHEET}!A2:C{len(rows) + 1}",
                    valueInputOption="RAW",
                    body={"values": rows}
                ).execute()
        else:
            # Incremental
            result = service.spreadsheets().values().get(
                spreadsheetId=SHEET_ID,
                range=f"{DAILY_SPENDING_SHEET}!A2:C"
            ).execute()

            existing_rows = result.get("values", [])
            existing_map = {}
            for i, row in enumerate(existing_rows):
                if len(row) >= 2:
                    key = (row[0], row[1])
                    existing_map[key] = i

            for d in data:
                key = (d["Date"], d["Category"])
                row_values = [d["Date"], d["Category"], d["Daily_Total"]]

                if key in existing_map:
                    idx = existing_map[key]
                    existing_rows[idx] = row_values
                else:
                    existing_rows.append(row_values)

            service.spreadsheets().values().clear(
                spreadsheetId=SHEET_ID,
                range=f"{DAILY_SPENDING_SHEET}!A2:C"
            ).execute()

            if existing_rows:
                service.spreadsheets().values().update(
                    spreadsheetId=SHEET_ID,
                    range=f"{DAILY_SPENDING_SHEET}!A2:C{len(existing_rows) + 1}",
                    valueInputOption="RAW",
                    body={"values": existing_rows}
                ).execute()

        return len(data)

    except Exception as e:
        print(f"[Dashboard] Error writing daily spending: {e}")
        return 0


# =============================================================================
# Sheet Setup
# =============================================================================

def ensure_dashboard_sheets() -> bool:
    """
    Create _Monthly_Summary and _Daily_Spending sheets if they don't exist.

    Idempotent — safe to call multiple times.

    Returns:
        True if sheets exist or were created
    """
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        return True

    from ....sheets_sync import _get_sheets_service, _SPREADSHEET_ID as SHEET_ID

    try:
        service = _get_sheets_service()
        if not service:
            return False

        spreadsheet = service.spreadsheets().get(
            spreadsheetId=SHEET_ID
        ).execute()

        existing = {
            sheet["properties"]["title"]
            for sheet in spreadsheet.get("sheets", [])
        }

        requests = []

        if MONTHLY_SUMMARY_SHEET not in existing:
            requests.append({
                "addSheet": {
                    "properties": {"title": MONTHLY_SUMMARY_SHEET}
                }
            })

        if DAILY_SPENDING_SHEET not in existing:
            requests.append({
                "addSheet": {
                    "properties": {"title": DAILY_SPENDING_SHEET}
                }
            })

        if requests:
            service.spreadsheets().batchUpdate(
                spreadsheetId=SHEET_ID,
                body={"requests": requests}
            ).execute()

        # Add headers if needed
        _ensure_dashboard_headers(service, SHEET_ID, existing)

        return True

    except Exception as e:
        print(f"[Dashboard] Error creating sheets: {e}")
        return False


def _ensure_dashboard_headers(service, sheet_id: str, existing_sheets: set) -> None:
    """Add headers to dashboard sheets if missing."""
    try:
        # Monthly Summary headers
        result = service.spreadsheets().values().get(
            spreadsheetId=sheet_id,
            range=f"{MONTHLY_SUMMARY_SHEET}!A1:G1"
        ).execute()

        if not result.get("values"):
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=f"{MONTHLY_SUMMARY_SHEET}!A1:G1",
                valueInputOption="RAW",
                body={"values": [[
                    "Month", "Category", "Total_Spent", "Transaction_Count",
                    "Avg_Transaction", "Budget", "Budget_Remaining"
                ]]}
            ).execute()

        # Daily Spending headers
        result = service.spreadsheets().values().get(
            spreadsheetId=sheet_id,
            range=f"{DAILY_SPENDING_SHEET}!A1:C1"
        ).execute()

        if not result.get("values"):
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=f"{DAILY_SPENDING_SHEET}!A1:C1",
                valueInputOption="RAW",
                body={"values": [["Date", "Category", "Daily_Total"]]}
            ).execute()

    except Exception as e:
        print(f"[Dashboard] Error adding headers: {e}")


# =============================================================================
# Test Utilities
# =============================================================================

def get_monthly_summary_store() -> list[dict]:
    """Get the in-memory monthly summary store (for testing)."""
    return _monthly_summary_store


def get_daily_spending_store() -> list[dict]:
    """Get the in-memory daily spending store (for testing)."""
    return _daily_spending_store


def clear_monthly_summary_store() -> None:
    """Clear the in-memory monthly summary store (for testing)."""
    global _monthly_summary_store
    _monthly_summary_store = []


def clear_daily_spending_store() -> None:
    """Clear the in-memory daily spending store (for testing)."""
    global _daily_spending_store
    _daily_spending_store = []
