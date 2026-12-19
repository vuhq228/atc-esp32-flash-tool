"""Arduino IDE specifics: FQBN, the Arduino15 data folder, bundled tools."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .chips import ChipDef, all_chips, normalize_chip_name

# Board ids whose chip cannot be guessed from the name.
_BOARD_CHIP_ALIASES = {
    "esp32da": "ESP32",
    "esp32wrover": "ESP32",
    "esp32wroverkit": "ESP32",
    "esp32picod4": "ESP32",
    "nodemcu32s": "ESP32",
}


@dataclass(frozen=True)
class Fqbn:
    vendor: str
    arch: str
    board: str
    options: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, text: str) -> Fqbn:
        parts = text.strip().split(":", 3)
        if len(parts) < 3:
            raise ValueError(f"FQBN không hợp lệ: {text!r}")
        options: dict[str, str] = {}
        if len(parts) == 4 and parts[3]:
            for item in parts[3].split(","):
                key, _, value = item.partition("=")
                options[key.strip()] = value.strip()
        return cls(vendor=parts[0], arch=parts[1], board=parts[2], options=options)

    def __str__(self) -> str:
        base = f"{self.vendor}:{self.arch}:{self.board}"
        if self.options:
            base += ":" + ",".join(f"{k}={v}" for k, v in self.options.items())
        return base


def chip_for_board(board_id: str) -> ChipDef | None:
    """Guess the chip family from an Arduino board id such as 'esp32s3' or 'XIAO_ESP32C3'."""
    # Saved copies of build folders get suffixes ("esp32s3,1,0released", "esp32s3-1.3.95"): keep the id part.
    key = normalize_chip_name(re.match(r"[A-Za-z0-9_]*", board_id).group(0))
    alias = _BOARD_CHIP_ALIASES.get(key)
    chips = all_chips()
    if alias:
        return next(c for c in chips if c.name == alias)
    # Longest chip name contained in the board id wins: "esp32s3" beats "esp32".
    best: ChipDef | None = None
    for chip in chips:
        name = normalize_chip_name(chip.name)
        if name in key and (best is None or len(name) > len(normalize_chip_name(best.name))):
            best = chip
    return best


def arduino15_candidates() -> list[Path]:
    """Places where Arduino IDE keeps its data folder (packages, tools)."""
    out: list[Path] = []
    env = os.environ.get("ARDUINO_DIRECTORIES_DATA")
    if env:
        out.append(Path(env))
    home = Path.home()
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            out.append(Path(local) / "Arduino15")
        out.append(home / "AppData" / "Local" / "Arduino15")
    elif sys.platform == "darwin":
        out.append(home / "Library" / "Arduino15")
    else:
        out.append(home / ".arduino15")
    return out


def _version_key(name: str) -> tuple:
    nums = re.findall(r"\d+", name.split("-", 1)[0])
    return tuple(int(n) for n in nums) or (0,)


def find_tool(tool: str, exe_names: list[str], roots: list[Path] | None = None) -> Path | None:
    """Find the newest packages/esp32/tools/<tool>/<version>/<exe> under Arduino15."""
    for root in roots if roots is not None else arduino15_candidates():
        base = root / "packages" / "esp32" / "tools" / tool
        if not base.is_dir():
            continue
        versions = sorted((d for d in base.iterdir() if d.is_dir()), key=lambda d: _version_key(d.name), reverse=True)
        for vdir in versions:
            for exe in exe_names:
                for candidate in (vdir / exe, *vdir.glob(f"*/{exe}")):
                    if candidate.is_file():
                        return candidate
    return None


def find_mklittlefs(roots: list[Path] | None = None) -> Path | None:
    return find_tool("mklittlefs", ["mklittlefs.exe", "mklittlefs"], roots)


def find_core_file(relative: str, roots: list[Path] | None = None) -> Path | None:
    """Find a file inside the newest installed esp32 core, e.g. 'tools/partitions/boot_app0.bin'."""
    for root in roots if roots is not None else arduino15_candidates():
        base = root / "packages" / "esp32" / "hardware" / "esp32"
        if not base.is_dir():
            continue
        for vdir in sorted(base.iterdir(), key=lambda d: _version_key(d.name), reverse=True):
            candidate = vdir / relative
            if candidate.is_file():
                return candidate
    return None
