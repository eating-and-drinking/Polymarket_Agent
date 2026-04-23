"""Executor domain errors."""


class ExecutorTaskNotFoundError(ValueError):
    """Raised when an execution task cannot be found."""


class ExecutorTaskConflictError(ValueError):
    """Raised when an execution task is in a conflicting state."""
