"""Read and write one serial port from a background thread (no Qt here, so it can be tested alone).

The Console tab opens one `SerialSession` per port. The session splits the byte stream into lines,
hands each line to `on_line`, and keeps trying to reopen the port when the board is unplugged or
resets its USB chip.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Protocol

DEFAULT_BAUD = 115200
RECONNECT_S = 1.0  # wait between attempts to reopen a lost port
PARTIAL_FLUSH_S = 0.5  # a line without "\n" (like a prompt) is shown after this much silence
RESET_PULSE_S = 0.1  # how long EN is held low by a reset


class SerialLike(Protocol):
    """The part of pyserial's Serial that the session uses."""

    baudrate: int
    dtr: bool
    rts: bool

    def read(self, size: int = 1) -> bytes: ...
    def write(self, data: bytes) -> int | None: ...
    def close(self) -> None: ...
    @property
    def in_waiting(self) -> int: ...


Opener = Callable[[str, int], SerialLike]


def open_serial(port: str, baud: int) -> SerialLike:
    """Open `port` with DTR and RTS low *before* opening, so the board is not pushed into download mode.

    (Windows drivers may still pulse the lines while opening; the board then just restarts.)
    """
    import serial

    ser = serial.serial_for_url(port, do_not_open=True)
    ser.baudrate = baud
    ser.timeout = 0.1
    ser.write_timeout = 2
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


def decode_line(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").rstrip("\r")


class LineSplitter:
    """Turns arbitrary byte chunks into complete lines, keeping a partial line until it is finished."""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> list[str]:
        self._buf += data
        *lines, self._buf = self._buf.split(b"\n")
        return [decode_line(x) for x in lines]

    def flush(self) -> str | None:
        """The unfinished line, if any (for a prompt that never ends with a newline)."""
        if not self._buf:
            return None
        text = decode_line(self._buf)
        self._buf = b""
        return text if text else None


class SerialSession:
    """One port. `on_line(timestamp, text)` and `on_state(state, detail)` are called from the reader thread.

    States: "open", "lost" (port went away, retrying) and "closed" (after `close()`).
    `resolve_port` may return the port's current name (a USB socket can get a new COM number);
    return None while the board is not plugged in.
    """

    def __init__(
        self,
        port: str,
        baud: int = DEFAULT_BAUD,
        on_line: Callable[[float, str], None] | None = None,
        on_state: Callable[[str, str], None] | None = None,
        opener: Opener = open_serial,
        resolve_port: Callable[[], str | None] | None = None,
        reconnect_s: float = RECONNECT_S,
    ):
        self.port = port
        self.baud = baud
        self._on_line = on_line or (lambda ts, text: None)
        self._on_state = on_state or (lambda state, detail: None)
        self._opener = opener
        self._resolve = resolve_port
        self._reconnect_s = reconnect_s
        self._ser: SerialLike | None = None
        self._lock = threading.Lock()  # guards _ser against close/write/baud from other threads
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = "closed"
        self.last_error = ""

    # ------------------------------------------------------------ control

    @property
    def state(self) -> str:
        return self._state

    def start(self) -> None:
        """Open the port. Raises OSError/SerialException when the first open fails (port busy, no permission)."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._ser = self._opener(self.port, self.baud)
        self._set_state("open", self.port)
        self._thread = threading.Thread(target=self._run, name=f"serial-{self.port}", daemon=True)
        self._thread.start()

    def close(self, timeout: float = 3.0) -> bool:
        """Stop reading and give the port back. True when the port is really free afterwards."""
        self._stop.set()
        t = self._thread
        if t and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                return False
        with self._lock:
            self._drop()
        self._set_state("closed", "")
        return True

    def write(self, data: bytes) -> bool:
        with self._lock:
            ser = self._ser
            if ser is None:
                return False
            try:
                ser.write(data)
            except Exception as e:
                self.last_error = str(e)
                return False
        return True

    def set_baud(self, baud: int) -> None:
        self.baud = baud
        with self._lock:
            if self._ser is not None:
                self._ser.baudrate = baud

    def reset_board(self, invert: bool = False) -> bool:
        """Pulse EN low through RTS with DTR kept low (GPIO0 high), so the board boots normally.

        `invert` swaps the levels for boards whose auto-reset circuit is wired the other way round.
        """
        idle, pulse = (True, False) if invert else (False, True)
        with self._lock:
            ser = self._ser
            if ser is None:
                return False
            try:
                ser.dtr = idle
                ser.rts = pulse
                time.sleep(RESET_PULSE_S)
                ser.rts = idle
            except Exception as e:
                self.last_error = str(e)
                return False
        return True

    # ------------------------------------------------------------ reader thread

    def _set_state(self, state: str, detail: str) -> None:
        self._state = state
        self._on_state(state, detail)

    def _drop(self) -> None:
        ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    def _emit(self, text: str) -> None:
        self._on_line(time.time(), text)

    def _run(self) -> None:
        splitter = LineSplitter()
        last_data = time.monotonic()
        while not self._stop.is_set():
            ser = self._ser
            if ser is None:
                if not self._reopen():
                    continue
                splitter = LineSplitter()
                continue
            try:
                data = ser.read(max(1, ser.in_waiting))
            except Exception as e:  # unplugged, or the USB chip reset
                self.last_error = str(e)
                for line in (splitter.flush(),):
                    if line:
                        self._emit(line)
                with self._lock:
                    self._drop()
                self._set_state("lost", self.last_error)
                continue
            now = time.monotonic()
            if data:
                last_data = now
                for line in splitter.feed(data):
                    self._emit(line)
            elif now - last_data >= PARTIAL_FLUSH_S:
                if (partial := splitter.flush()) is not None:
                    self._emit(partial)

    def _reopen(self) -> bool:
        """One attempt to get the port back; waits `reconnect_s` first."""
        if self._stop.wait(self._reconnect_s):
            return False
        port = self.port
        if self._resolve is not None:
            port = self._resolve() or ""
            if not port:
                return False
        try:
            ser = self._opener(port, self.baud)
        except Exception as e:
            self.last_error = str(e)
            return False
        with self._lock:
            if self._stop.is_set():
                try:
                    ser.close()
                except Exception:
                    pass
                return False
            self._ser = ser
        self.port = port
        self._set_state("open", port)
        return True
