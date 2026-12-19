"""Talk to one ESP chip through esptool's public API (esptool.cmds).

`EsptoolDevice` is the only module that touches esptool's loader objects, so
the worker logic can be tested with a fake device. A few ESPLoader methods it
uses (get_chip_description, get_chip_features, read_mac...) are not part of
esptool's public API, which is why esptool is pinned to one version.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

from .chips import parse_size


@dataclass
class ChipInfo:
    chip: str  # family, as in the package manifest: "ESP32-S3"
    description: str  # "ESP32-S3 (QFN56) (revision v0.2)"
    features: list[str]
    crystal_mhz: int | None
    mac: str
    flash_vendor: int | None
    flash_device: int | None
    flash_size: int | None  # bytes, from the flash chip's JEDEC id
    psram: str | None  # "Embedded PSRAM 8MB (AP_3v3)", None when the chip reports none
    psram_detectable: bool  # False on ESP32, where external PSRAM is invisible to the ROM
    flash_encryption: bool
    secure_boot: bool
    extra: dict = field(default_factory=dict)


class Device(Protocol):
    def connect(self, port: str, baud: int) -> None: ...
    def info(self) -> ChipInfo: ...
    def erase_all(self) -> None: ...
    def erase_region(self, offset: int, size: int) -> None: ...
    def write(self, regions: list[tuple[int, bytes]]) -> None: ...
    def read(self, offset: int, size: int) -> bytes: ...
    def md5(self, offset: int, size: int) -> str: ...
    def reset(self) -> None: ...
    def close(self) -> None: ...


class EsptoolDevice:
    """Real chip on a serial port."""

    def __init__(self, connect_attempts: int = 3):
        self.connect_attempts = connect_attempts
        self.esp = None

    def connect(self, port: str, baud: int) -> None:
        from esptool.cmds import attach_flash, detect_chip, run_stub

        esp = detect_chip(port, connect_attempts=self.connect_attempts)
        try:
            esp = run_stub(esp)
            if baud and baud != esp.ESP_ROM_BAUD:
                esp.change_baud(baud)
            attach_flash(esp)
        except Exception:
            esp._port.close()
            raise
        self.esp = esp

    def info(self) -> ChipInfo:
        from esptool.cmds import _get_flash_info

        esp = self.esp
        features = list(esp.get_chip_features())
        psram = next((f for f in features if "PSRAM" in f), None)
        vendor, device, size_text = _get_flash_info(esp)
        mac = esp.read_mac("BASE_MAC")
        try:
            crystal = int(esp.get_crystal_freq())
        except Exception:
            crystal = None
        return ChipInfo(
            chip=esp.CHIP_NAME,
            description=esp.get_chip_description(),
            features=features,
            crystal_mhz=crystal,
            mac=":".join(f"{b:02X}" for b in mac),
            flash_vendor=vendor,
            flash_device=device,
            flash_size=parse_size(size_text) if size_text else None,
            psram=psram,
            psram_detectable=esp.CHIP_NAME != "ESP32",
            flash_encryption=bool(esp.get_flash_encryption_enabled()),
            secure_boot=bool(esp.get_secure_boot_enabled()),
        )

    def erase_all(self) -> None:
        from esptool.cmds import erase_flash

        erase_flash(self.esp)

    def erase_region(self, offset: int, size: int) -> None:
        from esptool.cmds import erase_region

        erase_region(self.esp, offset, size)

    def write(self, regions: list[tuple[int, bytes]]) -> None:
        from esptool.cmds import write_flash

        # flash params are already right in the package's bootloader header
        write_flash(self.esp, regions, flash_mode="keep", flash_freq="keep", flash_size="keep")

    def read(self, offset: int, size: int) -> bytes:
        # The stub checks an MD5 of every read before returning it.
        return self.esp.read_flash(offset, size)

    def md5(self, offset: int, size: int) -> str:
        """MD5 of a flash region, computed on the chip (fast, nothing is transferred)."""
        return self.esp.flash_md5sum(offset, size)

    def reset(self) -> None:
        from esptool.cmds import reset_chip

        reset_chip(self.esp, "hard-reset")

    def close(self) -> None:
        if self.esp is not None:
            try:
                self.esp._port.close()
            finally:
                self.esp = None
                time.sleep(0.05)
