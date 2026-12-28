# -*- coding: utf-8 -*-
"""Pure animation/action model for the DSH desktop pet.

The UI-facing action keys are the nine sprite rows from the Codex pet
contract.  Runtime behaviour is addressed by semantic *triggers* instead of
hard-coded row names, so a user can safely rename/re-time an action or play a
different sprite row without touching the state machine.

This module intentionally has no Qt dependency: it can be unit-tested and
benchmarked without creating a QApplication.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: Standard animation rows (v1: 9 rows; v2 appends look-0/look-1).
STANDARD_STATES: list[str] = [
    "idle",
    "running-right",
    "running-left",
    "waving",
    "jumping",
    "failed",
    "waiting",
    "running",
    "review",
]

#: Rows appended by sprite v2 (not used by the semantic state machine).
LOOK_ROW_NAMES: list[str] = ["look-0", "look-1"]

#: Sprite geometry from the Codex pet contract.
FRAME_COLUMNS = 8
SUPPORTED_SHEET_NAMES = ("spritesheet.webp", "spritesheet.png", "spritesheet.gif")
MIN_VISIBLE_PIXELS = 20

#: Allowed trigger choices.  The menu exposes only these values; there is no
#: user-supplied expression/callback to evaluate, so malformed trigger logic
#: cannot crash the pet.
TRIGGERS: tuple[str, ...] = (
    "idle",
    "running",
    "waiting",
    "review",
    "drag_left",
    "drag_right",
    "permission",
    "complete",
    "error",
)

#: Triggers that describe a persistent mode.  The remaining triggers are
#: one-shot actions followed by a return to the current persistent mode.
PERSISTENT_TRIGGERS: frozenset[str] = frozenset(
    {"idle", "running", "waiting", "review", "drag_left", "drag_right"}
)
ONESHOT_TRIGGERS: frozenset[str] = frozenset({"permission", "complete", "error"})

TRIGGER_LABELS: dict[str, str] = {
    "idle": "空闲",
    "running": "任务进行中",
    "waiting": "等待输入",
    "review": "审阅代码",
    "drag_left": "向左拖动",
    "drag_right": "向右拖动",
    "permission": "请求授权",
    "complete": "任务完成",
    "error": "发生错误",
}

SLOT_LABELS: dict[str, str] = {
    "idle": "待机",
    "running-right": "向右移动",
    "running-left": "向左移动",
    "waving": "挥手",
    "jumping": "跳跃",
    "failed": "出错",
    "waiting": "等待",
    "running": "工作中",
    "review": "审阅",
}

DEFAULT_ACTION_TRIGGERS: dict[str, str] = {
    "idle": "idle",
    "running-right": "drag_right",
    "running-left": "drag_left",
    "waving": "complete",
    "jumping": "permission",
    "failed": "error",
    "waiting": "waiting",
    "running": "running",
    "review": "review",
}

NAME_MAX_LENGTH = 16
FRAME_MS_MIN, FRAME_MS_MAX, FRAME_MS_DEFAULT = 40, 2000, 100
DURATION_MIN, DURATION_MAX = 200, 60000
FRAME_COUNT_MAX = 64
# 错误动作的“自动”时长下限：失败动画很短时循环播放到至少 3 秒，
# 避免异常提示一闪而过。显式选择的固定时长优先。
ERROR_MIN_VISIBLE_MS = 3000


def default_action(slot: str) -> dict[str, Any]:
    """Return a fresh default config for one action slot."""
    return {
        "name": SLOT_LABELS.get(slot, slot),
        "trigger": DEFAULT_ACTION_TRIGGERS.get(slot, "idle"),
        "frame_count": 0,  # 0 = all available, non-empty frames of the row
        "frame_ms": FRAME_MS_DEFAULT,
        "duration_ms": 0,  # 0 = derived from frame_count * frame_ms
    }


def default_actions() -> dict[str, dict[str, Any]]:
    return {slot: default_action(slot) for slot in STANDARD_STATES}


def _normalize_name(value: Any, fallback: str) -> str:
    if not isinstance(value, str):
        return fallback
    cleaned = "".join(
        ch if (ch.isprintable() and ch not in "\r\n\t") else " " for ch in value
    )
    cleaned = " ".join(cleaned.split()).strip()[:NAME_MAX_LENGTH]
    return cleaned or fallback


def _clamp_int(value: Any, low: int, high: int, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def normalize_actions(raw: Any) -> dict[str, dict[str, Any]]:
    """Validate/repair an action table.

    Invalid values fall back to defaults.  Duplicate triggers are repaired
    deterministically (first slot in standard order keeps the trigger) so the
    runtime always has an unambiguous trigger -> slot mapping, even if the
    JSON was edited by hand or truncated.
    """
    if not isinstance(raw, Mapping):
        raw = {}
    result: dict[str, dict[str, Any]] = {}
    claimed: set[str] = set()
    for slot in STANDARD_STATES:
        fallback = default_action(slot)
        candidate = raw.get(slot)
        if not isinstance(candidate, Mapping):
            candidate = {}

        name = _normalize_name(candidate.get("name"), fallback["name"])
        trigger = candidate.get("trigger")
        if trigger not in TRIGGERS:
            trigger = fallback["trigger"]
        if trigger in claimed:
            if fallback["trigger"] not in claimed:
                trigger = fallback["trigger"]
            else:
                trigger = next((t for t in TRIGGERS if t not in claimed), fallback["trigger"])
        claimed.add(trigger)

        frame_count = _clamp_int(candidate.get("frame_count"), 0, FRAME_COUNT_MAX, 0)
        frame_ms = _clamp_int(
            candidate.get("frame_ms"), FRAME_MS_MIN, FRAME_MS_MAX, FRAME_MS_DEFAULT
        )
        duration_ms = _clamp_int(candidate.get("duration_ms"), 0, DURATION_MAX, 0)
        if 0 < duration_ms < DURATION_MIN:
            duration_ms = DURATION_MIN

        result[slot] = {
            "name": name,
            "trigger": trigger,
            "frame_count": frame_count,
            "frame_ms": frame_ms,
            "duration_ms": duration_ms,
        }
    return result


def swap_trigger(
    actions: Mapping[str, Mapping[str, Any]], slot: str, trigger: str
) -> dict[str, dict[str, Any]]:
    """Assign ``trigger`` to ``slot``, swapping with its current owner.

    The operations menu uses this so every trigger stays assigned exactly
    once and no action silently becomes unreachable.
    """
    if slot not in STANDARD_STATES or trigger not in TRIGGERS:
        raise ValueError("invalid action slot or trigger")
    result = {name: dict(value) for name, value in normalize_actions(actions).items()}
    old_trigger = result[slot]["trigger"]
    if old_trigger == trigger:
        return result
    owner = next((name for name, value in result.items() if value["trigger"] == trigger), None)
    if owner is not None:
        result[owner]["trigger"] = old_trigger
    result[slot]["trigger"] = trigger
    return result


@dataclass(frozen=True)
class ActionSpec:
    """Resolved action used by the runtime (after clamping to real frames)."""

    slot: str
    name: str
    trigger: str
    frame_count: int
    frame_ms: int
    duration_ms: int

    @property
    def is_oneshot(self) -> bool:
        return self.trigger in ONESHOT_TRIGGERS

    def effective_duration_ms(self) -> int:
        """Total one-shot duration: explicit value, else frames × frame_ms."""
        if self.duration_ms > 0:
            return self.duration_ms
        natural = max(1, self.frame_count) * self.frame_ms
        if self.trigger == "error":
            return max(natural, ERROR_MIN_VISIBLE_MS)
        return natural


def resolve_actions(
    actions: Mapping[str, Mapping[str, Any]],
    frame_counts: Mapping[str, int],
) -> dict[str, ActionSpec]:
    """Resolve stored config to effective, pet-specific specs."""
    normalized = normalize_actions(actions)
    specs: dict[str, ActionSpec] = {}
    for slot in STANDARD_STATES:
        cfg = normalized[slot]
        available = max(0, int(frame_counts.get(slot, 0)))
        stored = int(cfg["frame_count"])
        effective = available if stored == 0 else min(stored, available)
        specs[slot] = ActionSpec(
            slot=slot,
            name=cfg["name"],
            trigger=cfg["trigger"],
            frame_count=effective,
            frame_ms=cfg["frame_ms"],
            duration_ms=cfg["duration_ms"],
        )
    return specs


class ClipPlayback:
    """Small, deterministic clock for frame/one-shot playback.

    ``monotonic`` timestamps are seconds.  The class is deliberately separate
    from QTimer/QWidget so timing rules (including catch-up after sleep) are
    unit-testable without event-loop waits.
    """

    def __init__(
        self,
        frame_count: int,
        frame_ms: int,
        duration_ms: int | None,
        now: float,
    ):
        self.frame_count = max(1, int(frame_count))
        self.frame_ms = max(1, int(frame_ms))
        self.index = 0
        self.ended = False
        self.last_advance = float(now)
        self.deadline = None if duration_ms is None else float(now) + duration_ms / 1000.0

    def next_delay_ms(self, now: float) -> int:
        """Milliseconds until the next frame or the one-shot deadline."""
        if self.ended:
            return 0
        elapsed_ms = max(0.0, (float(now) - self.last_advance) * 1000.0)
        delay = self.frame_ms - elapsed_ms
        if self.deadline is not None:
            delay = min(delay, (self.deadline - float(now)) * 1000.0)
        return max(1, int(delay + 0.999))

    def advance(self, now: float) -> bool:
        """Advance to the frame due at ``now``; return True if it changed."""
        if self.ended:
            return False
        now = float(now)
        if self.deadline is not None and now >= self.deadline - 1e-9:
            self.ended = True
            return False
        elapsed_ms = (now - self.last_advance) * 1000.0
        if elapsed_ms + 1e-6 < self.frame_ms:
            return False
        steps = int((elapsed_ms + 1e-6) // self.frame_ms)
        self.index = (self.index + steps) % self.frame_count
        self.last_advance += steps * self.frame_ms / 1000.0
        if self.deadline is not None and now >= self.deadline - 1e-9:
            self.ended = True
        return True
