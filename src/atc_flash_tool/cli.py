"""Command line entry point. Without a command (or with `gui`) the window opens."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core.arduino import find_mklittlefs
from .core.build import BuildInfo, Level, analyze_build, find_build_dirs
from .core.chips import format_size
from .core.compare import STATUS_TEXT, Status, compare_dump, detect_chip
from .core.package import PSRAM_CHOICES, PackageError, PackageOptions, build_package, load_manifest, verify_package

_LEVEL_LABEL = {Level.ERROR: "LỖI", Level.WARNING: "CẢNH BÁO", Level.INFO: "THÔNG TIN"}


def build_to_dict(b: BuildInfo) -> dict:
    table = b.partition_table
    return {
        "build_dir": str(b.build_dir),
        "sketch_dir": str(b.sketch_dir) if b.sketch_dir else None,
        "sketch_name": b.sketch_name,
        "board": b.board_id,
        "fqbn": str(b.fqbn) if b.fqbn else None,
        "chip": b.chip_name,
        "flash_mode": b.flash_mode,
        "flash_freq": b.flash_freq,
        "flash_size": b.flash_size,
        "required_flash_size": b.required_flash_size,
        "psram": b.psram,
        "app_version": b.app_version,
        "files": [{"offset": f.offset, "path": str(f.path), "role": f.role.value} for f in b.files],
        "partition_table": None
        if table is None
        else {
            "offset": b.partition_table_offset,
            "md5_ok": table.md5_ok,
            "partitions": [
                {
                    "label": p.label,
                    "type": p.type_name,
                    "subtype": p.subtype_name,
                    "offset": p.offset,
                    "size": p.size,
                    "flags": p.flags,
                }
                for p in table.partitions
            ],
        },
        "merged_bin": str(b.merged_bin) if b.merged_bin else None,
        "data_dir": str(b.data_dir) if b.data_dir else None,
        "ok": b.ok,
        "issues": [{"level": i.level.value, "message": i.message} for i in b.issues],
    }


def print_build(b: BuildInfo, out=None) -> None:
    w = (out or sys.stdout).write
    w(f"== {b.build_dir}\n")
    w(f"  Sketch      : {b.sketch_name or '?'}\n")
    w(f"  Board       : {b.board_id or '?'}\n")
    if b.fqbn:
        w(f"  FQBN        : {b.fqbn}\n")
    w(f"  Chip        : {b.chip_name or '?'}\n")
    size = format_size(b.flash_size) if b.flash_size else "?"
    w(f"  Flash       : {b.flash_mode or '?'} / {b.flash_freq or '?'} / {size}\n")
    if b.required_flash_size and b.required_flash_size != b.flash_size:
        w(f"  Flash tối thiểu trên chip: {format_size(b.required_flash_size)}\n")
    if b.psram:
        w(f"  PSRAM       : {b.psram}\n")
    if b.app_version:
        w(f"  Phiên bản app: {b.app_version}\n")
    elif b.app and b.app.app_desc:
        w(f"  Core Arduino : {b.app.app_desc.version} (IDF {b.app.app_desc.idf_version})\n")
    w("  File nạp:\n")
    for f in b.files:
        w(f"    0x{f.offset:06X}  {f.role.value:<10}  {f.path.name}\n")
    if b.partition_table:
        t = b.partition_table
        md5 = {True: "MD5 đúng", False: "MD5 SAI", None: "không có MD5"}[t.md5_ok]
        w(f"  Bảng phân vùng (0x{b.partition_table_offset:X}, {md5}):\n")
        for p in t.partitions:
            w(
                f"    {p.label:<10} {p.type_name:<5} {p.subtype_name:<9} "
                f"0x{p.offset:06X}  0x{p.size:06X}  ({format_size(p.size)})\n"
            )
    if b.data_dir:
        w(f"  Thư mục data: {b.data_dir}\n")
    for i in b.issues:
        w(f"  [{_LEVEL_LABEL[i.level]}] {i.message}\n")
    w("  => " + ("Dùng được để tạo gói\n" if b.ok else "Có lỗi, không tạo gói được\n"))


def cmd_analyze(args: argparse.Namespace) -> int:
    dirs = find_build_dirs(Path(args.path))
    if not dirs:
        print(f"Không tìm thấy thư mục build nào trong {args.path}", file=sys.stderr)
        return 2
    builds = [analyze_build(d) for d in dirs]
    if args.json:
        payload = {
            "builds": [build_to_dict(b) for b in builds],
            "mklittlefs": str(p) if (p := find_mklittlefs()) else None,
        }
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        for b in builds:
            print_build(b)
        mk = find_mklittlefs()
        print(f"mklittlefs: {mk if mk else 'không tìm thấy trong Arduino15'}")
    return 0 if all(b.ok for b in builds) else 1


def select_builds(path: Path, names: list[str] | None) -> tuple[list[BuildInfo], list[str]]:
    """Builds to package. From a sketch folder, renamed backup copies are left out unless named."""
    dirs = find_build_dirs(path)
    skipped: list[str] = []
    if names:
        wanted = set(names)
        chosen = [d for d in dirs if d.name in wanted]
        missing = wanted - {d.name for d in chosen}
        if missing:
            raise PackageError("không có thư mục build: " + ", ".join(sorted(missing)))
        dirs = chosen
    builds = [analyze_build(d) for d in dirs]
    if not names and len(builds) > 1:
        kept = [b for b in builds if not b.is_renamed_copy]
        skipped = [b.build_dir.name for b in builds if b.is_renamed_copy]
        builds = kept
    return builds, skipped


def cmd_package(args: argparse.Namespace) -> int:
    try:
        builds, skipped = select_builds(Path(args.path), args.build)
        for name in skipped:
            print(f"Bỏ qua bản sao lưu: {name} (dùng --build {name} để chọn)")
        for b in builds:
            for i in b.issues:
                if i.level is not Level.INFO:
                    print(f"  [{_LEVEL_LABEL[i.level]}] {b.build_dir.name}: {i.message}")
        opts = PackageOptions(
            version=args.fw_version,
            name=args.name,
            psram=args.psram,
            filesystem=not args.no_fs,
            nvs_csv=Path(args.nvs_csv) if args.nvs_csv else None,
            mklittlefs=Path(args.mklittlefs) if args.mklittlefs else None,
            keep_filesystem_on_update=args.keep_fs,
        )
        result = build_package(builds, Path(args.out), opts)
    except PackageError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        return 1
    print(f"Đã tạo gói: {result.root}")
    for t in result.targets:
        print(f"  {t.chip}: {t.full_file.name} ({format_size(t.full_size)})")
        for p in t.parts:
            label = f" [{p.partition}]" if p.partition else ""
            print(f"    0x{p.offset:06X}  {p.role:<11} {p.size:>9} byte{label}")
        for n in t.notes:
            print(f"    - {n}")
    print(f"  manifest: {result.manifest}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    dump = Path(args.dump).read_bytes()
    ref_path = Path(args.reference)
    table_offset = 0x8000
    if ref_path.is_dir() or ref_path.name == "manifest.json":
        try:
            manifest = load_manifest(ref_path)
        except PackageError as e:
            print(f"[LỖI] {e}", file=sys.stderr)
            return 2
        for problem in verify_package(manifest):
            print(f"[CẢNH BÁO] {problem}")
        chip = detect_chip(dump)
        targets = manifest["targets"]
        target = next((t for t in targets if t["chip"] == chip), None)
        if target is None:
            if len(targets) == 1 and chip is None:
                target = targets[0]
            else:
                have = ", ".join(t["chip"] for t in targets)
                print(f"[LỖI] bản dump là chip {chip or '?'}, gói chỉ có: {have}", file=sys.stderr)
                return 2
        ref_path = Path(manifest["_root"]) / target["full"]["file"]
        table_offset = target.get("partitionTableOffset", 0x8000)
    reference = ref_path.read_bytes()
    try:
        results = compare_dump(dump, reference, table_offset, compare_runtime=args.all)
    except ValueError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        return 2
    print(f"So {Path(args.dump).name} ({format_size(len(dump))}) với {ref_path.name} ({format_size(len(reference))})")
    if len(dump) > len(reference):
        print(f"  Bản dump dài hơn gói; phần từ 0x{len(reference):X} trở đi không so.")
    for r in results:
        extra = ""
        if r.first_diff is not None:
            extra = f"  ({r.diff_bytes} byte khác, đầu tiên ở 0x{r.first_diff:X})"
        print(f"  0x{r.offset:06X} {r.size:>9}  {r.name:<16} {STATUS_TEXT[r.status]}{extra}")
    bad = [r for r in results if r.status in (Status.DIFFERENT, Status.MISSING)]
    print("=> " + ("Khớp" if not bad else f"{len(bad)} vùng khác"))
    return 0 if not bad else 1


def _text_event(ev: dict) -> str | None:
    kind = ev["event"]
    if kind == "stage":
        extra = f" ({ev['baud']} baud)" if "baud" in ev else ""
        return f"-- {ev['stage']}{extra}"
    if kind == "chip":
        psram = ev["psram"] or ("không" if ev["psram_detectable"] else "không đọc được")
        size = format_size(ev["flash_size"]) if ev["flash_size"] else "?"
        return (
            f"   Chip : {ev['description']}\n   MAC  : {ev['mac']}\n   Flash: {size}"
            f" (nhà SX 0x{ev['flash_vendor'] or 0:02X}, mã 0x{ev['flash_device'] or 0:04X})\n"
            f"   PSRAM: {psram}\n   Tính năng: {', '.join(ev['features'])}\n"
            f"   Bảo mật: Flash Encryption {'BẬT' if ev['flash_encryption'] else 'tắt'}, "
            f"Secure Boot {'BẬT' if ev['secure_boot'] else 'tắt'}"
        )
    if kind == "progress":
        return f"   {ev['stage']} {ev['percent']}%" if ev["percent"] % 5 == 0 else None
    if kind == "note":
        return f"   {ev['text']}"
    if kind in ("warning", "retry"):
        return f"   [CẢNH BÁO] {ev['text']}"
    if kind == "result":
        if ev["ok"]:
            return f"=> OK sau {ev['seconds']} s" + (f", ghi {ev['written_bytes']} byte" if ev["written_bytes"] else "")
        hint = f"\n   Gợi ý: {ev['hint']}" if ev.get("hint") else ""
        return f"=> LỖI: {ev['error']}{hint}"
    return None


def _read_macs(path: str) -> frozenset[str]:
    text = Path(path).read_text(encoding="utf-8-sig")
    return frozenset(m.strip().upper() for m in text.replace(",", "\n").splitlines() if m.strip())


def cmd_worker(args: argparse.Namespace) -> int:
    from .core import esplog
    from .core.device import EsptoolDevice
    from .core.worker import Job, Mode, run_job

    def emit(ev: dict) -> None:
        if args.text:
            line = _text_event(ev)
            if line:
                print(line, flush=True)
        else:
            print(json.dumps(ev, ensure_ascii=False), flush=True)

    # In text mode only esptool's progress bars are shown (as percentages), not its log lines.
    esplog.install(emit if not args.text else (lambda ev: emit(ev) if ev["event"] == "progress" else None))
    job = Job(
        port=args.port,
        mode=Mode(args.mode),
        package=Path(args.package) if args.package else None,
        output=Path(args.output) if args.output else None,
        bauds=tuple(args.baud) if args.baud else Job.bauds,
        reset_after=not args.no_reset,
        skip_macs=_read_macs(args.skip_macs) if args.skip_macs else frozenset(),
    )
    result = run_job(job, EsptoolDevice, emit)
    return 0 if result.ok else 1


def _usb_ids() -> dict[str, str]:
    try:
        from .gui.settings import Settings

        return Settings.load().usb_ids
    except Exception:
        from .gui.ports import DEFAULT_USB_IDS

        return dict(DEFAULT_USB_IDS)


def cmd_com_status(args: argparse.Namespace) -> int:
    from .core import comports

    devices = comports.list_com_devices()
    reserved = comports.read_comdb()
    usb = _usb_ids()
    if args.json:
        payload = {
            "devices": [comports.asdict(d) for d in devices],
            "reserved": sorted(reserved),
            "pins": sorted(comports.read_pins()),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(comports.summarize(devices, reserved).text(usb))
    for d in sorted(devices, key=lambda d: (d.present is False, d.com_number or 10_000)):
        state = "đang cắm" if d.present else "ẩn"
        print(f"  {d.port or '?':<7} {state:<9} {d.usb_id or '':<10} {d.serial or '':<14} {d.name}")
    pins = comports.read_pins()
    print("Cố định số COM theo lỗ cắm: " + (", ".join(sorted(pins)) if pins else "chưa có"))
    return 0


def cmd_com_clean(args: argparse.Namespace) -> int:
    from .core import comports

    if args.ids_file:
        ids = [x.strip() for x in Path(args.ids_file).read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    else:
        cands = comports.cleanup_candidates(comports.list_com_devices(), _usb_ids(), comports.read_pins())
        ids = [d.instance_id for d, ticked in cands if ticked]
    if args.dry_run:
        for iid in ids:
            print(iid)
        print(f"{len(ids)} cổng ẩn sẽ được gỡ (chạy lại không có --dry-run, với quyền Administrator)")
        return 0
    results = comports.remove_hidden(ids)
    text = json.dumps(results, ensure_ascii=False, indent=2)
    if args.result:
        Path(args.result).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if all(r.get("ok") for r in results) else 1


def cmd_com_pin(args: argparse.Namespace) -> int:
    from .core import comports

    results = comports.set_pins([x.upper() for x in args.add or []], [x.upper() for x in args.remove or []])
    text = json.dumps(results, ensure_ascii=False, indent=2)
    if args.result:
        Path(args.result).write_text(text, encoding="utf-8")  # the dialog that started us keeps the record
    else:
        print(text)
        _remember_pins(results)
    return 0 if all(r.get("ok") for r in results) else 1


def _remember_pins(results: list[dict]) -> None:
    """Direct command line use: note what was pinned so the dialog can unpin it later."""
    from .gui.settings import Settings

    settings = Settings.load()
    mine = set(settings.pinned_by_tool)
    for r in results:
        if r.get("ok"):
            (mine.add if r.get("action") == "pin" else mine.discard)(r["usb_id"])
    settings.pinned_by_tool = sorted(mine)
    settings.save()


def cmd_printer_ports(args: argparse.Namespace) -> int:
    from .core import printerports

    entries, stale = printerports.find_stale()
    print(printerports.summary_text(entries, stale))
    if args.list:
        for e in stale:
            print("  " + e)
    return 0


def cmd_printer_ports_clean(args: argparse.Namespace) -> int:
    from .core import printerports

    if args.dry_run:
        _entries, stale = printerports.find_stale()
        print("\n".join(stale))
        print(f"{len(stale)} mục sẽ được xóa (chạy lại không có --dry-run, với quyền Administrator)")
        return 0
    results = printerports.clean()
    text = json.dumps(results, ensure_ascii=False, indent=2)
    if args.result:
        Path(args.result).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if all(r.get("ok") or r.get("skipped") for r in results) else 1


def cmd_selftest(args: argparse.Namespace) -> int:
    """Load everything the tool needs at run time; used on the packaged exe, where a missing module or data file
    would otherwise only show up on a board."""
    problems: list[str] = []

    def check(name: str, fn) -> None:
        try:
            fn()
            print(f"OK   {name}")
        except Exception as e:
            problems.append(name)
            print(f"LỖI  {name}: {type(e).__name__}: {e}")

    def esptool_stubs() -> None:
        from esptool.loader import StubFlasher
        from esptool.targets import CHIP_DEFS

        for chip in ("esp32", "esp32s3", "esp32c3"):
            if not StubFlasher(CHIP_DEFS[chip]).text:
                raise RuntimeError(f"stub {chip} rỗng")

    def nvs() -> None:
        import esp_idf_nvs_partition_gen.nvs_partition_gen  # noqa: F401

    def serial_ports() -> None:
        from serial.tools import list_ports

        list(list_ports.comports())

    def excel() -> None:
        import io

        from openpyxl import Workbook

        Workbook().save(io.BytesIO())

    def qt() -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        from .gui.app import MainWindow

        app = QApplication.instance() or QApplication([])
        MainWindow().close()
        app.quit()

    def logo_files() -> None:
        from .gui.branding import asset

        for name in ("logo.png", "emblem.png", "app.ico"):
            if not asset(name).is_file():
                raise FileNotFoundError(asset(name))

    check("esptool và stub nạp (esp32, esp32s3, esp32c3)", esptool_stubs)
    check("esp-idf-nvs-partition-gen", nvs)
    check("pyserial quét cổng", serial_ports)
    check("openpyxl", excel)
    if args.gui:
        check("logo và icon", logo_files)
        check("Qt (cửa sổ chính, nền offscreen)", qt)
    print("Tất cả đạt" if not problems else f"{len(problems)} mục lỗi")
    return 1 if problems else 0


def cmd_gui(_args: argparse.Namespace) -> int:
    from .gui.app import main as gui_main

    return gui_main()


def _ensure_stdio() -> None:
    """The windowed exe has no console, so Python may leave stdout/stderr unset even when the GUI started it
    with pipes (the worker). Reopen the inherited handles when they exist."""
    import os

    for fd, name in ((1, "stdout"), (2, "stderr")):
        if getattr(sys, name) is not None:
            continue
        try:
            os.fstat(fd)
            setattr(sys, name, open(fd, "w", encoding="utf-8", closefd=False))
        except OSError:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["gui"]
    parser = argparse.ArgumentParser(prog="atc-flash-tool", description="ATC ESP32 Flash Tool")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("analyze", help="phân tích thư mục build Arduino (Export Compiled Binary)")
    p.add_argument("path", help="thư mục sketch, thư mục build/ hoặc build/esp32.esp32.<board>/")
    p.add_argument("--json", action="store_true", help="in kết quả dạng JSON")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("package", help="tạo gói firmware (full.bin, parts, manifest.json)")
    p.add_argument("path", help="thư mục sketch hoặc thư mục build")
    p.add_argument("--out", required=True, help="thư mục chứa gói")
    p.add_argument("--fw-version", required=True, help="phiên bản firmware, ví dụ 2.0.1")
    p.add_argument("--name", help="tên gói (mặc định: tên sketch)")
    p.add_argument("--psram", choices=PSRAM_CHOICES, help="firmware cần PSRAM không (bắt buộc khi build không ghi)")
    p.add_argument("--build", action="append", help="chỉ đóng gói thư mục build này (lặp lại được)")
    p.add_argument("--no-fs", action="store_true", help="không tạo ảnh LittleFS từ thư mục data")
    p.add_argument("--nvs-csv", help="file CSV để nạp sẵn NVS (chỉ ghi ở chế độ Erase và Flash)")
    p.add_argument(
        "--keep-fs",
        action="store_true",
        help="chế độ Flash giữ NVS giữ cả phân vùng hệ tệp (mặc định: ghi lại, để có giao diện web mới)",
    )
    p.add_argument("--mklittlefs", help="đường dẫn mklittlefs (mặc định: tìm trong Arduino15)")
    p.set_defaults(func=cmd_package)

    p = sub.add_parser("compare", help="so bản đọc full flash với gói firmware")
    p.add_argument("dump", help="file đọc full flash từ chip mẫu")
    p.add_argument("reference", help="thư mục gói, manifest.json hoặc file full.bin")
    p.add_argument("--all", action="store_true", help="so cả vùng runtime (nvs, otadata, coredump, app1)")
    p.set_defaults(func=cmd_compare)
    p = sub.add_parser("worker", help="chạy một việc trên một cổng COM (giao diện gọi lệnh này)")
    p.add_argument("--port", required=True, help="cổng COM, ví dụ COM7")
    p.add_argument("--mode", required=True, choices=["info", "erase", "flash", "update", "read"])
    p.add_argument("--package", help="thư mục gói firmware (chế độ flash, update)")
    p.add_argument("--output", help="file lưu bản đọc full flash (chế độ read)")
    p.add_argument(
        "--baud", type=int, action="append", help="baud, lặp lại để thử lần lượt (mặc định 921600, 460800, 115200)"
    )
    p.add_argument("--no-reset", action="store_true", help="không reset chip sau khi xong")
    p.add_argument("--skip-macs", help="file danh sách MAC đã nạp (mỗi dòng một MAC): board có MAC này không bị ghi")
    p.add_argument("--text", action="store_true", help="in dạng chữ thay vì JSON")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("com-status", help="liệt kê cổng COM Windows đang lưu (cả cổng ẩn), số COM bị giữ")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_com_status)
    p = sub.add_parser("com-clean", help="gỡ cổng COM ẩn của chip nạp ESP32 (cần Administrator)")
    p.add_argument("--ids-file", help="file danh sách InstanceId cần gỡ, mỗi dòng một mục")
    p.add_argument("--dry-run", action="store_true", help="chỉ liệt kê, không gỡ")
    p.add_argument("--result", help="ghi kết quả JSON vào file này")
    p.set_defaults(func=cmd_com_clean)
    p = sub.add_parser("com-pin", help="cố định số COM theo lỗ cắm cho một loại chip (cần Administrator)")
    p.add_argument("--add", action="append", help="VID:PID cần cố định, ví dụ 1A86:55D3")
    p.add_argument("--remove", action="append", help="VID:PID bỏ cố định")
    p.add_argument("--result", help="ghi kết quả JSON vào file này")
    p.set_defaults(func=cmd_com_pin)

    p = sub.add_parser("printer-ports", help="đếm cổng COM thừa trong danh sách cổng của Add Printer")
    p.add_argument("--list", action="store_true", help="in cả danh sách mục thừa")
    p.set_defaults(func=cmd_printer_ports)
    p = sub.add_parser("printer-ports-clean", help="xóa cổng COM thừa khỏi danh sách cổng máy in (cần Administrator)")
    p.add_argument("--dry-run", action="store_true", help="chỉ liệt kê, không xóa")
    p.add_argument("--result", help="ghi kết quả JSON vào file này")
    p.set_defaults(func=cmd_printer_ports_clean)

    p = sub.add_parser("selftest", help="kiểm tra các thư viện cần dùng đã nạp được (dùng để thử bản exe)")
    p.add_argument("--gui", action="store_true", help="kiểm cả Qt và cửa sổ chính (nền offscreen)")
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser("gui", help="mở cửa sổ ứng dụng (mặc định khi chạy không có lệnh)")
    p.set_defaults(func=cmd_gui)

    args = parser.parse_args(argv)
    return args.func(args)
