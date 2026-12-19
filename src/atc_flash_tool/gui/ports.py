"""Find COM ports that may hold an ESP32, and give each USB position a fixed station number."""

from __future__ import annotations

from dataclasses import dataclass

# VID:PID of USB-UART chips found on ESP32 boards (editable in settings)
DEFAULT_USB_IDS: dict[str, str] = {
    "10C4:EA60": "CP210x",
    "1A86:7523": "CH340",
    "1A86:55D4": "CH9102",
    "1A86:55D3": "CH343",
    "0403:6001": "FT232R",
    "0403:6010": "FT2232",
    "0403:6015": "FT231X",
    "303A:1001": "USB gốc ESP",
    "303A:0002": "USB-OTG ESP32-S2",
}


@dataclass(frozen=True)
class PortInfo:
    device: str  # COM7
    vid: int | None
    pid: int | None
    serial: str | None
    location: str | None  # USB position: stays the same for one hub socket
    description: str

    @property
    def usb_id(self) -> str | None:
        if self.vid is None or self.pid is None:
            return None
        return f"{self.vid:04X}:{self.pid:04X}"

    @property
    def station_key(self) -> str:
        """What ties a port to a station: the USB position when known.

        Native USB chips (303A:1001) get a new COM number per chip on Windows,
        but stay in the same hub socket.
        """
        if self.location:
            return f"loc:{self.location}"
        if self.serial:
            return f"sn:{self.serial}"
        return f"com:{self.device}"


def from_pyserial(p) -> PortInfo:
    return PortInfo(
        device=p.device,
        vid=p.vid,
        pid=p.pid,
        serial=p.serial_number,
        location=p.location,
        description=p.description or "",
    )


def list_ports() -> list[PortInfo]:
    from serial.tools import list_ports as lp

    return [from_pyserial(p) for p in lp.comports()]


def filter_ports(ports: list[PortInfo], usb_ids: dict[str, str], show_all: bool = False) -> list[PortInfo]:
    """Ports whose VID:PID is a known ESP32 USB chip (all USB ports with show_all)."""
    wanted = {k.upper() for k in usb_ids}
    if show_all:
        return [p for p in ports if p.vid is not None]
    return [p for p in ports if p.usb_id in wanted]


def usb_chip_name(port: PortInfo, usb_ids: dict[str, str]) -> str:
    if port.usb_id is None:
        return ""
    return usb_ids.get(port.usb_id, port.usb_id)


class StationRegistry:
    """Station number per USB position. Numbers are kept between runs, so
    "Trạm 3" is always the same hub socket; a new position gets the smallest free number."""

    def __init__(self, assigned: dict[str, int] | None = None):
        self.assigned: dict[str, int] = dict(assigned or {})

    def station_for(self, key: str) -> int:
        if key not in self.assigned:
            used = set(self.assigned.values())
            n = 1
            while n in used:
                n += 1
            self.assigned[key] = n
        return self.assigned[key]

    def reset(self) -> None:
        self.assigned.clear()
