"""Run all Python and Node checks without needing pnpm or a browser.

Usage (from the repository root):
    python scripts/run_all_checks.py

The inject test may skip on a packaged installation because ordinary Node
cannot read the app.asar path; set ``DSH_CORDIS_LIB`` to an unpacked cordis
entry to exercise it (real DSH loading is verified separately).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(label: str, args: list[str]) -> bool:
    print(f"=== {label}", flush=True)
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(
        args,
        cwd=str(ROOT),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=240,
    )
    tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-8:])
    if tail:
        print(tail, flush=True)
    if proc.returncode != 0:
        print(f"FAILED: {label} (exit {proc.returncode})", flush=True)
        return False
    print("OK", flush=True)
    return True


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    checks: list[tuple[str, list[str]]] = [
        (
            "Python unittest (core/listener/widget)",
            [sys.executable, "-m", "unittest", "discover", "-s", "pet", "-p", "test_*.py", "-q"],
        ),
        ("Bubble model legacy checks", [sys.executable, "pet/test_bubble_model.py"]),
        ("Bubble legacy checks", [sys.executable, "pet/test_bubble.py"]),
        ("Style checks", [sys.executable, "pet/test_style.py"]),
        ("Node state machine", ["node", "plugin/test/state.test.mjs"]),
        ("Node visibility", ["node", "plugin/test/visibility.test.mjs"]),
        ("Node TCP channel", ["node", "plugin/test/link.test.mjs"]),
        ("Node inject (may skip on packaged DSH)", ["node", "plugin/test/inject.test.mjs"]),
    ]
    failures = 0
    for label, args in checks:
        if not run(label, args):
            failures += 1
    print(f"\n{len(checks) - failures}/{len(checks)} check groups passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
