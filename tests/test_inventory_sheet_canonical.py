"""
Tests for sheet-canonical inventory workflows.
"""

from src.cortex_agent import (
    apply_inventory_updates_from_receipt,
    get_inventory_location_summary,
    normalize_inventory_item_name,
    queue_inventory_updates_from_receipt,
    set_inventory_item_low,
    set_inventory_location_snapshot,
)
from src.kitchen_digest import generate_kitchen_digest, format_kitchen_digest_telegram
from src.sheets_sync import (
    append_inventory_pending,
    append_transaction,
    get_inventory,
    get_inventory_item,
    get_inventory_pending,
    get_item_catalog_entry,
    set_inventory_pending_status_by_receipt,
    upsert_inventory_item,
)


class TestInventoryNormalization:
    def test_normalize_inventory_item_name(self):
        assert normalize_inventory_item_name("MILK 2L") == "milk"
        assert normalize_inventory_item_name("Paper Towel (12 CT)") == "paper towel"


class TestReceiptToPendingQueue:
    def test_known_grocery_items_create_pending_rows(self):
        result = queue_inventory_updates_from_receipt(
            receipt_id="RCP_TEST_1",
            receipt_date="2026-02-14",
            store_name="Costco",
            overall_category="Groceries",
            items=[
                {"name": "MILK 2L", "line_total": "$4.99"},
                {"name": "EGGS LARGE", "line_total": "$5.99"},
            ],
        )

        assert result["created"] >= 2
        pending = get_inventory_pending(receipt_id="RCP_TEST_1", status="PENDING")
        assert len(pending) >= 2
        assert any(row["Suggested_Location"] == "fridge" for row in pending)

    def test_unknown_item_catalog_entry_reused(self):
        first = queue_inventory_updates_from_receipt(
            receipt_id="RCP_TEST_2A",
            receipt_date="2026-02-14",
            store_name="Test",
            overall_category="Groceries",
            items=[{"name": "DRAGONFRUIT CHIPS"}],
        )
        assert first["created"] == 1

        catalog = get_item_catalog_entry("dragonfruit chips")
        assert catalog is not None
        assert catalog["Normalized"] == "dragonfruit chips"

        second = queue_inventory_updates_from_receipt(
            receipt_id="RCP_TEST_2B",
            receipt_date="2026-02-14",
            store_name="Test",
            overall_category="Groceries",
            items=[{"name": "DRAGONFRUIT CHIPS"}],
        )
        assert second["created"] == 1
        pending = get_inventory_pending(receipt_id="RCP_TEST_2B", status="PENDING")
        assert pending[0]["Normalized"] == "dragonfruit chips"


class TestPendingApplyFlow:
    def test_inv_ok_applies_pending_and_marks_applied(self):
        append_inventory_pending(
            pending_id="invp_test_1",
            receipt_id="RCP_APPLY_1",
            date="2026-02-14",
            store="Costco",
            action="ADD",
            raw_item="Milk",
            normalized="milk",
            suggested_category="dairy",
            suggested_location="fridge",
            status="PENDING",
        )

        result = apply_inventory_updates_from_receipt("RCP_APPLY_1")
        assert result["applied"] == 1

        inventory_item = get_inventory_item("milk")
        assert inventory_item is not None
        assert inventory_item["Status"] == "IN_STOCK"
        pending = get_inventory_pending(receipt_id="RCP_APPLY_1")
        assert pending[0]["Status"] == "APPLIED"

    def test_skip_marks_rows_skipped(self):
        append_inventory_pending(
            pending_id="invp_test_2",
            receipt_id="RCP_SKIP_1",
            date="2026-02-14",
            store="Store",
            action="ADD",
            raw_item="Bread",
            normalized="bread",
            suggested_category="pantry",
            suggested_location="pantry",
            status="PENDING",
        )
        updated = set_inventory_pending_status_by_receipt("RCP_SKIP_1", "SKIPPED", notes="Skipped by test")
        assert updated == 1
        pending = get_inventory_pending(receipt_id="RCP_SKIP_1")
        assert pending[0]["Status"] == "SKIPPED"


class TestSnapshotAndQuery:
    def test_snapshot_reconciliation_marks_missing_in_stock_as_out(self):
        upsert_inventory_item(
            item="Eggs",
            normalized="eggs",
            category="dairy",
            location="fridge",
            status="IN_STOCK",
            last_confirmed="2026-02-14 10:00:00",
            source="seed",
        )
        upsert_inventory_item(
            item="Milk",
            normalized="milk",
            category="dairy",
            location="fridge",
            status="IN_STOCK",
            last_confirmed="2026-02-14 10:00:00",
            source="seed",
        )

        result = set_inventory_location_snapshot("fridge", "eggs")
        assert result["marked_out"] == 1

        rows = get_inventory(location="fridge")
        by_key = {r["Normalized"]: r for r in rows}
        assert by_key["eggs"]["Status"] == "IN_STOCK"
        assert by_key["milk"]["Status"] == "OUT"

    def test_fridge_query_includes_pending_and_stale_warning(self):
        upsert_inventory_item(
            item="Eggs",
            normalized="eggs",
            category="dairy",
            location="fridge",
            status="IN_STOCK",
            last_confirmed="2026-01-01 00:00:00",
            source="seed",
        )
        append_inventory_pending(
            pending_id="invp_test_3",
            receipt_id="RCP_FRIDGE_1",
            date="2026-02-14",
            store="Store",
            action="ADD",
            raw_item="Yogurt",
            normalized="yogurt",
            suggested_category="dairy",
            suggested_location="fridge",
            status="PENDING",
        )

        summary = get_inventory_location_summary("fridge", stale_days=7)
        message = summary["message"]
        assert "Unconfirmed from receipts" in message
        assert "Data may be stale" in message

    def test_mark_item_low(self):
        upsert_inventory_item(
            item="Coffee",
            normalized="coffee",
            category="beverages",
            location="pantry",
            status="IN_STOCK",
            source="seed",
        )
        result = set_inventory_item_low("coffee")
        assert "Marked" in result["message"]
        row = get_inventory_item("coffee")
        assert row["Status"] == "LOW"


class TestKitchenDigest:
    def test_digest_surfaces_low_out_stale_and_nudge(self):
        upsert_inventory_item(
            item="Coffee",
            normalized="coffee",
            category="beverages",
            location="pantry",
            status="LOW",
            last_confirmed="2026-01-01 00:00:00",
            source="seed",
        )
        upsert_inventory_item(
            item="Eggs",
            normalized="eggs",
            category="dairy",
            location="fridge",
            status="OUT",
            last_confirmed="2026-01-01 00:00:00",
            source="seed",
        )
        append_transaction(
            date="2026-02-14",
            description="Costco Grocery",
            amount=-120.00,
            category="Groceries",
            source="CC",
            account="TestCard",
            tags="",
            receipt_link="",
            matched=False,
            notes="test",
        )

        digest = generate_kitchen_digest()
        text = format_kitchen_digest_telegram(digest)

        assert "Low / Out by location" in text
        assert "Stale locations to refresh" in text
        assert "Nudge: Grocery charges" in text
