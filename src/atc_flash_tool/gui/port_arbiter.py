"""Who may use a serial port right now: nobody, the Console tab, or a flash job.

Windows lets only one program open a port, so the Console tab and the esptool worker must take turns.
Ports are identified by `PortInfo.station_key` (the USB position), which survives a COM number change.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

CONSOLE = "console"
FLASH = "flash"


class PortArbiter(QObject):
    changed = Signal(str)  # a port key whose owner changed (the Console tab redraws its lock icons)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._owners: dict[str, str] = {}
        # Set by the Console tab: asks the operator "Đóng console để nạp?" and, if yes, closes the session.
        # Returns True when the port is free afterwards.
        self.console_closer: Callable[[str], bool] | None = None

    def owner(self, key: str) -> str | None:
        return self._owners.get(key)

    def console_ports(self) -> list[str]:
        return [k for k, o in self._owners.items() if o == CONSOLE]

    def any_console(self) -> bool:
        return CONSOLE in self._owners.values()

    def acquire_console(self, key: str) -> str | None:
        """None when the Console may open the port, else the reason why not."""
        cur = self._owners.get(key)
        if cur == FLASH:
            return "Cổng đang được nạp flash (tab Nạp hàng loạt)."
        self._set(key, CONSOLE)
        return None

    def acquire_flash(self, key: str) -> str | None:
        """None when a flash job may open the port, else the reason why not (shown on the station)."""
        cur = self._owners.get(key)
        if cur == CONSOLE:
            closed = self.console_closer(key) if self.console_closer else False
            if not closed or self._owners.get(key) == CONSOLE:
                return "Cổng đang được console dùng: đã từ chối đóng console."
        self._set(key, FLASH)
        return None

    def release(self, key: str, owner: str) -> None:
        """Give the port back. Ignored when `owner` does not hold it (so a refused job can call it safely)."""
        if self._owners.get(key) == owner:
            del self._owners[key]
            self.changed.emit(key)

    def _set(self, key: str, owner: str) -> None:
        if self._owners.get(key) != owner:
            self._owners[key] = owner
            self.changed.emit(key)
