from atc_flash_tool.core.comports import (
    ComDevice,
    attach_parents,
    cleanup_candidates,
    comdb_bits,
    parse_device,
    pin_name,
    pin_targets,
    releasable_numbers,
    summarize,
)

USB_IDS = {"1A86:55D3": "CH343", "303A:1001": "USB gốc ESP", "1A86:7523": "CH340"}


def _raw(instance, present, port, hw=None, name=None):
    return {
        "InstanceId": instance,
        "FriendlyName": name or f"USB-Enhanced-SERIAL CH343 ({port})",
        "Present": present,
        "HardwareIds": hw or [],
        "PortName": port,
    }


def test_parse_device_serial_and_rev():
    d = parse_device(
        _raw(
            "USB\\VID_1A86&PID_55D3\\5AB2012345",
            False,
            "COM12",
            ["USB\\VID_1A86&PID_55D3&REV_0445", "USB\\VID_1A86&PID_55D3"],
        )
    )
    assert (d.usb_id, d.rev, d.serial, d.com_number, d.present) == ("1A86:55D3", "0445", "5AB2012345", 12, False)
    socket_id = parse_device(_raw("USB\\VID_1A86&PID_7523\\5&2A1B3C&0&3", True, None, name="USB-SERIAL CH340 (COM5)"))
    assert socket_id.serial is None and socket_id.port == "COM5" and socket_id.rev is None
    acpi = parse_device(_raw("ACPI\\PNP0501\\0", True, "COM1", name="Communications Port (COM1)"))
    assert not acpi.is_usb and acpi.usb_id is None


def test_comdb_bits():
    assert comdb_bits(bytes([0b00000101, 0, 0b10000000])) == {1, 3, 24}


def _devices():
    return [
        parse_device(_raw("USB\\VID_1A86&PID_55D3\\A1", True, "COM44", ["USB\\VID_1A86&PID_55D3&REV_0445"])),
        parse_device(_raw("USB\\VID_1A86&PID_55D3\\A2", False, "COM12", ["USB\\VID_1A86&PID_55D3&REV_0445"])),
        parse_device(_raw("USB\\VID_1A86&PID_55D3\\A3", False, "COM9", ["USB\\VID_1A86&PID_55D3&REV_0445"])),
        parse_device(_raw("USB\\VID_303A&PID_4001\\X", False, "COM145")),
        parse_device(_raw("BTHENUM\\{0000}\\7&1", False, "COM20", name="Standard Serial over Bluetooth link (COM20)")),
        parse_device(_raw("ACPI\\PNP0501\\0", True, "COM1", name="Communications Port (COM1)")),
    ]


def test_cleanup_candidates_only_tick_our_hidden_usb_ports():
    cands = cleanup_candidates(_devices(), USB_IDS)
    assert [(d.port, ticked) for d, ticked in cands] == [
        ("COM9", True),
        ("COM12", True),
        ("COM20", False),
        ("COM145", False),
    ]  # plugged-in COM44 and COM1 are never offered


def test_summary_and_releasable_numbers():
    devs = _devices()
    s = summarize(devs, {1, 9, 12, 20, 44, 145, 216})
    assert (s.total, s.present, s.hidden) == (6, 2, 4)
    assert s.hidden_by_chip == {"1A86:55D3": 2, "303A:4001": 1, "khác": 1}
    assert s.orphan_numbers == [216]
    assert "COM216" in s.text(USB_IDS) and "2 CH343" in s.text(USB_IDS)
    removed = [devs[1], devs[2]]
    shared = ComDevice("USB\\VID_1A86&PID_55D3\\A9", "x", False, port="COM12")
    assert releasable_numbers(removed, [devs[0], shared]) == [9]  # COM12 is still held by another hidden device


def test_pin_targets_only_chips_with_serial():
    devs = [
        *_devices(),
        parse_device(_raw("USB\\VID_1A86&PID_7523\\5&2A&0&3", True, "COM5", ["USB\\VID_1A86&PID_7523&REV_0264"])),
    ]
    targets = pin_targets(devs, USB_IDS)
    assert targets["1A86:55D3"]["ports"] == 3 and "1A86:7523" not in targets  # CH340 has no serial
    assert targets["303A:1001"]["ports"] == 0  # chips with a serial are offered even when no port is stored
    assert pin_name("1a86", "55d3") == "IgnoreHWSerNum1A8655D3"


def test_composite_child_gets_serial_and_parent_from_parent_prefix():
    child = parse_device(_raw("USB\\VID_303A&PID_1001&MI_00\\7&2a1b3c&0&0000", False, "COM12"))
    assert child.child_prefix == "7&2a1b3c&0" and child.serial is None
    other = parse_device(_raw("USB\\VID_303A&PID_1001&MI_00\\7&ffff&0&0000", False, "COM13"))
    attach_parents(
        [child, other],
        [("USB\\VID_303A&PID_1001\\AABBCCDDEEFF", "7&2A1B3C&0"), ("USB\\VID_303A&PID_1001\\5&1&0&2", "7&ffff&0")],
    )
    assert child.serial == "AABBCCDDEEFF" and child.parent_id == "USB\\VID_303A&PID_1001\\AABBCCDDEEFF"
    assert other.serial is None  # parent id made from the socket: no serial
    assert "303A:1001" in pin_targets([child], USB_IDS)


def test_remove_hidden_refuses_unreadable_state_and_non_hidden_ids(monkeypatch):
    from atc_flash_tool.core import comports

    calls = []
    monkeypatch.setattr(comports.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    hidden = "USB\\VID_1A86&PID_55D3\\AAA"
    plugged = "USB\\VID_1A86&PID_55D3\\BBB"

    def empty():
        raise RuntimeError("rỗng")

    monkeypatch.setattr(comports, "_present_ids", empty)
    res = comports.remove_hidden([hidden])
    assert not res[0]["ok"] and res[0]["skipped"]

    monkeypatch.setattr(comports, "_present_ids", lambda: {plugged.upper()})
    monkeypatch.setattr(
        comports,
        "list_com_devices",
        lambda: [parse_device(_raw(hidden, False, "COM4")), parse_device(_raw(plugged, True, "COM44"))],
    )
    res = comports.remove_hidden([plugged, "USB\\VID_0000&PID_0000\\ZZZ"])
    assert all(r["skipped"] and not r["ok"] for r in res)
    assert calls == []  # pnputil never ran


def test_com_pin_command_line_remembers_what_it_pinned(monkeypatch, tmp_path, capsys):
    from atc_flash_tool import cli
    from atc_flash_tool.core import comports
    from atc_flash_tool.gui.settings import Settings

    monkeypatch.setenv("ATC_FLASH_TOOL_HOME", str(tmp_path))
    monkeypatch.setattr(
        comports,
        "set_pins",
        lambda add, remove: (
            [{"usb_id": u, "action": "pin", "ok": True} for u in add]
            + [{"usb_id": u, "action": "unpin", "ok": True} for u in remove]
        ),
    )
    assert cli.main(["com-pin", "--add", "1a86:55d3"]) == 0
    assert Settings.load().pinned_by_tool == ["1A86:55D3"]
    assert cli.main(["com-pin", "--remove", "1A86:55D3"]) == 0
    assert Settings.load().pinned_by_tool == []


def test_cleanup_keeps_numbers_of_empty_pinned_sockets():
    slot = parse_device(_raw("USB\\VID_1A86&PID_55D3\\5&2a1b3c&0&2", False, "COM4"))
    old = parse_device(_raw("USB\\VID_1A86&PID_55D3\\5D4E280529", False, "COM38"))
    cands = cleanup_candidates([slot, old], USB_IDS, {"1A86:55D3"})
    assert [(d.port, ticked) for d, ticked in cands] == [("COM38", True), ("COM4", False)]
    assert [t for _, t in cleanup_candidates([slot, old], USB_IDS)] == [True, True]  # not pinned: both go
