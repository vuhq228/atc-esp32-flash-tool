import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("pytestqt")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from atc_flash_tool.core.worker import Job, Mode
from atc_flash_tool.gui import flash_tab as flash_tab_mod
from atc_flash_tool.gui import runner
from atc_flash_tool.gui.app import MainWindow
from atc_flash_tool.gui.ports import PortInfo
from atc_flash_tool.gui.settings import Settings
from atc_flash_tool.gui.station import Status

FAKE_WORKER = str(Path(__file__).parent / "fake_worker.py")
FAKE_MK = [sys.executable, str(Path(__file__).parent / "fake_mklittlefs.py")]


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("ATC_FLASH_TOOL_HOME", str(tmp_path / "home"))


def _worker(qtbot, scenario, timeout_s=30):
    w = runner.WorkerProcess(Job("COM5", Mode.FLASH), timeout_s, command=[sys.executable, FAKE_WORKER, scenario])
    events = []
    w.event.connect(events.append)
    with qtbot.waitSignal(w.done, timeout=20000) as sig:
        w.start()
    return sig.args[0], events


def test_worker_process_reads_json_events(qtbot):
    result, events = _worker(qtbot, "ok")
    assert result["ok"] and result["seconds"] == 1.5
    kinds = [e["event"] for e in events]
    assert kinds[:3] == ["stage", "chip", "stage"] and "result" not in kinds
    assert {"event": "log", "text": "not json: esptool said something"} in events


def test_worker_process_crash_without_result(qtbot):
    result, _events = _worker(qtbot, "crash")
    assert not result["ok"] and "Traceback: boom" in result["error"]
    assert result["port"] == "COM5"


def test_worker_process_timeout(qtbot):
    result, _ = _worker(qtbot, "hang", timeout_s=1)
    assert not result["ok"] and "quá 1 giây" in result["error"] and result["hint"]


def test_worker_command_runs_package_module():
    cmd = runner.worker_command(Job("COM7", Mode.UPDATE, package=Path("pkg"), bauds=(921600, 115200)))
    assert cmd[1:4] == ["-m", "atc_flash_tool", "worker"]
    assert cmd[4:] == ["--port", "COM7", "--mode", "update", "--package", "pkg", "--baud", "921600", "--baud", "115200"]


class Ports:
    def __init__(self, *ports):
        self.ports = list(ports)

    def __call__(self):
        return list(self.ports)


def _p(dev, loc, vid=0x10C4, pid=0xEA60):
    return PortInfo(dev, vid, pid, None, loc, "CP2102 USB to UART")


def _window(qtbot, ports, settings=None):
    win = MainWindow(settings or Settings(), port_lister=ports)
    qtbot.addWidget(win, before_close_func=lambda w: (w.package_tab.wait_idle(), w.flash_tab.stop_scanning()))
    win.flash_tab.stop_scanning()  # tests call scan() themselves
    return win


def test_ports_become_stations_by_usb_position(qtbot, monkeypatch):
    ports = Ports(_p("COM7", "1-1"), _p("COM44", "1-2"), _p("COM3", "1-3", vid=0x8087, pid=0x0001))
    win = _window(qtbot, ports)
    tab = win.flash_tab
    assert [(s.number, s.port.device) for s in tab.model.stations] == [(1, "COM7"), (2, "COM44")]
    assert not any(s.checked for s in tab.model.stations)  # never ticked on their own
    # native USB chip: same hub socket, new COM number -> same station
    ports.ports[1] = _p("COM45", "1-2", 0x303A, 0x1001)
    tab.scan()
    assert [(s.number, s.port.device) for s in tab.model.stations] == [(1, "COM7"), (2, "COM45")]
    # unplugged idle board: row greyed, then gone after REPLUG_S; new socket: next number
    ports.ports = [_p("COM7", "1-1"), _p("COM9", "1-4")]
    tab.scan()
    assert not tab.model.stations[1].connected
    monkeypatch.setattr(flash_tab_mod.time, "monotonic", lambda: 1e9)
    tab.scan()
    assert [(s.number, s.port.device) for s in tab.model.stations] == [(1, "COM7"), (3, "COM9")]
    assert win.settings.stations == {"loc:1-1": 1, "loc:1-2": 2, "loc:1-4": 3}
    assert "2 cổng" in win.status.text()


def _use_fake_worker(monkeypatch, scenario_for):
    def fake_command(job):
        return [sys.executable, FAKE_WORKER, scenario_for(job.port), job.port]

    monkeypatch.setattr(runner, "worker_command", fake_command)


def test_run_checked_stations_in_parallel_with_limit(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "fail" if port == "COM8" else "ok")
    ports = Ports(_p("COM7", "1-1"), _p("COM8", "1-2"), _p("COM9", "1-3"))
    settings = Settings(max_parallel=2)
    win = _window(qtbot, ports, settings)
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    tab._check_all(True)
    tab.start_checked()
    states = [s.state.status for s in tab.model.stations]
    assert states.count(Status.RUNNING) == 2 and states.count(Status.QUEUED) == 1
    qtbot.waitUntil(lambda: not tab.busy, timeout=30000)
    s7, s8, s9 = tab.model.stations
    assert s7.state.status is Status.OK and s9.state.status is Status.OK
    assert s7.state.mac == "C4:9E:7E:38:52:C0" and s7.state.flash_text == "16MB + PSRAM"
    assert s8.state.status is Status.ERROR and s8.state.hint == "giữ nút BOOT"
    assert (tab.session_ok, tab.session_err) == (2, 1)
    assert "2 OK, 1 lỗi" in win.status.text()


def test_unplugged_board_keeps_its_result_row(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    ports = Ports(_p("COM7", "1-1"))
    win = _window(qtbot, ports)
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    tab._check_all(True)
    tab.start_checked()
    qtbot.waitUntil(lambda: not tab.busy, timeout=30000)
    ports.ports = []
    tab.scan()
    (s,) = tab.model.stations
    assert not s.connected and not s.checked and s.state.status is Status.OK
    tab.remove_unplugged()
    assert tab.model.stations == []


def test_stop_cancels_running_job(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "hang")
    win = _window(qtbot, Ports(_p("COM7", "1-1")))
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    tab._check_all(True)
    tab.start_checked()
    (s,) = tab.model.stations
    qtbot.waitUntil(lambda: s.state.stage == "erase", timeout=20000)
    tab.stop_all()
    qtbot.waitUntil(lambda: not tab.busy, timeout=20000)
    assert s.state.status is Status.CANCELLED
    (row,) = tab.session_rows()
    assert row["ket_qua"] == "ĐÃ DỪNG" and row["mac"] == "C4:9E:7E:38:52:C0"  # board touched: not “done”


def test_flash_needs_package_and_confirmation(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    win = _window(qtbot, Ports(_p("COM7", "1-1")))
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.FLASH)).setChecked(True)
    tab._check_all(True)
    tab.start_checked()
    assert warned and "cần gói firmware" in warned[0]
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.ERASE)).setChecked(True)
    tab.start_checked()  # operator answers No
    assert tab.model.stations[0].state.status is Status.IDLE


def test_package_tab_creates_package_and_hands_it_to_flash_tab(qtbot, tmp_path):
    from .conftest import make_build

    make_build(
        tmp_path / "src",
        board="esp32s3",
        chip="esp32s3",
        flash_size="16MB",
        table="partitions_default_8MB.bin",
        build_options=False,
        data_dir=True,
    )
    sketch = tmp_path / "src" / "ATC_HASS_FW"
    win = _window(qtbot, Ports())
    tab = win.package_tab
    tab.mklittlefs = FAKE_MK
    tab.load_sketch(sketch)
    assert tab.table.rowCount() == 1 and tab.table.item(0, 2).text() == "ESP32-S3"
    tab.version_edit.setText("2.1.4")
    tab.psram_combo.setCurrentIndex(2)  # required
    tab.out_edit.setText(str(tmp_path / "out"))
    with qtbot.waitSignal(tab.package_created, timeout=30000) as sig:
        tab.create_package()
    root = sig.args[0]
    tab.wait_idle()
    assert (root / "manifest.json").is_file()
    tab.btn_use.click()
    assert win.flash_tab.manifest is not None and win.flash_tab.manifest["version"] == "2.1.4"
    assert "cần PSRAM" in win.flash_tab.pkg_info.text()
    assert win.tabs.currentWidget() is win.flash_tab
    assert win.settings.package_presets[str(sketch)]["psram"] == "required"


def test_package_tab_reports_errors(qtbot, tmp_path):
    from .conftest import make_build

    make_build(
        tmp_path / "src",
        board="esp32s3",
        chip="esp32s3",
        flash_size="16MB",
        table="partitions_default_8MB.bin",
        build_options=False,
    )
    win = _window(qtbot, Ports())
    tab = win.package_tab
    tab.load_sketch(tmp_path / "src" / "ATC_HASS_FW")
    tab.version_edit.setText("1.0")
    tab.out_edit.setText(str(tmp_path / "out"))
    tab.create_package()  # PSRAM left on "Theo build" but the build does not say
    qtbot.waitUntil(lambda: tab.btn_create.isEnabled(), timeout=30000)
    tab.wait_idle()
    assert "Không tạo được gói" in tab.result_label.text() and "PSRAM" in tab.result_label.text()
    assert not tab.btn_use.isEnabled()


def test_update_asks_confirmation_listing_ports(qtbot, monkeypatch, tmp_path):
    from atc_flash_tool.core.build import analyze_build
    from atc_flash_tool.core.package import PackageOptions, build_package

    from .conftest import make_build

    d = make_build(tmp_path / "src", build_options=False)
    pkg = build_package([analyze_build(d)], tmp_path / "pkg", PackageOptions(version="1.0", psram="none"))
    _use_fake_worker(monkeypatch, lambda port: "ok")
    asked = []

    def answer(*a, **k):
        asked.append(a[2])
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", answer)
    win = _window(qtbot, Ports(_p("COM7", "1-1"), _p("COM30", "1-7", 0x1A86, 0x55D3)))
    tab = win.flash_tab
    assert tab.set_package(pkg.root)
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.UPDATE)).setChecked(True)
    tab.model.stations[0].checked = True
    tab.start_checked()
    assert len(asked) == 1 and "Trạm 1: COM7 (CP210x)" in asked[0] and "COM30" not in asked[0]
    assert "ATC_HASS_FW 1.0" in asked[0]
    assert tab.model.stations[0].state.status is Status.IDLE


def test_background_scanner_reports_ports(qtbot):
    from atc_flash_tool.gui.flash_tab import PortScanner

    scanner = PortScanner(Ports(_p("COM7", "1-1")), interval_ms=100)
    with qtbot.waitSignal(scanner.ports_found, timeout=5000) as sig:
        scanner.start()
    scanner.requestInterruption()
    assert scanner.wait(2000)
    assert [p.device for p in sig.args[0]] == ["COM7"]


def _mode(tab, mode):
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(mode)).setChecked(True)


def test_twenty_boards_several_rounds_write_csv(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "fail" if port == "COM13" else "ok")
    ports = Ports(*[_p(f"COM{10 + i}", f"1-{i}") for i in range(20)])
    win = _window(qtbot, ports, Settings(max_parallel=20))
    tab = win.flash_tab
    _mode(tab, Mode.INFO)
    for _ in range(3):
        tab._check_all(True)
        tab.start_checked()
        qtbot.waitUntil(lambda: not tab.busy, timeout=60000)
    rows = tab.session_rows()
    assert len(rows) == 60
    assert sum(r["ket_qua"] == "OK" for r in rows) == 57 and sum(r["ket_qua"] == "LỖI" for r in rows) == 3
    assert {r["tram"] for r in rows} == {str(n) for n in range(1, 21)}
    assert tab.result_log.path.is_file() and "57 OK, 3 lỗi" in win.status.text()


def test_csv_locked_rows_are_written_later(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    win = _window(qtbot, Ports(_p("COM7", "1-1")))
    tab = win.flash_tab
    _mode(tab, Mode.INFO)
    real = tab.result_log.append
    calls = {"n": 0}

    def flaky(row):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(13, "Permission denied")
        return real(row)

    monkeypatch.setattr(tab.result_log, "append", flaky)
    for expected in (0, 2):
        tab._check_all(True)
        tab.start_checked()
        qtbot.waitUntil(lambda: not tab.busy, timeout=20000)
        assert len(tab.result_log.rows()) == expected
    assert len(tab.session_rows()) == 2


def test_skip_done_passes_macs_to_worker(tmp_path):
    cmd = runner.worker_command(Job("COM7", Mode.UPDATE, package=Path("p"), skip_macs=frozenset({"AA:BB"})))
    i = cmd.index("--skip-macs")
    assert Path(cmd[i + 1]).read_text(encoding="utf-8") == "AA:BB"


def test_auto_run_on_plug(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    clock = {"t": 1000.0}
    monkeypatch.setattr(flash_tab_mod.time, "monotonic", lambda: clock["t"])
    ports = Ports(_p("COM7", "1-1"))
    win = _window(qtbot, ports)
    tab = win.flash_tab
    _mode(tab, Mode.INFO)
    tab.chk_auto.setChecked(True)
    assert tab.auto_run and not tab.mode_group.button(0).isEnabled()
    assert tab.model.stations[0].state.status is Status.IDLE  # boards already there are not run
    ports.ports.append(_p("COM8", "1-2"))
    tab.scan()
    s8 = tab.model.stations[1]
    assert s8.state.status in (Status.QUEUED, Status.RUNNING)
    qtbot.waitUntil(lambda: not tab.busy, timeout=20000)
    assert s8.state.status is Status.OK
    # blink shorter than REPLUG_S (chip resetting): not a new board
    ports.ports.pop()
    tab.scan()
    clock["t"] += 0.5
    ports.ports.append(_p("COM8", "1-2"))
    tab.scan()
    assert not tab.busy
    # real replug: runs again
    ports.ports.pop()
    tab.scan()
    clock["t"] += 3
    ports.ports.append(_p("COM8", "1-2"))
    tab.scan()
    assert tab.busy
    qtbot.waitUntil(lambda: not tab.busy, timeout=20000)
    assert tab.session_ok == 2
    tab.chk_auto.setChecked(False)
    assert not tab.auto_run and tab.mode_group.button(0).isEnabled()


def test_auto_run_needs_package_for_flash(qtbot, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    win = _window(qtbot, Ports())
    tab = win.flash_tab
    _mode(tab, Mode.FLASH)
    tab.chk_auto.setChecked(True)
    assert warned and not tab.auto_run and not tab.chk_auto.isChecked()


def test_lock_configuration_with_password(qtbot, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    answers = iter([("1234", True), ("1234", True), ("sai", True), ("1234", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(answers))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    win = _window(qtbot, Ports())
    win.toggle_lock()  # sets the password, locks
    assert win.settings.locked and win.settings.lock_hash and "1234" not in win.settings.lock_hash
    assert not win.package_tab.isEnabled() and not win.act_settings.isEnabled()
    assert not win.tabs.isTabEnabled(win.tabs.indexOf(win.com_tab))
    assert not win.flash_tab.btn_pkg.isEnabled() and not win.flash_tab.mode_group.button(0).isEnabled()
    assert win.flash_tab.btn_start.isEnabled()
    win.toggle_lock()  # wrong password
    assert win.settings.locked
    win.toggle_lock()
    assert not win.settings.locked and win.package_tab.isEnabled() and win.flash_tab.btn_pkg.isEnabled()


def test_auto_run_ignores_blink_of_idle_board_and_show_all_is_locked(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    clock = {"t": 1000.0}
    monkeypatch.setattr(flash_tab_mod.time, "monotonic", lambda: clock["t"])
    ports = Ports(_p("COM7", "1-1"))
    win = _window(qtbot, ports)
    tab = win.flash_tab
    _mode(tab, Mode.INFO)
    tab.chk_auto.setChecked(True)
    assert not tab.chk_all_ports.isEnabled()
    ports.ports = []
    tab.scan()
    clock["t"] += 0.3
    ports.ports = [_p("COM7", "1-1")]
    tab.scan()
    assert not tab.busy and tab.model.stations[0].state.status is Status.IDLE


def test_unsaved_rows_saved_beside_csv_on_exit(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    win = _window(qtbot, Ports(_p("COM7", "1-1")))
    tab = win.flash_tab
    _mode(tab, Mode.INFO)

    def locked(row):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tab.result_log, "append", locked)
    tab._check_all(True)
    tab.start_checked()
    qtbot.waitUntil(lambda: not tab.busy, timeout=20000)
    assert not tab.flush_rows() and tab._retry_timer.isActive() and "Không ghi được" in win.status.text()
    saved = tab.save_unsaved_elsewhere()
    from atc_flash_tool.gui.results import read_rows

    assert saved and len(read_rows(saved)) == 1 and tab.flush_rows()
    assert len(tab.session_rows()) == 1


class FakeComBackend:
    def __init__(self):
        from atc_flash_tool.core.comports import parse_device

        def raw(iid, present, port):
            return {
                "InstanceId": iid,
                "FriendlyName": f"CH343 ({port})",
                "Present": present,
                "HardwareIds": ["USB\\VID_1A86&PID_55D3&REV_0445"],
                "PortName": port,
            }

        self.devices = [
            parse_device(raw("USB\\VID_1A86&PID_55D3\\A1", True, "COM44")),
            parse_device(raw("USB\\VID_1A86&PID_55D3\\A2", False, "COM12")),
            parse_device(
                {"InstanceId": "BTHENUM\\X\\1", "FriendlyName": "BT (COM20)", "Present": False, "PortName": "COM20"}
            ),
        ]
        self.pins = set()
        self.calls = []
        self.printer_stale = ["COM12:", "COM20:"]

    def printer_ports(self):
        return ["COM1:", "COM12:", "COM20:", "FILE:"], list(self.printer_stale)

    def backup_printer_ports(self, path):
        path.write_text("reg", encoding="utf-8")
        return True

    def load(self):
        return list(self.devices), {12, 20, 44}, set(self.pins)

    def backup_comdb(self, path):
        path.write_text("reg", encoding="utf-8")
        return True

    def run_elevated(self, args):
        self.calls.append(args)
        out = Path(args[args.index("--result") + 1])
        if args[0] == "printer-ports-clean":
            self.printer_stale = []
            out.write_text(
                json.dumps(
                    [
                        {"entry": "COM12:", "ok": True},
                        {"entry": "COM20:", "ok": True},
                        {"action": "restart-spooler", "ok": True},
                    ]
                ),
                encoding="utf-8",
            )
        elif args[0] == "com-clean":
            ids = Path(args[args.index("--ids-file") + 1]).read_text(encoding="utf-8").splitlines()
            self.devices = [d for d in self.devices if d.instance_id not in ids]
            out.write_text(json.dumps([{"instance_id": i, "ok": True, "port": "COM12"} for i in ids]), encoding="utf-8")
        else:
            adds = [args[i + 1] for i, a in enumerate(args) if a == "--add"]
            self.pins |= set(adds)
            out.write_text(json.dumps([{"usb_id": a, "action": "pin", "ok": True} for a in adds]), encoding="utf-8")
        return 0


def test_com_dialog_clean_and_pin(qtbot, monkeypatch, tmp_path):
    from atc_flash_tool.gui.com_tab import ComPortsTab

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    backend = FakeComBackend()
    settings = Settings(log_dir=str(tmp_path / "logs"))
    reason = {"v": None}
    dlg = ComPortsTab(settings, lambda: reason["v"], backend=backend)
    qtbot.addWidget(dlg)
    dlg.ensure_loaded()
    qtbot.waitUntil(lambda: dlg.hidden_table.rowCount() == 2, timeout=5000)
    assert "3 cổng: 1 đang cắm, 2 ẩn" in dlg.summary.text()
    assert [d.port for d in dlg.ticked_hidden()] == ["COM12"]  # Bluetooth listed but not ticked

    reason["v"] = "Đang nạp board"
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    dlg.clean()
    assert warned == ["Đang nạp board"] and backend.calls == []
    reason["v"] = None

    dlg.clean()
    qtbot.waitUntil(lambda: dlg.hidden_table.rowCount() == 1 and dlg.btn_clean.isEnabled(), timeout=5000)
    dlg.wait_idle()
    assert backend.calls[0][0] == "com-clean" and "Đã gỡ 1 cổng" in dlg.log.toPlainText()
    assert list((tmp_path / "logs" / "com").glob("*_truoc-khi-don.csv"))

    assert dlg.pin_table.rowCount() == 3  # CH343 with a port first, then CH9102 and native USB with none
    dlg.pin_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    dlg.pin(True)
    qtbot.waitUntil(lambda: "1A86:55D3" in backend.pins and dlg.btn_pin.isEnabled(), timeout=5000)
    qtbot.waitUntil(lambda: dlg.pin_table.item(0, 3).text() == "Đã cố định", timeout=5000)
    dlg.wait_idle()
    assert settings.pinned_by_tool == ["1A86:55D3"]


def test_com_dialog_cleans_printer_port_list(qtbot, monkeypatch, tmp_path):
    from atc_flash_tool.gui.com_tab import ComPortsTab

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    backend = FakeComBackend()
    dlg = ComPortsTab(Settings(log_dir=str(tmp_path / "logs")), lambda: None, backend=backend)
    qtbot.addWidget(dlg)
    dlg.ensure_loaded()
    qtbot.waitUntil(lambda: dlg.btn_printer.isEnabled(), timeout=5000)
    assert "4 mục" in dlg.printer_label.text() and "2 cổng COM không còn" in dlg.printer_label.text()
    dlg.clean_printer_ports()
    qtbot.waitUntil(lambda: "Đã xóa 2 cổng" in dlg.log.toPlainText() and not dlg.btn_printer.isEnabled(), timeout=5000)
    dlg.wait_idle()
    assert backend.calls[0][0] == "printer-ports-clean" and "khởi động lại dịch vụ in" in dlg.log.toPlainText()
    assert list((tmp_path / "logs" / "com").glob("*_CongMayIn.reg"))


def test_com_tab_loads_only_when_first_opened(qtbot):
    win = _window(qtbot, Ports())
    win.com_tab.backend = FakeComBackend()
    assert not win.com_tab._did_load and win.com_tab.hidden_table.rowCount() == 0
    win.tabs.setCurrentWidget(win.com_tab)
    qtbot.waitUntil(lambda: win.com_tab.hidden_table.rowCount() == 2, timeout=5000)
    win.com_tab.wait_idle()
    win.tabs.setCurrentWidget(win.flash_tab)
    win.tabs.setCurrentWidget(win.com_tab)  # no second load
    assert win.com_tab._did_load


def test_flash_start_refused_while_com_tab_works(qtbot, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    win = _window(qtbot, Ports())
    win.flash_tab.start_blocker = lambda: "Đang dọn cổng COM"
    assert win.flash_tab.start([]) is False and warned == ["Đang dọn cổng COM"]
    assert win.flash_tab.start([], confirm=False) is False and len(warned) == 1  # auto-run stays quiet


def test_menu_bar_follows_lock_and_checkboxes(qtbot, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("1234", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    win = _window(qtbot, Ports())
    win.flash_tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    assert [a.text() for a in win.menuBar().actions()] == ["&File", "&Settings", "&Help"]
    win._sync_menus()
    assert win.act_settings.isEnabled() and win.act_package.isEnabled() and not win.act_auto.isChecked()
    win.act_auto.trigger()  # menu item drives the real check box
    assert win.flash_tab.chk_auto.isChecked()
    win._sync_menus()
    assert win.act_auto.isChecked() and not win.act_all_ports.isEnabled()  # auto-run freezes the port filter
    win.flash_tab.chk_auto.setChecked(False)
    win.toggle_lock()
    win._sync_menus()
    assert win.act_lock.text().startswith("Mở khóa")
    for act in (win.act_settings, win.act_password, win.act_package, win.act_sketch, win.act_renumber, win.act_com):
        assert not act.isEnabled()
    assert win.act_all_ports.isEnabled() is False
    called = []
    monkeypatch.setattr("atc_flash_tool.gui.app.SettingsDialog", lambda *a, **k: called.append(1))
    win.open_settings()  # shortcut path while locked
    assert called == []


def test_com_tab_only_reports_busy_while_writing(qtbot, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    win = _window(qtbot, Ports())
    tab = win.com_tab
    tab.backend = FakeComBackend()
    tab.ensure_loaded()
    assert not tab.busy  # reading the list never blocks auto-run or flashing
    qtbot.waitUntil(lambda: tab.hidden_table.rowCount() == 2, timeout=5000)
    tab.wait_idle()
    seen = []
    orig = tab.backend.run_elevated
    tab.backend.run_elevated = lambda args: (seen.append(tab.busy), orig(args))[1]
    tab.clean()
    qtbot.waitUntil(lambda: bool(seen) and tab.btn_clean.isEnabled(), timeout=5000)
    tab.wait_idle()
    assert seen == [True] and not tab.busy


def test_flash_refused_when_console_keeps_the_port(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    win = _window(qtbot, Ports(_p("COM7", "1-1"), _p("COM8", "1-2")))
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    assert win.arbiter.acquire_console("loc:1-1") is None
    asked = []
    win.arbiter.console_closer = lambda key: asked.append(key) or False  # operator answers “Từ chối”
    tab._check_all(True)
    tab.start_checked()
    qtbot.waitUntil(lambda: not tab.busy, timeout=30000)
    s7, s8 = tab.model.stations
    assert asked == ["loc:1-1"]
    assert s7.state.status is Status.ERROR and "console" in s7.state.message
    assert s8.state.status is Status.OK  # the other board is not held up
    assert win.arbiter.owner("loc:1-1") == "console"  # the console keeps its port
    assert (tab.session_ok, tab.session_err) == (1, 1)
    assert any("console" in v for row in tab._rows for v in row.values())  # the CSV row says why


def test_flash_closes_console_when_operator_agrees_and_frees_port_after(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    win = _window(qtbot, Ports(_p("COM7", "1-1")))
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    win.arbiter.acquire_console("loc:1-1")

    def closer(key):
        win.arbiter.release(key, "console")
        return True

    win.arbiter.console_closer = closer
    tab._check_all(True)
    tab.start_checked()
    assert win.arbiter.owner("loc:1-1") == "flash"
    qtbot.waitUntil(lambda: not tab.busy, timeout=30000)
    assert tab.model.stations[0].state.status is Status.OK
    assert win.arbiter.owner("loc:1-1") is None  # released; the console is not reopened by itself


def test_successful_run_remembers_mac_for_console_log_names(qtbot, monkeypatch):
    _use_fake_worker(monkeypatch, lambda port: "ok")
    win = _window(qtbot, Ports(_p("COM7", "1-1")))
    tab = win.flash_tab
    tab.mode_group.button(flash_tab_mod.MODE_ORDER.index(Mode.INFO)).setChecked(True)
    tab._check_all(True)
    tab.start_checked()
    qtbot.waitUntil(lambda: not tab.busy, timeout=30000)
    assert win.settings.macs == {"loc:1-1": "C49E7E3852C0"}


def test_com_cleanup_refused_while_console_is_open(qtbot):
    win = _window(qtbot, Ports())
    assert win._com_change_refused() is None
    win.arbiter.acquire_console("loc:1-1")
    assert "console" in win._com_change_refused()
