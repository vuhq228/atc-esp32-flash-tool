from atc_flash_tool.gui.ports import PortInfo, StationRegistry, filter_ports
from atc_flash_tool.gui.station import StationState, Status


def test_write_progress_combines_regions_by_size():
    st = StationState()
    st.start("x")
    st.apply({"event": "stage", "stage": "write", "regions": [{"offset": 0, "size": 100}, {"offset": 1, "size": 300}]})
    st.apply({"event": "progress", "stage": "writing", "percent": 100})
    assert st.percent == 25
    st.apply({"event": "progress", "stage": "writing", "percent": 0})
    assert st.percent == 25
    st.apply({"event": "progress", "stage": "writing", "percent": 50})
    assert st.percent == 62
    assert st.progress_text == "Đang ghi 62%"


def test_stage_without_progress_is_busy_and_result_sets_status():
    st = StationState()
    st.start("x")
    st.apply({"event": "stage", "stage": "erase"})
    assert st.percent is None and st.progress_text == "Đang xóa..."
    st.apply({"event": "result", "ok": False, "error": "Failed to connect", "hint": "giữ BOOT", "seconds": 1})
    assert st.status is Status.ERROR and st.message == "Failed to connect" and st.hint == "giữ BOOT"
    assert st.log[-1] == "   Gợi ý: giữ BOOT"


def test_chip_event_fills_columns():
    st = StationState()
    st.apply({"event": "chip", "description": "ESP32-D0WD-V3", "mac": "E4:65", "flash_size": 4 << 20, "psram": None})
    assert (st.chip_text, st.mac, st.flash_text) == ("ESP32-D0WD-V3", "E4:65", "4MB")


def _port(dev, vid=0x10C4, pid=0xEA60, loc=None, sn=None):
    return PortInfo(dev, vid, pid, sn, loc, "USB")


def test_filter_ports_by_vid_pid():
    ports = [_port("COM3"), _port("COM4", 0x1234, 0x5678), _port("COM1", None, None)]
    ids = {"10C4:EA60": "CP210x"}
    assert [p.device for p in filter_ports(ports, ids)] == ["COM3"]
    assert [p.device for p in filter_ports(ports, ids, show_all=True)] == ["COM3", "COM4"]


def test_station_key_prefers_usb_location():
    assert _port("COM9", loc="1-2.3", sn="AA").station_key == "loc:1-2.3"
    assert _port("COM9", sn="AA").station_key == "sn:AA"
    assert _port("COM9").station_key == "com:COM9"


def test_registry_keeps_numbers_and_fills_gaps():
    reg = StationRegistry({"loc:a": 1, "loc:c": 3})
    assert reg.station_for("loc:c") == 3
    assert reg.station_for("loc:new") == 2
    assert reg.station_for("loc:new2") == 4


def test_write_progress_follows_writing_at_lines_for_tiny_regions():
    st = StationState()
    st.start("x")
    regions = [{"offset": 0x0, "size": 10}, {"offset": 0x8000, "size": 10}, {"offset": 0x10000, "size": 980}]
    st.apply({"event": "stage", "stage": "write", "regions": regions})
    for off in (0x0, 0x8000):
        st.apply({"event": "log", "text": f"Writing 'x' at {off:#010x}..."})
        st.apply({"event": "progress", "percent": 100})
    st.apply({"event": "log", "text": "Writing 'x' at 0x00010000..."})
    st.apply({"event": "progress", "percent": 100})  # tiny regions all reported 100 %
    st.apply({"event": "progress", "percent": 50})
    assert st.percent == 51


def test_connection_dots_join_one_line():
    st = StationState()
    st.start("x")
    st.apply({"event": "log", "text": "Connecting"})
    for _ in range(5):
        st.apply({"event": "log", "text": "."})
    st.apply({"event": "log", "text": "_"})
    assert st.log[-1] == "   Connecting....._"
