"""Read the header of an ESP32 firmware image (bootloader or app .bin)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .chips import FLASH_MODES, FLASH_SIZE_CODES, chip_by_image_id

IMAGE_MAGIC = 0xE9
HEADER_LEN = 24  # common header (8) + extended header (16)
SEGMENT_HEADER_LEN = 8
APP_DESC_MAGIC = 0xABCD5432


class ImageError(ValueError):
    pass


@dataclass(frozen=True)
class AppDescription:
    version: str
    project_name: str
    compile_time: str
    compile_date: str
    idf_version: str


@dataclass(frozen=True)
class ImageHeader:
    segments: int
    flash_mode: str | None
    flash_size: int | None
    flash_freq_code: int
    entry: int
    chip_id: int
    chip_name: str | None
    min_chip_rev_full: int
    max_chip_rev_full: int
    hash_appended: bool
    app_desc: AppDescription | None

    def flash_freq(self) -> str | None:
        chip = chip_by_image_id(self.chip_id)
        if chip is None:
            return None
        for name, code in chip.flash_frequency.items():
            if code == self.flash_freq_code:
                return name
        return None


def _cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def parse_image_header(data: bytes) -> ImageHeader:
    if len(data) < HEADER_LEN:
        raise ImageError("file quá ngắn, không phải ảnh firmware ESP")
    magic, segments, mode, size_freq, entry = struct.unpack_from("<BBBBI", data, 0)
    if magic != IMAGE_MAGIC:
        raise ImageError(f"sai magic byte 0x{magic:02X} (cần 0xE9)")
    (
        _wp_pin,
        _clk_q,
        _d_cs,
        _hd_wp,
        chip_id,
        _min_rev,
        min_rev_full,
        max_rev_full,
    ) = struct.unpack_from("<BBBBHBHH", data, 8)
    hash_appended = data[23] == 1
    chip = chip_by_image_id(chip_id)
    return ImageHeader(
        segments=segments,
        flash_mode=FLASH_MODES.get(mode),
        flash_size=FLASH_SIZE_CODES.get(size_freq >> 4),
        flash_freq_code=size_freq & 0x0F,
        entry=entry,
        chip_id=chip_id,
        chip_name=chip.name if chip else None,
        min_chip_rev_full=min_rev_full,
        max_chip_rev_full=max_rev_full,
        hash_appended=hash_appended,
        app_desc=_parse_app_desc(data),
    )


def _parse_app_desc(data: bytes) -> AppDescription | None:
    """esp_app_desc_t sits at the start of the first segment of an app image."""
    off = HEADER_LEN + SEGMENT_HEADER_LEN
    if len(data) < off + 256:
        return None
    (magic,) = struct.unpack_from("<I", data, off)
    if magic != APP_DESC_MAGIC:
        return None
    base = off + 16
    return AppDescription(
        version=_cstr(data[base : base + 32]),
        project_name=_cstr(data[base + 32 : base + 64]),
        compile_time=_cstr(data[base + 64 : base + 80]),
        compile_date=_cstr(data[base + 80 : base + 96]),
        idf_version=_cstr(data[base + 96 : base + 128]),
    )
