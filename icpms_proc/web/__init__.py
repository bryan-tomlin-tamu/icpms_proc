"""Lightweight local Flask web UI package for icpms_proc (Phase 4)."""

from .service import ProjectService

try:
    from .app import bp, create_app
except ImportError:  # Flask optional when running core library offline
    bp = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]

__all__ = ["ProjectService", "bp", "create_app"]
