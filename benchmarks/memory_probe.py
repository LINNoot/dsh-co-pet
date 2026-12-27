"""Report process working set and pixel-buffer holdings after real startup.

Runs one pet version per process.  This measures the complete Python + Qt
process, so Qt's fixed baseline is included; the delta around scan/load/show
shows what the refactor actually saved.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import json
import os
import sys
import time
from pathlib import Path


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.wintypes.DWORD),
        ("PageFaultCount", ctypes.wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def memory() -> tuple[int, int, int]:
    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    psapi = ctypes.windll.psapi
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        ctypes.wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        raise OSError("GetProcessMemoryInfo failed")
    return counters.WorkingSetSize, counters.PagefileUsage, counters.PeakWorkingSetSize


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--variant", choices=("old", "new"), required=True)
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pet_root = Path(args.root).resolve() / "pet"
    sys.path.insert(0, str(pet_root))
    from PySide6.QtWidgets import QApplication
    import pet_app
    from pet_loader import load_pet, scan_pets

    app = QApplication.instance() or QApplication([])
    ws_after_qt, commit_after_qt, peak_after_qt = memory()
    t0 = time.perf_counter()
    infos = scan_pets([pet_root])
    t_scan = time.perf_counter()
    ws_after_scan, _, peak_after_scan = memory()
    if args.variant == "old":
        pet = infos[0]
        config = dict(pet_app.DEFAULT_CONFIG)
        frame_pixels = sum(
            image.width * image.height * 4
            for frames in pet.frames.values()
            for image in frames
        )
        all_scan_pixels = sum(
            image.width * image.height * 4
            for candidate in infos
            for frames in candidate.frames.values()
            for image in frames
        )
    else:
        from pet_config import default_config

        pet = load_pet(infos[0])
        config = default_config()
        frame_pixels = pet.image.sizeInBytes()
        all_scan_pixels = 0
    ws_after_load, _, peak_after_load = memory()
    t_load = time.perf_counter()
    widget = pet_app.PetWidget(pet, config, infos)
    ws_after_widget, _, peak_after_widget = memory()
    widget.show()
    app.processEvents()
    t_show = time.perf_counter()
    ws_after_show, commit_after_show, peak = memory()
    print(
        json.dumps(
            {
                "variant": args.variant,
                "pets_scanned": len(infos),
                "ws_after_qt_mb": round(ws_after_qt / 1048576, 2),
                "ws_after_scan_mb": round(ws_after_scan / 1048576, 2),
                "ws_after_show_mb": round(ws_after_show / 1048576, 2),
                "ws_after_load_mb": round(ws_after_load / 1048576, 2),
                "ws_after_widget_mb": round(ws_after_widget / 1048576, 2),
                "commit_after_show_mb": round(commit_after_show / 1048576, 2),
                "peak_ws_mb": round(peak / 1048576, 2),
                "peak_after_qt_mb": round(peak_after_qt / 1048576, 2),
                "peak_after_scan_mb": round(peak_after_scan / 1048576, 2),
                "peak_after_load_mb": round(peak_after_load / 1048576, 2),
                "peak_after_widget_mb": round(peak_after_widget / 1048576, 2),
                "scan_delta_mb": round((ws_after_scan - ws_after_qt) / 1048576, 2),
                "show_delta_mb": round((ws_after_show - ws_after_scan) / 1048576, 2),
                "active_pixel_buffers_mb": round(frame_pixels / 1048576, 2),
                "all_loaded_pixel_buffers_mb": round(all_scan_pixels / 1048576, 2)
                if all_scan_pixels
                else None,
                "scan_ms": round((t_scan - t0) * 1000, 2),
                "load_ms": round((t_load - t_scan) * 1000, 2),
                "widget_show_ms": round((t_show - t_load) * 1000, 2),
                "startup_total_ms": round((t_show - t0) * 1000, 2),
            },
            ensure_ascii=False,
        )
    )
    widget.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
