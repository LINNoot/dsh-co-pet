# -*- coding: utf-8 -*-
"""DSH 桌宠 — 宠物包加载器（轻量发现 + 按需解码）。

沿用 Codex 宠物包契约：``pets/<name>/pet.json`` 可选，精灵图 8 列，
9 行（v1）或 11 行（v2）。关键变化：

* 扫描目录只读图片头与 ``pet.json``，不加载像素；
* 只有当前选中的宠物才解码一次 RGBA 精灵表，并只保留一份 QImage；
* 帧索引记录每行动画中可见的非空帧，动画绘制时直接按源矩形绘制，
  不再保留 9×8 个 PIL 帧和同等数量的 QPixmap。
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from animation_model import (
    FRAME_COLUMNS,
    LOOK_ROW_NAMES,
    MIN_VISIBLE_PIXELS,
    STANDARD_STATES,
    SUPPORTED_SHEET_NAMES,
)

__all__ = [
    "FRAME_COLUMNS",
    "LOOK_ROW_NAMES",
    "MIN_VISIBLE_PIXELS",
    "STANDARD_STATES",
    "SUPPORTED_SHEET_NAMES",
    "Pet",
    "PetInfo",
    "frame_image",
    "inspect_pet",
    "load_pet",
    "pil_to_qimage",
    "scan_pets",
    "thumbnail_for",
]


@dataclass
class PetInfo:
    """Metadata read without decoding the full spritesheet."""

    name: str
    display_name: str
    description: str
    path: Path
    sheet_path: Path
    meta: dict
    sprite_version_number: int
    cell_w: int
    cell_h: int
    rows: list[str]


@dataclass
class Pet(PetInfo):
    """A fully loaded, active pet.

    ``image`` is one RGBA QImage of the whole sheet.  ``frame_cells`` maps a
    row name to ``(row_index, column_index)`` pairs of non-empty frames, so a
    missing row can safely reuse the idle cells without storing duplicate
    pixmaps.
    """

    image: object = None
    frame_cells: dict[str, tuple[tuple[int, int], ...]] = field(default_factory=dict)
    # Keeps the QImage's external RGBA buffer alive (QImage itself is non-owning).
    _rgba_buffer: bytes | None = field(default=None, repr=False)

    @property
    def frame_counts(self) -> dict[str, int]:
        return {key: len(value) for key, value in self.frame_cells.items()}

    @property
    def frame_columns(self) -> dict[str, tuple[int, ...]]:
        return {
            key: tuple(col for _row, col in value)
            for key, value in self.frame_cells.items()
        }


def _find_sheet(pet_dir: Path) -> Path | None:
    for name in SUPPORTED_SHEET_NAMES:
        candidate = pet_dir / name
        if candidate.is_file():
            return candidate
    return None


def _load_meta(pet_dir: Path) -> dict:
    meta_file = pet_dir / "pet.json"
    if not meta_file.is_file():
        return {}
    try:
        data = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_info(pet_dir: Path) -> PetInfo:
    pet_dir = Path(pet_dir)
    if not pet_dir.is_dir():
        raise ValueError(f"不是目录: {pet_dir}")
    sheet = _find_sheet(pet_dir)
    if sheet is None:
        raise ValueError(f"缺少 spritesheet: {pet_dir}")

    meta = _load_meta(pet_dir)
    try:
        # Image.open is lazy: this reads only the container/header.
        with Image.open(sheet) as probe:
            width, height = probe.size
    except OSError as exc:
        raise ValueError(f"无法打开 {sheet}: {exc}") from exc

    if width <= 0 or width % FRAME_COLUMNS != 0:
        raise ValueError(f"宽度 {width} 不是 {FRAME_COLUMNS} 的整数倍: {sheet}")
    cell_w = width // FRAME_COLUMNS

    if height % 9 == 0:
        rows = list(STANDARD_STATES)
        cell_h = height // 9
    elif height % 11 == 0:
        rows = list(STANDARD_STATES) + list(LOOK_ROW_NAMES)
        cell_h = height // 11
    else:
        raise ValueError(f"高度 {height} 不是 9 或 11 的整数倍: {sheet}")

    name = str(meta.get("id") or meta.get("name") or pet_dir.name).strip() or pet_dir.name
    display_name = (
        str(meta.get("displayName") or meta.get("name") or pet_dir.name).strip()
        or pet_dir.name
    )
    description = str(meta.get("description", "")).strip()
    try:
        version = int(meta.get("spriteVersionNumber"))
    except (TypeError, ValueError):
        version = 0

    return PetInfo(
        name=name,
        display_name=display_name,
        description=description,
        path=pet_dir,
        sheet_path=sheet,
        meta=meta,
        sprite_version_number=version,
        cell_w=cell_w,
        cell_h=cell_h,
        rows=rows,
    )


def scan_pets(roots: Iterable[Path]) -> list[PetInfo]:
    """Scan pet directories by header only; same name resolves first-root-wins."""
    pets: list[PetInfo] = []
    seen: set[str] = set()
    for root in roots:
        pets_dir = Path(root) / "pets"
        if not pets_dir.is_dir():
            continue
        for child in pets_dir.iterdir():
            if not child.is_dir():
                continue
            try:
                info = _read_info(child)
            except (ValueError, OSError):
                continue
            key = info.name.lower()
            if key in seen:
                continue
            seen.add(key)
            pets.append(info)
    pets.sort(key=lambda pet: pet.name.lower())
    return pets


def inspect_pet(pet_dir: Path | str) -> PetInfo:
    """Validate one pet directory and return its header-only metadata."""
    return _read_info(Path(pet_dir))


def pil_to_qimage(image: Image.Image):
    """PIL RGBA image → QImage (copies pixels and releases PIL storage)."""
    from PySide6.QtGui import QImage

    rgba = image.convert("RGBA")
    width, height = rgba.size
    raw = rgba.tobytes("raw", "RGBA")
    return QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def load_pet(source: PetInfo | Path | str) -> Pet:
    """Decode one pet; raises ``ValueError`` for invalid folders/sheets."""
    info = source if isinstance(source, PetInfo) else _read_info(Path(source))
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage

    def finish(image, cells: dict[str, list[tuple[int, int]]], buffer=None) -> Pet:
        # Resolve missing standard rows to idle (or the first available row) so
        # a partially populated community sheet still animates deterministically.
        fallback_row = "idle" if cells.get("idle") else next((r for r in info.rows if cells[r]), None)
        fallback_cells = tuple(cells.get(fallback_row, ())) if fallback_row else ()
        frame_cells: dict[str, tuple[tuple[int, int], ...]] = {}
        for row in info.rows:
            frame_cells[row] = tuple(cells[row]) if cells[row] else fallback_cells
        return Pet(
            name=info.name,
            display_name=info.display_name,
            description=info.description,
            path=info.path,
            sheet_path=info.sheet_path,
            meta=info.meta,
            sprite_version_number=info.sprite_version_number,
            cell_w=info.cell_w,
            cell_h=info.cell_h,
            rows=info.rows,
            image=image,
            frame_cells=frame_cells,
            _rgba_buffer=buffer,
        )

    # Fast path: Qt's image plugins decode WebP/PNG/GIF directly into the RGBA
    # buffer we keep.  This avoids Pillow's larger transient decode buffers and
    # keeps startup peak memory close to the final pixel size.
    image = QImage(str(info.sheet_path))
    if not image.isNull():
        if image.format() != QImage.Format.Format_RGBA8888:
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        if image.width() == info.cell_w * FRAME_COLUMNS and image.height() == info.cell_h * len(info.rows):
            cells: dict[str, list[tuple[int, int]]] = {row: [] for row in info.rows}
            for row_index, row in enumerate(info.rows):
                for col in range(FRAME_COLUMNS):
                    cell = image.copy(
                        QRect(col * info.cell_w, row_index * info.cell_h, info.cell_w, info.cell_h)
                    )
                    bits = memoryview(cell.constBits()).cast("B")
                    alpha = bytes(bits[3::4])
                    if len(alpha) - alpha.count(0) >= MIN_VISIBLE_PIXELS:
                        cells[row].append((row_index, col))
            return finish(image, cells)

    # Fallback for exotic image plugins: decode with Pillow, then hand Qt a
    # single owned RGBA copy.  Normal WebP/PNG/GIF assets do not take this path.
    try:
        with Image.open(info.sheet_path) as opened:
            rgba = opened.convert("RGBA")
    except OSError as exc:
        raise ValueError(f"无法打开 {info.sheet_path}: {exc}") from exc
    width, height = rgba.size
    cells: dict[str, list[tuple[int, int]]] = {row: [] for row in info.rows}
    for row_index, row in enumerate(info.rows):
        for col in range(FRAME_COLUMNS):
            box = (
                col * info.cell_w,
                row_index * info.cell_h,
                (col + 1) * info.cell_w,
                (row_index + 1) * info.cell_h,
            )
            alpha = rgba.crop(box).getchannel("A").histogram()
            if sum(alpha[1:]) >= MIN_VISIBLE_PIXELS:
                cells[row].append((row_index, col))
    raw = rgba.tobytes("raw", "RGBA")
    del rgba
    image = QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
    return finish(image, cells)


def frame_image(pet: Pet, slot: str, index: int):
    """Return a QImage copy of one animation frame (for previews/tray icons)."""
    from PySide6.QtCore import QRect

    cells = pet.frame_cells.get(slot)
    if not cells:
        return None
    row, col = cells[index % len(cells)]
    return pet.image.copy(
        QRect(col * pet.cell_w, row * pet.cell_h, pet.cell_w, pet.cell_h)
    )


def thumbnail_for(info: PetInfo, width: int = 104, height: int = 112):
    """Build a small QPixmap for the pet chooser, then release the full sheet."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap

    try:
        with Image.open(info.sheet_path) as opened:
            rgba = opened.convert("RGBA")
        cell = rgba.crop((0, 0, info.cell_w, info.cell_h))
        # Find the first visible idle-row frame so empty leading columns do not
        # produce a blank chooser card.
        chosen = cell
        for col in range(FRAME_COLUMNS):
            candidate = rgba.crop(
                (
                    col * info.cell_w,
                    0,
                    (col + 1) * info.cell_w,
                    info.cell_h,
                )
            )
            if sum(candidate.getchannel("A").histogram()[1:]) >= MIN_VISIBLE_PIXELS:
                chosen = candidate
                break
        chosen.thumbnail((width, height), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        canvas.alpha_composite(
            chosen,
            ((width - chosen.width) // 2, (height - chosen.height) // 2),
        )
        pixmap = QPixmap.fromImage(pil_to_qimage(canvas))
        return pixmap
    except (OSError, ValueError):
        return QPixmap()


def pet_title(info_or_pet: PetInfo | Mapping | None) -> str:
    """Small helper used by tests/settings (kept out of Qt widget modules)."""
    if info_or_pet is None:
        return ""
    if isinstance(info_or_pet, PetInfo):
        return info_or_pet.display_name or info_or_pet.name
    if isinstance(info_or_pet, Mapping):
        return str(info_or_pet.get("display_name") or info_or_pet.get("name") or "")
    return str(info_or_pet)
