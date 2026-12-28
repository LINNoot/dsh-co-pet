# -*- coding: utf-8 -*-
"""Versioned, defensive configuration for the desktop pet.

Every value that reaches the runtime goes through :func:`normalize_config`.
The menu edits a normalised copy, so hand-edited/truncated JSON can never
inject a negative scale, an unknown trigger, or a runaway timer.  Defaults are
the original project behaviour plus the deliberately opt-in additions
(auto-edge and sound).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from animation_model import (
    STANDARD_STATES,
    default_actions,
    normalize_actions,
)

CONFIG_VERSION = 2

DEFAULT_CONFIG: dict[str, Any] = {
    "version": CONFIG_VERSION,
    "pet": "dsh-co",
    "scale": 1.0,
    "opacity": 1.0,
    "port": 47890,
    "always_on_top": True,
    "auto_edge": False,
    "click_action": "none",
    "hover_action": "waving",
    "muted": True,
    "show_status_text": False,
    "show_bubble": True,
    "x": None,
    "y": None,
    "actions": default_actions(),
}

CLICK_ACTIONS = ("none", "waving", "jumping", "running", "random", "open_settings")
HOVER_ACTIONS = ("none", *STANDARD_STATES)


def default_config() -> dict[str, Any]:
    """Return a deep, mutable copy of the factory defaults."""
    return json.loads(json.dumps(DEFAULT_CONFIG, ensure_ascii=False))


def _bool(value: Any, fallback: bool) -> bool:
    return value if isinstance(value, bool) else fallback


def _float(value: Any, low: float, high: float, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    try:
        number = round(float(value), 2)
    except (TypeError, ValueError, OverflowError):
        return fallback
    return max(low, min(high, number))


def _int(value: Any, low: int, high: int, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return fallback
    return max(low, min(high, number))


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _pet_name(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 80:
        return None
    if any(ord(ch) < 32 for ch in text):
        return None
    return text


def normalize_config(raw: Any) -> dict[str, Any]:
    """Merge any user/config dict onto defaults and enforce safe ranges."""
    config = default_config()
    if not isinstance(raw, Mapping):
        return config

    config["pet"] = _pet_name(raw.get("pet")) or config["pet"]
    config["scale"] = _float(raw.get("scale"), 0.5, 2.5, config["scale"])
    config["opacity"] = _float(raw.get("opacity"), 0.3, 1.0, config["opacity"])
    config["port"] = _int(raw.get("port"), 1024, 65535, config["port"])
    config["always_on_top"] = _bool(raw.get("always_on_top"), True)
    config["auto_edge"] = _bool(raw.get("auto_edge"), False)
    click_action = raw.get("click_action")
    if click_action not in CLICK_ACTIONS:
        click_action = "none"
    config["click_action"] = click_action
    hover_action = raw.get("hover_action")
    if hover_action not in HOVER_ACTIONS:
        hover_action = "waving"
    config["hover_action"] = hover_action
    config["muted"] = _bool(raw.get("muted"), True)
    config["show_status_text"] = _bool(raw.get("show_status_text"), False)
    config["show_bubble"] = _bool(raw.get("show_bubble"), True)
    config["x"] = _optional_int(raw.get("x"))
    config["y"] = _optional_int(raw.get("y"))

    # Migration from the old flat fps setting.  Only applied when v2 action
    # settings are absent, so later per-action edits are never overwritten.
    raw_actions = raw.get("actions")
    if not isinstance(raw_actions, Mapping):
        fps = _float(raw.get("fps"), 1.0, 60.0, 10.0)
        action_ms = max(40, min(2000, int(round(1000.0 / fps))))
        raw_actions = default_actions()
        for action in raw_actions.values():
            action["frame_ms"] = action_ms
    config["actions"] = normalize_actions(raw_actions)
    return config


def load_config(
    path: os.PathLike[str] | str,
    logger: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Load config; missing/corrupt files produce safe defaults."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default_config()
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        if logger is not None:
            logger(f"配置文件不可用，已使用默认值: {exc}")
        return default_config()
    return normalize_config(raw)


def save_config(path: os.PathLike[str] | str, config: Mapping[str, Any]) -> bool:
    """Atomically persist a normalised config; never raise into the UI."""
    target = Path(path)
    payload = normalize_config(config)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, target)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def backup_corrupt_config(path: os.PathLike[str] | str) -> str | None:
    """Keep a copy of an unreadable config for manual recovery (best effort)."""
    source = Path(path)
    if not source.is_file():
        return None
    target = source.with_name(f"{source.name}.corrupt-{int(time.time())}.bak")
    try:
        target.write_bytes(source.read_bytes())
        return str(target)
    except OSError:
        return None
