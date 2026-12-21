"""Tab "Nạp hàng loạt": stations table, mode, package, start/stop."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSplitter,
    QStyledItemDelegate,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..core.chips import format_size
from ..core.mac_resolver import normalize_mac
from ..core.package import PackageError, load_manifest, verify_package
from ..core.worker import MODE_LABEL, Job, Mode
from .port_arbiter import FLASH, PortArbiter
from .ports import PortInfo, StationRegistry, filter_ports, list_ports, usb_chip_name
from .results import ResultLog, done_macs, export_xlsx, package_label, result_row, write_rows
from .runner import WorkerProcess, output_path
from .settings import Settings
from .station import MAX_LOG_LINES, StationState, Status
from .theme import mark_danger

COLUMNS = ["", "Trạm", "Cổng", "Chip USB", "Chip", "MAC", "Flash", "Tiến trình", "Kết quả"]
COL_CHECK, COL_STATION, COL_PORT, COL_USB, COL_CHIP, COL_MAC, COL_FLASH, COL_PROGRESS, COL_RESULT = range(9)

MODE_ORDER = [Mode.UPDATE, Mode.FLASH, Mode.ERASE, Mode.INFO, Mode.READ]
MODE_TIP = {
    Mode.UPDATE: "Ghi firmware mới, giữ NVS (cấu hình WiFi, Preferences). Cần bảng phân vùng trên chip giống gói.",
    Mode.FLASH: "Xóa toàn bộ flash rồi ghi full.bin. NVS bị xóa.",
    Mode.ERASE: "Chỉ xóa toàn bộ flash. NVS và firmware bị xóa.",
    Mode.INFO: "Chỉ đọc chip, MAC, flash, PSRAM, bảo mật. Không ghi gì.",
    Mode.READ: "Đọc toàn bộ flash ra file (sao lưu). Không ghi gì.",
}
NEEDS_PACKAGE = (Mode.UPDATE, Mode.FLASH)
DESTRUCTIVE = (Mode.FLASH, Mode.ERASE)
WRITES = (Mode.UPDATE, Mode.FLASH, Mode.ERASE)
REPLUG_S = 1.5  # a port gone at least this long and back is a new board

_NO_PARENT = QModelIndex()

COLOR_OK = QColor("#d8f3dc")
COLOR_ERROR = QColor("#ffd6d6")
COLOR_RUNNING = QColor("#fff4cc")
COLOR_SKIPPED = QColor("#e3e8f5")
COLOR_GONE = QColor("#9a9a9a")


@dataclass
class Station:
    key: str
    number: int
    port: PortInfo
    connected: bool = True
    checked: bool = False  # a newly plugged board is never ticked on its own
    state: StationState = field(default_factory=StationState)
    worker: WorkerProcess | None = None
    pending: Job | None = None
    gone_since: float | None = None  # when the port disappeared (auto-run waits for a real replug)

    @property
    def busy(self) -> bool:
        return self.state.status in (Status.RUNNING, Status.QUEUED)


class StationModel(QAbstractTableModel):
    def __init__(self, usb_ids: Callable[[], dict[str, str]], parent=None):
        super().__init__(parent)
        self.stations: list[Station] = []
        self._usb_ids = usb_ids

    def rowCount(self, parent=_NO_PARENT):
        return 0 if parent.isValid() else len(self.stations)

    def columnCount(self, parent=_NO_PARENT):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def flags(self, index):
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == COL_CHECK:
            f |= Qt.ItemFlag.ItemIsUserCheckable
        return f

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        s = self.stations[index.row()]
        col = index.column()
        st = s.state
        if role == Qt.ItemDataRole.CheckStateRole and col == COL_CHECK:
            return Qt.CheckState.Checked if s.checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_STATION:
                return f"Trạm {s.number}"
            if col == COL_PORT:
                return s.port.device if s.connected else f"{s.port.device} (đã rút)"
            if col == COL_USB:
                return usb_chip_name(s.port, self._usb_ids())
            if col == COL_CHIP:
                return st.chip_text
            if col == COL_MAC:
                return st.mac
            if col == COL_FLASH:
                return st.flash_text
            if col == COL_PROGRESS:
                return st.progress_text
            if col == COL_RESULT:
                return st.message
        if role == Qt.ItemDataRole.UserRole and col == COL_PROGRESS:
            if st.status is Status.RUNNING:
                return st.percent if st.percent is not None else -1
            return 100 if st.status is Status.OK else None
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_RESULT and st.hint:
                return f"{st.message}\nGợi ý: {st.hint}"
            if col == COL_PORT:
                return f"{s.port.description}\nVị trí USB: {s.port.location or '?'}"
        if role == Qt.ItemDataRole.BackgroundRole:
            color = {
                Status.OK: COLOR_OK,
                Status.ERROR: COLOR_ERROR,
                Status.RUNNING: COLOR_RUNNING,
                Status.SKIPPED: COLOR_SKIPPED,
            }.get(st.status)
            return QBrush(color) if color else None
        if role == Qt.ItemDataRole.ForegroundRole and not s.connected:
            return QBrush(COLOR_GONE)
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == COL_CHECK:
            self.stations[index.row()].checked = Qt.CheckState(value) == Qt.CheckState.Checked
            self.dataChanged.emit(index, index)
            return True
        return False

    def row_of(self, station: Station) -> int:
        return self.stations.index(station)

    def refresh(self, station: Station) -> None:
        row = self.row_of(station)
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def set_stations(self, stations: list[Station]) -> None:
        self.beginResetModel()
        self.stations = stations
        self.endResetModel()


class ProgressDelegate(QStyledItemDelegate):
    """Solid bar drawn by hand: native Windows 11 bars are a thin line, hard to read from afar."""

    FILL = QColor("#2f80d1")
    TRACK = QColor("#ffffff")
    BORDER = QColor("#9aa7b4")

    def paint(self, painter, option, index):
        value = index.data(Qt.ItemDataRole.UserRole)
        if value is None:
            return super().paint(painter, option, index)
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        if background is not None:
            painter.fillRect(option.rect, background)
        rect = option.rect.adjusted(3, 3, -4, -4)
        painter.save()
        painter.setPen(self.BORDER)
        painter.setBrush(self.TRACK)
        painter.drawRect(rect)
        inner = rect.adjusted(1, 1, 0, 0)
        if value < 0:  # busy: striped full bar
            fill = QColor(self.FILL)
            fill.setAlpha(110)
            painter.fillRect(inner, QBrush(fill, Qt.BrushStyle.BDiagPattern))
            done = 0
        else:
            done = int(inner.width() * min(value, 100) / 100)
            painter.fillRect(inner.adjusted(0, 0, done - inner.width(), 0), self.FILL)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        # text white over the filled part, dark over the rest
        painter.setPen(QColor("#1b1b1b"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        if done > 0:
            painter.setClipRect(inner.adjusted(0, 0, done - inner.width(), 0))
            painter.setPen(QColor("#ffffff"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class PortScanner(QThread):
    """Lists serial ports every `interval_ms` in the background."""

    ports_found = Signal(list)

    def __init__(self, lister: Callable[[], list[PortInfo]], parent=None, interval_ms: int = 1000):
        super().__init__(parent)
        self.lister = lister
        self.interval_ms = interval_ms

    def run(self) -> None:
        while not self.isInterruptionRequested():
            try:
                self.ports_found.emit(self.lister())
            except Exception:  # a port vanishing while listing; next round tries again
                pass
            for _ in range(self.interval_ms // 50):
                if self.isInterruptionRequested():
                    return
                self.msleep(50)


class FlashTab(QWidget):
    counts_changed = Signal(str)

    def __init__(
        self,
        settings: Settings,
        port_lister: Callable[[], list[PortInfo]] = list_ports,
        parent=None,
        arbiter: PortArbiter | None = None,
    ):
        super().__init__(parent)
        self.settings = settings
        self.arbiter = arbiter or PortArbiter(self)
        self.port_lister = port_lister
        self.registry = StationRegistry(settings.stations)
        self.manifest: dict | None = None
        self.queue: list[Station] = []
        self.session_ok = 0
        self.session_err = 0
        self.session_skipped = 0
        self.result_log = ResultLog(settings.log_folder(), time.time())
        self._rows: list[dict[str, str]] = []  # every row of the session (Excel export)
        self._unsaved_rows: list[dict[str, str]] = []  # CSV locked (open in Excel): retried every few seconds
        self._csv_error = ""
        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(5000)
        self._retry_timer.timeout.connect(self.flush_rows)
        self.auto_run = False
        self.start_blocker = lambda: None  # reason why nothing may start now (set by the main window), or None
        self._skip_macs: frozenset[str] = frozenset()
        self._dirty: set[int] = set()
        self._shown_log: tuple[int, int] | None = None  # (station id, lines shown)
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(150)
        self._flush_timer.timeout.connect(self._flush)
        self._build_ui()
        self._apply_lock_state()
        # Listing ports can take 300 ms on Windows: do it off the GUI thread.
        self.scanner = PortScanner(self.port_lister, self)
        self.scanner.ports_found.connect(self.apply_ports)
        self.scanner.start()
        if settings.last_package:
            self.set_package(Path(settings.last_package), quiet=True)
        self.scan()

    # ------------------------------------------------------------ ui

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("Gói firmware:"))
        self.pkg_edit = QLineEdit()
        self.pkg_edit.setReadOnly(True)
        self.pkg_edit.setPlaceholderText("Chọn thư mục gói (có manifest.json) do tab Đóng gói tạo")
        row.addWidget(self.pkg_edit, 1)
        self.btn_pkg = QPushButton("Chọn gói...")
        self.btn_pkg.clicked.connect(self._choose_package)
        row.addWidget(self.btn_pkg)
        lay.addLayout(row)
        self.pkg_info = QLabel("Chưa chọn gói")
        self.pkg_info.setWordWrap(True)
        lay.addWidget(self.pkg_info)

        row = QHBoxLayout()
        row.addWidget(QLabel("Chế độ:"))
        self.mode_group = QButtonGroup(self)
        for i, mode in enumerate(MODE_ORDER):
            rb = QRadioButton(MODE_LABEL[mode])
            rb.setToolTip(MODE_TIP[mode])
            self.mode_group.addButton(rb, i)
            row.addWidget(rb)
            if mode.value == self.settings.mode:
                rb.setChecked(True)
        if self.mode_group.checkedId() < 0:
            self.mode_group.button(0).setChecked(True)
        self.mode_group.idClicked.connect(self._mode_changed)
        row.addStretch(1)
        lay.addLayout(row)

        row = QHBoxLayout()
        self.btn_start = QPushButton("Bắt đầu")
        self.btn_start.setStyleSheet("font-weight: bold; padding: 4px 18px;")
        self.btn_start.clicked.connect(self.start_checked)
        self.btn_stop = mark_danger(QPushButton("Dừng"))
        self.btn_stop.clicked.connect(self.stop_all)
        self.btn_scan = QPushButton("Quét cổng")
        self.btn_scan.clicked.connect(self.scan)
        self.btn_all = QPushButton("Chọn tất cả")
        self.btn_all.clicked.connect(lambda: self._check_all(True))
        self.btn_none = QPushButton("Bỏ chọn")
        self.btn_none.clicked.connect(lambda: self._check_all(False))
        self.btn_clear = QPushButton("Xóa dòng đã rút")
        self.btn_clear.clicked.connect(self.remove_unplugged)
        self.chk_all_ports = QCheckBox("Hiện mọi cổng USB")
        self.chk_all_ports.setToolTip("Hiện cả cổng có VID:PID không nằm trong danh sách chip USB-UART của ESP32")
        self.chk_all_ports.setChecked(self.settings.show_all_ports)
        self.chk_all_ports.toggled.connect(self._toggle_all_ports)
        for w in (self.btn_start, self.btn_stop, self.btn_scan, self.btn_all, self.btn_none, self.btn_clear):
            row.addWidget(w)
        row.addWidget(self.chk_all_ports)
        row.addStretch(1)
        lay.addLayout(row)

        row = QHBoxLayout()
        self.chk_auto = QCheckBox("Tự chạy khi cắm")
        self.chk_auto.setToolTip("Board cắm vào trạm là chạy ngay chế độ đang chọn, không hỏi lại")
        self.chk_auto.toggled.connect(self._toggle_auto)
        row.addWidget(self.chk_auto)
        self.chk_skip = QCheckBox("Bỏ qua board đã nạp")
        self.chk_skip.setToolTip("Board có MAC đã nạp OK trong các file kết quả thì không ghi lại, báo BỎ QUA")
        self.chk_skip.setChecked(self.settings.skip_done)
        self.chk_skip.toggled.connect(lambda on: setattr(self.settings, "skip_done", on))
        row.addWidget(self.chk_skip)
        self.btn_excel = QPushButton("Xuất Excel")
        self.btn_excel.clicked.connect(self.export_excel)
        row.addWidget(self.btn_excel)
        self.btn_logs = QPushButton("Mở thư mục kết quả")
        self.btn_logs.clicked.connect(self._open_log_folder)
        row.addWidget(self.btn_logs)
        self.lock_label = QLabel()
        row.addWidget(self.lock_label)
        row.addStretch(1)
        lay.addLayout(row)

        split = QSplitter(Qt.Orientation.Vertical)
        self.model = StationModel(lambda: self.settings.usb_ids, self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(COL_PROGRESS, ProgressDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)  # thick progress bars, readable from afar
        self.table.setAlternatingRowColors(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for col, width in (
            (COL_CHECK, 28),
            (COL_STATION, 64),
            (COL_PORT, 110),
            (COL_USB, 90),
            (COL_CHIP, 240),
            (COL_MAC, 130),
            (COL_FLASH, 110),
            (COL_PROGRESS, 170),
        ):
            self.table.setColumnWidth(col, width)
        hh.setStretchLastSection(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._show_log())
        split.addWidget(self.table)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setPlaceholderText("Bấm vào một dòng để xem nhật ký của trạm đó")
        split.addWidget(self.log_view)
        split.setSizes([420, 180])
        lay.addWidget(split, 1)

    # ------------------------------------------------------------ package

    def _choose_package(self) -> None:
        start = self.settings.last_package or self.settings.package_out or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn manifest.json của gói", start, "manifest.json (manifest.json)"
        )
        if path:
            self.set_package(Path(path).parent)

    def set_package(self, path: Path, quiet: bool = False) -> bool:
        try:
            manifest = load_manifest(path)
            problems = verify_package(manifest)
        except (PackageError, OSError) as e:
            self.manifest = None
            self.pkg_edit.setText(str(path))
            self.pkg_info.setText(f"<span style='color:#b00020'>Gói không dùng được: {e}</span>")
            if not quiet:
                QMessageBox.warning(self, "Gói firmware", f"Gói không dùng được:\n{e}")
            return False
        if problems:
            self.manifest = None
            self.pkg_edit.setText(str(path))
            self.pkg_info.setText("<span style='color:#b00020'>Gói bị thay đổi sau khi tạo: " + "; ".join(problems))
            if not quiet:
                QMessageBox.warning(self, "Gói firmware", "Gói bị thay đổi sau khi tạo:\n" + "\n".join(problems))
            return False
        self.manifest = manifest
        self.pkg_edit.setText(str(path))
        self.pkg_info.setText(self.package_summary(manifest))
        self.settings.last_package = str(path)
        return True

    @staticmethod
    def package_summary(m: dict) -> str:
        targets = []
        for t in m["targets"]:
            psram = ", cần PSRAM" if t.get("psram") == "required" else ""
            keep = ", ".join(t.get("preserveOnUpdate") or []) or "không"
            targets.append(
                f"{t['chip']} (flash tối thiểu {format_size(int(t['minFlashSize']))}{psram}; Flash giữ NVS giữ: {keep})"
            )
        return f"<b>{m.get('name', '?')} {m.get('version', '')}</b> · " + " · ".join(targets)

    # ------------------------------------------------------------ ports

    def _toggle_all_ports(self, on: bool) -> None:
        self.settings.show_all_ports = on
        self.scan()

    def scan(self) -> None:
        """Scan now, on the GUI thread (button "Quét cổng", tests)."""
        try:
            ports = self.port_lister()
        except Exception:  # a port vanishing while listing; next scan tries again
            return
        self.apply_ports(ports)

    def stop_scanning(self) -> None:
        self.scanner.requestInterruption()
        self.scanner.wait(3000)

    def apply_ports(self, all_ports: list) -> None:
        ports = filter_ports(all_ports, self.settings.usb_ids, self.settings.show_all_ports)
        by_key = {p.station_key: p for p in ports}
        changed = False
        plugged: list[Station] = []  # boards that were just plugged in (for “Tự chạy khi cắm”)
        now = time.monotonic()
        known = {s.key: s for s in self.model.stations}
        for key, port in by_key.items():
            s = known.get(key)
            if s is None:
                s = Station(key=key, number=self.registry.station_for(key), port=port)
                self.model.stations.append(s)
                plugged.append(s)
                changed = True
            elif not s.connected or s.port != port:
                # A port that blinks out for less than REPLUG_S is the chip resetting
                # (native USB), not a new board.
                if not s.connected and s.gone_since is not None and now - s.gone_since >= REPLUG_S:
                    plugged.append(s)
                s.connected = True
                s.gone_since = None
                s.port = port
                changed = True
        stations = []
        for s in self.model.stations:
            if s.key not in by_key:
                if s.busy:
                    pass  # native USB re-enumerates while resetting; keep the job going
                elif s.state.status is Status.IDLE and not s.connected and now - (s.gone_since or now) >= REPLUG_S:
                    changed = True
                    continue  # unplugged for good, nothing to show: drop the row
                elif s.connected:
                    s.connected = False
                    s.checked = False
                    s.gone_since = now
                    changed = True
            stations.append(s)
        if changed:
            current = self._current_station()
            stations.sort(key=lambda s: s.number)
            self.model.set_stations(stations)
            if current in stations:
                self.table.selectRow(stations.index(current))
            self.settings.stations = dict(self.registry.assigned)
            self._update_counts()
        if self.auto_run and plugged:
            ready = [s for s in plugged if not s.busy]
            for s in ready:
                s.checked = True
            if ready:
                self.start(ready, confirm=False)

    def remove_unplugged(self) -> None:
        self.model.set_stations([s for s in self.model.stations if s.connected or s.busy])
        self._update_counts()

    def _check_all(self, on: bool) -> None:
        for s in self.model.stations:
            s.checked = on and s.connected
        self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(len(self.model.stations) - 1, 0))

    # ------------------------------------------------------------ jobs

    @property
    def mode(self) -> Mode:
        return MODE_ORDER[self.mode_group.checkedId()]

    def _mode_changed(self, _id: int) -> None:
        self.settings.mode = self.mode.value

    def start_checked(self) -> None:
        targets = [s for s in self.model.stations if s.checked and s.connected and not s.busy]
        if not targets:
            QMessageBox.information(self, "Nạp hàng loạt", "Chưa tích trạm nào (hoặc các trạm đã tích đang chạy).")
            return
        self.start(targets)

    def start(self, stations: list[Station], mode: Mode | None = None, confirm: bool = True) -> bool:
        mode = mode or self.mode
        if reason := self.start_blocker():
            if confirm:
                QMessageBox.warning(self, "Nạp hàng loạt", reason)
            return False
        if mode in NEEDS_PACKAGE and self.manifest is None:
            QMessageBox.warning(self, "Nạp hàng loạt", "Chế độ này cần gói firmware: bấm “Chọn gói...”.")
            return False
        if mode in NEEDS_PACKAGE and self.manifest is not None:
            problems = verify_package(self.manifest)
            if problems:
                self.auto_run_off()
                QMessageBox.warning(self, "Nạp hàng loạt", "Gói bị thay đổi sau khi chọn:\n" + "\n".join(problems))
                return False
        if confirm and mode in WRITES:
            names = "\n".join(
                f"  Trạm {s.number}: {s.port.device} ({usb_chip_name(s.port, self.settings.usb_ids)})" for s in stations
            )
            if mode in DESTRUCTIVE:
                what = f"{MODE_LABEL[mode]} sẽ xóa toàn bộ flash, kể cả NVS (cấu hình WiFi, Preferences)."
            else:
                what = "Flash giữ NVS sẽ ghi firmware mới, giữ NVS."
            if mode in NEEDS_PACKAGE and self.manifest:
                what += f"\nGói: {self.manifest.get('name', '?')} {self.manifest.get('version', '')}"
            ans = QMessageBox.question(self, MODE_LABEL[mode], f"{what}\n\nChạy trên {len(stations)} board:\n{names}")
            if ans != QMessageBox.StandardButton.Yes:
                return False
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self._skip_macs = frozenset()
        if self.settings.skip_done and mode in NEEDS_PACKAGE:
            self._skip_macs = frozenset(done_macs(self.result_log.folder, package_label(self.manifest)))
        for s in stations:
            s.state.status = Status.QUEUED
            s.state.message = ""
            s.pending = self._make_job(s, mode, stamp)
            self.queue.append(s)
            self.model.refresh(s)
        self._pump()
        return True

    def _make_job(self, s: Station, mode: Mode, stamp: str) -> Job:
        job = Job(port=s.port.device, mode=mode, bauds=tuple(self.settings.bauds), skip_macs=self._skip_macs)
        if mode in NEEDS_PACKAGE and self.manifest:
            job.package = Path(self.manifest["_root"])
        if mode is Mode.READ:
            folder = self.settings.dump_folder()
            folder.mkdir(parents=True, exist_ok=True)
            job.output = output_path(folder, s.number, s.port.device, stamp)
        return job

    def _running(self) -> list[Station]:
        return [s for s in self.model.stations if s.state.status is Status.RUNNING]

    def _pump(self) -> None:
        free = max(1, self.settings.max_parallel) - len(self._running())
        while free > 0 and self.queue:
            s = self.queue.pop(0)
            if s not in self.model.stations or s.state.status is not Status.QUEUED:
                continue
            job = s.pending
            assert job is not None
            job.port = s.port.device  # the COM number may have changed while queued
            if refused := self.arbiter.acquire_flash(s.key):
                s.state.start(f"{MODE_LABEL[job.mode]} trên {job.port} (Trạm {s.number})")
                self._finish_station(s, {"ok": False, "error": refused})
                continue
            w = WorkerProcess(job, self.settings.job_timeout_s, self)
            s.worker = w
            s.state.start(f"{MODE_LABEL[job.mode]} trên {job.port} (Trạm {s.number})")
            w.event.connect(lambda ev, s=s: self._on_event(s, ev))
            w.done.connect(lambda res, s=s: self._on_done(s, res))
            w.start()
            free -= 1
            self.model.refresh(s)
        self._update_counts()

    def _on_event(self, s: Station, ev: dict) -> None:
        # Many events per second per board: redraw on a timer, not per event.
        s.state.apply(ev)
        self._dirty.add(id(s))
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush(self) -> None:
        dirty, self._dirty = self._dirty, set()
        for s in self.model.stations:
            if id(s) in dirty:
                self.model.refresh(s)
        current = self._current_station()
        if current is not None and id(current) in dirty:
            self._show_log()

    def _on_done(self, s: Station, res: dict) -> None:
        self._finish_station(s, res)
        self._pump()

    def _finish_station(self, s: Station, res: dict) -> None:
        self.arbiter.release(s.key, FLASH)
        if not res.get("chip") and s.state.chip:
            # stopped, timed out or crashed: the result has no chip, but this run read it
            # (start() clears it); the CSV row needs the MAC so “Bỏ qua” knows the board was touched
            res["chip"] = s.state.chip
        if res.get("cancelled"):
            s.state.cancel()
        else:
            s.state.finish(res)
            if res.get("ok"):
                self.session_ok += 1
                self._rename_dump(s, res)
            elif res.get("skipped"):
                self.session_skipped += 1
            else:
                self.session_err += 1
        if mac := normalize_mac(s.state.mac):
            self.settings.macs[s.key] = mac  # lets the Console name its log file before the board prints a MAC
        mode = s.pending.mode if s.pending else self.mode
        self._record(
            result_row(
                station=s.number,
                port=s.port.device,
                usb_chip=usb_chip_name(s.port, self.settings.usb_ids),
                mode=mode,
                result=res,
                package=self.manifest if mode in NEEDS_PACKAGE else None,
            )
        )
        s.worker = None
        if s in self.model.stations:
            self.model.refresh(s)
        if s is self._current_station():
            self._show_log()

    def _record(self, row: dict[str, str]) -> None:
        self._rows.append(row)
        self._unsaved_rows.append(row)
        self.flush_rows()

    def flush_rows(self) -> bool:
        """Write rows the CSV could not take yet. True when nothing is left unsaved."""
        if not self._unsaved_rows:
            return True
        try:
            for r in list(self._unsaved_rows):
                self.result_log.append(r)
                self._unsaved_rows.pop(0)
            self._csv_error = ""
        except OSError as e:
            self._csv_error = (
                f"Không ghi được file kết quả ({e.strerror or e}); đóng file trong Excel, công cụ sẽ ghi bù"
            )
            if not self._retry_timer.isActive():
                self._retry_timer.start()
        else:
            self._retry_timer.stop()
        self._update_counts()
        return not self._unsaved_rows

    def save_unsaved_elsewhere(self) -> Path | None:
        """On exit with the CSV still locked: put the missing rows in a file beside it."""
        if not self._unsaved_rows:
            return None
        path = self.result_log.path.with_name(f"{self.result_log.path.stem}_ghi-bu_{time.strftime('%H%M%S')}.csv")
        try:
            write_rows(self._unsaved_rows, path)
        except OSError:
            return None
        self._unsaved_rows.clear()
        return path

    def set_log_folder(self, folder: Path) -> None:
        """Settings changed the results folder: next rows go to a new session file there."""
        if folder != self.result_log.folder:
            self.flush_rows()
            self.result_log = ResultLog(folder, time.time())
            self._update_counts()

    def session_rows(self) -> list[dict[str, str]]:
        return list(self._rows)

    def export_excel(self) -> Path | None:
        rows = self.session_rows()
        if not rows:
            QMessageBox.information(self, "Xuất Excel", "Chưa có board nào trong phiên này.")
            return None
        default = self.result_log.path.with_suffix(".xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Xuất Excel", str(default), "Excel (*.xlsx)")
        if not path:
            return None
        try:
            return export_xlsx(rows, Path(path))
        except OSError as e:
            QMessageBox.warning(self, "Xuất Excel", f"Không lưu được file (đang mở trong Excel?):\n{e}")
            return None

    def _open_log_folder(self) -> None:
        folder = self.settings.log_folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # ------------------------------------------------------------ auto-run, lock

    def _toggle_auto(self, on: bool) -> None:
        if not on:
            self.auto_run = False
            self._apply_lock_state()
            return
        mode = self.mode
        problem = None
        if mode in NEEDS_PACKAGE and self.manifest is None:
            problem = "Chế độ này cần gói firmware: bấm “Chọn gói...” trước."
        elif mode is Mode.READ:
            problem = "Không tự chạy được chế độ Đọc full flash."
        if problem:
            QMessageBox.warning(self, "Tự chạy khi cắm", problem)
            self.auto_run_off()
            return
        pkg = ""
        if mode in NEEDS_PACKAGE and self.manifest:
            pkg = f"\nGói: {self.manifest.get('name', '?')} {self.manifest.get('version', '')}"
        warn = "\nChế độ này xóa NVS (cấu hình WiFi, Preferences)." if mode in DESTRUCTIVE else ""
        ans = QMessageBox.question(
            self,
            "Tự chạy khi cắm",
            f"Mọi board cắm vào sẽ được chạy ngay “{MODE_LABEL[mode]}”, không hỏi lại.{pkg}{warn}\n\n"
            "Board đang cắm sẵn không bị chạy; rút ra cắm lại để chạy. Bật?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            self.auto_run_off()
            return
        self.auto_run = True
        self._apply_lock_state()

    def auto_run_off(self) -> None:
        self.auto_run = False
        if self.chk_auto.isChecked():
            self.chk_auto.blockSignals(True)
            self.chk_auto.setChecked(False)
            self.chk_auto.blockSignals(False)
        self._apply_lock_state()

    def _apply_lock_state(self) -> None:
        """Locked configuration, or auto-run on: package, mode and options cannot change."""
        frozen = self.settings.locked or self.auto_run
        self.btn_pkg.setEnabled(not frozen)
        for b in self.mode_group.buttons():
            b.setEnabled(not frozen)
        self.chk_skip.setEnabled(not self.settings.locked)
        # showing more ports while auto-run is on would run them as if just plugged in
        self.chk_all_ports.setEnabled(not frozen)
        self.lock_label.setText("<b style='color:#b00020'>Cấu hình đã khóa</b>" if self.settings.locked else "")

    @staticmethod
    def _rename_dump(s: Station, res: dict) -> None:
        out = res.get("output")
        mac = (res.get("chip") or {}).get("mac")
        if not out or not mac:
            return
        src = Path(out)
        dst = src.with_name(f"{src.stem}_{mac.replace(':', '')}{src.suffix}")
        try:
            src.rename(dst)
        except OSError:
            return
        res["output"] = str(dst)
        s.state.log.append(f"   Đã lưu: {dst}")

    def stop_all(self) -> None:
        for s in self.queue:
            if s.state.status is Status.QUEUED:
                s.state.status = Status.IDLE
                self.model.refresh(s)
        self.queue.clear()
        for s in self._running():
            if s.worker:
                s.worker.cancel()
        self._update_counts()

    @property
    def busy(self) -> bool:
        return bool(self._running() or self.queue)

    # ------------------------------------------------------------ log, menu, counts

    def _current_station(self) -> Station | None:
        idx = self.table.selectionModel().currentIndex() if self.table.selectionModel() else QModelIndex()
        if idx.isValid() and idx.row() < len(self.model.stations):
            return self.model.stations[idx.row()]
        return None

    def _show_log(self) -> None:
        s = self._current_station()
        log = s.state.log if s else []
        shown = self._shown_log
        bar = self.log_view.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 2
        if s is not None and shown and shown[0] == id(s) and 0 < shown[1] <= len(log) < MAX_LOG_LINES:
            # same station: only new lines (the last shown line may have grown, e.g. dots)
            new = log[shown[1] - 1 :]
            cursor = self.log_view.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            cursor.movePosition(cursor.MoveOperation.StartOfBlock, cursor.MoveMode.KeepAnchor)
            cursor.insertText("\n".join(new))
        else:
            self.log_view.setPlainText("\n".join(log))
            at_end = True
        self._shown_log = (id(s), len(log)) if s else None
        if at_end:
            bar.setValue(bar.maximum())

    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        s = self.model.stations[idx.row()]
        menu = QMenu(self)
        rerun = QAction(f"Chạy lại Trạm {s.number} ({MODE_LABEL[self.mode]})", menu)
        rerun.setEnabled(s.connected and not s.busy)
        rerun.triggered.connect(lambda: self.start([s]))
        menu.addAction(rerun)
        read = QAction("Đọc full flash ra file", menu)
        read.setEnabled(s.connected and not s.busy)
        read.triggered.connect(lambda: self.start([s], Mode.READ))
        menu.addAction(read)
        stop = QAction("Dừng trạm này", menu)
        stop.setEnabled(s.busy)
        stop.triggered.connect(lambda: self._stop_one(s))
        menu.addAction(stop)
        menu.addSeparator()
        copy = QAction("Sao chép MAC", menu)
        copy.setEnabled(bool(s.state.mac))
        copy.triggered.connect(lambda: QGuiApplication.clipboard().setText(s.state.mac))
        menu.addAction(copy)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _stop_one(self, s: Station) -> None:
        if s in self.queue:
            self.queue.remove(s)
            s.state.status = Status.IDLE
            self.model.refresh(s)
        elif s.worker:
            s.worker.cancel()

    def _update_counts(self) -> None:
        connected = sum(1 for s in self.model.stations if s.connected)
        running = len(self._running())
        text = (
            f"{connected} cổng · đang chạy {running}, chờ {len(self.queue)} · "
            f"trong phiên: {self.session_ok} OK, {self.session_err} lỗi"
            + (f", {self.session_skipped} bỏ qua" if self.session_skipped else "")
            + (f" · {self._csv_error}" if self._csv_error else f" · kết quả: {self.result_log.path}")
        )
        self.counts_changed.emit(text)
