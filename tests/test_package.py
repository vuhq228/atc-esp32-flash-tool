import json
import sys
from pathlib import Path

import pytest

from atc_flash_tool.cli import main
from atc_flash_tool.core.build import analyze_build
from atc_flash_tool.core.compare import Status, compare_dump, detect_chip
from atc_flash_tool.core.package import PackageError, PackageOptions, build_package, load_manifest, verify_package

FAKE_MK = [sys.executable, str(Path(__file__).parent / "fake_mklittlefs.py")]


def opts(**kw):
    kw.setdefault("version", "2.0.1")
    kw.setdefault("mklittlefs", FAKE_MK)
    return PackageOptions(**kw)


def test_package_esp32_with_littlefs(tmp_path, build_factory):
    d = build_factory(data_dir=True)
    b = analyze_build(d)
    res = build_package([b], tmp_path / "out", opts())
    assert res.root.name == "ATC_HASS_FW-2.0.1"
    t = res.targets[0]
    assert t.full_file.name == "ATC_HASS_FW-2.0.1-esp32-4MB-full.bin"
    full = t.full_file.read_bytes()
    assert len(full) == 4 << 20
    assert full[:0x1000] == b"\xff" * 0x1000  # ESP32 bootloader starts at 0x1000

    roles = [(p.offset, p.role, p.partition) for p in t.parts]
    assert roles == [
        (0x1000, "bootloader", None),
        (0x8000, "partitions", None),
        (0xE000, "otadata", "otadata"),
        (0x10000, "app", "app0"),
        (0x290000, "filesystem", "spiffs"),
    ]
    # every region of full.bin is the source file, and every part is that region
    for f in b.files:
        assert full[f.offset : f.offset + f.path.stat().st_size] == f.path.read_bytes()
    for p in t.parts:
        assert (res.root / p.file).read_bytes() == full[p.offset : p.offset + p.size]
    assert full[0x290000:0x290004] == b"LFS!"

    m = load_manifest(res.root)
    tgt = m["targets"][0]
    assert tgt["chip"] == "ESP32"
    assert tgt["psram"] == "none"  # FQBN without a PSRAM option
    assert tgt["preserveOnUpdate"] == ["nvs"]  # filesystem rewritten by default
    assert tgt["minFlashSize"] == 4 << 20
    assert tgt["flash"] == {"mode": "dio", "freq": "80m", "size": "4MB"}
    assert verify_package(m) == []

    (res.root / tgt["parts"][3]["file"]).write_bytes(b"tampered")
    assert any("SHA-256" in p for p in verify_package(m))


def test_psram_required_when_unknown(tmp_path, build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32s3", build_options=False))
    with pytest.raises(PackageError, match="PSRAM"):
        build_package([b], tmp_path / "out", opts())
    res = build_package([b], tmp_path / "out", opts(psram="required", filesystem=False))
    assert load_manifest(res.root)["targets"][0]["psram"] == "required"


def test_s3_8mb_table_on_4mb_build_pads_to_8mb(tmp_path, build_factory):
    b = analyze_build(
        build_factory(
            board="esp32s3",
            chip="esp32s3",
            table="partitions_default_8MB.bin",
            fqbn_options="FlashSize=4M,PartitionScheme=default_8MB,PSRAM=disabled",
        )
    )
    res = build_package([b], tmp_path / "out", opts())
    t = res.targets[0]
    assert t.full_file.name.endswith("-esp32s3-8MB-full.bin")
    assert t.full_size == 8 << 20
    m = load_manifest(res.root)["targets"][0]
    assert m["flash"]["size"] == "4MB"
    assert m["minFlashSize"] == 8 << 20
    assert m["psram"] == "none"


def test_two_chips_in_one_package(tmp_path):
    from .conftest import make_build

    a = make_build(tmp_path / "a")
    s3 = make_build(tmp_path / "b", board="esp32s3", chip="esp32s3")
    res = build_package([analyze_build(a), analyze_build(s3)], tmp_path / "out", opts(name="ATC"))
    m = load_manifest(res.root)
    assert [t["chip"] for t in m["targets"]] == ["ESP32", "ESP32-S3"]
    assert (res.root / "esp32").is_dir() and (res.root / "esp32s3").is_dir()


def test_same_chip_twice_rejected(tmp_path):
    from .conftest import make_build

    a = analyze_build(make_build(tmp_path / "a"))
    b = analyze_build(make_build(tmp_path / "b"))
    with pytest.raises(PackageError, match="cùng chip"):
        build_package([a, b], tmp_path / "out", opts())


def test_refuses_build_with_errors(tmp_path, build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32"))
    with pytest.raises(PackageError, match="có lỗi"):
        build_package([b], tmp_path / "out", opts())


def test_nvs_preload(tmp_path, build_factory):
    csv = tmp_path / "nvs.csv"
    csv.write_text("key,type,encoding,value\natc,namespace,,\nserial,data,string,ATC-0001\nboot,data,u8,1\n")
    b = analyze_build(build_factory())
    res = build_package([b], tmp_path / "out", opts(nvs_csv=csv))
    t = res.targets[0]
    nvs = next(p for p in t.parts if p.role == "nvs")
    assert (nvs.offset, nvs.size, nvs.partition) == (0x9000, 0x5000, "nvs")
    full = t.full_file.read_bytes()
    assert b"ATC-0001" in full[0x9000:0xE000]
    assert load_manifest(res.root)["targets"][0]["nvsPreload"] is True


def test_bad_nvs_csv(tmp_path, build_factory):
    csv = tmp_path / "nvs.csv"
    csv.write_text("key,type,encoding,value\natc,namespace,,\nthis_key_is_far_too_long,data,u8,1\n")
    with pytest.raises(PackageError, match="dài quá 15"):
        build_package([analyze_build(build_factory())], tmp_path / "out", opts(nvs_csv=csv))


def test_compare_dump(tmp_path, build_factory):
    b = analyze_build(build_factory(board="esp32s3", chip="esp32s3", data_dir=True))
    res = build_package([b], tmp_path / "out", opts())
    full = res.targets[0].full_file.read_bytes()
    assert detect_chip(full) == "ESP32-S3"

    dump = bytearray(full) + b"\xff" * (4 << 20)  # read from a 8 MB chip
    dump[0x9000:0x9010] = b"\x00" * 16  # NVS written at runtime: ignored
    dump[0x150000:0x150010] = b"\x11" * 16  # app1 (OTA slot): ignored
    dump[0x10000 + 0x100000] = 0x00  # tail of app0 after the image: same_image
    r = {x.name: x for x in compare_dump(bytes(dump), full)}
    assert r["nvs"].status is Status.SKIPPED
    assert r["app1"].status is Status.SKIPPED
    assert r["app0"].status is Status.SAME_IMAGE
    assert r["bootloader"].status is Status.SAME
    assert r["spiffs"].status is Status.SAME

    dump[0x10000 + 0x20] ^= 0xFF  # inside the app image
    dump[0x290000] = 0
    r = {x.name: x for x in compare_dump(bytes(dump), full)}
    assert r["app0"].status is Status.DIFFERENT
    assert r["app0"].first_diff == 0x10020
    assert r["spiffs"].status is Status.DIFFERENT
    assert r["spiffs"].diff_bytes == 1

    short = compare_dump(full[: 2 << 20], full)
    assert any(x.status is Status.MISSING for x in short)


def test_cli_package_and_compare(tmp_path, build_factory, capsys):
    d = build_factory(data_dir=True)
    sketch = d.parent.parent
    (d.parent / "esp32.esp32.esp32da-old").mkdir()
    for f in d.iterdir():
        (d.parent / "esp32.esp32.esp32da-old" / f.name).write_bytes(f.read_bytes())
    out = tmp_path / "out"
    rc = main(["package", str(sketch), "--out", str(out), "--fw-version", "2.0.1", "--no-fs"])
    text = capsys.readouterr().out
    assert rc == 0, text
    assert "Bỏ qua bản sao lưu: esp32.esp32.esp32da-old" in text
    root = out / "ATC_HASS_FW-2.0.1"
    m = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    full = root / m["targets"][0]["full"]["file"]
    assert not any(p["role"] == "filesystem" for p in m["targets"][0]["parts"])

    rc = main(["compare", str(full), str(root)])
    text = capsys.readouterr().out
    assert rc == 0, text
    assert "=> Khớp" in text


def test_nvs_csv_bad_encoding_reports_csv(tmp_path, build_factory):
    csv = tmp_path / "nvs.csv"
    csv.write_text("key,type,encoding,value\natc,namespace,,\nboot,data,u8,notanumber\n")
    with pytest.raises(PackageError, match="CSV"):
        build_package([analyze_build(build_factory())], tmp_path / "out", opts(nvs_csv=csv))


def test_backup_files_left_out_of_littlefs(tmp_path, build_factory):
    d = build_factory(data_dir=True)
    data = d.parent.parent / "data"
    (data / "index.html.bak").write_text("OLD")
    (data / "app.js.bak_pre_density").write_text("OLDER")
    (data / "css").mkdir()
    (data / "css" / "app.css").write_text("body{}")
    res = build_package([analyze_build(d)], tmp_path / "out", opts())
    t = res.targets[0]
    fs = t.full_file.read_bytes()[0x290000 : 0x290000 + 64]
    assert b"OLD" not in fs and b"OLDER" not in fs and b"body{}" in fs and b"<h1>ATC</h1>" in fs
    assert any("index.html.bak" in n for n in t.notes)


def test_keep_fs_option(tmp_path, build_factory):
    b = analyze_build(build_factory(data_dir=True))
    res = build_package([b], tmp_path / "out", opts(keep_filesystem_on_update=True))
    assert load_manifest(res.root)["targets"][0]["preserveOnUpdate"] == ["nvs", "spiffs"]


def test_existing_package_folder_hint(tmp_path, build_factory):
    b = analyze_build(build_factory())
    build_package([b], tmp_path / "out", opts(filesystem=False))
    with pytest.raises(PackageError, match="--name"):
        build_package([b], tmp_path / "out", opts(filesystem=False))
