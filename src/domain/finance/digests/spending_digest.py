"""
Spending Digest

Computes spending analytics and formats them for Telegram delivery.
Supports weekly and monthly digest periods.

Features:
- Total spending by category
- Top merchants
- Budget utilization
- Period-over-period comparison
- Anomaly detection (>2x previous period)
"""

from datetime import datetime, timezone, timedelta
from collections import defaultdict

# EST timezone (UTC-5)
_EST = timezone(timedelta(hours=-5))

# Telegram message character limit
_TELEGRAM_MAX_LENGTH = 4096


def _transaction_meta(tx: dict) -> dict:
    """Normalize transaction fields used across digest and dashboard flows."""
    return {
        "date": (tx.get("Date") or tx.get("date") or "")[:10],
        "description": tx.get("Description", tx.get("description", "Unknown")),
        "category": tx.get("Category", tx.get("category", "Other")) or "Other",
        "source": str(tx.get("Source", tx.get("source", "")) or "").lower(),
        "amount": _parse_amount(tx.get("Amount", tx.get("amount", "0"))),
    }


def _classify_transaction(tx: dict) -> tuple[str, float, dict]:
    """
    Classify a transaction into expense/income/transfer and return absolute amount.

    Rules:
    - Category `Transfer` is always transfer.
    - Category `Income` is always income.
    - Negative amount is expense.
    - Positive amount is income.
    """
    meta = _transaction_meta(tx)
    amount = meta["amount"]
    category_lower = str(meta["category"]).strip().lower()

    if category_lower == "transfer":
        return "transfer", abs(amount), meta
    if category_lower == "income":
        return "income", abs(amount), meta
    if amount < 0:
        return "expense", abs(amount), meta
    if amount > 0:
        return "income", abs(amount), meta
    return "other", 0.0, meta


# =============================================================================
# Digest Computation
# =============================================================================

def generate_spending_digest(
    period: str = "week",
    start_date: str | None = None,
    end_date: str | None = None,
    period_label: str | None = None,
    months_included: int = 1,
) -> dict:
    """
    Compute all spending analytics for the given period.

    Args:
        period: "week" or "month"

    Returns:
        Dict with keys:
        - period_label: Human-readable period string
        - start_date, end_date: Period boundaries
        - total_spent: Total spending (expenses only, positive)
        - transaction_count: Number of transactions
        - by_category: Dict of category -> amount
        - top_merchants: List of (merchant, amount) tuples, top 5
        - budget_status: List of dicts with category, spent, budget, pct
        - previous_total: Previous period total for comparison
        - pct_change: Percentage change vs previous period
        - largest_transaction: Dict with date, description, amount, category
        - anomalies: List of dicts with category, current, previous, ratio
    """
    from ....sheets_sync import get_transactions, get_budgets

    now = datetime.now(_EST)

    # Calculate current and previous period boundaries.
    if start_date and end_date:
        period = "month" if months_included > 0 else period
        try:
            start_dt = datetime.strptime(start_date, "%Y-%m-%d")
            end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("start_date and end_date must use YYYY-MM-DD format")
        if not period_label:
            period_label = f"{start_date} - {end_date}"
        range_days = max(1, (end_dt - start_dt).days + 1)
        prev_end_dt = start_dt - timedelta(days=1)
        prev_start_dt = prev_end_dt - timedelta(days=range_days - 1)
        prev_start = prev_start_dt.strftime("%Y-%m-%d")
        prev_end_str = prev_end_dt.strftime("%Y-%m-%d")
    elif period == "month":
        # Current month
        start_date = now.replace(day=1).strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        # Previous month
        prev_end = now.replace(day=1) - timedelta(days=1)
        prev_start = prev_end.replace(day=1).strftime("%Y-%m-%d")
        prev_end_str = prev_end.strftime("%Y-%m-%d")
        period_label = period_label or now.strftime("%B %Y")
        months_included = max(1, int(months_included or 1))
    else:
        # Current week (Monday to Sunday)
        days_since_monday = now.weekday()
        week_start = now - timedelta(days=days_since_monday)
        start_date = week_start.strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        # Previous week
        prev_week_start = week_start - timedelta(days=7)
        prev_week_end = week_start - timedelta(days=1)
        prev_start = prev_week_start.strftime("%Y-%m-%d")
        prev_end_str = prev_week_end.strftime("%Y-%m-%d")

        start_display = week_start.strftime("%b %d")
        end_display = now.strftime("%b %d, %Y")
        period_label = period_label or f"{start_display} - {end_display}"
        months_included = 1

    # Fetch transactions for current and previous periods
    current_txs = get_transactions(start_date=start_date, end_date=end_date)
    previous_txs = get_transactions(start_date=prev_start, end_date=prev_end_str)

    # Compute current period analytics
    analytics = _compute_period_analytics(current_txs)

    # Compute previous period for comparison
    prev_analytics = _compute_period_analytics(previous_txs)

    # Period-over-period change
    prev_total = prev_analytics["total_spent"]
    pct_change = 0.0
    if prev_total > 0:
        pct_change = ((analytics["total_spent"] - prev_total) / prev_total) * 100

    # Anomaly detection: categories with >2x previous period spend
    anomalies = _detect_anomalies(
        analytics["by_category"],
        prev_analytics["by_category"]
    )

    # Budget status
    budgets = get_budgets()
    budget_status = _compute_budget_status(
        analytics["by_category"],
        budgets,
        period,
        months_included=months_included,
    )

    return {
        "period": period,
        "period_label": period_label,
        "start_date": start_date,
        "end_date": end_date,
        "total_spent": round(analytics["total_spent"], 2),
        "transaction_count": analytics["transaction_count"],
        "by_category": analytics["by_category"],
        "top_merchants": analytics["top_merchants"][:5],
        "budget_status": budget_status,
        "previous_total": round(prev_total, 2),
        "pct_change": round(pct_change, 1),
        "largest_transaction": analytics["largest_transaction"],
        "anomalies": anomalies,
    }


def _compute_period_analytics(transactions: list[dict]) -> dict:
    """
    Compute analytics for a list of transactions.

    Filters to expenses only (negative amounts or positive CC charges).
    Excludes transfers and income.
    """
    total_spent = 0.0
    by_category = defaultdict(float)
    by_merchant = defaultdict(float)
    largest = None
    expense_count = 0

    income_total = 0.0
    transfer_total = 0.0
    income_count = 0
    transfer_count = 0

    for tx in transactions:
        tx_class, abs_amount, meta = _classify_transaction(tx)
        if abs_amount <= 0:
            continue

        if tx_class == "expense":
            total_spent += abs_amount
            expense_count += 1
            by_category[meta["category"]] += abs_amount
            by_merchant[meta["description"]] += abs_amount

            if largest is None or abs_amount > largest["amount"]:
                largest = {
                    "date": meta["date"],
                    "description": meta["description"],
                    "amount": abs_amount,
                    "category": meta["category"],
                }
            continue

        if tx_class == "income":
            income_total += abs_amount
            income_count += 1
            continue

        if tx_class == "transfer":
            transfer_total += abs_amount
            transfer_count += 1

    # Sort merchants by total spend
    top_merchants = sorted(
        by_merchant.items(),
        key=lambda x: x[1],
        reverse=True
    )

    # Round category amounts
    by_category_rounded = {k: round(v, 2) for k, v in by_category.items()}

    return {
        "total_spent": total_spent,
        "expense_total": total_spent,
        "income_total": round(income_total, 2),
        "transfer_total": round(transfer_total, 2),
        "net_cashflow": round(income_total - total_spent, 2),
        "savings_rate": round(((income_total - total_spent) / income_total * 100), 1) if income_total > 0 else 0.0,
        "transaction_count": expense_count,
        "income_transaction_count": income_count,
        "transfer_transaction_count": transfer_count,
        "financial_transaction_count": expense_count + income_count,
        "by_category": by_category_rounded,
        "top_merchants": [(m, round(a, 2)) for m, a in top_merchants],
        "largest_transaction": largest,
    }


def _detect_anomalies(
    current: dict[str, float],
    previous: dict[str, float],
    threshold: float = 2.0
) -> list[dict]:
    """
    Detect categories where spending is >threshold times the previous period.

    Only flags categories with at least $20 in current spend (avoids noise).
    """
    anomalies = []

    for category, current_amount in current.items():
        if current_amount < 20:
            continue

        prev_amount = previous.get(category, 0)
        if prev_amount <= 0:
            continue

        ratio = current_amount / prev_amount
        if ratio >= threshold:
            anomalies.append({
                "category": category,
                "current": round(current_amount, 2),
                "previous": round(prev_amount, 2),
                "ratio": round(ratio, 1),
            })

    # Sort by ratio descending
    anomalies.sort(key=lambda x: x["ratio"], reverse=True)
    return anomalies


def _compute_budget_status(
    by_category: dict[str, float],
    budgets: list[dict],
    period: str,
    months_included: int = 1,
) -> list[dict]:
    """
    Compute budget utilization for each budgeted category.

    For weekly digests, pro-rates monthly budgets (budget / 4.33).
    """
    status = []

    for budget in budgets:
        category = budget.get("Category", "")
        try:
            monthly_budget = float(budget.get("Monthly_Budget", 0))
        except (ValueError, TypeError):
            continue

        if monthly_budget <= 0:
            continue

        # Pro-rate for weekly period
        effective_budget = monthly_budget
        if period == "week":
            effective_budget = monthly_budget / 4.33
        elif period == "month" and months_included > 1:
            effective_budget = monthly_budget * months_included

        spent = by_category.get(category, 0.0)
        pct = (spent / effective_budget * 100) if effective_budget > 0 else 0

        status.append({
            "category": category,
            "spent": round(spent, 2),
            "budget": round(effective_budget, 2),
            "monthly_budget": round(monthly_budget, 2),
            "pct": round(pct, 0),
        })

    # Sort by utilization percentage descending
    status.sort(key=lambda x: x["pct"], reverse=True)
    return status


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
# Telegram Formatting
# =============================================================================

def format_digest_telegram(digest: dict) -> str:
    """
    Format a spending digest as a Telegram text message.

    Handles the 4096-char limit by progressively trimming sections.

    Args:
        digest: Output from generate_spending_digest()

    Returns:
        Formatted string ready for Telegram send_message()
    """
    period = digest.get("period", "week")
    period_name = "Weekly" if period == "week" else "Monthly"
    period_label = digest.get("period_label", "")
    total = digest.get("total_spent", 0)
    count = digest.get("transaction_count", 0)
    prev_total = digest.get("previous_total", 0)
    pct_change = digest.get("pct_change", 0)
    categories = digest.get("by_category", {})
    merchants = digest.get("top_merchants", [])
    budget_status = digest.get("budget_status", [])
    largest = digest.get("largest_transaction")
    anomalies = digest.get("anomalies", [])

    lines = []

    # Header
    lines.append(f"{period_name} Spending Digest ({period_label})")
    lines.append("")

    # Totals
    lines.append(f"Total Spent: ${total:,.2f} ({count} transactions)")

    # Comparison
    if prev_total > 0:
        direction = "+" if pct_change >= 0 else ""
        prev_label = "Last Week" if period == "week" else "Last Month"
        lines.append(f"vs {prev_label}: ${prev_total:,.2f} ({direction}{pct_change:.1f}%)")

    lines.append("")

    # By category (with budget pct if available)
    if categories:
        lines.append("By Category:")
        budget_map = {b["category"]: b for b in budget_status}

        sorted_cats = sorted(categories.items(), key=lambda x: x[1], reverse=True)
        cat_limit = 8  # Max categories to show

        for cat, amount in sorted_cats[:cat_limit]:
            pct_of_total = (amount / total * 100) if total > 0 else 0
            line = f"  {cat}: ${amount:,.2f} ({pct_of_total:.0f}%)"

            if cat in budget_map:
                budget_pct = budget_map[cat]["pct"]
                line += f"  [Budget: {budget_pct:.0f}%]"

            lines.append(line)

        if len(sorted_cats) > cat_limit:
            lines.append(f"  ... and {len(sorted_cats) - cat_limit} more")

        lines.append("")

    # Top merchants
    if merchants:
        lines.append("Top Merchants:")
        for i, (merchant, amount) in enumerate(merchants[:5], 1):
            # Truncate long merchant names
            display_name = merchant[:25] if len(merchant) > 25 else merchant
            lines.append(f"  {i}. {display_name}: ${amount:,.2f}")
        lines.append("")

    # Budget status (only those with budgets set)
    budget_alerts = [b for b in budget_status if b["pct"] >= 80]
    if budget_alerts:
        lines.append("Budget Alerts:")
        for b in budget_alerts:
            emoji = _budget_emoji(b["pct"])
            lines.append(
                f"  {emoji} {b['category']}: ${b['spent']:,.2f}/${b['budget']:,.2f} ({b['pct']:.0f}%)"
            )
        lines.append("")

    # Largest transaction
    if largest:
        lines.append(
            f"Largest: ${largest['amount']:,.2f} at {largest['description'][:30]} "
            f"({largest['date']}, {largest['category']})"
        )
        lines.append("")

    # Anomalies
    if anomalies:
        lines.append("Anomalies:")
        for a in anomalies[:3]:
            lines.append(
                f"  {a['category']} is {a['ratio']:.1f}x your usual "
                f"{period} spend"
            )
        lines.append("")

    message = "\n".join(lines).strip()

    # Truncation guard: ensure under Telegram limit
    if len(message) > _TELEGRAM_MAX_LENGTH:
        message = _truncate_message(message)

    return message


# =============================================================================
# Dashboard Summary (Current Month At-a-Glance)
# =============================================================================

def _month_start_for_window(now: datetime, months_included: int) -> datetime:
    """Return start-of-month datetime for the trailing window."""
    month_index = (now.year * 12 + (now.month - 1)) - (months_included - 1)
    year = month_index // 12
    month = (month_index % 12) + 1
    return now.replace(
        year=year,
        month=month,
        day=1,
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )


def _build_monthly_breakdown(current_txs: list[dict], window_start: datetime, months_included: int) -> list[dict]:
    """Build month-by-month totals (oldest -> newest) for a dashboard window."""
    txs_by_month: dict[str, list[dict]] = defaultdict(list)
    for tx in current_txs:
        tx_date = (tx.get("Date") or tx.get("date") or "")[:10]
        if len(tx_date) >= 7:
            txs_by_month[tx_date[:7]].append(tx)

    monthly_breakdown: list[dict] = []
    start_month_index = window_start.year * 12 + (window_start.month - 1)

    for offset in range(months_included):
        month_index = start_month_index + offset
        year = month_index // 12
        month = (month_index % 12) + 1
        month_key = f"{year}-{month:02d}"
        month_label = datetime(year, month, 1).strftime("%b %Y")
        month_analytics = _compute_period_analytics(txs_by_month.get(month_key, []))
        monthly_breakdown.append({
            "month": month_label,
            "income_total": round(month_analytics["income_total"], 2),
            "expense_total": round(month_analytics["expense_total"], 2),
            "net_cashflow": round(month_analytics["net_cashflow"], 2),
            "total_spent": round(month_analytics["total_spent"], 2),
            "transaction_count": month_analytics["financial_transaction_count"],
        })

    return monthly_breakdown


def generate_dashboard_summary(
    months_included: int = 1,
    start_date: str | None = None,
    end_date: str | None = None,
    period_label: str | None = None,
    period_mode: str | None = None,
) -> dict:
    """
    Generate a current-month-at-a-glance dashboard.

    Returns:
        Dict with keys:
        - month_label: e.g. "February 2026"
        - days_elapsed, days_in_month: for pro-rating
        - total_spent: Month-to-date spending
        - daily_average: Average daily spend
        - projected_total: Projected end-of-month total
        - by_category: Dict of category -> amount (sorted)
        - budget_status: List of budget dicts with progress bars
        - vs_last_month: Percentage change vs same point last month
        - top_merchants: Top 5 merchants this month
    """
    from ....sheets_sync import get_transactions, get_budgets
    import calendar

    now = datetime.now(_EST)
    try:
        months_included = int(months_included)
    except (TypeError, ValueError):
        months_included = 1
    months_included = max(1, min(months_included, 12))

    custom_range = bool(start_date and end_date)
    if custom_range:
        try:
            window_start = datetime.strptime(start_date, "%Y-%m-%d")
            window_end = datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("start_date and end_date must use YYYY-MM-DD format")
        days_elapsed = max(1, (window_end.date() - window_start.date()).days + 1)
        days_in_month = days_elapsed
        comparison_label = (
            f"vs Previous {months_included} Month{'s' if months_included != 1 else ''}"
            if months_included > 1
            else "vs Previous Period"
        )
        prev_end_dt = window_start - timedelta(days=1)
        prev_start_dt = prev_end_dt - timedelta(days=days_elapsed - 1)
        prev_start = prev_start_dt.strftime("%Y-%m-%d")
        prev_end = prev_end_dt.strftime("%Y-%m-%d")
        label = period_label or f"{start_date} - {end_date}"
    else:
        # Current period boundaries
        window_start = _month_start_for_window(now, months_included)
        start_date = window_start.strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")
        days_elapsed = now.day if months_included == 1 else (now.date() - window_start.date()).days + 1
        days_in_month = calendar.monthrange(now.year, now.month)[1] if months_included == 1 else days_elapsed

        # Comparison period
        if months_included == 1:
            if now.month == 1:
                prev_year, prev_month = now.year - 1, 12
            else:
                prev_year, prev_month = now.year, now.month - 1
            prev_start = f"{prev_year}-{prev_month:02d}-01"
            prev_day = min(now.day, calendar.monthrange(prev_year, prev_month)[1])
            prev_end = f"{prev_year}-{prev_month:02d}-{prev_day:02d}"
            comparison_label = "vs Last Month (same point)"
            label = period_label or now.strftime("%B %Y")
        else:
            period_days = (now.date() - window_start.date()).days + 1
            prev_end_dt = window_start - timedelta(days=1)
            prev_start_dt = prev_end_dt - timedelta(days=period_days - 1)
            prev_start = prev_start_dt.strftime("%Y-%m-%d")
            prev_end = prev_end_dt.strftime("%Y-%m-%d")
            comparison_label = f"vs Previous {months_included} Month{'s' if months_included != 1 else ''}"
            label = period_label or f"{window_start.strftime('%b %Y')} - {now.strftime('%b %Y')}"

    # Fetch data
    current_txs = get_transactions(start_date=start_date, end_date=end_date)
    prev_txs = get_transactions(start_date=prev_start, end_date=prev_end)
    budgets = get_budgets()

    # Compute analytics
    current = _compute_period_analytics(current_txs)
    prev = _compute_period_analytics(prev_txs)

    total = current["total_spent"]
    income_total = float(current.get("income_total", 0.0) or 0.0)
    expense_total = float(current.get("expense_total", total) or 0.0)
    net_cashflow = float(current.get("net_cashflow", income_total - expense_total) or 0.0)
    savings_rate = float(current.get("savings_rate", 0.0) or 0.0)

    daily_avg = total / days_elapsed if days_elapsed > 0 else 0
    projected = daily_avg * days_in_month if months_included == 1 and not custom_range else 0.0

    # Comparison at same point / previous window
    vs_last_month = 0.0
    if prev["total_spent"] > 0:
        vs_last_month = ((total - prev["total_spent"]) / prev["total_spent"]) * 100

    # Budget status with full monthly budgets
    budget_status = _compute_budget_status(
        current["by_category"], budgets, "month", months_included=months_included
    )

    monthly_breakdown = _build_monthly_breakdown(current_txs, window_start, months_included)

    return {
        "month_label": label,
        "mode": period_mode or ("range" if custom_range else ("window" if months_included > 1 else "single_month")),
        "start_date": start_date,
        "end_date": end_date,
        "months_included": months_included,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "total_spent": round(total, 2),
        "income_total": round(income_total, 2),
        "expense_total": round(expense_total, 2),
        "net_cashflow": round(net_cashflow, 2),
        "savings_rate": round(savings_rate, 1),
        "daily_average": round(daily_avg, 2),
        "projected_total": round(projected, 2),
        "by_category": current["by_category"],
        "budget_status": budget_status,
        "vs_last_month": round(vs_last_month, 1),
        "comparison_label": comparison_label,
        "monthly_breakdown": monthly_breakdown,
        "top_merchants": current["top_merchants"][:5],
        "transaction_count": current["financial_transaction_count"],
        "income_transaction_count": current["income_transaction_count"],
        "expense_transaction_count": current["transaction_count"],
    }


def format_dashboard_telegram(summary: dict) -> str:
    """
    Format dashboard summary as a visual Telegram message.

    Uses text-based progress bars for budget gauges.

    Args:
        summary: Output from generate_dashboard_summary()

    Returns:
        Formatted string for Telegram
    """
    months_included = int(summary.get("months_included", 1) or 1)
    if months_included > 1:
        return _format_dashboard_multi_month_telegram(summary)

    month = summary.get("month_label", "")
    days_elapsed = summary.get("days_elapsed", 0)
    days_in_month = summary.get("days_in_month", 30)
    total = summary.get("total_spent", 0)
    income_total = summary.get("income_total", 0)
    expense_total = summary.get("expense_total", total)
    net_cashflow = summary.get("net_cashflow", income_total - expense_total)
    savings_rate = summary.get("savings_rate", 0)
    daily_avg = summary.get("daily_average", 0)
    projected = summary.get("projected_total", 0)
    categories = summary.get("by_category", {})
    budget_status = summary.get("budget_status", [])
    vs_last = summary.get("vs_last_month", 0)
    merchants = summary.get("top_merchants", [])
    tx_count = summary.get("transaction_count", 0)

    lines = []

    # Header
    lines.append(f"Financial Dashboard ({month})")
    lines.append(f"Day {days_elapsed} of {days_in_month}")
    lines.append("")

    # Overview
    direction = "+" if vs_last >= 0 else ""
    lines.append(f"Income: ${income_total:,.2f}")
    lines.append(f"Expenses: ${expense_total:,.2f} ({tx_count} txns)")
    lines.append(f"Net Cashflow: ${net_cashflow:,.2f}")
    lines.append(f"Savings Rate: {savings_rate:.1f}%")
    lines.append(f"Daily Avg: ${daily_avg:,.2f}")
    lines.append(f"Projected: ${projected:,.2f}")
    if vs_last != 0:
        lines.append(f"vs Last Month (same point): {direction}{vs_last:.1f}%")
    lines.append("")

    # Budget gauges
    if budget_status:
        lines.append("Budget Status:")
        for b in budget_status:
            pct = b["pct"]
            emoji = _budget_emoji(pct)
            bar = _progress_bar(pct)
            lines.append(
                f"  {emoji} {b['category']}"
            )
            lines.append(
                f"     {bar} {pct:.0f}%"
            )
            lines.append(
                f"     ${b['spent']:,.2f} / ${b['budget']:,.2f}"
            )
        lines.append("")

    # Category breakdown (visual bars)
    if categories:
        lines.append("Top Categories:")
        sorted_cats = sorted(categories.items(), key=lambda x: x[1], reverse=True)
        max_amount = sorted_cats[0][1] if sorted_cats else 1

        for cat, amount in sorted_cats[:6]:
            bar_len = int((amount / max_amount) * 8) if max_amount > 0 else 0
            bar = "=" * bar_len
            pct_of_total = (amount / expense_total * 100) if expense_total > 0 else 0
            lines.append(f"  {cat}: ${amount:,.2f} ({pct_of_total:.0f}%)")
            lines.append(f"     [{bar:<8}]")

        if len(sorted_cats) > 6:
            others_total = sum(a for _, a in sorted_cats[6:])
            lines.append(f"  Other ({len(sorted_cats) - 6}): ${others_total:,.2f}")

        lines.append("")

    # Top merchants
    if merchants:
        lines.append("Top Merchants:")
        for i, (merchant, amount) in enumerate(merchants[:5], 1):
            display = merchant[:22] if len(merchant) > 22 else merchant
            lines.append(f"  {i}. {display}: ${amount:,.2f}")
        lines.append("")

    message = "\n".join(lines).strip()

    if len(message) > _TELEGRAM_MAX_LENGTH:
        message = _truncate_message(message)

    return message


def _format_dashboard_multi_month_telegram(summary: dict) -> str:
    """Format dashboard summary for a trailing multi-month window."""
    month = summary.get("month_label", "")
    months_included = int(summary.get("months_included", 1) or 1)
    days_elapsed = summary.get("days_elapsed", 0)
    total = summary.get("total_spent", 0)
    income_total = summary.get("income_total", 0)
    expense_total = summary.get("expense_total", total)
    net_cashflow = summary.get("net_cashflow", income_total - expense_total)
    savings_rate = summary.get("savings_rate", 0)
    daily_avg = summary.get("daily_average", 0)
    categories = summary.get("by_category", {})
    budget_status = summary.get("budget_status", [])
    vs_last = summary.get("vs_last_month", 0)
    comparison_label = summary.get("comparison_label", "vs Previous Period")
    merchants = summary.get("top_merchants", [])
    tx_count = summary.get("transaction_count", 0)
    monthly_breakdown = summary.get("monthly_breakdown", [])

    lines = []
    lines.append(f"Financial Dashboard (Last {months_included} Months)")
    lines.append(f"Range: {month}")
    lines.append(f"Period: {days_elapsed} days")
    lines.append("")

    avg_per_month = expense_total / months_included if months_included > 0 else 0
    direction = "+" if vs_last >= 0 else ""
    lines.append(f"Income: ${income_total:,.2f}")
    lines.append(f"Expenses: ${expense_total:,.2f} ({tx_count} txns)")
    lines.append(f"Net Cashflow: ${net_cashflow:,.2f}")
    lines.append(f"Savings Rate: {savings_rate:.1f}%")
    lines.append(f"Avg Expense / Month: ${avg_per_month:,.2f}")
    lines.append(f"Avg / Day: ${daily_avg:,.2f}")
    if vs_last != 0:
        lines.append(f"{comparison_label}: {direction}{vs_last:.1f}%")
    lines.append("")

    if monthly_breakdown:
        lines.append("Monthly Totals:")
        for month_row in monthly_breakdown:
            lines.append(
                f"  {month_row.get('month', '')}: "
                f"in ${month_row.get('income_total', 0):,.2f}, "
                f"out ${month_row.get('expense_total', month_row.get('total_spent', 0)):,.2f}, "
                f"net ${month_row.get('net_cashflow', 0):,.2f} "
                f"({month_row.get('transaction_count', 0)} txns)"
            )
        lines.append("")

    if budget_status:
        lines.append("Budget Status (selected period):")
        for b in budget_status:
            pct = b["pct"]
            emoji = _budget_emoji(pct)
            bar = _progress_bar(pct)
            lines.append(f"  {emoji} {b['category']}")
            lines.append(f"     {bar} {pct:.0f}%")
            lines.append(f"     ${b['spent']:,.2f} / ${b['budget']:,.2f}")
        lines.append("")

    if categories:
        lines.append("Top Categories:")
        sorted_cats = sorted(categories.items(), key=lambda x: x[1], reverse=True)
        max_amount = sorted_cats[0][1] if sorted_cats else 1

        for cat, amount in sorted_cats[:6]:
            bar_len = int((amount / max_amount) * 8) if max_amount > 0 else 0
            bar = "=" * bar_len
            pct_of_total = (amount / total * 100) if total > 0 else 0
            lines.append(f"  {cat}: ${amount:,.2f} ({pct_of_total:.0f}%)")
            lines.append(f"     [{bar:<8}]")

        if len(sorted_cats) > 6:
            others_total = sum(a for _, a in sorted_cats[6:])
            lines.append(f"  Other ({len(sorted_cats) - 6}): ${others_total:,.2f}")
        lines.append("")

    if merchants:
        lines.append("Top Merchants:")
        for i, (merchant, amount) in enumerate(merchants[:5], 1):
            display = merchant[:22] if len(merchant) > 22 else merchant
            lines.append(f"  {i}. {display}: ${amount:,.2f}")
        lines.append("")

    message = "\n".join(lines).strip()
    if len(message) > _TELEGRAM_MAX_LENGTH:
        message = _truncate_message(message)
    return message


def _progress_bar(pct: float, width: int = 10) -> str:
    """
    Create a text-based progress bar.

    Examples:
        50%  -> [=====     ]
        100% -> [==========]
        120% -> [==========] OVER
    """
    filled = min(int(pct / 100 * width), width)
    empty = width - filled

    bar = "[" + "=" * filled + " " * empty + "]"
    if pct > 100:
        bar += " OVER"
    return bar


def _budget_emoji(pct: float) -> str:
    """Return an emoji indicator for budget utilization percentage."""
    if pct >= 100:
        return "🔴"
    if pct >= 90:
        return "🟠"
    if pct >= 80:
        return "🟡"
    return "🟢"


def _truncate_message(message: str) -> str:
    """
    Truncate message to fit Telegram's 4096-char limit.

    Removes sections from the bottom up (anomalies first, then merchants).
    """
    lines = message.split("\n")

    # Try removing sections from the end
    sections_to_trim = ["Anomalies:", "Top Merchants:", "Budget Alerts:"]

    for section_header in sections_to_trim:
        if len("\n".join(lines)) <= _TELEGRAM_MAX_LENGTH:
            break

        # Find and remove this section
        trimmed = []
        skip = False
        for line in lines:
            if line.strip() == section_header:
                skip = True
                continue
            if skip and line.strip() == "":
                skip = False
                continue
            if skip and line.startswith("  "):
                continue
            if skip:
                skip = False
            trimmed.append(line)
        lines = trimmed

    result = "\n".join(lines)

    # Last resort: hard truncate
    if len(result) > _TELEGRAM_MAX_LENGTH:
        result = result[:_TELEGRAM_MAX_LENGTH - 20] + "\n\n... (truncated)"

    return result
