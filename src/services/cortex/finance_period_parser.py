"""Shared parser for slash and natural-language finance periods."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re


EST = timezone(timedelta(hours=-5))

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)


@dataclass(frozen=True)
class FinancePeriod:
    start_date: str
    end_date: str
    label: str
    months_included: int
    mode: str
    period: str


def parse_finance_period(
    input_text: str,
    default_mode: str = "this_month",
    now: datetime | None = None,
) -> FinancePeriod:
    """
    Parse finance period from command or natural language.

    Supported examples:
    - "/dashboard 2"
    - "january"
    - "jan 2026"
    - "jan-mar 2026"
    - "last 2 months"
    - "this week"
    - "last week"
    """
    now = now or datetime.now(EST)
    text = (input_text or "").strip().lower()
    text = re.sub(r"^/(dashboard|spending)\b", "", text).strip()

    # Direct numeric shorthand: "/dashboard 2"
    if re.fullmatch(r"\d{1,2}", text or ""):
        months = int(text)
        if months < 1 or months > 12:
            raise ValueError("Months must be between 1 and 12.")
        return _window_period(now, months)

    # Last N months
    match_window = re.search(r"\blast\s+(\d{1,2})\s+months?\b", text)
    if match_window:
        months = int(match_window.group(1))
        if months < 1 or months > 12:
            raise ValueError("Months must be between 1 and 12.")
        return _window_period(now, months)

    # Explicit month keywords
    if text in {"month", "this month", "current month"}:
        start = now.replace(day=1)
        end = _month_end(start.year, start.month)
        return FinancePeriod(
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            label=start.strftime("%B %Y"),
            months_included=1,
            mode="single_month",
            period="month",
        )

    if text == "last month":
        first_this_month = now.replace(day=1)
        end = first_this_month - timedelta(days=1)
        start = end.replace(day=1)
        return FinancePeriod(
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            label=start.strftime("%B %Y"),
            months_included=1,
            mode="single_month",
            period="month",
        )

    # Week shortcuts
    if text in {"week", "this week", "current week", "last week"} or re.search(
        r"\bthis\s+week\b|\bcurrent\s+week\b|\blast\s+week\b", text
    ):
        if re.search(r"\blast\s+week\b", text):
            return _week_period(now, last_week=True)
        if re.search(r"\bthis\s+week\b|\bcurrent\s+week\b|\bweek\b", text):
            return _week_period(now, last_week=False)

    # Month range: "jan-mar 2026", "jan 2026 - mar 2026", "january to march"
    range_pattern = (
        rf"\b(?P<m1>{_MONTH_PATTERN})\b\s*(?P<y1>20\d{{2}})?\s*"
        rf"(?:-|to)\s*"
        rf"\b(?P<m2>{_MONTH_PATTERN})\b\s*(?P<y2>20\d{{2}})?"
    )
    match_range = re.search(range_pattern, text)
    if match_range:
        m1 = _month_number(match_range.group("m1"))
        m2 = _month_number(match_range.group("m2"))
        y1 = int(match_range.group("y1")) if match_range.group("y1") else None
        y2 = int(match_range.group("y2")) if match_range.group("y2") else None

        if y1 is None and y2 is None:
            y1 = _infer_year(m1, now)
            y2 = _infer_year(m2, now)
        elif y1 is not None and y2 is None:
            y2 = y1
        elif y1 is None and y2 is not None:
            y1 = y2

        start = datetime(y1, m1, 1, tzinfo=EST)
        end = _month_end(y2, m2)
        if end < start:
            # Handle wrapped inputs like "dec-feb 2026"
            end = _month_end(y2 + 1, m2)
        months = _months_between(start, end)
        return FinancePeriod(
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            label=f"{start.strftime('%b %Y')} - {end.strftime('%b %Y')}",
            months_included=months,
            mode="range",
            period="month",
        )

    # Single month
    match_month = re.search(rf"\b(?P<m>{_MONTH_PATTERN})\b(?:\s+(?P<y>20\d{{2}}))?", text)
    if match_month:
        month = _month_number(match_month.group("m"))
        year = int(match_month.group("y")) if match_month.group("y") else _infer_year(month, now)
        start = datetime(year, month, 1, tzinfo=EST)
        end = _month_end(year, month)
        return FinancePeriod(
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            label=start.strftime("%B %Y"),
            months_included=1,
            mode="single_month",
            period="month",
        )

    if default_mode == "this_week":
        return _week_period(now, last_week=False)
    if default_mode == "last_week":
        return _week_period(now, last_week=True)
    if default_mode in {"this_month", "month", "current_month"}:
        start = now.replace(day=1)
        end = _month_end(start.year, start.month)
        return FinancePeriod(
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            label=start.strftime("%B %Y"),
            months_included=1,
            mode="single_month",
            period="month",
        )
    if default_mode == "last_month":
        first_this_month = now.replace(day=1)
        end = first_this_month - timedelta(days=1)
        start = end.replace(day=1)
        return FinancePeriod(
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            label=start.strftime("%B %Y"),
            months_included=1,
            mode="single_month",
            period="month",
        )

    raise ValueError(
        "Could not parse period. Try January, Jan 2026, Jan-Mar 2026, last 2 months, or this week."
    )


def _window_period(now: datetime, months: int) -> FinancePeriod:
    start_month_index = (now.year * 12 + (now.month - 1)) - (months - 1)
    start_year = start_month_index // 12
    start_month = (start_month_index % 12) + 1
    start = datetime(start_year, start_month, 1, tzinfo=EST)
    end = now
    return FinancePeriod(
        start_date=start.strftime("%Y-%m-%d"),
        end_date=end.strftime("%Y-%m-%d"),
        label=f"{start.strftime('%b %Y')} - {end.strftime('%b %Y')}",
        months_included=months,
        mode="window",
        period="month",
    )


def _week_period(now: datetime, last_week: bool) -> FinancePeriod:
    week_start = now - timedelta(days=now.weekday())
    if last_week:
        week_start = week_start - timedelta(days=7)
        week_end = week_start + timedelta(days=6)
        label = f"Last Week ({week_start.strftime('%b %d')} - {week_end.strftime('%b %d, %Y')})"
    else:
        week_end = now
        label = f"This Week ({week_start.strftime('%b %d')} - {week_end.strftime('%b %d, %Y')})"
    return FinancePeriod(
        start_date=week_start.strftime("%Y-%m-%d"),
        end_date=week_end.strftime("%Y-%m-%d"),
        label=label,
        months_included=1,
        mode="week",
        period="week",
    )


def _month_number(token: str) -> int:
    month = _MONTHS.get((token or "").strip().lower())
    if month is None:
        raise ValueError(f"Unknown month token: {token}")
    return month


def _infer_year(month: int, now: datetime) -> int:
    return now.year - 1 if month > now.month else now.year


def _month_end(year: int, month: int) -> datetime:
    if month == 12:
        return datetime(year + 1, 1, 1, tzinfo=EST) - timedelta(days=1)
    return datetime(year, month + 1, 1, tzinfo=EST) - timedelta(days=1)


def _months_between(start: datetime, end: datetime) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month) + 1
