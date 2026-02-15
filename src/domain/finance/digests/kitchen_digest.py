"""
Kitchen Inventory Digest

Builds inventory-aware summaries from sheet-canonical inventory tables.
"""

from datetime import datetime, timezone, timedelta
from collections import defaultdict

_EST = timezone(timedelta(hours=-5))


def _parse_ts(value: str) -> datetime | None:
    if not value:
        return None
    formats = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S EST")
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=_EST)
        except ValueError:
            continue
    return None


def generate_kitchen_digest(stale_days: int = 7, recent_days: int = 7) -> dict:
    """
    Generate a weekly kitchen digest from canonical inventory state.
    """
    from ....sheets_sync import get_inventory, get_inventory_pending, get_transactions

    now = datetime.now(_EST)
    stale_cutoff = now - timedelta(days=stale_days)
    recent_cutoff = now - timedelta(days=recent_days)

    inventory_rows = get_inventory()
    pending_rows = get_inventory_pending(status="PENDING")

    low_out_by_location = defaultdict(list)
    stale_by_location = defaultdict(list)
    recent_items = []

    for row in inventory_rows:
        location = (row.get("Location") or "other").lower()
        status = (row.get("Status") or "").upper()
        item = row.get("Item") or row.get("Normalized") or "Unknown"
        confirmed_dt = _parse_ts(row.get("Last_Confirmed", ""))

        if status in {"LOW", "OUT"}:
            low_out_by_location[location].append({"item": item, "status": status})

        if confirmed_dt is None or confirmed_dt < stale_cutoff:
            stale_by_location[location].append(item)

        if confirmed_dt is not None and confirmed_dt >= recent_cutoff:
            recent_items.append(item)

    # Missing-receipt nudge: grocery-like CC/Bank charges in last 72h with fewer receipts
    cutoff_date = (now - timedelta(hours=72)).strftime("%Y-%m-%d")
    today = now.strftime("%Y-%m-%d")
    transactions = get_transactions(start_date=cutoff_date, end_date=today)
    grocery_cats = {"groceries", "food & dining", "shopping"}
    recent_charges = [
        tx for tx in transactions
        if (tx.get("Source", "").lower() in {"cc", "bank"})
        and (tx.get("Category", "").lower() in grocery_cats)
    ]
    recent_receipts = [
        tx for tx in transactions
        if tx.get("Source", "").lower() == "receipt"
        and tx.get("Category", "").lower() in grocery_cats
    ]
    missing_receipt_nudge = len(recent_charges) > len(recent_receipts)

    return {
        "generated_at": now.strftime("%Y-%m-%d %H:%M"),
        "low_out_by_location": dict(low_out_by_location),
        "stale_by_location": dict(stale_by_location),
        "pending_count": len(pending_rows),
        "recent_items": sorted(set(recent_items))[:20],
        "missing_receipt_nudge": missing_receipt_nudge,
        "recent_grocery_charges": len(recent_charges),
        "recent_grocery_receipts": len(recent_receipts),
    }


def format_kitchen_digest_telegram(digest: dict) -> str:
    """
    Format kitchen digest for Telegram message output.
    """
    lines = [
        "Kitchen Digest",
        f"Generated: {digest.get('generated_at', '')}",
        "",
    ]

    low_out = digest.get("low_out_by_location", {})
    if low_out:
        lines.append("Low / Out by location:")
        for location, rows in sorted(low_out.items()):
            formatted = ", ".join([f"{r['item']} ({r['status']})" for r in rows[:12]])
            lines.append(f"- {location}: {formatted}")
    else:
        lines.append("Low / Out by location: none")

    stale = digest.get("stale_by_location", {})
    if stale:
        lines.append("")
        lines.append("Stale locations to refresh:")
        for location, items in sorted(stale.items()):
            lines.append(f"- {location}: {len(items)} item(s) stale")

    pending_count = digest.get("pending_count", 0)
    lines.append("")
    lines.append(f"Pending inventory confirmations: {pending_count}")

    recent_items = digest.get("recent_items", [])
    if recent_items:
        lines.append("Recently confirmed: " + ", ".join(recent_items[:12]))

    if digest.get("missing_receipt_nudge"):
        lines.append("")
        lines.append(
            "Nudge: Grocery charges were detected in the last 72h without matching receipts. "
            "Upload receipts to keep inventory accurate."
        )

    return "\n".join(lines)
