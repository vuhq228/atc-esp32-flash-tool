"""A stand-in for pyserial's Serial, shared by the Console tests."""

from __future__ import annotations

import threading
import time


class FakeSerial:
    def __init__(self, port="COM9", baud=115200):
        self.port = port
        self.baudrate = baud
        self.dtr = False
        self.rts = False
        self.written = b""
        self.closed = False
        self.levels: list[tuple[bool, bool]] = []
        self._rx = bytearray()
        self._lock = threading.Lock()
        self.fail_reads = False

    def feed(self, data: bytes) -> None:
        with self._lock:
            self._rx += data

    @property
    def in_waiting(self) -> int:
        return len(self._rx)

    def read(self, size=1) -> bytes:
        if self.fail_reads:
            raise OSError("device disconnected")
        with self._lock:
            out, self._rx = bytes(self._rx[:size]), self._rx[size:]
        if not out:
            time.sleep(0.01)
        return out

    def write(self, data: bytes) -> int:
        self.written += data
        return len(data)

    def close(self) -> None:
        self.closed = True


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()
