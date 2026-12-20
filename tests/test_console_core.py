"""Console core: serial session, log file names, MAC detection. A fake serial port stands in for hardware."""

from __future__ import annotations

import os
import sys
import threading
import time

import pytest

from atc_flash_tool.core.console_log import UNKNOWN_MAC, ConsoleLogFile, clean, log_name
from atc_flash_tool.core.mac_resolver import (
    MacResolver,
    mac_from_log_line,
    mac_from_native_usb,
    normalize_mac,
)
from atc_flash_tool.core.serial_session import LineSplitter, SerialSession


class FakeSerial:
    def __init__(self, port="COM9", baud=115200):
        self.port = port
        self.baudrate = baud
        self.dtr = False
        self.rts = False
        self.written = b""
        self.closed = False
        self.levels: list[tuple[bool, bool]] = []
        self._rx = bytearray()
        self._lock = threading.Lock()
        self.fail_reads = False

    def feed(self, data: bytes) -> None:
        with self._lock:
            self._rx += data

    @property
    def in_waiting(self) -> int:
        return len(self._rx)

    def read(self, size=1) -> bytes:
        if self.fail_reads:
            raise OSError("device disconnected")
        with self._lock:
            out, self._rx = bytes(self._rx[:size]), self._rx[size:]
        if not out:
            time.sleep(0.01)
        return out

    def write(self, data: bytes) -> int:
        self.written += data
        return len(data)

    def close(self) -> None:
        self.closed = True


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class Collector:
    def __init__(self):
        self.lines: list[str] = []
        self.states: list[str] = []

    def on_line(self, ts, text):
        self.lines.append(text)

    def on_state(self, state, detail):
        self.states.append(state)


# ------------------------------------------------------------ LineSplitter


def test_splitter_joins_chunks_and_strips_cr():
    s = LineSplitter()
    assert s.feed(b"hel") == []
    assert s.feed(b"lo\r\nwor") == ["hello"]
    assert s.feed(b"ld\n\n") == ["world", ""]
    assert s.flush() is None


def test_splitter_flushes_partial_and_replaces_bad_bytes():
    s = LineSplitter()
    assert s.feed(b"prompt> \xff") == []
    assert s.flush() == "prompt> \ufffd"
    assert s.flush() is None


# ------------------------------------------------------------ SerialSession


def make_session(fake, col, **kw):
    kw.setdefault("reconnect_s", 0.02)
    return SerialSession(fake.port, 115200, col.on_line, col.on_state, opener=lambda p, b: fake, **kw)


def test_session_reads_lines_and_partial_prompt():
    fake, col = FakeSerial(), Collector()
    s = make_session(fake, col)
    s.start()
    try:
        fake.feed(b"boot 1\r\nboot 2\r\nready> ")
        assert wait_for(lambda: col.lines == ["boot 1", "boot 2", "ready> "])
    finally:
        assert s.close()
    assert col.states[0] == "open" and col.states[-1] == "closed"
    assert fake.closed


def test_session_write_and_baud():
    fake, col = FakeSerial(), Collector()
    s = make_session(fake, col)
    s.start()
    try:
        assert s.write(b"status\n")
        s.set_baud(9600)
    finally:
        s.close()
    assert fake.written == b"status\n"
    assert fake.baudrate == 9600
    assert not s.write(b"x")  # closed


def test_reset_ends_with_en_released_and_dtr_low():
    fake, col = FakeSerial(), Collector()
    s = make_session(fake, col)
    s.start()
    try:
        assert s.reset_board()
        assert fake.rts is False and fake.dtr is False
        assert s.reset_board(invert=True)  # inverted wiring: idle level is high
        assert fake.rts is True and fake.dtr is True
    finally:
        s.close()
    assert not s.reset_board()  # closed


def test_reset_levels_order(monkeypatch):
    """RTS goes active, then idle; DTR is set to its idle level first."""
    log = []

    class Rec(FakeSerial):
        def __setattr__(self, name, value):
            if name in ("dtr", "rts"):
                log.append((name, value))
            super().__setattr__(name, value)

    monkeypatch.setattr("atc_flash_tool.core.serial_session.RESET_PULSE_S", 0)
    fake, col = Rec(), Collector()
    log.clear()
    s = make_session(fake, col)
    s.start()
    try:
        log.clear()
        s.reset_board()
    finally:
        s.close()
    assert log == [("dtr", False), ("rts", True), ("rts", False)]


def test_session_reconnects_after_port_loss():
    first, second = FakeSerial(), FakeSerial()
    ports = [first, second]
    col = Collector()
    s = SerialSession(
        "COM9", 115200, col.on_line, col.on_state, opener=lambda p, b: ports.pop(0), reconnect_s=0.02
    )
    s.start()
    try:
        first.feed(b"before\n")
        assert wait_for(lambda: "before" in col.lines)
        first.fail_reads = True
        assert wait_for(lambda: "lost" in col.states)
        assert first.closed
        assert wait_for(lambda: col.states.count("open") == 2)
        second.feed(b"after\n")
        assert wait_for(lambda: "after" in col.lines)
    finally:
        s.close()


def test_session_follows_new_port_name():
    first, second = FakeSerial("COM9"), FakeSerial("COM12")
    opened = []

    def opener(port, baud):
        opened.append(port)
        return first if len(opened) == 1 else second

    current = {"name": None}
    col = Collector()
    s = SerialSession(
        "COM9", 115200, col.on_line, col.on_state, opener=opener, resolve_port=lambda: current["name"], reconnect_s=0.02
    )
    s.start()
    try:
        first.fail_reads = True
        assert wait_for(lambda: "lost" in col.states)
        time.sleep(0.1)
        assert opened == ["COM9"]  # not plugged in: no attempt yet
        current["name"] = "COM12"
        assert wait_for(lambda: opened == ["COM9", "COM12"])
        assert wait_for(lambda: s.port == "COM12" and s.state == "open")
    finally:
        s.close()


def test_start_failure_raises():
    def opener(port, baud):
        raise OSError("port busy")

    s = SerialSession("COM9", opener=opener)
    with pytest.raises(OSError):
        s.start()
    assert s.state == "closed"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pty")
def test_real_pyserial_over_pty():
    import pty

    master, slave = pty.openpty()
    col = Collector()
    s = SerialSession(os.ttyname(slave), 115200, col.on_line, col.on_state)
    s.start()
    try:
        os.write(master, b"hello from board\r\n")
        assert wait_for(lambda: "hello from board" in col.lines)
        assert s.write(b"ping\n")
        assert wait_for(lambda: os.read(master, 100).endswith(b"ping\n"))
    finally:
        s.close()
        os.close(master)
        os.close(slave)


# ------------------------------------------------------------ console_log


def test_log_name_pattern():
    assert log_name("COM30", "AABBCCDDEEFF", "20261220-042033") == "COM30-logs-AABBCCDDEEFF-20261220-042033.txt"
    assert log_name("COM30", None, "20261220-042033") == f"COM30-logs-{UNKNOWN_MAC}-20261220-042033.txt"
    assert log_name("/dev/ttyUSB0", "AA", "s") == "dev_ttyUSB0-logs-AA-s.txt"
    assert clean("a b:c") == "a_b_c"


def test_log_file_writes_and_renames_with_mac(tmp_path):
    f = ConsoleLogFile(tmp_path / "logs", "COM4", stamp="20261220-042033")
    assert f.path.name == "COM4-logs-UNKNOWN-20261220-042033.txt"
    f.write_line(1_700_000_000.123, "one")
    assert f.set_mac("AABBCCDDEE02")
    assert f.path.name == "COM4-logs-AABBCCDDEE02-20261220-042033.txt"
    f.write_line(1_700_000_001.5, "two")
    f.close()
    names = [p.name for p in (tmp_path / "logs").iterdir()]
    assert names == ["COM4-logs-AABBCCDDEE02-20261220-042033.txt"]
    text = f.path.read_text(encoding="utf-8").splitlines()
    assert [x.split("] ", 1)[1] for x in text] == ["one", "two"]
    assert text[0].startswith("[") and ".123]" in text[0]


def test_log_file_known_mac_not_renamed_again(tmp_path):
    f = ConsoleLogFile(tmp_path, "COM4", mac="AABBCCDDEE02", stamp="s")
    assert not f.set_mac("112233445566")
    f.close()


def test_log_file_name_clash_gets_suffix(tmp_path):
    a = ConsoleLogFile(tmp_path, "COM4", mac="AA", stamp="s")
    b = ConsoleLogFile(tmp_path, "COM4", mac="AA", stamp="s")
    assert a.path != b.path and b.path.name == "COM4-logs-AA-s-2.txt"
    a.close()
    b.close()


def test_rename_onto_existing_file_gets_suffix(tmp_path):
    taken = ConsoleLogFile(tmp_path, "COM4", mac="AA", stamp="s")
    f = ConsoleLogFile(tmp_path, "COM4", stamp="s")
    assert f.set_mac("AA")
    assert f.path.name == "COM4-logs-AA-s-2.txt"
    taken.close()
    f.close()


# ------------------------------------------------------------ mac_resolver


def test_normalize_mac():
    assert normalize_mac("aa:bb:cc:dd:ee:01") == "AABBCCDDEE01"
    assert normalize_mac("AA-BB-CC-DD-EE-01") == "AABBCCDDEE01"
    assert normalize_mac("aabbccddee01") == "AABBCCDDEE01"
    assert normalize_mac("0001") is None
    assert normalize_mac("000000000000") is None
    assert normalize_mac(None) is None


@pytest.mark.parametrize(
    ("line", "mac"),
    [
        ("MAC: aa:bb:cc:dd:ee:01", "AABBCCDDEE01"),
        ("[ATC] Device MAC address = AA-BB-CC-DD-EE-02", "AABBCCDDEE02"),
        ("mac aabbccddee03", "AABBCCDDEE03"),
        ("WiFi MAC=aa:bb:cc:dd:ee:04, ip=1.2.3.4", "AABBCCDDEE04"),
        ("nothing here", None),
        ("MACHINE aa:bb:cc:dd:ee:01", None),
        ("MAC: aa:bb:cc:dd:ee:01:02", None),
    ],
)
def test_mac_from_log_line(line, mac):
    assert mac_from_log_line(line) == mac


def test_mac_from_native_usb_only_for_espressif():
    assert mac_from_native_usb(0x303A, "aa:bb:cc:dd:ee:05") == "AABBCCDDEE05"
    assert mac_from_native_usb(0x303A, "0001") is None
    assert mac_from_native_usb(0x1A86, "AABBCCDDEE05") is None  # a CH343 serial number is not a MAC


def test_resolver_order_cache_then_usb_then_log():
    r = MacResolver({"loc:1-2": "aa:bb:cc:dd:ee:10"}, "loc:1-2", 0x303A, "AABBCCDDEE11")
    assert (r.mac, r.source) == ("AABBCCDDEE10", "cache")
    assert r.feed("MAC: 11:22:33:44:55:66") is None  # already known

    r = MacResolver({}, "loc:1-3", 0x303A, "AABBCCDDEE11")
    assert (r.mac, r.source) == ("AABBCCDDEE11", "usb")

    r = MacResolver({}, "loc:1-4", 0x1A86, "0001")
    assert r.mac is None
    assert r.feed("boot ok") is None
    assert r.feed("MAC: 11:22:33:44:55:66") == "112233445566"
    assert r.source == "log"
    assert r.feed("MAC: 66:55:44:33:22:11") is None  # only the first one counts
