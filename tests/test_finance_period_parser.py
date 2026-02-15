"""Tests for finance period parser used by slash and NL routes."""

from datetime import datetime, timedelta, timezone

import pytest

from src.services.cortex.finance_period_parser import parse_finance_period


_EST = timezone(timedelta(hours=-5))


def test_parses_single_month_without_year_infers_previous_year_when_needed():
    now = datetime(2026, 2, 15, 12, 0, tzinfo=_EST)
    period = parse_finance_period("january", default_mode="this_month", now=now)

    assert period.start_date == "2026-01-01"
    assert period.end_date == "2026-01-31"
    assert period.label == "January 2026"
    assert period.mode == "single_month"


def test_parses_range_with_shared_year():
    now = datetime(2026, 2, 15, 12, 0, tzinfo=_EST)
    period = parse_finance_period("jan-mar 2026", now=now)

    assert period.start_date == "2026-01-01"
    assert period.end_date == "2026-03-31"
    assert period.months_included == 3
    assert period.mode == "range"


@pytest.mark.parametrize(
    "text,months",
    [
        ("last 2 months", 2),
        ("/dashboard 3", 3),
    ],
)
def test_parses_trailing_month_windows(text: str, months: int):
    now = datetime(2026, 2, 15, 12, 0, tzinfo=_EST)
    period = parse_finance_period(text, now=now)

    assert period.months_included == months
    assert period.mode == "window"


def test_supports_this_month_and_last_month_keywords():
    now = datetime(2026, 2, 15, 12, 0, tzinfo=_EST)

    this_month = parse_finance_period("month", now=now)
    assert this_month.start_date == "2026-02-01"
    assert this_month.end_date == "2026-02-28"

    last_month = parse_finance_period("last month", now=now)
    assert last_month.start_date == "2026-01-01"
    assert last_month.end_date == "2026-01-31"
