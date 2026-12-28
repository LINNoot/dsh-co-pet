# -*- coding: utf-8 -*-
"""TCP protocol and semantic event vocabulary tests for StateListener."""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402

from state_listener import StateListener  # noqa: E402


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def frame(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")


class ListenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.listener = StateListener(port=0, debug=False)
        self.legacy = []
        self.behaviors = []
        self.actions = []
        self.titles = []
        self.connections = []
        self.quits = []
        self.listener.state_changed.connect(
            lambda *args: self.legacy.append(args), Qt.ConnectionType.DirectConnection
        )
        self.listener.behavior_changed.connect(
            lambda *args: self.behaviors.append(args), Qt.ConnectionType.DirectConnection
        )
        self.listener.action_changed.connect(
            lambda *args: self.actions.append(args), Qt.ConnectionType.DirectConnection
        )
        self.listener.title_changed.connect(
            lambda title: self.titles.append(title), Qt.ConnectionType.DirectConnection
        )
        self.listener.connection_changed.connect(
            lambda value: self.connections.append(value),
            Qt.ConnectionType.DirectConnection,
        )
        self.listener.quit_requested.connect(
            lambda: self.quits.append(True), Qt.ConnectionType.DirectConnection
        )
        self.clients: list[socket.socket] = []

    def tearDown(self):
        for client in self.clients:
            try:
                client.close()
            except OSError:
                pass
        self.listener.close()

    def connect(self) -> socket.socket:
        client = socket.create_connection(("127.0.0.1", self.listener.port), timeout=2)
        self.clients.append(client)
        expected = len(self.clients)
        self.assertTrue(
            wait_until(lambda: self.connections.count(True) >= expected),
            "listener did not accept the test client",
        )
        return client

    def send(self, client: socket.socket, event: str, detail: str = "", **extra):
        payload = {
            "v": 2,
            "src": "dsh-pet-bridge",
            "event": event,
            "detail": detail,
        }
        payload.update(extra)
        client.sendall(frame(payload))

    def test_event_vocabulary_and_legacy_semantics(self):
        client = self.connect()
        self.send(client, "SessionStart", "DSH 已启动")
        self.send(client, "UserPromptSubmit", "帮我优化桌宠")
        self.send(client, "SessionTitle", "优化桌宠设置页")
        self.send(client, "PreToolUse", "调用工具 edit")
        self.send(client, "patch_apply", "已修改 2 个文件")
        self.send(client, "AgentStop", "等待你的输入")
        self.send(client, "PermissionRequest", "pwsh")
        self.send(client, "done", "目标完成")
        self.send(client, "failed", "boom")
        self.send(client, "action", "正在重构模块", status="ok", kind="action")
        self.send(
            client,
            "action",
            "全部完成，共修改 12 个文件",
            status="ok",
            kind="summary",
        )
        self.assertTrue(
            wait_until(
                lambda: len(self.actions) >= 2
                and any(b[0] == "trigger:error" for b in self.behaviors)
            )
        )
        legacy_states = [entry[0] for entry in self.legacy]
        self.assertEqual(
            legacy_states[:8],
            [
                "idle",
                "running",
                "running",
                "review",
                "waiting",
                "jumping",
                "waving",
                "failed",
            ],
        )
        self.assertEqual(self.legacy[5][1:], ("once:waiting", "activity"))
        self.assertEqual(self.legacy[6][1:], ("once:waiting", "complete"))
        self.assertEqual(self.legacy[7][1:], ("once:idle", "error"))
        self.assertIn(("mode:idle", "DSH 已启动", "session"), self.behaviors)
        self.assertIn(("mode:running", "帮我优化桌宠", "user"), self.behaviors)
        self.assertIn(("mode:review", "已修改 2 个文件", "review"), self.behaviors)
        self.assertIn(("trigger:permission", "pwsh", "activity"), self.behaviors)
        self.assertIn(("trigger:complete", "目标完成", "activity"), self.behaviors)
        self.assertIn(("trigger:error", "boom", "activity"), self.behaviors)
        self.assertEqual(self.titles, ["优化桌宠设置页"])
        self.assertIn(("正在重构模块", "ok", "action"), self.actions)
        self.assertIn(("全部完成，共修改 12 个文件", "ok", "summary"), self.actions)

    def test_spoofed_and_malformed_frames_are_ignored(self):
        client = self.connect()
        client.sendall(frame({"event": "SessionStart", "detail": "legacy"}))
        client.sendall(b"{not json}\n")
        client.sendall(frame({"v": 2, "src": "dsh-pet-bridge", "event": "TotallyUnknown"}))
        self.send(client, "SessionStart", "ok")
        self.assertTrue(wait_until(lambda: len(self.legacy) == 1))
        self.assertEqual(self.legacy[0], ("idle", "ok", "session"))
        self.assertEqual(self.behaviors, [("mode:idle", "ok", "session")])

    def test_reverse_command_and_quit(self):
        client = self.connect()
        self.assertTrue(wait_until(lambda: True in self.connections))
        client.settimeout(2)
        self.assertTrue(self.listener.send_command("interrupt"))
        raw = b""
        while b"\n" not in raw:
            raw += client.recv(4096)
        message = json.loads(raw.split(b"\n", 1)[0].decode("utf-8"))
        self.assertEqual(message["v"], 2)
        self.assertEqual(message["src"], "dsh-pet-bridge")
        self.assertEqual(message["command"], "interrupt")
        self.assertIsInstance(message["ts"], float)
        self.send(client, "pet/quit")
        self.assertTrue(wait_until(lambda: len(self.quits) == 1))

    def test_visibility_quit_and_disconnect_reset(self):
        vis = []
        self.listener.visibility_changed.connect(
            lambda value: vis.append(value), Qt.ConnectionType.DirectConnection
        )
        client = self.connect()
        self.send(client, "pet/visibility", "hide")
        self.send(client, "pet/visibility", "show")
        self.send(client, "pet/visibility", "bogus")
        self.assertTrue(wait_until(lambda: vis == ["hide", "show"]))
        self.send(client, "UserPromptSubmit", "running")
        self.assertTrue(wait_until(lambda: any(b[0] == "mode:running" for b in self.behaviors)))
        client.close()
        self.assertTrue(wait_until(lambda: False in self.connections))
        self.assertTrue(wait_until(lambda: self.legacy[-1][0] == "idle"))
        self.assertEqual(self.legacy[-1][1:], ("连接已断开", "system"))

    def test_plugin_reconnect_replaces_old_connection(self):
        first = self.connect()
        second = self.connect()
        self.assertTrue(wait_until(lambda: self.connections.count(True) >= 2))
        first.close()
        # the replacement client stays usable
        self.send(second, "SessionStart", "reconnected")
        self.assertTrue(
            wait_until(
                lambda: bool(self.legacy) and self.legacy[-1][1] == "reconnected"
            )
        )

    def test_sync_waiting_restores_mode_without_a_waiting_bubble(self):
        client = self.connect()
        self.send(client, "SyncWaiting", "等待你的输入")
        self.assertTrue(
            wait_until(
                lambda: ("mode:waiting", "等待你的输入", "sync") in self.behaviors
            )
        )
        self.assertNotIn(
            ("trigger:permission", "等待你的输入", "activity"), self.behaviors
        )

    def test_close_is_idempotent_and_releases_port(self):
        port = self.listener.port
        self.listener.close()
        self.listener.close()
        # rebinding the same loopback port must be possible after close
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))
            probe.listen(1)
        finally:
            probe.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
