"""
Tests for Merchant Category Auto-Learning

Covers: normalization, lookup, application, mapping updates.
"""

import pytest
from src.merchant_categories import (
    normalize_merchant_name,
    lookup_merchant_category,
    apply_merchant_categories,
    update_merchant_mapping_batch,
    get_merchant_category_mapping,
    _fuzzy_match_score,
    clear_merchant_mapping_store,
    get_merchant_mapping_store,
)


@pytest.fixture(autouse=True)
def _clean_mapping():
    """Clear merchant mapping store before and after each test."""
    clear_merchant_mapping_store()
    yield
    clear_merchant_mapping_store()


# =============================================================================
# normalize_merchant_name
# =============================================================================

class TestNormalizeMerchantName:
    def test_empty_input(self):
        assert normalize_merchant_name("") == ""
        assert normalize_merchant_name(None) == ""

    def test_basic_cleanup(self):
        assert normalize_merchant_name("UBER EATS") == "uber eats"

    def test_strips_store_numbers(self):
        result = normalize_merchant_name("LOBLAWS #0456 TORONTO ON")
        assert "#" not in result
        assert "0456" not in result
        assert "loblaws" in result

    def test_strips_amazon_codes(self):
        result = normalize_merchant_name("AMAZON.COM*1A2B3C SEATTLE WA")
        assert "amazon" in result
        assert "1a2b3c" not in result
        # State abbreviation "WA" stripped, city may remain (acceptable for fuzzy matching)
        assert "wa" not in result.split()

    def test_strips_state_abbreviation(self):
        result = normalize_merchant_name("TARGET STORE AUSTIN TX")
        # TX at the end should be stripped
        assert result.endswith("austin") or "tx" not in result

    def test_strips_corp_suffixes(self):
        result = normalize_merchant_name("COSTCO INC")
        assert "inc" not in result
        assert "costco" in result

    def test_dots_to_spaces(self):
        result = normalize_merchant_name("AMAZON.COM")
        assert "." not in result
        assert "amazon" in result

    def test_whitespace_normalized(self):
        result = normalize_merchant_name("  UBER   EATS  ")
        assert result == "uber eats"

    def test_zip_code_stripped(self):
        result = normalize_merchant_name("STORE NAME 90210")
        assert "90210" not in result


# =============================================================================
# _fuzzy_match_score
# =============================================================================

class TestFuzzyMatchScore:
    def test_exact_match(self):
        assert _fuzzy_match_score("uber eats", "uber eats") == 1.0

    def test_empty_strings(self):
        assert _fuzzy_match_score("", "hello") == 0.0
        assert _fuzzy_match_score("hello", "") == 0.0

    def test_containment(self):
        score = _fuzzy_match_score("uber", "uber eats delivery")
        assert score == 0.85

    def test_completely_different(self):
        score = _fuzzy_match_score("xyz", "abc")
        assert score < 0.5

    def test_case_insensitive(self):
        assert _fuzzy_match_score("UBER", "uber") == 1.0

    def test_similar_names(self):
        score = _fuzzy_match_score("loblaws", "loblaw")
        assert score > 0.7


# =============================================================================
# lookup_merchant_category
# =============================================================================

class TestLookupMerchantCategory:
    def test_empty_mapping(self):
        assert lookup_merchant_category("uber eats", {}) is None

    def test_empty_description(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        assert lookup_merchant_category("", mapping) is None

    def test_exact_match(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        assert lookup_merchant_category("UBER EATS", mapping) == "Food & Dining"

    def test_fuzzy_match(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        result = lookup_merchant_category("UBER EATS #12345", mapping)
        assert result == "Food & Dining"

    def test_no_match_below_threshold(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        result = lookup_merchant_category("completely different merchant", mapping, threshold=0.90)
        assert result is None


# =============================================================================
# apply_merchant_categories (immutability)
# =============================================================================

class TestApplyMerchantCategories:
    def test_empty_transactions(self):
        result = apply_merchant_categories([], {})
        assert result == []

    def test_empty_mapping_returns_copies(self):
        txs = [{"description": "Uber Eats", "category": "Other"}]
        result = apply_merchant_categories(txs, {})
        assert len(result) == 1
        assert result[0]["category"] == "Other"
        # Verify it's a copy, not the same object
        assert result[0] is not txs[0]

    def test_overrides_category(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        txs = [{"description": "UBER EATS", "category": "Other"}]
        result = apply_merchant_categories(txs, mapping)
        assert result[0]["category"] == "Food & Dining"

    def test_does_not_mutate_input(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        txs = [{"description": "UBER EATS", "category": "Other"}]
        apply_merchant_categories(txs, mapping)
        # Original should be unchanged
        assert txs[0]["category"] == "Other"

    def test_keeps_original_when_no_match(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""}}
        txs = [{"description": "RANDOM STORE XYZ", "category": "Shopping"}]
        result = apply_merchant_categories(txs, mapping)
        assert result[0]["category"] == "Shopping"

    def test_mixed_batch(self):
        mapping = {
            "uber eats": {"category": "Food & Dining", "frequency": 5, "last_seen": ""},
            "costco": {"category": "Groceries", "frequency": 3, "last_seen": ""},
        }
        txs = [
            {"description": "UBER EATS", "category": "Other"},
            {"description": "RANDOM STORE", "category": "Shopping"},
            {"description": "COSTCO", "category": "Other"},
        ]
        result = apply_merchant_categories(txs, mapping)
        assert result[0]["category"] == "Food & Dining"
        assert result[1]["category"] == "Shopping"
        assert result[2]["category"] == "Groceries"


# =============================================================================
# update_merchant_mapping_batch
# =============================================================================

class TestUpdateMerchantMappingBatch:
    def test_adds_new_merchants(self):
        mapping = {}
        txs = [
            {"description": "UBER EATS", "category": "Food & Dining"},
            {"description": "COSTCO", "category": "Groceries"},
        ]
        new_count = update_merchant_mapping_batch(txs, mapping)
        assert new_count == 2

        store = get_merchant_mapping_store()
        assert len(store) == 2

    def test_increments_frequency_for_existing(self):
        mapping = {"uber eats": {"category": "Food & Dining", "frequency": 3, "last_seen": "2026-01-01"}}
        # Seed the memory store
        from src.merchant_categories import _merchant_mapping_store
        _merchant_mapping_store.append({
            "Merchant_Name": "uber eats",
            "Category": "Food & Dining",
            "Frequency": "3",
            "Last_Seen": "2026-01-01",
        })

        txs = [{"description": "UBER EATS", "category": "Food & Dining"}]
        new_count = update_merchant_mapping_batch(txs, mapping)
        assert new_count == 0  # No new merchants

        store = get_merchant_mapping_store()
        entry = next(e for e in store if e["Merchant_Name"] == "uber eats")
        assert int(entry["Frequency"]) == 4  # 3 + 1

    def test_preserves_user_corrected_category(self):
        """When user corrects category in sheet, mapping update should keep it."""
        mapping = {"uber eats": {"category": "Restaurants", "frequency": 5, "last_seen": "2026-01-01"}}
        from src.merchant_categories import _merchant_mapping_store
        _merchant_mapping_store.append({
            "Merchant_Name": "uber eats",
            "Category": "Restaurants",  # User corrected from Food & Dining
            "Frequency": "5",
            "Last_Seen": "2026-01-01",
        })

        txs = [{"description": "UBER EATS", "category": "Food & Dining"}]
        update_merchant_mapping_batch(txs, mapping)

        store = get_merchant_mapping_store()
        entry = next(e for e in store if e["Merchant_Name"] == "uber eats")
        # Should keep "Restaurants" (user correction), not revert to "Food & Dining"
        assert entry["Category"] == "Restaurants"

    def test_empty_transactions(self):
        result = update_merchant_mapping_batch([], {})
        assert result == 0

    def test_deduplicates_within_batch(self):
        mapping = {}
        txs = [
            {"description": "UBER EATS", "category": "Food & Dining"},
            {"description": "UBER EATS", "category": "Food & Dining"},
            {"description": "UBER EATS", "category": "Food & Dining"},
        ]
        new_count = update_merchant_mapping_batch(txs, mapping)
        assert new_count == 1  # Only 1 new merchant

        store = get_merchant_mapping_store()
        entry = next(e for e in store if "uber" in e["Merchant_Name"])
        assert int(entry["Frequency"]) == 3


# =============================================================================
# get_merchant_category_mapping (dev mode)
# =============================================================================

class TestGetMerchantCategoryMapping:
    def test_empty_store(self):
        mapping = get_merchant_category_mapping()
        assert mapping == {}

    def test_returns_mapping_from_store(self):
        from src.merchant_categories import _merchant_mapping_store
        _merchant_mapping_store.append({
            "Merchant_Name": "uber eats",
            "Category": "Food & Dining",
            "Frequency": "5",
            "Last_Seen": "2026-01-15",
        })

        mapping = get_merchant_category_mapping()
        assert "uber eats" in mapping
        assert mapping["uber eats"]["category"] == "Food & Dining"
        assert mapping["uber eats"]["frequency"] == 5
