# -*- coding: utf-8 -*-
"""样式回归：勾选图标路径、占位符与设置页样式段落。

用法：
    .venv\\Scripts\\python.exe pet\\test_style.py
"""
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import pet_style  # noqa: E402

HERE = Path(__file__).resolve().parent
FAILURES = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra}")
    if not cond:
        FAILURES.append(name)


def main():
    app = QApplication(sys.argv)

    # 1. 正常路径：应用目录 assets/check.png → QSS 用文件路径且可加载
    pet_style.apply_codex_style(app, [HERE, HERE / "assets"])
    qss = app.styleSheet()
    check("占位符已替换", "__CHECK_IMAGE__" not in qss and "__CHEVRON_IMAGE__" not in qss)
    m = re.search(r"image:\s*url\(\"([^\"]+)\"\)", qss)
    check("QSS 使用文件路径引用", m is not None, f"({qss[qss.find('indicator:checked'):qss.find('indicator:checked')+120] if 'indicator:checked' in qss else ''})")
    if m:
        pix = QPixmap(m.group(1))
        check("check.png 可加载（QPixmap 非空）", not pix.isNull(), f"({m.group(1)})")
        check("引用的是真实文件", Path(m.group(1)).is_file())

    m_chevron = re.search(
        r'QComboBox::down-arrow\s*\{[^}]*image:\s*url\("([^"]+)"\)', qss, re.S
    )
    check("下拉箭头使用本地图片", m_chevron is not None)
    if m_chevron:
        pix = QPixmap(m_chevron.group(1))
        check("chevron-down.png 可加载（QPixmap 非空）", not pix.isNull(), f"({m_chevron.group(1)})")
        check("下拉箭头引用真实文件", Path(m_chevron.group(1)).is_file())

    check("设置页样式已注入", "#PetSettingsTitle" in qss and "PetPrimaryButton" in qss)
    check("设置页使用 DSH 主题色", "#0F1115" in qss and "#4176E6" in qss and "#EBEEF2" in qss)
    check("不再使用旧绿色主题", "#10A37F" not in qss and "#E9F7F2" not in qss)
    check("菜单项使用 14px DSH 默认字号", "QMenu::item" in qss and "font-size: 14px" in qss)
    font = app.font()
    check("应用默认字号为 14px", font.pixelSize() == 14, f"(pixelSize={font.pixelSize()})")
    check(
        "默认字体使用 DSH 字体栈",
        "Segoe UI" in font.families() and "Microsoft YaHei" in font.families(),
        f"({font.families()[:4]})",
    )

    # 2. 兜底场景：找不到任何资源根 → 不崩溃、无占位符残留
    pet_style.apply_codex_style(app, [HERE / "this-root-does-not-exist"])
    qss2 = app.styleSheet()
    check(
        "无资源时不崩溃",
        "__CHECK_IMAGE__" not in qss2 and "__CHEVRON_IMAGE__" not in qss2,
    )

    print()
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项: {FAILURES}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
