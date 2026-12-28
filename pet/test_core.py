# -*- coding: utf-8 -*-
"""Pure-core tests: config validation, animation model, lazy pet loader."""
from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from animation_model import (  # noqa: E402
    ERROR_MIN_VISIBLE_MS,
    STANDARD_STATES,
    TRIGGERS,
    ClipPlayback,
    default_actions,
    normalize_actions,
    resolve_actions,
    swap_trigger,
)
from pet_config import (  # noqa: E402
    default_config,
    load_config,
    normalize_config,
    save_config,
)
from pet_loader import Pet, PetInfo, frame_image, load_pet, scan_pets  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


class AnimationModelTests(unittest.TestCase):
    def test_default_actions_assign_every_trigger_once(self):
        actions = default_actions()
        self.assertEqual(list(actions), STANDARD_STATES)
        triggers = [value["trigger"] for value in actions.values()]
        self.assertEqual(sorted(triggers), sorted(TRIGGERS))
        self.assertEqual(len(set(triggers)), len(TRIGGERS))

    def test_normalize_actions_repairs_bad_values_and_duplicates(self):
        raw = {
            "idle": {
                "name": "\x00  \n ",
                "trigger": "not-a-trigger",
                "frame_count": 9999,
                "frame_ms": -10,
                "duration_ms": 1,
            },
            "waving": {"name": "x" * 80, "trigger": "idle", "frame_ms": 99999},
            "jumping": {"name": "跳一下", "trigger": "idle"},
        }
        actions = normalize_actions(raw)
        self.assertEqual(actions["idle"]["name"], "待机")
        self.assertEqual(actions["idle"]["trigger"], "idle")
        self.assertEqual(actions["idle"]["frame_count"], 64)
        self.assertEqual(actions["idle"]["frame_ms"], 40)
        self.assertEqual(actions["idle"]["duration_ms"], 200)
        self.assertLessEqual(len(actions["waving"]["name"]), 16)
        self.assertEqual(actions["waving"]["frame_ms"], 2000)
        self.assertEqual(actions["jumping"]["name"], "跳一下")
        triggers = [value["trigger"] for value in actions.values()]
        self.assertEqual(sorted(triggers), sorted(TRIGGERS))
        self.assertEqual(len(set(triggers)), len(TRIGGERS))

    def test_swap_trigger_is_lossless(self):
        actions = default_actions()
        swapped = swap_trigger(actions, "waving", "error")
        self.assertEqual(swapped["waving"]["trigger"], "error")
        self.assertEqual(swapped["failed"]["trigger"], "complete")
        self.assertEqual(
            sorted(value["trigger"] for value in swapped.values()), sorted(TRIGGERS)
        )
        self.assertEqual(swap_trigger(swapped, "waving", "error"), swapped)
        with self.assertRaises(ValueError):
            swap_trigger(actions, "waving", "evil()")

    def test_resolve_clamps_frames_but_keeps_stored_auto(self):
        actions = default_actions()
        actions["jumping"]["frame_count"] = 9
        actions["jumping"]["frame_ms"] = 50
        actions["jumping"]["duration_ms"] = 0
        counts = {slot: 3 for slot in STANDARD_STATES}
        counts["jumping"] = 5
        specs = resolve_actions(actions, counts)
        self.assertEqual(specs["jumping"].frame_count, 5)
        self.assertEqual(specs["idle"].frame_count, 3)  # 0 = all available
        self.assertEqual(specs["jumping"].effective_duration_ms(), 250)
        actions["jumping"]["duration_ms"] = 900
        self.assertEqual(
            resolve_actions(actions, counts)["jumping"].effective_duration_ms(), 900
        )

    def test_error_auto_duration_has_visible_floor(self):
        counts = {slot: 8 for slot in STANDARD_STATES}
        actions = default_actions()
        # 默认错误动作：8 帧 × 100ms 自然只有 800ms，自动档至少保持 3 秒。
        spec = resolve_actions(actions, counts)["failed"]
        self.assertEqual(spec.trigger, "error")
        self.assertEqual(spec.frame_count, 8)
        self.assertEqual(spec.effective_duration_ms(), ERROR_MIN_VISIBLE_MS)
        # 用户显式选择的固定档位优先，不被下限覆盖。
        actions["failed"]["duration_ms"] = 1000
        self.assertEqual(
            resolve_actions(actions, counts)["failed"].effective_duration_ms(), 1000
        )
        # 触发交换后，新的 error 槽位同样获得自动时长下限。
        swapped = swap_trigger(default_actions(), "waving", "error")
        moved = resolve_actions(swapped, counts)["waving"]
        self.assertEqual(moved.trigger, "error")
        self.assertEqual(moved.effective_duration_ms(), ERROR_MIN_VISIBLE_MS)

    def test_playback_loop_and_oneshot_timing(self):
        clock = 10.0
        loop = ClipPlayback(4, 100, None, clock)
        self.assertFalse(loop.advance(clock + 0.01))
        self.assertTrue(loop.advance(clock + 0.10))
        self.assertEqual(loop.index, 1)
        loop.advance(clock + 0.35)  # catch up to frame 3 after a stall
        self.assertEqual(loop.index, 3)
        self.assertFalse(loop.ended)

        once = ClipPlayback(2, 100, 350, clock)
        once.advance(clock + 0.20)
        self.assertEqual(once.index, 0)
        self.assertFalse(once.ended)
        once.advance(clock + 0.36)
        self.assertTrue(once.ended)
        self.assertEqual(once.next_delay_ms(clock + 0.36), 0)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = HERE / ".tmp_test" / f"core_{os.getpid()}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp, ignore_errors=True)
        self.tmp.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        parent = self.tmp.parent
        try:
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass

    def test_defaults_preserve_original_behavior(self):
        config = default_config()
        self.assertTrue(config["show_bubble"])
        self.assertTrue(config["always_on_top"])
        self.assertEqual(config["scale"], 1.0)
        self.assertEqual(config["opacity"], 1.0)
        self.assertFalse(config["show_status_text"])
        self.assertFalse(config["auto_edge"])
        self.assertEqual(config["click_action"], "none")
        self.assertTrue(config["muted"])
        self.assertEqual(config["version"], 2)
        self.assertEqual(len(config["actions"]), 9)
        self.assertEqual(config["pet"], "dsh-co", "出厂默认宠物应为 dsh-co")

    def test_normalize_clamps_corrupt_values(self):
        config = normalize_config(
            {
                "scale": 999,
                "opacity": -5,
                "port": "bad",
                "always_on_top": "yes",
                "auto_edge": 1,
                "click_action": "rm -rf",
                "hover_action": "unknown",
                "x": True,
                "y": "10",
                "actions": [],
            }
        )
        self.assertEqual(config["scale"], 2.5)
        self.assertEqual(config["opacity"], 0.3)
        self.assertEqual(config["port"], 47890)
        self.assertTrue(config["always_on_top"])
        self.assertFalse(config["auto_edge"])
        self.assertEqual(config["click_action"], "none")
        self.assertEqual(config["hover_action"], "waving")
        self.assertIsNone(config["x"])
        self.assertIsNone(config["y"])
        self.assertEqual(len(config["actions"]), 9)

    def test_v1_fps_migrates_only_when_actions_absent(self):
        migrated = normalize_config({"fps": 20, "scale": 1.5})
        self.assertTrue(all(a["frame_ms"] == 50 for a in migrated["actions"].values()))
        self.assertEqual(migrated["scale"], 1.5)
        actions = default_actions()
        actions["idle"]["frame_ms"] = 123
        kept = normalize_config({"fps": 20, "actions": actions})
        self.assertEqual(kept["actions"]["idle"]["frame_ms"], 123)

    def test_corrupt_and_atomic_roundtrip(self):
        path = self.tmp / "pet_config.json"
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(load_config(path), default_config())
        config = default_config()
        config["scale"] = 1.35
        config["opacity"] = 0.75
        config["actions"]["waving"]["name"] = "开心挥手"
        self.assertTrue(save_config(path, config))
        loaded = load_config(path)
        self.assertEqual(loaded["scale"], 1.35)
        self.assertEqual(loaded["opacity"], 0.75)
        self.assertEqual(loaded["actions"]["waving"]["name"], "开心挥手")
        self.assertFalse(any(p.name.endswith(".tmp") for p in self.tmp.iterdir()))

    def test_load_handles_bom_and_non_object(self):
        path = self.tmp / "bom.json"
        path.write_bytes(("\ufeff" + json.dumps({"scale": 0.5})).encode("utf-8"))
        self.assertEqual(load_config(path)["scale"], 0.5)
        path.write_text("[1,2,3]", encoding="utf-8")
        self.assertEqual(load_config(path), default_config())


class LoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.infos = scan_pets([HERE])

    def test_scan_is_lazy_and_lists_available_pets(self):
        names = [info.name for info in self.infos]
        self.assertIn("stickman", names)
        self.assertIn("dsh-co", names)
        # 用户可以删除/添加 pet/pets/ 下的宠物包，测试不绑定固定数量。
        self.assertGreaterEqual(len(self.infos), 1)
        for info in self.infos:
            self.assertIsInstance(info, PetInfo)
            self.assertFalse(isinstance(info, Pet))
            self.assertFalse(hasattr(info, "image"))

    def test_load_active_pet_keeps_one_sheet_and_visible_frames(self):
        pet = load_pet(self.infos[0])
        self.assertIsInstance(pet, Pet)
        self.assertIsNotNone(pet.image)
        self.assertEqual(pet.image.width(), pet.cell_w * 8)
        self.assertFalse(hasattr(pet, "frames"), "PIL frame list must be gone")
        for slot in STANDARD_STATES:
            self.assertGreater(len(pet.frame_cells[slot]), 0)
        image = frame_image(pet, "idle", 0)
        self.assertIsNotNone(image)
        self.assertEqual((image.width(), image.height()), (pet.cell_w, pet.cell_h))

    def test_invalid_sheet_geometry_is_rejected(self):
        tmp = HERE / ".tmp_test" / f"loader_{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            (tmp / "pets" / "bad").mkdir(parents=True)
            from PIL import Image

            Image.new("RGBA", (100, 100), (0, 0, 0, 0)).save(
                tmp / "pets" / "bad" / "spritesheet.png"
            )
            self.assertEqual(scan_pets([tmp]), [])
            with self.assertRaises(ValueError):
                load_pet(tmp / "pets" / "bad")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
