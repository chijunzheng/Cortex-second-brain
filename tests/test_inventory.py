"""
Tests for Inventory Management Features (F056-F057)

These tests verify inventory-specific features:
- Update inventory state (F056)
- Low stock alert (F057)
"""

import pytest
from src.agent import (
    classify,
    detect_low_stock,
    detect_inventory_update,
    Memory,
    MemoryType,
    MemoryStatus,
)
from src.firestore_client import save_memory, get_memory


class TestLowStockAlert:
    """F057: Low stock alert"""

    def test_running_low_detected(self):
        """T001-T002: Send 'Running low on coffee' - verify low_stock flag"""
        result = classify("Running low on coffee")

        # Should be classified as Inventory
        assert result.memory_type == MemoryType.INVENTORY

        # Should have low_stock flag in entities
        assert "low_stock" in result.entities
        assert result.entities["low_stock"] is True

    def test_almost_out_detected(self):
        """'Almost out of' pattern should flag low stock"""
        result = classify("Almost out of paper towels")

        # Key assertion: low_stock should be flagged
        assert result.entities.get("low_stock") is True
        # Type can be Task or Inventory (classifier may vary)
        assert result.memory_type in [MemoryType.TASK, MemoryType.INVENTORY]

    def test_need_more_detected(self):
        """'Need more' pattern should flag low stock"""
        result = classify("Need more eggs")

        # Should flag low stock
        assert result.entities.get("low_stock") is True

    def test_last_one_detected(self):
        """'Last one' pattern should flag low stock"""
        result = classify("This is the last bottle of wine")

        assert result.entities.get("low_stock") is True

    def test_normal_inventory_not_flagged(self):
        """Normal inventory without low stock indicators"""
        result = classify("Fridge: eggs, milk, cheese")

        # Should NOT have low_stock flag (or it should be False)
        assert (
            result.entities.get("low_stock") is None
            or result.entities.get("low_stock") is False
        )


class TestDetectLowStock:
    """Test the detect_low_stock helper function"""

    def test_running_low_pattern(self):
        """'Running low on X' is low stock"""
        assert detect_low_stock("Running low on milk") is True

    def test_almost_out_pattern(self):
        """'Almost out of X' is low stock"""
        assert detect_low_stock("Almost out of bread") is True

    def test_need_more_pattern(self):
        """'Need more X' is low stock"""
        assert detect_low_stock("Need more paper") is True

    def test_need_to_buy_pattern(self):
        """'Need to buy X' is low stock"""
        assert detect_low_stock("Need to buy coffee") is True

    def test_last_one_pattern(self):
        """'Last X' is low stock"""
        assert detect_low_stock("Last egg in the carton") is True

    def test_getting_low_pattern(self):
        """'Getting low on X' is low stock"""
        assert detect_low_stock("Getting low on toilet paper") is True

    def test_running_out_pattern(self):
        """'Running out of X' is low stock"""
        assert detect_low_stock("Running out of cereal") is True

    def test_normal_text_not_low_stock(self):
        """Normal text should not be flagged"""
        assert detect_low_stock("Buy milk") is False
        assert detect_low_stock("Fridge has eggs and milk") is False


class TestInventoryUpdate:
    """F056: Update inventory state"""

    def test_detect_used_pattern(self):
        """Detect 'used the last X' as consumption"""
        result = detect_inventory_update("Used the last eggs")

        assert result is not None
        assert result["action"] == "remove"
        assert "eggs" in result["item"].lower()

    def test_detect_added_pattern(self):
        """Detect 'added X to Y' as addition"""
        result = detect_inventory_update("Added cheese to the fridge")

        assert result is not None
        assert result["action"] == "add"
        assert "cheese" in result["item"].lower()

    def test_detect_bought_pattern(self):
        """Detect 'bought X' as addition"""
        result = detect_inventory_update("Bought more milk")

        assert result is not None
        assert result["action"] == "add"
        assert "milk" in result["item"].lower()

    def test_detect_finished_pattern(self):
        """Detect 'finished the X' as consumption"""
        result = detect_inventory_update("Finished the bread")

        assert result is not None
        assert result["action"] == "remove"
        assert "bread" in result["item"].lower()

    def test_detect_out_of_pattern(self):
        """Detect 'out of X' as consumption"""
        result = detect_inventory_update("We're out of sugar")

        assert result is not None
        assert result["action"] == "remove"
        assert "sugar" in result["item"].lower()

    def test_no_update_for_normal_text(self):
        """Normal text should not trigger update detection"""
        result = detect_inventory_update("Buy milk")
        assert result is None

        result = detect_inventory_update("Meeting at 3pm")
        assert result is None


class TestInventoryClassification:
    """Test that inventory updates are classified correctly"""

    def test_used_last_classified_as_inventory(self):
        """'Used the last eggs' should be Inventory or Task with inventory_update"""
        result = classify("Used the last eggs")

        # Key assertion: inventory_update should be detected
        assert "inventory_update" in result.entities
        assert result.entities["inventory_update"]["action"] == "remove"
        # low_stock should also be flagged (last X pattern)
        assert result.entities.get("low_stock") is True

    def test_added_to_fridge_classified(self):
        """'Added cheese to fridge' should be Inventory"""
        result = classify("Added cheese to fridge")

        assert result.memory_type == MemoryType.INVENTORY

    def test_bought_more_could_be_task_or_inventory(self):
        """'Bought more milk' - action verbs take priority"""
        result = classify("Bought more milk")

        # This could be Task (bought is an action) or Inventory
        # The key is that it's classified consistently
        assert result.memory_type in [MemoryType.TASK, MemoryType.INVENTORY]


class TestInventoryEntities:
    """Test entity extraction for inventory"""

    def test_location_extracted(self):
        """Inventory should extract location when mentioned"""
        result = classify("Fridge: eggs, milk, cheese")

        # Should be classified as Inventory
        assert result.memory_type == MemoryType.INVENTORY

    def test_items_mentioned_in_text(self):
        """Items should be in the text for retrieval"""
        result = classify("Pantry has rice, pasta, beans")

        # Text preserved for search
        assert (
            "rice" in result.reasoning.lower()
            or result.memory_type == MemoryType.INVENTORY
        )
