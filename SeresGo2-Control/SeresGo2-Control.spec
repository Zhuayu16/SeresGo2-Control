# -*- mode: python ; coding: utf-8 -*-
"""Build the single-file Windows application with PyInstaller and PyQt5."""

import os
from pathlib import Path

app = Path(SPECPATH)
root = app.parent
hal = root / "Seres-RoboDog-main"
os.environ["QT_API"] = "pyqt5"

analysis = Analysis(
    [str(app / "start.py")],
    datas=[
        (str(root / "go2_description.urdf"), "."),
        (str(app / "assets"), "assets"),
        *[(str(hal / name), "Seres-RoboDog-main")
          for name in ("signals_config.json", "udp_receive.py", "ut3200_serial.py")],
    ],
    hiddenimports=["PyQt5.QtOpenGL", "PyQt5._QOpenGLFunctions_2_0", "PyQt5.QtSerialPort"],
    excludes=["PyQt6", "PySide2", "PySide6"],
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
