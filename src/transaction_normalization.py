"""Compatibility shim for transaction normalization module location."""

from importlib import import_module as _import_module

_impl = _import_module("src.domain.finance.normalization.transaction_normalization")

normalize_credit_card_amount = _impl.normalize_credit_card_amount
normalize_bank_amount = _impl.normalize_bank_amount


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return sorted(set(globals()) | set(dir(_impl)))
