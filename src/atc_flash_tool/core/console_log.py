"""One log file per console session: `{COMNAME}-logs-{MAC}-{yyyymmdd-hhmmss}.txt` in the logs folder."""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

UNKNOWN_MAC = "UNKNOWN"
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f\s]+')


def clean(part: str) -> str:
    """Make a piece of a file name safe on Windows and Linux."""
    return _BAD.sub("_", part).strip("._") or "_"


def stamp_now() -> str:
    """Same time format the Nạp hàng loạt tab uses for its files."""
    return time.strftime("%Y%m%d-%H%M%S")


def log_name(port: str, mac: str | None, stamp: str) -> str:
    return f"{clean(port)}-logs-{clean(mac) if mac else UNKNOWN_MAC}-{stamp}.txt"


def _free_path(folder: Path, name: str, own: Path | None = None) -> Path:
    path = folder / name
    n = 2
    while path.exists() and path != own:
        path = folder / f"{Path(name).stem}-{n}{Path(name).suffix}"
        n += 1
    return path


class ConsoleLogFile:
    """Appends lines as `[HH:MM:SS.mmm] text`. The MAC is often unknown when the port is opened,
    so the file starts as `...-UNKNOWN-...` and is renamed by `set_mac`."""

    def __init__(self, folder: Path, port: str, mac: str | None = None, stamp: str | None = None):
        self.folder = Path(folder)
        self.port = port
        self.mac = mac
        self.stamp = stamp or stamp_now()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = _free_path(self.folder, log_name(port, mac, self.stamp))
        self._fh = None
        self._open()

    def _open(self) -> None:
        self._fh = open(self.path, "a", encoding="utf-8", newline="\n")

    def write_line(self, ts: float, text: str) -> None:
        if self._fh is None:
            return
        t = datetime.fromtimestamp(ts)
        self._fh.write(f"[{t:%H:%M:%S}.{t.microsecond // 1000:03d}] {text}\n")
        self._fh.flush()

    def set_mac(self, mac: str) -> bool:
        """Rename the file to carry the MAC. Returns False (file unchanged) if it was already known
        or the rename failed; logging then continues under the old name."""
        if self.mac or not mac:
            return False
        new = _free_path(self.folder, log_name(self.port, mac, self.stamp), own=self.path)
        self.close()
        try:
            self.path.rename(new)
        except OSError:
            self._open()
            return False
        self.path = new
        self.mac = mac
        self._open()
        return True

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None
