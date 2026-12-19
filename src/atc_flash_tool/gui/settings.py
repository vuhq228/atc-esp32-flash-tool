"""Application settings, kept as JSON in the user's profile."""

from __future__ import annotations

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


@dataclass
class Settings:
    bauds: list[int] = field(default_factory=lambda: list(DEFAULT_BAUDS))
    max_parallel: int = 20
    job_timeout_s: int = 600
    usb_ids: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_USB_IDS))
    show_all_ports: bool = False
    stations: dict[str, int] = field(default_factory=dict)
    last_package: str = ""
    last_sketch: str = ""
    package_out: str = ""
    dump_dir: str = ""
    mode: str = "update"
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

    def dump_folder(self) -> Path:
        return Path(self.dump_dir) if self.dump_dir else app_dir() / "dumps"
