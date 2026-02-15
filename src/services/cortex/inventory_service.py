"""Inventory service extracted from cortex_agent."""

import re
from datetime import datetime, timedelta

from ... import cortex_agent as _agent

EST = _agent.EST
_USE_PRODUCTION = _agent._USE_PRODUCTION
INVENTORY_STALE_DAYS = _agent.INVENTORY_STALE_DAYS
MemoryType = _agent.MemoryType
_get_all_memories = _agent._get_all_memories


_INVENTORY_NOISE_PATTERNS = [
    r"\b\d+(\.\d+)?\s?(?:oz|lb|lbs|kg|g|l|ml|pack|pk|ct|count)\b",
    r"\b(?:large|small|medium|x-large|xl|jumbo|family)\b",
    r"[^a-z0-9\s]",
]

_INVENTORY_CATEGORY_RULES = {
    "dairy": {
        "keywords": ["milk", "cheese", "yogurt", "butter", "cream", "egg"],
        "location": "fridge",
    },
    "produce": {
        "keywords": ["apple", "banana", "berry", "lettuce", "spinach", "broccoli", "onion", "tomato"],
        "location": "fridge",
    },
    "meat_seafood": {
        "keywords": ["chicken", "beef", "pork", "salmon", "shrimp", "fish", "turkey"],
        "location": "fridge",
    },
    "frozen": {
        "keywords": ["frozen", "ice cream", "pizza", "dumpling"],
        "location": "freezer",
    },
    "pantry": {
        "keywords": ["rice", "pasta", "flour", "oil", "sugar", "salt", "cereal", "beans", "sauce", "bread"],
        "location": "pantry",
    },
    "beverages": {
        "keywords": ["juice", "soda", "water", "coffee", "tea"],
        "location": "pantry",
    },
    "household": {
        "keywords": ["detergent", "paper towel", "toilet paper", "soap", "cleaner", "trash bag", "shampoo"],
        "location": "household",
    },
}

def normalize_inventory_item_name(raw_name: str) -> str:
    """
    Normalize an inventory item label to a stable lookup key.
    """
    normalized = (raw_name or "").lower().strip()
    for pattern in _INVENTORY_NOISE_PATTERNS:
        normalized = re.sub(pattern, " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if normalized.startswith(store_name := "costco - "):
        normalized = normalized[len(store_name):].strip()
    return normalized

def _classify_inventory_item(raw_name: str, receipt_category: str = "") -> dict:
    """
    Classify a receipt line item into inventory metadata using deterministic rules.
    """
    normalized = normalize_inventory_item_name(raw_name)
    if not normalized:
        return {
            "normalized": "",
            "canonical_item": "",
            "category": "other",
            "default_location": "other",
            "is_inventory": False,
            "confidence": 0.0,
        }

    receipt_category_lower = (receipt_category or "").lower()
    for category, rule in _INVENTORY_CATEGORY_RULES.items():
        for keyword in rule["keywords"]:
            if keyword in normalized:
                return {
                    "normalized": normalized,
                    "canonical_item": normalized.title(),
                    "category": category,
                    "default_location": rule["location"],
                    "is_inventory": True,
                    "confidence": 0.92,
                }

    # Model-assisted fallback for unknowns in production
    if _USE_PRODUCTION:
        try:
            import json
            from google import genai

            client = genai.Client()
            prompt = (
                "Classify this purchase item for household inventory tracking. "
                "Return strict JSON with keys: "
                "category, default_location, is_inventory, confidence. "
                "Allowed locations: fridge, pantry, freezer, household, other. "
                "Allowed categories: produce, dairy, meat_seafood, frozen, pantry, beverages, household, other. "
                f"Receipt category: {receipt_category}. "
                f"Item: {raw_name}"
            )
            response = client.models.generate_content(
                model="gemini-2.0-flash",
                contents=prompt,
            )
            text = (response.text or "").strip()
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0].strip()
            elif "```" in text:
                text = text.split("```")[1].split("```")[0].strip()
            parsed = json.loads(text)

            category = str(parsed.get("category", "other")).strip().lower()
            default_location = str(parsed.get("default_location", "other")).strip().lower()
            is_inventory = bool(parsed.get("is_inventory", False))
            confidence = float(parsed.get("confidence", 0.65) or 0.65)

            if default_location not in {"fridge", "pantry", "freezer", "household", "other"}:
                default_location = "other"
            if category not in {"produce", "dairy", "meat_seafood", "frozen", "pantry", "beverages", "household", "other"}:
                category = "other"

            return {
                "normalized": normalized,
                "canonical_item": normalized.title(),
                "category": category,
                "default_location": default_location,
                "is_inventory": is_inventory,
                "confidence": max(0.0, min(1.0, confidence)),
            }
        except Exception as e:
            print(f"[Inventory] Model classification fallback error: {e}")

    if receipt_category_lower in {"groceries", "food & dining", "shopping"}:
        return {
            "normalized": normalized,
            "canonical_item": normalized.title(),
            "category": "other",
            "default_location": "pantry",
            "is_inventory": True,
            "confidence": 0.70,
        }

    return {
        "normalized": normalized,
        "canonical_item": normalized.title(),
        "category": "other",
        "default_location": "other",
        "is_inventory": False,
        "confidence": 0.35,
    }

def queue_inventory_updates_from_receipt(
    receipt_id: str,
    receipt_date: str,
    store_name: str,
    overall_category: str,
    items: list[dict],
) -> dict:
    """
    Build pending inventory updates from receipt line items.
    """
    from ...sheets_sync import (
        append_inventory_pending,
        get_item_catalog_entry,
        upsert_item_catalog_entry,
    )

    created = 0
    ignored = 0
    preview = []
    seen_normalized = set()

    for idx, item in enumerate(items):
        raw_name = str(item.get("name", "")).strip()
        if not raw_name:
            ignored += 1
            continue

        normalized = normalize_inventory_item_name(raw_name)
        if not normalized or normalized in seen_normalized:
            ignored += 1
            continue
        seen_normalized.add(normalized)

        catalog_entry = get_item_catalog_entry(normalized)
        if catalog_entry:
            is_inventory = str(catalog_entry.get("Is_Inventory", "TRUE")).upper() == "TRUE"
            suggestion = {
                "normalized": normalized,
                "canonical_item": catalog_entry.get("Canonical_Item") or normalized.title(),
                "category": catalog_entry.get("Category") or "other",
                "default_location": catalog_entry.get("Default_Location") or "other",
                "is_inventory": is_inventory,
                "confidence": float(catalog_entry.get("Confidence", 0.8) or 0.8),
            }
        else:
            suggestion = _classify_inventory_item(raw_name, overall_category)
            upsert_item_catalog_entry(
                normalized=suggestion["normalized"],
                canonical_item=suggestion["canonical_item"],
                category=suggestion["category"],
                default_location=suggestion["default_location"],
                is_inventory=suggestion["is_inventory"],
                confidence=suggestion["confidence"],
                user_locked=False,
                last_seen=_inventory_timestamp(),
            )

        if not suggestion["is_inventory"]:
            ignored += 1
            continue

        pending_id = f"invp_{receipt_id.lower()}_{idx+1}"
        if append_inventory_pending(
            pending_id=pending_id,
            receipt_id=receipt_id,
            date=receipt_date,
            store=store_name,
            action="ADD",
            raw_item=raw_name,
            normalized=suggestion["normalized"],
            suggested_category=suggestion["category"],
            suggested_location=suggestion["default_location"],
            status="PENDING",
            applied_at="",
            notes=f"From receipt {receipt_id}",
        ):
            created += 1
            if len(preview) < 8:
                preview.append(f"{suggestion['canonical_item']} ({suggestion['default_location']})")

    return {
        "receipt_id": receipt_id,
        "created": created,
        "ignored": ignored,
        "preview": preview,
    }

def apply_inventory_updates_from_receipt(receipt_id: str) -> dict:
    """
    Apply pending inventory updates from one receipt into canonical Inventory sheet.
    """
    from ...sheets_sync import (
        get_inventory_pending,
        set_inventory_pending_status_by_receipt,
        upsert_inventory_item,
    )

    pending = get_inventory_pending(receipt_id=receipt_id, status="PENDING")
    if not pending:
        return {
            "message": f"No pending inventory updates for {receipt_id}.",
            "receipt_id": receipt_id,
            "applied": 0,
        }

    applied = 0
    for row in pending:
        status = row.get("Action", "ADD").upper()
        target_status = "IN_STOCK" if status == "ADD" else "IN_STOCK"
        ok = upsert_inventory_item(
            item=row.get("Raw_Item", row.get("Normalized", "")),
            normalized=row.get("Normalized", ""),
            category=row.get("Suggested_Category", "other"),
            location=row.get("Suggested_Location", "other"),
            status=target_status,
            last_bought=row.get("Date", ""),
            last_confirmed=_inventory_timestamp(),
            confidence=0.90,
            source=f"receipt:{receipt_id}",
            notes=f"Applied from pending {row.get('Pending_ID', '')}",
        )
        if ok:
            applied += 1

    set_inventory_pending_status_by_receipt(receipt_id, "APPLIED", notes="Applied by /inv ok")
    return {
        "message": f"Applied {applied} inventory update(s) from {receipt_id}.",
        "receipt_id": receipt_id,
        "applied": applied,
        "total_pending": len(pending),
    }

def skip_inventory_updates_from_receipt(receipt_id: str, reason: str = "Skipped by user") -> dict:
    """Skip all pending updates from a receipt."""
    from ...sheets_sync import set_inventory_pending_status_by_receipt

    skipped = set_inventory_pending_status_by_receipt(receipt_id, "SKIPPED", notes=reason)
    return {
        "message": f"Skipped {skipped} inventory update(s) for {receipt_id}.",
        "receipt_id": receipt_id,
        "skipped": skipped,
    }

def set_inventory_location_snapshot(location: str, items_csv: str) -> dict:
    """
    Reconcile a full inventory snapshot for one location.
    """
    from ...sheets_sync import apply_inventory_snapshot

    raw_items = [p.strip() for p in items_csv.split(",") if p.strip()]
    normalized_items = [normalize_inventory_item_name(item) for item in raw_items if normalize_inventory_item_name(item)]
    result = apply_inventory_snapshot(location=location, items=normalized_items, source="snapshot")
    result["message"] = (
        f"{location.title()} snapshot saved. "
        f"{result['upserted']} item(s) set IN_STOCK, {result['marked_out']} item(s) marked OUT."
    )
    return result

def set_inventory_item_low(item_name: str) -> dict:
    """Mark an inventory item as LOW."""
    from ...sheets_sync import mark_inventory_status

    normalized = normalize_inventory_item_name(item_name)
    if not normalized:
        return {"error": "No item provided."}
    ok = mark_inventory_status(normalized, "LOW", notes="Manual low-stock update", source="manual")
    if not ok:
        return {"error": f"Item not found in inventory: {item_name}"}
    return {"message": f"Marked '{item_name}' as LOW.", "item": normalized}

def set_inventory_item_out(item_name: str) -> dict:
    """Mark an inventory item as OUT."""
    from ...sheets_sync import mark_inventory_status

    normalized = normalize_inventory_item_name(item_name)
    if not normalized:
        return {"error": "No item provided."}
    ok = mark_inventory_status(normalized, "OUT", notes="Manual out-of-stock update", source="manual")
    if not ok:
        return {"error": f"Item not found in inventory: {item_name}"}
    return {"message": f"Marked '{item_name}' as OUT.", "item": normalized}

def _parse_inventory_timestamp(value: str) -> datetime | None:
    if not value:
        return None
    formats = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S EST"]
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None

def _inventory_timestamp() -> str:
    """Timestamp format aligned with Sheets inventory rows."""
    return datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S")

def get_inventory_location_summary(location: str, stale_days: int = INVENTORY_STALE_DAYS) -> dict:
    """
    Return canonical inventory for a location with pending and staleness context.
    """
    from ...sheets_sync import get_inventory, get_inventory_pending

    location_key = location.strip().lower()
    if not location_key:
        return {"error": "Please provide a location (fridge/pantry/freezer)."}

    active = get_inventory(location=location_key, statuses=["IN_STOCK", "LOW"])
    pending = get_inventory_pending(status="PENDING", suggested_location=location_key)

    stale_cutoff = datetime.now(EST).replace(tzinfo=None) - timedelta(days=stale_days)
    stale_count = 0
    for row in active:
        confirmed = _parse_inventory_timestamp(row.get("Last_Confirmed", ""))
        if confirmed is None or confirmed < stale_cutoff:
            stale_count += 1

    items = []
    low_items = []
    for row in active:
        label = row.get("Item", row.get("Normalized", ""))
        if row.get("Status", "").upper() == "LOW":
            low_items.append(label)
        else:
            items.append(label)

    pending_items = [row.get("Raw_Item", row.get("Normalized", "")) for row in pending[:8]]

    message_parts = [f"{location_key.title()} inventory: {len(active)} active item(s)."]
    if items:
        message_parts.append("In stock: " + ", ".join(items[:20]))
    if low_items:
        message_parts.append("Low: " + ", ".join(low_items[:10]))
    if pending_items:
        message_parts.append("Unconfirmed from receipts: " + ", ".join(pending_items))
    if stale_count > 0:
        message_parts.append(
            f"Data may be stale ({stale_count} item(s) not confirmed in {stale_days}+ days). "
            f"Refresh with: /inv have {location_key}: item1, item2"
        )
    if not active and not pending_items:
        message_parts.append(f"No {location_key} items found yet.")

    return {
        "message": "\n".join(message_parts),
        "location": location_key,
        "active_items": active,
        "pending_items": pending,
        "stale_count": stale_count,
    }

def generate_shopping_list(include_suggestions: bool = True) -> dict:
    """
    Generate a smart shopping list from inventory items.

    Finds items marked as low stock or needing replenishment.

    Args:
        include_suggestions: Include AI suggestions based on purchase history

    Returns:
        dict with shopping list organized by category
    """
    print(f"[Shopping] Generating list, suggestions: {include_suggestions}")

    try:
        # Get all inventory items
        all_memories = _get_all_memories(limit=300)

        # Filter to inventory items
        inventory_items = [
            m for m in all_memories
            if m.memory_type == MemoryType.INVENTORY
        ]

        # Find items needing restock
        shopping_list = []
        categories = {}

        for item in inventory_items:
            needs_restock = False
            category = "General"

            # Check metadata for low_stock flag
            if hasattr(item, 'metadata') and item.metadata:
                if isinstance(item.metadata, dict):
                    needs_restock = item.metadata.get('low_stock', False)
                    needs_restock = needs_restock or item.metadata.get('needs_restock', False)
                    category = item.metadata.get('category', 'General')
                elif hasattr(item.metadata, 'low_stock'):
                    needs_restock = item.metadata.low_stock
                    category = getattr(item.metadata, 'category', 'General')

            # Check entities for restock indicators
            if item.entities:
                if item.entities.get('needs_restock'):
                    needs_restock = True
                if item.entities.get('category'):
                    category = item.entities.get('category')

            # Check text for low/out of stock indicators
            text_lower = item.text.lower()
            if "low on" in text_lower or "out of" in text_lower or "need more" in text_lower or "running low" in text_lower:
                needs_restock = True

            if needs_restock:
                shopping_item = {
                    "id": item.id,
                    "item": item.text,
                    "category": category
                }
                shopping_list.append(shopping_item)

                if category not in categories:
                    categories[category] = []
                categories[category].append(item.text)

        # Generate suggestions from recent receipts
        suggestions = []
        if include_suggestions and len(shopping_list) > 0:
            # Look at recent receipt patterns
            receipts = [
                m for m in all_memories
                if hasattr(m, 'metadata') and m.metadata and
                (isinstance(m.metadata, dict) and m.metadata.get('receipt_data')) or
                (hasattr(m.metadata, 'receipt_data') and m.metadata.receipt_data)
            ]

            # Find commonly purchased items not on list
            common_stores = {}
            for r in receipts[-10:]:  # Last 10 receipts
                store = None
                if isinstance(r.metadata, dict):
                    rd = r.metadata.get('receipt_data', {})
                    store = rd.get('store') if isinstance(rd, dict) else None
                if store:
                    common_stores[store] = common_stores.get(store, 0) + 1

            if common_stores:
                top_store = max(common_stores, key=common_stores.get)
                suggestions.append(f"You frequently shop at {top_store}")

        # Format response
        if not shopping_list:
            return {
                "message": "Your shopping list is empty! All inventory items are well-stocked.",
                "items": [],
                "by_category": {},
                "total_items": 0
            }

        return {
            "message": f"Shopping List: {len(shopping_list)} item(s) needed",
            "items": shopping_list,
            "by_category": categories,
            "total_items": len(shopping_list),
            "suggestions": suggestions if suggestions else None
        }

    except Exception as e:
        print(f"[Shopping] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "items": []}
