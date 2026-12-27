# -*- coding: utf-8 -*-
"""Integration tests for the refactored widget and right-click settings page."""
from __future__ import annotations

import os
import shutil
import sys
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
from pet_loader import load_pet, scan_pets  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


class WidgetTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.infos = scan_pets([HERE])
        cls.pet = load_pet(cls.infos[0])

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
        source = self.tmp / "incoming" / "yuexinmiao"
        shutil.copytree(HERE / "pets" / "yuexinmiao", source)
        pet_app.APP_PETS_ROOT = root
        ok, message = widget.import_pet_from(source)
        self.assertTrue(ok, message)
        self.assertEqual([info.name for info in widget.pets], ["yuexinmiao"])
        self.assertEqual(widget.pet.name, "yuexinmiao")
        self.assertTrue((root / "pets" / "yuexinmiao" / "spritesheet.webp").is_file())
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
        src = HERE / "pets" / "yuexinmiao"
        shutil.copytree(src, root / "pets" / "yuexinmiao")
        pet_app.APP_PETS_ROOT = root
        widget.refresh_pets()
        self.assertEqual([p.name for p in widget.pets], ["yuexinmiao"])
        self.assertEqual(widget.pet.name, "yuexinmiao")

        copy_dir = root / "pets" / "yuexin-copy"
        shutil.copytree(src, copy_dir)
        import json

        meta_path = copy_dir / "pet.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["id"] = "yuexin-copy"
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        widget.refresh_pets()
        self.assertEqual(len(widget.pets), 2)

        shutil.rmtree(root / "pets" / "yuexinmiao")
        widget.refresh_pets()
        self.assertEqual(widget.pet.name, "yuexin-copy")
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
        self.assertFalse(dialog.save_actions_button.isEnabled())
        row = STANDARD_STATES.index("jumping")
        dialog.action_list.setCurrentRow(row)
        dialog.name_edit.setText("跳跳")
        dialog.frames_spin.setValue(2)
        dialog.frame_ms_spin.setValue(60)
        dialog.duration_spin.setValue(0)
        dialog.trigger_combo.setCurrentIndex(dialog.trigger_combo.findData("complete"))
        self.assertTrue(dialog._dirty)
        self.assertTrue(dialog.save_actions_button.isEnabled())
        self.assertIn("已交换", dialog.action_status.text())
        self.assertTrue(dialog.swap_undo_button.isEnabled())
        dialog._preview_current_action()
        self.app.processEvents()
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

    def test_close_discards_unsaved_actions_and_reset_restores_defaults(self):
        dialog = self.open_dialog()
        row = STANDARD_STATES.index("waving")
        dialog.action_list.setCurrentRow(row)
        dialog.name_edit.setText("未保存名字")
        dialog.frames_spin.setValue(1)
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
        self.assertIn("#B42318", dialog.action_status.styleSheet())
        self.assertFalse(self.widget.config["muted"])  # applied for this run

        dialog.frames_spin.setValue(1)
        dialog._reset_current_action()
        self.assertEqual(dialog.frames_spin.value(), 0)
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
        dialog.frames_spin.setValue(1)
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
        dialog.frames_spin.setValue(max_available)
        dialog._preview_current_action()
        info = dialog.preview.preview_info()
        self.assertEqual(info[0], max_available)


if __name__ == "__main__":
    unittest.main(verbosity=2)
