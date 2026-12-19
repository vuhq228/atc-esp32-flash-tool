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

    def erase_region(self, offset, size):
        assert offset % 0x1000 == 0 and size % 0x1000 == 0
        self.calls.append("erase_region")
        self.flash[offset : offset + size] = b"\xff" * size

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
    assert dev.calls[-3:] == ["read", "reset", "close"]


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
    # failures at 0xB0000 -> straight to 115200; once through, back to 921600
    assert dev.bauds == [921600, 115200, 115200, 921600]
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


# ---------------------------------------------------------------- Flash giữ NVS


def _s3_pkg(tmp_path, name, version, table="partitions_default_8MB.bin", **opts):
    from .conftest import make_build, make_image

    d = make_build(
        tmp_path / name,
        board="esp32s3",
        chip="esp32s3",
        flash_size="16MB",
        table=table,
        build_options=False,
        data_dir=True,
    )
    make_image("esp32s3", d / "ATC_HASS_FW.ino.bin", flash_size="16MB", app_version=version)
    (d.parent.parent / "data" / "index.html").write_text(f"<h1>ATC {version}</h1>")
    return build_package(
        [analyze_build(d)],
        tmp_path / "pkg",
        PackageOptions(version=version, psram="required", mklittlefs=FAKE_MK, **opts),
    )


def _field_data(dev):
    """What a running firmware writes: NVS entries, files in LittleFS, otadata after an OTA to app1."""
    dev.flash[0x9000:0x9010] = b"NVS-WIFI-SECRET!"
    dev.flash[0x670000 + 0x100000 : 0x670000 + 0x100008] = b"USERFILE"
    dev.flash[0xE000:0xE004] = b"\x02\x00\x00\x00"


def test_update_keeps_nvs_rewrites_app_fs_and_otadata(tmp_path):
    old = _s3_pkg(tmp_path, "a", "1.0")
    new = _s3_pkg(tmp_path, "b", "2.0")
    dev = FakeDevice(chip_info())
    assert run(Job(port="COM44", mode=Mode.FLASH, package=old.root), dev)[0].ok
    _field_data(dev)

    result, events = run(Job(port="COM44", mode=Mode.UPDATE, package=new.root), dev)
    assert result.ok, result.error
    new_full = new.targets[0].full_file.read_bytes()
    assert bytes(dev.flash[0x9000:0x9010]) == b"NVS-WIFI-SECRET!"  # NVS kept
    assert bytes(dev.flash[0x10000 : 0x10000 + 0x200]) == new_full[0x10000 : 0x10000 + 0x200]  # new app
    assert bytes(dev.flash[0xE000:0x10000]) == new_full[0xE000:0x10000]  # otadata reset to app0
    assert bytes(dev.flash[0x670000:0x670010]).startswith(b"LFS!")
    assert b"ATC 2.0" in bytes(dev.flash[0x670000:0x670100])  # new web UI (default: rewrite FS)
    assert "erase" not in dev.calls[dev.calls.index("connect", 1) :]
    assert [e["stage"] for e in events if e["event"] == "stage"] == [
        "connect",
        "info",
        "check_table",
        "erase",
        "write",
        "verify",
        "reset",
    ]
    assert any(e["event"] == "note" and "nvs" in e["text"] for e in events)
    assert result.written_bytes < 0x200000  # blank part of the 1.5 MB LittleFS image erased, not written


def test_update_with_keep_fs(tmp_path):
    old = _s3_pkg(tmp_path, "a", "1.0")
    new = _s3_pkg(tmp_path, "b", "2.0", keep_filesystem_on_update=True)
    dev = FakeDevice(chip_info())
    run(Job(port="COM44", mode=Mode.FLASH, package=old.root), dev)
    _field_data(dev)
    result, _ = run(Job(port="COM44", mode=Mode.UPDATE, package=new.root), dev)
    assert result.ok, result.error
    assert bytes(dev.flash[0x670000 + 0x100000 : 0x670000 + 0x100008]) == b"USERFILE"
    assert b"ATC 1.0" in bytes(dev.flash[0x670000:0x670100])  # old web UI kept


def test_update_refuses_other_partition_table(tmp_path):
    old = _s3_pkg(tmp_path, "a", "1.0", table="partitions_default_4MB.bin")
    new = _s3_pkg(tmp_path, "b", "2.0")
    dev = FakeDevice(chip_info())
    run(Job(port="COM44", mode=Mode.FLASH, package=old.root), dev)
    before = bytes(dev.flash)
    result, _ = run(Job(port="COM44", mode=Mode.UPDATE, package=new.root), dev)
    assert not result.ok
    assert "bảng phân vùng trên chip khác gói" in result.error
    assert "Erase và Flash" in result.hint
    assert bytes(dev.flash) == before  # nothing written


def test_update_refuses_blank_chip(tmp_path):
    new = _s3_pkg(tmp_path, "b", "2.0")
    dev = FakeDevice(chip_info())
    dev.erase_all()
    result, _ = run(Job(port="COM44", mode=Mode.UPDATE, package=new.root), dev)
    assert not result.ok and "chưa có firmware" in result.error


def test_update_never_writes_preloaded_nvs(tmp_path):
    csv = tmp_path / "nvs.csv"
    csv.write_text("key,type,encoding,value\natc,namespace,,\nserial,data,string,FACTORY\n")
    pkg = _s3_pkg(tmp_path, "a", "1.0", nvs_csv=csv)
    dev = FakeDevice(chip_info())
    run(Job(port="COM44", mode=Mode.FLASH, package=pkg.root), dev)
    assert b"FACTORY" in bytes(dev.flash[0x9000:0xE000])
    _field_data(dev)
    result, _ = run(Job(port="COM44", mode=Mode.UPDATE, package=pkg.root), dev)
    assert result.ok, result.error
    assert bytes(dev.flash[0x9000:0x9010]) == b"NVS-WIFI-SECRET!"


def test_update_skips_erasing_blank_regions(tmp_path):
    pkg = _s3_pkg(tmp_path, "a", "1.0")
    dev = FakeDevice(chip_info())
    run(Job(port="COM44", mode=Mode.FLASH, package=pkg.root), dev)
    dev.calls.clear()
    result, events = run(Job(port="COM44", mode=Mode.UPDATE, package=pkg.root), dev)
    assert result.ok, result.error
    assert "erase_region" not in dev.calls  # LittleFS tail is already blank after the first flash
    assert any(e["event"] == "note" and "trống sẵn" in e["text"] for e in events)


def test_update_erases_only_dirty_blocks_of_blank_regions(tmp_path):
    pkg = _s3_pkg(tmp_path, "a", "1.0")
    dev = FakeDevice(chip_info())
    run(Job(port="COM44", mode=Mode.FLASH, package=pkg.root), dev)
    _, events = run(Job(port="COM44", mode=Mode.UPDATE, package=pkg.root), dev)
    stage = next(e for e in events if e["event"] == "stage" and e["stage"] == "erase")
    region = max(stage["regions"], key=lambda r: r["size"])
    assert region["size"] > 4 * 0x10000
    # The firmware wrote into one 64 KB block of the blank filesystem tail at run time.
    dirty = (region["offset"] + 2 * 0x10000) & ~0xFFFF
    dev.flash[dirty + 0x100 : dirty + 0x108] = b"RUNTIME!"
    erased = []
    real_erase = dev.erase_region
    dev.erase_region = lambda off, size: (erased.append((off, size)), real_erase(off, size))
    result, _ = run(Job(port="COM44", mode=Mode.UPDATE, package=pkg.root), dev)
    assert result.ok, result.error
    assert erased == [(dirty, 0x10000)]
    assert bytes(dev.flash[dirty : dirty + 0x10000]) == b"\xff" * 0x10000


def test_skip_board_already_done(tmp_path):
    pkg = _s3_pkg(tmp_path, "a", "1.0")
    dev = FakeDevice(chip_info())
    mac = chip_info().mac.lower()
    result, _ = run(Job(port="COM44", mode=Mode.FLASH, package=pkg.root, skip_macs=frozenset({mac.upper()})), dev)
    assert not result.ok and result.skipped and "đã nạp OK" in result.error
    assert "erase" not in dev.calls and "write" not in dev.calls
    result, _ = run(Job(port="COM44", mode=Mode.INFO, skip_macs=frozenset({mac.upper()})), dev)
    assert result.ok  # reading is always allowed
