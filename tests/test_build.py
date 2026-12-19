import json

from atc_flash_tool.cli import main
from atc_flash_tool.core.arduino import Fqbn, chip_for_board, find_mklittlefs
from atc_flash_tool.core.build import Level, Role, analyze_build, chip_matches, find_build_dirs, parse_flash_args


def messages(b, level):
    return [i.message for i in b.issues if i.level is level]


def test_flash_args_parsing():
    fa = parse_flash_args(
        "--flash_mode dio --flash_freq 80m --flash_size 4MB\n0x1000 a.bootloader.bin\n0x8000 a.partitions.bin\n"
        "0xe000 boot_app0.bin\n0x10000 a.bin\n"
    )
    assert (fa.flash_mode, fa.flash_freq, fa.flash_size) == ("dio", "80m", "4MB")
    assert fa.files == [
        (0x1000, "a.bootloader.bin"),
        (0x8000, "a.partitions.bin"),
        (0xE000, "boot_app0.bin"),
        (0x10000, "a.bin"),
    ]
    assert parse_flash_args("--flash-mode=qio\n").flash_mode == "qio"


def test_fqbn():
    f = Fqbn.parse("esp32:esp32:esp32s3:FlashSize=4M,PartitionScheme=default_8MB,PSRAM=opi")
    assert f.board == "esp32s3"
    assert f.options["PartitionScheme"] == "default_8MB"
    assert str(f) == "esp32:esp32:esp32s3:FlashSize=4M,PartitionScheme=default_8MB,PSRAM=opi"


def test_chip_for_board():
    assert chip_for_board("esp32da").name == "ESP32"
    assert chip_for_board("esp32s3").name == "ESP32-S3"
    assert chip_for_board("XIAO_ESP32C3").name == "ESP32-C3"
    assert chip_for_board("lolin_s3") is None


def test_good_esp32_build(build_factory):
    d = build_factory()
    b = analyze_build(d)
    assert b.ok, b.issues
    assert messages(b, Level.WARNING) == []
    assert b.chip_name == "ESP32"
    assert (b.flash_mode, b.flash_freq, b.flash_size) == ("dio", "80m", 4 << 20)
    assert b.sketch_name == "ATC_HASS_FW"
    assert b.app_version == "1.2.3"
    assert b.file(Role.BOOTLOADER).offset == 0x1000
    assert b.file(Role.OTADATA).offset == 0xE000
    assert b.required_flash_size == 4 << 20
    assert b.filesystem_partition().label == "spiffs"


def test_s3_with_8mb_table_on_4mb_build_warns_only(build_factory):
    d = build_factory(
        board="esp32s3",
        chip="esp32s3",
        table="partitions_default_8MB.bin",
        fqbn_options="FlashSize=4M,PartitionScheme=default_8MB,PSRAM=opi",
    )
    b = analyze_build(d)
    assert b.ok, b.issues
    warns = messages(b, Level.WARNING)
    assert any("default_8MB" in w and "0x800000" in w for w in warns)
    assert b.required_flash_size == 8 << 20
    assert b.psram == "opi"


def test_board_chip_mismatch(build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32"))
    assert not b.ok
    assert any("esp32s3" in e for e in messages(b, Level.ERROR))


def test_wrong_bootloader_offset(build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32s3", boot_offset=0x1000))
    assert any("phải ghi ở 0x0" in e for e in messages(b, Level.ERROR))


def test_app_too_big(build_factory):
    b = analyze_build(build_factory(app_pad=0x150000))
    assert any("lớn hơn phân vùng" in e for e in messages(b, Level.ERROR))


def test_app_offset_without_partition(build_factory):
    b = analyze_build(build_factory(app_offset=0x20000))
    assert any("không có phân vùng app" in e for e in messages(b, Level.ERROR))


def test_flash_size_mismatch_warning(build_factory):
    b = analyze_build(build_factory(fqbn_options="FlashSize=16M,PartitionScheme=default"))
    assert any("không thống nhất" in w for w in messages(b, Level.WARNING))


def test_missing_flash_args_uses_defaults(build_factory):
    b = analyze_build(build_factory(board="esp32c3", chip="esp32c3", write_flash_args=False))
    assert b.ok, b.issues
    assert b.file(Role.BOOTLOADER).offset == 0x0
    assert b.file(Role.APP).offset == 0x10000
    assert any("flash_args" in w for w in messages(b, Level.WARNING))


def test_discovery_from_sketch_dir(tmp_path, build_factory):
    d = build_factory(data_dir=True)
    (d.parent / "esp32.esp32.esp32s3").mkdir()  # empty folder is not a build
    sketch = d.parent.parent
    assert find_build_dirs(sketch) == [d]
    assert find_build_dirs(d) == [d]
    b = analyze_build(d)
    assert b.data_dir == sketch / "data"


def test_chip_matches(build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32s3"))
    assert chip_matches(b, "ESP32-S3")
    assert not chip_matches(b, "ESP32")


def test_find_mklittlefs(tmp_path):
    root = tmp_path / "Arduino15"
    for v in ("3.0.0-gnu12-dc7f933", "4.0.2-db0513a"):
        p = root / "packages" / "esp32" / "tools" / "mklittlefs" / v
        p.mkdir(parents=True)
        (p / "mklittlefs.exe").write_bytes(b"")
    assert find_mklittlefs([root]).parent.name == "4.0.2-db0513a"
    assert find_mklittlefs([tmp_path / "none"]) is None


def test_cli_json(build_factory, capsys):
    d = build_factory()
    rc = main(["analyze", str(d.parent.parent), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["builds"][0]["chip"] == "ESP32"
    assert out["builds"][0]["partition_table"]["partitions"][0]["label"] == "nvs"


def test_cli_text_reports_errors(build_factory, capsys):
    d = build_factory(board="esp32s3", chip="esp32")
    rc = main(["analyze", str(d)])
    assert rc == 1
    assert "[LỖI]" in capsys.readouterr().out
