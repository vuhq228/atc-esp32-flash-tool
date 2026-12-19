"""Results of each board: one CSV row written as soon as the board is done, Excel export."""

from __future__ import annotations

import csv
import time
from dataclasses import dataclass
from pathlib import Path

from ..core.chips import format_size
from ..core.worker import MODE_LABEL, Mode

COLUMNS = [
    ("thoi_gian", "Thời gian"),
    ("tram", "Trạm"),
    ("cong", "Cổng"),
    ("chip_usb", "Chip USB"),
    ("chip", "Chip"),
    ("tinh_nang", "Tính năng"),
    ("thach_anh", "Thạch anh"),
    ("mac", "MAC"),
    ("flash", "Flash"),
    ("psram", "PSRAM"),
    ("bao_mat", "Bảo mật"),
    ("che_do", "Chế độ"),
    ("goi", "Gói"),
    ("firmware", "Firmware"),
    ("sha256", "SHA-256"),
    ("ket_qua", "Kết quả"),
    ("thoi_gian_s", "Thời gian xử lý (s)"),
    ("baud", "Baud"),
    ("loi", "Chi tiết lỗi"),
    ("goi_y", "Gợi ý"),
]
KEYS = [k for k, _ in COLUMNS]

RESULT_OK = "OK"
RESULT_ERROR = "LỖI"
RESULT_SKIPPED = "BỎ QUA"
RESULT_CANCELLED = "ĐÃ DỪNG"


def result_row(
    *,
    station: int,
    port: str,
    usb_chip: str,
    mode: Mode,
    result: dict,
    package: dict | None,
    when: float | None = None,
) -> dict[str, str]:
    chip = result.get("chip") or {}
    flash = ""
    if chip:
        vendor, device, size = chip.get("flash_vendor"), chip.get("flash_device"), chip.get("flash_size")
        flash = f"0x{vendor or 0:02X}/0x{device or 0:04X}/{format_size(size) if size else '?'}"
    security = ""
    if chip:
        security = (
            f"Flash Encryption {'BẬT' if chip.get('flash_encryption') else 'tắt'}; "
            f"Secure Boot {'BẬT' if chip.get('secure_boot') else 'tắt'}"
        )
    if result.get("ok"):
        status = RESULT_OK
    elif result.get("skipped"):
        status = RESULT_SKIPPED
    elif result.get("cancelled"):
        status = RESULT_CANCELLED
    else:
        status = RESULT_ERROR
    warnings = result.get("warnings") or []
    return {
        "thoi_gian": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when)),
        "tram": str(station),
        "cong": port,
        "chip_usb": usb_chip,
        "chip": chip.get("description", ""),
        "tinh_nang": ", ".join(chip.get("features") or []),
        "thach_anh": f"{chip['crystal_mhz']}MHz" if chip.get("crystal_mhz") else "",
        "mac": chip.get("mac", ""),
        "flash": flash,
        "psram": chip.get("psram") or ("" if not chip else "không" if chip.get("psram_detectable") else "?"),
        "bao_mat": security,
        "che_do": MODE_LABEL[mode],
        "goi": package_label(package),
        "firmware": result.get("firmware") or "",
        "sha256": result.get("sha256") or "",
        "ket_qua": status,
        "thoi_gian_s": f"{result.get('seconds', 0):.1f}",
        "baud": str(result.get("baud") or ""),
        "loi": "; ".join(([result["error"]] if result.get("error") else []) + list(warnings)),
        "goi_y": result.get("hint") or "",
    }


@dataclass
class ResultLog:
    """CSV file of one work session, created on the first result.

    UTF-8 with BOM so Excel shows Vietnamese correctly; each row is flushed
    right away, so a crash or power cut loses nothing already done.
    """

    folder: Path
    started: float

    @property
    def path(self) -> Path:
        return self.folder / time.strftime("%Y-%m-%d_%H%M%S.csv", time.localtime(self.started))

    def append(self, row: dict[str, str]) -> Path:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=KEYS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)
        return path

    def rows(self) -> list[dict[str, str]]:
        return read_rows(self.path)


def write_rows(rows: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=KEYS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def package_label(package: dict | None) -> str:
    return f"{package.get('name', '')} {package.get('version', '')}".strip() if package else ""


def done_macs(folder: Path, package: str) -> set[str]:
    """MACs whose board holds this package (name and version) now, from the results files.

    For “Bỏ qua board đã nạp”. Only the latest row that touched each board's flash
    counts (write or erase, OK, failed or stopped; skipped rows touch nothing), so a
    board that was later erased, written with another version, or whose last write
    failed is written again.
    """
    rows: list[dict[str, str]] = []
    for path in sorted(folder.glob("*.csv")):
        try:
            rows += read_rows(path)
        except (OSError, csv.Error, UnicodeDecodeError):
            continue
    latest: dict[str, dict[str, str]] = {}
    for row in sorted(rows, key=lambda r: r.get("thoi_gian", "")):  # stable: file order within a second
        mac = (row.get("mac") or "").upper()
        if mac and row.get("che_do") in TOUCH_LABELS and row.get("ket_qua") != RESULT_SKIPPED:
            latest[mac] = row
    return {
        mac
        for mac, row in latest.items()
        if row.get("ket_qua") == RESULT_OK and row.get("che_do") in WRITE_LABELS and row.get("goi") == package
    }


WRITE_LABELS = {MODE_LABEL[Mode.UPDATE], MODE_LABEL[Mode.FLASH]}
TOUCH_LABELS = WRITE_LABELS | {MODE_LABEL[Mode.ERASE]}


def export_xlsx(rows: list[dict[str, str]], path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Kết quả"
    ws.append([label for _, label in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    numeric = {"tram", "thoi_gian_s", "baud"}
    for row in rows:
        values = []
        for key in KEYS:
            v = row.get(key, "")
            if key in numeric and v:
                try:
                    v = float(v) if "." in v else int(v)
                except ValueError:
                    pass
            values.append(v)
        ws.append(values)
    fills = {
        RESULT_OK: PatternFill("solid", fgColor="D8F3DC"),
        RESULT_ERROR: PatternFill("solid", fgColor="FFD6D6"),
        RESULT_SKIPPED: PatternFill("solid", fgColor="FFF4CC"),
        RESULT_CANCELLED: PatternFill("solid", fgColor="E8E8E8"),
    }
    result_col = KEYS.index("ket_qua") + 1
    for r in range(2, ws.max_row + 1):
        cell = ws.cell(row=r, column=result_col)
        if cell.value in fills:
            cell.fill = fills[cell.value]
            cell.font = Font(bold=True)
    widths = {"thoi_gian": 19, "chip": 32, "tinh_nang": 30, "mac": 18, "bao_mat": 34, "loi": 50, "goi_y": 50}
    for i, key in enumerate(KEYS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(key, 14)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
