# -*- coding: utf-8 -*-
"""Integration tests for the refactored widget and right-click settings page."""
from __future__ import annotations

import os
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import pet_app  # noqa: E402
from animation_model import (  # noqa: E402
    SLOT_LABELS,
    STANDARD_STATES,
    default_actions,
    normalize_actions,
    swap_trigger,
)
from pet_config import default_config, load_config  # noqa: E402
from pet_loader import inspect_pet, load_pet, scan_pets  # noqa: E402
from pet_settings import DURATION_OPTION_MS  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


class WidgetTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._extra_pet_dir = None
        infos = scan_pets([HERE])
        if len(infos) < 2 and infos:
            # Keep the two-pet tests meaningful when the working tree only has
            # one bundled pet. Clone into the OS temp dir; never touch pets/.
            cls._extra_pet_dir = Path(tempfile.mkdtemp(prefix="dsh-pet-widget-"))
            clone = cls._extra_pet_dir / f"{infos[0].name}-variant"
            shutil.copytree(infos[0].path, clone)
            meta_path = clone / "pet.json"
            meta = (
                json.loads(meta_path.read_text(encoding="utf-8"))
                if meta_path.is_file()
                else {}
            )
            meta["id"] = f"{infos[0].name}-variant"
            meta["displayName"] = "测试备用"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            infos.append(inspect_pet(clone))
        cls.infos = infos
        cls.pet = load_pet(cls.infos[0])

    @classmethod
    def tearDownClass(cls):
        if cls._extra_pet_dir is not None:
            shutil.rmtree(cls._extra_pet_dir, ignore_errors=True)

    def setUp(self):
        self.tmp = HERE / ".tmp_test" / f"widget_{os.getpid()}_{self._testMethodName}"
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self._old_config_file = pet_app.CONFIG_FILE
        self._old_pets_root = pet_app.APP_PETS_ROOT
        pet_app.CONFIG_FILE = self.tmp / "pet_config.json"
        self.widget = pet_app.PetWidget(self.pet, default_config(), list(self.infos))
        self.sender_calls = []
        self.widget.set_command_sender(lambda command: self.sender_calls.append(command))
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        dialog = self.widget._settings_dialog
        if dialog is not None:
            dialog.force_close()
        self.widget.close()
        self.app.processEvents()
        pet_app.CONFIG_FILE = self._old_config_file
        pet_app.APP_PETS_ROOT = self._old_pets_root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def finish_playback(self):
        self.assertIsNotNone(self.widget._playback)
        self.widget._playback.deadline = time.monotonic() - 1.0
        self.widget._on_frame_tick()
        self.app.processEvents()

    def select_combo_data(self, combo, value):
        index = combo.findData(value)
        if index < 0:
            self.fail(f"下拉选项中没有 {value!r}")
        combo.setCurrentIndex(index)


class BehaviorTests(WidgetTestBase):
    def test_business_mode_is_decoupled_from_sprite_slot(self):
        widget = self.widget
        widget.apply_behavior("mode:running", "开始新任务", "user")
        self.assertEqual(widget._business_mode, "running")
        self.assertEqual(widget._playback_slot, "running")
        self.assertEqual(widget._playback_loop, True)

        actions = default_actions()
        actions["review"]["trigger"] = "running"
        actions["running"]["trigger"] = "review"
        self.assertTrue(widget.save_action_settings(actions))
        widget.apply_behavior("mode:running", "继续工作", "activity")
        self.assertEqual(widget._business_mode, "running")
        self.assertEqual(widget._playback_slot, "review")
        self.assertEqual(widget._playback_loop, True)

    def test_trigger_remap_and_permission_fallback(self):
        widget = self.widget
        widget.apply_behavior("trigger:permission", "pwsh", "activity")
        self.assertEqual(widget._once_trigger, "permission")
        self.assertEqual(widget._playback_slot, "jumping")
        self.assertEqual(widget._business_mode, "waiting")
        self.assertFalse(widget._playback_loop)
        self.assertIn("等待授权确认", widget._bubble._title_label.text())

        self.finish_playback()
        self.assertEqual(widget._once_trigger, None)
        self.assertEqual(widget._playback_slot, "waiting")
        self.assertTrue(widget._playback_loop)

        # Swapping triggers redirects permission to the waving sprite row.
        swapped = swap_trigger(default_actions(), "jumping", "complete")
        self.assertTrue(widget.save_action_settings(swapped))
        widget.apply_behavior("trigger:permission", "bash", "activity")
        self.assertEqual(widget._playback_slot, "waving")
        self.assertEqual(widget._once_trigger, "permission")

    def test_import_pet_copies_into_pets_and_switches(self):
        widget = self.widget
        root = self.tmp / "import_root"
        root.mkdir()
        source = self.tmp / "incoming" / "stickman"
        shutil.copytree(HERE / "pets" / "stickman", source)
        pet_app.APP_PETS_ROOT = root
        ok, message = widget.import_pet_from(source)
        self.assertTrue(ok, message)
        self.assertEqual([info.name for info in widget.pets], ["stickman"])
        self.assertEqual(widget.pet.name, "stickman")
        self.assertTrue((root / "pets" / "stickman" / "spritesheet.webp").is_file())
        ok2, message2 = widget.import_pet_from(source)
        self.assertFalse(ok2)
        self.assertIn("已存在同名", message2)

    def test_per_action_frame_count_duration_and_name(self):
        widget = self.widget
        actions = default_actions()
        actions["jumping"].update(
            {"name": "跳跳", "frame_count": 3, "frame_ms": 80, "duration_ms": 333}
        )
        self.assertTrue(widget.save_action_settings(actions))
        widget.apply_behavior("trigger:permission", "tool", "activity")
        playback = widget._playback
        self.assertEqual(playback.frame_count, 3)
        self.assertEqual(playback.frame_ms, 80)
        remaining = playback.deadline - time.monotonic()
        self.assertGreater(remaining, 0.2)
        self.assertLess(remaining, 0.5)
        self.assertEqual(widget._specs["jumping"].name, "跳跳")

        # Stored count larger than another pet's frames is clamped at runtime.
        actions["jumping"]["frame_count"] = 64
        widget.save_action_settings(actions)
        self.assertEqual(widget._specs["jumping"].frame_count, len(self.pet.frame_cells["jumping"]))

    def test_completion_now_plays_animation_and_keeps_bubble(self):
        widget = self.widget
        widget.set_task_title("优化桌宠")
        widget.set_action("全部完成", "ok", "summary")
        widget.apply_behavior("trigger:complete", "done", "complete")
        self.assertTrue(widget._completed)
        self.assertEqual(widget._once_trigger, "complete")
        self.assertEqual(widget._playback_slot, "waving")
        self.assertFalse(widget._playback_loop)
        self.assertTrue(widget._bubble.isVisible())
        title = widget._bubble._title_label.text()
        self.assertIn("任务完成", title)
        self.assertIn("全部完成", widget._bubble._body_label.text())
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_DONE)

        widget._on_completed_timeout()
        self.assertFalse(widget._bubble.isVisible())
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_HIDDEN)
        self.finish_playback()
        self.assertEqual(widget._playback_slot, "waiting")
        self.assertEqual(widget._business_mode, "waiting")

    def test_completion_timers_restore_idle(self):
        widget = self.widget
        widget.apply_behavior("mode:waiting", "等待你的输入", "activity")
        widget.apply_behavior("trigger:complete", "任务完成", "activity")
        self.assertTrue(widget._completed)
        self.assertEqual(widget._completed_timer.interval(), 10000)
        self.assertEqual(widget._waiting_timer.interval(), 20000)
        self.assertTrue(widget._completed_timer.isActive())
        self.assertTrue(widget._waiting_timer.isActive())

        # 完成动画结束只切回 waiting 播放，不应提前取消完成/空闲定时器。
        self.finish_playback()
        self.assertEqual(widget._business_mode, "waiting")
        self.assertTrue(widget._completed_timer.isActive())
        self.assertTrue(widget._waiting_timer.isActive())

        widget._on_completed_timeout()
        self.assertFalse(widget._bubble.isVisible())
        self.assertEqual(widget._business_mode, "waiting")
        self.assertTrue(widget._waiting_timer.isActive())

        widget._on_waiting_timeout()
        self.assertEqual(widget._business_mode, "idle")
        self.assertEqual(widget._playback_slot, "idle")
        self.assertIsNone(widget._once_trigger)

    def test_bubble_interrupt_hover_and_user_reset(self):
        widget = self.widget
        widget.apply_behavior("mode:running", "开始新任务", "user")
        self.assertTrue(widget._bubble.isVisible())
        widget._bubble._hovered = False
        widget._refresh_circle_business()
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_HIDDEN)
        widget._bubble._hovered = True
        widget._refresh_circle_business()
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_INTERRUPT)

        widget._circle.set_mode(pet_app.StatusCircle.MODE_INTERRUPT)
        widget._on_circle_clicked()
        self.assertTrue(widget._interrupted)
        self.assertEqual(self.sender_calls, ["interrupt"])
        self.assertIn("已中断", widget._bubble._title_label.text())
        widget._bubble._hovered = False
        widget._refresh_circle_business()
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_HIDDEN)

        widget.apply_behavior("mode:running", "新任务", "user")
        self.assertFalse(widget._interrupted)
        self.assertNotIn("已中断", widget._bubble._title_label.text())
        self.assertIn("新任务", widget._bubble._title_label.text())

    def test_waiting_keeps_title_and_ai_summary(self):
        widget = self.widget
        widget.apply_behavior("mode:running", "任务标题", "user")
        widget.set_action("AI 总结", "ok", "summary")
        widget.apply_behavior("mode:waiting", "等待你的输入", "activity")
        self.assertTrue(widget._bubble.isVisible())
        self.assertIn("任务标题", widget._bubble._title_label.text())
        self.assertIn("等待你的输入", widget._bubble._title_label.text())
        self.assertEqual(widget._bubble._body_label.text(), "AI 总结")

    def test_reconnect_sync_clears_stale_bubble_but_keeps_running_feedback(self):
        widget = self.widget
        widget.apply_behavior("mode:running", "旧任务", "user")
        widget.set_action("正在重构模块", "ok", "action")
        widget.set_task_title("旧任务标题")
        widget.apply_behavior("trigger:complete", "done", "complete")
        self.assertTrue(widget._completed)
        self.assertTrue(widget._completed_timer.isActive())
        self.assertTrue(widget._bubble.isVisible())

        # DSH restart/reconnect: SessionStart must drop the old task display.
        widget.apply_behavior("mode:idle", "DSH 已启动", "session")
        self.assertFalse(widget._completed)
        self.assertFalse(widget._completed_timer.isActive())
        self.assertFalse(widget._waiting_timer.isActive())
        self.assertFalse(widget._bubble.isVisible())
        self.assertEqual(widget._model.title, "")
        self.assertEqual(widget._task_text, "")
        self.assertEqual(widget._model.body, "")
        self.assertEqual(widget._business_mode, "idle")

        # A waiting-mode snapshot restores the animation, not a stale bubble.
        widget.apply_behavior("mode:waiting", "等待你的输入", "sync")
        self.assertEqual(widget._business_mode, "waiting")
        self.assertEqual(widget._playback_slot, "waiting")
        self.assertFalse(widget._bubble.isVisible())

        # A running snapshot after an action should still explain what it is
        # doing instead of showing a title with an empty status phrase.
        widget.apply_behavior("mode:running", "任务进行中", "activity")
        widget.set_task_title("新任务")
        self.assertTrue(widget._bubble.isVisible())
        title = widget._bubble._title_label.text()
        self.assertIn("新任务", title)
        self.assertIn("执行任务", title)

    def test_bubble_tracks_characters_and_is_centered_above_pet(self):
        widget = self.widget
        widget.move(200, 200)
        widget.apply_behavior("mode:running", "开始新任务", "user")
        self.app.processEvents()
        bubble = widget._bubble
        self.assertTrue(bubble.isVisible())
        card_w = bubble.width() - 2 * pet_app.BUBBLE_SHADOW_M
        self.assertEqual(
            bubble.x() + pet_app.BUBBLE_SHADOW_M,
            widget.x() + (widget.width() - card_w) // 2,
        )
        # 无圆圈时没有右侧空白；hover 出现中断圆圈时才扩宽，中心线保持不变。
        widget._on_bubble_hover(False)
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_HIDDEN)
        hidden_w = bubble.width() - 2 * pet_app.BUBBLE_SHADOW_M
        widget._on_bubble_hover(True)
        self.app.processEvents()
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_INTERRUPT)
        visible_w = bubble.width() - 2 * pet_app.BUBBLE_SHADOW_M
        self.assertEqual(
            visible_w,
            hidden_w + pet_app.BUBBLE_CIRCLE_D + pet_app.BUBBLE_CIRCLE_GAP,
        )
        self.assertEqual(
            bubble.x() + pet_app.BUBBLE_SHADOW_M,
            widget.x() + (widget.width() - visible_w) // 2,
        )
        widget._on_bubble_hover(False)
        self.app.processEvents()
        self.assertEqual(widget._circle.mode(), pet_app.StatusCircle.MODE_HIDDEN)
        self.assertEqual(bubble.width() - 2 * pet_app.BUBBLE_SHADOW_M, hidden_w)

    def test_click_actions_and_validation(self):
        widget = self.widget
        widget.apply_setting("click_action", "waving")
        widget._perform_click_action()
        self.assertEqual(widget._once_trigger, "manual")
        self.assertEqual(widget._playback_slot, "waving")
        self.finish_playback()
        widget.apply_setting("click_action", "open_settings")
        widget._perform_click_action()
        self.assertIsNotNone(widget._settings_dialog)
        self.assertTrue(widget._settings_dialog.isVisible())
        widget._settings_dialog.close()
        # arbitrary strings are rejected by normalization
        widget.apply_setting("click_action", "exec(evil)")
        self.assertEqual(widget.config["click_action"], "none")


class AppearanceAndPersistenceTests(WidgetTestBase):
    def test_general_settings_apply_and_persist(self):
        widget = self.widget
        widget.set_scale(1.5)
        self.assertEqual((widget.width(), widget.height()), (288, 312))
        widget.set_opacity(0.6)
        self.assertAlmostEqual(widget.windowOpacity(), 0.6, places=2)
        widget.set_always_on_top(False)
        self.assertFalse(bool(widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        self.assertTrue(widget.isVisible())
        widget.set_always_on_top(True)
        self.assertTrue(bool(widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        widget.set_show_status_text(True)
        widget.set_show_bubble(False)
        widget.set_muted(False)
        widget.apply_setting("hover_action", "none")
        widget.apply_setting("click_action", "jumping")
        widget.set_auto_edge(True)
        self.assertTrue(widget.config["auto_edge"])
        screen = QApplication.primaryScreen().availableGeometry()
        self.assertTrue(
            abs(widget.x() - (screen.left() + pet_app.EDGE_MARGIN)) <= 1
            or abs(
                (screen.right() - widget.width() - pet_app.EDGE_MARGIN + 1) - widget.x()
            )
            <= 1,
            "pet should dock to the nearest horizontal edge",
        )
        widget.set_visible(False)
        self.assertFalse(widget.isVisible())
        self.assertFalse(widget._timer.isActive())
        widget.set_visible(True)
        self.assertTrue(widget.isVisible())

        loaded = load_config(pet_app.CONFIG_FILE)
        self.assertEqual(loaded["scale"], 1.5)
        self.assertEqual(loaded["opacity"], 0.6)
        self.assertTrue(loaded["always_on_top"])
        self.assertTrue(loaded["show_status_text"])
        self.assertFalse(loaded["show_bubble"])
        self.assertFalse(loaded["muted"])
        self.assertEqual(loaded["hover_action"], "none")
        self.assertEqual(loaded["click_action"], "jumping")
        self.assertTrue(loaded["auto_edge"])

    def test_restore_defaults_keeps_pet_and_position(self):
        widget = self.widget
        original_pet = widget.pet.name
        widget.move(123, 234)
        widget._config["x"], widget._config["y"] = 123, 234
        widget.set_scale(1.5)
        widget.set_opacity(0.5)
        widget.set_muted(False)
        widget.apply_setting("click_action", "waving")
        actions = default_actions()
        actions["waving"]["name"] = "自定义"
        widget.save_action_settings(actions)
        widget.restore_defaults()
        self.assertEqual(widget.pet.name, original_pet)
        self.assertEqual(widget.config["pet"], original_pet)
        self.assertEqual((widget.x(), widget.y()), (123, 234))
        self.assertEqual(widget.config["scale"], 1.0)
        self.assertEqual(widget.config["opacity"], 1.0)
        self.assertTrue(widget.config["muted"])
        self.assertEqual(widget.config["click_action"], "none")
        self.assertEqual(widget.config["actions"], default_actions())
        self.assertEqual(load_config(pet_app.CONFIG_FILE)["actions"], default_actions())

    def test_switch_pet_loads_only_active_sheet_and_refresh(self):
        widget = self.widget
        other = next(info for info in self.infos if info.name != widget.pet.name)
        self.assertTrue(widget.switch_pet(other))
        self.assertEqual(widget.pet.name, other.name)
        self.assertEqual(widget.config["pet"], other.name)
        self.assertEqual(load_config(pet_app.CONFIG_FILE)["pet"], other.name)
        self.assertGreater(len(widget.pet.frame_cells["idle"]), 0)

        # Use a temporary pet root to exercise refresh/removal without touching repo assets.
        root = self.tmp / "pets_root"
        src = HERE / "pets" / "stickman"
        shutil.copytree(src, root / "pets" / "stickman")
        pet_app.APP_PETS_ROOT = root
        widget.refresh_pets()
        self.assertEqual([p.name for p in widget.pets], ["stickman"])
        self.assertEqual(widget.pet.name, "stickman")

        copy_dir = root / "pets" / "stickman-copy"
        shutil.copytree(src, copy_dir)
        import json

        meta_path = copy_dir / "pet.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["id"] = "stickman-copy"
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        widget.refresh_pets()
        self.assertEqual(len(widget.pets), 2)

        shutil.rmtree(root / "pets" / "stickman")
        widget.refresh_pets()
        self.assertEqual(widget.pet.name, "stickman-copy")
        shutil.rmtree(copy_dir)
        widget.refresh_pets()
        self.assertIsNone(widget.pet)
        self.assertEqual(widget.pets, [])


class SettingsDialogTests(WidgetTestBase):
    def open_dialog(self):
        self.widget.open_settings()
        self.app.processEvents()
        dialog = self.widget._settings_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.isVisible())
        return dialog

    def test_pet_cards_switch_in_one_click(self):
        dialog = self.open_dialog()
        self.assertEqual(dialog.pet_list.count(), len(self.infos))
        other = next(info for info in self.infos if info.name != self.widget.pet.name)
        target = next(
            dialog.pet_list.item(row)
            for row in range(dialog.pet_list.count())
            if dialog.pet_list.item(row).data(Qt.ItemDataRole.UserRole) == other.name
        )
        dialog._on_pet_clicked(target)
        self.app.processEvents()
        self.assertEqual(self.widget.pet.name, other.name)
        self.assertEqual(load_config(pet_app.CONFIG_FILE)["pet"], other.name)
        self.assertIn("已切换", dialog.action_status.text())

    def test_general_controls_apply_immediately_and_are_debounced(self):
        dialog = self.open_dialog()
        dialog.mute_check.setChecked(False)
        self.assertFalse(self.widget.config["muted"])
        dialog.top_check.setChecked(False)
        self.assertFalse(self.widget.config["always_on_top"])
        dialog.auto_edge_check.setChecked(True)
        self.assertTrue(self.widget.config["auto_edge"])
        dialog.bubble_check.setChecked(False)
        self.assertFalse(self.widget.config["show_bubble"])
        dialog.status_text_check.setChecked(True)
        self.assertTrue(self.widget.config["show_status_text"])
        dialog.scale_slider.setValue(125)
        self.app.processEvents()
        self.assertEqual(self.widget.config["scale"], 1.25)
        dialog.opacity_slider.setValue(70)
        self.assertEqual(self.widget.config["opacity"], 0.7)
        dialog._flush_pending()
        loaded = load_config(pet_app.CONFIG_FILE)
        self.assertEqual(loaded["scale"], 1.25)
        self.assertEqual(loaded["opacity"], 0.7)
        self.assertFalse(loaded["muted"])
        self.assertFalse(loaded["always_on_top"])
        self.assertTrue(loaded["auto_edge"])
        self.assertFalse(loaded["show_bubble"])
        self.assertTrue(loaded["show_status_text"])

    def test_action_draft_preview_then_save(self):
        dialog = self.open_dialog()
        dialog.tabs.setCurrentIndex(1)  # 动作页，保证预览画布可见并真正走定时器
        self.app.processEvents()
        self.assertFalse(dialog.save_actions_button.isEnabled())
        row = STANDARD_STATES.index("jumping")
        dialog.action_list.setCurrentRow(row)
        dialog.name_edit.setText("跳跳")
        self.select_combo_data(dialog.frames_combo, 2)
        dialog.frame_ms_spin.setValue(60)
        self.select_combo_data(dialog.duration_combo, 0)
        dialog.trigger_combo.setCurrentIndex(dialog.trigger_combo.findData("complete"))
        self.assertTrue(dialog._dirty)
        self.assertTrue(dialog.save_actions_button.isEnabled())
        self.assertIn("已交换", dialog.action_status.text())
        self.assertTrue(dialog.swap_undo_button.isEnabled())
        dialog._preview_current_action()
        self.app.processEvents()
        self.assertEqual(dialog.preview.preview_info(), (2, 60, 120))
        # 一轮 120ms 结束后应自动开始下一轮，而不是停在最后一帧。
        deadline = time.monotonic() + 0.35
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(dialog.preview.is_playing(), "预览播放完一轮后应自动循环")
        self.assertEqual(dialog.preview.preview_info(), (2, 60, 120))

        # Preview does not persist or alter the live runtime.
        self.assertEqual(self.widget._specs["jumping"].trigger, "permission")
        self.assertEqual(self.widget.config["actions"]["jumping"]["frame_count"], 0)
        self.assertTrue(dialog._dirty)

        dialog._save_actions()
        self.app.processEvents()
        self.assertFalse(dialog._dirty)
        saved = normalize_actions(self.widget.config["actions"])
        self.assertEqual(saved["jumping"]["name"], "跳跳")
        self.assertEqual(saved["jumping"]["frame_count"], 2)
        self.assertEqual(saved["jumping"]["frame_ms"], 60)
        self.assertEqual(saved["jumping"]["trigger"], "complete")
        self.assertEqual(saved["waving"]["trigger"], "permission")
        self.assertEqual(self.widget._specs["jumping"].trigger, "complete")
        self.assertEqual(len(set(a["trigger"] for a in saved.values())), 9)
        self.assertIn("已保存", dialog.action_status.text())
        self.assertEqual(load_config(pet_app.CONFIG_FILE)["actions"]["jumping"]["name"], "跳跳")

        # Runtime immediately uses the saved name/frame count for completion.
        self.widget.apply_behavior("trigger:complete", "", "complete")
        self.assertEqual(self.widget._playback_slot, "jumping")
        self.assertEqual(self.widget._playback.frame_count, 2)
        self.assertEqual(self.widget._specs["jumping"].name, "跳跳")

    def test_action_frame_and_duration_are_option_only(self):
        dialog = self.open_dialog()
        dialog.tabs.setCurrentIndex(1)
        dialog.action_list.setCurrentRow(STANDARD_STATES.index("waving"))
        self.app.processEvents()
        available = len(self.widget.pet.frame_cells["waving"])
        self.assertGreater(available, 0)
        frames = dialog.frames_combo
        durations = dialog.duration_combo
        self.assertFalse(frames.isEditable(), "帧数只能是选项，不能自由输入")
        self.assertFalse(durations.isEditable(), "执行时长只能是选项，不能自由输入")
        self.assertEqual(
            [frames.itemData(i) for i in range(frames.count())],
            [0] + list(range(1, available + 1)),
        )
        self.assertEqual(
            [durations.itemData(i) for i in range(durations.count())],
            list(DURATION_OPTION_MS),
        )
        self.select_combo_data(frames, 1)
        self.select_combo_data(durations, 1000)
        self.assertEqual(dialog._draft_actions["waving"]["frame_count"], 1)
        self.assertEqual(dialog._draft_actions["waving"]["duration_ms"], 1000)
        self.assertEqual(frames.currentText(), "1 帧")
        self.assertEqual(durations.currentText(), "1 秒")
        self.assertIn("单次播放 1000 ms", dialog.action_hint.text())
        self.assertTrue(dialog._dirty)

    def test_legacy_custom_values_are_preserved_as_options(self):
        available = len(self.widget.pet.frame_cells["waving"])
        self.assertGreater(available, 0)
        actions = default_actions()
        actions["waving"]["frame_count"] = available + 3
        actions["waving"]["duration_ms"] = 750
        self.assertTrue(self.widget.save_action_settings(actions))
        dialog = self.open_dialog()
        dialog.tabs.setCurrentIndex(1)
        dialog.action_list.setCurrentRow(STANDARD_STATES.index("waving"))
        self.app.processEvents()
        self.assertEqual(dialog.frames_combo.currentData(), available + 3)
        self.assertIn("已存", dialog.frames_combo.currentText())
        self.assertIn(f"实际按 {available} 帧播放", dialog.frames_combo.currentText())
        self.assertEqual(dialog.duration_combo.currentData(), 750)
        self.assertIn("旧配置", dialog.duration_combo.currentText())
        self.assertFalse(dialog._dirty, "仅打开设置不应把旧配置改成新档位")
        self.assertEqual(dialog._draft_actions["waving"]["frame_count"], available + 3)
        self.assertEqual(dialog._draft_actions["waving"]["duration_ms"], 750)

    def test_close_discards_unsaved_actions_and_reset_restores_defaults(self):
        dialog = self.open_dialog()
        row = STANDARD_STATES.index("waving")
        dialog.action_list.setCurrentRow(row)
        dialog.name_edit.setText("未保存名字")
        self.select_combo_data(dialog.frames_combo, 1)
        self.assertTrue(dialog._dirty)
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard
        ):
            dialog.close()
        self.app.processEvents()
        self.assertEqual(self.widget.config["actions"]["waving"]["name"], "挥手")
        self.widget.open_settings()
        self.app.processEvents()
        dialog = self.widget._settings_dialog
        self.assertEqual(dialog.name_edit.text(), "挥手")
        self.assertFalse(dialog._dirty)

    def test_close_guard_save_cancel_and_discard(self):
        dialog = self.open_dialog()
        dialog.action_list.setCurrentRow(STANDARD_STATES.index("waving"))
        dialog.name_edit.setText("关页前要保存")
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel
        ):
            dialog.close()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog._dirty)
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Save
        ):
            dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog._dirty)
        self.assertEqual(self.widget.config["actions"]["waving"]["name"], "关页前要保存")
        self.assertEqual(load_config(pet_app.CONFIG_FILE)["actions"]["waving"]["name"], "关页前要保存")

        self.widget.open_settings()
        self.app.processEvents()
        dialog = self.widget._settings_dialog
        dialog.name_edit.setText("放弃这个草稿")
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard
        ):
            dialog.close()
        self.assertEqual(self.widget.config["actions"]["waving"]["name"], "关页前要保存")
        self.assertEqual(dialog._draft_actions["waving"]["name"], "关页前要保存")

    def test_trigger_swap_is_visible_and_undoable_and_combo_labels_follow_names(self):
        dialog = self.open_dialog()
        dialog.action_list.setCurrentRow(STANDARD_STATES.index("waving"))
        dialog.name_edit.setText("庆祝")
        waving_index = dialog.click_combo.findData("waving")
        self.assertIn("庆祝", dialog.click_combo.itemText(waving_index))
        dialog.trigger_combo.setCurrentIndex(dialog.trigger_combo.findData("error"))
        self.assertEqual(dialog._draft_actions["waving"]["trigger"], "error")
        self.assertEqual(dialog._draft_actions["failed"]["trigger"], "complete")
        self.assertIn("已交换", dialog.action_status.text())
        self.assertIn("出错", dialog.action_status.text())
        self.assertTrue(dialog.swap_undo_button.isEnabled())
        dialog._undo_trigger_swap()
        self.assertEqual(dialog._draft_actions["waving"]["trigger"], "complete")
        self.assertEqual(dialog._draft_actions["failed"]["trigger"], "error")
        self.assertFalse(dialog.swap_undo_button.isEnabled())
        # The unsaved rename is intentionally kept; only the trigger swap was undone.
        self.assertTrue(dialog._dirty)
        self.assertEqual(dialog._draft_actions["waving"]["name"], "庆祝")

    def test_connection_status_and_persist_failure_are_visible_globally(self):
        self.widget._connected = True
        dialog = self.open_dialog()
        self.assertIn("已连接", dialog.connection_label.text())
        with patch.object(pet_app, "save_config", return_value=False):
            dialog.mute_check.setChecked(False)
        self.assertIn("写入失败", dialog.action_status.text())
        self.assertIn("#EC1313", dialog.action_status.styleSheet())
        self.assertFalse(self.widget.config["muted"])  # applied for this run

        self.select_combo_data(dialog.frames_combo, 1)
        dialog._reset_current_action()
        self.assertEqual(dialog.frames_combo.currentData(), 0)
        self.assertEqual(dialog._draft_actions["waving"], default_actions()["waving"])
        self.assertFalse(dialog._dirty)

        self.widget.move(222, 244)
        self.widget._config["x"], self.widget._config["y"] = 222, 244
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            dialog._restore_defaults()
        self.app.processEvents()
        self.assertEqual(self.widget.config["actions"], default_actions())
        self.assertEqual(self.widget.config["scale"], 1.0)
        self.assertEqual(self.widget._pet.name, self.pet.name)
        self.assertEqual((self.widget.x(), self.widget.y()), (222, 244))
        self.assertFalse(dialog._dirty)

    def test_action_preview_for_remapped_slot_uses_current_pet_frames(self):
        dialog = self.open_dialog()
        row = STANDARD_STATES.index("waving")
        dialog.action_list.setCurrentRow(row)
        self.select_combo_data(dialog.frames_combo, 1)
        dialog.frame_ms_spin.setValue(75)
        dialog._preview_current_action()
        self.assertEqual(dialog.preview.preview_info(), (1, 75, 75))
        self.assertIn("挥手", dialog.preview_label.text())
        # Labels are only presentation: the preview says the user's draft name.
        dialog.name_edit.setText("自定义动作")
        dialog._preview_current_action()
        self.assertIn("自定义动作", dialog.preview_label.text())
        # Switching to a pet with fewer frames clamps the preview's frame count.
        other = next(info for info in self.infos if info.name != self.widget.pet.name)
        dialog._on_pet_clicked(
            next(
                dialog.pet_list.item(i)
                for i in range(dialog.pet_list.count())
                if dialog.pet_list.item(i).data(Qt.ItemDataRole.UserRole) == other.name
            )
        )
        self.app.processEvents()
        max_available = len(self.widget.pet.frame_cells["waving"])
        self.select_combo_data(dialog.frames_combo, max_available)
        dialog._preview_current_action()
        info = dialog.preview.preview_info()
        self.assertEqual(info[0], max_available)


if __name__ == "__main__":
    unittest.main(verbosity=2)
