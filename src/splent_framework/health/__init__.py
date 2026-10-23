"""Readiness checks a feature adds to ``/readyz``.

See ``splent_framework.managers.health_manager`` for the probes themselves.
"""

from splent_framework.managers.health_manager import (
    readiness_checks,
    register_readiness_check,
    run_readiness_checks,
)

__all__ = [
    "readiness_checks",
    "register_readiness_check",
    "run_readiness_checks",
]
