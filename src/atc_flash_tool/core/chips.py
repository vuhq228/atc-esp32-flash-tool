"""Chip tables taken from esptool, so new chips follow an esptool upgrade."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from esptool.targets import ROM_LIST


@dataclass(frozen=True)
class ChipDef:
    name: str  # "ESP32-S3"
    image_chip_id: int
    bootloader_offset: int
    flash_frequency: dict[str, int]  # "80m" -> header nibble


@cache
def all_chips() -> tuple[ChipDef, ...]:
    chips = []
    for rom in ROM_LIST:
        chip_id = getattr(rom, "IMAGE_CHIP_ID", None)
        if chip_id is None:  # ESP8266
            continue
        chips.append(
            ChipDef(
                name=rom.CHIP_NAME,
                image_chip_id=chip_id,
                bootloader_offset=rom.BOOTLOADER_FLASH_OFFSET,
                flash_frequency=dict(rom.FLASH_FREQUENCY),
            )
        )
    return tuple(chips)


def chip_by_image_id(chip_id: int) -> ChipDef | None:
    return next((c for c in all_chips() if c.image_chip_id == chip_id), None)


def chip_by_name(name: str) -> ChipDef | None:
    key = normalize_chip_name(name)
    return next((c for c in all_chips() if normalize_chip_name(c.name) == key), None)


def normalize_chip_name(name: str) -> str:
    """ "ESP32-S3", "esp32s3", "esp32_s3" -> "esp32s3"."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


# Flash size nibble in the image header (byte 3, high nibble).
FLASH_SIZE_CODES = {
    0x0: 1 << 20,
    0x1: 2 << 20,
    0x2: 4 << 20,
    0x3: 8 << 20,
    0x4: 16 << 20,
    0x5: 32 << 20,
    0x6: 64 << 20,
    0x7: 128 << 20,
}

FLASH_MODES = {0: "qio", 1: "qout", 2: "dio", 3: "dout"}


def parse_size(text: str) -> int | None:
    """Parse "4MB", "4M", "16MB", "512KB", "0x400000" into bytes."""
    t = text.strip().upper()
    if not t:
        return None
    try:
        if t.startswith("0X"):
            return int(t, 16)
        for suffix, mult in (("MB", 1 << 20), ("M", 1 << 20), ("KB", 1 << 10), ("K", 1 << 10)):
            if t.endswith(suffix):
                return int(float(t[: -len(suffix)]) * mult)
        return int(t)
    except ValueError:
        return None


def format_size(size: int) -> str:
    if size % (1 << 20) == 0:
        return f"{size >> 20}MB"
    if size % (1 << 10) == 0:
        return f"{size >> 10}KB"
    return f"{size}B"
