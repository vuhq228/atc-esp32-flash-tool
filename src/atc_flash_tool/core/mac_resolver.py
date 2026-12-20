"""Work out a board's MAC address without talking to the chip (esptool would reset the board)."""

from __future__ import annotations

import re

_HEX12 = re.compile(r"^[0-9A-F]{12}$")
# "MAC: aa:bb:cc:dd:ee:ff", "mac address = AA-BB-...", "MAC AABBCCDDEEFF"
_IN_LOG = re.compile(
    r"\bMAC\b(?:\s*address)?[\s:=]*((?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}|[0-9A-Fa-f]{12})(?![0-9A-Za-z:\-])",
    re.IGNORECASE,
)
ESPRESSIF_NATIVE_USB_VID = 0x303A


def normalize_mac(text: str | None) -> str | None:
    """`aa:bb:cc:dd:ee:ff` -> `AABBCCDDEEFF`; None when it is not a MAC."""
    if not text:
        return None
    s = re.sub(r"[:\-\s]", "", text).upper()
    return s if _HEX12.match(s) and s != "0" * 12 and s != "F" * 12 else None


def mac_from_log_line(line: str) -> str | None:
    m = _IN_LOG.search(line)
    return normalize_mac(m.group(1)) if m else None


def mac_from_native_usb(vid: int | None, serial: str | None) -> str | None:
    """The built-in USB of ESP32-S3/C3/S2 reports the chip's MAC as its USB serial number."""
    if vid != ESPRESSIF_NATIVE_USB_VID:
        return None
    return normalize_mac(serial)


class MacResolver:
    """Order of trust: MAC remembered from a flash run > native USB serial number > a line of the boot log.

    `cache` maps a port's station key to the MAC the flash tab saw there; it is shared and not copied.
    """

    def __init__(self, cache: dict[str, str], key: str, vid: int | None = None, serial: str | None = None):
        self.cache = cache
        self.key = key
        self.mac: str | None = None
        self.source = ""
        self.update_from_start(vid, serial)

    def update_from_start(self, vid: int | None, serial: str | None) -> None:
        if (m := normalize_mac(self.cache.get(self.key))) is not None:
            self._set(m, "cache")
        elif (m := mac_from_native_usb(vid, serial)) is not None:
            self._set(m, "usb")

    def feed(self, line: str) -> str | None:
        """A boot-log line. Returns the MAC the first time one is found, else None."""
        if self.mac is not None:
            return None
        if (m := mac_from_log_line(line)) is not None:
            self._set(m, "log")
            return m
        return None

    def _set(self, mac: str, source: str) -> None:
        self.mac = mac
        self.source = source
