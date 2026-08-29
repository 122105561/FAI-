# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（macOS .app / Windows exe 通用）。

macOS 构建：  pyinstaller --noconfirm fai_tool.spec
Windows 构建：双击 build_windows.bat（或运行同一命令）
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(SPEC))

hidden = [
    "openpyxl",
    "fitz",
    "cv2",
    "numpy",
    "xlrd",
    "xlwt",
    "xlutils",
    "PIL",
]
if sys.platform == "darwin":
    # macOS 原生 OCR（Vision/Quartz）
    hidden += ["Vision", "Quartz", "Foundation", "CoreFoundation", "objc", "pyobjc"]
elif sys.platform == "win32":
    # Windows 原生 OCR（winocr -> winrt-windows-media-ocr）
    hidden += [
        "winocr",
        "winrt",
        "winrt.windows.globalization",
        "winrt.windows.media.ocr",
        "winrt.windows.storage.streams",
        "winrt.windows.graphics.imaging",
    ]

a = Analysis(
    [os.path.join(ROOT, "fai_app", "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FAI全尺寸检验标注提取工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="FAI全尺寸检验标注提取工具",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="FAI全尺寸检验标注提取工具.app",
        icon=None,
        bundle_identifier="com.fai.inspection-tool",
    )
