import hashlib
import struct

import pytest

from atc_flash_tool.core.partitions import PartitionTableError, parse_partition_table

from .conftest import FIXTURES


def entry(label, ptype, subtype, offset, size, flags=0):
    return struct.pack("<2sBBII16sI", b"\xaa\x50", ptype, subtype, offset, size, label.encode().ljust(16, b"\0"), flags)


def table_bytes(*entries, md5=True):
    body = b"".join(entries)
    if md5:
        body += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(body).digest()
    return body + b"\xff" * (0xC00 - len(body))


def test_default_4mb_table_from_arduino():
    t = parse_partition_table((FIXTURES / "partitions_default_4MB.bin").read_bytes())
    assert [p.label for p in t.partitions] == ["nvs", "otadata", "app0", "app1", "spiffs", "coredump"]
    assert t.md5_ok is True
    assert t.problems == []
    assert t.end == 0x400000
    nvs = t.by_label("nvs")
    assert (nvs.type_name, nvs.subtype_name, nvs.offset, nvs.size) == ("data", "nvs", 0x9000, 0x5000)
    assert t.boot_app().label == "app0"
    assert t.by_label("spiffs").subtype_name == "spiffs"


def test_default_8mb_table_ends_at_8mb():
    t = parse_partition_table((FIXTURES / "partitions_default_8MB.bin").read_bytes())
    assert t.end == 0x800000
    assert t.problems == []


def test_md5_mismatch_detected():
    data = bytearray((FIXTURES / "partitions_default_4MB.bin").read_bytes())
    data[0x10] ^= 0x01  # flip a bit in the first label
    t = parse_partition_table(bytes(data))
    assert t.md5_ok is False
    assert any("MD5" in p for p in t.problems)


def test_overlap_and_alignment():
    t = parse_partition_table(
        table_bytes(
            entry("nvs", 1, 2, 0x9000, 0x6000),
            entry("otadata", 1, 0, 0xE000, 0x2000),
            entry("app0", 0, 0x10, 0x11000, 0x100000),
        )
    )
    msgs = " | ".join(t.problems)
    assert "chồng lên" in msgs
    assert "không căn theo 0x10000" in msgs


def test_ota_without_otadata():
    t = parse_partition_table(
        table_bytes(entry("nvs", 1, 2, 0x9000, 0x5000), entry("app0", 0, 0x10, 0x10000, 0x100000))
    )
    assert any("otadata" in p for p in t.problems)


def test_factory_app_is_boot_app():
    t = parse_partition_table(
        table_bytes(
            entry("nvs", 1, 2, 0x9000, 0x6000),
            entry("phy_init", 1, 1, 0xF000, 0x1000),
            entry("factory", 0, 0x00, 0x10000, 0x100000),
        )
    )
    assert t.problems == []
    assert t.boot_app().label == "factory"
    assert t.md5_ok is True


def test_not_a_table():
    with pytest.raises(PartitionTableError):
        parse_partition_table(b"\x00" * 64)
