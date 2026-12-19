"""Route esptool's log output into worker events instead of the console."""

from __future__ import annotations

import re

from esptool.logger import TemplateLogger, log

from .worker import Emit

_PROGRESS_PREFIX = re.compile(r"(writing|reading|erasing|verifying)", re.IGNORECASE)


class EventLogger(TemplateLogger):
    """esptool TemplateLogger that turns prints into "log" events and
    progress bars into "progress" events (at most one per whole percent)."""

    def __init__(self, emit: Emit):
        self.emit = emit
        self._last_percent: int | None = None

    def print(self, *args, **kwargs):
        text = kwargs.get("sep", " ").join(str(a) for a in args).strip()
        if text:
            self.emit({"event": "log", "text": text})

    def note(self, message: str):
        self.emit({"event": "log", "level": "note", "text": str(message)})

    def warning(self, message: str):
        self.emit({"event": "log", "level": "warning", "text": str(message)})

    def error(self, message: str):
        self.emit({"event": "log", "level": "error", "text": str(message)})

    def stage(self, finish: bool = False):
        self._last_percent = None

    def progress_bar(self, cur_iter, total_iters, prefix="", suffix="", bar_length=30):
        percent = int(100 * cur_iter / total_iters) if total_iters else 100
        if percent == self._last_percent:
            return
        self._last_percent = percent
        m = _PROGRESS_PREFIX.search(prefix or "")
        self.emit(
            {
                "event": "progress",
                "stage": m.group(1).lower() if m else "work",
                "percent": percent,
                "detail": f"{prefix.strip()} {suffix.strip()}".strip(),
            }
        )

    def set_verbosity(self, verbosity: str):
        pass


def install(emit: Emit) -> None:
    log.set_logger(EventLogger(emit))
