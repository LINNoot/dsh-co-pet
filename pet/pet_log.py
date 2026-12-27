# -*- coding: utf-8 -*-
"""Opt-in file logging for the pet (off by default to keep the hot path cheap)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

LOG_FILE = Path(os.path.expanduser("~")) / ".dsh" / "dsh-pet.log"
_debug_enabled = os.environ.get("DSH_PET_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}


def configure(debug: bool) -> None:
    global _debug_enabled
    _debug_enabled = bool(debug)


def debug_enabled() -> bool:
    return _debug_enabled


def log(message: str, *, force: bool = False) -> None:
    """Write diagnostics only when debug is enabled (or for explicit warnings).

    Synchronous logging to a file for every incoming event was a measurable
    hot-path cost in the old version.  Debug logging remains available via
    ``DSH_PET_DEBUG=1`` for troubleshooting.
    """
    if not (_debug_enabled or force):
        return
    line = f"[{time.strftime('%H:%M:%S')}] {message}"
    stream = sys.stderr or sys.stdout
    if stream is not None:
        try:
            print(f"[dsh-pet] {line}", file=stream)
        except Exception:
            pass
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
