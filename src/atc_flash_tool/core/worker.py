"""One job on one serial port: what a worker process does.

The GUI starts one worker process per COM port (esptool's logger is global to
a process, so ports cannot share one). The worker reports through `emit`,
which the command line turns into one JSON object per line on stdout:

    {"event": "stage", "stage": "connect", "attempt": 1, "baud": 921600}
    {"event": "chip", ...ChipInfo...}
    {"event": "progress", "stage": "write", "percent": 42}
    {"event": "log", "text": "..."}        (esptool output)
    {"event": "note", "text": "..."}       (worker message worth showing to the operator)
    {"event": "result", "ok": true, ...}

Every job ends with exactly one "result" event.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path

from .chips import format_size, normalize_chip_name
from .device import ChipInfo, Device
from .package import PackageError, load_manifest, verify_package
from .partitions import MAX_TABLE_SIZE, PartitionTable, PartitionTableError, parse_partition_table

Emit = Callable[[dict], None]

SECTOR = 0x1000
DEFAULT_BAUDS = (921600, 460800, 115200)


class Mode(StrEnum):
    INFO = "info"  # Chỉ đọc thông tin
    ERASE = "erase"  # Chỉ Erase
    FLASH = "flash"  # Erase và Flash (full.bin)
    UPDATE = "update"  # Flash giữ NVS (parts/, bỏ vùng preserveOnUpdate)
    READ = "read"  # Đọc full flash ra file


MODE_LABEL = {
    Mode.INFO: "Chỉ đọc thông tin",
    Mode.ERASE: "Chỉ Erase",
    Mode.FLASH: "Erase và Flash",
    Mode.UPDATE: "Flash giữ NVS",
    Mode.READ: "Đọc full flash",
}


@dataclass
class Job:
    port: str
    mode: Mode
    package: Path | None = None  # package folder (FLASH)
    output: Path | None = None  # dump file (READ)
    bauds: tuple[int, ...] = DEFAULT_BAUDS
    reset_after: bool = True
    skip_macs: frozenset[str] = frozenset()  # boards already done: report and write nothing


class JobError(RuntimeError):
    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.hint = hint


class SkipJob(JobError):
    """The board was already done (its MAC is in the results file): nothing written."""


@dataclass
class JobResult:
    ok: bool
    port: str
    mode: str
    chip: dict | None = None
    firmware: str | None = None
    sha256: str | None = None
    written_bytes: int = 0
    output: str | None = None
    seconds: float = 0.0
    baud: int | None = None
    error: str | None = None
    hint: str | None = None
    skipped: bool = False
    warnings: list[str] = field(default_factory=list)


# esptool / pyserial messages -> what the operator should do (Vietnamese)
_HINTS = [
    (
        "could not open port",
        "Cổng COM đang bị chương trình khác mở (Arduino IDE, Serial Monitor) hoặc board đã rút ra.",
    ),
    ("permissionerror", "Cổng COM đang bị chương trình khác mở (Arduino IDE, Serial Monitor)."),
    ("access is denied", "Cổng COM đang bị chương trình khác mở (Arduino IDE, Serial Monitor)."),
    ("no serial data received", "Board không vào chế độ nạp: giữ nút BOOT, bấm RST rồi thả BOOT, sau đó chạy lại."),
    ("failed to connect", "Board không vào chế độ nạp: giữ nút BOOT, bấm RST rồi thả BOOT, sau đó chạy lại."),
    ("wrong boot mode", "Board không vào chế độ nạp: giữ nút BOOT, bấm RST rồi thả BOOT, sau đó chạy lại."),
    ("timed out", "Mất kết nối giữa chừng: kiểm tra cáp USB, nguồn hub, thử baud thấp hơn."),
    ("serial exception", "Mất kết nối giữa chừng: kiểm tra cáp USB và nguồn hub."),
    ("md5 of file does not match", "Dữ liệu ghi bị lỗi: kiểm tra cáp USB, nguồn hub, thử baud thấp hơn."),
]


def hint_for(message: str) -> str | None:
    low = message.lower()
    return next((h for key, h in _HINTS if key in low), None)


# ---------------------------------------------------------------- compatibility


def find_target(manifest: dict, chip: str) -> dict | None:
    key = normalize_chip_name(chip)
    return next((t for t in manifest["targets"] if normalize_chip_name(t["chip"]) == key), None)


def check_compatibility(info: ChipInfo, target: dict | None, manifest: dict) -> tuple[list[str], list[str]]:
    """(errors, warnings) for writing `target` to the chip described by `info`."""
    errors: list[str] = []
    warnings: list[str] = []
    if target is None:
        have = ", ".join(t["chip"] for t in manifest["targets"])
        errors.append(f"chip {info.chip} không có trong gói (gói có: {have})")
        return errors, warnings
    need = int(target["minFlashSize"])
    if info.flash_size is None:
        warnings.append("không đọc được dung lượng flash của chip")
    elif info.flash_size < need:
        errors.append(f"flash của chip {format_size(info.flash_size)} nhỏ hơn mức gói cần {format_size(need)}")
    if target.get("psram") == "required":
        if info.psram is None and info.psram_detectable:
            errors.append("firmware cần PSRAM nhưng chip không có PSRAM")
        elif info.psram is None:
            warnings.append("firmware cần PSRAM; ESP32 không cho đọc PSRAM ngoài qua cổng nạp, hãy chắc board có PSRAM")
    if info.flash_encryption:
        errors.append("chip đã bật Flash Encryption, công cụ không nạp chip này")
    if info.secure_boot:
        errors.append("chip đã bật Secure Boot, công cụ không nạp chip này")
    return errors, warnings


# ---------------------------------------------------------------- data helpers


def nonblank_regions(image: bytes, merge_gap: int = 0x10000) -> list[tuple[int, bytes]]:
    """Cut an image into sector-aligned regions that are not all 0xFF.

    After a full erase the chip already reads 0xFF, so writing only these
    regions gives the same flash content as writing the whole image, much faster.
    Blank runs shorter than `merge_gap` are kept to avoid many tiny writes.
    """
    blank = b"\xff" * SECTOR
    spans: list[list[int]] = []
    for off in range(0, len(image), SECTOR):
        if image[off : off + SECTOR] == blank[: len(image[off : off + SECTOR])]:
            continue
        end = min(off + SECTOR, len(image))
        if spans and off - spans[-1][1] < merge_gap:
            spans[-1][1] = end
        else:
            spans.append([off, end])
    return [(a, image[a:b]) for a, b in spans]


# ---------------------------------------------------------------- the job


class Clock:
    def __init__(self):
        self.start = time.monotonic()

    def elapsed(self) -> float:
        return round(time.monotonic() - self.start, 1)


def run_job(job: Job, device_factory: Callable[[], Device], emit: Emit) -> JobResult:
    clock = Clock()
    result = JobResult(ok=False, port=job.port, mode=job.mode.value)
    try:
        _run(job, device_factory, emit, result)
        result.ok = True
    except JobError as e:
        result.error = str(e)
        result.hint = e.hint
        result.skipped = isinstance(e, SkipJob)
    except Exception as e:  # esptool FatalError, serial errors...
        msg = str(e) or type(e).__name__
        result.error = msg
        result.hint = hint_for(msg)
    result.seconds = clock.elapsed()
    emit({"event": "result", **asdict(result)})
    return result


def _load_package(job: Job) -> dict:
    if job.package is None:
        raise JobError("chưa chọn gói firmware")
    try:
        manifest = load_manifest(job.package)
    except PackageError as e:
        raise JobError(str(e)) from e
    problems = verify_package(manifest)
    if problems:
        raise JobError("gói firmware không còn nguyên vẹn: " + "; ".join(problems), "Tạo lại gói firmware.")
    return manifest


def _connect(job: Job, device_factory: Callable[[], Device], emit: Emit, baud: int) -> Device:
    emit({"event": "stage", "stage": "connect", "baud": baud})
    dev = device_factory()
    dev.connect(job.port, baud)
    return dev


def _run(job: Job, device_factory: Callable[[], Device], emit: Emit, result: JobResult) -> None:
    manifest = _load_package(job) if job.mode in (Mode.FLASH, Mode.UPDATE) else None
    if job.mode is Mode.READ and job.output is None:
        raise JobError("chưa chọn file lưu bản đọc flash")

    last_error: Exception | None = None
    for attempt, baud in enumerate(job.bauds, start=1):
        dev = None
        try:
            dev = _connect(job, device_factory, emit, baud)
            result.baud = baud
            emit({"event": "stage", "stage": "info"})
            info = dev.info()
            result.chip = asdict(info)
            emit({"event": "chip", **asdict(info)})
            if info.mac.upper() in job.skip_macs and job.mode not in (Mode.INFO, Mode.READ):
                raise SkipJob(
                    f"MAC {info.mac} đã nạp OK trước đó, bỏ qua",
                    "Board này đã có trong file kết quả. Bỏ tích “Bỏ qua board đã nạp” nếu muốn nạp lại.",
                )

            if job.mode is Mode.INFO:
                pass
            elif job.mode is Mode.ERASE:
                emit({"event": "stage", "stage": "erase"})
                dev.erase_all()
            elif job.mode is Mode.FLASH:
                _flash_full(dev, info, manifest, emit, result)
            elif job.mode is Mode.UPDATE:
                _flash_keep(dev, info, manifest, emit, result)
            elif job.mode is Mode.READ:
                dev = _read_full(job, dev, info, emit, result, lambda b: _connect(job, device_factory, emit, b))

            if job.reset_after:
                emit({"event": "stage", "stage": "reset"})
                dev.reset()
            return
        except JobError:
            raise  # not a link problem: a lower baud will not help
        except Exception as e:
            last_error = e
            more = attempt < len(job.bauds) and not _is_connect_failure(e)
            emit({"event": "retry" if more else "log", "text": f"lỗi ở {baud} baud: {e}", "baud": baud})
            if not more:
                raise
        finally:
            if dev is not None:
                dev.close()
    if last_error:  # pragma: no cover - loop always returns or raises
        raise last_error


_NO_RETRY = (
    "could not open port",
    "permissionerror",
    "access is denied",
    "failed to connect",
    "no serial data",
    "wrong boot mode",
)


def _is_connect_failure(e: Exception) -> bool:
    """The chip never answered: retrying at a lower baud only wastes time."""
    low = f"{type(e).__name__} {e}".lower()
    return any(k in low for k in _NO_RETRY)


def _checked_target(info: ChipInfo, manifest: dict, emit: Emit, result: JobResult) -> dict:
    target = find_target(manifest, info.chip)
    errors, warnings = check_compatibility(info, target, manifest)
    for w in warnings:
        emit({"event": "warning", "text": w})
    result.warnings = warnings
    if errors:
        raise JobError("; ".join(errors), "Kiểm tra lại board hoặc chọn đúng gói firmware.")
    return target


def _flash_full(dev: Device, info: ChipInfo, manifest: dict, emit: Emit, result: JobResult) -> None:
    target = _checked_target(info, manifest, emit, result)

    full_path = Path(manifest["_root"]) / target["full"]["file"]
    image = full_path.read_bytes()
    result.firmware = full_path.name
    result.sha256 = target["full"]["sha256"]

    emit({"event": "stage", "stage": "erase"})
    dev.erase_all()
    regions = nonblank_regions(image)
    result.written_bytes = sum(len(d) for _, d in regions)
    # esptool reports progress per region; the GUI combines them using these sizes
    emit(
        {
            "event": "stage",
            "stage": "write",
            "bytes": result.written_bytes,
            "regions": [{"offset": o, "size": len(d)} for o, d in regions],
        }
    )
    dev.write(regions)

    # Whole-chip check: MD5 computed on the chip over the full image size must
    # match the package. Also covers the blank regions that were not written.
    emit({"event": "stage", "stage": "verify"})
    expected = hashlib.md5(image).hexdigest()
    got = dev.md5(0, len(image)).lower()
    if got != expected:
        raise JobError(
            f"kiểm tra sau khi nạp: MD5 flash {got} khác gói {expected}",
            "Nạp lại; nếu vẫn lỗi, kiểm tra cáp USB và nguồn.",
        )


ERASE_CHECK_BLOCK = 0x10000


def _blank_blocks(dev: Device, offset: int, size: int) -> list[tuple[int, int, bool]]:
    """Split a region into runs of blank / non-blank 64 KB blocks, merging neighbours."""
    runs: list[tuple[int, int, bool]] = []
    pos = offset
    end = offset + size
    while pos < end:
        n = min(ERASE_CHECK_BLOCK - pos % ERASE_CHECK_BLOCK, end - pos)
        blank = dev.md5(pos, n).lower() == _blank_md5(n)
        if runs and runs[-1][2] == blank:
            start, length, _ = runs[-1]
            runs[-1] = (start, length + n, blank)
        else:
            runs.append((pos, n, blank))
        pos += n
    return runs


_BLANK_MD5: dict[int, str] = {}


def _blank_md5(n: int) -> str:
    if n not in _BLANK_MD5:
        _BLANK_MD5[n] = hashlib.md5(b"\xff" * n).hexdigest()
    return _BLANK_MD5[n]


def _align_up(n: int) -> int:
    return (n + SECTOR - 1) // SECTOR * SECTOR


def compare_partition_tables(on_chip: PartitionTable, target: dict) -> list[str]:
    """Differences between the chip's partition table and the package's, as messages."""
    want = {p["label"]: p for p in target["partitions"]}
    have = {p.label: p for p in on_chip.partitions}
    diffs = []
    for label, p in want.items():
        q = have.get(label)
        if q is None:
            diffs.append(f"chip không có phân vùng '{label}'")
        elif (q.type_name, q.subtype_name, q.offset, q.size) != (p["type"], p["subtype"], p["offset"], p["size"]):
            diffs.append(
                f"'{label}' trên chip ở 0x{q.offset:X} dài 0x{q.size:X}, gói cần 0x{p['offset']:X} dài 0x{p['size']:X}"
            )
    diffs += [f"chip có thêm phân vùng '{label}'" for label in have if label not in want]
    return diffs


def _flash_keep(dev: Device, info: ChipInfo, manifest: dict, emit: Emit, result: JobResult) -> None:
    """Write the package part by part, skipping the partitions in preserveOnUpdate.

    Only safe when the chip already has the same partition table: otherwise the
    kept NVS would no longer be where the new firmware looks for it.
    otadata is always written, so a chip that last booted app1 after an OTA
    starts the new app0 instead of the old app1.
    """
    target = _checked_target(info, manifest, emit, result)
    table_offset = int(target.get("partitionTableOffset", 0x8000))

    emit({"event": "stage", "stage": "check_table"})
    raw = dev.read(table_offset, MAX_TABLE_SIZE)
    hint = "Dùng chế độ Erase và Flash cho board này (NVS sẽ bị xóa)."
    try:
        on_chip = parse_partition_table(raw, table_offset)
    except PartitionTableError as e:
        raise JobError(f"không đọc được bảng phân vùng trên chip ({e}); chip chưa có firmware?", hint) from e
    if on_chip.md5_ok is False:
        raise JobError("bảng phân vùng trên chip hỏng (sai MD5)", hint)
    diffs = compare_partition_tables(on_chip, target)
    if diffs:
        raise JobError("bảng phân vùng trên chip khác gói: " + "; ".join(diffs), hint)

    keep = set(target.get("preserveOnUpdate", []))
    root = Path(manifest["_root"])
    regions: list[tuple[int, bytes]] = []
    skipped: list[str] = []
    for part in target["parts"]:
        if part.get("partition") in keep:
            skipped.append(part["partition"])
            continue
        regions.append((int(part["offset"]), (root / part["file"]).read_bytes()))
    if keep:
        emit({"event": "note", "text": "giữ nguyên: " + ", ".join(sorted(keep))})
    if skipped:
        emit({"event": "note", "text": "không ghi phần của gói trong vùng giữ: " + ", ".join(skipped)})

    full_path = root / target["full"]["file"]
    result.firmware = full_path.name
    result.sha256 = target["full"]["sha256"]

    # Blank (0xFF) stretches of a part are erased instead of written: same result
    # on the chip, much faster for a mostly empty 8 MB filesystem image.
    writes: list[tuple[int, bytes]] = []
    erases: list[tuple[int, int]] = []
    for off, data in regions:
        pos = 0
        for rel, chunk in nonblank_regions(data):
            if rel > pos:
                erases.append((off + pos, rel - pos))
            writes.append((off + rel, chunk))
            pos = rel + len(chunk)
        if pos < len(data):
            erases.append((off + pos, _align_up(len(data) - pos)))
    result.written_bytes = sum(len(d) for _, d in writes)
    if erases:
        emit({"event": "stage", "stage": "erase", "regions": [{"offset": o, "size": n} for o, n in erases]})
        skipped_blank = 0
        for off, size in erases:
            # A board updated before with the same layout is mostly blank there already,
            # and checking an MD5 on the chip is far faster than erasing. The firmware may
            # have written a few blocks at run time, so check block by block and erase
            # only the runs of blocks that are not blank.
            for blk_off, blk_size, blank in _blank_blocks(dev, off, size):
                if blank:
                    skipped_blank += blk_size
                else:
                    dev.erase_region(blk_off, blk_size)
        if skipped_blank:
            emit({"event": "note", "text": f"{skipped_blank // 1024} KB đã trống sẵn, không cần xóa"})
    emit(
        {
            "event": "stage",
            "stage": "write",
            "bytes": result.written_bytes,
            "regions": [{"offset": o, "size": len(d)} for o, d in writes],
        }
    )
    dev.write(writes)

    emit({"event": "stage", "stage": "verify"})
    for off, data in regions:
        got = dev.md5(off, len(data)).lower()
        if got != hashlib.md5(data).hexdigest():
            raise JobError(
                f"kiểm tra sau khi nạp: vùng 0x{off:X} sai MD5", "Nạp lại; nếu vẫn lỗi, kiểm tra cáp USB và nguồn."
            )


READ_CHUNK = 0x10000
READ_RETRIES = 4


def _read_full(
    job: Job, dev: Device, info: ChipInfo, emit: Emit, result: JobResult, reconnect: Callable[[int], Device]
) -> Device:
    """Read the whole flash in 64 KB chunks.

    A failed chunk is read again after reconnecting at the lowest baud;
    chunks already read are kept. Once the bad chunk is through, the link goes
    back to the starting baud (on CP210x the failures depend on the data, so one
    bad spot should not slow down the rest of the read). After every reconnect
    the MAC is checked, so a board swapped mid-read is caught.

    Returns the device in use (it may have been replaced by a reconnect).
    """
    if not info.flash_size:
        raise JobError("không đọc được dung lượng flash của chip")
    size = info.flash_size
    emit({"event": "stage", "stage": "read", "bytes": size})
    out = bytearray()
    bauds = list(job.bauds)
    start_idx = bauds.index(result.baud) if result.baud in bauds else 0
    baud_idx = start_idx
    last_percent = -1

    def relink(idx: int) -> Device:
        nonlocal dev
        dev.close()
        for attempt in range(READ_RETRIES):
            try:
                new = reconnect(bauds[idx])
            except Exception as e:
                if attempt == READ_RETRIES - 1:
                    raise
                emit({"event": "retry", "text": f"kết nối lại lỗi ({e}), thử lại"})
                time.sleep(0.5)
                continue
            mac = new.info().mac
            if mac != info.mac:
                new.close()
                raise JobError(f"board đã bị thay giữa chừng (MAC {mac}, lúc đầu {info.mac})")
            result.baud = bauds[idx]
            return new
        raise JobError("không kết nối lại được")  # pragma: no cover

    while len(out) < size:
        off = len(out)
        n = min(READ_CHUNK, size - off)
        for attempt in range(READ_RETRIES + 1):
            try:
                chunk = dev.read(off, n)
                if len(chunk) != n:
                    raise RuntimeError(f"đọc 0x{off:X}: nhận {len(chunk)} byte, cần {n}")
                break
            except JobError:
                raise
            except Exception as e:
                if attempt == READ_RETRIES:
                    raise
                # Middle bauds fail on the same data too (seen on CP210x): go straight to the lowest.
                baud_idx = len(bauds) - 1
                emit({"event": "retry", "text": f"đọc lỗi ở 0x{off:X} ({e}), đọc lại ở {bauds[baud_idx]} baud"})
                dev = relink(baud_idx)
        out += chunk
        if baud_idx != start_idx and len(out) < size:
            baud_idx = start_idx
            emit({"event": "note", "text": f"qua đoạn lỗi, quay lại {bauds[baud_idx]} baud"})
            dev = relink(baud_idx)
        percent = 100 * len(out) // size
        if percent != last_percent:
            last_percent = percent
            emit({"event": "progress", "stage": "reading", "percent": percent})
    output = Path(job.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(bytes(out))
    result.output = str(output)
    result.written_bytes = len(out)
    return dev
