"""
Transaction normalization utilities.

The unified convention used across Cortex:
- Expenses/charges are negative
- Income/credits/refunds are positive

Some statement sources (notably credit card statements) may encode charges as
positive numbers. This module normalizes amounts before they are persisted to
Sheets/Firestore so downstream summaries remain consistent.
"""

from __future__ import annotations

import re
from typing import Tuple

_CC_PAYMENT_RE = re.compile(
    r"\b(payment|paymt|pymt|autopay|auto\s*pay)\b|\bthank you\b",
    re.IGNORECASE,
)

_CC_CREDIT_RE = re.compile(
    r"\b(refund|credit|reversal|return|chargeback|dispute|adjustment|rebate|statement\s+credit|cash\s*back|cashback)\b",
    re.IGNORECASE,
)


def normalize_credit_card_amount(amount: float, description: str) -> Tuple[float, bool]:
    """
    Normalize a credit card statement amount to the unified convention.

    Returns:
        (normalized_amount, skip)

    Notes:
    - CC charges/purchases become negative.
    - CC credits/refunds become positive.
    - CC payments (paying off the card) are transfers and should be skipped to
      avoid double-counting with the corresponding bank transaction.
    """
    desc = description or ""

    if _CC_PAYMENT_RE.search(desc):
        return (0.0, True)

    # Prefer description-based credit detection (more reliable than sign alone).
    if _CC_CREDIT_RE.search(desc):
        return (abs(float(amount)), False)

    # Gemini prompt convention: negative = credit/refund, positive = charge.
    if float(amount) < 0:
        return (abs(float(amount)), False)

    return (-abs(float(amount)), False)


def normalize_bank_amount(
    amount: float,
    transaction_type: str | None,
    category: str | None,
    description: str = "",
) -> float:
    """
    Normalize a bank statement amount to the unified convention.

    Bank statements should ideally already follow:
    - deposits/credits: positive
    - withdrawals/debits: negative

    This function fixes common sign inversions based on transaction_type/category.
    """
    tx_type = (transaction_type or "").strip().lower()
    cat = (category or "").strip().lower()
    desc = description or ""

    income_types = {"deposit", "direct_deposit", "interest"}
    expense_types = {"withdrawal", "payment", "fee", "atm", "check"}

    if tx_type in income_types or cat == "income":
        return abs(float(amount))

    if tx_type in expense_types:
        return -abs(float(amount))

    if tx_type == "transfer" or cat == "transfer":
        # Credit card bill payments are outgoing transfers; make them negative if
        # Gemini output is inverted.
        if _CC_PAYMENT_RE.search(desc):
            return -abs(float(amount))
        return float(amount)

    return float(amount)
