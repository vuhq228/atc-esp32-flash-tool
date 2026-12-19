from atc_flash_tool.core.printerports import com_number, stale_entries, summary_text


def test_com_number_only_for_com_entries():
    assert com_number("COM17:") == 17 and com_number("com5:") == 5
    assert com_number("LPT1:") is None and com_number("FILE:") is None and com_number("USB001") is None


def test_stale_entries_keep_used_numbers_defaults_and_printer_ports():
    entries = ["COM1:", "COM2:", "COM7:", "COM8:", "COM9:", "COM100:", "LPT1:", "FILE:", "USB001", "D:\\a.prn"]
    stale = stale_entries(entries, {7}, {"COM9:"})
    assert stale == ["COM8:", "COM100:"]  # COM1-4 default, COM7 in use, COM9 used by a printer, others untouched
    text = summary_text(entries, stale)
    assert "10 mục" in text and "6 cổng COM" in text and "2 cổng COM không còn" in text


def test_printer_ports_splits_pooled_ports_and_refuses_empty_answer(monkeypatch):
    from atc_flash_tool.core import printerports

    monkeypatch.setattr(printerports, "_powershell", lambda script: '["COM5:,COM6:", "USB001"]')
    assert printerports.printer_ports() == {"COM5:", "COM6:", "USB001"}
    monkeypatch.setattr(printerports, "_powershell", lambda script: "")
    try:
        printerports.printer_ports()
    except RuntimeError:
        pass
    else:
        raise AssertionError("empty answer must be an error")
