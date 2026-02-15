"""Compatibility shim for kitchen digest module location."""

from importlib import import_module as _import_module

_impl = _import_module("src.domain.finance.digests.kitchen_digest")

generate_kitchen_digest = _impl.generate_kitchen_digest
format_kitchen_digest_telegram = _impl.format_kitchen_digest_telegram


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return sorted(set(globals()) | set(dir(_impl)))
