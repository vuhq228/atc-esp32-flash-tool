from atc_flash_tool.core.ansi import segments, strip_ansi


def test_strip_ansi_removes_colour_and_other_sequences():
    assert strip_ansi("\x1b[0;32mI (123) wifi: ok\x1b[0m") == "I (123) wifi: ok"
    assert strip_ansi("plain") == "plain"
    assert strip_ansi("\x1b[2K\x1b[1Gprompt> ") == "prompt> "
    assert strip_ansi("\x1b[?25lhidden\x1b[?25h") == "hidden"


def test_segments_carry_colour_until_reset():
    assert segments("\x1b[0;33mW (5) low\x1b[0m done") == [("W (5) low", "#e5c07b"), (" done", None)]
    assert segments("no codes") == [("no codes", None)]
    assert segments("\x1b[1;31mboom") == [("boom", "#ff6b6b")]  # bold is ignored, colour kept
    assert segments("\x1b[mreset") == [("reset", None)]
    assert segments("\x1b[0m") == []
