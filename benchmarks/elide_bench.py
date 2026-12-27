"""Microbenchmark the old O(n²) Python bubble elision vs native Qt elision."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--chars", type=int, default=400)
    parser.add_argument("--repeat", type=int, default=40)
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str((Path(args.root).resolve() / "pet")))
    from PySide6.QtWidgets import QApplication, QLabel
    import pet_app

    app = QApplication.instance() or QApplication([])
    label = QLabel()
    label.setStyleSheet("font-size: 13px;")
    fm = label.fontMetrics()
    text = ("这是一段用于测试气泡标题和摘要截断的文本，包含中英文与标点。") * args.chars
    text = text[: args.chars]
    max_w = 360
    # Warm up font metrics/font fallback.
    pet_app.Bubble._elide_line(fm, "热身文本", max_w)
    start = time.perf_counter()
    for _ in range(args.repeat):
        result = pet_app.Bubble._elide_line(fm, text, max_w)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    print(
        json.dumps(
            {
                "root": str(Path(args.root).resolve()),
                "chars": len(text),
                "repeat": args.repeat,
                "total_ms": round(elapsed_ms, 3),
                "per_call_ms": round(elapsed_ms / args.repeat, 4),
                "result_chars": len(result or ""),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
