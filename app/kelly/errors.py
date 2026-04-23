"""Kelly domain exceptions."""

from __future__ import annotations


class KellyError(Exception):
    """Base class for Kelly-specific failures."""


class KellyCopyTaskNotFoundError(KellyError, ValueError):
    """Raised when a Kelly copy task cannot be found for the current user."""


class KellyCopyTaskTransitionError(KellyError, ValueError):
    """Raised when a copy task lifecycle transition is not allowed."""
