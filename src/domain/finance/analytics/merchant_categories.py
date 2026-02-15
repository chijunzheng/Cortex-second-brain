"""
Merchant Category Auto-Learning

Maintains a merchant-to-category mapping that learns from processed statements.
Users can override by editing the _Merchant_Categories sheet directly.

Architecture:
- _Merchant_Categories sheet stores merchant -> category mappings
- On each statement upload, new merchants are learned automatically
- User corrections in the sheet take priority over learned categories
"""

import os
import re
from datetime import datetime, timezone, timedelta

# EST timezone (UTC-5)
_EST = timezone(timedelta(hours=-5))

_USE_REAL_SHEETS = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_SPREADSHEET_ID = os.environ.get("CORTEX_SPREADSHEET_ID", "")

# In-memory store for development/testing
_merchant_mapping_store: list[dict] = []

# Sheet name constant (also defined in sheets_sync.py)
MERCHANT_CATEGORIES_SHEET = "_Merchant_Categories"


# =============================================================================
# Merchant Name Normalization
# =============================================================================

# Common suffixes/noise to strip from merchant descriptions
_NOISE_PATTERNS = [
    r"\s*#\d+",           # Store numbers: #123
    r"\s*\d{5,}",         # Long digit sequences (reference/auth codes)
    r"\s+[A-Z]{2}\s*$",   # State abbreviations at end: CA, ON, NY
    r"\s+\d{5}(-\d{4})?$",  # ZIP codes
    r"\s*\*[\w]+",        # Amazon-style codes: *1A2B3C
    r"\s+-\s+.{1,15}$",   # Short trailing location: - SEATTLE WA
    r"\s+SQ\s*\*",        # Square payment prefix
    r"\s+TST\s*\*",       # Toast POS prefix
    r"\s+PP\s*\*",        # PayPal prefix
]

_NOISE_COMPILED = [re.compile(p, re.IGNORECASE) for p in _NOISE_PATTERNS]

# Words to remove entirely
_STRIP_WORDS = {"inc", "llc", "ltd", "corp", "co", "www", "com"}


def normalize_merchant_name(raw_description: str) -> str:
    """
    Normalize a raw transaction description into a clean merchant name.

    Strips location suffixes, reference codes, state abbreviations, and
    common noise from raw CC/bank descriptions.

    Examples:
        "AMAZON.COM*1A2B3C SEATTLE WA" -> "amazon"
        "UBER EATS   #12345" -> "uber eats"
        "LOBLAWS #0456 TORONTO ON" -> "loblaws"

    Args:
        raw_description: Raw merchant name from statement

    Returns:
        Lowercase, cleaned merchant name
    """
    if not raw_description:
        return ""

    name = raw_description.strip().lower()

    # Replace dots with spaces (AMAZON.COM -> AMAZON COM)
    name = name.replace(".", " ")

    # Apply noise pattern removal
    for pattern in _NOISE_COMPILED:
        name = pattern.sub("", name)

    # Remove strip words
    words = name.split()
    words = [w for w in words if w not in _STRIP_WORDS]
    name = " ".join(words)

    # Collapse whitespace and strip
    name = " ".join(name.split()).strip()

    return name


# =============================================================================
# Fuzzy Matching (local copy to avoid circular import with cortex_agent)
# =============================================================================

def _fuzzy_match_score(s1: str, s2: str) -> float:
    """
    Calculate similarity score between two strings (0.0 to 1.0).

    Uses character-pair Jaccard similarity, suitable for merchant names.
    """
    if not s1 or not s2:
        return 0.0

    s1 = s1.lower().strip()
    s2 = s2.lower().strip()

    if s1 == s2:
        return 1.0

    # Check containment
    if s1 in s2 or s2 in s1:
        return 0.85

    # Character bigram Jaccard
    def _bigrams(s):
        return set(s[i:i + 2] for i in range(len(s) - 1)) if len(s) > 1 else {s}

    pairs1 = _bigrams(s1)
    pairs2 = _bigrams(s2)

    if not pairs1 or not pairs2:
        return 0.0

    intersection = len(pairs1 & pairs2)
    union = len(pairs1 | pairs2)

    return intersection / union if union > 0 else 0.0


# =============================================================================
# Mapping Lookup
# =============================================================================

def get_merchant_category_mapping() -> dict[str, dict]:
    """
    Load the full merchant-to-category mapping from the sheet.

    Returns:
        Dict keyed by normalized merchant name, values are
        {"category": str, "frequency": int, "last_seen": str}
    """
    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        return _load_mapping_from_sheets()

    # Development: use in-memory store
    mapping = {}
    for entry in _merchant_mapping_store:
        name = entry.get("Merchant_Name", "").lower().strip()
        if name:
            mapping[name] = {
                "category": entry.get("Category", "Other"),
                "frequency": int(entry.get("Frequency", 1)),
                "last_seen": entry.get("Last_Seen", ""),
            }
    return mapping


def _load_mapping_from_sheets() -> dict[str, dict]:
    """Load merchant mapping from the _Merchant_Categories sheet."""
    from ....sheets_sync import _get_sheets_service, _SPREADSHEET_ID as SHEET_ID

    mapping = {}
    try:
        service = _get_sheets_service()
        if not service:
            return mapping

        result = service.spreadsheets().values().get(
            spreadsheetId=SHEET_ID,
            range=f"{MERCHANT_CATEGORIES_SHEET}!A2:D"
        ).execute()

        rows = result.get("values", [])
        for row in rows:
            while len(row) < 4:
                row.append("")
            name = row[0].lower().strip()
            if name:
                mapping[name] = {
                    "category": row[1] or "Other",
                    "frequency": int(row[2]) if row[2] else 1,
                    "last_seen": row[3] or "",
                }
    except Exception as e:
        print(f"[MerchantCategories] Error loading mapping: {e}")

    return mapping


def lookup_merchant_category(
    description: str,
    mapping: dict[str, dict],
    threshold: float = 0.80
) -> str | None:
    """
    Look up the category for a transaction description.

    Strategy:
    1. Exact match on normalized name (fast path)
    2. Fuzzy match against all known merchants (fallback)

    Args:
        description: Raw transaction description
        mapping: Merchant-to-category mapping from get_merchant_category_mapping()
        threshold: Minimum fuzzy match score (0.0-1.0)

    Returns:
        Category string if found, None otherwise
    """
    if not description or not mapping:
        return None

    normalized = normalize_merchant_name(description)
    if not normalized:
        return None

    # Exact match (fastest)
    if normalized in mapping:
        return mapping[normalized]["category"]

    # Fuzzy match against all merchants
    best_score = 0.0
    best_category = None

    for merchant_name, info in mapping.items():
        score = _fuzzy_match_score(normalized, merchant_name)
        if score > best_score and score >= threshold:
            best_score = score
            best_category = info["category"]

    return best_category


# =============================================================================
# Apply Categories to Transactions (Immutable)
# =============================================================================

def apply_merchant_categories(
    transactions: list[dict],
    mapping: dict[str, dict],
    threshold: float = 0.80
) -> list[dict]:
    """
    Apply learned merchant categories to a batch of transactions.

    Returns a NEW list with category overrides applied — does NOT mutate input.
    Only overrides if a match is found in the mapping; otherwise keeps original.

    Args:
        transactions: List of transaction dicts (with "description" and "category" keys)
        mapping: Merchant-to-category mapping
        threshold: Minimum fuzzy match score

    Returns:
        New list of transaction dicts with categories overridden where applicable
    """
    if not mapping:
        return [{**tx} for tx in transactions]

    result = []
    overrides = 0

    for tx in transactions:
        desc = tx.get("description", "")
        learned = lookup_merchant_category(desc, mapping, threshold)

        if learned and learned != tx.get("category"):
            # Override category with learned mapping
            result.append({**tx, "category": learned})
            overrides += 1
        else:
            result.append({**tx})

    if overrides:
        print(f"[MerchantCategories] Applied {overrides} category overrides from mapping")

    return result


# =============================================================================
# Update Mapping After Processing
# =============================================================================

def update_merchant_mapping_batch(
    transactions: list[dict],
    mapping: dict[str, dict]
) -> int:
    """
    Update the merchant-to-category mapping sheet with new merchants.

    For each transaction:
    - If merchant already in mapping: increment frequency, update last_seen
    - If new merchant: add to mapping

    Args:
        transactions: Processed transactions (with final categories applied)
        mapping: Current mapping (will be used to determine new vs. existing)

    Returns:
        Number of new merchants added to the mapping
    """
    now_str = datetime.now(_EST).strftime("%Y-%m-%d")

    updates = {}  # normalized_name -> {"category": str, "frequency": int, "last_seen": str}
    new_count = 0

    for tx in transactions:
        desc = tx.get("description", "")
        category = tx.get("category", "Other")
        normalized = normalize_merchant_name(desc)

        if not normalized:
            continue

        if normalized in mapping:
            # Existing merchant — increment frequency, update date
            existing = mapping[normalized]
            updates[normalized] = {
                "category": existing["category"],  # Keep user-corrected category
                "frequency": existing["frequency"] + 1,
                "last_seen": now_str,
            }
        elif normalized in updates:
            # Already seen in this batch
            updates[normalized]["frequency"] += 1
            updates[normalized]["last_seen"] = now_str
        else:
            # New merchant
            updates[normalized] = {
                "category": category,
                "frequency": 1,
                "last_seen": now_str,
            }
            new_count += 1

    if not updates:
        return 0

    if _USE_REAL_SHEETS and _SPREADSHEET_ID:
        _write_mapping_updates_to_sheets(updates, mapping)
    else:
        _write_mapping_updates_to_memory(updates, mapping)

    print(f"[MerchantCategories] Updated mapping: {new_count} new, {len(updates) - new_count} existing")
    return new_count


def _write_mapping_updates_to_memory(
    updates: dict[str, dict],
    existing_mapping: dict[str, dict]
) -> None:
    """Write mapping updates to in-memory store (dev/test)."""
    global _merchant_mapping_store

    for name, info in updates.items():
        # Check if already in store
        found = False
        for entry in _merchant_mapping_store:
            if entry.get("Merchant_Name", "").lower().strip() == name:
                entry["Frequency"] = str(info["frequency"])
                entry["Last_Seen"] = info["last_seen"]
                # Don't overwrite Category — keep user corrections
                found = True
                break

        if not found:
            _merchant_mapping_store.append({
                "Merchant_Name": name,
                "Category": info["category"],
                "Frequency": str(info["frequency"]),
                "Last_Seen": info["last_seen"],
            })


def _write_mapping_updates_to_sheets(
    updates: dict[str, dict],
    existing_mapping: dict[str, dict]
) -> None:
    """Write mapping updates to _Merchant_Categories sheet."""
    from ....sheets_sync import _get_sheets_service, _SPREADSHEET_ID as SHEET_ID

    try:
        service = _get_sheets_service()
        if not service:
            return

        # Read current sheet data to find row indices for updates
        result = service.spreadsheets().values().get(
            spreadsheetId=SHEET_ID,
            range=f"{MERCHANT_CATEGORIES_SHEET}!A2:D"
        ).execute()

        rows = result.get("values", [])
        row_map = {}  # name -> row_number (1-indexed)
        for i, row in enumerate(rows):
            if row:
                row_map[row[0].lower().strip()] = i + 2  # +2 for header and 1-indexing

        # Separate into updates (existing rows) and new rows
        update_requests = []
        new_rows = []

        for name, info in updates.items():
            if name in row_map:
                # Update existing row (only frequency and last_seen, preserve category)
                row_num = row_map[name]
                update_requests.append({
                    "range": f"{MERCHANT_CATEGORIES_SHEET}!C{row_num}:D{row_num}",
                    "values": [[str(info["frequency"]), info["last_seen"]]]
                })
            else:
                # New row
                new_rows.append([
                    name,
                    info["category"],
                    str(info["frequency"]),
                    info["last_seen"],
                ])

        # Batch update existing rows
        if update_requests:
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=SHEET_ID,
                body={
                    "valueInputOption": "RAW",
                    "data": update_requests,
                }
            ).execute()

        # Append new rows
        if new_rows:
            service.spreadsheets().values().append(
                spreadsheetId=SHEET_ID,
                range=f"{MERCHANT_CATEGORIES_SHEET}!A:D",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": new_rows}
            ).execute()

    except Exception as e:
        print(f"[MerchantCategories] Error writing mapping: {e}")


# =============================================================================
# Sheet Setup
# =============================================================================

def ensure_merchant_categories_sheet() -> bool:
    """
    Create _Merchant_Categories sheet with headers if it doesn't exist.

    Called during spreadsheet setup. Idempotent.

    Returns:
        True if sheet exists or was created
    """
    if not _USE_REAL_SHEETS or not _SPREADSHEET_ID:
        return True

    from ....sheets_sync import _get_sheets_service, _SPREADSHEET_ID as SHEET_ID

    try:
        service = _get_sheets_service()
        if not service:
            return False

        # Check if sheet exists
        spreadsheet = service.spreadsheets().get(
            spreadsheetId=SHEET_ID
        ).execute()

        existing = {
            sheet["properties"]["title"]
            for sheet in spreadsheet.get("sheets", [])
        }

        if MERCHANT_CATEGORIES_SHEET in existing:
            return True

        # Create the sheet
        service.spreadsheets().batchUpdate(
            spreadsheetId=SHEET_ID,
            body={
                "requests": [{
                    "addSheet": {
                        "properties": {"title": MERCHANT_CATEGORIES_SHEET}
                    }
                }]
            }
        ).execute()

        # Add headers
        service.spreadsheets().values().update(
            spreadsheetId=SHEET_ID,
            range=f"{MERCHANT_CATEGORIES_SHEET}!A1:D1",
            valueInputOption="RAW",
            body={"values": [["Merchant_Name", "Category", "Frequency", "Last_Seen"]]}
        ).execute()

        print(f"[MerchantCategories] Created {MERCHANT_CATEGORIES_SHEET} sheet")
        return True

    except Exception as e:
        print(f"[MerchantCategories] Error creating sheet: {e}")
        return False


# =============================================================================
# Test Utilities
# =============================================================================

def get_merchant_mapping_store() -> list[dict]:
    """Get the in-memory merchant mapping store (for testing)."""
    return _merchant_mapping_store


def clear_merchant_mapping_store() -> None:
    """Clear the in-memory merchant mapping store (for testing)."""
    global _merchant_mapping_store
    _merchant_mapping_store = []
