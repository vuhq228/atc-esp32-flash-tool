import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("pytestqt")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtGui import QImage

from atc_flash_tool.gui import branding
from atc_flash_tool.gui.app import MainWindow
from atc_flash_tool.gui.settings import Settings


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("ATC_FLASH_TOOL_HOME", str(tmp_path / "home"))


def test_logo_files_are_shipped_and_transparent():
    for name in ("logo.png", "emblem.png", "app.ico"):
        assert branding.asset(name).is_file()
    img = QImage(str(branding.asset("logo.png")))
    assert not img.isNull() and img.hasAlphaChannel()
    assert img.pixelColor(2, 2).alpha() == 0  # the white background of the original picture is gone
    ico = branding.asset("app.ico").read_bytes()
    assert ico[:4] == b"\x00\x00\x01\x00" and int.from_bytes(ico[4:6], "little") >= 5  # several icon sizes


def test_window_shows_icon_and_logo_and_about_has_the_logo(qtbot, monkeypatch):
    win = MainWindow(Settings(), port_lister=lambda: [])
    qtbot.addWidget(win, before_close_func=lambda w: (w.package_tab.wait_idle(), w.flash_tab.stop_scanning()))
    win.flash_tab.stop_scanning()
    assert not win.windowIcon().isNull() and not win.windowIcon().pixmap(32, 32).isNull()
    assert win.logo.pixmap() is not None and not win.logo.pixmap().isNull() and win.logo.pixmap().height() == 28
    shown = []
    monkeypatch.setattr(
        "atc_flash_tool.gui.app.QMessageBox.exec", lambda self: shown.append(self.iconPixmap().height())
    )
    win._show_about()
    assert shown == [200]
