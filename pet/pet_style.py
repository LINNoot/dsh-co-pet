# -*- coding: utf-8 -*-
"""DSH 桌宠 — 与 DeepSeek Harness 0.4 界面统一的 QSS 与字体。

设计 token 取自 DSH 的 ``@deepseek-ai/dsh-client-ui-theme``（0.4.0-rc.1）：

* 字体：DSH 默认文本栈（Windows 上实际为 Segoe UI + Microsoft YaHei），默认 14px。
* 中性色：白底 ``#FFFFFF``、浮层 ``#E9ECF2``、选中 ``#EBEEF2``、hover ``#F1F3F5``；
  正文 ``#0F1115``（neutral-bluish-1000）、次级 ``#61666B``（700）、弱化 ``#979DA6``。
* 边框：``#F5F5F5`` / ``#E6E6E6`` / ``#E0E0E0`` / ``#D6D6D6``（black 4/10/12/16%）。
* 主按钮：``#0F1115``，hover ``#43454A``；焦点/活动信息：``#4176E6``。
* 语义色：成功 ``#22C55E``、警告文字 ``#DD8629``（amber-600）、错误 ``#EC1313``。

字体查找顺序：DSH 文本栈 → 系统回退。应用目录 ``fonts/`` 里的旧 SF Pro
字体若存在仍会注册，但不会再被优先使用。
"""
from __future__ import annotations

from pathlib import Path

# DSH base.css 的默认文本字体栈。前两项在 Windows 上不存在，Qt 会按顺序回退到
# Segoe UI（拉丁）和 Microsoft YaHei（中文），与 DSH Web GUI 保持一致。
FONT_FAMILIES = [
    "-apple-system",
    "BlinkMacSystemFont",
    "Segoe UI",
    "PingFang SC",
    "Hiragino Sans GB",
    "Microsoft YaHei",
    "Helvetica Neue",
    "Helvetica",
    "Arial",
    "sans-serif",
]
FONT_PX = 14

DSH_QSS = """
/* ---- DSH 0.4 light theme tokens ------------------------------------- */
QMenu {
    background-color: #FFFFFF;
    border: 1px solid #E0E0E0;
    border-radius: 12px;
    padding: 6px;
    font-size: 14px;
}
QMenu::item {
    background-color: transparent;
    color: #0F1115;
    padding: 8px 28px 8px 12px;
    border-radius: 8px;
    font-size: 14px;
}
QMenu::item:selected {
    background-color: #F1F3F5;
    color: #0F1115;
}
QMenu::item:disabled {
    color: #979DA6;
}
QMenu::separator {
    height: 1px;
    background-color: #EBEEF2;
    margin: 6px 8px;
}
QMenu::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #ADB2B8;
    border-radius: 4px;
    background-color: #FFFFFF;
}
QMenu::indicator:checked {
    background-color: #0F1115;
    border: 1px solid #0F1115;
    image: __CHECK_IMAGE__;
}
QMenu::indicator:disabled {
    background-color: #F1F3F5;
    border-color: #EBEEF2;
}

QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #D6D6D6;
    border-radius: 8px;
    padding: 7px 16px;
    color: #0F1115;
    font-size: 13px;
}
QPushButton:hover {
    background-color: #F1F3F5;
    border-color: #ADB2B8;
}
QPushButton:pressed {
    background-color: #E9EBEE;
}
QPushButton:default {
    background-color: #0F1115;
    border-color: #0F1115;
    color: #FFFFFF;
}
QPushButton:default:hover {
    background-color: #43454A;
    border-color: #43454A;
}
QPushButton:default:pressed {
    background-color: #2C2C2E;
    border-color: #2C2C2E;
}

QCheckBox {
    color: #0F1115;
    font-size: 14px;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #ADB2B8;
    border-radius: 4px;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border-color: #61666B;
}
QCheckBox::indicator:checked {
    background-color: #0F1115;
    border-color: #0F1115;
    image: __CHECK_IMAGE__;
}
QCheckBox::indicator:disabled {
    background-color: #F1F3F5;
    border-color: #EBEEF2;
}

QLabel {
    color: #0F1115;
    font-size: 14px;
}

QMessageBox {
    background-color: #FFFFFF;
}
QMessageBox QLabel {
    font-size: 14px;
}

QToolTip {
    background-color: #2C2C2E;
    color: #FFFFFF;
    border: 1px solid #2C2C2E;
    border-radius: 8px;
    padding: 5px 8px;
    font-size: 12px;
}

QDialog {
    background-color: #FFFFFF;
}
#CodexDialog {
    background-color: #F9FAFB;
}

/* ---- Settings page (native Qt, DSH-neutral) ------------------------- */
#PetSettingsTitle {
    color: #0F1115;
    font-size: 20px;
    font-weight: 600;
}
#PetConnectionLabel, #PetHintLabel {
    color: #61666B;
    font-size: 12px;
}
#PetValueLabel {
    color: #0F1115;
    font-size: 12px;
    font-weight: 600;
}
#PetStatusLabel {
    color: #61666B;
    font-size: 12px;
}
#PetDirtyLabel {
    color: #DD8629;
    font-size: 12px;
}
QDialog QLabel {
    color: #0F1115;
    font-size: 14px;
}
QTabWidget::pane {
    border: 1px solid #E0E0E0;
    border-radius: 12px;
    background: #F9FAFB;
    top: -1px;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QTabBar::tab {
    background: transparent;
    color: #61666B;
    border: none;
    border-radius: 8px;
    padding: 8px 16px;
    margin-right: 4px;
    font-size: 14px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #EBEEF2;
    color: #0F1115;
}
QTabBar::tab:hover:!selected {
    background: #F1F3F5;
    color: #0F1115;
}
QLineEdit, QSpinBox, QComboBox {
    background: #FFFFFF;
    color: #0F1115;
    border: 1px solid #D6D6D6;
    border-radius: 8px;
    padding: 5px 8px;
    min-height: 22px;
    font-size: 14px;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {
    border-color: #ADB2B8;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #4176E6;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    background: #F9FAFB;
    color: #979DA6;
    border-color: #EBEEF2;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
    subcontrol-origin: padding;
    subcontrol-position: top right;
}
QComboBox::down-arrow {
    image: __CHEVRON_IMAGE__;
    width: 12px;
    height: 12px;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 18px;
    border: none;
    background: transparent;
}
QListWidget {
    background: #FFFFFF;
    color: #0F1115;
    border: 1px solid #E0E0E0;
    border-radius: 12px;
    padding: 4px;
    outline: 0;
    font-size: 14px;
}
QListWidget::item {
    border-radius: 8px;
    padding: 6px 8px;
}
QListWidget::item:hover {
    background: #F1F3F5;
}
QListWidget::item:selected {
    background: #EBEEF2;
    color: #0F1115;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #EBEEF2;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #0F1115;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 8px;
    background: #FFFFFF;
    border: 2px solid #0F1115;
}
QSlider::handle:horizontal:hover {
    background: #F1F3F5;
    border-color: #4176E6;
}
QPushButton#PetPrimaryButton {
    background: #0F1115;
    color: #FFFFFF;
    border: 1px solid #0F1115;
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#PetPrimaryButton:hover {
    background: #43454A;
    border-color: #43454A;
}
QPushButton#PetPrimaryButton:pressed {
    background: #2C2C2E;
    border-color: #2C2C2E;
}
QPushButton#PetPrimaryButton:disabled {
    background: #EBEEF2;
    color: #979DA6;
    border-color: #EBEEF2;
}
QPushButton#PetSecondaryButton {
    background: #FFFFFF;
    color: #0F1115;
    border: 1px solid #D6D6D6;
    border-radius: 8px;
    padding: 7px 14px;
    font-size: 13px;
}
QPushButton#PetSecondaryButton:hover {
    background: #F1F3F5;
    border-color: #ADB2B8;
}
QPushButton#PetSecondaryButton:pressed {
    background: #E9EBEE;
}
QPushButton#PetSmallButton {
    background: transparent;
    color: #0F1115;
    border: 1px solid #E6E6E6;
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 12px;
}
QPushButton#PetSmallButton:hover {
    background: #F1F3F5;
    border-color: #ADB2B8;
}
QPushButton#PetSmallButton:pressed {
    background: #E9EBEE;
}
QPushButton#PetSmallButton:disabled {
    color: #ADB2B8;
    border-color: #EBEEF2;
    background: transparent;
}
QPushButton#PetDangerButton {
    background: #FFFFFF;
    color: #EC1313;
    border: 1px solid #F2B8B8;
    border-radius: 8px;
    padding: 7px 14px;
    font-size: 13px;
}
QPushButton#PetDangerButton:hover {
    background: #FEF2F2;
    border-color: #EC1313;
}
QPushButton#PetDangerButton:pressed {
    background: #FEE2E2;
}
QPushButton:disabled {
    color: #ADB2B8;
    border-color: #EBEEF2;
    background: #F9FAFB;
}
#PetSeparator {
    color: #EBEEF2;
    background: #EBEEF2;
    max-height: 1px;
    border: none;
}
"""

# 兼容旧名；新代码使用 DSH_QSS / apply_dsh_style。
CODEX_QSS = DSH_QSS


def load_apple_fonts(fonts_roots) -> bool:
    """注册应用目录 ``fonts/`` 中的字体文件（兼容旧宠物包资源）。"""
    from PySide6.QtGui import QFontDatabase

    loaded = False
    for root in fonts_roots:
        fonts_dir = Path(root) / "fonts"
        if not fonts_dir.is_dir():
            continue
        for path in sorted(fonts_dir.glob("*")):
            if path.suffix.lower() not in (".otf", ".ttf"):
                continue
            if path.name.startswith("SF-Pro-Text") or path.name.startswith("SFProText"):
                try:
                    if QFontDatabase.addApplicationFont(str(path)) >= 0:
                        loaded = True
                except Exception:
                    pass
    return loaded


def _find_asset_path(name: str) -> Path | None:
    """在任意根目录下查找资源文件，返回真实路径。"""
    for root in _assets_roots:
        p = Path(root) / name
        if p.is_file():
            return p
    return None


def _find_asset_data_uri(name: str) -> str | None:
    """在任意根目录下查找资源文件，返回 base64 data URI（QSS 兜底用）。"""
    import base64

    for root in _assets_roots:
        p = Path(root) / name
        if p.is_file():
            try:
                data = p.read_bytes()
            except OSError:
                continue
            return "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    return None


def _resolve_asset_image(name: str) -> str:
    """返回 QSS ``image:`` 可用的应用图片引用。

    Qt 样式表对 base64 data URI 支持不可靠（框有、对勾不渲染），因此优先真实
    文件路径：应用目录 ``assets/<name>``，其次 PyInstaller 内嵌资源，最后
    data URI 兜底（总比什么都没有好）。
    """
    import sys

    # 1) 各根目录下的 <name> / assets/<name>（exe 旁或脚本旁）
    for candidate in (name, f"assets/{name}"):
        p = _find_asset_path(candidate)
        if p is not None:
            return f'url("{p.resolve().as_posix()}")'

    # 2) PyInstaller onefile 内嵌资源（--add-data "assets;assets"）
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / "assets" / name
        if p.is_file():
            return f'url("{p.resolve().as_posix()}")'

    # 3) data URI 兜底
    uri = _find_asset_data_uri(name) or _find_asset_data_uri(f"assets/{name}")
    if uri:
        return f"url({uri})"

    return "none"


def _resolve_check_image() -> str:
    return _resolve_asset_image("check.png")


def _resolve_chevron_image() -> str:
    return _resolve_asset_image("chevron-down.png")


_assets_roots: list = []


def apply_dsh_style(app, roots=()) -> None:
    """应用 DSH 风格 QSS，并设置应用默认字体（DSH 文本栈，14px）。"""
    global _assets_roots
    _assets_roots = list(roots)

    load_apple_fonts(roots)

    from PySide6.QtGui import QFont

    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPixelSize(FONT_PX)
    app.setFont(font)

    qss = (
        DSH_QSS.replace("__CHECK_IMAGE__", _resolve_check_image())
        .replace("__CHEVRON_IMAGE__", _resolve_chevron_image())
    )
    app.setStyleSheet(qss)


def apply_codex_style(app, roots=()) -> None:
    """旧入口，等价于 :func:`apply_dsh_style`。"""
    apply_dsh_style(app, roots)
