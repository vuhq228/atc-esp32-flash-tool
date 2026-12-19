"""Parse and check a binary ESP-IDF partition table (the *.partitions.bin file)."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field
from itertools import pairwise

ENTRY_SIZE = 32
ENTRY_MAGIC = b"\xaa\x50"
MD5_MAGIC = b"\xeb\xeb"
MAX_TABLE_SIZE = 0xC00  # 3 KB, as reserved by ESP-IDF
DEFAULT_TABLE_OFFSET = 0x8000
APP_ALIGN = 0x10000
DATA_ALIGN = 0x1000

TYPE_APP = 0x00
TYPE_DATA = 0x01

APP_SUBTYPES = {0x00: "factory", 0x20: "test", **{0x10 + n: f"ota_{n}" for n in range(16)}}
DATA_SUBTYPES = {
    0x00: "ota",
    0x01: "phy",
    0x02: "nvs",
    0x03: "coredump",
    0x04: "nvs_keys",
    0x05: "efuse",
    0x06: "undefined",
    0x80: "esphttpd",
    0x81: "fat",
    0x82: "spiffs",
    0x83: "littlefs",
}
TYPE_NAMES = {TYPE_APP: "app", TYPE_DATA: "data", 0x02: "bootloader", 0x03: "partition_table"}

FILESYSTEM_SUBTYPES = ("spiffs", "littlefs", "fat")


class PartitionTableError(ValueError):
    pass


@dataclass(frozen=True)
class Partition:
    label: str
    type: int
    subtype: int
    offset: int
    size: int
    flags: int

    @property
    def end(self) -> int:
        return self.offset + self.size

    @property
    def type_name(self) -> str:
        return TYPE_NAMES.get(self.type, f"0x{self.type:02x}")

    @property
    def subtype_name(self) -> str:
        table = APP_SUBTYPES if self.type == TYPE_APP else DATA_SUBTYPES if self.type == TYPE_DATA else {}
        return table.get(self.subtype, f"0x{self.subtype:02x}")

    @property
    def is_app(self) -> bool:
        return self.type == TYPE_APP

    @property
    def encrypted(self) -> bool:
        return bool(self.flags & 0x1)

    @property
    def readonly(self) -> bool:
        return bool(self.flags & 0x2)


@dataclass
class PartitionTable:
    partitions: list[Partition]
    md5_present: bool
    md5_ok: bool | None  # None when the table has no MD5 entry
    problems: list[str] = field(default_factory=list)

    @property
    def end(self) -> int:
        return max((p.end for p in self.partitions), default=0)

    def find(self, *, type_: int | None = None, subtype_name: str | None = None) -> list[Partition]:
        return [
            p
            for p in self.partitions
            if (type_ is None or p.type == type_) and (subtype_name is None or p.subtype_name == subtype_name)
        ]

    def by_label(self, label: str) -> Partition | None:
        return next((p for p in self.partitions if p.label == label), None)

    def boot_app(self) -> Partition | None:
        """The app partition the bootloader starts when otadata is blank."""
        factory = self.find(type_=TYPE_APP, subtype_name="factory")
        if factory:
            return factory[0]
        ota0 = self.find(type_=TYPE_APP, subtype_name="ota_0")
        if ota0:
            return ota0[0]
        apps = [p for p in self.partitions if p.is_app]
        return apps[0] if apps else None

    def app_partitions(self) -> list[Partition]:
        return [p for p in self.partitions if p.is_app]


def parse_partition_table(data: bytes, table_offset: int = DEFAULT_TABLE_OFFSET) -> PartitionTable:
    """Parse a partition table binary and run the structural checks.

    Raises PartitionTableError when the data is not a partition table at all.
    Problems that make a parsed table unusable are listed in `problems`.
    """
    data = data[:MAX_TABLE_SIZE]
    partitions: list[Partition] = []
    md5_present = False
    md5_ok: bool | None = None
    pos = 0
    while pos + ENTRY_SIZE <= len(data):
        entry = data[pos : pos + ENTRY_SIZE]
        magic = entry[:2]
        if magic == ENTRY_MAGIC:
            _m, ptype, subtype, offset, size, label, flags = struct.unpack("<2sBBII16sI", entry)
            partitions.append(
                Partition(
                    label=label.split(b"\0", 1)[0].decode("ascii", errors="replace"),
                    type=ptype,
                    subtype=subtype,
                    offset=offset,
                    size=size,
                    flags=flags,
                )
            )
        elif magic == MD5_MAGIC:
            md5_present = True
            md5_ok = hashlib.md5(data[:pos]).digest() == entry[16:32]
        elif entry == b"\xff" * ENTRY_SIZE:
            break
        else:
            if not partitions:
                raise PartitionTableError("không phải bảng phân vùng (sai magic 0x50AA ở mục đầu)")
            raise PartitionTableError(f"mục thứ {len(partitions) + 1} hỏng (byte đầu {magic.hex()})")
        pos += ENTRY_SIZE

    if not partitions:
        raise PartitionTableError("bảng phân vùng trống")

    table = PartitionTable(partitions=partitions, md5_present=md5_present, md5_ok=md5_ok)
    table.problems = check_partition_table(table, table_offset)
    return table


def check_partition_table(table: PartitionTable, table_offset: int = DEFAULT_TABLE_OFFSET) -> list[str]:
    """Return a list of hard errors (each one makes the table unusable)."""
    problems: list[str] = []
    if table.md5_ok is False:
        problems.append("MD5 của bảng phân vùng không khớp, file bị hỏng")

    seen: set[str] = set()
    for p in table.partitions:
        if p.label in seen:
            problems.append(f"trùng tên phân vùng '{p.label}'")
        seen.add(p.label)
        if p.size == 0:
            problems.append(f"phân vùng '{p.label}' có kích thước 0")
        if p.type in (TYPE_APP, TYPE_DATA) and p.offset < table_offset + DATA_ALIGN:
            problems.append(f"phân vùng '{p.label}' ở 0x{p.offset:X} đè lên bảng phân vùng (0x{table_offset:X})")
        align = APP_ALIGN if p.is_app else DATA_ALIGN
        if p.type in (TYPE_APP, TYPE_DATA) and p.offset % align:
            problems.append(f"phân vùng '{p.label}' ở 0x{p.offset:X} không căn theo 0x{align:X}")

    ordered = sorted(table.partitions, key=lambda p: p.offset)
    for a, b in pairwise(ordered):
        if b.offset < a.end:
            problems.append(
                f"phân vùng '{a.label}' (0x{a.offset:X}-0x{a.end:X}) chồng lên '{b.label}' (0x{b.offset:X}-0x{b.end:X})"
            )

    if not table.app_partitions():
        problems.append("không có phân vùng app nào")
    if table.find(type_=TYPE_APP, subtype_name="ota_0") and not table.find(type_=TYPE_DATA, subtype_name="ota"):
        problems.append("có phân vùng OTA nhưng thiếu phân vùng otadata")
    return problems
