"""State of one station (one board on one COM port), built from worker events.

Kept free of Qt so it can be tested on its own: the table model only reads it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

from ..core.chips import format_size

MAX_LOG_LINES = 2000
_WRITING_AT = re.compile(r"Writing .* at (0x[0-9a-fA-F]+)")

STAGE_LABEL = {
    "connect": "Kết nối",
    "info": "Đọc thông tin",
    "check_table": "So bảng phân vùng",
    "erase": "Đang xóa",
    "write": "Đang ghi",
    "verify": "Kiểm tra MD5",
    "read": "Đang đọc",
    "reset": "Reset",
}


class Status(StrEnum):
    IDLE = "idle"
    QUEUED = "queued"
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


STATUS_LABEL = {
    Status.IDLE: "",
    Status.QUEUED: "Đang chờ",
    Status.RUNNING: "Đang chạy",
    Status.OK: "OK",
    Status.ERROR: "LỖI",
    Status.SKIPPED: "Bỏ qua",
    Status.CANCELLED: "Đã dừng",
}


@dataclass
class StationState:
    status: Status = Status.IDLE
    stage: str | None = None
    percent: int | None = None  # None: stage without a progress bar (busy)
    chip: dict | None = None
    result: dict | None = None
    message: str = ""  # short text for the Kết quả column
    log: list[str] = field(default_factory=list)
    _regions: list[int] = field(default_factory=list)
    _region_offsets: list[int] = field(default_factory=list)
    _region_idx: int = 0
    _last_percent: int = -1

    # ------------------------------------------------------------ derived text

    @property
    def chip_text(self) -> str:
        return self.chip["description"] if self.chip else ""

    @property
    def mac(self) -> str:
        return self.chip["mac"] if self.chip else ""

    @property
    def flash_text(self) -> str:
        if not self.chip:
            return ""
        size = self.chip.get("flash_size")
        text = format_size(size) if size else "?"
        if self.chip.get("psram"):
            text += " + PSRAM"
        return text

    @property
    def progress_text(self) -> str:
        if self.status is not Status.RUNNING:
            return STATUS_LABEL[self.status] if self.status is not Status.OK else "Xong"
        label = STAGE_LABEL.get(self.stage or "", self.stage or "")
        return f"{label} {self.percent}%" if self.percent is not None else f"{label}..."

    # ------------------------------------------------------------ events

    def start(self, title: str) -> None:
        self.status = Status.RUNNING
        self.stage = None
        self.percent = None
        self.chip = None
        self.result = None
        self.message = ""
        self.log.clear()
        self._add_log(f"== {title}")

    def apply(self, ev: dict) -> None:
        kind = ev.get("event")
        if kind == "stage":
            self.stage = ev["stage"]
            self.percent = None
            self._last_percent = -1
            self._region_idx = 0
            regions = ev.get("regions", []) if self.stage == "write" else []
            self._regions = [r["size"] for r in regions]
            self._region_offsets = [r["offset"] for r in regions]
            extra = f" ({ev['baud']} baud)" if "baud" in ev else ""
            self._add_log(f"-- {STAGE_LABEL.get(self.stage, self.stage)}{extra}")
        elif kind == "progress":
            self._progress(int(ev.get("percent", 0)), ev.get("stage"))
        elif kind == "chip":
            self.chip = {k: v for k, v in ev.items() if k != "event"}
            self._add_log(f"   Chip {self.chip['description']}, MAC {self.chip['mac']}, flash {self.flash_text}")
        elif kind == "log":
            text = ev.get("text", "")
            m = _WRITING_AT.search(text)
            if m and self.stage == "write" and int(m.group(1), 16) in self._region_offsets:
                # esptool names each region before writing it: exact position in the combined bar
                self._region_idx = self._region_offsets.index(int(m.group(1), 16))
                self._last_percent = -1
            if text.strip(" ._") == "" and self.log and self.log[-1].startswith("   "):
                self.log[-1] += text.strip()  # connection attempt dots: one line, not one per dot
            else:
                self._add_log(f"   {text}")
        elif kind == "note":
            self._add_log(f"   {ev.get('text', '')}")
        elif kind in ("warning", "retry"):
            self._add_log(f"   [CẢNH BÁO] {ev.get('text', '')}")
        elif kind == "result":
            self.finish(ev)

    def finish(self, result: dict) -> None:
        self.result = {k: v for k, v in result.items() if k != "event"}
        if result.get("chip") and not self.chip:
            self.chip = result["chip"]
        self.percent = None
        if result.get("ok"):
            self.status = Status.OK
            self.message = f"OK ({result.get('seconds', 0)} s)"
            self._add_log(f"=> OK sau {result.get('seconds', 0)} s")
        elif result.get("skipped"):
            self.status = Status.SKIPPED
            self.message = result.get("error") or "đã nạp, bỏ qua"
            self._add_log(f"=> BỎ QUA: {self.message}")
        else:
            self.status = Status.ERROR
            self.message = result.get("error") or "lỗi không rõ"
            self._add_log(f"=> LỖI: {self.message}")
            if result.get("hint"):
                self._add_log(f"   Gợi ý: {result['hint']}")
        for w in result.get("warnings") or []:
            self._add_log(f"   [CẢNH BÁO] {w}")

    def cancel(self) -> None:
        self.status = Status.CANCELLED
        self.percent = None
        self.message = "Đã dừng giữa chừng"
        self._add_log("=> Đã dừng")

    @property
    def hint(self) -> str | None:
        return self.result.get("hint") if self.result else None

    # ------------------------------------------------------------ helpers

    def _progress(self, percent: int, sub: str | None) -> None:
        if self.stage == "write" and len(self._regions) > 1:
            # esptool reports each written region from 0 to 100 %: combine them by size
            # fallback when the "Writing ... at" line is missing: a new bar starts lower
            if percent < self._last_percent and self._region_idx < len(self._regions) - 1:
                self._region_idx += 1
            self._last_percent = percent
            total = sum(self._regions)
            done = sum(self._regions[: self._region_idx]) + self._regions[self._region_idx] * percent / 100
            self.percent = min(100, int(100 * done / total)) if total else percent
        else:
            self.percent = percent

    def _add_log(self, line: str) -> None:
        self.log.append(line)
        if len(self.log) > MAX_LOG_LINES:
            del self.log[: len(self.log) - MAX_LOG_LINES]
