"""Compatibility alias for the legacy `backend.follower` package path."""

from importlib import import_module
import sys

_module = import_module("follower")
sys.modules[__name__] = _module

