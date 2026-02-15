"""Compatibility shim for cloud_storage module location."""

from importlib import import_module as _import_module
import sys as _sys

_sys.modules[__name__] = _import_module("src.infrastructure.storage.cloud_storage")
