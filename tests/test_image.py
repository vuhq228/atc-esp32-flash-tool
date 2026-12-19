import pytest

from atc_flash_tool.core.image import ImageError, parse_image_header

from .conftest import make_image


@pytest.mark.parametrize(
    "chip,name,chip_id", [("esp32", "ESP32", 0), ("esp32s3", "ESP32-S3", 9), ("esp32c3", "ESP32-C3", 5)]
)
def test_header(tmp_path, chip, name, chip_id):
    p = tmp_path / "b.bin"
    make_image(chip, p, flash_size="16MB")
    h = parse_image_header(p.read_bytes())
    assert (h.chip_id, h.chip_name) == (chip_id, name)
    assert h.flash_mode == "dio"
    assert h.flash_size == 16 << 20
    assert h.flash_freq() == "80m"
    assert h.app_desc is None


def test_app_desc(tmp_path):
    p = tmp_path / "app.bin"
    make_image("esp32s3", p, app_version="2.0.1")
    d = parse_image_header(p.read_bytes()).app_desc
    assert d.version == "2.0.1"
    assert d.project_name == "ATC_HASS_FW"
    assert d.idf_version == "v5.5.1"


def test_bad_magic():
    with pytest.raises(ImageError):
        parse_image_header(b"\x00" * 64)
