"""Printer port list ("Add printer" > existing port): remove COMn: entries of COM numbers no device uses.

The print spooler keeps one value per port (COM17:, LPT1:, FILE:, USB001 ...) under
HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Ports. Windows adds COMn: whenever it hands out a COM
number and never removes it, so the list grows with every board plugged into a new socket.
Only COMn: entries are touched, and never one a printer uses or a COM number still in use.
"""

from __future__ import annotations

import re
import subprocess
import sys

from .comports import _powershell

PORTS_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Ports"
_COM_ENTRY = re.compile(r"^COM(\d+):$", re.IGNORECASE)
ALWAYS_KEEP = frozenset(range(1, 5))  # COM1-COM4 are the default names Windows expects


def com_number(entry: str) -> int | None:
    m = _COM_ENTRY.match(entry.strip())
    return int(m.group(1)) if m else None


def list_entries() -> list[str]:
    """Every value name of the spooler's Ports key (Windows only)."""
    if sys.platform != "win32":
        raise RuntimeError("chỉ chạy trên Windows")
    import winreg

    names = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PORTS_KEY) as k:
        for i in range(winreg.QueryInfoKey(k)[1]):
            names.append(winreg.EnumValue(k, i)[0])
    return names


def printer_ports() -> set[str]:
    """Port names that an installed printer uses (upper case, e.g. 'COM5:')."""
    out = _powershell(
        "$ErrorActionPreference = 'Stop'; "
        "ConvertTo-Json -InputObject @(Get-Printer | ForEach-Object { $_.PortName }) -Compress"
    ).strip()
    if not out:  # an unreadable answer must not look like "no printer uses a COM port"
        raise RuntimeError("Windows trả về danh sách máy in rỗng")
    import json

    data = json.loads(out)
    names: set[str] = set()
    for x in [data] if isinstance(data, str) else data:
        names.update(part.strip().upper() for part in str(x).split(",") if part.strip())  # "COM5:,COM6:"
    return names


def stale_entries(entries: list[str], numbers_in_use: set[int], used_by_printers: set[str]) -> list[str]:
    """COMn: entries nobody needs: number not in use, not COM1-4, no printer on the port."""
    out = []
    for e in entries:
        n = com_number(e)
        if n is None or n in numbers_in_use or n in ALWAYS_KEEP or e.upper() in used_by_printers:
            continue
        out.append(e)
    return sorted(out, key=lambda e: com_number(e) or 0)


def numbers_in_use() -> set[int]:
    """COM numbers Windows still holds for any device (plugged in or hidden) or in its number database."""
    from . import comports

    used = {d.com_number for d in comports.list_com_devices() if d.com_number}
    return used | comports.read_comdb()


def find_stale() -> tuple[list[str], list[str]]:
    """(all entries, stale COMn: entries)."""
    entries = list_entries()
    return entries, stale_entries(entries, numbers_in_use(), printer_ports())


def summary_text(entries: list[str], stale: list[str]) -> str:
    coms = [e for e in entries if com_number(e) is not None]
    return (
        f"Danh sách cổng của Add Printer: {len(entries)} mục, trong đó {len(coms)} cổng COM; "
        f"{len(stale)} cổng COM không còn thiết bị."
    )


def clean(requested: list[str] | None = None) -> list[dict]:
    """Delete stale COMn: entries (needs admin), then restart the print spooler so the list is rebuilt.

    The stale set is worked out again here; a requested name that is no longer stale is skipped.
    """
    import winreg

    try:
        _entries, stale = find_stale()
    except Exception as e:
        return [{"ok": False, "error": f"không đọc được danh sách: {e}"}]
    wanted = set(stale) if requested is None else {r for r in requested if r in stale}
    results = [
        {"entry": r, "ok": False, "skipped": True, "error": "không còn là mục thừa, không xóa"}
        for r in (requested or [])
        if r not in stale
    ]
    removed = 0
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PORTS_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for e in sorted(wanted, key=lambda e: com_number(e) or 0):
            try:
                winreg.DeleteValue(k, e)
                results.append({"entry": e, "ok": True})
                removed += 1
            except OSError as err:
                results.append({"entry": e, "ok": False, "error": str(err)})
    if removed:
        results.append(_restart_spooler())
    return results


def _restart_spooler() -> dict:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Restart-Service -Name Spooler -Force"],
        capture_output=True,
        timeout=120,
        creationflags=flags,
    )
    err = proc.stderr.decode("utf-8", errors="replace").strip()
    return {"action": "restart-spooler", "ok": proc.returncode == 0, **({"error": err} if err else {})}
