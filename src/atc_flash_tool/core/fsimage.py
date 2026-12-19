"""Data partition images: LittleFS from the sketch's data folder, preloaded NVS from CSV."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

# Same parameters as Arduino's "ESP32 LittleFS Data Upload" and make_flash_release.ps1.
LITTLEFS_PAGE = 256
LITTLEFS_BLOCK = 4096


class ImageBuildError(RuntimeError):
    pass


def build_littlefs(mklittlefs: Path | list[str], data_dir: Path, size: int, output: Path) -> Path:
    """Run mklittlefs to pack data_dir into an image of exactly `size` bytes.

    `mklittlefs` is the executable, or a full command prefix (used by the tests).
    """
    cmd = [str(mklittlefs)] if isinstance(mklittlefs, Path | str) else list(mklittlefs)
    cmd += ["-c", str(data_dir), "-p", str(LITTLEFS_PAGE), "-b", str(LITTLEFS_BLOCK), "-s", str(size), str(output)]
    output.parent.mkdir(parents=True, exist_ok=True)
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, errors="replace", timeout=300, **kwargs)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ImageBuildError(f"không chạy được mklittlefs: {e}") from e
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ImageBuildError(f"mklittlefs lỗi (mã {proc.returncode}): {detail}")
    if not output.is_file():
        raise ImageBuildError("mklittlefs không tạo ra file ảnh")
    actual = output.stat().st_size
    if actual != size:
        raise ImageBuildError(f"ảnh LittleFS dài {actual} byte, cần đúng {size} byte (dữ liệu quá lớn?)")
    return output


def build_nvs(csv_path: Path, size: int, output: Path) -> Path:
    """Generate an NVS partition image from an ESP-IDF style CSV (key,type,encoding,value)."""
    try:
        from esp_idf_nvs_partition_gen import nvs_partition_gen
    except ImportError as e:  # pragma: no cover - dependency is declared
        raise ImageBuildError("thiếu thư viện esp-idf-nvs-partition-gen") from e
    if size < 0x3000 or size % 0x1000:
        raise ImageBuildError(f"phân vùng NVS 0x{size:X} không hợp lệ (tối thiểu 0x3000, bội số 0x1000)")
    _check_nvs_csv(csv_path)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    args = SimpleNamespace(input=[str(csv_path)], output=str(output), size=hex(size), version=2, outdir=os.getcwd())
    try:
        nvs_partition_gen.generate(args)
    except SystemExit as e:  # the generator reports CSV errors with sys.exit
        raise ImageBuildError(f"file CSV NVS không hợp lệ: {csv_path.name}") from e
    except Exception as e:
        raise ImageBuildError(f"tạo NVS từ CSV {csv_path.name} lỗi: {e}") from e
    if not output.is_file() or output.stat().st_size != size:
        raise ImageBuildError("tạo NVS không ra đúng kích thước phân vùng")
    return output


NVS_TYPES = ("namespace", "data", "file")
NVS_KEY_MAX = 15


def _check_nvs_csv(csv_path: Path) -> None:
    """Catch the common CSV mistakes up front with a clear message.

    The generator's own error path deletes the output while it is still open,
    which fails on Windows and hides the real cause.
    """
    try:
        text = csv_path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise ImageBuildError(f"không đọc được file CSV NVS: {e}") from e
    rows = csv.DictReader(line for line in text.splitlines() if line.strip() and not line.startswith("#"))
    if rows.fieldnames is None or [f.strip() for f in rows.fieldnames[:4]] != ["key", "type", "encoding", "value"]:
        raise ImageBuildError("file CSV NVS phải có dòng tiêu đề: key,type,encoding,value")
    first = True
    for n, row in enumerate(rows, start=2):
        key = (row.get("key") or "").strip()
        kind = (row.get("type") or "").strip()
        if not key:
            raise ImageBuildError(f"file CSV NVS dòng {n}: thiếu key")
        if len(key) > NVS_KEY_MAX:
            raise ImageBuildError(f"file CSV NVS dòng {n}: key '{key}' dài quá {NVS_KEY_MAX} ký tự")
        if kind not in NVS_TYPES:
            raise ImageBuildError(f"file CSV NVS dòng {n}: type '{kind}' phải là namespace, data hoặc file")
        if first and kind != "namespace":
            raise ImageBuildError("file CSV NVS: dòng dữ liệu đầu tiên phải là một namespace")
        first = False
