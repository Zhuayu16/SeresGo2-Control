# -*- mode: python ; coding: utf-8 -*-
"""Build the single-file Windows application with PyInstaller and PySide6."""

import os
from pathlib import Path

app = Path(SPECPATH)
root = app.parent
hal = root / "Seres-RoboDog-main"
os.environ["QT_API"] = "pyside6"

analysis = Analysis(
    [str(app / "start.py")],
    datas=[
        (str(root / "go2_description.urdf"), "."),
        (str(app / "assets"), "assets"),
        (str(app / "saidog" / "signals_config.json"), "saidog"),
        (str(app / "saidog" / "robotdog.ico"), "saidog"),
        *[(str(hal / name), "Seres-RoboDog-main")
          for name in ("signals_config.json", "udp_receive.py", "ut3200_serial.py")],
    ],
    hiddenimports=["PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "matplotlib.backends.backend_qtagg"],
    excludes=["PyQt5", "PyQt6", "PySide2"],
)

archive = PYZ(analysis.pure)
exe = EXE(
    archive,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="SeresGo2-Control",
    icon=str(app / "assets" / "seres-logo.png"),
    console=False,
    upx=False,
)
