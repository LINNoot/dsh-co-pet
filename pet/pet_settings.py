# -*- coding: utf-8 -*-
"""Right-click settings page for the desktop pet.

The page is deliberately a native Qt dialog (not a second HTML application):
it needs no network, follows the pet across displays, and stays available when
the DSH Web GUI is closed.  General appearance toggles apply and persist
immediately; action edits are kept in a draft, previewed in place, and only
written after pressing “保存动作设置”.
"""
from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from animation_model import (
    FRAME_MS_MAX,
    FRAME_MS_MIN,
    SLOT_LABELS,
    STANDARD_STATES,
    TRIGGER_LABELS,
    TRIGGERS,
    ActionSpec,
    ClipPlayback,
    default_action,
    normalize_actions,
    resolve_actions,
)
from pet_config import CLICK_ACTIONS, HOVER_ACTIONS, normalize_config
from pet_loader import frame_image, thumbnail_for

if TYPE_CHECKING:
    from pet_app import PetWidget


# 执行时长的固定档位（毫秒）。0 = 自动（帧数 × 单帧时长）。
# 设置页只允许从这些档位中选择；旧配置里的其他值会以“旧配置”选项保留。
DURATION_OPTION_MS: tuple[int, ...] = (
    0,
    200,
    500,
    1000,
    2000,
    3000,
    5000,
    10000,
    30000,
    60000,
)


def _duration_label(ms: int) -> str:
    if ms <= 0:
        return "自动（帧数 × 单帧时长）"
    return f"{ms / 1000:g} 秒"


class ActionPreview(QWidget):
    """Small in-dialog animation preview (does not disturb the live pet)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(188, 168)
        self.setAccessibleName("动作预览")
        self.setAccessibleDescription("预览当前编辑的动作；不影响桌宠实时状态。")
        self._frames: list[QPixmap] = []
        self._frame_index = 0
        self._playback: ClipPlayback | None = None
        self._last_total_ms = 0
        self._message = "选择一个动作后点“预览”"
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------- public

    def set_message(self, message: str) -> None:
        self.stop()
        self._frames = []
        self._message = message
        self.update()

    def play(self, frames: list[QPixmap], frame_ms: int, duration_ms: int) -> None:
        if not frames:
            self.set_message("当前形象没有可播放的帧")
            return
        self._frames = list(frames)
        self._frame_index = 0
        self._playback = ClipPlayback(
            len(self._frames), max(1, int(frame_ms)), max(1, int(duration_ms)), time.monotonic()
        )
        self._last_total_ms = max(1, int(duration_ms))
        self._message = ""
        self._schedule()
        self.update()

    def stop(self) -> None:
        self._timer.stop()
        self._playback = None

    def is_playing(self) -> bool:
        return self._playback is not None

    def preview_info(self) -> tuple[int, int, int]:
        """Return (frame_count, frame_ms, duration_ms) of the last play call."""
        if self._playback is None:
            return (0, 0, 0) if self._last_total_ms == 0 else (0, 0, self._last_total_ms)
        return (self._playback.frame_count, self._playback.frame_ms, self._last_total_ms)

    # ------------------------------------------------------------- rendering

    def _schedule(self) -> None:
        if self._playback is None or self._playback.ended or not self.isVisible():
            return
        self._timer.start(self._playback.next_delay_ms(time.monotonic()))

    def _tick(self) -> None:
        if self._playback is None:
            return
        now = time.monotonic()
        changed = self._playback.advance(now)
        if changed:
            self._frame_index = self._playback.index
            self.update()
        if self._playback.ended:
            # 设置页预览按轮循环：每轮仍严格使用配置的帧数/单帧时长/执行时长，
            # 一轮结束后从第一帧重新开始，直到切换动作、停止或隐藏。
            playback = self._playback
            self._playback = ClipPlayback(
                playback.frame_count,
                playback.frame_ms,
                max(1, self._last_total_ms),
                now,
            )
            self._frame_index = 0
            self.update()
            self._schedule()
            return
        self._schedule()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(0, 0, 0, 26), 1.0))
        painter.setBrush(QColor("#F9FAFB"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        if self._frames:
            pixmap = self._frames[self._frame_index % len(self._frames)]
            x = (self.width() - pixmap.width()) // 2
            y = (self.height() - pixmap.height()) // 2
            painter.drawPixmap(x, y, pixmap)
        elif self._message:
            painter.setPen(QColor("#61666B"))
            painter.drawText(
                self.rect().adjusted(12, 12, -12, -12),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._message,
            )
        painter.end()


class PetSettingsDialog(QDialog):
    """All old menu functions plus custom appearance/actions."""

    def __init__(self, owner: "PetWidget", parent=None):
        super().__init__(parent or owner)
        self._owner = owner
        self._loading = False
        self._current_slot = "idle"
        self._saved_actions: dict[str, dict[str, Any]] = {}
        self._draft_actions: dict[str, dict[str, Any]] = {}
        self._dirty = False
        self._preview_spec: ActionSpec | None = None
        self._allow_close = False
        self._swap_undo: tuple[str, str, str | None, str] | None = None
        self._connected = bool(getattr(owner, "connected", False))

        self._persist_timer = QTimer(self)
        self._persist_timer.setSingleShot(True)
        self._persist_timer.timeout.connect(self._persist_now)

        self.setWindowTitle("桌宠设置")
        self.setModal(False)
        self.setMinimumSize(600, 480)
        self.resize(840, 740)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._build_ui()
        self._connect_timers()
        self.reload_from_owner()

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("桌宠设置")
        title.setObjectName("PetSettingsTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.connection_label = QLabel("DSH：未连接（不影响本地设置）")
        self.connection_label.setObjectName("PetConnectionLabel")
        header.addWidget(self.connection_label)
        close_button = QPushButton("关闭")
        close_button.setObjectName("PetSecondaryButton")
        close_button.clicked.connect(self.close)
        header.addWidget(close_button)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._scroll_wrap(self._build_appearance_tab()), "外观")
        self.tabs.addTab(self._scroll_wrap(self._build_actions_tab()), "动作")
        self.tabs.addTab(self._scroll_wrap(self._build_general_tab()), "通用")
        root.addWidget(self.tabs, 1)

        self.action_status = QLabel("")
        self.action_status.setObjectName("PetStatusLabel")
        self.action_status.setWordWrap(True)
        root.addWidget(self.action_status)

        hint = QLabel("外观/通用设置会即时保存；动作编辑可以先预览，确认后再点“保存动作设置”。")
        hint.setObjectName("PetHintLabel")
        root.addWidget(hint)

    def _scroll_wrap(self, page: QWidget) -> QScrollArea:
        """Keep every control reachable on short/high-DPI screens."""
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    def _build_appearance_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        pet_header = QHBoxLayout()
        pet_header.addWidget(QLabel("桌宠形象（点一下即可更换）"))
        pet_header.addStretch(1)
        self.import_pet_button = QPushButton("导入宠物包…")
        self.import_pet_button.setObjectName("PetSmallButton")
        self.import_pet_button.setToolTip("选择一个包含 pet.json 和 spritesheet 的文件夹，校验后复制到 pets/ 并切换。")
        self.import_pet_button.clicked.connect(self._import_pet)
        pet_header.addWidget(self.import_pet_button)
        self.open_pets_button = QPushButton("打开 pets 文件夹")
        self.open_pets_button.setObjectName("PetSmallButton")
        self.open_pets_button.clicked.connect(self._open_pets_folder)
        pet_header.addWidget(self.open_pets_button)
        self.refresh_pets_button = QPushButton("刷新列表")
        self.refresh_pets_button.setObjectName("PetSmallButton")
        self.refresh_pets_button.clicked.connect(self._refresh_pets)
        pet_header.addWidget(self.refresh_pets_button)
        layout.addLayout(pet_header)

        self.pet_list = QListWidget()
        self.pet_list.setViewMode(QListView.ViewMode.IconMode)
        self.pet_list.setFlow(QListView.Flow.LeftToRight)
        self.pet_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.pet_list.setMovement(QListView.Movement.Static)
        self.pet_list.setWrapping(False)
        self.pet_list.setSpacing(6)
        self.pet_list.setIconSize(QSize(82, 88))
        self.pet_list.setGridSize(QSize(122, 122))
        self.pet_list.setFixedHeight(138)
        self.pet_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.pet_list.setToolTip("宠物包来自 pets/ 目录；刷新后会重新扫描。")
        self.pet_list.itemClicked.connect(self._on_pet_clicked)
        layout.addWidget(self.pet_list)
        self.pet_empty_label = QLabel(
            "还没有可用的宠物包。\n把兼容的宠物文件夹放进 pets/，或点上方“导入宠物包…”。\n"
            "需要 pet.json（可选）和 8 列的 spritesheet.webp/png/gif。"
        )
        self.pet_empty_label.setWordWrap(True)
        self.pet_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pet_empty_label.setObjectName("PetHintLabel")
        self.pet_empty_label.setMinimumHeight(92)
        self.pet_empty_label.setVisible(False)
        layout.addWidget(self.pet_empty_label)

        size_row = QGridLayout()
        size_row.addWidget(QLabel("大小尺寸"), 0, 0)
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(50, 250)
        self.scale_slider.setSingleStep(5)
        self.scale_slider.setPageStep(10)
        size_row.addWidget(self.scale_slider, 0, 1)
        self.scale_value = QLabel("100%")
        self.scale_value.setObjectName("PetValueLabel")
        self.scale_value.setMinimumWidth(52)
        size_row.addWidget(self.scale_value, 0, 2)

        size_row.addWidget(QLabel("不透明度"), 1, 0)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(30, 100)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setPageStep(10)
        size_row.addWidget(self.opacity_slider, 1, 1)
        self.opacity_value = QLabel("100%")
        self.opacity_value.setObjectName("PetValueLabel")
        self.opacity_value.setMinimumWidth(52)
        size_row.addWidget(self.opacity_value, 1, 2)
        size_row.setColumnStretch(1, 1)
        layout.addLayout(size_row)

        self.top_check = QCheckBox("窗口置顶")
        self.auto_edge_check = QCheckBox("自动贴边（拖动结束后吸附到最近的左右屏幕边缘）")
        self.bubble_check = QCheckBox("显示气泡框")
        self.status_text_check = QCheckBox("显示状态文字")
        for widget in (
            self.top_check,
            self.auto_edge_check,
            self.bubble_check,
            self.status_text_check,
        ):
            layout.addWidget(widget)

        click_row = QHBoxLayout()
        click_row.addWidget(QLabel("点击桌宠时"))
        self.click_combo = QComboBox()
        for value, label in (
            ("none", "不响应（仍可按住拖动）"),
            ("waving", "播放挥手动作"),
            ("jumping", "播放跳跃动作"),
            ("running", "播放工作动作"),
            ("random", "随机播放一个动作"),
            ("open_settings", "打开这个设置页"),
        ):
            self.click_combo.addItem(label, value)
        click_row.addWidget(self.click_combo, 1)
        layout.addLayout(click_row)

        hover_row = QHBoxLayout()
        hover_row.addWidget(QLabel("鼠标悬停时"))
        self.hover_combo = QComboBox()
        for value in HOVER_ACTIONS:
            label = "不响应" if value == "none" else f"播放「{SLOT_LABELS.get(value, value)}」"
            self.hover_combo.addItem(label, value)
        hover_row.addWidget(self.hover_combo, 1)
        layout.addLayout(hover_row)
        layout.addStretch(1)
        return page

    def _build_actions_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        intro = QLabel(
            "左边选动作，右边调整并预览。触发条件只能从列表选择；"
            "若目标触发条件已被其他动作使用，会自动交换，始终一一对应。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("PetHintLabel")
        layout.addWidget(intro)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.action_list = QListWidget()
        self.action_list.setFixedWidth(198)
        self.action_list.setSpacing(0)
        for slot in STANDARD_STATES:
            item = QListWidgetItem(SLOT_LABELS.get(slot, slot))
            item.setData(Qt.ItemDataRole.UserRole, slot)
            self.action_list.addItem(item)
        self.action_list.currentRowChanged.connect(self._on_action_selected)
        body.addWidget(self.action_list)

        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(10)

        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.addWidget(QLabel("动作名称"), 0, 0)
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(16)
        self.name_edit.setPlaceholderText("例如：开心挥手")
        form.addWidget(self.name_edit, 0, 1, 1, 3)

        form.addWidget(QLabel("触发条件"), 1, 0)
        self.trigger_combo = QComboBox()
        for trigger in TRIGGERS:
            self.trigger_combo.addItem(TRIGGER_LABELS[trigger], trigger)
        form.addWidget(self.trigger_combo, 1, 1, 1, 3)

        form.addWidget(QLabel("播放帧数"), 2, 0)
        self.frames_combo = QComboBox()
        self.frames_combo.setEditable(False)
        self.frames_combo.setAccessibleName("播放帧数")
        self.frames_combo.setToolTip(
            "从该动作第一帧开始播放；只能选择“全部可用帧”或当前宠物实际帧数，不能输入任意数值。"
        )
        form.addWidget(self.frames_combo, 2, 1)
        self.frames_available = QLabel("当前形象最多 0 帧")
        self.frames_available.setObjectName("PetHintLabel")
        form.addWidget(self.frames_available, 2, 2, 1, 2)

        form.addWidget(QLabel("单帧时长"), 3, 0)
        self.frame_ms_spin = QSpinBox()
        self.frame_ms_spin.setRange(FRAME_MS_MIN, FRAME_MS_MAX)
        self.frame_ms_spin.setSingleStep(10)
        self.frame_ms_spin.setSuffix(" ms")
        form.addWidget(self.frame_ms_spin, 3, 1)
        form.addWidget(QLabel("范围 40–2000 ms"), 3, 2, 1, 2)

        form.addWidget(QLabel("执行时长"), 4, 0)
        self.duration_combo = QComboBox()
        self.duration_combo.setEditable(False)
        self.duration_combo.setAccessibleName("执行时长")
        for ms in DURATION_OPTION_MS:
            self.duration_combo.addItem(_duration_label(ms), ms)
        self.duration_combo.setToolTip(
            "只能选择“自动”或固定时长档位；仅一次性动作/点击/悬停/预览使用。"
        )
        form.addWidget(self.duration_combo, 4, 1)
        form.addWidget(QLabel("仅一次性动作/预览使用"), 4, 2, 1, 2)
        form.setColumnStretch(1, 1)
        editor_layout.addLayout(form)

        self.action_hint = QLabel("")
        self.action_hint.setWordWrap(True)
        self.action_hint.setObjectName("PetHintLabel")
        editor_layout.addWidget(self.action_hint)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(12)
        self.preview = ActionPreview()
        preview_row.addWidget(self.preview)
        preview_right = QVBoxLayout()
        self.preview_button = QPushButton("预览此动作")
        self.preview_button.setObjectName("PetSecondaryButton")
        self.preview_button.clicked.connect(self._preview_current_action)
        preview_right.addWidget(self.preview_button)
        self.preview_label = QLabel("预览不会改变桌宠当前状态")
        self.preview_label.setWordWrap(True)
        self.preview_label.setObjectName("PetHintLabel")
        preview_right.addWidget(self.preview_label)
        preview_right.addStretch(1)
        preview_row.addLayout(preview_right, 1)
        editor_layout.addLayout(preview_row)
        editor_layout.addStretch(1)
        body.addWidget(editor, 1)
        layout.addLayout(body, 1)

        buttons = QHBoxLayout()
        self.dirty_label = QLabel("")
        self.dirty_label.setObjectName("PetDirtyLabel")
        buttons.addWidget(self.dirty_label, 1)
        self.swap_undo_button = QPushButton("撤销交换")
        self.swap_undo_button.setObjectName("PetSmallButton")
        self.swap_undo_button.setToolTip("只撤销最近一次触发条件交换；动作的其他改动仍保留。")
        self.swap_undo_button.setEnabled(False)
        self.swap_undo_button.clicked.connect(self._undo_trigger_swap)
        buttons.addWidget(self.swap_undo_button)
        self.reset_action_button = QPushButton("恢复此动作默认")
        self.reset_action_button.setObjectName("PetSmallButton")
        self.reset_action_button.clicked.connect(self._reset_current_action)
        buttons.addWidget(self.reset_action_button)
        self.revert_button = QPushButton("还原未保存更改")
        self.revert_button.setObjectName("PetSecondaryButton")
        self.revert_button.clicked.connect(self._revert_drafts)
        buttons.addWidget(self.revert_button)
        self.save_actions_button = QPushButton("保存动作设置")
        self.save_actions_button.setObjectName("PetPrimaryButton")
        self.save_actions_button.clicked.connect(self._save_actions)
        buttons.addWidget(self.save_actions_button)
        layout.addLayout(buttons)
        return page

    def _build_general_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        self.mute_check = QCheckBox("静音（关闭提示音）")
        self.mute_check.setToolTip("默认静音以保持旧版体验；取消后，完成/请求授权时会播放轻提示音。")
        layout.addWidget(self.mute_check)

        tip = QLabel(
            "静音默认开启。提示音只用于“任务完成”和“请求授权”，不朗读内容、不联网。"
            "本页设置保存于桌宠目录的 pet_config.json；损坏时自动回退到默认值。"
        )
        tip.setWordWrap(True)
        tip.setObjectName("PetHintLabel")
        layout.addWidget(tip)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setObjectName("PetSeparator")
        layout.addWidget(line)

        actions = QHBoxLayout()
        self.visibility_button = QPushButton("隐藏桌宠")
        self.visibility_button.setObjectName("PetSecondaryButton")
        self.visibility_button.clicked.connect(self._toggle_visibility)
        actions.addWidget(self.visibility_button)
        reset_button = QPushButton("恢复默认外观与行为")
        reset_button.setObjectName("PetDangerButton")
        reset_button.setToolTip("恢复旧版默认外观、行为与动作参数；保留当前宠物和窗口位置。")
        reset_button.clicked.connect(self._restore_defaults)
        actions.addWidget(reset_button)
        actions.addStretch(1)
        quit_button = QPushButton("退出桌宠")
        quit_button.setObjectName("PetSecondaryButton")
        quit_button.clicked.connect(self._owner.quit_app)
        actions.addWidget(quit_button)
        layout.addLayout(actions)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------- connections

    def _connect_timers(self) -> None:
        self.scale_slider.valueChanged.connect(self._on_scale_changed)
        self.scale_slider.sliderReleased.connect(self._schedule_persist)
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self.opacity_slider.sliderReleased.connect(self._schedule_persist)
        self.top_check.toggled.connect(lambda v: self._apply_general("always_on_top", v))
        self.auto_edge_check.toggled.connect(lambda v: self._apply_general("auto_edge", v))
        self.bubble_check.toggled.connect(lambda v: self._apply_general("show_bubble", v))
        self.status_text_check.toggled.connect(lambda v: self._apply_general("show_status_text", v))
        self.click_combo.currentIndexChanged.connect(self._on_click_action_changed)
        self.hover_combo.currentIndexChanged.connect(self._on_hover_action_changed)
        self.mute_check.toggled.connect(lambda v: self._apply_general("muted", v))

        self.name_edit.textChanged.connect(self._on_name_changed)
        self.trigger_combo.currentIndexChanged.connect(self._on_trigger_changed)
        self.frames_combo.currentIndexChanged.connect(self._on_frames_changed)
        self.frame_ms_spin.valueChanged.connect(self._on_frame_ms_changed)
        self.duration_combo.currentIndexChanged.connect(self._on_duration_changed)

    def _schedule_persist(self) -> None:
        self._persist_timer.start(220)

    def _set_status(self, text: str, level: str = "ok") -> None:
        colors = {
            "ok": "#233C2C",       # DSH green-900（亮绿用于图标/圆点，文字用深绿）
            "warn": "#DD8629",     # DSH amber-600（state-warn-label）
            "error": "#EC1313",    # DSH red-600（state-error-primary）
            "muted": "#61666B",    # DSH neutral-bluish-700
        }
        self.action_status.setStyleSheet(
            f"color: {colors.get(level, colors['ok'])}; font-size: 12px;"
        )
        self.action_status.setText(text)

    def _persist_now(self) -> bool:
        self._persist_timer.stop()
        ok = self._owner.persist_config()
        if self.isVisible():
            self._inform_general_saved(ok)
        return ok

    def _inform_general_saved(self, ok: bool) -> None:
        if not ok:
            self._set_status(
                "写入失败：设置仅本次运行生效，重启后会丢失。请检查桌宠目录权限后重试。",
                "error",
            )
        elif self._dirty:
            self._set_status("外观/通用设置已保存；动作页仍有未保存更改。", "warn")
        else:
            self._set_status("设置已保存。", "ok")

    def _flush_pending(self) -> None:
        if self._persist_timer.isActive():
            self._persist_timer.stop()
            ok = self._owner.persist_config()
            if not ok and self.isVisible():
                self._inform_general_saved(False)

    # ------------------------------------------------------------- load/sync

    def reload_from_owner(self) -> None:
        """Load current config; action drafts start from the saved state."""
        self._saved_actions = copy.deepcopy(normalize_actions(self._owner.config.get("actions")))
        self._draft_actions = copy.deepcopy(self._saved_actions)
        self._dirty = False
        self._swap_undo = None
        self._set_status("", "ok")
        self._sync_appearance_and_general()
        self._refresh_action_list()
        self._load_action_editor(self._current_slot)
        self.preview.set_message("选择一个动作后点“预览”")
        self.preview_label.setText("预览不会改变桌宠当前状态")

    def _sync_appearance_and_general(self, keep_drafts: bool = True) -> None:
        self._loading = True
        try:
            config = normalize_config(self._owner.config)
            self._owner.config.update(config)
            self._refresh_pet_list()
            self.scale_slider.setValue(int(round(config["scale"] * 100)))
            self.scale_value.setText(f"{int(round(config['scale'] * 100))}%")
            self.opacity_slider.setValue(int(round(config["opacity"] * 100)))
            self.opacity_value.setText(f"{int(round(config['opacity'] * 100))}%")
            self.top_check.setChecked(config["always_on_top"])
            self.auto_edge_check.setChecked(config["auto_edge"])
            self.bubble_check.setChecked(config["show_bubble"])
            self.status_text_check.setChecked(config["show_status_text"])
            self.mute_check.setChecked(config["muted"])
            self._set_combo_data(self.click_combo, config["click_action"])
            self._set_combo_data(self.hover_combo, config["hover_action"])
            self.visibility_button.setText("隐藏桌宠" if self._owner.isVisible() else "显示桌宠")
        finally:
            self._loading = False
        if not keep_drafts:
            self._draft_actions = copy.deepcopy(self._saved_actions)
        self._load_action_editor(self._current_slot)
        self._refresh_action_list()
        self._update_dirty()

    @staticmethod
    def _set_combo_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def sync_from_owner(self) -> None:
        """Sync exterior values while keeping unsaved action drafts."""
        self._sync_appearance_and_general(keep_drafts=True)

    def _refresh_pet_list(self) -> None:
        self.pet_list.blockSignals(True)
        try:
            self.pet_list.clear()
            current_name = self._owner.pet.name if self._owner.pet is not None else None
            for info in self._owner.pets:
                item = QListWidgetItem(thumbnail_for(info, 82, 88), info.display_name or info.name)
                item.setData(Qt.ItemDataRole.UserRole, info.name)
                if info.description:
                    item.setToolTip(info.description)
                self.pet_list.addItem(item)
                if info.name == current_name:
                    self.pet_list.setCurrentItem(item)
            has_pets = bool(self._owner.pets)
            self.pet_list.setVisible(has_pets)
            self.pet_empty_label.setVisible(not has_pets)
        finally:
            self.pet_list.blockSignals(False)

    # ------------------------------------------------------------- general edits

    def _apply_general(self, key: str, value: Any) -> None:
        if self._loading:
            return
        ok = self._owner.apply_setting(key, value)
        self.sync_from_owner()
        self._inform_general_saved(ok)

    def _on_scale_changed(self, value: int) -> None:
        self.scale_value.setText(f"{value}%")
        if self._loading:
            return
        self._owner.set_scale(value / 100.0, persist=False)
        self._schedule_persist()

    def _on_opacity_changed(self, value: int) -> None:
        self.opacity_value.setText(f"{value}%")
        if self._loading:
            return
        self._owner.set_opacity(value / 100.0, persist=False)
        self._schedule_persist()

    def _on_click_action_changed(self, _index: int) -> None:
        if self._loading:
            return
        ok = self._owner.apply_setting("click_action", self.click_combo.currentData())
        self._inform_general_saved(ok)

    def _on_hover_action_changed(self, _index: int) -> None:
        if self._loading:
            return
        ok = self._owner.apply_setting("hover_action", self.hover_combo.currentData())
        self._inform_general_saved(ok)

    def _on_pet_clicked(self, item: QListWidgetItem) -> None:
        name = item.data(Qt.ItemDataRole.UserRole)
        if not name:
            return
        info = next((pet for pet in self._owner.pets if pet.name == name), None)
        if info is None:
            return
        if self._owner.pet is not None and self._owner.pet.name == name:
            return
        if self._owner.switch_pet(info):
            self._sync_appearance_and_general(keep_drafts=True)
            message = f"已切换为「{self._owner.pet.display_name}」。"
            if self._dirty:
                message += " 未保存的动作改动仍保留。"
            if self._owner.last_save_ok:
                self._set_status(message, "warn" if self._dirty else "ok")
            else:
                self._set_status(
                    message + " 但配置写入失败，宠物选择仅本次运行生效。",
                    "error",
                )

    def _refresh_pets(self) -> None:
        self._owner.refresh_pets()
        self._sync_appearance_and_general(keep_drafts=True)
        self._set_status("已重新扫描 pets/ 目录。", "ok")

    def _open_pets_folder(self) -> None:
        import pet_app

        folder = Path(pet_app.APP_PETS_ROOT) / "pets"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._set_status(f"无法打开 pets 文件夹：{exc}", "error")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self._set_status(f"无法打开文件夹，请手动访问：{folder}", "warn")

    def _import_pet(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "选择宠物包文件夹（内含 spritesheet.webp/png/gif）",
            str(Path.cwd()),
        )
        if not folder:
            return
        ok, message = self._owner.import_pet_from(folder)
        if ok:
            self._sync_appearance_and_general(keep_drafts=True)
            self._set_status(message, "ok" if self._owner.last_save_ok else "warn")
        else:
            self._set_status(message, "error")

    def _toggle_visibility(self) -> None:
        self._owner.set_visible(not self._owner.isVisible())
        self.visibility_button.setText("隐藏桌宠" if self._owner.isVisible() else "显示桌宠")

    def _restore_defaults(self) -> None:
        answer = QMessageBox.question(
            self,
            "恢复默认设置",
            "恢复旧版默认外观、行为与动作参数？\n当前宠物和窗口位置会保留。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        ok = self._owner.restore_defaults()
        self.reload_from_owner()
        if ok:
            self._set_status("已恢复默认外观、行为与动作参数（保留当前宠物与窗口位置）。", "ok")
        else:
            self._set_status(
                "已恢复默认值，但配置写入失败；目前仅本次运行生效。请检查桌宠目录权限。",
                "error",
            )

    # ------------------------------------------------------------- action editor

    def _available_frames(self, slot: str) -> int:
        pet = self._owner.pet
        if pet is None:
            return 0
        return len(pet.frame_cells.get(slot, ()))

    def _refresh_action_list(self) -> None:
        self.action_list.blockSignals(True)
        try:
            for row in range(self.action_list.count()):
                item = self.action_list.item(row)
                slot = item.data(Qt.ItemDataRole.UserRole)
                action = self._draft_actions.get(slot, default_action(slot))
                name = str(action.get("name") or SLOT_LABELS.get(slot, slot))
                trigger_label = TRIGGER_LABELS.get(action.get("trigger"), "空闲")
                item.setText(f"{name} · {trigger_label}")
                item.setToolTip(
                    f"「{name}」使用精灵行：{SLOT_LABELS.get(slot, slot)}；触发条件：{trigger_label}"
                )
            row = STANDARD_STATES.index(self._current_slot)
            self.action_list.setCurrentRow(row)
        finally:
            self.action_list.blockSignals(False)

    def _on_action_selected(self, row: int) -> None:
        if row < 0 or row >= len(STANDARD_STATES):
            return
        self._current_slot = STANDARD_STATES[row]
        self._load_action_editor(self._current_slot)
        self.preview.set_message("点“预览此动作”查看当前参数的效果")
        self.preview_label.setText("预览使用右侧当前参数，不需要先保存")

    def _load_action_editor(self, slot: str) -> None:
        self._loading = True
        try:
            action = self._draft_actions.get(slot) or default_action(slot)
            self._current_slot = slot
            self.name_edit.setText(str(action.get("name") or ""))
            self._set_combo_data(self.trigger_combo, str(action.get("trigger") or "idle"))
            available = self._available_frames(slot)
            max_frames = max(0, min(64, available))
            stored = int(action.get("frame_count") or 0)
            self.frames_combo.blockSignals(True)
            try:
                self.frames_combo.clear()
                self.frames_combo.addItem("全部可用帧", 0)
                for count in range(1, max_frames + 1):
                    self.frames_combo.addItem(f"{count} 帧", count)
                if stored != 0 and stored > max_frames:
                    if max_frames <= 0:
                        legacy_label = f"已存 {stored} 帧（当前无可用帧）"
                    else:
                        legacy_label = f"已存 {stored} 帧（实际按 {max_frames} 帧播放）"
                    self.frames_combo.addItem(legacy_label, stored)
                index = self.frames_combo.findData(stored)
                self.frames_combo.setCurrentIndex(index if index >= 0 else 0)
            finally:
                self.frames_combo.blockSignals(False)
            self.frames_combo.setEnabled(available > 0)
            if self._owner.pet is None:
                frames_text = "尚未加载宠物"
            elif available <= 0:
                frames_text = "当前这一帧行没有可用帧"
            elif stored > available and available > 0:
                frames_text = f"当前最多 {available} 帧；已存 {stored} 帧，实际按 {max_frames} 帧播放"
            else:
                frames_text = f"当前最多 {available} 帧"
            self.frames_available.setText(frames_text)
            self.frame_ms_spin.setValue(int(action.get("frame_ms") or 100))
            self._populate_duration_combo(
                int(action.get("duration_ms") or 0), str(action.get("trigger") or "")
            )
            self.preview_button.setEnabled(self._owner.pet is not None and available > 0)
            self.action_hint.setText(self._action_hint(slot, action))
        finally:
            self._loading = False

    def _populate_duration_combo(self, stored: int, trigger: str = "") -> None:
        """Fill allowed duration presets, preserving an imported custom value."""
        self.duration_combo.blockSignals(True)
        try:
            self.duration_combo.clear()
            for ms in DURATION_OPTION_MS:
                label = _duration_label(ms)
                if ms == 0 and trigger == "error":
                    label = "自动（错误至少 3 秒）"
                self.duration_combo.addItem(label, ms)
            if stored not in DURATION_OPTION_MS:
                self.duration_combo.addItem(
                    f"旧配置：{_duration_label(stored)}", stored
                )
            index = self.duration_combo.findData(stored)
            self.duration_combo.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.duration_combo.blockSignals(False)

    def _action_hint(self, slot: str, action: dict[str, Any]) -> str:
        trigger = action.get("trigger")
        sprite = SLOT_LABELS.get(slot, slot)
        if trigger in ("permission", "complete", "error"):
            if trigger == "error":
                base = (
                    f"精灵动作「{sprite}」会在「{TRIGGER_LABELS.get(trigger, trigger)}」时一次性播放；"
                    "错误动画选“自动”时至少保持 3 秒（不足时循环失败帧），"
                    "选固定档位时按该时长播放后回到当前状态。"
                )
            else:
                base = (
                    f"精灵动作「{sprite}」会在「{TRIGGER_LABELS.get(trigger, trigger)}」时一次性播放；"
                    "执行时长选“自动”时按“帧数 × 单帧时长”计算，选固定档位时按该时长播放后回到当前状态。"
                )
        else:
            base = (
                f"精灵动作「{sprite}」由「{TRIGGER_LABELS.get(trigger, trigger)}」触发并持续循环；"
                "执行时长不影响循环状态，但会影响把该动作选作点击/悬停动作或预览时的一次性播放长度。"
            )
        pet = self._owner.pet
        if pet is None:
            return base + "\n当前尚未加载宠物形象，动作暂时无法预览。"
        spec = resolve_actions(
            normalize_actions(self._draft_actions), pet.frame_counts
        )[slot]
        if spec.frame_count <= 0:
            return base + "\n当前形象这一帧行没有可见帧，无法预览。"
        natural = spec.frame_count * spec.frame_ms
        actual = spec.effective_duration_ms()
        effective = (
            f"单次播放 {actual} ms（自然时长 {natural} ms"
            + ("，会提前截止" if actual < natural else "")
            + "）。"
        )
        return base + f"\n当前参数：{spec.frame_count} 帧 × {spec.frame_ms} ms；{effective}"

    def _mark_dirty(self) -> None:
        self._update_dirty()
        # Refresh every row so a trigger swap also updates the other action's
        # tooltip immediately.
        self._refresh_action_list()

    def _update_dirty(self) -> None:
        self._dirty = normalize_actions(self._draft_actions) != normalize_actions(self._saved_actions)
        self.dirty_label.setText("● 有未保存的动作更改" if self._dirty else "")
        self.revert_button.setEnabled(self._dirty)
        self.save_actions_button.setEnabled(self._dirty)
        self.swap_undo_button.setEnabled(bool(self._dirty and self._swap_undo is not None))
        self._refresh_action_reference_combos()
        if self._dirty:
            self._set_status("点“保存动作设置”后写入并立即生效。", "warn")

    def _refresh_action_reference_combos(self) -> None:
        """Keep click/hover choices in sync with custom action names."""
        names = {
            slot: str(
                self._draft_actions.get(slot, {}).get("name")
                or SLOT_LABELS.get(slot, slot)
            )
            for slot in STANDARD_STATES
        }
        was_loading = self._loading
        self._loading = True
        try:
            for index in range(self.click_combo.count()):
                value = self.click_combo.itemData(index)
                if value == "none":
                    label = "不响应（仍可按住拖动）"
                elif value == "random":
                    label = "随机播放一个动作"
                elif value == "open_settings":
                    label = "打开这个设置页"
                else:
                    label = f"播放「{names.get(value, value)}」动作"
                self.click_combo.setItemText(index, label)
            for index in range(self.hover_combo.count()):
                value = self.hover_combo.itemData(index)
                label = "不响应" if value == "none" else f"播放「{names.get(value, value)}」"
                self.hover_combo.setItemText(index, label)
        finally:
            self._loading = was_loading

    def _on_name_changed(self, text: str) -> None:
        if self._loading:
            return
        self._draft_actions[self._current_slot]["name"] = text
        self._mark_dirty()

    def _on_trigger_changed(self, index: int) -> None:
        if self._loading or index < 0:
            return
        trigger = self.trigger_combo.itemData(index)
        draft = {slot: dict(value) for slot, value in self._draft_actions.items()}
        old = draft[self._current_slot].get("trigger")
        if trigger == old:
            return
        owner = next((slot for slot, value in draft.items() if value.get("trigger") == trigger), None)
        current_name = str(draft[self._current_slot].get("name") or SLOT_LABELS[self._current_slot])
        other_name = (
            str(draft[owner].get("name") or SLOT_LABELS[owner]) if owner is not None else "无"
        )
        if owner is not None:
            draft[owner]["trigger"] = old
        draft[self._current_slot]["trigger"] = trigger
        self._draft_actions = draft
        self._swap_undo = (self._current_slot, old, owner, trigger)
        self._load_action_editor(self._current_slot)
        self._mark_dirty()
        if owner is not None:
            self._set_status(
                f"触发条件已交换：「{current_name}」→ {TRIGGER_LABELS[trigger]}；"
                f"「{other_name}」→ {TRIGGER_LABELS[old]}。可点“撤销交换”，保存后生效。",
                "warn",
            )

    def _undo_trigger_swap(self) -> None:
        if self._swap_undo is None:
            return
        slot, old_trigger, owner, target_trigger = self._swap_undo
        draft = {name: dict(value) for name, value in self._draft_actions.items()}
        draft[slot]["trigger"] = old_trigger
        if owner is not None:
            draft[owner]["trigger"] = target_trigger
        self._draft_actions = draft
        self._swap_undo = None
        self._load_action_editor(self._current_slot)
        self._mark_dirty()
        self._set_status("已撤销最近一次触发条件交换（仍需保存动作设置）。", "warn")

    def _on_frames_changed(self, _index: int) -> None:
        if self._loading:
            return
        value = self.frames_combo.currentData()
        if value is None:
            return
        self._draft_actions[self._current_slot]["frame_count"] = int(value)
        self._action_hint_after_change()
        self._mark_dirty()

    def _on_frame_ms_changed(self, value: int) -> None:
        if self._loading:
            return
        self._draft_actions[self._current_slot]["frame_ms"] = int(value)
        self._action_hint_after_change()
        self._mark_dirty()

    def _on_duration_changed(self, _index: int) -> None:
        if self._loading:
            return
        value = self.duration_combo.currentData()
        if value is None:
            return
        self._draft_actions[self._current_slot]["duration_ms"] = int(value)
        self._action_hint_after_change()
        self._mark_dirty()

    def _action_hint_after_change(self) -> None:
        action = self._draft_actions.get(self._current_slot, {})
        self.action_hint.setText(self._action_hint(self._current_slot, action))

    def _preview_current_action(self) -> None:
        pet = self._owner.pet
        if pet is None:
            self.preview.set_message("请先在“外观”页选择一个宠物形象")
            self.preview_label.setText("没有宠物可供预览")
            return
        slot = self._current_slot
        actions = normalize_actions(self._draft_actions)
        specs = resolve_actions(actions, pet.frame_counts)
        spec = specs[slot]
        if spec.frame_count <= 0:
            self.preview.set_message("当前形象没有可播放的帧")
            self.preview_label.setText("无法预览")
            return
        frames: list[QPixmap] = []
        for index in range(spec.frame_count):
            image = frame_image(pet, slot, index)
            if image is None or image.isNull():
                continue
            pixmap = QPixmap.fromImage(image)
            if pixmap.isNull():
                continue
            frames.append(
                pixmap.scaled(
                    QSize(156, 150),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        if not frames:
            self.preview.set_message("当前形象没有可播放的帧")
            self.preview_label.setText("无法预览")
            return
        duration = spec.effective_duration_ms()
        self._preview_spec = spec
        self.preview.play(frames, spec.frame_ms, duration)
        self.preview_label.setText(
            f"{spec.name}：{spec.frame_count} 帧 × {spec.frame_ms} ms，"
            f"每轮 {duration} ms，自动循环播放（再次点预览会从第一帧重播）"
        )

    def _reset_current_action(self) -> None:
        slot = self._current_slot
        draft = {name: dict(value) for name, value in self._draft_actions.items()}
        old_trigger = draft[slot].get("trigger")
        reset = default_action(slot)
        owner = next(
            (name for name, value in draft.items() if value.get("trigger") == reset["trigger"]),
            None,
        )
        if owner is not None and owner != slot:
            draft[owner]["trigger"] = old_trigger
        draft[slot] = reset
        self._draft_actions = draft
        self._swap_undo = None
        self._load_action_editor(slot)
        self._mark_dirty()
        if self._dirty:
            self._set_status("已把此动作恢复为默认值（尚未保存）。", "warn")
        else:
            self._set_status("此动作已经是默认值。", "ok")

    def _revert_drafts(self) -> None:
        self._draft_actions = copy.deepcopy(self._saved_actions)
        self._swap_undo = None
        self._load_action_editor(self._current_slot)
        self._refresh_action_list()
        self._update_dirty()
        self._set_status("已还原未保存的动作更改。", "ok")

    def _save_actions(self) -> bool:
        if not self._dirty:
            return True
        normalized = normalize_actions(self._draft_actions)
        owner_ok = self._owner.save_action_settings(normalized)
        if not owner_ok:
            self._set_status(
                "保存失败：无法写入配置文件，改动尚未生效。请检查桌宠目录权限后重试。",
                "error",
            )
            return False
        self._saved_actions = copy.deepcopy(normalized)
        self._draft_actions = copy.deepcopy(normalized)
        self._swap_undo = None
        self._load_action_editor(self._current_slot)
        self._refresh_action_list()
        self._update_dirty()
        self._set_status("动作设置已保存并立即生效。", "ok")
        return True

    # ------------------------------------------------------------- window chrome

    def set_connection(self, connected: bool) -> None:
        self._connected = bool(connected)
        self.connection_label.setText(
            "DSH：已连接" if self._connected else "DSH：未连接（不影响本地设置）"
        )

    def open_at(self, global_pos=None) -> None:
        if not self.isVisible():
            self.reload_from_owner()
            self.set_connection(self._owner.connected)
        screen = self.screen() or self._owner.screen()
        if screen is not None:
            area = screen.availableGeometry()
            width = max(600, min(self.width(), area.width() - 24))
            height = max(480, min(self.height(), area.height() - 24))
            if (width, height) != (self.width(), self.height()):
                self.resize(width, height)
        self.show()
        self.raise_()
        self.activateWindow()
        if screen is not None:
            area = screen.availableGeometry()
            if global_pos is not None:
                x = global_pos.x() - 28
                y = global_pos.y() - 28
            else:
                x, y = self.x(), self.y()
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
            self.move(x, y)

    def _confirm_unsaved(self) -> bool:
        """Ask before any close path discards action drafts."""
        if not self._dirty:
            return True
        answer = QMessageBox.question(
            self,
            "有未保存的动作更改",
            "动作页有尚未保存的更改。关闭前要保存吗？",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            return bool(self._save_actions())
        self._draft_actions = copy.deepcopy(self._saved_actions)
        self._swap_undo = None
        self._dirty = False
        self._load_action_editor(self._current_slot)
        self._refresh_action_list()
        self._update_dirty()
        return True

    def _request_close(self) -> bool:
        if self._allow_close:
            return True
        if not self._confirm_unsaved():
            return False
        self._allow_close = True
        return True

    def request_quit(self) -> bool:
        if self._allow_close:
            return True
        if not self._request_close():
            return False
        try:
            self.close()
        finally:
            self._allow_close = False
        return True

    def force_close(self) -> None:
        self._allow_close = True
        try:
            super().close()
        finally:
            self._allow_close = False

    def reject(self) -> None:
        if not self._request_close():
            return
        try:
            super().reject()
        finally:
            self._allow_close = False

    def hideEvent(self, event):
        self._flush_pending()
        self.preview.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        if not self._request_close():
            event.ignore()
            return
        try:
            self._flush_pending()
            self.preview.stop()
            super().closeEvent(event)
        finally:
            self._allow_close = False
