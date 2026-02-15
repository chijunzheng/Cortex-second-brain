"""
Tests for transaction amount normalization.

Goal: keep a consistent convention across sources:
- Expenses/charges are negative
- Income/deposits are positive
- CC payments (paying off the card) should be skipped to avoid double-counting
"""

import pytest


def test_cc_charge_positive_becomes_negative():
    from src.transaction_normalization import normalize_credit_card_amount

    amount, skip = normalize_credit_card_amount(123.45, description="Amazon")
    assert skip is False
    assert amount == pytest.approx(-123.45)


def test_cc_refund_negative_becomes_positive():
    from src.transaction_normalization import normalize_credit_card_amount

    amount, skip = normalize_credit_card_amount(-50.0, description="Amazon Refund")
    assert skip is False
    assert amount == pytest.approx(50.0)


def test_cc_payment_is_skipped_even_if_positive():
    from src.transaction_normalization import normalize_credit_card_amount

    amount, skip = normalize_credit_card_amount(
        500.0, description="Payment - Thank You"
    )
    assert skip is True
    assert amount == pytest.approx(0.0)


def test_bank_withdrawal_positive_becomes_negative():
    from src.transaction_normalization import normalize_bank_amount

    amount = normalize_bank_amount(
        20.0,
        transaction_type="withdrawal",
        category="Other",
        description="Coffee shop",
    )
    assert amount == pytest.approx(-20.0)


def test_bank_deposit_negative_becomes_positive():
    from src.transaction_normalization import normalize_bank_amount

    amount = normalize_bank_amount(
        -100.0,
        transaction_type="deposit",
        category="Income",
        description="Payroll",
    )
    assert amount == pytest.approx(100.0)


def test_bank_transfer_cc_payment_positive_becomes_negative():
    from src.transaction_normalization import normalize_bank_amount

    amount = normalize_bank_amount(
        500.0,
        transaction_type="transfer",
        category="Transfer",
        description="VISA PAYMENT - THANK YOU",
    )
    assert amount == pytest.approx(-500.0)
