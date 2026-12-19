"""Data partition images: LittleFS from the sketch's data folder, preloaded NVS from CSV."""

from __future__ import annotations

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
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    args = SimpleNamespace(input=[str(csv_path)], output=str(output), size=hex(size), version=2, outdir=os.getcwd())
    try:
        nvs_partition_gen.generate(args)
    except SystemExit as e:  # the generator reports CSV errors with sys.exit
        raise ImageBuildError(f"file CSV NVS không hợp lệ: {csv_path.name}") from e
    except Exception as e:
        raise ImageBuildError(f"tạo NVS lỗi: {e}") from e
    if not output.is_file() or output.stat().st_size != size:
        raise ImageBuildError("tạo NVS không ra đúng kích thước phân vùng")
    return output
