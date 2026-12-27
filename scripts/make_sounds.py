"""Generate the two tiny local notification tones shipped with the pet.

Run from the repository root: ``python scripts/make_sounds.py``.
No third-party audio libraries are needed; the output is deterministic PCM WAV.
"""
from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

SAMPLE_RATE = 44100
OUT_DIR = Path(__file__).resolve().parent.parent / "pet" / "assets"


def tone(freq: float, seconds: float, volume: float = 0.22) -> list[float]:
    count = max(1, int(SAMPLE_RATE * seconds))
    attack = min(count // 3, int(SAMPLE_RATE * 0.015))
    release = min(count // 2, int(SAMPLE_RATE * 0.12))
    samples: list[float] = []
    for i in range(count):
        envelope = 1.0
        if i < attack:
            envelope = i / max(1, attack)
        if i >= count - release:
            envelope = min(envelope, (count - i) / max(1, release))
        wave_value = math.sin(2.0 * math.pi * freq * i / SAMPLE_RATE)
        samples.append(wave_value * envelope * volume)
    return samples


def write_wav(name: str, notes: list[tuple[float, float]]) -> None:
    samples: list[float] = []
    for freq, seconds in notes:
        samples.extend(tone(freq, seconds))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / name
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(
            b"".join(
                struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767))
                for sample in samples
            )
        )
    print(f"{path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    # Soft ascending two-note chime for completion.
    write_wav("complete.wav", [(659.25, 0.16), (880.0, 0.28)])
    # Gentle lower two-note cue for a permission request.
    write_wav("permission.wav", [(523.25, 0.14), (440.0, 0.22)])
