"""The ATC Energy logo: window icon, the small emblem in the window corner, and the full logo for the About box."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap

ORGANIZATION = "ATC Energy"


def asset(name: str) -> Path:
    """A file of src/atc_flash_tool/assets, from the source tree or from inside the PyInstaller folder."""
    if getattr(sys, "frozen", False):
        root = Path(getattr(sys, "_MEIPASS", "")) / "atc_flash_tool"
    else:
        root = Path(__file__).parent.parent
    return root / "assets" / name


def app_icon() -> QIcon:
    icon = QIcon()
    pix = QPixmap(str(asset("emblem.png")))
    if not pix.isNull():
        for size in (16, 24, 32, 48, 64, 128, 256):
            icon.addPixmap(pix.scaledToHeight(size, Qt.TransformationMode.SmoothTransformation))
    return icon


def emblem_pixmap(height: int) -> QPixmap:
    pix = QPixmap(str(asset("emblem.png")))
    return pix.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation) if not pix.isNull() else pix


def logo_pixmap(height: int) -> QPixmap:
    pix = QPixmap(str(asset("logo.png")))
    return pix.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation) if not pix.isNull() else pix


def set_windows_app_id() -> None:
    """Lets the Windows taskbar show our icon instead of the Python one (no effect elsewhere)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ATC.ESP32.FlashTool")
    except Exception:
        pass
