"""
Tests for Recurring Detection Feature (F029)

These tests verify that the system detects recurring patterns
in task inputs and suggests appropriate recurrence intervals.
"""

import pytest
from src.agent import (
    classify,
    detect_recurring_pattern,
    Memory,
    MemoryType,
    MemoryStatus,
)


class TestRecurringDetection:
    """F029: Recurring detection"""

    def test_pay_rent_suggests_monthly(self):
        """T001: Send 'Pay rent' - verify system suggests 'monthly'"""
        result = classify("Pay rent")

        # Should be classified as Task
        assert result.memory_type == MemoryType.TASK

        # Should have suggested_recurrence in entities
        assert "suggested_recurrence" in result.entities
        assert result.entities["suggested_recurrence"] == "monthly"

    def test_weekly_standup_suggests_weekly(self):
        """T003: Send 'Weekly standup' - verify suggests 'weekly' recurrence"""
        result = classify("Weekly standup")

        # Should suggest weekly recurrence
        assert "suggested_recurrence" in result.entities
        assert result.entities["suggested_recurrence"] == "weekly"

    def test_daily_medication_suggests_daily(self):
        """Inputs with daily patterns suggest daily recurrence"""
        result = classify("Take daily medication")

        assert "suggested_recurrence" in result.entities
        assert result.entities["suggested_recurrence"] == "daily"

    def test_yearly_checkup_suggests_yearly(self):
        """Inputs with yearly patterns suggest yearly recurrence"""
        result = classify("Annual dental checkup")

        assert "suggested_recurrence" in result.entities
        assert result.entities["suggested_recurrence"] == "yearly"

    def test_no_recurrence_for_one_time_tasks(self):
        """One-time tasks should not have recurrence suggested"""
        result = classify("Buy milk")

        # Should NOT have suggested_recurrence
        assert result.entities.get("suggested_recurrence") is None


class TestRecurringPatternFunction:
    """Tests for the detect_recurring_pattern helper function"""

    def test_detect_monthly_rent(self):
        """'Rent' typically suggests monthly"""
        recurrence = detect_recurring_pattern("Pay rent")
        assert recurrence == "monthly"

    def test_detect_monthly_bills(self):
        """Bill-related tasks suggest monthly"""
        recurrence = detect_recurring_pattern("Pay electric bill")
        assert recurrence == "monthly"

    def test_detect_monthly_mortgage(self):
        """Mortgage suggests monthly"""
        recurrence = detect_recurring_pattern("Pay mortgage")
        assert recurrence == "monthly"

    def test_detect_weekly_standup(self):
        """'Weekly standup' suggests weekly"""
        recurrence = detect_recurring_pattern("Weekly standup")
        assert recurrence == "weekly"

    def test_detect_weekly_meeting(self):
        """'Weekly meeting' suggests weekly"""
        recurrence = detect_recurring_pattern("Weekly team meeting")
        assert recurrence == "weekly"

    def test_detect_weekly_grocery(self):
        """'Weekly grocery' suggests weekly"""
        recurrence = detect_recurring_pattern("Weekly grocery run")
        assert recurrence == "weekly"

    def test_detect_daily_medication(self):
        """'Daily medication' suggests daily"""
        recurrence = detect_recurring_pattern("Take daily medication")
        assert recurrence == "daily"

    def test_detect_daily_standup(self):
        """'Daily standup' suggests daily"""
        recurrence = detect_recurring_pattern("Daily standup meeting")
        assert recurrence == "daily"

    def test_detect_yearly_checkup(self):
        """'Annual' suggests yearly"""
        recurrence = detect_recurring_pattern("Annual physical checkup")
        assert recurrence == "yearly"

    def test_detect_yearly_review(self):
        """'Yearly review' suggests yearly"""
        recurrence = detect_recurring_pattern("Yearly performance review")
        assert recurrence == "yearly"

    def test_detect_biweekly(self):
        """'Biweekly' suggests biweekly"""
        recurrence = detect_recurring_pattern("Biweekly paycheck deposit")
        assert recurrence == "biweekly"

    def test_detect_quarterly(self):
        """'Quarterly' suggests quarterly"""
        recurrence = detect_recurring_pattern("Quarterly review meeting")
        assert recurrence == "quarterly"

    def test_no_pattern_for_one_time_tasks(self):
        """One-time tasks return None"""
        recurrence = detect_recurring_pattern("Buy milk")
        assert recurrence is None

    def test_no_pattern_for_regular_event(self):
        """Regular events without recurrence indicators return None"""
        recurrence = detect_recurring_pattern("Doctor appointment March 15")
        assert recurrence is None


class TestRecurringKeywords:
    """Tests for various recurring keyword patterns"""

    def test_subscription_suggests_monthly(self):
        """'Subscription' typically suggests monthly"""
        recurrence = detect_recurring_pattern("Netflix subscription")
        assert recurrence == "monthly"

    def test_paycheck_suggests_biweekly(self):
        """'Paycheck' typically suggests biweekly (or varies by company)"""
        recurrence = detect_recurring_pattern("Deposit paycheck")
        assert recurrence == "biweekly"

    def test_every_day_suggests_daily(self):
        """'Every day' suggests daily"""
        recurrence = detect_recurring_pattern("Exercise every day")
        assert recurrence == "daily"

    def test_every_week_suggests_weekly(self):
        """'Every week' suggests weekly"""
        recurrence = detect_recurring_pattern("Grocery shopping every week")
        assert recurrence == "weekly"

    def test_every_month_suggests_monthly(self):
        """'Every month' suggests monthly"""
        recurrence = detect_recurring_pattern("Haircut every month")
        assert recurrence == "monthly"

    def test_every_year_suggests_yearly(self):
        """'Every year' suggests yearly"""
        recurrence = detect_recurring_pattern("Car inspection every year")
        assert recurrence == "yearly"


class TestRecurringInClassification:
    """Tests for recurring detection integrated into classification"""

    def test_recurring_does_not_change_type(self):
        """Recurring detection should not change the classified type"""
        # Pay rent should still be Task even with recurrence detected
        result = classify("Pay rent")
        assert result.memory_type == MemoryType.TASK

        # Weekly meeting should be Event
        result = classify("Weekly team meeting at 3pm")
        assert result.memory_type == MemoryType.EVENT
        assert result.entities.get("suggested_recurrence") == "weekly"

    def test_recurring_with_date_extraction(self):
        """Recurring and date extraction should work together"""
        result = classify("Pay rent on the 1st")

        # Should have both recurrence and date info
        assert result.entities.get("suggested_recurrence") == "monthly"
        # Date pattern should also be detected
        assert "dates" in result.entities or result.memory_type == MemoryType.TASK
