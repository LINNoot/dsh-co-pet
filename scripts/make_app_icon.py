#!/usr/bin/env python3
"""Build the Windows application icon from the dsh-co idle artwork."""
from __future__ import annotations

from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugin" / "icon.png"
DESTINATION = ROOT / "pet" / "assets" / "DshPet.ico"
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def main() -> None:
    image = Image.open(SOURCE).convert("RGBA")
    if image.width != image.height:
        raise ValueError(f"icon source must be square, got {image.size}")
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    image.save(DESTINATION, format="ICO", sizes=SIZES)
    print(f"Wrote {DESTINATION} ({DESTINATION.stat().st_size} bytes, {len(SIZES)} sizes)")


if __name__ == "__main__":
    main()
