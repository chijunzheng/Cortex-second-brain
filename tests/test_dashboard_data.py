"""
Tests for Dashboard Data Aggregation

Covers: monthly aggregation, daily aggregation, incremental updates, rebuilds.
"""

import pytest
from unittest.mock import patch
from src.dashboard_data import (
    rebuild_dashboard_data,
    update_dashboard_incremental,
    _aggregate_monthly,
    _aggregate_daily,
    _parse_amount,
    get_monthly_summary_store,
    get_daily_spending_store,
    clear_monthly_summary_store,
    clear_daily_spending_store,
)


@pytest.fixture(autouse=True)
def _clean_stores():
    """Clear dashboard stores before and after each test."""
    clear_monthly_summary_store()
    clear_daily_spending_store()
    yield
    clear_monthly_summary_store()
    clear_daily_spending_store()


# =============================================================================
# _parse_amount
# =============================================================================

class TestParseAmount:
    def test_float(self):
        assert _parse_amount(42.5) == 42.5

    def test_dollar_string(self):
        assert _parse_amount("$42.50") == 42.50

    def test_negative(self):
        assert _parse_amount("-$100.00") == -100.0

    def test_invalid(self):
        assert _parse_amount("abc") == 0.0


# =============================================================================
# _aggregate_monthly
# =============================================================================

class TestAggregateMonthly:
    def test_empty(self):
        result = _aggregate_monthly([], [])
        assert result == []

    def test_basic_aggregation(self):
        txs = [
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food & Dining", "Description": "Uber", "Source": "CC"},
            {"Date": "2026-02-15", "Amount": "-$30.00", "Category": "Food & Dining", "Description": "Doordash", "Source": "CC"},
            {"Date": "2026-02-10", "Amount": "-$100.00", "Category": "Groceries", "Description": "Costco", "Source": "CC"},
        ]
        result = _aggregate_monthly(txs, [])

        # Should have 2 rows: (2026-02, Food & Dining) and (2026-02, Groceries)
        assert len(result) == 2

        food_row = next(r for r in result if r["Category"] == "Food & Dining")
        assert food_row["Month"] == "2026-02"
        assert food_row["Total_Spent"] == 80.0
        assert food_row["Transaction_Count"] == 2
        assert food_row["Avg_Transaction"] == 40.0

    def test_skips_transfers(self):
        txs = [
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food & Dining", "Source": "CC"},
            {"Date": "2026-02-01", "Amount": "-$500.00", "Category": "Transfer", "Source": "Bank"},
        ]
        result = _aggregate_monthly(txs, [])
        assert len(result) == 1
        assert result[0]["Category"] == "Food & Dining"

    def test_skips_income(self):
        txs = [
            {"Date": "2026-02-01", "Amount": "$3000.00", "Category": "Income", "Source": "Bank"},
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food & Dining", "Source": "CC"},
        ]
        result = _aggregate_monthly(txs, [])
        assert len(result) == 1

    def test_includes_budget_info(self):
        txs = [
            {"Date": "2026-02-01", "Amount": "-$300.00", "Category": "Food & Dining", "Source": "CC"},
        ]
        budgets = [{"Category": "Food & Dining", "Monthly_Budget": "500"}]
        result = _aggregate_monthly(txs, budgets)

        assert result[0]["Budget"] == 500.0
        assert result[0]["Budget_Remaining"] == 200.0

    def test_multi_month(self):
        txs = [
            {"Date": "2026-01-15", "Amount": "-$50.00", "Category": "Food", "Source": "CC"},
            {"Date": "2026-02-15", "Amount": "-$60.00", "Category": "Food", "Source": "CC"},
        ]
        result = _aggregate_monthly(txs, [])
        assert len(result) == 2
        months = [r["Month"] for r in result]
        assert "2026-01" in months
        assert "2026-02" in months


# =============================================================================
# _aggregate_daily
# =============================================================================

class TestAggregateDaily:
    def test_empty(self):
        assert _aggregate_daily([]) == []

    def test_basic_daily(self):
        txs = [
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food", "Source": "CC"},
            {"Date": "2026-02-01", "Amount": "-$30.00", "Category": "Food", "Source": "CC"},
            {"Date": "2026-02-02", "Amount": "-$100.00", "Category": "Groceries", "Source": "CC"},
        ]
        result = _aggregate_daily(txs)

        assert len(result) == 2  # (2026-02-01, Food) and (2026-02-02, Groceries)

        day1 = next(r for r in result if r["Date"] == "2026-02-01")
        assert day1["Daily_Total"] == 80.0

    def test_skips_transfers(self):
        txs = [
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food", "Source": "CC"},
            {"Date": "2026-02-01", "Amount": "-$500.00", "Category": "Transfer", "Source": "Bank"},
        ]
        result = _aggregate_daily(txs)
        assert len(result) == 1

    def test_sorted_output(self):
        txs = [
            {"Date": "2026-02-05", "Amount": "-$30.00", "Category": "Food", "Source": "CC"},
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food", "Source": "CC"},
        ]
        result = _aggregate_daily(txs)
        assert result[0]["Date"] == "2026-02-01"
        assert result[1]["Date"] == "2026-02-05"


# =============================================================================
# rebuild_dashboard_data (dev mode)
# =============================================================================

class TestRebuildDashboardData:
    def test_rebuild_with_mock_data(self):
        mock_txs = [
            {"Date": "2026-02-01", "Amount": "-$50.00", "Category": "Food", "Description": "Uber", "Source": "CC"},
            {"Date": "2026-02-02", "Amount": "-$100.00", "Category": "Groceries", "Description": "Costco", "Source": "CC"},
        ]
        with patch("src.sheets_sync.get_transactions", return_value=mock_txs), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            result = rebuild_dashboard_data()

        assert result["total_transactions"] == 2
        assert result["months_written"] == 2  # 2 category rows for 1 month
        assert result["daily_rows_written"] == 2

        monthly = get_monthly_summary_store()
        assert len(monthly) == 2

        daily = get_daily_spending_store()
        assert len(daily) == 2

    def test_rebuild_empty(self):
        with patch("src.sheets_sync.get_transactions", return_value=[]), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            result = rebuild_dashboard_data()

        assert result["total_transactions"] == 0
        assert result["months_written"] == 0


# =============================================================================
# update_dashboard_incremental (dev mode)
# =============================================================================

class TestUpdateDashboardIncremental:
    def test_empty_transactions(self):
        result = update_dashboard_incremental([])
        assert result["months_updated"] == 0
        assert result["daily_rows_updated"] == 0

    def test_incremental_update(self):
        new_txs = [
            {"date": "2026-02-10", "amount": -50.0, "category": "Food", "description": "Uber", "source": "CC"},
            {"date": "2026-02-11", "amount": -30.0, "category": "Groceries", "description": "Costco", "source": "CC"},
        ]

        # Mock get_transactions to return the same transactions (simulating they were just added)
        mock_all_txs = [
            {"Date": "2026-02-10", "Amount": "-$50.00", "Category": "Food", "Description": "Uber", "Source": "CC"},
            {"Date": "2026-02-11", "Amount": "-$30.00", "Category": "Groceries", "Description": "Costco", "Source": "CC"},
        ]

        with patch("src.sheets_sync.get_transactions", return_value=mock_all_txs), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            result = update_dashboard_incremental(new_txs)

        assert result["months_updated"] == 2  # 2 category rows
        assert result["daily_rows_updated"] == 2

    def test_incremental_merges_with_existing(self):
        """Incremental updates should merge, not duplicate."""
        # First: seed existing data
        from src.dashboard_data import _monthly_summary_store, _daily_spending_store
        _monthly_summary_store.append({
            "Month": "2026-02",
            "Category": "Food",
            "Total_Spent": 100.0,
            "Transaction_Count": 3,
            "Avg_Transaction": 33.33,
            "Budget": 0,
            "Budget_Remaining": 0,
        })

        new_txs = [
            {"date": "2026-02-15", "amount": -50.0, "category": "Food", "source": "CC"},
        ]

        mock_all_txs = [
            {"Date": "2026-02-01", "Amount": "-$100.00", "Category": "Food", "Source": "CC"},
            {"Date": "2026-02-15", "Amount": "-$50.00", "Category": "Food", "Source": "CC"},
        ]

        with patch("src.sheets_sync.get_transactions", return_value=mock_all_txs), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            update_dashboard_incremental(new_txs)

        monthly = get_monthly_summary_store()
        # Should have merged, not duplicated
        food_rows = [r for r in monthly if r["Category"] == "Food" and r["Month"] == "2026-02"]
        assert len(food_rows) == 1
        assert food_rows[0]["Total_Spent"] == 150.0  # Updated total
