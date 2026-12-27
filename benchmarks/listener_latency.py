"""Measure event delivery latency for the old UDP/file listener and the new TCP listener.

Run one variant per subprocess so both versions can use the same module name:
  python benchmarks/listener_latency.py --root ../_baseline/dsh-co-pet --transport udp --trials 25
  python benchmarks/listener_latency.py --root . --transport tcp --trials 25

The measurement is send -> ``state_changed`` callback, including the old
implementation's real QTimer polling and file logging.  A fresh connection and
temp USERPROFILE are used for every run.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import socket
import statistics
import sys
import time
from pathlib import Path


def free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, help="repository root containing pet/")
    parser.add_argument("--transport", choices=("udp", "tcp"), required=True)
    parser.add_argument("--trials", type=int, default=25)
    parser.add_argument("--warmup", type=int, default=3)
    args = parser.parse_args()

    here = Path(__file__).resolve().parent
    work = here / ".tmp" / f"latency_{args.transport}_{os.getpid()}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    if args.transport == "udp":
        # Old logger derives ~/.dsh/dsh-pet.log at import time.
        os.environ["USERPROFILE"] = str(work)
        os.environ["HOME"] = str(work)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    pet_root = Path(args.root).resolve() / "pet"
    sys.path.insert(0, str(pet_root))
    from PySide6.QtCore import QCoreApplication, Qt
    import state_listener

    app = QCoreApplication.instance() or QCoreApplication([])
    port = free_port()
    if args.transport == "udp":
        listener = state_listener.StateListener(port=port, state_file=work / "state.json")
    else:
        listener = state_listener.StateListener(port=port)

    received: set[str] = set()

    def on_state(_state, detail, _source):
        received.add(detail)

    listener.state_changed.connect(on_state, Qt.ConnectionType.DirectConnection)
    client = None
    if args.transport == "tcp":
        deadline = time.perf_counter() + 2.0
        while True:
            try:
                client = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                break
            except OSError:
                if time.perf_counter() >= deadline:
                    raise
                time.sleep(0.005)
        client.settimeout(2.0)
    else:
        client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    latencies_ms: list[float] = []
    total = args.warmup + args.trials
    rng = random.Random(20261227)
    for trial in range(total):
        # Sample the old 300 ms polling phase uniformly instead of always
        # sending immediately after the previous poll (which would measure the
        # worst-case boundary every time).
        time.sleep(rng.uniform(0.0, 0.30))
        marker = f"latency-{args.transport}-{trial}-{time.time_ns()}"
        payload = {
            "v": 2,
            "src": "dsh-pet-bridge",
            "event": "PreToolUse",
            "detail": marker,
        }
        line = (json.dumps(payload) + "\n").encode("utf-8")
        start = time.perf_counter()
        if args.transport == "udp":
            client.sendto(line, ("127.0.0.1", port))
        else:
            client.sendall(line)
        deadline = start + 3.0
        while marker not in received and time.perf_counter() < deadline:
            app.processEvents()
            time.sleep(0.0002)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if marker not in received:
            raise TimeoutError(f"event {trial} was not delivered")
        if trial >= args.warmup:
            latencies_ms.append(elapsed_ms)

    try:
        client.close()
    except OSError:
        pass
    listener.close()
    shutil.rmtree(work, ignore_errors=True)

    result = {
        "variant": args.transport,
        "trials": args.trials,
        "p50_ms": round(statistics.median(latencies_ms), 4),
        "p95_ms": round(percentile(latencies_ms, 0.95), 4),
        "mean_ms": round(statistics.fmean(latencies_ms), 4),
        "max_ms": round(max(latencies_ms), 4),
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
