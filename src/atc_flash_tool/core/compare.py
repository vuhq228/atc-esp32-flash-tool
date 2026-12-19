"""Compare a full flash dump read from a reference chip with a package's full.bin."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .chips import all_chips
from .image import ImageError, parse_image_header
from .partitions import TYPE_APP, PartitionTable, PartitionTableError, parse_partition_table

TABLE_REGION = 0x1000
# Regions the firmware itself writes while running: they never match a fresh image.
RUNTIME_SUBTYPES = ("nvs", "nvs_keys", "ota", "coredump", "phy")


class Status(StrEnum):
    SAME = "same"
    SAME_IMAGE = "same_image"  # app bytes match, the unused tail of the partition differs
    DIFFERENT = "different"
    SKIPPED = "skipped"
    MISSING = "missing"  # dump is shorter than the region


STATUS_TEXT = {
    Status.SAME: "giống",
    Status.SAME_IMAGE: "giống phần firmware, phần dư khác",
    Status.DIFFERENT: "KHÁC",
    Status.SKIPPED: "bỏ qua (vùng runtime)",
    Status.MISSING: "thiếu trong bản dump",
}


@dataclass(frozen=True)
class RegionResult:
    name: str
    offset: int
    size: int
    status: Status
    first_diff: int | None = None  # absolute address of the first differing byte
    diff_bytes: int = 0


def detect_chip(image: bytes) -> str | None:
    """Chip name from the bootloader header at the chip's bootloader offset."""
    for chip in all_chips():
        off = chip.bootloader_offset
        try:
            hdr = parse_image_header(image[off : off + 64])
        except ImageError:
            continue
        if hdr.chip_id == chip.image_chip_id:
            return chip.name
    return None


def _image_length(data: bytes) -> int:
    """Length of data with the trailing 0xFF padding removed."""
    return len(data.rstrip(b"\xff"))


def _regions(table: PartitionTable, table_offset: int, total: int) -> list[tuple[str, int, int, str | None]]:
    """(name, offset, size, kind) covering [0, total). kind: subtype for partitions, else None."""
    regions: list[tuple[str, int, int, str | None]] = [
        ("bootloader", 0, table_offset, None),
        ("bảng phân vùng", table_offset, TABLE_REGION, None),
    ]
    boot_app = table.boot_app()
    for p in sorted(table.partitions, key=lambda p: p.offset):
        kind = p.subtype_name
        if p.type == TYPE_APP:
            kind = "app" if boot_app and p.offset == boot_app.offset else "app_other"
        regions.append((p.label, p.offset, p.size, kind))
    # name the gaps so every byte is accounted for
    out: list[tuple[str, int, int, str | None]] = []
    pos = 0
    for name, off, size, kind in sorted(regions, key=lambda r: r[1]):
        if off > pos:
            out.append(("(trống)", pos, off - pos, "gap"))
        out.append((name, off, size, kind))
        pos = max(pos, off + size)
    if pos < total:
        out.append(("(trống)", pos, total - pos, "gap"))
    return out


def compare_dump(
    dump: bytes, reference: bytes, table_offset: int = 0x8000, compare_runtime: bool = False
) -> list[RegionResult]:
    try:
        table = parse_partition_table(reference[table_offset : table_offset + TABLE_REGION], table_offset)
    except PartitionTableError as e:
        raise ValueError(f"full.bin không có bảng phân vùng hợp lệ ở 0x{table_offset:X}: {e}") from e

    results: list[RegionResult] = []
    for name, off, size, kind in _regions(table, table_offset, len(reference)):
        end = min(off + size, len(reference))
        if end <= off:
            continue
        ref = reference[off:end]
        if not compare_runtime and kind in (*RUNTIME_SUBTYPES, "app_other"):
            results.append(RegionResult(name, off, end - off, Status.SKIPPED))
            continue
        if len(dump) < end:
            results.append(RegionResult(name, off, end - off, Status.MISSING))
            continue
        got = dump[off:end]
        if got == ref:
            results.append(RegionResult(name, off, end - off, Status.SAME))
            continue
        xor = (int.from_bytes(ref, "big") ^ int.from_bytes(got, "big")).to_bytes(len(ref), "big")
        first = len(xor) - len(xor.lstrip(b"\0"))
        diff_bytes = len(xor) - xor.count(0)
        status = Status.DIFFERENT
        if kind == "app":
            used = _image_length(ref)
            if got[:used] == ref[:used]:
                status = Status.SAME_IMAGE
        results.append(RegionResult(name, off, end - off, status, first_diff=off + first, diff_bytes=diff_bytes))
    return results
