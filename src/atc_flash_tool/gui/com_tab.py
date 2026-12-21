"""Tab "Dọn COM": status, remove hidden ports, pin COM numbers to USB sockets, clean the Add Printer port list."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import comports, printerports
from ..core.comports import ComDevice
from .settings import Settings
from .theme import mark_danger


class Backend:
    """What the dialog does on Windows; tests replace it."""

    def load(self) -> tuple[list[ComDevice], set[int], set[str]]:
        return comports.list_com_devices(), comports.read_comdb(), comports.read_pins()

    def run_elevated(self, args: list[str]) -> int:
        return comports.run_elevated(args)

    def printer_ports(self) -> tuple[list[str], list[str]]:
        return printerports.find_stale()

    def backup_printer_ports(self, path: Path) -> bool:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        key = "HKLM\\" + printerports.PORTS_KEY
        proc = subprocess.run(["reg.exe", "export", key, str(path), "/y"], capture_output=True, creationflags=flags)
        return proc.returncode == 0

    def backup_comdb(self, path: Path) -> bool:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        key = r"HKLM\SYSTEM\CurrentControlSet\Control\COM Name Arbiter"
        proc = subprocess.run(["reg.exe", "export", key, str(path), "/y"], capture_output=True, creationflags=flags)
        return proc.returncode == 0


class Worker(QThread):
    done = Signal(object)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(("ok", self.fn()))
        except Exception as e:
            self.done.emit(("error", f"{type(e).__name__}: {e}"))


def _wrapped(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


class ComPortsTab(QWidget):
    def __init__(self, settings: Settings, can_change=lambda: None, backend: Backend | None = None, parent=None):
        """`can_change()` returns a reason why changes are refused now (boards being flashed), or None.

        Nothing is read until `ensure_loaded()` (first time the tab is shown): listing ports takes a few seconds.
        """
        super().__init__(parent)
        self.settings = settings
        self.can_change = can_change
        self.backend = backend or Backend()
        self._did_load = False
        self._writing = False
        self.devices: list[ComDevice] = []
        self.candidates: list[tuple[ComDevice, bool]] = []
        self.pins: set[str] = set()
        self.targets: dict[str, dict] = {}
        self.printer_stale: list[str] = []
        self._worker: Worker | None = None
        self._build_ui()

    # ------------------------------------------------------------ ui

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        self.summary = QLabel("Đang đọc danh sách cổng COM...")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)

        columns = QHBoxLayout()
        lay.addLayout(columns, 1)
        box = QGroupBox("Dọn cổng ẩn")
        v = QVBoxLayout(box)
        v.addWidget(
            _wrapped(
                "Cổng của board đã rút vẫn được Windows giữ lại cùng số COM. Cổng của chip nạp ESP32 được tích sẵn;"
                " cổng khác (Bluetooth, modem, thiết bị lạ) phải tự tích. Cổng đang cắm không bao giờ bị gỡ."
            )
        )
        self.hidden_table = QTableWidget(0, 5)
        self.hidden_table.setHorizontalHeaderLabels(["", "Cổng", "Chip", "Số serial", "Tên"])
        self.hidden_table.verticalHeader().setVisible(False)
        self.hidden_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.hidden_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for col, w in enumerate((28, 70, 80, 105)):
            self.hidden_table.setColumnWidth(col, w)
        self.hidden_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.hidden_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.hidden_table, 1)
        row = QHBoxLayout()
        self.btn_clean = mark_danger(QPushButton("Dọn các cổng đã tích..."))
        self.btn_clean.clicked.connect(self.clean)
        row.addWidget(self.btn_clean)
        row.addStretch(1)
        v.addLayout(row)
        columns.addWidget(box, 5)

        box = QGroupBox("Cố định số COM theo lỗ cắm")
        v = QVBoxLayout(box)
        v.addWidget(
            _wrapped(
                "Windows bỏ qua số serial của loại chip được cố định: mọi board cùng loại cắm vào cùng một lỗ dùng"
                " lại một số COM. Áp dụng cho cả máy; rút ra cắm lại board sau khi đổi."
            )
        )
        self.pin_table = QTableWidget(0, 4)
        self.pin_table.setHorizontalHeaderLabels(["", "Chip", "Số cổng lưu", "Trạng thái"])
        self.pin_table.verticalHeader().setVisible(False)
        self.pin_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for col, w in enumerate((28, 190, 70)):
            self.pin_table.setColumnWidth(col, w)
        self.pin_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.pin_table, 1)
        row = QHBoxLayout()
        self.btn_pin = QPushButton("Cố định loại đã tích")
        self.btn_pin.clicked.connect(lambda: self.pin(True))
        self.btn_unpin = QPushButton("Bỏ cố định loại đã tích")
        self.btn_unpin.clicked.connect(lambda: self.pin(False))
        row.addWidget(self.btn_pin)
        row.addWidget(self.btn_unpin)
        row.addStretch(1)
        v.addLayout(row)
        columns.addWidget(box, 4)

        box = QGroupBox("Danh sách cổng của Add Printer")
        v = QHBoxLayout(box)
        self.printer_label = _wrapped("Đang đọc...")
        v.addWidget(self.printer_label, 1)
        self.btn_printer = mark_danger(QPushButton("Dọn cổng COM thừa..."))
        self.btn_printer.setToolTip("Xóa các cổng COMn: không còn thiết bị khỏi danh sách; khởi động lại dịch vụ in")
        self.btn_printer.clicked.connect(self.clean_printer_ports)
        self.btn_printer.setEnabled(False)
        v.addWidget(self.btn_printer)
        lay.addWidget(box)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        lay.addWidget(self.log)
        row = QHBoxLayout()
        self.btn_reload = QPushButton("Đọc lại")
        self.btn_reload.clicked.connect(self.reload)
        row.addWidget(self.btn_reload)
        row.addStretch(1)
        lay.addLayout(row)

    # ------------------------------------------------------------ loading

    def _busy(self, on: bool) -> None:
        for b in (self.btn_clean, self.btn_pin, self.btn_unpin, self.btn_reload):
            b.setEnabled(not on)
        self.btn_printer.setEnabled(not on and bool(self.printer_stale))

    def _run(self, fn, then, writes: bool = False) -> None:
        """`writes`: the job changes Windows (clean, pin): flashing is refused meanwhile. Reading never blocks."""
        self._busy(True)
        self._writing = writes
        self._worker = Worker(fn, self)
        self._worker.done.connect(lambda res: (setattr(self, "_writing", False), self._busy(False), then(res)))
        self._worker.start()

    @property
    def busy(self) -> bool:
        """True while a job that changes Windows runs (not while only reading)."""
        return self._writing

    def wait_idle(self) -> None:
        if self._worker is not None:
            self._worker.wait()

    def ensure_loaded(self) -> None:
        if self._did_load:
            return
        self._did_load = True
        if sys.platform != "win32" and type(self.backend) is Backend:
            self.summary.setText("Chức năng này chỉ có trên Windows.")
            for b in (self.btn_clean, self.btn_pin, self.btn_unpin, self.btn_reload, self.btn_printer):
                b.setEnabled(False)
            return
        self.reload()

    def reload(self) -> None:
        self.summary.setText("Đang đọc danh sách cổng COM...")
        self._run(self.backend.load, self._loaded)

    def _loaded(self, res) -> None:
        kind, value = res
        if kind == "error":
            self.summary.setText(f"<span style='color:#b00020'>Không đọc được cổng COM: {value}</span>")
            return
        self.devices, reserved, self.pins = value
        usb = self.settings.usb_ids
        self.summary.setText(comports.summarize(self.devices, reserved).text(usb))
        self.candidates = comports.cleanup_candidates(self.devices, usb, self.pins)
        self.hidden_table.setRowCount(len(self.candidates))
        for r, (d, ticked) in enumerate(self.candidates):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            check.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            self.hidden_table.setItem(r, 0, check)
            chip = usb.get(d.usb_id or "", d.usb_id or ("Bluetooth/khác" if not d.is_usb else "USB lạ"))
            name = d.name
            if comports.is_pinned_socket_slot(d, self.pins):
                name += " — số COM của lỗ cắm đang trống (giữ lại)"
            for c, text in enumerate((d.port or "?", chip, d.serial or "", name), start=1):
                item = QTableWidgetItem(text)
                item.setToolTip(d.instance_id)
                self.hidden_table.setItem(r, c, item)
        self.targets = comports.pin_targets(self.devices, usb)
        self.pin_table.setRowCount(len(self.targets))
        for r, (usb_id, t) in enumerate(sorted(self.targets.items(), key=lambda kv: (-kv[1]["ports"], kv[0]))):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            check.setCheckState(Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, usb_id)
            self.pin_table.setItem(r, 0, check)
            pinned = usb_id in self.pins
            mine = usb_id in self.settings.pinned_by_tool
            state = (
                "Đã cố định" if pinned and mine else "Đã cố định sẵn (không phải công cụ này đặt)" if pinned else "Chưa"
            )
            for c, text in enumerate((f"{usb.get(usb_id, usb_id)} ({usb_id})", str(t["ports"]), state), start=1):
                self.pin_table.setItem(r, c, QTableWidgetItem(text))
        if hasattr(self.backend, "printer_ports"):
            self.printer_label.setText("Đang đọc danh sách cổng của Add Printer...")
            self._run(self.backend.printer_ports, self._printer_loaded)

    def _printer_loaded(self, res) -> None:
        kind, value = res
        if kind == "error":
            self.printer_stale = []
            self.printer_label.setText(
                f"<span style='color:#b00020'>Không đọc được danh sách cổng máy in: {value}</span>"
            )
            self.btn_printer.setEnabled(False)
            return
        entries, self.printer_stale = value
        self.printer_label.setText(printerports.summary_text(entries, self.printer_stale))
        self.btn_printer.setEnabled(bool(self.printer_stale))

    # ------------------------------------------------------------ actions

    def ticked_hidden(self) -> list[ComDevice]:
        return [
            d
            for r, (d, _) in enumerate(self.candidates)
            if self.hidden_table.item(r, 0).checkState() == Qt.CheckState.Checked
        ]

    def ticked_types(self) -> list[str]:
        out = []
        for r in range(self.pin_table.rowCount()):
            item = self.pin_table.item(r, 0)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        return out

    def _refused(self) -> bool:
        reason = self.can_change()
        if reason:
            QMessageBox.warning(self, "Cổng COM", reason)
            return True
        return False

    def _work_dir(self) -> Path:
        folder = self.settings.log_folder() / "com"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def clean(self) -> None:
        chosen = self.ticked_hidden()
        if not chosen:
            QMessageBox.information(self, "Dọn cổng ẩn", "Chưa tích cổng nào.")
            return
        if self._refused():
            return
        names = ", ".join(d.port or "?" for d in chosen[:12]) + (" ..." if len(chosen) > 12 else "")
        ans = QMessageBox.question(
            self,
            "Dọn cổng ẩn",
            f"Gỡ {len(chosen)} cổng ẩn ({names}) và trả lại số COM của chúng?\n\n"
            "Windows sẽ hỏi quyền Administrator. Board của cổng đã gỡ cắm lại thì Windows tạo lại cổng.",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = self._work_dir()
        backup = folder / f"{stamp}_truoc-khi-don.csv"
        with open(backup, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["cong", "vid_pid", "serial", "ten", "instance_id"])
            for d in chosen:
                w.writerow([d.port or "", d.usb_id or "", d.serial or "", d.name, d.instance_id])
        reg_ok = self.backend.backup_comdb(folder / f"{stamp}_ComNameArbiter.reg")
        ids_file = Path(tempfile.gettempdir()) / f"atc-com-clean-{stamp}.txt"
        ids_file.write_text("\n".join(d.instance_id for d in chosen), encoding="utf-8")
        result_file = folder / f"{stamp}_ket-qua-don.json"
        self.log.appendPlainText(
            f"Đã lưu danh sách vào {backup}" + ("" if reg_ok else " (không xuất được bảng số COM)")
        )
        args = ["com-clean", "--ids-file", str(ids_file), "--result", str(result_file)]
        self._run(lambda: self.backend.run_elevated(args), lambda res: self._cleaned(res, result_file), writes=True)

    def _cleaned(self, res, result_file: Path) -> None:
        kind, code = res
        if kind == "error" or code == -1:
            self.log.appendPlainText("Không chạy được với quyền Administrator (đã bấm No?). Không có gì thay đổi.")
            return
        try:
            results = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.log.appendPlainText(f"Tiến trình Administrator kết thúc (mã {code}) nhưng không có kết quả.")
            self.reload()
            return
        removed = sum(1 for r in results if r.get("instance_id") and r.get("ok") and not r.get("skipped"))
        skipped = sum(1 for r in results if r.get("skipped"))
        failed = [r for r in results if not r.get("ok") and not r.get("skipped")]
        released = [r["com"] for r in results if r.get("action") == "release" and r.get("ok")]
        self.log.appendPlainText(
            f"Đã gỡ {removed} cổng, bỏ qua {skipped}, lỗi {len(failed)}"
            + (f"; nhả thêm số COM {', '.join(map(str, released))}" if released else "")
            + f". Chi tiết: {result_file}"
        )
        for r in failed:
            self.log.appendPlainText(
                f"  LỖI {r.get('port') or r.get('instance_id')}: {r.get('error') or r.get('output')}"
            )
        self.reload()

    def clean_printer_ports(self) -> None:
        stale = list(self.printer_stale)
        if not stale:
            return
        if self._refused():
            return
        ans = QMessageBox.question(
            self,
            "Dọn cổng máy in",
            f"Xóa {len(stale)} cổng COM không còn thiết bị khỏi danh sách cổng của Add Printer?\n\n"
            "Không đụng tới cổng máy in đang dùng và cổng COM1-COM4. Dịch vụ in (Print Spooler) sẽ khởi động "
            "lại vài giây, lệnh in đang chạy bị gián đoạn. Windows sẽ hỏi quyền Administrator.",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = self._work_dir()
        reg_ok = self.backend.backup_printer_ports(folder / f"{stamp}_CongMayIn.reg")
        self.log.appendPlainText(
            f"Đã lưu bản sao lưu {folder / (stamp + '_CongMayIn.reg')}" if reg_ok else "Không xuất được bản sao lưu"
        )
        if not reg_ok:
            QMessageBox.warning(self, "Dọn cổng máy in", "Không sao lưu được danh sách cổng, không dọn.")
            return
        result_file = folder / f"{stamp}_ket-qua-cong-may-in.json"
        args = ["printer-ports-clean", "--result", str(result_file)]
        self._run(
            lambda: self.backend.run_elevated(args), lambda res: self._printer_cleaned(res, result_file), writes=True
        )

    def _printer_cleaned(self, res, result_file: Path) -> None:
        kind, code = res
        if kind == "error" or code == -1:
            self.log.appendPlainText("Không chạy được với quyền Administrator (đã bấm No?). Không có gì thay đổi.")
            return
        try:
            results = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.log.appendPlainText(f"Tiến trình Administrator kết thúc (mã {code}) nhưng không có kết quả.")
            self.reload()
            return
        removed = sum(1 for r in results if r.get("entry") and r.get("ok"))
        failed = [r for r in results if not r.get("ok") and not r.get("skipped")]
        spooler = next((r for r in results if r.get("action") == "restart-spooler"), None)
        self.log.appendPlainText(
            f"Đã xóa {removed} cổng khỏi danh sách máy in, lỗi {len(failed)}"
            + ("; đã khởi động lại dịch vụ in" if spooler and spooler.get("ok") else "")
            + f". Chi tiết: {result_file}"
        )
        for r in failed:
            self.log.appendPlainText(f"  LỖI {r.get('entry') or r.get('action')}: {r.get('error')}")
        self.reload()

    def pin(self, on: bool) -> None:
        types = self.ticked_types()
        if not types:
            QMessageBox.information(self, "Cố định số COM", "Chưa tích loại chip nào.")
            return
        if self._refused():
            return
        if not on:
            foreign = [t for t in types if t in self.pins and t not in self.settings.pinned_by_tool]
            if foreign:
                QMessageBox.warning(
                    self,
                    "Bỏ cố định",
                    "Không bỏ cố định loại chip mà công cụ này không đặt: " + ", ".join(foreign),
                )
                return
        what = "Cố định" if on else "Bỏ cố định"
        ans = QMessageBox.question(
            self,
            what,
            f"{what} số COM theo lỗ cắm cho: {', '.join(types)}?\n\nWindows sẽ hỏi quyền Administrator. "
            "Sau đó rút ra cắm lại các board loại này; số COM của chúng sẽ đổi một lần.",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        result_file = self._work_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}_ket-qua-co-dinh.json"
        args = ["com-pin", "--result", str(result_file)]
        for t in types:
            args += ["--add" if on else "--remove", t]
        self._run(
            lambda: self.backend.run_elevated(args), lambda res: self._pinned(res, result_file, types, on), writes=True
        )

    def _pinned(self, res, result_file: Path, types: list[str], on: bool) -> None:
        kind, code = res
        if kind == "error" or code == -1:
            self.log.appendPlainText("Không chạy được với quyền Administrator (đã bấm No?). Không có gì thay đổi.")
            return
        try:
            results = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            results = []
        ok = {r["usb_id"] for r in results if r.get("ok")}
        mine = set(self.settings.pinned_by_tool)
        mine = mine | ok if on else mine - ok
        self.settings.pinned_by_tool = sorted(mine)
        for t in types:
            state = "xong" if t in ok else "LỖI"
            self.log.appendPlainText(f"{'Cố định' if on else 'Bỏ cố định'} {t}: {state}")
        if ok:
            self.log.appendPlainText("Rút ra cắm lại các board loại này để Windows áp dụng.")
        self.reload()
