"""Turn analysed builds into a firmware package for the batch flasher.

Package layout:

    <out>/<name>-<version>/
        manifest.json
        <chip>/                         e.g. esp32s3/
            <name>-<version>-<chip>-<size>-full.bin
            parts/0x000000_bootloader.bin, 0x008000_partitions.bin, ...

full.bin is the whole flash image (like a full flash dump), used by the
"Erase + Flash" mode. parts/ holds the same bytes cut per region, used by the
"Flash, keep NVS" mode which skips the regions listed in preserveOnUpdate.
The parts are sliced out of full.bin, so both always agree.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import io
import json
import re
import shutil
import tempfile
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path

from esptool.bin_image import LoadFirmwareImage
from esptool.cmds import merge_bin

from .. import __version__
from .arduino import find_mklittlefs
from .build import BuildInfo, Role
from .chips import format_size, normalize_chip_name
from .fsimage import ImageBuildError, build_littlefs, build_nvs
from .partitions import FILESYSTEM_SUBTYPES, TYPE_DATA, Partition

MANIFEST_NAME = "manifest.json"
MANIFEST_FORMAT = "atc-esp32-flash-package"
MANIFEST_VERSION = 1
PRESERVE_SUBTYPES = ("nvs", "nvs_keys", *FILESYSTEM_SUBTYPES)
PSRAM_CHOICES = ("none", "required")
DEFAULT_EXCLUDES = (
    "*.bak",
    "*.bak_*",
    "*.bak.*",
    "*.orig",
    "*.tmp",
    "*~",
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    ".git*",
)


class PackageError(RuntimeError):
    pass


@dataclass
class PackageOptions:
    version: str
    name: str | None = None  # default: sketch name
    psram: str | None = None  # "none" | "required"; None = take it from the FQBN
    filesystem: bool = True  # build LittleFS from <sketch>/data when there is a partition for it
    nvs_csv: Path | None = None  # preloaded NVS, written only by "Erase + Flash"
    mklittlefs: Path | list[str] | None = None  # None = find it in Arduino15
    # "Flash, keep NVS" mode: False rewrites spiffs/littlefs/fat (new web UI), True keeps them too
    keep_filesystem_on_update: bool = False
    exclude: tuple[str, ...] = DEFAULT_EXCLUDES  # files in data/ left out of the LittleFS image


@dataclass
class Part:
    offset: int
    size: int
    role: str
    partition: str | None
    file: str  # relative to the package root
    sha256: str
    source: str | None


@dataclass
class TargetResult:
    chip: str
    esptool_chip: str
    full_file: Path
    full_size: int
    parts: list[Part]
    notes: list[str] = field(default_factory=list)


@dataclass
class PackageResult:
    root: Path
    manifest: Path
    targets: list[TargetResult]


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._+-]+", "_", text).strip("_") or "firmware"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _psram_from_fqbn(build: BuildInfo) -> str | None:
    if build.fqbn is None:
        return None
    value = build.psram
    if value is None:  # the board has no PSRAM menu, so the build does not use it
        return "none"
    return "none" if value.lower() in ("disabled", "none", "off") else "required"


def _esptool_chip(build: BuildInfo) -> str:
    return normalize_chip_name(build.chip_name or "")


def resolve_options(builds: list[BuildInfo], opts: PackageOptions) -> list[str]:
    """Return the problems that stop packaging before any file is written."""
    problems: list[str] = []
    if not builds:
        problems.append("không có bản build nào để đóng gói")
    if not opts.version.strip():
        problems.append("chưa nhập phiên bản firmware")
    if opts.psram is not None and opts.psram not in PSRAM_CHOICES:
        problems.append(f"PSRAM phải là một trong {PSRAM_CHOICES}")
    seen: dict[str, Path] = {}
    for b in builds:
        if not b.ok:
            problems.append(f"{b.build_dir.name}: bản build có lỗi, chạy analyze để xem chi tiết")
        if not b.chip_name:
            problems.append(f"{b.build_dir.name}: không xác định được chip")
            continue
        if b.chip_name in seen:
            problems.append(
                f"hai bản build cùng chip {b.chip_name}: {seen[b.chip_name].name} và {b.build_dir.name}; chọn một bản"
            )
        seen[b.chip_name] = b.build_dir
        if opts.psram is None and _psram_from_fqbn(b) is None:
            problems.append(
                f"{b.build_dir.name}: không có build.options.json nên không biết firmware có cần PSRAM không; "
                "hãy chọn PSRAM (none hoặc required)"
            )
    if opts.nvs_csv is not None and not Path(opts.nvs_csv).is_file():
        problems.append(f"không thấy file CSV NVS: {opts.nvs_csv}")
    return problems


def _preserve_labels(build: BuildInfo, keep_filesystem: bool) -> list[str]:
    table = build.partition_table
    if not table:
        return []
    subtypes = PRESERVE_SUBTYPES if keep_filesystem else ("nvs", "nvs_keys")
    return [p.label for p in table.partitions if p.type == TYPE_DATA and p.subtype_name in subtypes]


def _filtered_data_dir(data_dir: Path, exclude: tuple[str, ...], tmp_dir: Path) -> tuple[Path, list[str]]:
    """Return data_dir itself, or a filtered copy when some files match `exclude`."""
    files = [p for p in sorted(data_dir.rglob("*")) if p.is_file()]
    skipped = [p for p in files if any(fnmatch.fnmatch(p.name, pat) for pat in exclude)]
    if not skipped:
        return data_dir, []
    copy = tmp_dir / "data"
    for p in files:
        if p in skipped:
            continue
        dest = copy / p.relative_to(data_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
    copy.mkdir(exist_ok=True)
    return copy, [str(p.relative_to(data_dir)) for p in skipped]


def _partition_at(build: BuildInfo, offset: int) -> Partition | None:
    table = build.partition_table
    if not table:
        return None
    return next((p for p in table.partitions if p.offset == offset), None)


def _check_image(chip: str, data: bytes, what: str) -> None:
    try:
        img = LoadFirmwareImage(chip, data)
    except Exception as e:
        raise PackageError(f"{what} trong full.bin không đọc được: {e}") from e
    if img.checksum != img.calculate_checksum():
        raise PackageError(f"{what} trong full.bin sai checksum")
    stored = getattr(img, "stored_digest", None)
    calc = getattr(img, "calc_digest", None)
    if img.append_digest and stored is not None and calc is not None and stored != calc:
        raise PackageError(f"{what} trong full.bin sai SHA-256")


def _build_target(build: BuildInfo, opts: PackageOptions, root: Path, name: str, version: str) -> dict:
    chip = _esptool_chip(build)
    target_dir = root / chip
    parts_dir = target_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []

    # (offset, path, role, source label)
    inputs: list[tuple[int, Path, str, str | None]] = [
        (f.offset, f.path, f.role.value, str(f.path)) for f in build.files if f.role is not Role.OTHER
    ]

    with tempfile.TemporaryDirectory(prefix="atcpkg-") as tmp:
        tmp_dir = Path(tmp)
        fs = build.filesystem_partition()
        if opts.filesystem and fs is not None and build.data_dir is not None:
            if fs.subtype_name == "fat":
                notes.append(f"phân vùng '{fs.label}' là FAT, chưa hỗ trợ tạo ảnh; vùng này để trống")
            else:
                mk = opts.mklittlefs or find_mklittlefs()
                if mk is None:
                    raise PackageError("không tìm thấy mklittlefs trong Arduino15 (cài core esp32 cho Arduino IDE)")
                src_dir, skipped = _filtered_data_dir(build.data_dir, opts.exclude, tmp_dir)
                if skipped:
                    notes.append(f"bỏ {len(skipped)} file khỏi LittleFS: {', '.join(skipped)}")
                image = build_littlefs(mk, src_dir, fs.size, tmp_dir / "littlefs.bin")
                inputs.append((fs.offset, image, "filesystem", str(build.data_dir)))
                notes.append(f"LittleFS từ {build.data_dir} ghi vào '{fs.label}' (0x{fs.offset:X})")
        elif fs is not None and build.data_dir is None:
            notes.append(f"sketch không có thư mục data, phân vùng '{fs.label}' để trống")

        if opts.nvs_csv is not None:
            nvs = next(iter(build.partition_table.find(type_=TYPE_DATA, subtype_name="nvs")), None)
            if nvs is None:
                raise PackageError("bảng phân vùng không có phân vùng nvs để nạp sẵn")
            image = build_nvs(Path(opts.nvs_csv), nvs.size, tmp_dir / "nvs.bin")
            inputs.append((nvs.offset, image, "nvs", str(opts.nvs_csv)))
            notes.append(f"NVS nạp sẵn từ {Path(opts.nvs_csv).name} (chỉ ghi ở chế độ Erase và Flash)")

        inputs.sort(key=lambda x: x[0])
        full_size = build.required_flash_size or build.flash_size
        if not full_size:
            raise PackageError("không xác định được flash size")
        size_text = format_size(full_size)
        full_name = f"{name}-{version}-{chip}-{size_text}-full.bin"
        full_path = target_dir / full_name

        sink = io.StringIO()
        try:
            with redirect_stdout(sink):  # esptool prints progress through its logger
                merge_bin(
                    [(off, str(path)) for off, path, _, _ in inputs],
                    chip,
                    output=str(full_path),
                    flash_mode=build.flash_mode or "keep",
                    flash_freq=build.flash_freq or "keep",
                    flash_size=format_size(build.flash_size) if build.flash_size else "keep",
                    pad_to_size=size_text,
                )
        except Exception as e:
            raise PackageError(f"merge_bin lỗi: {e}") from e

        full = full_path.read_bytes()
        if len(full) != full_size:
            raise PackageError(f"full.bin dài {len(full)} byte, cần {full_size}")

        parts: list[Part] = []
        for off, path, role, source in inputs:
            src = path.read_bytes()
            region = full[off : off + len(src)]
            if region != src:
                if role != Role.BOOTLOADER.value or not _only_header_patched(src, region):
                    raise PackageError(f"vùng 0x{off:X} ({path.name}) trong full.bin khác file nguồn")
                notes.append("merge_bin đã cập nhật flash mode/freq/size trong header bootloader")
            part = _partition_at(build, off)
            fname = f"0x{off:06X}_{role}.bin"
            (parts_dir / fname).write_bytes(region)
            parts.append(
                Part(
                    offset=off,
                    size=len(region),
                    role=role,
                    partition=part.label if part else None,
                    file=f"{chip}/parts/{fname}",
                    sha256=_sha256(region),
                    source=source,
                )
            )

    for p in parts:
        if p.role == Role.BOOTLOADER.value:
            _check_image(chip, full[p.offset : p.offset + p.size], "bootloader")
        elif p.role == Role.APP.value:
            _check_image(chip, full[p.offset : p.offset + p.size], "ứng dụng")

    table = build.partition_table
    return {
        "chip": build.chip_name,
        "esptoolChip": chip,
        "flash": {
            "mode": build.flash_mode,
            "freq": build.flash_freq,
            "size": format_size(build.flash_size) if build.flash_size else None,
        },
        "minFlashSize": full_size,
        "psram": opts.psram or _psram_from_fqbn(build),
        "source": {
            "buildDir": str(build.build_dir),
            "board": build.board_id,
            "fqbn": str(build.fqbn) if build.fqbn else None,
            "sketch": build.sketch_name,
            "coreVersion": build.app.app_desc.version if build.app and build.app.app_desc else None,
        },
        "full": {"file": f"{chip}/{full_name}", "size": len(full), "sha256": _sha256(full)},
        "parts": [
            {
                "offset": p.offset,
                "size": p.size,
                "role": p.role,
                "partition": p.partition,
                "file": p.file,
                "sha256": p.sha256,
            }
            for p in parts
        ],
        "partitionTableOffset": build.partition_table_offset,
        "partitions": [
            {"label": p.label, "type": p.type_name, "subtype": p.subtype_name, "offset": p.offset, "size": p.size}
            for p in (table.partitions if table else [])
        ],
        "preserveOnUpdate": _preserve_labels(build, opts.keep_filesystem_on_update),
        "nvsPreload": opts.nvs_csv is not None,
        "notes": notes,
    }


def _only_header_patched(src: bytes, region: bytes) -> bool:
    """merge_bin rewrites bytes 2-3 (flash mode, size/freq) and the appended SHA-256 of a bootloader."""
    if len(src) != len(region):
        return False
    diff = [i for i in range(len(src)) if src[i] != region[i]]
    return all(i in (2, 3) or i >= len(src) - 32 for i in diff)


def build_package(builds: list[BuildInfo], out_dir: Path, opts: PackageOptions) -> PackageResult:
    problems = resolve_options(builds, opts)
    if problems:
        raise PackageError("; ".join(problems))
    name = _safe(opts.name or builds[0].sketch_name or "firmware")
    version = _safe(opts.version.strip())
    root = Path(out_dir) / f"{name}-{version}"
    if root.exists() and any(root.iterdir()):
        raise PackageError(
            f"thư mục gói đã tồn tại và không trống: {root}; đổi phiên bản, dùng --name hoặc chọn --out khác"
        )
    root.mkdir(parents=True, exist_ok=True)

    targets = []
    try:
        for b in builds:
            targets.append(_build_target(b, opts, root, name, version))
    except ImageBuildError as e:
        raise PackageError(str(e)) from e

    manifest = {
        "format": MANIFEST_FORMAT,
        "formatVersion": MANIFEST_VERSION,
        "name": name,
        "version": opts.version.strip(),
        "createdAt": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool": f"atc-esp32-flash-tool {__version__}",
        "targets": targets,
    }
    manifest_path = root / MANIFEST_NAME
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return PackageResult(
        root=root,
        manifest=manifest_path,
        targets=[
            TargetResult(
                chip=t["chip"],
                esptool_chip=t["esptoolChip"],
                full_file=root / t["full"]["file"],
                full_size=t["full"]["size"],
                parts=[Part(**{**p, "source": None}) for p in t["parts"]],
                notes=t["notes"],
            )
            for t in targets
        ],
    )


def load_manifest(path: Path) -> dict:
    """Read manifest.json from a package folder (or the file itself) and check file hashes."""
    path = Path(path)
    manifest_path = path / MANIFEST_NAME if path.is_dir() else path
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PackageError(f"không đọc được {manifest_path}: {e}") from e
    if manifest.get("format") != MANIFEST_FORMAT:
        raise PackageError(f"{manifest_path} không phải manifest của ATC ESP32 Flash Tool")
    if manifest.get("formatVersion", 0) > MANIFEST_VERSION:
        raise PackageError("gói được tạo bằng phiên bản công cụ mới hơn, hãy cập nhật công cụ")
    manifest["_root"] = str(manifest_path.parent)
    return manifest


def verify_package(manifest: dict) -> list[str]:
    """Return problems: missing files or files whose SHA-256 changed since packaging."""
    root = Path(manifest["_root"])
    problems = []
    for t in manifest["targets"]:
        for entry in [t["full"], *t["parts"]]:
            p = root / entry["file"]
            if not p.is_file():
                problems.append(f"thiếu file {entry['file']}")
            elif _sha256(p.read_bytes()) != entry["sha256"]:
                problems.append(f"file {entry['file']} đã bị thay đổi (SHA-256 không khớp)")
    return problems
