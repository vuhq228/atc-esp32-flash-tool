"""ANSI escape sequences in serial logs (ESP-IDF colours its log lines: ESC[0;32mI (123) ...ESC[0m)."""

from __future__ import annotations

import re

_CSI = re.compile(r"\x1b\[([0-9;?]*)([ -/]*[@-~])")
_OTHER_ESC = re.compile(r"\x1b[@-Z\\-_]")

# SGR foreground colours, tuned for a black background
COLORS = {
    30: "#8a8a8a",
    31: "#ff6b6b",
    32: "#6fd36f",
    33: "#e5c07b",
    34: "#6cb6ff",
    35: "#d68cf0",
    36: "#56d4dd",
    37: "#d4d4d4",
    90: "#7f7f7f",
    91: "#ff8a8a",
    92: "#8ff08f",
    93: "#f0d58f",
    94: "#8fc8ff",
    95: "#e3a8f7",
    96: "#7fe3ea",
    97: "#ffffff",
}


def strip_ansi(text: str) -> str:
    """The text without escape sequences (what goes into the log file and the MAC search)."""
    return _OTHER_ESC.sub("", _CSI.sub("", text))


def segments(text: str) -> list[tuple[str, str | None]]:
    """Split into (plain text, colour or None); only SGR colour codes change the colour."""
    out: list[tuple[str, str | None]] = []
    color: str | None = None
    pos = 0
    for m in _CSI.finditer(text):
        if m.start() > pos:
            out.append((text[pos : m.start()], color))
        pos = m.end()
        if m.group(2) != "m":
            continue
        for code in (int(x) for x in m.group(1).split(";") if x.isdigit()) if m.group(1) else (0,):
            if code == 0 or code == 39:
                color = None
            elif code in COLORS:
                color = COLORS[code]
    if pos < len(text):
        out.append((text[pos:], color))
    return [(strip_ansi(t), c) for t, c in out if strip_ansi(t)]
