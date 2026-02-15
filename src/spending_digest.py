"""Compatibility shim for spending digest module location."""

from importlib import import_module as _import_module

_impl = _import_module("src.domain.finance.digests.spending_digest")

generate_spending_digest = _impl.generate_spending_digest
generate_dashboard_summary = _impl.generate_dashboard_summary
format_digest_telegram = _impl.format_digest_telegram
format_dashboard_telegram = _impl.format_dashboard_telegram


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return sorted(set(globals()) | set(dir(_impl)))
