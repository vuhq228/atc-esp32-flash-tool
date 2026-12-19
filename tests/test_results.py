from atc_flash_tool.core.worker import Mode
from atc_flash_tool.gui.results import COLUMNS, ResultLog, done_macs, export_xlsx, read_rows, result_row

CHIP = {
    "description": "ESP32-D0WD-V3 (revision v3.1)",
    "features": ["Wi-Fi", "BT", "Dual Core"],
    "crystal_mhz": 40,
    "mac": "e4:65:b8:50:f2:9c",
    "flash_vendor": 0x20,
    "flash_device": 0x4016,
    "flash_size": 4 << 20,
    "psram": None,
    "psram_detectable": False,
    "flash_encryption": False,
    "secure_boot": False,
}


def _row(ok=True, mode=Mode.UPDATE, **extra):
    res = {"ok": ok, "chip": CHIP, "seconds": 23.46, "baud": 921600, "firmware": "x-full.bin", "sha256": "ab"}
    res.update(extra)
    return result_row(
        station=3, port="COM7", usb_chip="CP210x", mode=mode, result=res, package={"name": "ATC", "version": "2.1.4"}
    )


def test_result_row_fields():
    r = _row()
    assert r["ket_qua"] == "OK" and r["che_do"] == "Flash giữ NVS" and r["goi"] == "ATC 2.1.4"
    assert r["flash"] == "0x20/0x4016/4MB" and r["thach_anh"] == "40MHz" and r["psram"] == "?"
    assert r["thoi_gian_s"] == "23.5" and r["bao_mat"].startswith("Flash Encryption tắt")
    bad = _row(ok=False, error="Failed to connect", hint="giữ BOOT", warnings=["w1"])
    assert bad["ket_qua"] == "LỖI" and bad["loi"] == "Failed to connect; w1" and bad["goi_y"] == "giữ BOOT"
    assert _row(ok=False, skipped=True)["ket_qua"] == "BỎ QUA"


def test_csv_has_bom_header_once_and_reads_back(tmp_path):
    log = ResultLog(tmp_path / "logs", 1_766_000_000)
    log.append(_row())
    log.append(_row(ok=False, error="x"))
    raw = log.path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\xef\xbb\xbf") == 1
    assert raw.decode("utf-8-sig").splitlines()[0].startswith("thoi_gian,tram,cong")
    rows = log.rows()
    assert [r["ket_qua"] for r in rows] == ["OK", "LỖI"]


def test_done_macs_only_ok_writes(tmp_path):
    log = ResultLog(tmp_path, 1_766_000_000)
    log.append(_row())
    info = dict(CHIP, mac="aa:bb:cc:dd:ee:ff")
    log.append(
        result_row(station=1, port="C", usb_chip="", mode=Mode.INFO, result={"ok": True, "chip": info}, package=None)
    )
    log.append(_row(ok=False, chip=dict(CHIP, mac="11:22:33:44:55:66")))
    assert done_macs(tmp_path, "ATC 2.1.4") == {"E4:65:B8:50:F2:9C"}
    assert done_macs(tmp_path, "ATC 2.2.0") == set()  # a new version is written again


def test_export_xlsx(tmp_path):
    from openpyxl import load_workbook

    path = export_xlsx([_row(), _row(ok=False, error="x")], tmp_path / "k.xlsx")
    ws = load_workbook(path).active
    assert [c.value for c in ws[1]] == [label for _, label in COLUMNS]
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    col = [k for k, _ in COLUMNS].index("ket_qua") + 1
    assert ws.cell(2, col).value == "OK" and ws.cell(2, col).fill.fgColor.rgb.endswith("D8F3DC")
    assert ws.cell(2, 2).value == 3 and ws.cell(2, [k for k, _ in COLUMNS].index("thoi_gian_s") + 1).value == 23.5
    assert read_rows(tmp_path / "none.csv") == []


def test_done_macs_follows_latest_write_or_erase(tmp_path):
    log = ResultLog(tmp_path, 1_766_000_000)
    t = [1_766_000_000 + i for i in range(10)]

    def add(i, ok=True, mode=Mode.UPDATE, version="1.0", **extra):
        res = {"ok": ok, "chip": CHIP, "seconds": 1, **extra}
        log.append(
            result_row(
                station=1,
                port="C",
                usb_chip="",
                mode=mode,
                result=res,
                package={"name": "ATC", "version": version},
                when=t[i],
            )
        )

    add(0, version="1.0")
    add(1, version="2.0")
    assert done_macs(tmp_path, "ATC 1.0") == set()  # rolled back: write 1.0 again
    assert done_macs(tmp_path, "ATC 2.0") == {"E4:65:B8:50:F2:9C"}
    add(2, ok=False, skipped=True, version="2.0")  # skipped: changes nothing
    assert done_macs(tmp_path, "ATC 2.0") == {"E4:65:B8:50:F2:9C"}
    add(3, mode=Mode.INFO)  # reading changes nothing
    assert done_macs(tmp_path, "ATC 2.0") == {"E4:65:B8:50:F2:9C"}
    add(4, mode=Mode.ERASE)
    assert done_macs(tmp_path, "ATC 2.0") == set()
    add(5, version="2.0")
    add(6, ok=False, version="2.0", error="timed out")
    assert done_macs(tmp_path, "ATC 2.0") == set()
