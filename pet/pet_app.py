# -*- coding: utf-8 -*-
"""DSH 桌宠 — 主程序（DeepSeek Harness 0.4 适配版）。

透明小窗口按 Codex 宠物契约显示精灵动画，经本地 TCP 接收
``dsh-pet-bridge`` 的语义事件。右键打开完整的自定义设置页（外观 / 动作 /
通用），所有旧菜单功能都保留在页面里。

架构要点：
* 业务状态（mode）与动画槽位（slot）解耦，触发逻辑只能从固定枚举中选择；
* 动画帧直接从一张 QImage 的源矩形绘制，按需分辨率加载当前宠物；
* 每个动作可独立设置帧数、单帧时长、一次性播放时长、名称与触发条件；
* 定时器只在窗口可见且动画进行时运行。
"""
from __future__ import annotations

import argparse
import html
import os
import random
import shutil
import sys
import time
from pathlib import Path
from typing import Any, ClassVar

from animation_model import (
    DEFAULT_ACTION_TRIGGERS,
    ONESHOT_TRIGGERS,
    PERSISTENT_TRIGGERS,
    SLOT_LABELS,
    STANDARD_STATES,
    TRIGGER_LABELS,
    ClipPlayback,
    default_action,
    normalize_actions,
    resolve_actions,
)
from pet_config import (
    DEFAULT_CONFIG,
    default_config,
    load_config,
    normalize_config,
    save_config,
)
from pet_loader import Pet, PetInfo, inspect_pet, load_pet, scan_pets
from pet_log import configure as configure_log
from pet_log import log as _log
from pet_style import FONT_FAMILIES, apply_dsh_style
from PySide6.QtCore import QPoint, QRect, QRectF, QSharedMemory, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsDropShadowEffect,
    QLabel,
    QMenu,
    QSystemTrayIcon,
    QWidget,
)
from state_listener import DEFAULT_PORT, StateListener

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

CONFIG_FILE = APP_DIR / "pet_config.json"
APP_PETS_ROOT = APP_DIR

# —— 气泡排版（DSH 圆角卡片，14px 标题 / 13px 摘要）——
BUBBLE_MAX_WIDTH = 480
BUBBLE_RADIUS = 14
BUBBLE_PAD_X = 16
BUBBLE_PAD_TOP = 12
BUBBLE_PAD_BOTTOM = 12
BUBBLE_TITLE_H = 20
BUBBLE_LINE_H = 19
BUBBLE_GAP = 2
BUBBLE_SHADOW_M = 20
BUBBLE_SHADOW_EXTRA = 8
BUBBLE_CIRCLE_D = 36
BUBBLE_CIRCLE_GAP = 6
BUBBLE_CIRCLE_INSET = 12
EDGE_MARGIN = 12


class BubbleModel:
    """气泡内容模型：与动画状态机解耦的纯数据。"""

    PHRASE_THINKING = "思考中"
    PHRASE_REPLYING = "回复中"
    PHRASE_EXECUTING = "执行任务"
    PHRASE_ANALYZING = "分析代码"
    PHRASE_WAITING = "等待你的输入"
    PHRASE_WAIT_AUTH = "等待授权确认"
    PHRASE_REVIEW = "等待输入"
    PHRASE_REVIEW_BODY = "等待审阅代码变更"
    PHRASE_INTERRUPTED = "已中断"
    PHRASE_ERROR = "发生错误"
    PHRASE_DONE = "任务完成"

    ACTION_TO_PHRASE = {
        "正在思考": PHRASE_THINKING,
        "搜索中": PHRASE_ANALYZING,
        "收到指令": PHRASE_EXECUTING,
        "分析代码": PHRASE_EXECUTING,
        "执行任务": PHRASE_EXECUTING,
        "回复中": PHRASE_REPLYING,
    }

    def __init__(self):
        self.title = ""
        self.phrase = ""
        self.body = ""
        self.status = "ok"
        self.body_color = None
        self.visible = False
        self.completed = False

    def set_user_prompt(self, title: str):
        self.title = title
        self.phrase = self.PHRASE_EXECUTING
        self.body = ""
        self.body_color = None
        self.status = "ok"
        self.completed = False
        self.visible = True

    def set_activity(self, action_text: str, status: str = "ok"):
        self.phrase = self.ACTION_TO_PHRASE.get(action_text, self.PHRASE_REPLYING)
        self.status = status if status in ("ok", "warn", "error") else "ok"
        if action_text and action_text != " " and action_text != "收到指令":
            self.body = action_text
            self.body_color = None
        self.visible = True

    def set_waiting(self, title_fallback: str, body: str = "", summary: str = ""):
        self.title = self.title or title_fallback
        self.phrase = self.PHRASE_WAITING
        self.body = summary or (body if body and body != " " else "")
        self.status = "ok"
        self.body_color = Bubble.COLOR_BODY_GRAY if self.body else None
        self.visible = True

    def set_review(self):
        self.phrase = self.PHRASE_REVIEW
        self.body = self.PHRASE_REVIEW_BODY
        self.status = "ok"
        self.body_color = None
        self.visible = True

    def set_authorization(self, tool_name: str = "工具"):
        self.phrase = self.PHRASE_WAIT_AUTH
        self.body = f"等待授权：{tool_name}"
        self.status = "warn"
        self.body_color = None
        self.visible = True

    def set_interrupted(self):
        self.phrase = self.PHRASE_INTERRUPTED
        self.status = "ok"
        self.visible = True

    def set_error(self, message: str):
        self.phrase = self.PHRASE_ERROR
        self.body = message or self.PHRASE_ERROR
        self.status = "error"
        self.body_color = None
        self.visible = True

    def set_summary(self, text: str):
        self.body = text
        self.body_color = Bubble.COLOR_BODY_GRAY

    def set_done(self, summary: str = ""):
        self.completed = True
        self.phrase = self.PHRASE_DONE
        self.status = "done"
        self.body = summary
        self.body_color = Bubble.COLOR_BODY_GRAY
        self.visible = True

    def clear_completed(self):
        self.completed = False
        self.visible = False

    def reset(self):
        """Clear all session-bound content when DSH (re)connects."""
        self.title = ""
        self.phrase = ""
        self.body = ""
        self.status = "ok"
        self.body_color = None
        self.visible = False
        self.completed = False


class StatusCircle(QLabel):
    """气泡右侧的状态圆圈：完成绿勾 / 失败红叹号 / 中断灰方块。"""

    clicked = Signal()
    MODE_HIDDEN = "hidden"
    MODE_DONE = "done"
    MODE_ERROR = "error"
    MODE_INTERRUPT = "interrupt"

    COLORS: ClassVar[dict[str, tuple[QColor, QColor]]] = {
        MODE_DONE: (QColor("#E6FAED"), QColor("#22C55E")),
        MODE_ERROR: (QColor("#FEE2E2"), QColor("#EC1313")),
        MODE_INTERRUPT: (QColor("#EBEEF2"), QColor("#61666B")),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = self.MODE_HIDDEN
        self._hovered = False
        self.setFixedSize(BUBBLE_CIRCLE_D, BUBBLE_CIRCLE_D)

    def set_mode(self, mode: str):
        if mode != self._mode:
            self._mode = mode
            if mode == self.MODE_HIDDEN:
                self._hovered = False
                self.unsetCursor()
            self.update()

    def mode(self) -> str:
        return self._mode

    def enterEvent(self, event):
        if self._mode != self.MODE_HIDDEN:
            self._hovered = True
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._mode != self.MODE_HIDDEN:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._mode == self.MODE_HIDDEN:
            painter.end()
            return
        bg, fg = self.COLORS.get(self._mode, (QColor("#EBEEF2"), QColor("#61666B")))
        painter.setPen(Qt.PenStyle.NoPen)
        if self._hovered:
            halo = QRect(-2, -2, BUBBLE_CIRCLE_D + 4, BUBBLE_CIRCLE_D + 4)
            halo_color = QColor(bg)
            halo_color.setAlpha(110)
            painter.setBrush(halo_color)
            painter.drawEllipse(halo)
            body_rect = QRect(0, 0, BUBBLE_CIRCLE_D, BUBBLE_CIRCLE_D)
        else:
            body_rect = QRect(3, 3, BUBBLE_CIRCLE_D - 6, BUBBLE_CIRCLE_D - 6)
        painter.setBrush(bg)
        painter.drawEllipse(body_rect)

        k = BUBBLE_CIRCLE_D / 28.0
        if self._mode == self.MODE_DONE:
            pen = QPen(fg, 2.0 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(8.0 * k, 14.0 * k)
            path.lineTo(12.0 * k, 18.0 * k)
            path.lineTo(20.0 * k, 9.5 * k)
            painter.drawPath(path)
        elif self._mode == self.MODE_ERROR:
            pen = QPen(fg, 2.4 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(14.0 * k, 8.0 * k, 14.0 * k, 16.5 * k)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fg)
            painter.drawEllipse(QRectF(12.5 * k, 18.5 * k, 3.0 * k, 3.0 * k))
        elif self._mode == self.MODE_INTERRUPT:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fg)
            s = BUBBLE_CIRCLE_D * 0.28
            off = (BUBBLE_CIRCLE_D - s) / 2.0
            painter.drawRoundedRect(QRectF(off, off, s, s), s * 0.18, s * 0.18)
        painter.end()


class BubbleCard(QWidget):
    """DSH 风格的白色圆角卡片：细边框 + BUBBLE_RADIUS(14px) 圆角。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(body, BUBBLE_RADIUS, BUBBLE_RADIUS)
        painter.fillPath(path, QColor(255, 255, 255, 255))
        painter.setPen(QPen(QColor(0, 0, 0, 26), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


class Bubble(QWidget):
    """任务提示气泡：独立透明置顶窗口，跟随宠物同步移动。"""

    clicked = Signal()
    hoverChanged = Signal(bool)

    COLOR_OK = QColor("#4176E6")       # DSH deepseek-500：进行中的活动状态
    COLOR_DONE = QColor("#22C55E")     # DSH green-500
    COLOR_WARN = QColor("#DD8629")     # DSH amber-600（state-warn-label）
    COLOR_ERROR = QColor("#EC1313")    # DSH red-600（state-error-primary）
    COLOR_BODY_GRAY = QColor("#61666B")  # DSH neutral-bluish-700
    TITLE_COLOR = QColor("#0F1115")    # DSH neutral-bluish-1000

    def __init__(self, parent=None):
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._title = ""
        self._status = ""
        self._summary = ""
        self._status_color = self.COLOR_OK
        self._body_color = self.COLOR_BODY_GRAY
        self._hovered = False
        self._render_key: tuple | None = None

        self._shadow_card = BubbleCard(self)
        self._shadow_card.setGeometry(BUBBLE_SHADOW_M, BUBBLE_SHADOW_M, 100, 40)
        shadow = QGraphicsDropShadowEffect(self._shadow_card)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(15, 17, 21, 34))
        self._shadow_card.setGraphicsEffect(shadow)

        self._card = QWidget(self)
        self._card.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.circle = StatusCircle(self._card)

        self._title_label = QLabel(self._card)
        self._title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_font = self._title_label.font()
        title_font.setPixelSize(14)
        title_font.setWeight(QFont.Weight.DemiBold)
        title_font.setFamilies(FONT_FAMILIES)
        self._title_label.setFont(title_font)
        self._title_label.setTextFormat(Qt.TextFormat.RichText)

        self._body_label = QLabel(self._card)
        self._body_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._body_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body_font = self._body_label.font()
        body_font.setPixelSize(13)
        body_font.setFamilies(FONT_FAMILIES)
        self._body_label.setFont(body_font)
        self._body_label.setWordWrap(False)

    def enterEvent(self, event):
        if not self._hovered:
            self._hovered = True
            self.hoverChanged.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._hovered:
            self._hovered = False
            self.hoverChanged.emit(False)
        super().leaveEvent(event)

    @staticmethod
    def _elide_line(fm: QFontMetrics, text: str, max_w: int) -> str:
        """Native single-line elision (replaces the old per-character Python loop)."""
        text = (text or "").strip()
        if not text:
            return ""
        if fm.horizontalAdvance(text) <= max_w:
            return text
        return fm.elidedText(text, Qt.TextElideMode.ElideRight, max_w)

    def set_content(
        self,
        title: str = "",
        status_phrase: str = "",
        body: str = "",
        status: str = "ok",
        body_color: QColor | None = None,
    ) -> bool:
        """Render content; return False when the render key is unchanged."""
        if status == "warn":
            status_color = self.COLOR_WARN
            resolved_body = body_color if body_color is not None else self.COLOR_WARN
        elif status == "error":
            status_color = self.COLOR_ERROR
            resolved_body = body_color if body_color is not None else self.COLOR_ERROR
        elif status == "done":
            status_color = self.COLOR_DONE
            resolved_body = body_color if body_color is not None else self.COLOR_BODY_GRAY
        elif status == "paused":
            status_color = self.COLOR_BODY_GRAY
            resolved_body = body_color if body_color is not None else self.COLOR_BODY_GRAY
        else:
            status_color = self.COLOR_OK
            resolved_body = body_color if body_color is not None else self.COLOR_BODY_GRAY

        circle_visible = self.circle.mode() != StatusCircle.MODE_HIDDEN
        render_key = (
            title,
            status_phrase,
            body,
            status,
            resolved_body.name() if isinstance(resolved_body, QColor) else None,
            circle_visible,
        )
        if render_key == self._render_key:
            return False
        self._render_key = render_key
        self._title = title
        self._status = status_phrase
        self._summary = body
        self._status_color = status_color
        self._body_color = resolved_body

        total_max_w = BUBBLE_MAX_WIDTH
        # Only reserve room for the status circle when it is actually shown.
        # Otherwise the card would carry an empty right column and the text
        # would look left-heavy.
        circle_space = (
            BUBBLE_CIRCLE_D + BUBBLE_CIRCLE_GAP if circle_visible else 0
        )
        body_max_w = total_max_w - 2 * BUBBLE_PAD_X - circle_space

        title_fm = self._title_label.fontMetrics()
        body_fm = self._body_label.fontMetrics()
        status_font = self._body_label.font()
        status_font.setPixelSize(14)
        status_font.setWeight(QFont.Weight.DemiBold)
        status_fm = QFontMetrics(status_font)

        status_seg = " · " + status_phrase if status_phrase else ""
        status_w = status_fm.horizontalAdvance(status_seg) if status_seg else 0

        title_max = max(0, body_max_w - status_w)
        title = self._elide_line(title_fm, title, title_max)
        title_w = title_fm.horizontalAdvance(title)

        body = self._elide_line(body_fm, body, body_max_w)
        body_w = body_fm.horizontalAdvance(body)

        content_w = max(title_w + status_w, body_w)
        min_width = 2 * BUBBLE_PAD_X + circle_space + 24
        width = max(
            min_width,
            min(total_max_w, content_w + 2 * BUBBLE_PAD_X + circle_space),
        )
        text_area_w = width - 2 * BUBBLE_PAD_X - circle_space

        esc_title = html.escape(title)
        esc_status = html.escape(status_phrase)
        rich = (
            f'<span style="color:{self.TITLE_COLOR.name()}; font-size:14px; font-weight:600;">{esc_title}</span>'
        )
        if status_phrase:
            rich += (
                f'<span style="color:{self._status_color.name()}; font-size:14px; font-weight:600;"> · {esc_status}</span>'
            )
        self._title_label.setText(rich)

        cursor_y = BUBBLE_PAD_TOP
        self._title_label.setGeometry(BUBBLE_PAD_X, cursor_y, text_area_w, BUBBLE_TITLE_H)
        cursor_y += BUBBLE_TITLE_H

        body_h = BUBBLE_LINE_H
        if body:
            self._body_label.setStyleSheet(f"color: {self._body_color.name()}; background: transparent;")
            self._body_label.setText(body)
            self._body_label.setGeometry(
                BUBBLE_PAD_X, cursor_y + BUBBLE_GAP, text_area_w, body_h
            )
            cursor_y += BUBBLE_GAP + body_h
        else:
            self._body_label.setText("")

        height = cursor_y + BUBBLE_PAD_BOTTOM
        self.setFixedSize(
            width + 2 * BUBBLE_SHADOW_M, height + 2 * BUBBLE_SHADOW_M + BUBBLE_SHADOW_EXTRA
        )
        self._shadow_card.setGeometry(BUBBLE_SHADOW_M, BUBBLE_SHADOW_M, width, height)
        self._card.setGeometry(BUBBLE_SHADOW_M, BUBBLE_SHADOW_M, width, height)

        self.circle.move(
            int(width - BUBBLE_CIRCLE_INSET - BUBBLE_CIRCLE_D),
            int((height - BUBBLE_CIRCLE_D) / 2.0),
        )
        self.update()
        return True


class PetWidget(QWidget):
    """桌宠窗口：动画播放、拖拽、气泡、设置页入口。"""

    pet_changed = Signal()

    def __init__(
        self,
        pet: Pet | PetInfo | None,
        config: dict,
        pets: list[PetInfo],
        parent=None,
    ):
        super().__init__(parent)
        self._config = normalize_config(config)
        self._pets: list[PetInfo] = list(pets)
        if isinstance(pet, PetInfo) and not isinstance(pet, Pet):
            try:
                pet = load_pet(pet)
            except ValueError as exc:
                _log(f"加载宠物失败: {exc}", force=True)
                pet = None
        self._pet: Pet | None = pet
        self._specs: dict[str, Any] = {}
        self._trigger_to_slot: dict[str, str] = {}
        self._sync_specs()

        self._business_mode = "idle"
        self._current_slot = "idle"
        self._playback: ClipPlayback | None = None
        self._playback_slot: str | None = None
        self._playback_loop = True
        self._frame_index = 0
        self._once_trigger: str | None = None
        self._once_fallback_mode: str | None = None
        self._deferred_once: tuple[str, str, str] | None = None
        self._drag_visual: str | None = None

        self._press_active = False
        self._press_global = QPoint()
        self._drag_offset = QPoint()
        self._drag_active = False
        self._drag_was_up = False
        self._pressed_was_visible = True
        self._last_drag_x = 0.0
        self._last_drag_y = 0.0
        self._dir_intent = 0.0
        self._vert_intent = 0.0
        self._business_state = "idle"

        self._task_text = ""
        self._action_text = ""
        self._action_status = "ok"
        self._has_ai_summary = False
        self._ai_summary_text = ""
        self._from_business = False
        self._hover_cooldown_until = 0.0
        self._hover_prev_state = None
        self._interrupted = False
        self._completed = False
        self._completed_timed_out = False

        self._bubble = Bubble()
        self._model = BubbleModel()
        self._circle = self._bubble.circle
        self._circle.clicked.connect(self._on_circle_clicked)
        self._bubble.hoverChanged.connect(self._on_bubble_hover)
        self._show_status_text = bool(self._config.get("show_status_text", False))
        self._show_bubble = bool(self._config.get("show_bubble", True))
        self._command_sender = None
        self._settings_dialog = None
        self._connected = False
        self.last_save_ok = True
        self._sounds: dict[str, Any] = {}
        self._sound_class: Any = None
        self._sound_import_tried = False

        self._apply_window_flags()
        self._apply_opacity()
        self._resize_to_pet()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_frame_tick)

        self._completed_timer = QTimer(self)
        self._completed_timer.setSingleShot(True)
        self._completed_timer.timeout.connect(self._on_completed_timeout)

        self._waiting_timer = QTimer(self)
        self._waiting_timer.setSingleShot(True)
        self._waiting_timer.timeout.connect(self._on_waiting_timeout)

        self._visible_action: QAction | None = None
        self._mute_action: QAction | None = None
        self._menu = self._build_tray_menu()

        # 初始位置：优先配置文件，否则屏幕右下角。
        pos = (self._config.get("x"), self._config.get("y"))
        if isinstance(pos[0], (int, float)) and isinstance(pos[1], (int, float)):
            self.move(int(pos[0]), int(pos[1]))
        else:
            screen = QApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                self.move(geo.right() - self.width() - 40, geo.bottom() - self.height() - 40)

        self._start_mode("idle", force=True)

    # ------------------------------------------------------------- small helpers

    @property
    def config(self) -> dict:
        return self._config

    @property
    def pet(self) -> Pet | None:
        return self._pet

    @property
    def pets(self) -> list[PetInfo]:
        return self._pets

    @property
    def connected(self) -> bool:
        return self._connected

    def set_command_sender(self, sender) -> None:
        self._command_sender = sender

    def _save_config(self) -> bool:
        self._config = normalize_config(self._config)
        self.last_save_ok = save_config(CONFIG_FILE, self._config)
        return self.last_save_ok

    def persist_config(self) -> bool:
        return self._save_config()

    # ------------------------------------------------------------- window base

    def _apply_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self._config.get("always_on_top", True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def _apply_opacity(self) -> None:
        self.setWindowOpacity(float(self._config.get("opacity", 1.0)))

    def _resize_to_pet(self) -> None:
        scale = float(self._config.get("scale", 1.0))
        if self._pet is None:
            self.resize(max(1, int(192 * scale)), max(1, int(208 * scale)))
            return
        self.resize(
            max(1, int(round(self._pet.cell_w * scale))),
            max(1, int(round(self._pet.cell_h * scale))),
        )

    # ------------------------------------------------------------- animation model

    def _frame_counts(self) -> dict[str, int]:
        if self._pet is None:
            return {slot: 0 for slot in STANDARD_STATES}
        return {slot: len(self._pet.frame_cells.get(slot, ())) for slot in STANDARD_STATES}

    def _sync_specs(self) -> None:
        self._specs = resolve_actions(self._config["actions"], self._frame_counts())
        self._trigger_to_slot = {
            spec.trigger: slot for slot, spec in self._specs.items()
        }

    def _start_mode(self, mode: str, *, force: bool = False) -> None:
        """Start the persistent animation assigned to a semantic mode."""
        self._set_mode(mode, force=force)

    def _resolve_slot(self, slot: str) -> str | None:
        spec = self._specs.get(slot)
        if spec is not None and spec.frame_count > 0:
            return slot
        for fallback in (self._trigger_to_slot.get("idle"), "idle", *STANDARD_STATES):
            if fallback and self._specs.get(fallback) and self._specs[fallback].frame_count > 0:
                return fallback
        return None

    def _schedule_timer(self) -> None:
        if self._playback is None or self._playback.ended or not self.isVisible():
            return
        self._timer.start(self._playback.next_delay_ms(time.monotonic()))

    def _start_playback(self, slot: str, *, loop: bool, force: bool = False) -> bool:
        actual = self._resolve_slot(slot)
        if actual is None:
            self._timer.stop()
            self._playback = None
            self._playback_slot = None
            self._current_slot = slot
            self.update()
            return False
        spec = self._specs[actual]
        if (
            not force
            and self._playback_slot == actual
            and self._playback_loop == loop
            and self._playback is not None
            and not self._playback.ended
        ):
            return False
        duration = None if loop else spec.effective_duration_ms()
        self._playback_slot = actual
        self._playback_loop = loop
        self._current_slot = actual
        self._frame_index = 0
        self._playback = ClipPlayback(
            spec.frame_count, spec.frame_ms, duration, time.monotonic()
        )
        self._timer.stop()
        self._schedule_timer()
        self.update()
        return True

    def _on_frame_tick(self) -> None:
        playback = self._playback
        if playback is None or playback.ended:
            return
        changed = playback.advance(time.monotonic())
        if playback.ended:
            self._finish_playback()
            return
        if changed:
            self._frame_index = playback.index
            self.update()
        self._schedule_timer()

    def _finish_playback(self) -> None:
        fallback = self._once_fallback_mode or self._business_mode or "idle"
        self._once_trigger = None
        self._once_fallback_mode = None
        self._set_mode(fallback, force=True)
        self._refresh_circle_business()
        self._update_bubble()

    def _set_mode(self, mode: str, *, force: bool = False) -> None:
        if mode not in PERSISTENT_TRIGGERS:
            mode = "idle"
        previous = self._business_mode
        had_once = self._once_trigger is not None
        self._business_mode = mode
        self._business_state = mode
        self._deferred_once = None
        if self._drag_active:
            return
        self._once_trigger = None
        self._once_fallback_mode = None
        slot = self._trigger_to_slot.get(mode, mode)
        if not force and not had_once and previous == mode and self._playback is not None:
            if self._playback_loop and not self._playback.ended:
                return
        self._start_playback(slot, loop=True, force=True)
        self._refresh_circle_business()

    def _play_once(self, trigger: str, fallback: str, active_kind: str | None = None) -> None:
        fallback = fallback if fallback in PERSISTENT_TRIGGERS else "idle"
        if self._drag_active:
            self._deferred_once = (trigger, fallback, active_kind or trigger)
            return
        self._once_trigger = active_kind or trigger
        self._once_fallback_mode = fallback
        self._business_mode = fallback
        self._business_state = fallback
        slot = self._trigger_to_slot.get(trigger, trigger)
        self._start_playback(slot, loop=False, force=True)
        actual = self._playback_slot or slot
        spec = self._specs.get(actual)
        _log(
            f"一次性触发 {trigger} -> {actual}"
            + (
                f"（{spec.frame_count} 帧 × {spec.frame_ms} ms，"
                f"{spec.effective_duration_ms()} ms，fallback={fallback}）"
                if spec is not None
                else f"（无可用动作，fallback={fallback}）"
            )
        )
        self._refresh_circle_business()

    def _play_manual_slot(self, slot: str, active_kind: str) -> None:
        if self._drag_active or slot not in STANDARD_STATES:
            return
        self._once_trigger = active_kind
        self._once_fallback_mode = self._business_mode
        self._start_playback(slot, loop=False, force=True)
        self._refresh_circle_business()

    def _set_drag_visual(self, kind: str) -> None:
        if self._drag_visual == kind and self._playback is not None and not self._playback.ended:
            return
        self._drag_visual = kind
        if kind == "right":
            slot = self._trigger_to_slot.get("drag_right", "running-right")
        elif kind == "left":
            slot = self._trigger_to_slot.get("drag_left", "running-left")
        else:
            slot = "jumping"
        self._start_playback(slot, loop=True, force=True)

    # ------------------------------------------------------------- business events

    def _reset_completion_state(self) -> None:
        self._completed = False
        self._completed_timers_stop()

    def _reset_session_display(self) -> None:
        """Drop stale bubble/task data on a fresh session connection."""
        self._task_text = ""
        self._action_text = ""
        self._action_status = "ok"
        self._has_ai_summary = False
        self._ai_summary_text = ""
        self._interrupted = False
        self._deferred_once = None
        self._completed_timed_out = False
        self._model.reset()
        self._bubble.hide()

    def _completed_timers_stop(self) -> None:
        self._completed_timer.stop()
        self._waiting_timer.stop()

    def apply_behavior(self, kind: str, detail: str = "", source: str = "activity") -> None:
        """Semantic entry used by StateListener's ``behavior_changed`` signal."""
        if kind.startswith("mode:"):
            self.apply_business(kind[5:], detail, source)
            return
        if kind == "trigger:complete":
            self._reset_completion_state()
            self._business_mode = "waiting"
            self._business_state = "waiting"
            self._completed = False
            self._mark_completed()
            return
        if kind == "trigger:permission":
            self._reset_completion_state()
            self._model.set_authorization(self._action_text or detail or "工具")
            self._once_trigger = None
            self._play_once("permission", "waiting", "permission")
            self._play_sound("permission")
            self._update_bubble()
            return
        if kind == "trigger:error":
            self._reset_completion_state()
            self._model.set_error(detail or "发生错误")
            self._once_trigger = None
            self._play_once("error", "idle", "error")
            self._update_bubble()

    def apply_business(self, state, detail="", source="activity"):
        """Business mode entry (also kept for v0.2 tests/event vocabulary)."""
        if state == "waving" and detail == "once:waiting":
            self._business_mode = "waiting"
            self._business_state = "waiting"
            self._mark_completed()
            return
        self._reset_completion_state()
        if source == "session":
            self._reset_session_display()
        if source == "sync":
            # A reconnect snapshot restores the animation only.  It must not
            # make a waiting bubble linger until the next real event.
            self._set_mode(state, force=True)
            self._model.visible = False
            self._refresh_circle_business()
            self._update_bubble()
            return
        if self._press_active and not self._drag_active:
            # a press on the pet takes precedence; state still updates in model
            pass

        if source == "user":
            self._interrupted = False
            title = detail[:200] if detail and not detail.startswith("once:") else ""
            self._model.set_user_prompt(title)
            if title:
                self._task_text = title
        elif state == "failed":
            self._model.set_error(detail or "发生错误")
        elif state == "running":
            if self._interrupted:
                self._model.set_interrupted()
            elif self._action_text and self._action_text != " ":
                self._model.set_activity(self._action_text, self._action_status)
            else:
                if not self._model.phrase:
                    self._model.phrase = BubbleModel.PHRASE_EXECUTING
                self._model.visible = True
        elif state == "review":
            self._model.set_review()
        elif state == "waiting":
            self._model.set_waiting(self._task_text, self._action_text, self._ai_summary_text)
        elif state == "jumping":
            self._model.set_authorization(self._action_text or detail or "工具")

        self._from_business = True
        try:
            if state == "idle":
                self._set_mode("idle")
            elif state == "running":
                self._set_mode("running")
            elif state == "review":
                self._set_mode("review")
            elif state == "waiting":
                self._set_mode("waiting")
            elif state == "jumping":
                self._play_once("permission", "waiting", "permission")
                self._model.set_authorization(self._action_text or detail or "工具")
                self._play_sound("permission")
            elif state == "failed":
                self._play_once("error", "idle", "error")
            elif state == "waving":
                self._play_once("complete", "waiting", "complete")
        finally:
            self._from_business = False
        self._update_bubble()

    def set_task_title(self, title: str):
        title = (title or "").strip()[:200]
        if title and title != self._task_text:
            self._task_text = title
            self._model.title = title
            if self._show_bubble:
                self._update_bubble()

    # ------------------------------------------------------------- bubble

    def _update_bubble(self):
        self._refresh_circle_business()
        if not self._show_bubble:
            self._bubble.hide()
            return
        if self._drag_active:
            self._bubble.hide()
            return
        model = self._model
        if not model.visible:
            self._bubble.hide()
            return
        title = model.title or ("任务完成" if model.completed else "正在执行任务")
        self._bubble.set_content(
            title, model.phrase, model.body, model.status, body_color=model.body_color
        )
        self._bubble.show()
        self._sync_bubble_pos()

    def set_action(self, text=" ", status="ok", kind="action"):
        _log(f"动作行: text={text[:30]!r} status={status} kind={kind}")
        self._action_text = text
        self._action_status = status if status in ("ok", "warn", "error") else "ok"
        if kind == "summary":
            if text:
                self._has_ai_summary = True
                self._ai_summary_text = text
                self._model.set_summary(text)
        else:
            if text in (" ", "") or text == "收到指令":
                self._has_ai_summary = False
                self._ai_summary_text = ""
                self._model.body = ""
                self._model.body_color = None
            elif text.startswith("等待授权"):
                tool = text.split("：", 1)[-1] if "：" in text else "工具"
                self._model.set_authorization(tool)
            elif self._model.visible and not self._model.completed:
                self._model.set_activity(text, self._action_status)
        if self._show_bubble:
            self._update_bubble()

    def _mark_completed(self):
        if self._completed:
            return
        _log("完成展示触发（对勾圆圈 + 完成气泡，10 秒）")
        self._completed = True
        self._completed_timed_out = False
        self._model.set_done(self._ai_summary_text)
        self._completed_timer.start(10000)
        self._waiting_timer.start(20000)
        self._play_once("complete", "waiting", "complete")
        self._play_sound("complete")
        self._update_bubble()

    def _on_completed_timeout(self):
        self._completed = False
        self._completed_timed_out = True
        self._model.clear_completed()
        self._bubble.hide()
        self._circle.set_mode(StatusCircle.MODE_HIDDEN)

    def _on_waiting_timeout(self):
        if self._business_mode == "waiting" and not self._drag_active:
            self._set_mode("idle", force=True)
            self.update()

    def _on_circle_clicked(self):
        if self._completed:
            self._close_completed()
            return
        if self._circle.mode() == StatusCircle.MODE_INTERRUPT:
            self._interrupted = True
            self._model.set_interrupted()
            if self._command_sender is not None:
                try:
                    self._command_sender("interrupt")
                except Exception as exc:
                    _log(f"发送中断命令失败: {exc}", force=True)
            _log("请求中断任务")
        self._update_bubble()

    def _on_bubble_hover(self, hovered: bool):
        self._bubble._hovered = bool(hovered)
        self._refresh_circle_business()
        # The interrupt circle only exists while hovered; re-layout so the card
        # tightens when it disappears and opens a slot when it appears.
        self._update_bubble()

    def _close_completed(self):
        self._completed = False
        self._completed_timer.stop()
        self._model.clear_completed()
        self._bubble.hide()
        self._circle.set_mode(StatusCircle.MODE_HIDDEN)
        if self._once_trigger == "complete":
            self._once_trigger = None
            self._once_fallback_mode = None
            self._set_mode(self._business_mode or "waiting", force=True)

    def _refresh_circle_business(self):
        if self._completed:
            mode = StatusCircle.MODE_DONE
        elif self._once_trigger == "error":
            mode = StatusCircle.MODE_ERROR
        elif (
            self._business_mode in ("running", "review")
            and self._bubble._hovered
            and not self._interrupted
            and not self._drag_active
        ):
            mode = StatusCircle.MODE_INTERRUPT
        else:
            mode = StatusCircle.MODE_HIDDEN
        self._circle.set_mode(mode)

    def _sync_bubble_pos(self):
        card_w = self._bubble.width() - 2 * BUBBLE_SHADOW_M
        card_h = self._bubble.height() - 2 * BUBBLE_SHADOW_M - BUBBLE_SHADOW_EXTRA
        card_x = self.x() + (self.width() - card_w) // 2
        card_y = self.y() - card_h
        screen = self.screen()
        if screen is not None:
            area = screen.availableGeometry()
            card_x = max(area.left(), min(card_x, area.right() - card_w + 1))
            card_y = max(area.top(), min(card_y, area.bottom() - card_h + 1))
        self._bubble.move(card_x - BUBBLE_SHADOW_M, card_y - BUBBLE_SHADOW_M)

    def moveEvent(self, event):
        super().moveEvent(event)
        self._sync_bubble_pos()

    def showEvent(self, event):
        super().showEvent(event)
        if self._visible_action is not None:
            self._visible_action.setText("隐藏桌宠")
        self._schedule_timer()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
        self._bubble.hide()
        if self._visible_action is not None:
            self._visible_action.setText("显示桌宠")
        self._sync_settings_visibility_button()

    # ------------------------------------------------------------- settings/config

    def switch_pet(self, info: PetInfo) -> bool:
        if not isinstance(info, PetInfo):
            return False
        try:
            pet = load_pet(info)
        except ValueError as exc:
            _log(f"切换宠物失败: {exc}", force=True)
            return False
        self._pet = pet
        self._config["pet"] = pet.name
        self._sync_specs()
        self._resize_to_pet()
        self._sync_specs()
        self._start_mode("idle", force=True)
        self._reset_completion_state()
        self._model.clear_completed()
        self._bubble.hide()
        self._sync_tray_checks()
        self.pet_changed.emit()
        self._save_config()
        self.update()
        return True

    def set_scale(self, scale: float, persist: bool = True) -> bool:
        self._config["scale"] = scale
        self._config = normalize_config(self._config)
        self._resize_to_pet()
        self.update()
        if persist:
            return self._save_config()
        return True

    def set_opacity(self, opacity: float, persist: bool = True) -> bool:
        self._config["opacity"] = opacity
        self._config = normalize_config(self._config)
        self._apply_opacity()
        if persist:
            return self._save_config()
        return True

    def set_always_on_top(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        was_visible = self.isVisible()
        self._config["always_on_top"] = enabled
        self._config = normalize_config(self._config)
        if was_visible:
            self.hide()
        self._apply_window_flags()
        if was_visible:
            self.show()
        else:
            self._sync_settings_visibility_button()
        return self._save_config()

    def set_auto_edge(self, enabled: bool, persist: bool = True) -> bool:
        enabled = bool(enabled)
        self._config["auto_edge"] = enabled
        self._config = normalize_config(self._config)
        if enabled:
            self.snap_to_edge()
            self._config["x"] = self.x()
            self._config["y"] = self.y()
        if persist:
            return self._save_config()
        return True

    def _sync_settings_visibility_button(self) -> None:
        dialog = self._settings_dialog
        if dialog is not None and dialog.isVisible():
            try:
                dialog.visibility_button.setText("隐藏桌宠" if self.isVisible() else "显示桌宠")
            except RuntimeError:
                self._settings_dialog = None

    def set_show_status_text(self, enabled: bool) -> bool:
        self._show_status_text = bool(enabled)
        self._config["show_status_text"] = self._show_status_text
        self._config = normalize_config(self._config)
        self.update()
        return self._save_config()

    def set_show_bubble(self, enabled: bool) -> bool:
        self._show_bubble = bool(enabled)
        self._config["show_bubble"] = self._show_bubble
        self._config = normalize_config(self._config)
        self._update_bubble()
        return self._save_config()

    def set_muted(self, muted: bool) -> bool:
        self._config["muted"] = bool(muted)
        self._config = normalize_config(self._config)
        self._sync_tray_checks()
        return self._save_config()

    def apply_setting(self, key: str, value: Any) -> bool:
        """Apply a normalised general setting and persist it immediately."""
        if key == "always_on_top":
            return self.set_always_on_top(value)
        elif key == "auto_edge":
            return self.set_auto_edge(value)
        elif key == "show_bubble":
            return self.set_show_bubble(value)
        elif key == "show_status_text":
            return self.set_show_status_text(value)
        elif key == "muted":
            return self.set_muted(value)
        elif key in ("click_action", "hover_action"):
            candidate = dict(self._config)
            candidate[key] = value
            self._config = normalize_config(candidate)
            return self._save_config()
        elif key == "opacity":
            return self.set_opacity(value)
        elif key == "scale":
            return self.set_scale(value)
        return False

    def save_action_settings(self, actions: dict) -> bool:
        previous = self._config
        candidate = normalize_config({**self._config, "actions": actions})
        self._config = candidate
        if not save_config(CONFIG_FILE, candidate):
            self._config = previous
            return False
        self._sync_specs()
        self._restart_current_visual()
        self._sync_tray_checks()
        return True

    def _restart_current_visual(self) -> None:
        if self._drag_active:
            current = self._drag_visual
            self._drag_visual = None
            self._set_drag_visual(current or "jump")
            return
        if self._once_trigger in ONESHOT_TRIGGERS:
            trigger = self._once_trigger
            self._play_once(
                trigger, self._once_fallback_mode or self._business_mode, trigger
            )
            return
        if self._once_trigger in ("hover", "manual"):
            kind = self._once_trigger
            self._play_manual_slot(self._playback_slot or "idle", kind)
            return
        self._set_mode(self._business_mode, force=True)

    def restore_defaults(self) -> bool:
        """Restore original defaults, keeping the selected pet and position."""
        current_pet_name = self._pet.name if self._pet is not None else self._config.get("pet")
        position = (self._config.get("x"), self._config.get("y"))
        fresh = default_config()
        fresh["pet"] = current_pet_name
        fresh["x"], fresh["y"] = position
        self._config = normalize_config(fresh)
        self._show_status_text = bool(self._config["show_status_text"])
        self._show_bubble = bool(self._config["show_bubble"])
        self._sync_specs()
        was_visible = self.isVisible()
        if was_visible:
            self.hide()
        self._apply_window_flags()
        self._apply_opacity()
        self._resize_to_pet()
        if was_visible:
            self.show()
        self._completed = False
        self._completed_timers_stop()
        self._interrupted = False
        self._model.clear_completed()
        self._bubble.hide()
        self._start_mode("idle", force=True)
        self._sync_tray_checks()
        self.update()
        return self._save_config()

    # ------------------------------------------------------------- visibility/tray

    def set_visible(self, visible: bool):
        if visible:
            self.show()
        else:
            self.hide()
            self._bubble.hide()

    def toggle_visible(self) -> None:
        self.set_visible(not self.isVisible())

    def current_icon(self) -> QIcon:
        if self._pet is None:
            return QIcon()
        cells = self._pet.frame_cells.get("idle")
        if not cells:
            return QIcon()
        row, col = cells[0]
        image = self._pet.image.copy(
            QRect(col * self._pet.cell_w, row * self._pet.cell_h, self._pet.cell_w, self._pet.cell_h)
        )
        return QIcon(QPixmap.fromImage(image))

    def refresh_pets(self) -> None:
        pets = scan_pets([APP_PETS_ROOT])
        self._pets = pets
        current_name = self._pet.name if self._pet is not None else None
        if current_name is None or not any(info.name == current_name for info in pets):
            if pets:
                self.switch_pet(pets[0])
            else:
                self._pet = None
                self._config["pet"] = None
                self._sync_specs()
                self._resize_to_pet()
                self._start_mode("idle", force=True)
                self._reset_completion_state()
                self._model.clear_completed()
                self._bubble.hide()
                self._save_config()
                self.update()
        self.pet_changed.emit()

    def import_pet_from(self, folder) -> tuple[bool, str]:
        """Validate and copy a pet folder into pets/, then switch to it."""
        source = Path(folder)
        try:
            info = inspect_pet(source)
        except (ValueError, OSError) as exc:
            return False, f"不是有效的桌宠包：{exc}"
        destination = Path(APP_PETS_ROOT) / "pets" / source.name
        if destination.exists():
            return False, f"pets/ 中已存在同名文件夹「{source.name}」，请先改名或移除后再导入。"
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(source, destination)
            # Verify the copied package before exposing it in the chooser.
            copied = inspect_pet(destination)
        except (OSError, ValueError) as exc:
            shutil.rmtree(destination, ignore_errors=True)
            return False, f"导入失败：{exc}"
        self.refresh_pets()
        chosen = next((pet for pet in self._pets if pet.path == destination), None)
        if chosen is None:
            chosen = next((pet for pet in self._pets if pet.name == copied.name), None)
        if chosen is not None:
            self.switch_pet(chosen)
        note = f"已导入「{copied.display_name or copied.name}」。"
        if not self.last_save_ok:
            note += " 但配置写入失败，仅本次运行生效。"
        return True, note

    def _build_tray_menu(self) -> QMenu:
        menu = QMenu(self)
        settings_action = menu.addAction("打开设置…")
        settings_action.triggered.connect(lambda: self.open_settings())
        self._visible_action = menu.addAction("隐藏桌宠")
        self._visible_action.triggered.connect(self.toggle_visible)
        self._mute_action = menu.addAction("静音")
        self._mute_action.setCheckable(True)
        self._mute_action.setChecked(bool(self._config.get("muted", True)))
        self._mute_action.triggered.connect(lambda checked: self.set_muted(checked))
        menu.addSeparator()
        quit_action = menu.addAction("退出")
        quit_action.triggered.connect(self.quit_app)
        return menu

    def _sync_tray_checks(self) -> None:
        if self._mute_action is not None:
            self._mute_action.setChecked(bool(self._config.get("muted", True)))
        if self._visible_action is not None:
            self._visible_action.setText("隐藏桌宠" if self.isVisible() else "显示桌宠")

    def open_settings(self, global_pos=None) -> None:
        if self._settings_dialog is None:
            from pet_settings import PetSettingsDialog

            self._settings_dialog = PetSettingsDialog(self, parent=self)
        self._settings_dialog.set_connection(self._connected)
        self._settings_dialog.open_at(global_pos)

    def on_connection_changed(self, connected: bool) -> None:
        self._connected = bool(connected)
        dialog = self._settings_dialog
        if dialog is not None:
            try:
                dialog.set_connection(connected)
            except RuntimeError:
                self._settings_dialog = None

    def contextMenuEvent(self, event):
        self.open_settings(event.globalPos())
        event.accept()

    # ------------------------------------------------------------- interaction

    def _start_drag(self):
        self._drag_active = True
        self._drag_was_up = False
        self._drag_visual = None
        self._dir_intent = 0.0
        self._vert_intent = 0.0
        self._once_trigger = None
        self._once_fallback_mode = None
        self._deferred_once = None
        self._bubble.hide()
        self._set_drag_visual("jump")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            self._press_active = True
            self._drag_active = False
            self._press_global = gp
            self._drag_offset = gp - self.frameGeometry().topLeft()
            self._last_drag_x = event.globalPosition().x()
            self._last_drag_y = event.globalPosition().y()
            self._dir_intent = 0.0
            self._vert_intent = 0.0
            self._drag_was_up = False
            self._drag_visual = None
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self._press_active or not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        gp = event.globalPosition().toPoint()
        if not self._drag_active:
            if (gp - self._press_global).manhattanLength() < 4:
                return
            self._start_drag()
        self.move(gp - self._drag_offset)
        x = event.globalPosition().x()
        y = event.globalPosition().y()
        dx = x - self._last_drag_x
        dy = y - self._last_drag_y
        self._last_drag_x = x
        self._last_drag_y = y

        self._dir_intent = max(-12.0, min(12.0, self._dir_intent + dx))
        self._vert_intent = max(-12.0, min(12.0, self._vert_intent + dy))

        if self._vert_intent <= -5 and abs(self._vert_intent) >= abs(self._dir_intent):
            self._set_drag_visual("jump")
            self._drag_was_up = True
            self._vert_intent = 0.0
            self._dir_intent = 0.0
        elif self._drag_visual == "left" and self._dir_intent >= 3:
            self._set_drag_visual("right")
            self._drag_was_up = False
            self._dir_intent = 0.0
        elif self._drag_visual == "right" and self._dir_intent <= -3:
            self._set_drag_visual("left")
            self._drag_was_up = False
            self._dir_intent = 0.0
        elif self._drag_visual == "jump":
            if self._dir_intent >= 10:
                self._set_drag_visual("right")
                self._drag_was_up = False
                self._dir_intent = 0.0
            elif self._dir_intent <= -10:
                self._set_drag_visual("left")
                self._drag_was_up = False
                self._dir_intent = 0.0
        else:
            if self._dir_intent >= 10:
                self._set_drag_visual("right")
                self._drag_was_up = False
                self._dir_intent = 0.0
            elif self._dir_intent <= -10:
                self._set_drag_visual("left")
                self._drag_was_up = False
                self._dir_intent = 0.0
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self._press_active:
            return
        self._press_active = False
        if not self._drag_active:
            event.accept()
            self._perform_click_action()
            return
        self._drag_active = False
        self._drag_visual = None
        self._config["x"] = self.x()
        self._config["y"] = self.y()
        if self._config.get("auto_edge", False):
            self.snap_to_edge()
            self._config["x"] = self.x()
            self._config["y"] = self.y()
        self._save_config()

        deferred = self._deferred_once
        self._deferred_once = None
        if deferred is not None:
            trigger, fallback, active_kind = deferred
            self._business_mode = fallback
            if trigger in ("complete", "permission", "error"):
                self._play_once(trigger, fallback, active_kind)
            else:
                self._play_manual_slot(trigger, active_kind)
        elif self._drag_was_up:
            jump = "jumping"
            self._play_manual_slot(jump, "manual")
        else:
            self._set_mode(self._business_mode, force=True)
        self._update_bubble()
        event.accept()

    def _perform_click_action(self) -> None:
        action = self._config.get("click_action", "none")
        if action == "none":
            return
        if action == "open_settings":
            self.open_settings()
            return
        if action == "random":
            available = [slot for slot in STANDARD_STATES if self._specs[slot].frame_count > 0]
            if not available:
                return
            action = random.choice(available)
        if action in STANDARD_STATES:
            self._play_manual_slot(action, "manual")

    def enterEvent(self, event):
        if not self._drag_active and not self._press_active and self._once_trigger is None:
            now = time.monotonic()
            hover_action = self._config.get("hover_action", "waving")
            if hover_action in STANDARD_STATES and now >= self._hover_cooldown_until:
                self._hover_cooldown_until = now + 2.0
                self._hover_prev_state = self._business_mode
                self._play_manual_slot(hover_action, "hover")
        super().enterEvent(event)

    def snap_to_edge(self) -> None:
        """Dock to the nearest left/right edge of the current screen."""
        screen = QApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        left_d = abs(self.x() - area.left())
        right_d = abs(area.right() - (self.x() + self.width()))
        if left_d <= right_d:
            target_x = area.left() + EDGE_MARGIN
        else:
            target_x = area.right() - self.width() - EDGE_MARGIN + 1
        target_y = max(area.top(), min(self.y(), area.bottom() - self.height() + 1))
        self.move(int(target_x), int(target_y))

    # ------------------------------------------------------------- sound

    def _play_sound(self, kind: str) -> None:
        if bool(self._config.get("muted", True)):
            return
        if not self._sound_import_tried:
            self._sound_import_tried = True
            try:
                from PySide6.QtMultimedia import QSoundEffect

                self._sound_class = QSoundEffect
            except Exception:
                self._sound_class = None
        sound_class = self._sound_class
        if sound_class is None:
            return
        effect = self._sounds.get(kind)
        if effect is None:
            filename = {"complete": "complete.wav", "permission": "permission.wav"}.get(kind)
            if not filename:
                return
            path = APP_DIR / "assets" / filename
            if not path.is_file():
                return
            try:
                effect = sound_class(self)
                effect.setSource(QUrl.fromLocalFile(str(path)))
                effect.setVolume(0.35)
                self._sounds[kind] = effect
            except Exception:
                return
        try:
            effect.play()
        except Exception:
            pass

    # ------------------------------------------------------------- painting/lifecycle

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        slot = self._playback_slot or self._current_slot
        cells = self._pet.frame_cells.get(slot) if self._pet is not None else None
        if self._pet is not None and cells and self._pet.image is not None:
            row, col = cells[self._frame_index % len(cells)]
            source = QRect(
                col * self._pet.cell_w,
                row * self._pet.cell_h,
                self._pet.cell_w,
                self._pet.cell_h,
            )
            painter.drawImage(QRectF(self.rect()), self._pet.image, QRectF(source))
        elif self._pet is None:
            painter.fillRect(self.rect(), QColor(30, 30, 30, 180))
            painter.setPen(QColor(255, 255, 255, 230))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "未找到宠物包")

        if self._show_status_text:
            spec = self._specs.get(slot)
            label = spec.name if spec is not None else slot
            painter.setPen(QPen(QColor(255, 255, 255, 220)))
            painter.drawText(2, self.height() - 1, label)
            painter.setPen(QPen(QColor(138, 143, 152, 255)))
            painter.drawText(1, self.height() - 2, label)
        painter.end()

    def closeEvent(self, event):
        self._config["x"] = self.x()
        self._config["y"] = self.y()
        self._save_config()
        if self._settings_dialog is not None:
            try:
                self._settings_dialog.force_close()
            except RuntimeError:
                pass
        self._bubble.close()
        super().closeEvent(event)

    def _quit_now(self) -> None:
        self._config["x"] = self.x()
        self._config["y"] = self.y()
        self._save_config()
        if self._settings_dialog is not None:
            try:
                self._settings_dialog.force_close()
            except RuntimeError:
                self._settings_dialog = None
        self._bubble.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def quit_app(self) -> None:
        dialog = self._settings_dialog
        if dialog is not None:
            try:
                if dialog.request_quit():
                    self._quit_now()
                return
            except RuntimeError:
                self._settings_dialog = None
        self._quit_now()


def pick_pet(pets: list[PetInfo], requested: str | None) -> PetInfo | None:
    if requested:
        wanted = requested.strip().lower()
        for pet in pets:
            if (
                pet.name.lower() == wanted
                or pet.path.name.lower() == wanted
                or pet.display_name.lower() == wanted
            ):
                return pet
    return pets[0] if pets else None


def apply_visibility_cmd(widget: PetWidget, cmd: str) -> None:
    widget.set_visible(cmd == "show")


SHARED_MEM_KEY = "dsh-pet-singleton"


def _acquire_singleton() -> QSharedMemory | None:
    """Single-instance guard (prevents two pet processes competing for the port)."""
    shared = QSharedMemory(SHARED_MEM_KEY)
    if shared.create(1):
        return shared
    if shared.attach():
        shared.detach()
        if shared.create(1):
            return shared
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DSH 桌宠")
    parser.add_argument("--pet", default=None, help="宠物包名（pets 目录下的文件夹名）")
    parser.add_argument("--scale", type=float, default=None, help="显示缩放倍率")
    parser.add_argument("--opacity", type=float, default=None, help="窗口不透明度 0.3–1.0")
    parser.add_argument("--port", type=int, default=None, help="本地 TCP 端口")
    parser.add_argument("--config", type=Path, default=CONFIG_FILE, help="配置文件路径")
    parser.add_argument("--no-tray", action="store_true", help="不创建系统托盘图标")
    parser.add_argument("--debug", action="store_true", help="启用事件日志（默认关闭）")
    args = parser.parse_args(argv)

    singleton = _acquire_singleton()
    if singleton is None:
        _log("已有桌宠实例在运行，本次启动退出（防双开）", force=True)
        return 0

    configure_log(args.debug)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    apply_dsh_style(app, [APP_DIR, APP_DIR / "assets"])

    config = load_config(args.config, logger=lambda msg: _log(msg, force=True))
    if args.pet is not None:
        config["pet"] = args.pet
    if args.scale is not None:
        config["scale"] = args.scale
    if args.opacity is not None:
        config["opacity"] = args.opacity
    if args.port is not None:
        config["port"] = args.port
    config = normalize_config(config)

    pets = scan_pets([APP_PETS_ROOT])
    info = pick_pet(pets, config.get("pet"))
    pet = None
    if info is not None:
        try:
            pet = load_pet(info)
            config["pet"] = pet.name
        except ValueError as exc:
            _log(f"加载宠物失败，将显示空占位: {exc}", force=True)
    save_config(args.config, config)

    widget = PetWidget(pet, config, pets)

    port = int(config.get("port", DEFAULT_PORT))
    listener = None
    try:
        listener = StateListener(port=port)
    except OSError as exc:
        _log(f"警告：状态监听不可用（{exc}），仅保留手动状态切换。", force=True)
    if listener is not None:
        listener.behavior_changed.connect(widget.apply_behavior)
        listener.action_changed.connect(widget.set_action)
        listener.title_changed.connect(widget.set_task_title)
        listener.visibility_changed.connect(lambda cmd: apply_visibility_cmd(widget, cmd))
        listener.quit_requested.connect(app.quit)
        listener.connection_changed.connect(widget.on_connection_changed)
        widget.on_connection_changed(listener.connected)
        widget.set_command_sender(listener.send_command)

    tray = None
    if not args.no_tray and QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(widget.current_icon(), app)
        tray.setToolTip("DSH 桌宠")
        tray.setContextMenu(widget._menu)
        widget.pet_changed.connect(lambda: tray.setIcon(widget.current_icon()))
        tray.activated.connect(
            lambda reason: widget.toggle_visible()
            if reason == QSystemTrayIcon.ActivationReason.Trigger
            else None
        )
        tray.show()

    widget.show()
    rc = app.exec()
    if listener is not None:
        listener.close()
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
