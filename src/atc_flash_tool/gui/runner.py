"""Start one worker process per COM port and turn its JSON lines into Qt signals."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from ..core.worker import Job


def worker_command(job: Job) -> list[str]:
    """Program and arguments for one job: the same exe (or Python) with the `worker` command."""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "worker"]
    else:
        cmd = [sys.executable, "-m", "atc_flash_tool", "worker"]
    cmd += ["--port", job.port, "--mode", job.mode.value]
    if job.package:
        cmd += ["--package", str(job.package)]
    if job.output:
        cmd += ["--output", str(job.output)]
    for b in job.bauds:
        cmd += ["--baud", str(b)]
    if not job.reset_after:
        cmd.append("--no-reset")
    if job.skip_macs:
        cmd += ["--skip-macs", str(skip_file)] if (skip_file := _skip_file(job.skip_macs)) else []
    return cmd


def _skip_file(macs: frozenset[str]) -> Path | None:
    """MAC list for the worker, in a file: 1000 boards would not fit on a command line."""
    import hashlib
    import tempfile

    text = "\n".join(sorted(macs))
    path = Path(tempfile.gettempdir()) / f"atc-flash-skip-{hashlib.sha1(text.encode()).hexdigest()[:12]}.txt"
    try:
        if not path.exists():
            path.write_text(text, encoding="utf-8")
    except OSError:
        return None
    return path


class WorkerProcess(QObject):
    """One running job. Emits `event` for each JSON line and `done` exactly once with the result."""

    event = Signal(dict)
    done = Signal(dict)

    def __init__(self, job: Job, timeout_s: int = 600, parent: QObject | None = None, command: list[str] | None = None):
        super().__init__(parent)
        self.job = job
        self._cmd = command or worker_command(job)
        self._buf = b""
        self._stderr: list[str] = []
        self._result: dict | None = None
        self._finished = False
        self._cancelled = False
        self._timed_out = False
        self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUNBUFFERED", "1")
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self._read_stdout)
        self.proc.readyReadStandardError.connect(self._read_stderr)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_error)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._timeout_ms = max(1, timeout_s) * 1000

    def start(self) -> None:
        self.proc.start(self._cmd[0], self._cmd[1:])
        self._timer.start(self._timeout_ms)

    def cancel(self) -> None:
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self._cancelled = True
            self.proc.kill()

    @property
    def running(self) -> bool:
        return not self._finished

    # ------------------------------------------------------------ process io

    def _read_stdout(self) -> None:
        self._buf += bytes(self.proc.readAllStandardOutput().data())
        *lines, self._buf = self._buf.split(b"\n")
        for raw in lines:
            self._line(raw)

    def _line(self, raw: bytes) -> None:
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return
        try:
            ev = json.loads(text)
        except ValueError:
            ev = None
        if not isinstance(ev, dict) or "event" not in ev:
            ev = {"event": "log", "text": text}
        if ev["event"] == "result":
            self._result = ev
            return  # sent with `done`
        self.event.emit(ev)

    def _read_stderr(self) -> None:
        text = bytes(self.proc.readAllStandardError().data()).decode("utf-8", errors="replace")
        for line in text.splitlines():
            if line.strip():
                self._stderr.append(line.rstrip())
                self.event.emit({"event": "log", "text": line.rstrip()})

    def _on_timeout(self) -> None:
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self._timed_out = True
            self.proc.kill()

    def _on_error(self, err: QProcess.ProcessError) -> None:
        if err == QProcess.ProcessError.FailedToStart:
            self._finish({"ok": False, "error": f"không chạy được worker: {self.proc.errorString()}"})

    def _on_finished(self, exit_code: int, _status) -> None:
        if self._buf:
            self._line(self._buf)
            self._buf = b""
        if self._result is not None and not (self._cancelled or self._timed_out):
            self._finish(self._result)
        elif self._cancelled:
            self._finish({"ok": False, "cancelled": True, "error": "đã dừng"})
        elif self._timed_out:
            self._finish(
                {
                    "ok": False,
                    "error": f"quá {self._timeout_ms // 1000} giây, đã dừng worker",
                    "hint": "Board treo hoặc mất kết nối: rút ra cắm lại rồi chạy lại.",
                }
            )
        else:
            tail = self._stderr[-1] if self._stderr else f"mã thoát {exit_code}"
            self._finish({"ok": False, "error": f"worker dừng bất thường: {tail}"})

    def _finish(self, result: dict) -> None:
        if self._finished:
            return
        self._finished = True
        self._timer.stop()
        result.setdefault("port", self.job.port)
        result.setdefault("mode", self.job.mode.value)
        self.done.emit(result)


def output_path(folder: Path, station: int, port: str, stamp: str) -> Path:
    return folder / f"tram{station:02d}_{port.replace('/', '_')}_{stamp}.bin"
