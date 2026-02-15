"""Compatibility shim for merchant categories module location."""

from importlib import import_module as _import_module

_impl = _import_module("src.domain.finance.analytics.merchant_categories")

normalize_merchant_name = _impl.normalize_merchant_name
lookup_merchant_category = _impl.lookup_merchant_category
apply_merchant_categories = _impl.apply_merchant_categories
update_merchant_mapping_batch = _impl.update_merchant_mapping_batch
get_merchant_category_mapping = _impl.get_merchant_category_mapping
ensure_merchant_categories_sheet = _impl.ensure_merchant_categories_sheet
get_merchant_mapping_store = _impl.get_merchant_mapping_store
clear_merchant_mapping_store = _impl.clear_merchant_mapping_store


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return sorted(set(globals()) | set(dir(_impl)))
