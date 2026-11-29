# -*- mode: python ; coding: utf-8 -*-
"""Variante console : même application, avec une fenêtre de terminal.

Sert au diagnostic : les erreurs s'affichent au lieu d'être avalées par le mode fenêtré.
"""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = []
binaries = []
hiddenimports = []

datas += collect_data_files("PySide6", subdir="Qt6/resources")
datas += collect_data_files("PySide6", subdir="Qt6/translations")
binaries += collect_dynamic_libs("PySide6")

a = Analysis(
    ["socialwall.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + ["PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtQml", "PySide6.QtQuick"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SocialWall-console",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="SocialWall-console",
)
