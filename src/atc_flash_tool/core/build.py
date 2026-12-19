"""Analyse an Arduino IDE "Export Compiled Binary" build folder.

Input: <sketch>/build/esp32.esp32.<board>/ (or the sketch folder, which may hold
several such builds). Output: a BuildInfo with everything the packaging step
needs, plus a list of issues found in the build configuration.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .arduino import Fqbn, chip_for_board, find_core_file
from .chips import chip_by_image_id, chip_by_name, format_size, parse_size
from .image import ImageError, ImageHeader, parse_image_header
from .partitions import (
    DEFAULT_TABLE_OFFSET,
    FILESYSTEM_SUBTYPES,
    TYPE_DATA,
    Partition,
    PartitionTable,
    PartitionTableError,
    parse_partition_table,
)

ARDUINO_LIB_PROJECTS = ("arduino-lib-builder",)
BUILD_DIR_PATTERN = re.compile(r"^[^.]+\.[^.]+\..+$")  # vendor.arch.board, e.g. esp32.esp32.esp32s3


class Level(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Issue:
    level: Level
    message: str


class Role(str, Enum):
    BOOTLOADER = "bootloader"
    PARTITIONS = "partitions"
    OTADATA = "otadata"
    APP = "app"
    OTHER = "other"


@dataclass(frozen=True)
class FlashFile:
    offset: int
    path: Path
    role: Role


@dataclass
class FlashArgs:
    flash_mode: str | None = None
    flash_freq: str | None = None
    flash_size: str | None = None
    files: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class BuildInfo:
    build_dir: Path
    sketch_dir: Path | None
    sketch_name: str | None
    board_id: str | None
    fqbn: Fqbn | None
    chip_name: str | None
    flash_mode: str | None
    flash_freq: str | None
    flash_size: int | None
    files: list[FlashFile]
    bootloader: ImageHeader | None
    app: ImageHeader | None
    partition_table_offset: int
    partition_table: PartitionTable | None
    merged_bin: Path | None
    data_dir: Path | None
    issues: list[Issue] = field(default_factory=list)

    @property
    def is_renamed_copy(self) -> bool:
        """Folder renamed by hand (esp32.esp32.esp32s3-1.3.95): a saved copy, not the current build."""
        return bool(BUILD_DIR_PATTERN.match(self.build_dir.name)) and _board_from_dir(self.build_dir) is None

    @property
    def ok(self) -> bool:
        return not any(i.level is Level.ERROR for i in self.issues)

    @property
    def required_flash_size(self) -> int | None:
        """Smallest real flash this build can be written to."""
        sizes = [s for s in (self.flash_size, self.partition_table.end if self.partition_table else None) if s]
        return max(sizes) if sizes else None

    @property
    def psram(self) -> str | None:
        return self.fqbn.options.get("PSRAM") if self.fqbn else None

    @property
    def app_version(self) -> str | None:
        """Firmware version from esp_app_desc_t, or None when it only names the Arduino core.

        Arduino sketches link a prebuilt esp_app_desc from arduino-lib-builder, so its
        version field is the core library build (e.g. "idf-master-50-gac45e2d-dirty"),
        not the sketch's version. The package step asks the user for the version instead.
        """
        desc = self.app.app_desc if self.app else None
        if not desc or desc.project_name in ARDUINO_LIB_PROJECTS:
            return None
        return desc.version or None

    def file(self, role: Role) -> FlashFile | None:
        return next((f for f in self.files if f.role is role), None)

    def filesystem_partition(self) -> Partition | None:
        return _filesystem_partition(self.partition_table)


def _filesystem_partition(table: PartitionTable | None) -> Partition | None:
    if not table:
        return None
    return next((p for p in table.partitions if p.type == TYPE_DATA and p.subtype_name in FILESYSTEM_SUBTYPES), None)


# ---------------------------------------------------------------- discovery


def is_build_dir(path: Path) -> bool:
    return path.is_dir() and (
        (path / "flash_args").is_file() or any(path.glob("*.bootloader.bin")) or any(path.glob("*.partitions.bin"))
    )


def find_build_dirs(path: Path) -> list[Path]:
    """Return the build folders for a build folder, a sketch folder, or a sketch's build/ folder."""
    path = Path(path)
    if is_build_dir(path):
        return [path]
    candidates: list[Path] = []
    for base in (path / "build", path):
        if base.is_dir():
            for sub in sorted(base.iterdir()):
                if sub.is_dir() and is_build_dir(sub) and sub not in candidates:
                    candidates.append(sub)
    return candidates


# ---------------------------------------------------------------- parsing


def parse_flash_args(text: str) -> FlashArgs:
    """Parse the flash_args file written by the Arduino esp32 core.

    Format: option line(s) like "--flash_mode dio --flash_freq 80m --flash_size 4MB"
    followed by "<offset> <file>" lines.
    """
    result = FlashArgs()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = shlex.split(line, posix=True)
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("--"):
                key = tok[2:].replace("-", "_")
                value = None
                if "=" in key:
                    key, value = key.split("=", 1)
                elif i + 1 < len(tokens) and not tokens[i + 1].startswith("--"):
                    value = tokens[i + 1]
                    i += 1
                if key == "flash_mode":
                    result.flash_mode = value
                elif key == "flash_freq":
                    result.flash_freq = value
                elif key == "flash_size":
                    result.flash_size = value
                i += 1
                continue
            if re.fullmatch(r"0[xX][0-9a-fA-F]+|\d+", tok) and i + 1 < len(tokens):
                result.files.append((int(tok, 0), tokens[i + 1]))
                i += 2
                continue
            i += 1
    return result


def _classify(name: str) -> Role:
    n = name.lower()
    if n.endswith(".bootloader.bin") or n == "bootloader.bin":
        return Role.BOOTLOADER
    if n.endswith(".partitions.bin") or n in ("partitions.bin", "partition-table.bin"):
        return Role.PARTITIONS
    if n == "boot_app0.bin" or n == "ota_data_initial.bin":
        return Role.OTADATA
    if n.endswith(".bin") and not n.endswith(".merged.bin"):
        return Role.APP
    return Role.OTHER


def _read_fqbn(build_dir: Path) -> Fqbn | None:
    p = build_dir / "build.options.json"
    if not p.is_file():
        return None
    try:
        text = json.loads(p.read_text(encoding="utf-8-sig")).get("fqbn")
        return Fqbn.parse(text) if text else None
    except (OSError, ValueError, AttributeError):
        return None


def _board_from_dir(build_dir: Path) -> str | None:
    """Board id from a folder named vendor.arch.board, as Arduino names it.

    Renamed copies ("esp32.esp32.esp32s3-1.3.95", "esp32.esp32.esp32s31.2stable")
    give None: their suffix cannot be told apart from the board id.
    """
    if BUILD_DIR_PATTERN.match(build_dir.name):
        board = build_dir.name.split(".", 2)[2]
        if re.fullmatch(r"[A-Za-z0-9_]+", board):
            return board
    return None


def _sketch_dir(build_dir: Path) -> Path | None:
    if build_dir.parent.name.lower() == "build":
        return build_dir.parent.parent
    return None


def _default_files(build_dir: Path, bootloader_offset: int | None) -> list[tuple[int, str]]:
    """Fallback when flash_args is missing (Arduino IDE 2 with core 3.3 no longer
    exports it): derive the layout from the partition table."""
    files: list[tuple[int, str]] = []
    boot = next(iter(sorted(build_dir.glob("*.bootloader.bin"))), None)
    stem = boot.name[: -len(".bootloader.bin")] if boot else None
    parts = build_dir / f"{stem}.partitions.bin" if stem else None
    if not (parts and parts.is_file()):
        parts = next(iter(sorted(build_dir.glob("*.partitions.bin"))), None)
    app = build_dir / f"{stem}.bin" if stem else None
    if not (app and app.is_file()):
        app = next(
            (p for p in sorted(build_dir.glob("*.bin")) if _classify(p.name) is Role.APP and "_flashed" not in p.name),
            None,
        )

    table = None
    if parts:
        try:
            table = parse_partition_table(parts.read_bytes())
        except PartitionTableError:
            table = None

    if boot and bootloader_offset is not None:
        files.append((bootloader_offset, boot.name))
    if parts:
        files.append((DEFAULT_TABLE_OFFSET, parts.name))
    otadata = table.find(type_=TYPE_DATA, subtype_name="ota") if table else []
    if otadata or table is None:
        files.append((otadata[0].offset if otadata else 0xE000, "boot_app0.bin"))
    if app:
        boot_app = table.boot_app() if table else None
        files.append((boot_app.offset if boot_app else 0x10000, app.name))
    return files


# ---------------------------------------------------------------- analysis


def analyze_build(build_dir: Path) -> BuildInfo:
    build_dir = Path(build_dir)
    issues: list[Issue] = []

    def err(msg: str) -> None:
        issues.append(Issue(Level.ERROR, msg))

    def warn(msg: str) -> None:
        issues.append(Issue(Level.WARNING, msg))

    def info(msg: str) -> None:
        issues.append(Issue(Level.INFO, msg))

    fqbn = _read_fqbn(build_dir)
    board_id = fqbn.board if fqbn else _board_from_dir(build_dir)
    sketch_dir = _sketch_dir(build_dir)

    # --- flash_args, with a fallback to the standard layout
    flash_args_path = build_dir / "flash_args"
    if flash_args_path.is_file():
        fa = parse_flash_args(flash_args_path.read_text(encoding="utf-8", errors="replace"))
        if not fa.files:
            err("flash_args không có dòng địa chỉ nào")
    else:
        fa = FlashArgs()
        boot_guess = None
        boot_file = next(iter(sorted(build_dir.glob("*.bootloader.bin"))), None)
        if boot_file:
            try:
                hdr = parse_image_header(boot_file.read_bytes()[:64])
                chip = chip_by_image_id(hdr.chip_id)
                boot_guess = chip.bootloader_offset if chip else None
            except ImageError:
                pass
        board_chip = chip_for_board(board_id) if board_id else None
        if boot_guess is None and board_chip:
            boot_guess = board_chip.bootloader_offset
        fa.files = _default_files(build_dir, boot_guess)
        warn("không có file flash_args, địa chỉ nạp lấy theo chip và bảng phân vùng")

    files: list[FlashFile] = []
    for offset, name in fa.files:
        path = (build_dir / name) if not Path(name).is_absolute() else Path(name)
        if not path.is_file():
            # Arduino writes boot_app0.bin into flash_args but may not copy it.
            if Path(name).name == "boot_app0.bin":
                core = find_core_file("tools/partitions/boot_app0.bin")
                if core:
                    path = core
                    info(f"lấy boot_app0.bin từ core Arduino: {core}")
                else:
                    err("thiếu boot_app0.bin (không có trong thư mục build và Arduino15)")
            else:
                err(f"flash_args trỏ tới file không tồn tại: {name}")
        files.append(FlashFile(offset=offset, path=path, role=_classify(Path(name).name)))

    for role, label in ((Role.BOOTLOADER, "bootloader"), (Role.PARTITIONS, "bảng phân vùng"), (Role.APP, "ứng dụng")):
        if not any(f.role is role for f in files):
            err(f"thiếu file {label} trong bản build")

    # --- image headers
    def header_of(role: Role) -> ImageHeader | None:
        f = next((x for x in files if x.role is role), None)
        if not f or not f.path.is_file():
            return None
        try:
            return parse_image_header(f.path.read_bytes()[:4096])
        except ImageError as e:
            err(f"{f.path.name}: {e}")
            return None

    bootloader = header_of(Role.BOOTLOADER)
    app = header_of(Role.APP)

    chip = None
    if bootloader:
        chip = chip_by_image_id(bootloader.chip_id)
        if chip is None:
            err(f"bootloader có chip_id {bootloader.chip_id} mà esptool không biết")
    if app and bootloader and app.chip_id != bootloader.chip_id:
        err(f"bootloader dành cho {bootloader.chip_name} nhưng ứng dụng dành cho {app.chip_name}")
    if chip is None and app:
        chip = chip_by_image_id(app.chip_id)

    if chip and board_id:
        board_chip = chip_for_board(board_id)
        if board_chip and board_chip.name != chip.name:
            msg = f"board '{board_id}' là {board_chip.name} nhưng bootloader được build cho {chip.name}"
            if fqbn:
                err(msg)
            else:  # only the folder name says so; the bootloader is authoritative
                warn(msg + " (tên thư mục, không có build.options.json)")

    boot_file = next((f for f in files if f.role is Role.BOOTLOADER), None)
    if chip and boot_file and boot_file.offset != chip.bootloader_offset:
        err(
            f"bootloader của {chip.name} phải ghi ở 0x{chip.bootloader_offset:X}, flash_args ghi 0x{boot_file.offset:X}"
        )

    # --- flash parameters: flash_args first, then the bootloader header
    flash_mode = fa.flash_mode or (bootloader.flash_mode if bootloader else None)
    flash_freq = fa.flash_freq or (bootloader.flash_freq() if bootloader else None)
    size_args = parse_size(fa.flash_size) if fa.flash_size and fa.flash_size not in ("keep", "detect") else None
    size_header = bootloader.flash_size if bootloader else None
    size_fqbn = parse_size(fqbn.options["FlashSize"]) if fqbn and "FlashSize" in fqbn.options else None
    merged = next(iter(sorted(build_dir.glob("*.merged.bin"))), None)
    size_merged = merged.stat().st_size if merged else None
    if size_merged and (size_merged % (1 << 20) or size_merged & (size_merged - 1)):
        size_merged = None  # not padded to a flash size
    flash_size = size_args or size_fqbn or size_merged or size_header
    named = [
        ("flash_args", size_args),
        ("FlashSize trong FQBN", size_fqbn),
        (merged.name if merged else "merged.bin", size_merged),
        ("header bootloader", size_header),
    ]
    known = [(n, s) for n, s in named if s]
    if len({s for _, s in known}) > 1:
        warn("flash size không thống nhất: " + ", ".join(f"{n} = {format_size(s)}" for n, s in known))

    # --- partition table
    table: PartitionTable | None = None
    parts_file = next((f for f in files if f.role is Role.PARTITIONS), None)
    table_offset = parts_file.offset if parts_file else DEFAULT_TABLE_OFFSET
    if parts_file and parts_file.path.is_file():
        try:
            table = parse_partition_table(parts_file.path.read_bytes(), table_offset)
        except PartitionTableError as e:
            err(f"{parts_file.path.name}: {e}")
    if table:
        for p in table.problems:
            err(p)
        if table.md5_ok is None:
            info("bảng phân vùng không có MD5")
        if flash_size and table.end > flash_size:
            scheme = fqbn.options.get("PartitionScheme") if fqbn else None
            warn(
                f"bảng phân vùng{f' ({scheme})' if scheme else ''} kết thúc ở 0x{table.end:X} "
                f"({format_size(table.end)}) nhưng flash size của bản build là {format_size(flash_size)}; "
                f"chỉ nạp được cho chip có flash từ {format_size(table.end)} trở lên"
            )

        app_file = next((f for f in files if f.role is Role.APP), None)
        if app_file:
            target = next((p for p in table.app_partitions() if p.offset == app_file.offset), None)
            if target is None:
                err(f"ứng dụng ghi ở 0x{app_file.offset:X} nhưng không có phân vùng app nào ở địa chỉ đó")
            else:
                boot_app = table.boot_app()
                if boot_app and target.offset != boot_app.offset:
                    warn(f"ứng dụng ghi vào '{target.label}' nhưng bootloader sẽ khởi động '{boot_app.label}'")
                if app_file.path.is_file():
                    app_size = app_file.path.stat().st_size
                    if app_size > target.size:
                        err(f"ứng dụng {app_size} byte lớn hơn phân vùng '{target.label}' ({target.size} byte)")
                    else:
                        smallest = min(p.size for p in table.app_partitions())
                        if app_size > smallest:
                            warn(f"ứng dụng lớn hơn phân vùng app nhỏ nhất ({smallest} byte), OTA sẽ lỗi")

        otadata = table.find(type_=TYPE_DATA, subtype_name="ota")
        ota_file = next((f for f in files if f.role is Role.OTADATA), None)
        if otadata and ota_file and ota_file.offset != otadata[0].offset:
            err(f"boot_app0.bin ghi ở 0x{ota_file.offset:X} nhưng phân vùng otadata ở 0x{otadata[0].offset:X}")
        if otadata and not ota_file:
            warn("bảng phân vùng có otadata nhưng bản build không có boot_app0.bin")

        for f in files:
            if f.role in (Role.BOOTLOADER, Role.PARTITIONS):
                continue
            if f.path.is_file():
                end = f.offset + f.path.stat().st_size
                if flash_size and end > max(flash_size, table.end):
                    err(f"{f.path.name} vượt quá dung lượng flash (kết thúc ở 0x{end:X})")

    # --- data folder, folder name

    data_dir = sketch_dir / "data" if sketch_dir and (sketch_dir / "data").is_dir() else None
    if data_dir and table and not _filesystem_partition(table):
        warn("sketch có thư mục data nhưng bảng phân vùng không có phân vùng spiffs/littlefs/fat")

    sketch_name = None
    app_file = next((f for f in files if f.role is Role.APP), None)
    if app_file:
        sketch_name = re.sub(r"\.ino\.bin$|\.bin$", "", app_file.path.name)

    if BUILD_DIR_PATTERN.match(build_dir.name) and _board_from_dir(build_dir) is None:
        info(f"tên thư mục '{build_dir.name}' không phải tên Arduino tạo ra, có thể là bản sao lưu")
    if not fqbn:
        info("không có build.options.json: không kiểm tra được FlashSize, PartitionScheme, PSRAM theo FQBN")

    if fqbn and fqbn.options.get("PSRAM") not in (None, "disabled"):
        info(f"bản build bật PSRAM ({fqbn.options['PSRAM']}): chỉ nạp cho chip có PSRAM")

    return BuildInfo(
        build_dir=build_dir,
        sketch_dir=sketch_dir,
        sketch_name=sketch_name,
        board_id=board_id,
        fqbn=fqbn,
        chip_name=chip.name if chip else None,
        flash_mode=flash_mode,
        flash_freq=flash_freq,
        flash_size=flash_size,
        files=files,
        bootloader=bootloader,
        app=app,
        partition_table_offset=table_offset,
        partition_table=table,
        merged_bin=merged,
        data_dir=data_dir,
        issues=issues,
    )


def chip_matches(build: BuildInfo, chip_name: str) -> bool:
    """True when a chip read from a board ('ESP32-S3', 'esp32s3') is the build's chip family."""
    a = chip_by_name(chip_name)
    return bool(a and build.chip_name and a.name == build.chip_name)
