import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")

from atc_flash_tool.gui.port_arbiter import CONSOLE, FLASH, PortArbiter


def test_free_port_goes_to_either_side():
    a = PortArbiter()
    assert a.acquire_flash("loc:1-1") is None and a.owner("loc:1-1") == FLASH
    assert a.acquire_console("loc:1-2") is None and a.owner("loc:1-2") == CONSOLE
    assert a.console_ports() == ["loc:1-2"] and a.any_console()


def test_console_cannot_open_port_being_flashed():
    a = PortArbiter()
    a.acquire_flash("k")
    assert "nạp flash" in a.acquire_console("k")
    assert a.owner("k") == FLASH
    a.release("k", FLASH)
    assert a.acquire_console("k") is None


def test_flash_asks_console_to_close_and_gets_the_port():
    a = PortArbiter()
    a.acquire_console("k")
    asked = []

    def closer(key):
        asked.append(key)
        a.release(key, CONSOLE)  # the Console tab closes its session
        return True

    a.console_closer = closer
    assert a.acquire_flash("k") is None
    assert asked == ["k"] and a.owner("k") == FLASH and not a.any_console()


def test_flash_refused_when_operator_declines_or_no_closer():
    a = PortArbiter()
    a.acquire_console("k")
    assert "console" in a.acquire_flash("k")  # nobody to ask: refuse
    a.console_closer = lambda key: False
    assert "từ chối" in a.acquire_flash("k")
    a.console_closer = lambda key: True  # claims success but never released: still refused
    assert a.acquire_flash("k") is not None
    assert a.owner("k") == CONSOLE


def test_release_only_by_owner_and_signals(qtbot=None):
    a = PortArbiter()
    seen = []
    a.changed.connect(seen.append)
    a.acquire_flash("k")
    a.release("k", CONSOLE)  # not the owner: ignored
    assert a.owner("k") == FLASH
    a.release("k", FLASH)
    a.release("k", FLASH)  # twice is fine
    assert a.owner("k") is None
    assert seen == ["k", "k"]
