import json
import sys
from pathlib import Path

import pytest

from atc_flash_tool.core.build import analyze_build
from atc_flash_tool.core.device import ChipInfo
from atc_flash_tool.core.package import PackageOptions, build_package
from atc_flash_tool.core.worker import Job, Mode, nonblank_regions, run_job

FAKE_MK = [sys.executable, str(Path(__file__).parent / "fake_mklittlefs.py")]


def chip_info(chip="ESP32-S3", flash=16 << 20, psram="Embedded PSRAM 8MB (AP_3v3)", **kw):
    base = dict(
        chip=chip,
        description=f"{chip} (QFN56) (revision v0.2)",
        features=["Wi-Fi"],
        crystal_mhz=40,
        mac="24:0A:C4:12:34:56",
        flash_vendor=0x20,
        flash_device=0x4018,
        flash_size=flash,
        psram=psram,
        psram_detectable=chip != "ESP32",
        flash_encryption=False,
        secure_boot=False,
    )
    base.update(kw)
    return ChipInfo(**base)


class FakeDevice:
    """In-memory chip. fail_writes: raise on the first N write() calls."""

    def __init__(self, info: ChipInfo, fail_writes=0, fail_connect=None, fail_reads=(), corrupt_write=False):
        self._info = info
        self.flash = bytearray(b"\x00" * (info.flash_size or 4 << 20))  # not erased
        self.fail_writes = fail_writes
        self.fail_connect = fail_connect
        self.fail_reads = list(fail_reads)  # offsets whose next read fails once
        self.corrupt_write = corrupt_write
        self.calls: list[str] = []
        self.bauds: list[int] = []

    def factory(self):
        return self

    def connect(self, port, baud):
        self.calls.append("connect")
        self.bauds.append(baud)
        if self.fail_connect:
            raise RuntimeError(self.fail_connect)

    def info(self):
        return self._info

    def erase_all(self):
        self.calls.append("erase")
        self.flash[:] = b"\xff" * len(self.flash)

    def write(self, regions):
        self.calls.append("write")
        if self.fail_writes:
            self.fail_writes -= 1
            raise RuntimeError("Serial exception: timed out")
        for off, data in regions:
            self.flash[off : off + len(data)] = data
        if self.corrupt_write:
            self.flash[0x20] ^= 0xFF

    def read(self, offset, size):
        if "read" not in self.calls[-1:]:
            self.calls.append("read")
        if offset in self.fail_reads:
            self.fail_reads.remove(offset)
            raise RuntimeError("Packet content transfer stopped")
        return bytes(self.flash[offset : offset + size])

    def md5(self, offset, size):
        import hashlib

        self.calls.append("md5")
        return hashlib.md5(self.flash[offset : offset + size]).hexdigest()

    def reset(self):
        self.calls.append("reset")

    def close(self):
        self.calls.append("close")


@pytest.fixture
def s3_package(tmp_path, build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32s3", flash_size="16MB", build_options=False))
    res = build_package([b], tmp_path / "pkg", PackageOptions(version="1.0", psram="required", mklittlefs=FAKE_MK))
    return res


def run(job, dev):
    events = []
    result = run_job(job, dev.factory, events.append)
    assert events[-1]["event"] == "result"
    json.dumps(events)  # every event must be JSON-serialisable
    return result, events


def test_nonblank_regions():
    img = bytearray(b"\xff" * (1 << 20))
    img[0x1000:0x1010] = b"\x01" * 16
    img[0x3000] = 2  # gap < 64 KB: merged with the first region
    img[0x80000] = 3
    regions = nonblank_regions(bytes(img))
    assert [(o, len(d)) for o, d in regions] == [(0x1000, 0x3000), (0x80000, 0x1000)]
    rebuilt = bytearray(b"\xff" * len(img))
    for o, d in regions:
        rebuilt[o : o + len(d)] = d
    assert rebuilt == img


def test_flash_full_writes_exact_image(s3_package):
    dev = FakeDevice(chip_info())
    result, events = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root), dev)
    assert result.ok, result.error
    assert dev.calls == ["connect", "erase", "write", "md5", "reset", "close"]
    assert bytes(dev.flash) == s3_package.targets[0].full_file.read_bytes()
    assert result.written_bytes < len(dev.flash)  # blank tail skipped
    assert result.chip["mac"] == "24:0A:C4:12:34:56"
    assert result.firmware.endswith("-esp32s3-16MB-full.bin")
    assert [e["stage"] for e in events if e["event"] == "stage"] == [
        "connect",
        "info",
        "erase",
        "write",
        "verify",
        "reset",
    ]


def test_flash_refuses_wrong_chip(s3_package):
    dev = FakeDevice(chip_info(chip="ESP32", psram=None))
    result, _ = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root), dev)
    assert not result.ok
    assert "không có trong gói" in result.error
    assert "erase" not in dev.calls


def test_flash_refuses_small_flash_and_missing_psram(s3_package):
    dev = FakeDevice(chip_info(flash=4 << 20, psram=None))
    result, _ = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root), dev)
    assert not result.ok
    assert "nhỏ hơn" in result.error and "PSRAM" in result.error
    assert "erase" not in dev.calls


def test_flash_refuses_secure_chip(s3_package):
    dev = FakeDevice(chip_info(flash_encryption=True))
    result, _ = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root), dev)
    assert not result.ok and "Flash Encryption" in result.error


def test_esp32_psram_is_warning_only(tmp_path, build_factory):
    b = analyze_build(build_factory(build_options=False))
    pkg = build_package([b], tmp_path / "pkg", PackageOptions(version="1", psram="required", filesystem=False))
    dev = FakeDevice(chip_info(chip="ESP32", flash=4 << 20, psram=None))
    result, events = run(Job(port="COM3", mode=Mode.FLASH, package=pkg.root), dev)
    assert result.ok, result.error
    assert any(e["event"] == "warning" and "PSRAM" in e["text"] for e in events)


def test_retry_at_lower_baud(s3_package):
    dev = FakeDevice(chip_info(), fail_writes=1)
    result, events = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root), dev)
    assert result.ok
    assert dev.bauds == [921600, 460800]
    assert result.baud == 460800
    assert any(e["event"] == "retry" for e in events)


def test_no_retry_when_chip_never_answers(s3_package):
    dev = FakeDevice(chip_info(), fail_connect="Failed to connect to ESP32-S3: No serial data received.")
    result, _ = run(Job(port="COM7", mode=Mode.INFO), dev)
    assert not result.ok
    assert dev.bauds == [921600]
    assert "BOOT" in result.hint


def test_tampered_package_refused(s3_package):
    s3_package.targets[0].full_file.write_bytes(b"x")
    dev = FakeDevice(chip_info())
    result, _ = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root), dev)
    assert not result.ok and "nguyên vẹn" in result.error
    assert dev.calls == []


def test_info_erase_read(tmp_path):
    dev = FakeDevice(chip_info(flash=4 << 20))
    result, events = run(Job(port="COM7", mode=Mode.INFO), dev)
    assert result.ok and dev.calls == ["connect", "reset", "close"]
    assert any(e["event"] == "chip" for e in events)

    result, _ = run(Job(port="COM7", mode=Mode.ERASE), dev)
    assert result.ok and set(dev.flash) == {0xFF}

    dev.flash[0:4] = b"\xe9\x03\x02\x20"
    out = tmp_path / "dumps" / "chip.bin"
    result, _ = run(Job(port="COM7", mode=Mode.READ, output=out), dev)
    assert result.ok
    assert out.read_bytes() == bytes(dev.flash)
    assert dev.calls[-2:] == ["read", "close"]  # no reset after reading


def test_event_logger_progress():
    from atc_flash_tool.core.esplog import EventLogger

    events = []
    lg = EventLogger(events.append)
    for i in range(0, 201):
        lg.progress_bar(i, 200, prefix="Writing at 0x00010000 [")
    lg.print("Hash of data verified.")
    progress = [e for e in events if e["event"] == "progress"]
    assert len(progress) == 101 and progress[-1]["percent"] == 100
    assert progress[0]["stage"] == "writing"
    assert events[-1] == {"event": "log", "text": "Hash of data verified."}


def test_flash_verify_detects_bad_write(s3_package):
    dev = FakeDevice(chip_info(), corrupt_write=True)
    result, _ = run(Job(port="COM7", mode=Mode.FLASH, package=s3_package.root, bauds=(921600,)), dev)
    assert not result.ok
    assert "MD5" in result.error


def test_read_retries_failed_chunk_at_lower_baud(tmp_path):
    dev = FakeDevice(chip_info(flash=1 << 20), fail_reads=[0xB0000, 0xB0000])
    dev.flash[:] = bytes(range(256)) * 4096
    out = tmp_path / "dump.bin"
    result, events = run(Job(port="COM7", mode=Mode.READ, output=out), dev)
    assert result.ok, result.error
    assert out.read_bytes() == bytes(dev.flash)
    # two failures at 0xB0000 -> 460800 then 115200; once through, back to 921600
    assert dev.bauds == [921600, 460800, 115200, 921600]
    assert result.baud == 921600
    assert sum(1 for e in events if e["event"] == "retry") == 2
    assert [e["percent"] for e in events if e["event"] == "progress"][-1] == 100


def test_read_detects_swapped_board(tmp_path):
    dev = FakeDevice(chip_info(flash=1 << 20), fail_reads=[0x20000])
    macs = iter(["24:0A:C4:12:34:56", "24:0A:C4:99:99:99"])

    def info():
        return chip_info(flash=1 << 20, mac=next(macs))

    dev.info = info
    result, _ = run(Job(port="COM7", mode=Mode.READ, output=tmp_path / "d.bin"), dev)
    assert not result.ok
    assert "bị thay" in result.error
