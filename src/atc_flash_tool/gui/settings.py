"""Application settings, kept as JSON in the user's profile."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from ..core.worker import DEFAULT_BAUDS
from .ports import DEFAULT_USB_IDS

APP_NAME = "ATC ESP32 Flash Tool"


def app_dir() -> Path:
    if env := os.environ.get("ATC_FLASH_TOOL_HOME"):
        return Path(env)
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / APP_NAME
    return Path.home() / ".config" / "atc-esp32-flash-tool"


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()


@dataclass
class Settings:
    bauds: list[int] = field(default_factory=lambda: list(DEFAULT_BAUDS))
    max_parallel: int = 20
    job_timeout_s: int = 600
    usb_ids: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_USB_IDS))
    show_all_ports: bool = False
    console_baud: int = 115200  # Console tab: baud rate for ports opened without a choice of their own
    console_bauds: dict[str, int] = field(default_factory=dict)  # station key -> baud chosen for that port
    console_max_lines: int = 5000  # lines kept on screen per port (the log file keeps everything)
    console_reset_invert: bool = False  # swap RTS/DTR levels for boards whose auto-reset is wired the other way
    macs: dict[str, str] = field(default_factory=dict)  # station key -> MAC last seen there (for Console log names)
    stations: dict[str, int] = field(default_factory=dict)
    last_package: str = ""
    last_sketch: str = ""
    package_out: str = ""
    dump_dir: str = ""
    mode: str = "update"
    log_dir: str = ""
    skip_done: bool = False  # “Bỏ qua board đã nạp”: MAC already OK in a results file
    # configuration lock: PBKDF2 of the password; locked survives restarts
    lock_salt: str = ""
    lock_hash: str = ""
    locked: bool = False
    # chip types ("VVVV:PPPP") this tool pinned with IgnoreHWSerNum; only these can be unpinned here
    pinned_by_tool: list[str] = field(default_factory=list)
    # per sketch folder: {"name", "psram", "keep_fs"} used last time
    package_presets: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        path = path or app_dir() / "settings.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        try:
            return cls(**{k: v for k, v in data.items() if k in known})
        except TypeError:
            return cls()

    def save(self, path: Path | None = None) -> None:
        path = path or app_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def log_folder(self) -> Path:
        if self.log_dir:
            return Path(self.log_dir)
        if os.environ.get("ATC_FLASH_TOOL_HOME"):
            return app_dir() / "logs"
        docs = Path.home() / "Documents"
        return (docs if docs.is_dir() else app_dir()) / APP_NAME / "logs"

    def set_password(self, password: str) -> None:
        self.lock_salt = os.urandom(16).hex()
        self.lock_hash = _hash(password, self.lock_salt)

    def check_password(self, password: str) -> bool:
        return bool(self.lock_hash) and hmac.compare_digest(_hash(password, self.lock_salt), self.lock_hash)

    def dump_folder(self) -> Path:
        return Path(self.dump_dir) if self.dump_dir else app_dir() / "dumps"
