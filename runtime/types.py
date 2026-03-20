from __future__ import annotations

from typing import Any, Callable, Dict, Literal

State = Dict[str, Any]
Predicate = Callable[[State], bool]
Transform = Callable[[State], State]
Status = Literal["completed", "failed", "waiting"]


class PipelineValidationError(Exception):
    """Raised when the pipeline is structurally malformed before execution."""


class ContractViolation(Exception):
    """Raised only in explicit debugging paths; normal runtime uses fail-stop."""


class CapabilityViolation(Exception):
    """Raised when a node requires capabilities not granted to the pipeline."""
