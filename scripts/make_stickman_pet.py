# -*- coding: utf-8 -*-
"""Generate the bundled stick-figure pet (8 columns × 9 rows, 192×208 cells).

Run from the repository root: ``python scripts/make_stickman_pet.py``.
The output is deterministic: only circles and straight line segments drawn
with Pillow, then supersampled down for clean antialiased strokes.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "pet" / "pets" / "stickman"

CELL_W, CELL_H = 192, 208
COLS, ROWS = 8, 9
SUPERSAMPLE = 4
INK = (15, 17, 21, 255)
LINE_W = 7.0
HEAD_R = 22.0
CX = 96.0
HEAD_Y = 48.0
HIP_Y = 136.0
FOOT_Y = 186.0

ROW_NAMES = (
    "idle",
    "running-right",
    "running-left",
    "waving",
    "jumping",
    "failed",
    "waiting",
    "running",
    "review",
)


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def shoulder(head, hip):
    """Arm attachment point: a little below the neck, along the torso."""
    neck = (head[0], head[1] + HEAD_R)
    return lerp(neck, hip, 0.12)


def pose(
    head,
    hip,
    hand_l,
    hand_r,
    foot_l,
    foot_r,
    elbow_l=None,
    elbow_r=None,
):
    return {
        "head": head,
        "hip": hip,
        "hand_l": hand_l,
        "hand_r": hand_r,
        "foot_l": foot_l,
        "foot_r": foot_r,
        "elbow_l": elbow_l,
        "elbow_r": elbow_r,
    }


def mirror_pose(p):
    def mx(point):
        return (2.0 * CX - point[0], point[1])

    return {
        key: (mx(value) if isinstance(value, tuple) else value)
        for key, value in p.items()
    }


def idle_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        bob = -2.0 * math.sin(ph)
        sway = 0.7 * math.sin(ph + 0.8)
        head = (CX + sway, HEAD_Y + bob)
        hip = (CX, HIP_Y + bob)
        arm_sway = 2.0 * math.sin(ph + 0.6)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 32, s[1] + 29 + arm_sway),
                (s[0] + 32, s[1] + 29 - arm_sway),
                (CX - 18, FOOT_Y + bob),
                (CX + 18, FOOT_Y + bob),
            )
        )
    return frames


def running_right_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        stride = math.sin(ph)
        bob = -2.0 * abs(math.sin(2 * ph))
        head = (CX + 5, HEAD_Y - 1 + bob)
        hip = (CX, HIP_Y + bob)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 24 - 12 * stride, s[1] + 28),
                (s[0] + 24 + 12 * stride, s[1] + 28),
                (hip[0] - 16 + 4 * stride, FOOT_Y + bob - 14 * max(0.0, stride)),
                (hip[0] + 16 + 4 * stride, FOOT_Y + bob - 14 * max(0.0, -stride)),
            )
        )
    return frames


def working_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        stride = math.sin(ph)
        bob = -2.0 * abs(math.sin(2 * ph))
        head = (CX, HEAD_Y + bob)
        hip = (CX, HIP_Y + bob)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 22 - 12 * stride, s[1] + 27),
                (s[0] + 22 + 12 * stride, s[1] + 27),
                (hip[0] - 12, FOOT_Y + bob - 18 * max(0.0, stride)),
                (hip[0] + 12, FOOT_Y + bob - 18 * max(0.0, -stride)),
            )
        )
    return frames


def waving_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        wave = 2 * math.pi * i / (COLS / 2)
        bob = -1.2 * math.sin(ph)
        head = (CX, HEAD_Y + bob)
        hip = (CX, HIP_Y + bob)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 32, s[1] + 29),
                (s[0] + 42 + 8 * math.sin(wave), s[1] - 58 + 4 * math.cos(wave)),
                (CX - 18, FOOT_Y + bob),
                (CX + 18, FOOT_Y + bob),
                elbow_r=(s[0] + 28, s[1] - 12),
            )
        )
    return frames


def jumping_frames():
    y_off = (3, 8, -4, -14, -20, -15, -6, 3)
    tuck = (0.0, 0.0, 0.25, 0.65, 1.0, 0.8, 0.4, 0.0)
    arm_raise = (0.0, 0.0, 0.25, 0.65, 1.0, 0.8, 0.4, 0.0)
    frames = []
    for i in range(COLS):
        y = y_off[i]
        head = (CX, HEAD_Y + y)
        hip = (CX, HIP_Y + y)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 32, s[1] + 28 - 50 * arm_raise[i]),
                (s[0] + 32, s[1] + 28 - 50 * arm_raise[i]),
                (CX - 16, FOOT_Y + y - 10 * tuck[i]),
                (CX + 16, FOOT_Y + y - 10 * tuck[i]),
            )
        )
    return frames


def failed_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        head = (
            CX + 5 + 1.5 * math.sin(ph),
            HEAD_Y + 17 + 2.0 * abs(math.sin(ph)),
        )
        hip = (CX, HIP_Y + 8)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 18, s[1] + 37 + 1.5 * math.sin(ph)),
                (s[0] + 18, s[1] + 37 - 1.5 * math.sin(ph)),
                (CX - 22, FOOT_Y + 6),
                (CX + 22, FOOT_Y + 6),
            )
        )
    return frames


def waiting_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        bob = -1.0 * math.sin(ph)
        head = (CX + 1.8 * math.sin(ph), HEAD_Y + bob)
        hip = (CX, HIP_Y + bob)
        s = shoulder(head, hip)
        tap = 6.0 * max(0.0, math.sin(2 * ph))
        frames.append(
            pose(
                head,
                hip,
                (hip[0] - 13, hip[1] - 4),
                (hip[0] + 13, hip[1] - 4),
                (CX - 18, FOOT_Y + bob),
                (CX + 18, FOOT_Y + bob - tap),
                elbow_l=(s[0] - 28, s[1] + 18),
                elbow_r=(s[0] + 28, s[1] + 18),
            )
        )
    return frames


def review_frames():
    frames = []
    for i in range(COLS):
        ph = 2 * math.pi * i / COLS
        nod = 1.5 * math.sin(ph)
        head = (CX - 2 + 1.2 * math.sin(ph + 0.8), HEAD_Y + 6 + nod)
        hip = (CX, HIP_Y)
        s = shoulder(head, hip)
        frames.append(
            pose(
                head,
                hip,
                (s[0] - 32, s[1] + 29),
                (head[0] + 19, head[1] + 22),
                (CX - 18, FOOT_Y),
                (CX + 18, FOOT_Y),
                elbow_r=(s[0] + 30, s[1] + 15),
            )
        )
    return frames


def animation_frames():
    running_right = running_right_frames()
    return {
        "idle": idle_frames(),
        "running-right": running_right,
        "running-left": [mirror_pose(p) for p in running_right],
        "waving": waving_frames(),
        "jumping": jumping_frames(),
        "failed": failed_frames(),
        "waiting": waiting_frames(),
        "running": working_frames(),
        "review": review_frames(),
    }


def draw_segment(draw, p1, p2, width):
    x1, y1 = p1[0] * SUPERSAMPLE, p1[1] * SUPERSAMPLE
    x2, y2 = p2[0] * SUPERSAMPLE, p2[1] * SUPERSAMPLE
    w = max(1, int(round(width * SUPERSAMPLE)))
    draw.line([(x1, y1), (x2, y2)], fill=INK, width=w, joint="curve")
    r = w / 2.0
    for x, y in ((x1, y1), (x2, y2)):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=INK)


def draw_frame(p):
    scale = SUPERSAMPLE
    image = Image.new("RGBA", (CELL_W * scale, CELL_H * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    head = p["head"]
    hip = p["hip"]
    neck = (head[0], head[1] + HEAD_R)
    s = shoulder(head, hip)

    # legs
    draw_segment(draw, hip, p["foot_l"], LINE_W)
    draw_segment(draw, hip, p["foot_r"], LINE_W)
    # torso
    draw_segment(draw, neck, hip, LINE_W)
    # arms (optional elbow)
    for shoulder_pt, elbow, hand in (
        (s, p["elbow_l"], p["hand_l"]),
        (s, p["elbow_r"], p["hand_r"]),
    ):
        if elbow is None:
            draw_segment(draw, shoulder_pt, hand, LINE_W)
        else:
            draw_segment(draw, shoulder_pt, elbow, LINE_W)
            draw_segment(draw, elbow, hand, LINE_W)
    # head
    r = HEAD_R * scale
    cx, cy = head[0] * scale, head[1] * scale
    draw.ellipse(
        (cx - r, cy - r, cx + r, cy + r),
        outline=INK,
        width=max(1, int(round(LINE_W * scale))),
    )
    return image.resize((CELL_W, CELL_H), Image.Resampling.LANCZOS)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    animations = animation_frames()
    sheet = Image.new(
        "RGBA", (COLS * CELL_W, ROWS * CELL_H), (0, 0, 0, 0)
    )
    for row, slot in enumerate(ROW_NAMES):
        frames = animations[slot]
        if len(frames) != COLS:
            raise SystemExit(f"{slot}: expected {COLS} frames, got {len(frames)}")
        for col, frame in enumerate(frames):
            sheet.paste(draw_frame(frame), (col * CELL_W, row * CELL_H))

    sheet_path = OUT_DIR / "spritesheet.webp"
    sheet.save(sheet_path, format="WEBP", lossless=True, method=6)
    meta = {
        "id": "stickman",
        "displayName": "测试菌",
        "description": "测试菌：最简单的线条火柴人，圆形脑袋、直线身体和四肢。由 make_stickman_pet.py 代码生成，作为测试用宠物。",
        "spriteVersionNumber": 1,
        "spritesheetPath": "spritesheet.webp",
    }
    (OUT_DIR / "pet.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (OUT_DIR / "说明.txt").write_text(
        "测试菌（火柴人）由 scripts/make_stickman_pet.py 用代码绘制（Pillow 线条与圆），"
        "不是外部素材。8 列 × 9 行，192×208/格，透明背景。\n",
        encoding="utf-8",
    )
    print(f"wrote {sheet_path} ({sheet.width}×{sheet.height}), {COLS}×{ROWS} cells")


if __name__ == "__main__":
    main()
