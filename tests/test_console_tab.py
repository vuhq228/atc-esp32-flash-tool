import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("pytestqt")
pytest.importorskip("PySide6.QtWidgets")

from atc_flash_tool.gui.app import MainWindow
from atc_flash_tool.gui.console_tab import ConsoleTab
from atc_flash_tool.gui.port_arbiter import PortArbiter
from atc_flash_tool.gui.ports import PortInfo
from atc_flash_tool.gui.settings import Settings

from .fake_serial import FakeSerial


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("ATC_FLASH_TOOL_HOME", str(tmp_path / "home"))


def _p(dev, loc, vid=0x10C4, pid=0xEA60, serial=None):
    return PortInfo(dev, vid, pid, serial, loc, "USB to UART")


class Boards:
    """Hands out one FakeSerial per port name, like opening real ports."""

    def __init__(self):
        self.ports: dict[str, FakeSerial] = {}
        self.fail: set[str] = set()

    def __call__(self, port, baud):
        if port in self.fail:
            raise OSError("Access is denied")
        return self.ports.setdefault(port, FakeSerial(port, baud))


def _tab(qtbot, *ports, settings=None, numbers=None):
    settings = settings or Settings()
    boards = Boards()
    arbiter = PortArbiter()
    nums = numbers or {}
    tab = ConsoleTab(settings, arbiter, lambda key: nums.setdefault(key, len(nums) + 1), opener=boards)
    qtbot.addWidget(tab, before_close_func=lambda w: w.close_all())
    tab.apply_ports(list(ports))
    return tab, boards, arbiter


def _text(console):
    console.pane.flush_now()
    return console.pane.text()


def test_lists_only_esp_usb_uart_chips_until_show_all(qtbot):
    ports = [_p("COM7", "1-1"), _p("COM3", "1-2", 0x046D, 0xC534), _p("COM5", "1-3", 0x303A, 0x1001)]
    tab, _, _ = _tab(qtbot, *ports)
    assert sorted(tab.rows) == ["loc:1-1", "loc:1-3"]
    tab.settings.show_all_ports = True
    tab.set_show_all(True)
    assert sorted(tab.rows) == ["loc:1-1", "loc:1-2", "loc:1-3"]
    assert "không phải chip ESP32" in tab.rows["loc:1-2"][1].info.text()
    tab.settings.show_all_ports = False
    tab.set_show_all(False)
    assert "loc:1-2" not in tab.rows


def test_show_all_box_is_shared_between_tabs(qtbot):
    win = MainWindow(Settings(), port_lister=lambda: [])
    qtbot.addWidget(win, before_close_func=lambda w: (w.package_tab.wait_idle(), w.flash_tab.stop_scanning()))
    win.flash_tab.stop_scanning()
    win.console_tab.chk_all.setChecked(True)
    assert win.flash_tab.chk_all_ports.isChecked() and win.settings.show_all_ports
    win.flash_tab.chk_all_ports.setChecked(False)
    assert not win.console_tab.chk_all.isChecked() and not win.settings.show_all_ports
    assert win.tabs.tabText(win.tabs.indexOf(win.console_tab)) == "Console"


def test_open_ports_get_own_console_and_log_file(qtbot):
    tab, boards, arbiter = _tab(qtbot, _p("COM7", "1-1"), _p("COM8", "1-2"))
    tab.rows["loc:1-1"][1].check.setChecked(True)
    tab.rows["loc:1-2"][1].check.setChecked(True)
    assert sorted(tab.consoles) == ["loc:1-1", "loc:1-2"] and tab.strip.count() == 2
    assert arbiter.console_ports() == ["loc:1-1", "loc:1-2"]
    boards.ports["COM7"].feed(b"boot A\r\n")
    boards.ports["COM8"].feed(b"E (12) wifi: failed\r\n")
    c7, c8 = tab.consoles["loc:1-1"], tab.consoles["loc:1-2"]
    qtbot.waitUntil(lambda: "boot A" in _text(c7) and "failed" in _text(c8))
    assert "boot A" not in _text(c8)  # each port keeps its own view
    log7 = c7.log.path
    assert log7.parent == tab.settings.log_folder()
    assert log7.name.startswith("COM7-logs-UNKNOWN-")
    qtbot.waitUntil(lambda: "boot A" in log7.read_text(encoding="utf-8"))
    assert "chưa biết MAC" in c7.pane.file_label.text()


def test_mac_in_boot_log_renames_file_and_is_remembered(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"))
    tab.open_port("loc:1-1")
    c = tab.consoles["loc:1-1"]
    boards.ports["COM7"].feed(b"WiFi MAC: aa:bb:cc:dd:ee:01\r\n")
    qtbot.waitUntil(lambda: "-AABBCCDDEE01-" in c.log.path.name)
    assert tab.settings.macs["loc:1-1"] == "AABBCCDDEE01"
    assert len(list(tab.settings.log_folder().iterdir())) == 1  # renamed, not copied
    assert "chưa biết MAC" not in c.pane.file_label.text()


def test_mac_known_from_flash_run_or_native_usb_names_file_at_once(qtbot):
    s = Settings(macs={"loc:1-1": "C49E7E3852C0"})
    native = _p("COM9", "1-2", 0x303A, 0x1001, serial="AA:BB:CC:DD:EE:05")
    tab, _, _ = _tab(qtbot, _p("COM7", "1-1"), native, settings=s)
    tab.open_port("loc:1-1")
    tab.open_port("loc:1-2")
    assert "-C49E7E3852C0-" in tab.consoles["loc:1-1"].log.path.name
    assert "-AABBCCDDEE05-" in tab.consoles["loc:1-2"].log.path.name


def test_baud_dropdown_per_port_is_remembered(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"), _p("COM8", "1-2"))
    tab.open_port("loc:1-1")
    row = tab.rows["loc:1-1"][1]
    row.baud.setCurrentIndex(row.baud.findData(921600))
    assert boards.ports["COM7"].baudrate == 921600
    assert tab.settings.console_bauds == {"loc:1-1": 921600}
    assert tab.rows["loc:1-2"][1].baud.currentData() == 115200
    tab.close_port("loc:1-1")
    tab.open_port("loc:1-1")  # comes back with the baud chosen for it
    assert tab.consoles["loc:1-1"].session.baud == 921600
    tab.default_baud.setCurrentIndex(tab.default_baud.findData(9600))
    tab._default_baud_chosen()
    assert boards.ports["COM7"].baudrate == 9600 and tab.settings.console_bauds == {}
    assert tab.rows["loc:1-2"][1].baud.currentData() == 9600


def test_command_goes_only_to_ticked_ports_with_chosen_line_end(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"), _p("COM8", "1-2"), _p("COM9", "1-3"))
    for key in ("loc:1-1", "loc:1-2", "loc:1-3"):
        tab.open_port(key)
    tab.targets["loc:1-1"].setChecked(True)
    tab.targets["loc:1-2"].setChecked(False)
    tab.targets["loc:1-3"].setChecked(True)
    tab.eol.setCurrentText("CRLF")
    tab.cmd.setText("status")
    assert tab.send_command() == ["COM7", "COM9"]
    assert boards.ports["COM7"].written == b"status\r\n" and boards.ports["COM9"].written == b"status\r\n"
    assert boards.ports["COM8"].written == b""
    assert tab.cmd.text() == ""
    assert "> status" in _text(tab.consoles["loc:1-1"])
    tab.cmd.setText("x")
    tab.targets["loc:1-1"].setChecked(False)
    tab.targets["loc:1-3"].setChecked(False)
    assert tab.send_command() == [] and tab.cmd.text() == "x"  # nothing ticked: nothing sent, text kept


def test_reset_button_pulses_rts_and_notes_it(qtbot, monkeypatch):
    monkeypatch.setattr("atc_flash_tool.core.serial_session.RESET_PULSE_S", 0)
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"))
    tab.open_port("loc:1-1")
    c = tab.consoles["loc:1-1"]
    c.pane.btn_reset.click()
    assert boards.ports["COM7"].rts is False and boards.ports["COM7"].dtr is False
    assert "Reset board" in _text(c)


def test_filter_clear_autoscroll_and_timestamp_are_per_port(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"), _p("COM8", "1-2"))
    tab.open_port("loc:1-1")
    tab.open_port("loc:1-2")
    c7, c8 = tab.consoles["loc:1-1"], tab.consoles["loc:1-2"]
    boards.ports["COM7"].feed(b"alpha\r\nbeta\r\n")
    qtbot.waitUntil(lambda: len(c7.pane.lines) >= 3)  # two lines + the "opened" note
    c7.pane.filter.setText("alp")
    assert "alpha" in c7.pane.text() and "beta" not in c7.pane.text()
    c7.pane.chk_scroll.setChecked(False)
    assert c8.pane.chk_scroll.isChecked()
    c7.pane.filter.setText("")
    c7.pane.chk_ts.setChecked(False)
    assert "[" not in c7.pane.text().splitlines()[1]
    log = c7.log.path
    c7.pane.btn_clear.click()
    assert c7.pane.text() == "" and "alpha" in log.read_text(encoding="utf-8")  # the file keeps everything


def test_port_being_flashed_is_locked_and_cannot_be_opened(qtbot):
    tab, _, arbiter = _tab(qtbot, _p("COM7", "1-1"))
    assert arbiter.acquire_flash("loc:1-1") is None
    row = tab.rows["loc:1-1"][1]
    assert not row.check.isEnabled() and "khóa" in row.info.text() and "🔒" in row.check.text()
    assert tab.open_port("loc:1-1") is False and "nạp flash" in tab.messages[-1]
    assert tab.consoles == {}
    arbiter.release("loc:1-1", "flash")
    assert row.check.isEnabled() and "🔒" not in row.check.text()  # unlocked, but not reopened
    assert tab.consoles == {}


def test_flash_asks_before_taking_open_port(qtbot, monkeypatch):
    tab, boards, arbiter = _tab(qtbot, _p("COM7", "1-1"))
    tab.open_port("loc:1-1")
    log = tab.consoles["loc:1-1"].log.path
    asked = []
    monkeypatch.setattr(tab, "confirm_close_for_flash", lambda dev: asked.append(dev) or False)
    assert "console" in arbiter.acquire_flash("loc:1-1")
    assert asked == ["COM7"] and "loc:1-1" in tab.consoles and arbiter.owner("loc:1-1") == "console"
    monkeypatch.setattr(tab, "confirm_close_for_flash", lambda dev: asked.append(dev) or True)
    assert arbiter.acquire_flash("loc:1-1") is None
    assert "loc:1-1" not in tab.consoles and tab.strip.count() == 0 and boards.ports["COM7"].closed
    assert arbiter.owner("loc:1-1") == "flash" and log.exists()  # the log written so far stays
    arbiter.release("loc:1-1", "flash")
    assert "loc:1-1" not in tab.consoles  # never reopened on its own


def test_locked_configuration_allows_reading_but_not_sending(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"))
    tab.open_port("loc:1-1")
    tab.settings.locked = True
    tab.apply_lock()
    c = tab.consoles["loc:1-1"]
    assert not tab.btn_send.isEnabled() and not tab.cmd.isEnabled() and not c.pane.btn_reset.isEnabled()
    tab.cmd.setText("reboot")
    assert tab.send_command() == [] and boards.ports["COM7"].written == b""
    c.reset()  # even called directly: refused while locked
    assert "Reset board" not in _text(c)
    boards.ports["COM7"].feed(b"still readable\r\n")
    qtbot.waitUntil(lambda: "still readable" in _text(c))
    tab.settings.locked = False
    tab.apply_lock()
    assert tab.btn_send.isEnabled() and c.pane.btn_reset.isEnabled()


def test_open_failure_is_reported_and_port_released(qtbot):
    tab, boards, arbiter = _tab(qtbot, _p("COM7", "1-1"))
    boards.fail.add("COM7")
    tab.rows["loc:1-1"][1].check.setChecked(True)
    assert tab.consoles == {} and "không mở được" in tab.messages[-1]
    assert not tab.rows["loc:1-1"][1].check.isChecked()
    assert arbiter.owner("loc:1-1") is None
    assert list(tab.settings.log_folder().glob("*.txt")) == [] or all(
        f.stat().st_size == 0 for f in tab.settings.log_folder().glob("*.txt")
    )


def test_unplugged_open_port_stays_listed_and_reconnects(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"))
    tab.open_port("loc:1-1")
    c = tab.consoles["loc:1-1"]
    c.session._reconnect_s = 0.02
    boards.ports["COM7"].fail_reads = True
    tab.apply_ports([])  # the board is gone
    assert "loc:1-1" in tab.rows and "mất kết nối" in tab.rows["loc:1-1"][1].info.text()
    qtbot.waitUntil(lambda: c.state == "lost")
    assert "Mất kết nối" in _text(c) and not c.can_send
    boards.ports.clear()  # a fresh port object after replugging, on a new COM number
    tab.apply_ports([_p("COM12", "1-1")])
    qtbot.waitUntil(lambda: c.state == "open", timeout=5000)
    assert c.session.port == "COM12" and "COM12" in tab.rows["loc:1-1"][1].check.text()
    tab.close_port("loc:1-1")
    tab.apply_ports([])
    assert tab.rows == {}  # closed and unplugged: the row goes away


def test_closing_a_port_frees_it_for_flashing(qtbot):
    tab, boards, arbiter = _tab(qtbot, _p("COM7", "1-1"))
    tab.rows["loc:1-1"][1].check.setChecked(True)
    tab.rows["loc:1-1"][1].check.setChecked(False)
    assert boards.ports["COM7"].closed and arbiter.owner("loc:1-1") is None
    assert arbiter.acquire_flash("loc:1-1") is None


def test_console_box_is_dark_with_readable_error_colors(qtbot):
    from atc_flash_tool.gui.console_tab import line_color

    tab, _, _ = _tab(qtbot, _p("COM7", "1-1"))
    tab.open_port("loc:1-1")
    css = tab.consoles["loc:1-1"].pane.view.styleSheet()
    assert "background-color: #0c0c0c" in css and "color: #d4d4d4" in css
    assert line_color("E (1) wifi: failed") == "#ff6b6b" and line_color("W (2) low heap") == "#e5c07b"
    assert line_color("all fine") is None


def test_settings_dialog_edits_console_options(qtbot):
    from atc_flash_tool.gui.app import SettingsDialog

    s = Settings()
    dlg = SettingsDialog(s)
    qtbot.addWidget(dlg)
    assert dlg.console_baud.currentData() == 115200 and dlg.console_lines.value() == 5000
    assert not dlg.console_invert.isChecked()
    dlg.console_baud.setCurrentIndex(dlg.console_baud.findData(921600))
    dlg.console_lines.setValue(20000)
    dlg.console_invert.setChecked(True)
    dlg.accept()
    assert (s.console_baud, s.console_max_lines, s.console_reset_invert) == (921600, 20000, True)
    # the new values are what the Console tab uses
    tab, boards, _ = _tab(qtbot, _p("COM7", "1-1"), settings=s)
    tab.open_port("loc:1-1")
    c = tab.consoles["loc:1-1"]
    assert c.session.baud == 921600 and c.pane.lines.maxlen == 20000
    c.reset()
    assert boards.ports["COM7"].dtr is True  # inverted: idle level is high


def test_esp_idf_colour_codes_are_shown_as_colour_and_kept_out_of_the_log(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM5", "1-1"))
    tab.open_port("loc:1-1")
    c = tab.consoles["loc:1-1"]
    boards.ports["COM5"].feed(b"\x1b[0;32mI (12) app: started\x1b[0m\r\n\x1b[0;31mE (13) app: boom\x1b[0m\r\n")
    qtbot.waitUntil(lambda: "app: boom" in _text(c))
    text = _text(c)
    assert "\x1b" not in text and "[0;3" not in text
    assert "I (12) app: started" in text
    html = c.pane.view.document().toHtml()
    assert "#6fd36f" in html and "#ff6b6b" in html  # green info, red error
    qtbot.waitUntil(lambda: "app: boom" in c.log.path.read_text(encoding="utf-8"))
    assert "\x1b" not in c.log.path.read_text(encoding="utf-8")
    c.pane.filter.setText("boom")  # the filter searches what is shown, not the escape codes
    assert "started" not in c.pane.text() and "boom" in c.pane.text()


def test_mac_line_with_colour_codes_is_still_found(qtbot):
    tab, boards, _ = _tab(qtbot, _p("COM5", "1-1"))
    tab.open_port("loc:1-1")
    c = tab.consoles["loc:1-1"]
    boards.ports["COM5"].feed(b"\x1b[0;32mI (1) wifi: MAC: aa:bb:cc:dd:ee:09\x1b[0m\r\n")
    qtbot.waitUntil(lambda: "-AABBCCDDEE09-" in c.log.path.name)
