"""Command line entry point. The GUI comes later; for now: `analyze`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core.arduino import find_mklittlefs
from .core.build import BuildInfo, Level, analyze_build, find_build_dirs
from .core.chips import format_size

_LEVEL_LABEL = {Level.ERROR: "LỖI", Level.WARNING: "CẢNH BÁO", Level.INFO: "THÔNG TIN"}


def build_to_dict(b: BuildInfo) -> dict:
    table = b.partition_table
    return {
        "build_dir": str(b.build_dir),
        "sketch_dir": str(b.sketch_dir) if b.sketch_dir else None,
        "sketch_name": b.sketch_name,
        "board": b.board_id,
        "fqbn": str(b.fqbn) if b.fqbn else None,
        "chip": b.chip_name,
        "flash_mode": b.flash_mode,
        "flash_freq": b.flash_freq,
        "flash_size": b.flash_size,
        "required_flash_size": b.required_flash_size,
        "psram": b.psram,
        "app_version": b.app_version,
        "files": [{"offset": f.offset, "path": str(f.path), "role": f.role.value} for f in b.files],
        "partition_table": None
        if table is None
        else {
            "offset": b.partition_table_offset,
            "md5_ok": table.md5_ok,
            "partitions": [
                {
                    "label": p.label,
                    "type": p.type_name,
                    "subtype": p.subtype_name,
                    "offset": p.offset,
                    "size": p.size,
                    "flags": p.flags,
                }
                for p in table.partitions
            ],
        },
        "merged_bin": str(b.merged_bin) if b.merged_bin else None,
        "data_dir": str(b.data_dir) if b.data_dir else None,
        "ok": b.ok,
        "issues": [{"level": i.level.value, "message": i.message} for i in b.issues],
    }


def print_build(b: BuildInfo, out=None) -> None:
    w = (out or sys.stdout).write
    w(f"== {b.build_dir}\n")
    w(f"  Sketch      : {b.sketch_name or '?'}\n")
    w(f"  Board       : {b.board_id or '?'}\n")
    if b.fqbn:
        w(f"  FQBN        : {b.fqbn}\n")
    w(f"  Chip        : {b.chip_name or '?'}\n")
    size = format_size(b.flash_size) if b.flash_size else "?"
    w(f"  Flash       : {b.flash_mode or '?'} / {b.flash_freq or '?'} / {size}\n")
    if b.required_flash_size and b.required_flash_size != b.flash_size:
        w(f"  Flash tối thiểu trên chip: {format_size(b.required_flash_size)}\n")
    if b.psram:
        w(f"  PSRAM       : {b.psram}\n")
    if b.app_version:
        w(f"  Phiên bản app: {b.app_version}\n")
    elif b.app and b.app.app_desc:
        w(f"  Core Arduino : {b.app.app_desc.version} (IDF {b.app.app_desc.idf_version})\n")
    w("  File nạp:\n")
    for f in b.files:
        w(f"    0x{f.offset:06X}  {f.role.value:<10}  {f.path.name}\n")
    if b.partition_table:
        t = b.partition_table
        md5 = {True: "MD5 đúng", False: "MD5 SAI", None: "không có MD5"}[t.md5_ok]
        w(f"  Bảng phân vùng (0x{b.partition_table_offset:X}, {md5}):\n")
        for p in t.partitions:
            w(
                f"    {p.label:<10} {p.type_name:<5} {p.subtype_name:<9} "
                f"0x{p.offset:06X}  0x{p.size:06X}  ({format_size(p.size)})\n"
            )
    if b.data_dir:
        w(f"  Thư mục data: {b.data_dir}\n")
    for i in b.issues:
        w(f"  [{_LEVEL_LABEL[i.level]}] {i.message}\n")
    w("  => " + ("Dùng được để tạo gói\n" if b.ok else "Có lỗi, không tạo gói được\n"))


def cmd_analyze(args: argparse.Namespace) -> int:
    dirs = find_build_dirs(Path(args.path))
    if not dirs:
        print(f"Không tìm thấy thư mục build nào trong {args.path}", file=sys.stderr)
        return 2
    builds = [analyze_build(d) for d in dirs]
    if args.json:
        payload = {
            "builds": [build_to_dict(b) for b in builds],
            "mklittlefs": str(p) if (p := find_mklittlefs()) else None,
        }
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        for b in builds:
            print_build(b)
        mk = find_mklittlefs()
        print(f"mklittlefs: {mk if mk else 'không tìm thấy trong Arduino15'}")
    return 0 if all(b.ok for b in builds) else 1


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="atc-flash-tool", description="ATC ESP32 Flash Tool")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("analyze", help="phân tích thư mục build Arduino (Export Compiled Binary)")
    p.add_argument("path", help="thư mục sketch, thư mục build/ hoặc build/esp32.esp32.<board>/")
    p.add_argument("--json", action="store_true", help="in kết quả dạng JSON")
    p.set_defaults(func=cmd_analyze)
    args = parser.parse_args(argv)
    return args.func(args)
