"""Run the Python reference benchmarks several times and save median JSON.

Example:
  git worktree add ../dsh-co-pet-baseline b394cda
  python benchmarks/run_python_bench.py --baseline ../dsh-co-pet-baseline --runs 3

The baseline worktree is intentionally not shipped inside the repository; any
checkout of v0.2.0 works.  Results go to ``benchmarks/results/python.json``.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def run_json(script: str, *args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(HERE / script), *args],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"},
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{script} failed ({proc.returncode}): {proc.stderr[-1500:]}")
    lines = [line for line in proc.stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        raise RuntimeError(f"{script} produced no JSON: {proc.stdout[-500:]!r} {proc.stderr[-500:]!r}")
    return json.loads(lines[-1])


def median_record(records: list[dict]) -> dict:
    result = {}
    for key in records[0]:
        values = [record.get(key) for record in records]
        if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
            result[key] = statistics.median(values)
        else:
            result[key] = values[0]
    return result


def aggregate(records: list[dict]) -> dict:
    if len(records) == 1:
        return records[0]
    return median_record(records)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--current", default=str(REPO))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--trials", type=int, default=25)
    args = parser.parse_args()
    baseline = str(Path(args.baseline).resolve())
    current = str(Path(args.current).resolve())
    output: dict = {
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "trials_latency": args.trials,
            "runs": args.runs,
        }
    }

    groups = {
        "listener_latency": [
            ("old_udp_poll", "listener_latency.py", ["--root", baseline, "--transport", "udp", "--trials", str(args.trials)]),
            ("new_tcp_event", "listener_latency.py", ["--root", current, "--transport", "tcp", "--trials", str(args.trials)]),
        ],
        "memory_startup": [
            ("old", "memory_probe.py", ["--root", baseline, "--variant", "old"]),
            ("new", "memory_probe.py", ["--root", current, "--variant", "new"]),
        ],
        "bubble_elision": [
            ("old_40_chars", "elide_bench.py", ["--root", baseline, "--chars", "40", "--repeat", "300"]),
            ("new_40_chars", "elide_bench.py", ["--root", current, "--chars", "40", "--repeat", "300"]),
            ("old_400_chars", "elide_bench.py", ["--root", baseline, "--chars", "400", "--repeat", "40"]),
            ("new_400_chars", "elide_bench.py", ["--root", current, "--chars", "400", "--repeat", "40"]),
        ],
    }
    for group, cases in groups.items():
        output[group] = {}
        for name, script, script_args in cases:
            records = []
            for index in range(args.runs):
                print(f"[{group}] {name} run {index + 1}/{args.runs}", file=sys.stderr, flush=True)
                record = run_json(script, *script_args)
                records.append(record)
            output[group][name] = {
                "runs": records,
                "median": aggregate(records),
            }

    out_dir = HERE / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "python.json"
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
