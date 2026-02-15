"""Compatibility shim for moved agent module location."""

import sys as _sys
from importlib import import_module as _import_module

_impl = _import_module("src.services.agent.agent")
_sys.modules[__name__] = _impl
