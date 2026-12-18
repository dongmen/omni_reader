# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build spec for OmniReader Lite.
# Build with: pyinstaller build.spec --noconfirm

import sys
from pathlib import Path

block_cipher = None

# --- Collect PyQt6 + PyQt6-Qt6 + PyQt6-sip fully ---
# PyQt6 has a complex package structure; partial collection always misses files.
# --collect-all is the only reliable way to bundle it with PyInstaller.
from PyInstaller.utils.hooks import collect_all

pyqt6_datas, pyqt6_binaries, pyqt6_hiddenimports = collect_all('PyQt6')
pyqt6_qt6_datas, pyqt6_qt6_binaries, pyqt6_qt6_hiddenimports = collect_all('PyQt6.Qt6')
pyqt6_sip_datas, pyqt6_sip_binaries, pyqt6_sip_hiddenimports = collect_all('PyQt6.sip')

# --- Collect mobi (MOBI/AZW3 内嵌转换) fully ---
# mobi 是含子包（kindleunpack 等）的复杂包，必须整体收集，
# 否则打包后运行会报 ModuleNotFoundError。
mobi_datas, mobi_binaries, mobi_hiddenimports = collect_all('mobi')

# --- Python 3.13 已移除标准库 imghdr，mobi 依赖其 backport（standard-imghdr
# 提供的顶层 imghdr 包）。PyInstaller 会误判 imghdr 为已废弃标准库而不收集，
# 因此显式 collect_all('imghdr') 将其整体打进包体，确保运行时 `import imghdr` 可解析。
imghdr_datas, imghdr_binaries, imghdr_hiddenimports = collect_all('imghdr')

# --- 内置 Tesseract OCR 运行时（扫描版 PDF 中文识别）---
# 整个 vendor/tesseract 目录按 datas 收集到 tesseract/ 下。tesseract.exe 依赖
# 同目录 DLL 与 tessdata/ 语言包，均由 exe 运行时动态加载，PyInstaller 无需
# 分析它们的导入，故作为 datas（而非 binaries）平铺即可。PyInstaller 6.x
# onedir 会把 datas 落到 _internal/tesseract/。
tesseract_datas = [('vendor/tesseract', 'tesseract')]

# Merge all collected items
all_datas = (
    pyqt6_datas + pyqt6_qt6_datas + pyqt6_sip_datas + mobi_datas + imghdr_datas
    + tesseract_datas
)
all_binaries = (
    pyqt6_binaries + pyqt6_qt6_binaries + pyqt6_sip_binaries
    + mobi_binaries + imghdr_binaries
)
all_hiddenimports = (
    pyqt6_hiddenimports + pyqt6_qt6_hiddenimports + pyqt6_sip_hiddenimports
    + mobi_hiddenimports + imghdr_hiddenimports + ['pytesseract']
)

# Additional hidden imports that collect_all might miss
all_hiddenimports += [
    'PyQt6.QtWidgets',
    'PyQt6.QtCore',
    'PyQt6.QtGui',
    'PyQt6.QtNetwork',
    'PyQt6.QtPrintSupport',
    'PyQt6.QtOpenGL',
    'PyQt6.QtOpenGLWidgets',
    'PyQt6.sip',
    # Third-party dependencies
    'fitz',
    'pymupdf',
    'ebooklib',
    'lxml',
    'lxml._elementpath',
    'lxml.etree',
    'bs4',
    'numpy',
    'PIL',
    'chardet',
    # Python 3.13 已移除标准库 imghdr，mobi 依赖其 backport
    'standard-imghdr',
    'imghdr',
]

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=all_binaries,
    datas=all_datas + [('assets/icon.ico', 'assets')],
    hiddenimports=all_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Exclude heavy unused modules to reduce size
        'tkinter',
        'matplotlib',
        'scipy',
        'pandas',
        'IPython',
        'notebook',
        'jupyterlab',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='OmniReader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # 不显示控制台窗口（生产模式），错误通过 MessageBox 捕获
    icon='assets/icon.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='OmniReader',
)
