"""
Tests for Spending Digest

Covers: digest computation, formatting, anomaly detection, budget status.
"""

import pytest
from unittest.mock import patch
from src.spending_digest import (
    generate_spending_digest,
    generate_dashboard_summary,
    format_digest_telegram,
    format_dashboard_telegram,
    _compute_period_analytics,
    _detect_anomalies,
    _compute_budget_status,
    _parse_amount,
    _budget_emoji,
    _progress_bar,
    _truncate_message,
    _TELEGRAM_MAX_LENGTH,
)


# =============================================================================
# _parse_amount
# =============================================================================

class TestParseAmount:
    def test_float_passthrough(self):
        assert _parse_amount(42.50) == 42.50

    def test_int_passthrough(self):
        assert _parse_amount(100) == 100.0

    def test_string_with_dollar(self):
        assert _parse_amount("$42.50") == 42.50

    def test_string_with_comma(self):
        assert _parse_amount("$1,234.56") == 1234.56

    def test_negative_string(self):
        assert _parse_amount("-$42.50") == -42.50

    def test_empty_string(self):
        assert _parse_amount("") == 0.0

    def test_invalid_string(self):
        assert _parse_amount("abc") == 0.0

    def test_none(self):
        assert _parse_amount(None) == 0.0


# =============================================================================
# _compute_period_analytics
# =============================================================================

class TestComputePeriodAnalytics:
    def test_empty_transactions(self):
        result = _compute_period_analytics([])
        assert result["total_spent"] == 0.0
        assert result["transaction_count"] == 0
        assert result["by_category"] == {}
        assert result["top_merchants"] == []
        assert result["largest_transaction"] is None

    def test_basic_expenses(self):
        txs = [
            {"Amount": "-$50.00", "Category": "Food & Dining", "Description": "Uber Eats", "Date": "2026-02-01", "Source": "CC"},
            {"Amount": "-$30.00", "Category": "Groceries", "Description": "Loblaws", "Date": "2026-02-02", "Source": "CC"},
        ]
        result = _compute_period_analytics(txs)
        assert result["total_spent"] == 80.0
        assert result["transaction_count"] == 2
        assert result["by_category"]["Food & Dining"] == 50.0
        assert result["by_category"]["Groceries"] == 30.0

    def test_skips_transfers(self):
        txs = [
            {"Amount": "-$50.00", "Category": "Food & Dining", "Description": "Uber Eats", "Date": "2026-02-01", "Source": "CC"},
            {"Amount": "-$500.00", "Category": "Transfer", "Description": "Credit Card Payment", "Date": "2026-02-01", "Source": "Bank"},
        ]
        result = _compute_period_analytics(txs)
        assert result["total_spent"] == 50.0
        assert result["transaction_count"] == 1

    def test_skips_income(self):
        txs = [
            {"Amount": "$3000.00", "Category": "Income", "Description": "Payroll", "Date": "2026-02-01", "Source": "Bank"},
            {"Amount": "-$50.00", "Category": "Food & Dining", "Description": "Uber Eats", "Date": "2026-02-01", "Source": "CC"},
        ]
        result = _compute_period_analytics(txs)
        assert result["total_spent"] == 50.0

    def test_skips_bank_deposits(self):
        txs = [
            {"Amount": "$100.00", "Category": "Other", "Description": "Refund", "Date": "2026-02-01", "Source": "Bank"},
            {"Amount": "-$50.00", "Category": "Food & Dining", "Description": "Uber Eats", "Date": "2026-02-01", "Source": "CC"},
        ]
        result = _compute_period_analytics(txs)
        assert result["total_spent"] == 50.0

    def test_top_merchants_sorted(self):
        txs = [
            {"Amount": "-$50.00", "Category": "Food", "Description": "Uber Eats", "Date": "2026-02-01", "Source": "CC"},
            {"Amount": "-$100.00", "Category": "Food", "Description": "Uber Eats", "Date": "2026-02-02", "Source": "CC"},
            {"Amount": "-$30.00", "Category": "Groceries", "Description": "Loblaws", "Date": "2026-02-03", "Source": "CC"},
        ]
        result = _compute_period_analytics(txs)
        assert result["top_merchants"][0][0] == "Uber Eats"
        assert result["top_merchants"][0][1] == 150.0

    def test_largest_transaction(self):
        txs = [
            {"Amount": "-$50.00", "Category": "Food", "Description": "Uber Eats", "Date": "2026-02-01", "Source": "CC"},
            {"Amount": "-$200.00", "Category": "Shopping", "Description": "Amazon", "Date": "2026-02-02", "Source": "CC"},
        ]
        result = _compute_period_analytics(txs)
        assert result["largest_transaction"]["description"] == "Amazon"
        assert result["largest_transaction"]["amount"] == 200.0


# =============================================================================
# _detect_anomalies
# =============================================================================

class TestDetectAnomalies:
    def test_no_anomalies(self):
        current = {"Food & Dining": 100.0}
        previous = {"Food & Dining": 90.0}
        assert _detect_anomalies(current, previous) == []

    def test_detects_2x_anomaly(self):
        current = {"Food & Dining": 200.0}
        previous = {"Food & Dining": 80.0}
        anomalies = _detect_anomalies(current, previous)
        assert len(anomalies) == 1
        assert anomalies[0]["category"] == "Food & Dining"
        assert anomalies[0]["ratio"] == 2.5

    def test_ignores_small_amounts(self):
        current = {"Fees": 10.0}  # Under $20 threshold
        previous = {"Fees": 3.0}
        assert _detect_anomalies(current, previous) == []

    def test_ignores_no_previous(self):
        current = {"Food & Dining": 100.0}
        previous = {}
        assert _detect_anomalies(current, previous) == []

    def test_sorted_by_ratio(self):
        current = {"Food": 100.0, "Shopping": 300.0}
        previous = {"Food": 40.0, "Shopping": 50.0}
        anomalies = _detect_anomalies(current, previous)
        assert len(anomalies) == 2
        assert anomalies[0]["category"] == "Shopping"  # 6x > 2.5x


# =============================================================================
# _compute_budget_status
# =============================================================================

class TestComputeBudgetStatus:
    def test_empty_budgets(self):
        result = _compute_budget_status({"Food": 100.0}, [], "month")
        assert result == []

    def test_monthly_budget(self):
        by_cat = {"Food & Dining": 300.0}
        budgets = [{"Category": "Food & Dining", "Monthly_Budget": "500", "Alert_Threshold": "80"}]
        result = _compute_budget_status(by_cat, budgets, "month")
        assert len(result) == 1
        assert result[0]["spent"] == 300.0
        assert result[0]["budget"] == 500.0
        assert result[0]["pct"] == 60.0

    def test_weekly_prorated(self):
        by_cat = {"Food & Dining": 100.0}
        budgets = [{"Category": "Food & Dining", "Monthly_Budget": "500", "Alert_Threshold": "80"}]
        result = _compute_budget_status(by_cat, budgets, "week")
        assert len(result) == 1
        # Weekly budget = 500 / 4.33 ≈ 115.47
        assert result[0]["budget"] == pytest.approx(115.47, abs=0.1)

    def test_zero_budget_skipped(self):
        by_cat = {"Food": 100.0}
        budgets = [{"Category": "Food", "Monthly_Budget": "0"}]
        result = _compute_budget_status(by_cat, budgets, "month")
        assert result == []

    def test_no_spending_for_budget(self):
        by_cat = {}
        budgets = [{"Category": "Food", "Monthly_Budget": "500"}]
        result = _compute_budget_status(by_cat, budgets, "month")
        assert len(result) == 1
        assert result[0]["pct"] == 0.0


# =============================================================================
# _budget_emoji
# =============================================================================

class TestBudgetEmoji:
    def test_over_100(self):
        assert _budget_emoji(110) == "🔴"

    def test_90_to_99(self):
        assert _budget_emoji(95) == "🟠"

    def test_80_to_89(self):
        assert _budget_emoji(85) == "🟡"

    def test_under_80(self):
        assert _budget_emoji(50) == "🟢"


# =============================================================================
# format_digest_telegram
# =============================================================================

class TestFormatDigestTelegram:
    def test_basic_format(self):
        digest = {
            "period": "week",
            "period_label": "Feb 3 - Feb 9, 2026",
            "total_spent": 500.0,
            "transaction_count": 15,
            "by_category": {"Food & Dining": 200.0, "Groceries": 150.0, "Shopping": 150.0},
            "top_merchants": [("Uber Eats", 120.0), ("Loblaws", 100.0)],
            "budget_status": [],
            "previous_total": 400.0,
            "pct_change": 25.0,
            "largest_transaction": {
                "date": "2026-02-05",
                "description": "Amazon",
                "amount": 112.0,
                "category": "Shopping",
            },
            "anomalies": [],
        }
        result = format_digest_telegram(digest)

        assert "Weekly Spending Digest" in result
        assert "Feb 3 - Feb 9, 2026" in result
        assert "$500.00" in result
        assert "15 transactions" in result
        assert "+25.0%" in result
        assert "Food & Dining" in result
        assert "Uber Eats" in result
        assert "Amazon" in result

    def test_under_telegram_limit(self):
        digest = {
            "period": "week",
            "period_label": "Test",
            "total_spent": 100.0,
            "transaction_count": 5,
            "by_category": {"Food": 100.0},
            "top_merchants": [("Store", 100.0)],
            "budget_status": [],
            "previous_total": 0,
            "pct_change": 0,
            "largest_transaction": None,
            "anomalies": [],
        }
        result = format_digest_telegram(digest)
        assert len(result) <= _TELEGRAM_MAX_LENGTH

    def test_month_format(self):
        digest = {
            "period": "month",
            "period_label": "February 2026",
            "total_spent": 2000.0,
            "transaction_count": 50,
            "by_category": {"Food": 1000.0},
            "top_merchants": [],
            "budget_status": [],
            "previous_total": 1800.0,
            "pct_change": 11.1,
            "largest_transaction": None,
            "anomalies": [],
        }
        result = format_digest_telegram(digest)
        assert "Monthly Spending Digest" in result
        assert "February 2026" in result


# =============================================================================
# _truncate_message
# =============================================================================

class TestTruncateMessage:
    def test_short_message_unchanged(self):
        msg = "Hello world"
        assert _truncate_message(msg) == msg

    def test_long_message_truncated(self):
        # Build a message that exceeds the limit
        msg = "A" * (_TELEGRAM_MAX_LENGTH + 100)
        result = _truncate_message(msg)
        assert len(result) <= _TELEGRAM_MAX_LENGTH


# =============================================================================
# generate_spending_digest (integration, dev mode)
# =============================================================================

class TestGenerateSpendingDigest:
    def test_empty_transactions(self):
        """Should not crash with no data."""
        with patch("src.sheets_sync.get_transactions", return_value=[]), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            digest = generate_spending_digest(period="week")
            assert digest["total_spent"] == 0
            assert digest["transaction_count"] == 0

    def test_with_mock_data(self):
        mock_txs = [
            {"Date": "2026-02-10", "Description": "Uber Eats", "Amount": "-$50.00", "Category": "Food & Dining", "Source": "CC"},
            {"Date": "2026-02-11", "Description": "Loblaws", "Amount": "-$80.00", "Category": "Groceries", "Source": "CC"},
        ]
        with patch("src.sheets_sync.get_transactions", return_value=mock_txs), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            digest = generate_spending_digest(period="week")
            assert digest["total_spent"] == 130.0
            assert digest["transaction_count"] == 2
            assert "Food & Dining" in digest["by_category"]


# =============================================================================
# _progress_bar
# =============================================================================

class TestProgressBar:
    def test_zero(self):
        result = _progress_bar(0)
        assert result == "[          ]"

    def test_fifty(self):
        result = _progress_bar(50)
        assert result == "[=====     ]"

    def test_hundred(self):
        result = _progress_bar(100)
        assert result == "[==========]"

    def test_over_budget(self):
        result = _progress_bar(120)
        assert "OVER" in result
        assert "[==========]" in result


# =============================================================================
# generate_dashboard_summary (integration, dev mode)
# =============================================================================

class TestGenerateDashboardSummary:
    def test_empty_data(self):
        with patch("src.sheets_sync.get_transactions", return_value=[]), \
             patch("src.sheets_sync.get_budgets", return_value=[]):
            summary = generate_dashboard_summary()
            assert summary["total_spent"] == 0
            assert summary["income_total"] == 0
            assert summary["net_cashflow"] == 0
            assert summary["daily_average"] == 0
            assert summary["projected_total"] == 0

    def test_with_mock_data(self):
        mock_txs = [
            {"Date": "2026-02-01", "Description": "Uber Eats", "Amount": "-$50.00", "Category": "Food & Dining", "Source": "CC"},
            {"Date": "2026-02-05", "Description": "Loblaws", "Amount": "-$100.00", "Category": "Groceries", "Source": "CC"},
            {"Date": "2026-02-10", "Description": "Amazon", "Amount": "-$200.00", "Category": "Shopping", "Source": "CC"},
        ]
        mock_budgets = [
            {"Category": "Food & Dining", "Monthly_Budget": "500", "Alert_Threshold": "80"},
            {"Category": "Groceries", "Monthly_Budget": "400", "Alert_Threshold": "80"},
        ]
        with patch("src.sheets_sync.get_transactions", return_value=mock_txs), \
             patch("src.sheets_sync.get_budgets", return_value=mock_budgets):
            summary = generate_dashboard_summary()
            assert summary["total_spent"] == 350.0
            assert summary["income_total"] == 0.0
            assert summary["net_cashflow"] == -350.0
            assert summary["transaction_count"] == 3
            assert "February" in summary["month_label"] or "2026" in summary["month_label"]
            assert len(summary["budget_status"]) == 2
            assert summary["daily_average"] > 0
            assert summary["projected_total"] > summary["total_spent"]

    def test_multi_month_window(self):
        from datetime import datetime, timezone, timedelta

        est = timezone(timedelta(hours=-5))
        now = datetime.now(est)

        month_keys = []
        current_index = now.year * 12 + (now.month - 1)
        for offset in range(3):
            idx = current_index - offset
            year = idx // 12
            month = (idx % 12) + 1
            month_keys.append(f"{year}-{month:02d}")

        current_txs = [
            {"Date": f"{month_keys[0]}-10", "Description": "Store A", "Amount": "-$100.00", "Category": "Food & Dining", "Source": "CC"},
            {"Date": f"{month_keys[1]}-12", "Description": "Store B", "Amount": "-$200.00", "Category": "Food & Dining", "Source": "CC"},
            {"Date": f"{month_keys[2]}-15", "Description": "Store C", "Amount": "-$300.00", "Category": "Groceries", "Source": "CC"},
        ]
        previous_txs = [
            {"Date": "2025-01-10", "Description": "Older", "Amount": "-$300.00", "Category": "Food & Dining", "Source": "CC"},
        ]
        mock_budgets = [
            {"Category": "Food & Dining", "Monthly_Budget": "500", "Alert_Threshold": "80"},
            {"Category": "Groceries", "Monthly_Budget": "400", "Alert_Threshold": "80"},
        ]

        with patch("src.sheets_sync.get_transactions", side_effect=[current_txs, previous_txs]), \
             patch("src.sheets_sync.get_budgets", return_value=mock_budgets):
            summary = generate_dashboard_summary(months_included=3)

        assert summary["months_included"] == 3
        assert summary["total_spent"] == 600.0
        assert summary["income_total"] == 0.0
        assert summary["net_cashflow"] == -600.0
        assert len(summary["monthly_breakdown"]) == 3
        assert "Previous 3 Months" in summary["comparison_label"]
        food_budget = next(b for b in summary["budget_status"] if b["category"] == "Food & Dining")
        assert food_budget["budget"] == 1500.0


# =============================================================================
# format_dashboard_telegram
# =============================================================================

class TestFormatDashboardTelegram:
    def test_basic_format(self):
        summary = {
            "month_label": "February 2026",
            "days_elapsed": 14,
            "days_in_month": 28,
            "income_total": 3000.0,
            "expense_total": 1500.0,
            "net_cashflow": 1500.0,
            "savings_rate": 50.0,
            "total_spent": 1500.0,
            "daily_average": 107.14,
            "projected_total": 3000.0,
            "by_category": {
                "Food & Dining": 450.0,
                "Groceries": 320.0,
                "Shopping": 280.0,
            },
            "budget_status": [
                {"category": "Food & Dining", "spent": 450.0, "budget": 500.0, "monthly_budget": 500.0, "pct": 90.0},
                {"category": "Groceries", "spent": 320.0, "budget": 400.0, "monthly_budget": 400.0, "pct": 80.0},
            ],
            "vs_last_month": 15.2,
            "top_merchants": [("Uber Eats", 200.0), ("Loblaws", 180.0)],
            "transaction_count": 42,
        }
        result = format_dashboard_telegram(summary)

        assert "Financial Dashboard" in result
        assert "February 2026" in result
        assert "Day 14 of 28" in result
        assert "Income: $3,000.00" in result
        assert "Expenses: $1,500.00" in result
        assert "Net Cashflow: $1,500.00" in result
        assert "Projected" in result
        assert "+15.2%" in result
        assert "Budget Status" in result
        assert "Food & Dining" in result
        assert "Uber Eats" in result
        # Progress bars
        assert "[" in result and "]" in result
        assert len(result) <= _TELEGRAM_MAX_LENGTH

    def test_empty_dashboard(self):
        summary = {
            "month_label": "February 2026",
            "days_elapsed": 1,
            "days_in_month": 28,
            "income_total": 0,
            "expense_total": 0,
            "net_cashflow": 0,
            "savings_rate": 0,
            "total_spent": 0,
            "daily_average": 0,
            "projected_total": 0,
            "by_category": {},
            "budget_status": [],
            "vs_last_month": 0,
            "top_merchants": [],
            "transaction_count": 0,
        }
        result = format_dashboard_telegram(summary)
        assert "Financial Dashboard" in result
        assert "$0.00" in result

    def test_multi_month_format(self):
        summary = {
            "month_label": "Dec 2025 - Feb 2026",
            "months_included": 3,
            "days_elapsed": 76,
            "days_in_month": 76,
            "income_total": 7000.0,
            "expense_total": 4500.0,
            "net_cashflow": 2500.0,
            "savings_rate": 35.7,
            "total_spent": 4500.0,
            "daily_average": 59.21,
            "projected_total": 0.0,
            "by_category": {
                "Food & Dining": 1500.0,
                "Groceries": 1200.0,
                "Shopping": 900.0,
            },
            "budget_status": [
                {"category": "Food & Dining", "spent": 1500.0, "budget": 1500.0, "monthly_budget": 500.0, "pct": 100.0},
            ],
            "vs_last_month": 12.3,
            "comparison_label": "vs Previous 3 Months",
            "monthly_breakdown": [
                {"month": "Dec 2025", "income_total": 1800.0, "expense_total": 1200.0, "net_cashflow": 600.0, "transaction_count": 10},
                {"month": "Jan 2026", "income_total": 2300.0, "expense_total": 1500.0, "net_cashflow": 800.0, "transaction_count": 12},
                {"month": "Feb 2026", "income_total": 2900.0, "expense_total": 1800.0, "net_cashflow": 1100.0, "transaction_count": 15},
            ],
            "top_merchants": [("Uber Eats", 500.0), ("Loblaws", 450.0)],
            "transaction_count": 37,
        }

        result = format_dashboard_telegram(summary)
        assert "Financial Dashboard (Last 3 Months)" in result
        assert "Monthly Totals" in result
        assert "Income: $7,000.00" in result
        assert "Expenses: $4,500.00" in result
        assert "vs Previous 3 Months" in result
        assert "Food & Dining" in result
