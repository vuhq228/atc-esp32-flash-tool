"""COM ports Windows keeps: list them, remove hidden ones, pin COM numbers to USB sockets.

Windows creates a new device, and claims a new COM number, for every USB-UART
chip with its own serial number (CH343, CH9102, native USB of ESP32-S3/C3...).
Boards unplugged long ago stay as hidden devices and keep their COM number.

Reading is done without admin rights. Changing anything (removing devices,
releasing COM numbers, setting IgnoreHWSerNum) runs in a separate elevated
process: the same program with the `com-clean` / `com-pin` command.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field

USBFLAGS = r"SYSTEM\CurrentControlSet\Control\usbflags"
COM_ARBITER = r"SYSTEM\CurrentControlSet\Control\COM Name Arbiter"

_VID_PID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})(?:&REV_([0-9A-F]{4}))?", re.IGNORECASE)
_COM = re.compile(r"\bCOM(\d+)\b", re.IGNORECASE)


@dataclass
class ComDevice:
    instance_id: str  # USB\VID_1A86&PID_55D3\5AB2012345
    name: str  # "USB-Enhanced-SERIAL CH343 (COM44)"
    present: bool
    port: str | None = None  # COM44
    vid: str | None = None  # "1A86"
    pid: str | None = None
    rev: str | None = None  # bcdDevice, from the hardware ids: "0445"
    serial: str | None = None  # None when Windows made the id from the USB socket
    location: str | None = None
    hardware_ids: list[str] = field(default_factory=list)
    child_prefix: str | None = None  # composite child (MI_xx): ParentIdPrefix shared with the parent device
    parent_id: str | None = None  # composite parent: USB\\VID_303A&PID_1001\\<serial>

    @property
    def usb_id(self) -> str | None:
        return f"{self.vid}:{self.pid}" if self.vid and self.pid else None

    @property
    def is_usb(self) -> bool:
        return self.instance_id.upper().startswith("USB\\")

    @property
    def com_number(self) -> int | None:
        m = _COM.search(self.port or "")
        return int(m.group(1)) if m else None


def parse_device(raw: dict) -> ComDevice:
    """One entry of the PowerShell listing (see `_PS_LIST`) -> ComDevice."""
    instance = raw.get("InstanceId") or ""
    hwids = raw.get("HardwareIds") or []
    if isinstance(hwids, str):
        hwids = [hwids]
    vid = pid = rev = None
    for text in [*hwids, instance]:
        m = _VID_PID.search(text)
        if m:
            vid, pid = m.group(1).upper(), m.group(2).upper()
            rev = rev or (m.group(3).upper() if m.group(3) else None)
            if rev:
                break
    port = raw.get("PortName")
    if not port:
        m = _COM.search(raw.get("FriendlyName") or "")
        port = f"COM{m.group(1)}" if m else None
    parts = instance.split("\\")
    serial = None
    if instance.upper().startswith("USB\\") and len(parts) >= 3 and "&" not in parts[2]:
        serial = parts[2]  # Windows ids made from the socket look like 5&2a1b3c&0&3
    child_prefix = None
    if len(parts) >= 3 and "&MI_" in parts[1].upper():
        child_prefix = parts[2].rsplit("&", 1)[0]  # 7&2a1b3c&0&0000 -> 7&2a1b3c&0
    return ComDevice(
        child_prefix=child_prefix,
        instance_id=instance,
        name=raw.get("FriendlyName") or "",
        present=bool(raw.get("Present")),
        port=port,
        vid=vid,
        pid=pid,
        rev=rev,
        serial=serial,
        location=raw.get("Location") or None,
        hardware_ids=list(hwids),
    )


# Get-PnpDevice lists hidden devices too; PortName comes from the device's registry key.
_PS_LIST = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$out = @(Get-PnpDevice -Class Ports | ForEach-Object {
  $id = $_.InstanceId
  $port = (Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Enum\$id\Device Parameters" -Name PortName).PortName
  [pscustomobject]@{
    InstanceId = $id; FriendlyName = $_.FriendlyName; Present = [bool]$_.Present;
    HardwareIds = @($_.HardwareID); PortName = $port
  }
})
ConvertTo-Json -InputObject $out -Depth 3 -Compress
"""


def _powershell(script: str, timeout: float = 60) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        timeout=timeout,
        creationflags=flags,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace").strip() or f"PowerShell lỗi {proc.returncode}")
    return proc.stdout.decode("utf-8-sig", errors="replace")


def list_com_devices() -> list[ComDevice]:
    """Every Ports-class device Windows knows, plugged in or hidden (Windows only)."""
    if sys.platform != "win32":
        raise RuntimeError("chỉ chạy trên Windows")
    text = _powershell(_PS_LIST).strip()
    data = json.loads(text) if text else []
    if isinstance(data, dict):
        data = [data]
    devices = [parse_device(d) for d in data]
    attach_parents(devices)
    return devices


def attach_parents(devices: list[ComDevice], parents: list[tuple[str, str]] | None = None) -> None:
    """Composite devices (native USB of ESP chips: serial port + JTAG) keep the board serial on the parent.

    Match each MI_xx child to its parent through ParentIdPrefix, so the child gets the serial and the parent id.
    """
    if parents is None:
        parents = _usb_parents({(d.vid, d.pid) for d in devices if d.child_prefix and d.vid and d.pid})
    by_prefix = {prefix.lower(): parent_id for parent_id, prefix in parents}
    for d in devices:
        parent_id = by_prefix.get((d.child_prefix or "").lower())
        if parent_id:
            d.parent_id = parent_id
            last = parent_id.split("\\")[2]
            if "&" not in last:
                d.serial = last


def _usb_parents(types: set[tuple]) -> list[tuple[str, str]]:
    """(parent InstanceId, ParentIdPrefix) of every stored USB device of the given VID/PID types (Windows only)."""
    if sys.platform != "win32" or not types:
        return []
    import winreg

    out = []
    for vid, pid in types:
        key_name = f"VID_{vid}&PID_{pid}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Enum\USB\{key_name}") as k:
                n = winreg.QueryInfoKey(k)[0]
                for i in range(n):
                    sub = winreg.EnumKey(k, i)
                    try:
                        with winreg.OpenKey(k, sub) as sk:
                            prefix, _ = winreg.QueryValueEx(sk, "ParentIdPrefix")
                    except OSError:
                        continue
                    out.append((f"USB\\{key_name}\\{sub}", str(prefix)))
        except OSError:
            continue
    return out


# ---------------------------------------------------------------- COM number database


def comdb_bits(raw: bytes) -> set[int]:
    """COM numbers marked in use in the ComDB bitmap (bit 0 of byte 0 = COM1)."""
    used = set()
    for i, byte in enumerate(raw):
        for b in range(8):
            if byte & (1 << b):
                used.add(i * 8 + b + 1)
    return used


def read_comdb() -> set[int]:
    """COM numbers Windows has reserved (read from the registry, no admin needed)."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, COM_ARBITER) as key:
        raw, _ = winreg.QueryValueEx(key, "ComDB")
    return comdb_bits(bytes(raw))


# ---------------------------------------------------------------- cleanup plan


@dataclass
class Summary:
    total: int
    present: int
    hidden: int
    hidden_by_chip: dict[str, int]
    reserved: list[int]  # COM numbers in ComDB
    orphan_numbers: list[int]  # reserved but no device (plugged or hidden) uses them

    def text(self, usb_names: dict[str, str]) -> str:
        chips = ", ".join(
            f"{n} {usb_names.get(k, k)}" for k, n in sorted(self.hidden_by_chip.items(), key=lambda x: -x[1])
        )
        top = f"COM{max(self.reserved)}" if self.reserved else "?"
        return (
            f"{self.total} cổng: {self.present} đang cắm, {self.hidden} ẩn"
            + (f" ({chips})" if chips else "")
            + f". Số COM cao nhất đang giữ: {top}."
        )


def summarize(devices: list[ComDevice], reserved: set[int]) -> Summary:
    hidden = [d for d in devices if not d.present]
    by_chip: dict[str, int] = {}
    for d in hidden:
        key = d.usb_id or "khác"
        by_chip[key] = by_chip.get(key, 0) + 1
    used = {d.com_number for d in devices if d.com_number}
    return Summary(
        total=len(devices),
        present=len(devices) - len(hidden),
        hidden=len(hidden),
        hidden_by_chip=by_chip,
        reserved=sorted(reserved),
        orphan_numbers=sorted(n for n in reserved if n not in used),
    )


def is_pinned_socket_slot(d: ComDevice, pins: set[str]) -> bool:
    """A hidden port of a pinned chip type with no serial: the COM number Windows keeps for an empty USB socket."""
    return bool(d.is_usb and d.usb_id in pins and not d.serial)


def cleanup_candidates(
    devices: list[ComDevice], usb_ids: dict[str, str], pins: set[str] | None = None
) -> list[tuple[ComDevice, bool]]:
    """Hidden ports with a pre-ticked flag: ticked only for USB chips in the tool's VID:PID list.

    Plugged-in ports are never offered. Others (Bluetooth, modems, unknown USB) are listed
    unticked, last, so they are removed only when someone ticks them by hand.
    Of a pinned chip type, the numbers of empty sockets are unticked too: removing them makes Windows forget them.
    """
    wanted = {k.upper() for k in usb_ids}
    hidden = [d for d in devices if not d.present]
    pins = {p.upper() for p in pins or ()}
    ours = [d for d in hidden if d.is_usb and d.usb_id in wanted and not is_pinned_socket_slot(d, pins)]
    others = [d for d in hidden if d not in ours]
    key = lambda d: (d.com_number or 10_000, d.instance_id)  # noqa: E731
    return [(d, True) for d in sorted(ours, key=key)] + [(d, False) for d in sorted(others, key=key)]


def releasable_numbers(removed: list[ComDevice], remaining: list[ComDevice]) -> list[int]:
    """COM numbers of removed devices that no remaining device (plugged or hidden) uses."""
    still = {d.com_number for d in remaining if d.com_number}
    return sorted({d.com_number for d in removed if d.com_number and d.com_number not in still})


# ---------------------------------------------------------------- pinning (IgnoreHWSerNum)

PIN_PREFIX = "IgnoreHWSerNum"


def pin_name(vid: str, pid: str) -> str:
    """usbflags value that makes Windows ignore the serial number of one chip type (VID+PID, any revision)."""
    return f"{PIN_PREFIX}{vid.upper()}{pid.upper()}"


# chip types whose boards carry their own USB serial number: always offered for pinning, even with no port stored
SERIAL_CHIPS = frozenset({"1A86:55D3", "1A86:55D4", "303A:1001"})


def pin_targets(devices: list[ComDevice], usb_ids: dict[str, str]) -> dict[str, dict]:
    """Chip types in the tool's list seen on this PC whose boards carry their own serial number.

    Key: "VVVV:PPPP". Chips without a serial (CH340) already keep their COM number per socket.
    """
    wanted = {k.upper() for k in usb_ids}
    out: dict[str, dict] = {}
    for d in devices:
        if not (d.is_usb and d.usb_id in wanted):
            continue
        t = out.setdefault(d.usb_id, {"vid": d.vid, "pid": d.pid, "with_serial": 0, "ports": 0})
        t["ports"] += 1
        if d.serial:
            t["with_serial"] += 1
    targets = {k: v for k, v in out.items() if v["with_serial"]}
    for usb_id in sorted(SERIAL_CHIPS & wanted):
        if usb_id not in targets:
            vid, pid = usb_id.split(":")
            targets[usb_id] = {"vid": vid, "pid": pid, "with_serial": 0, "ports": 0}
    return targets


def read_pins() -> set[str]:
    """Chip types ("VVVV:PPPP") pinned on this PC: IgnoreHWSerNumVVVVPPPP = 01 on the usbflags key,
    or a VVVVPPPPRRRR subkey with IgnoreHWSerNum = 01 (both forms are honoured by Windows)."""
    import winreg

    pins: set[str] = set()
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, USBFLAGS)
    except OSError:
        return pins
    with root:
        i = 0
        while True:
            try:
                name, value, _ = winreg.EnumValue(root, i)
            except OSError:
                break
            i += 1
            ids = name[len(PIN_PREFIX) :]
            if name.upper().startswith(PIN_PREFIX.upper()) and len(ids) == 8 and _is_one(value):
                pins.add(f"{ids[:4].upper()}:{ids[4:].upper()}")
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, sub) as k:
                    value, _ = winreg.QueryValueEx(k, PIN_PREFIX)
            except OSError:
                continue
            if len(sub) == 12 and _is_one(value):
                pins.add(f"{sub[:4].upper()}:{sub[4:8].upper()}")
    return pins


def _is_one(value) -> bool:
    if isinstance(value, bytes | bytearray):
        return value[:1] == b"\x01"
    return value == 1


def set_pins(add: list[str], remove: list[str]) -> list[dict]:
    """Write or delete IgnoreHWSerNumVVVVPPPP values (needs admin). Items are "VVVV:PPPP"."""
    import winreg

    results = []
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, USBFLAGS, 0, winreg.KEY_SET_VALUE) as key:
        for usb_id in add:
            vid, pid = usb_id.split(":")
            try:
                winreg.SetValueEx(key, pin_name(vid, pid), 0, winreg.REG_BINARY, b"\x01")
                results.append({"usb_id": usb_id, "action": "pin", "ok": True})
            except OSError as e:
                results.append({"usb_id": usb_id, "action": "pin", "ok": False, "error": str(e)})
        for usb_id in remove:
            vid, pid = usb_id.split(":")
            try:
                winreg.DeleteValue(key, pin_name(vid, pid))
                results.append({"usb_id": usb_id, "action": "unpin", "ok": True})
            except FileNotFoundError:
                results.append({"usb_id": usb_id, "action": "unpin", "ok": True, "note": "không có sẵn"})
            except OSError as e:
                results.append({"usb_id": usb_id, "action": "unpin", "ok": False, "error": str(e)})
    return results


# ---------------------------------------------------------------- removing hidden ports (admin)


def _present_ids() -> set[str]:
    """InstanceIds of every device plugged in now (one query for all; raises when it cannot be read)."""
    out = _powershell(
        "$ErrorActionPreference = 'Stop'; "
        "ConvertTo-Json -InputObject @(Get-PnpDevice -PresentOnly | ForEach-Object { $_.InstanceId }) -Compress"
    ).strip()
    if not out:  # a PC always has devices plugged in: an empty answer means the query failed
        raise RuntimeError("Windows trả về danh sách thiết bị đang cắm rỗng")
    data = json.loads(out)
    return {str(x).upper() for x in ([data] if isinstance(data, str) else data)}


def remove_hidden(instance_ids: list[str]) -> list[dict]:
    """Remove hidden Ports devices with pnputil (needs admin). A device plugged in meanwhile is skipped.

    When the plugged-in state cannot be read, nothing is removed (every port is skipped with the error).
    Windows releases the COM number of a removed device (checked on a CH343 port);
    a number still reserved afterwards with no device left is released with ComDBReleasePort.
    """
    results: list[dict] = []

    def refuse(ids: list[str], why: str) -> list[dict]:
        return [{"instance_id": iid, "ok": False, "skipped": True, "error": why} for iid in ids]

    try:
        present_now = _present_ids()
        hidden_ports = {d.instance_id.upper() for d in list_com_devices() if not d.present}
    except Exception as e:
        return refuse(instance_ids, f"không kiểm được trạng thái cắm: {e}")
    removed_ports: list[int] = []
    removed_parents: set[str] = set()
    for n, iid in enumerate(instance_ids):
        entry: dict = {"instance_id": iid}
        if iid.upper() not in hidden_ports:
            entry.update(ok=False, skipped=True, error="không phải cổng COM đang ẩn, không gỡ")
            results.append(entry)
            continue
        if n and n % 5 == 0:  # a board may be plugged in while the list is processed
            try:
                present_now = _present_ids()
            except Exception as e:
                results.extend(refuse(instance_ids[n:], f"không kiểm được trạng thái cắm: {e}"))
                break
        if iid.upper() in present_now:
            entry.update(ok=False, skipped=True, error="đang cắm, không gỡ")
            results.append(entry)
            continue
        port = _port_name(iid)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        parent = _parent_of(iid)
        if parent and parent.upper() in present_now:
            parent = None  # the board is plugged in: only this stale child goes
        if parent and parent.upper() in removed_parents:
            entry.update(ok=True, port=port, note="đã gỡ cùng thiết bị cha")
            if port and (m := _COM.search(port)):
                removed_ports.append(int(m.group(1)))
            results.append(entry)
            continue
        # a native USB board is a composite: removing the parent with its subtree also clears the JTAG interface
        cmd = (
            ["pnputil.exe", "/remove-device", parent, "/subtree"] if parent else ["pnputil.exe", "/remove-device", iid]
        )
        proc = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=flags)
        text = proc.stdout.decode("utf-8", errors="replace").strip() or proc.stderr.decode(errors="replace").strip()
        if parent and proc.returncode == 0:
            removed_parents.add(parent.upper())
            entry["parent"] = parent
        entry.update(ok=proc.returncode == 0, exit_code=proc.returncode, output=text[-300:], port=port)
        if entry["ok"] and port:
            m = _COM.search(port)
            if m:
                removed_ports.append(int(m.group(1)))
        results.append(entry)
    if removed_ports:
        try:
            still = read_comdb()
            in_use = {d.com_number for d in list_com_devices() if d.com_number}
            for n in sorted(set(removed_ports) & still - in_use):
                released = _comdb_release(n)
                results.append({"com": n, "action": "release", "ok": released})
        except Exception as e:  # reading back is a check, not part of the removal
            results.append({"action": "release", "ok": False, "error": str(e)})
    return results


def _parent_of(instance_id: str) -> str | None:
    """Parent InstanceId of a composite child (USB\\VID_x&PID_y&MI_00\\<prefix>&0000), else None."""
    d = parse_device({"InstanceId": instance_id})
    if not (d.child_prefix and d.vid and d.pid):
        return None
    for parent_id, prefix in _usb_parents({(d.vid, d.pid)}):
        if prefix.lower() == d.child_prefix.lower():
            return parent_id
    return None


def _port_name(instance_id: str) -> str | None:
    import winreg

    try:
        path = rf"SYSTEM\CurrentControlSet\Enum\{instance_id}\Device Parameters"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            value, _ = winreg.QueryValueEx(k, "PortName")
        return str(value)
    except OSError:
        return None


def _comdb_release(number: int) -> bool:
    import ctypes

    msports = ctypes.WinDLL("msports.dll")
    handle = ctypes.c_void_p()
    if msports.ComDBOpen(ctypes.byref(handle)) != 0:
        return False
    try:
        return msports.ComDBReleasePort(handle, ctypes.c_ulong(number)) == 0
    finally:
        msports.ComDBClose(handle)


# ---------------------------------------------------------------- running elevated


def run_elevated(args: list[str], timeout_s: float = 600) -> int:
    """Run this program with `args` as administrator (UAC prompt) and wait. Returns its exit code.

    -1 when the person refused the UAC prompt.
    """
    import ctypes
    from ctypes import wintypes

    if getattr(sys, "frozen", False):
        exe, params = sys.executable, args
    else:
        exe, params = sys.executable, ["-m", "atc_flash_tool", *args]

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = subprocess.list2cmdline(params)
    info.nShow = 0  # SW_HIDE
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        return -1  # refused or failed to start
    kernel32 = ctypes.windll.kernel32
    kernel32.WaitForSingleObject(info.hProcess, int(timeout_s * 1000))
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel32.CloseHandle(info.hProcess)
    return int(code.value)


def to_json(obj) -> str:
    if isinstance(obj, list):
        return json.dumps([asdict(o) if hasattr(o, "__dataclass_fields__") else o for o in obj], ensure_ascii=False)
    return json.dumps(asdict(obj) if hasattr(obj, "__dataclass_fields__") else obj, ensure_ascii=False)
