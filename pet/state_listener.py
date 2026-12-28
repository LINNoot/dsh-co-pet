# -*- coding: utf-8 -*-
"""Event-driven bridge client for the desktop pet.

Protocol v2: the pet listens on loopback TCP (default 47890); the DSH plugin
is the single client.  Both directions use newline-delimited UTF-8 JSON and
``{"v":2,"src":"dsh-pet-bridge"}``.  UDP polling, state-file polling and
command-file polling are gone — a dedicated selector thread wakes up only for
actual socket bytes.

Two signals are exposed:

* ``behavior_changed(kind, detail, source)`` — semantic output used by the
  current widget: ``mode:idle|running|waiting|review`` or
  ``trigger:permission|complete|error``.  Animation row names are resolved
  later from the user's action settings.
* ``state_changed(state, detail, source)`` — legacy animation-ish vocabulary
  kept for compatibility with scripts/tests written for v0.2.
"""
from __future__ import annotations

import json
import select
import selectors
import socket
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from pet_log import debug_enabled, log as _log

DEFAULT_PORT = 47890
MAX_FRAME_BYTES = 65536
SOURCE = "dsh-pet-bridge"


class StateListener(QObject):
    """Loopback TCP listener with event-driven delivery."""

    state_changed = Signal(str, str, str)  # legacy (state, detail, source)
    behavior_changed = Signal(str, str, str)  # (kind, detail, source)
    action_changed = Signal(str, str, str)  # (text, status, kind)
    title_changed = Signal(str)
    visibility_changed = Signal(str)  # "show" | "hide"
    quit_requested = Signal()
    connection_changed = Signal(bool)

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        state_file=None,  # deprecated, accepted for backwards compatibility
        parent=None,
        *,
        host: str = "127.0.0.1",
        debug: bool | None = None,
    ):
        super().__init__(parent)
        del state_file  # protocol v2 does not use a state file
        if debug is not None:
            from pet_log import configure

            configure(debug)
        self._port = int(port)
        self._host = host
        self._mode = "idle"
        self._stop = threading.Event()
        self._client = None
        self._client_lock = threading.Lock()
        self._buffer = bytearray()
        self._ever_connected = False

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            # Avoid two pet processes silently sharing a bound port on Windows.
            try:
                server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        else:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, self._port))
        server.listen(4)
        server.setblocking(False)
        self._server = server
        # Self-pipe wakeup: the selector blocks indefinitely (zero idle
        # wakeups).  close() writes one byte to wake it for orderly teardown.
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._wake_w.setblocking(False)
        self._thread = threading.Thread(
            target=self._serve, name="dsh-pet-bridge-ipc", daemon=True
        )
        self._thread.start()
        _log(f"TCP 监听 {host}:{self._port}")

    @property
    def port(self) -> int:
        """Actual bound port (useful when constructed with port 0 in tests)."""
        try:
            return int(self._server.getsockname()[1])
        except OSError:
            return self._port

    @property
    def connected(self) -> bool:
        """Whether a bridge client is connected right now."""
        with self._client_lock:
            return self._client is not None

    # ------------------------------------------------------------------ IPC

    def _serve(self) -> None:
        selector = selectors.DefaultSelector()
        try:
            selector.register(self._server, selectors.EVENT_READ, "server")
            selector.register(self._wake_r, selectors.EVENT_READ, "wake")
            while not self._stop.is_set():
                try:
                    # No timeout: the worker sleeps until socket bytes arrive
                    # or close() writes to the wakeup socket.
                    events = selector.select()
                except (OSError, ValueError):
                    break
                for key, _mask in events:
                    if self._stop.is_set():
                        break
                    if key.data == "server":
                        self._accept(selector)
                    elif key.data == "wake":
                        try:
                            self._wake_r.recv(64)
                        except (BlockingIOError, OSError):
                            pass
                    else:
                        self._read_client(key.fileobj, selector)
        except Exception as exc:  # defensive: a worker exception must not be silent
            _log(f"IPC 线程异常: {exc}", force=True)
        finally:
            self._disconnect(selector, notify=False)
            try:
                selector.close()
            except Exception:
                pass

    def _accept(self, selector) -> None:
        try:
            conn, _addr = self._server.accept()
        except (BlockingIOError, OSError):
            return
        conn.setblocking(False)
        # A new plugin instance replaces the old connection (hot reload).
        self._disconnect(selector, notify=False)
        with self._client_lock:
            self._client = conn
        self._buffer = bytearray()
        self._ever_connected = True
        try:
            selector.register(conn, selectors.EVENT_READ, "client")
        except Exception:
            self._disconnect(selector, notify=False)
            return
        self._log_debug("桥接已连接")
        self.connection_changed.emit(True)

    def _read_client(self, conn, selector) -> None:
        try:
            data = conn.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._disconnect(selector, notify=True)
            return
        self._buffer.extend(data)
        if len(self._buffer) > MAX_FRAME_BYTES:
            self._log_debug("收到超长帧，断开连接")
            self._disconnect(selector, notify=True)
            self._buffer = bytearray()
            return
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break
            line = bytes(self._buffer[:newline])
            del self._buffer[: newline + 1]
            if not line.strip():
                continue
            self._consume_line(line)
        if len(self._buffer) > MAX_FRAME_BYTES:
            self._log_debug("收到超长帧，断开连接")
            self._disconnect(selector, notify=True)
            self._buffer = bytearray()

    def _disconnect(self, selector, *, notify: bool) -> None:
        with self._client_lock:
            conn, self._client = self._client, None
        if conn is None:
            return
        try:
            selector.unregister(conn)
        except Exception:
            pass
        try:
            conn.close()
        except OSError:
            pass
        if notify and self._ever_connected and not self._stop.is_set():
            self._log_debug("桥接已断开")
            self.connection_changed.emit(False)
            if self._mode != "idle":
                self._handle("idle", "连接已断开", "system")

    def _consume_line(self, line: bytes) -> None:
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(message, dict) or message.get("src") != SOURCE:
            return
        event = message.get("event")
        if not isinstance(event, str) or not event.strip():
            return
        detail = message.get("detail") or message.get("payload") or ""
        detail = str(detail)[:200]
        if event.strip().lower() == "action":
            status = str(message.get("status", "ok"))
            kind = str(message.get("kind", "action"))
            self.action_changed.emit(detail, status, kind)
            return
        self._handle(event, detail, source_channel="tcp")

    def send_command(self, command: str, **extra) -> bool:
        """Send a JSON-line command back to the connected DSH bridge."""
        payload = {"v": 2, "src": SOURCE, "command": str(command), "ts": time.time()}
        payload.update(extra)
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._client_lock:
            conn = self._client
            if conn is None:
                return False
            try:
                conn.sendall(data)
                return True
            except OSError:
                return False

    # ------------------------------------------------------------- behaviour

    @staticmethod
    def _log_debug(message: str) -> None:
        if debug_enabled():
            _log(message)

    def _emit_mode(self, mode: str, detail: str, source: str, legacy_state: str | None = None,
                   *, legacy_detail: str | None = None, legacy_source: str | None = None) -> None:
        self._mode = mode
        self.behavior_changed.emit(
            f"mode:{mode}",
            detail if legacy_detail is None else legacy_detail,
            source,
        )
        self.state_changed.emit(
            legacy_state or mode,
            detail if legacy_detail is None else legacy_detail,
            legacy_source or source,
        )

    def _emit_trigger(
        self,
        trigger: str,
        mode: str,
        detail: str,
        *,
        legacy_state: str,
        legacy_detail: str,
        legacy_source: str,
    ) -> None:
        self._mode = mode
        self.behavior_changed.emit(f"mode:{mode}", detail, "activity")
        self.behavior_changed.emit(f"trigger:{trigger}", detail, "activity")
        self.state_changed.emit(legacy_state, legacy_detail, legacy_source)

    def _handle(
        self,
        event: str,
        detail: str,
        source_channel: str = "tcp",
        first_file_read: bool = False,
    ) -> None:
        key = event.strip().lower()
        self._log_debug(
            f"收到事件: {event!r} detail={detail[:40]!r} 通道={source_channel} 首次文件读={first_file_read}"
        )

        if key == "sessionstart":
            self._emit_mode("idle", detail, "session")
            return

        if key in ("userpromptsubmit", "prompt"):
            self._emit_mode("running", detail, "user")
            return

        if key in ("sessiontitle", "session/title"):
            self.title_changed.emit(detail)
            return

        if key == "patch_apply":
            self._emit_mode("review", detail, "review")
            return

        if key == "syncwaiting":
            # Connection snapshot: restore the waiting animation without
            # resurrecting a waiting bubble.
            self._emit_mode("waiting", detail or "等待你的输入", "sync")
            return

        if key in (
            "agentstart",
            "pretooluse",
            "posttooluse",
            "subagentstart",
            "subagentstop",
            "agent_message",
            "tooluse",
        ):
            self._emit_mode("running", detail, "activity")
            return

        if key == "agentstop":
            self._emit_mode("waiting", detail, "activity")
            return

        if key in ("permissionrequest", "approval", "waiting"):
            self._emit_trigger(
                "permission",
                "waiting",
                detail,
                legacy_state="jumping",
                legacy_detail="once:waiting",
                legacy_source="activity",
            )
            return

        if key in ("deny", "rejected", "denied"):
            self._emit_mode("idle", detail, "system")
            return

        if key in ("failed", "error"):
            self._emit_trigger(
                "error",
                "idle",
                detail,
                legacy_state="failed",
                legacy_detail="once:idle",
                legacy_source="error",
            )
            return

        if key in ("stop", "sessionend", "done"):
            self._emit_trigger(
                "complete",
                "waiting",
                detail,
                legacy_state="waving",
                legacy_detail="once:waiting",
                legacy_source="complete",
            )
            return

        if key == "idle":
            self._emit_mode("idle", detail, "system")
            return

        if key in ("pet/visibility", "petvisibility", "visibility"):
            cmd = detail.strip().lower()
            if cmd in ("show", "hide"):
                self.visibility_changed.emit(cmd)
            else:
                self._log_debug(f"忽略未知可见性指令: {detail!r}")
            return

        if key in ("pet/quit", "petquit", "quit"):
            # Protocol v2 is connection-scoped: a real, freshly received quit
            # cannot be a stale file left over from a previous shutdown.
            self.quit_requested.emit()
            return

        self._log_debug(f"忽略未知事件: {event!r}")

    # ------------------------------------------------------------------ close

    def close(self) -> None:
        self._stop.set()
        try:
            self._wake_w.send(b"x")
        except (OSError, AttributeError):
            pass
        thread = getattr(self, "_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        with self._client_lock:
            conn, self._client = self._client, None
        for sock in (
            conn,
            getattr(self, "_server", None),
            getattr(self, "_wake_r", None),
            getattr(self, "_wake_w", None),
        ):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
