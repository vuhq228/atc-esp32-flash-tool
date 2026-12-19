"""Tab "Đóng gói": pick a sketch, check its builds, create a firmware package."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.arduino import find_mklittlefs
from ..core.build import BuildInfo, Level, analyze_build, find_build_dirs
from ..core.chips import format_size
from ..core.package import PackageError, PackageOptions, PackageResult, build_package
from .settings import Settings

BUILD_COLUMNS = ["", "Thư mục build", "Chip", "Flash", "PSRAM", "Bảng phân vùng", "Kiểm tra"]
LEVEL_LABEL = {Level.ERROR: "LỖI", Level.WARNING: "CẢNH BÁO", Level.INFO: "THÔNG TIN"}
PSRAM_OPTIONS = [("Theo build (FQBN)", None), ("Không cần PSRAM", "none"), ("Bắt buộc có PSRAM", "required")]


def build_status(b: BuildInfo) -> tuple[str, QColor | None]:
    if not b.ok:
        return "Lỗi", QColor("#ffd6d6")
    if any(i.level is Level.WARNING for i in b.issues):
        return "Cảnh báo", QColor("#fff4cc")
    return "OK", QColor("#d8f3dc")


def describe_build(b: BuildInfo) -> str:
    lines = [f"{b.build_dir}"]
    if b.fqbn:
        lines.append(f"FQBN: {b.fqbn}")
    size = format_size(b.flash_size) if b.flash_size else "?"
    lines.append(f"Chip {b.chip_name or '?'} · flash {b.flash_mode or '?'} / {b.flash_freq or '?'} / {size}")
    if b.app_version:
        lines.append(f"Phiên bản app: {b.app_version}")
    lines.append("File nạp:")
    lines += [f"  0x{f.offset:06X}  {f.role.value:<10} {f.path.name}" for f in b.files]
    if b.partition_table:
        lines.append(f"Bảng phân vùng tại 0x{b.partition_table_offset:X}:")
        lines += [
            f"  {p.label:<10} {p.type_name:<5} {p.subtype_name:<9} 0x{p.offset:06X} {format_size(p.size)}"
            for p in b.partition_table.partitions
        ]
    lines.append(f"Thư mục data: {b.data_dir or 'không có'}")
    lines += [f"[{LEVEL_LABEL[i.level]}] {i.message}" for i in b.issues]
    return "\n".join(lines)


class PackageThread(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, builds: list[BuildInfo], out: Path, opts: PackageOptions, parent=None):
        super().__init__(parent)
        self.builds, self.out, self.opts = builds, out, opts

    def run(self) -> None:
        try:
            self.finished_ok.emit(build_package(self.builds, self.out, self.opts))
        except PackageError as e:
            self.failed.emit(str(e))
        except Exception as e:  # mklittlefs crash, disk full...
            self.failed.emit(f"{type(e).__name__}: {e}")


class PackageTab(QWidget):
    package_created = Signal(Path)
    use_package = Signal(Path)

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.builds: list[BuildInfo] = []
        self.last_result: PackageResult | None = None
        self._thread: PackageThread | None = None
        self.mklittlefs: Path | list[str] | None = None  # None: find it in Arduino15
        self._build_ui()
        if settings.last_sketch and Path(settings.last_sketch).is_dir():
            self.load_sketch(Path(settings.last_sketch))

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Thư mục sketch:"))
        self.sketch_edit = QLineEdit()
        self.sketch_edit.setPlaceholderText("Thư mục sketch đã chạy Sketch > Export Compiled Binary trong Arduino IDE")
        self.sketch_edit.returnPressed.connect(lambda: self.load_sketch(Path(self.sketch_edit.text())))
        row.addWidget(self.sketch_edit, 1)
        btn = QPushButton("Chọn...")
        btn.clicked.connect(self._choose_sketch)
        row.addWidget(btn)
        btn = QPushButton("Đọc lại")
        btn.clicked.connect(lambda: self.load_sketch(Path(self.sketch_edit.text())))
        row.addWidget(btn)
        lay.addLayout(row)

        split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, len(BUILD_COLUMNS))
        self.table.setHorizontalHeaderLabels(BUILD_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for col, w in enumerate((28, 260, 90, 80, 150, 120)):
            self.table.setColumnWidth(col, w)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(lambda *_: self._show_details())
        split.addWidget(self.table)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Bấm vào một bản build để xem chi tiết")
        split.addWidget(self.details)
        split.setSizes([200, 220])
        lay.addWidget(split, 1)

        box = QGroupBox("Tạo gói")
        form = QFormLayout(box)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("mặc định: tên sketch")
        form.addRow("Tên gói:", self.name_edit)
        self.version_edit = QLineEdit()
        self.version_edit.setPlaceholderText("ví dụ 2.1.4 (bắt buộc)")
        form.addRow("Phiên bản firmware:", self.version_edit)
        self.psram_combo = QComboBox()
        for label, value in PSRAM_OPTIONS:
            self.psram_combo.addItem(label, value)
        form.addRow("PSRAM:", self.psram_combo)
        self.fs_check = QCheckBox("Tạo ảnh LittleFS từ thư mục data")
        self.fs_check.setChecked(True)
        form.addRow("", self.fs_check)
        self.keep_fs_check = QCheckBox("Chế độ Flash giữ NVS giữ cả hệ tệp (không ghi giao diện web mới)")
        form.addRow("", self.keep_fs_check)
        nvs_row = QHBoxLayout()
        self.nvs_edit = QLineEdit()
        self.nvs_edit.setPlaceholderText("không nạp sẵn NVS (chỉ ghi ở chế độ Erase và Flash)")
        nvs_row.addWidget(self.nvs_edit, 1)
        btn = QPushButton("Chọn CSV...")
        btn.clicked.connect(self._choose_nvs)
        nvs_row.addWidget(btn)
        form.addRow("NVS nạp sẵn:", nvs_row)
        out_row = QHBoxLayout()
        self.out_edit = QLineEdit(self.settings.package_out)
        self.out_edit.setPlaceholderText("thư mục chứa các gói")
        out_row.addWidget(self.out_edit, 1)
        btn = QPushButton("Chọn...")
        btn.clicked.connect(self._choose_out)
        out_row.addWidget(btn)
        form.addRow("Lưu gói vào:", out_row)
        mk = find_mklittlefs()
        self.mk_label = QLabel(str(mk) if mk else "Không tìm thấy mklittlefs trong Arduino15: bỏ tích LittleFS")
        form.addRow("mklittlefs:", self.mk_label)
        btn_row = QHBoxLayout()
        self.btn_create = QPushButton("Tạo gói")
        self.btn_create.setStyleSheet("font-weight: bold; padding: 4px 18px;")
        self.btn_create.clicked.connect(self.create_package)
        btn_row.addWidget(self.btn_create)
        self.btn_use = QPushButton("Dùng gói này ở tab Nạp")
        self.btn_use.setEnabled(False)
        self.btn_use.clicked.connect(lambda: self.last_result and self.use_package.emit(self.last_result.root))
        btn_row.addWidget(self.btn_use)
        btn_row.addStretch(1)
        form.addRow(btn_row)
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self.result_label)
        lay.addWidget(box)

    # ------------------------------------------------------------ sketch

    def _choose_sketch(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Chọn thư mục sketch", self.sketch_edit.text() or str(Path.home())
        )
        if path:
            self.load_sketch(Path(path))

    def load_sketch(self, path: Path) -> None:
        self.sketch_edit.setText(str(path))
        dirs = find_build_dirs(path) if path.is_dir() else []
        self.builds = [analyze_build(d) for d in dirs]
        self.table.setRowCount(len(self.builds))
        several = len(self.builds) > 1
        for row, b in enumerate(self.builds):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            # renamed backup copies of build folders are left out unless ticked
            on = b.ok and not (several and b.is_renamed_copy)
            check.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, check)
            status, color = build_status(b)
            table = "không có"
            if b.partition_table:
                table = (
                    "MD5 đúng" if b.partition_table.md5_ok else "MD5 sai" if b.partition_table.md5_ok is False else "OK"
                )
            cells = [
                b.build_dir.name + (" (bản sao lưu)" if b.is_renamed_copy else ""),
                b.chip_name or "?",
                format_size(b.flash_size) if b.flash_size else "?",
                b.psram or "build không ghi",
                table,
                status,
            ]
            for col, text in enumerate(cells, start=1):
                item = QTableWidgetItem(text)
                if col == 6 and color:
                    item.setBackground(QBrush(color))
                self.table.setItem(row, col, item)
        if not self.builds:
            self.details.setPlainText(
                f"Không tìm thấy bản build nào trong {path}.\n"
                "Trong Arduino IDE chọn Sketch > Export Compiled Binary, rồi bấm Đọc lại."
            )
        else:
            self.table.selectRow(0)
            self._show_details()
        if path.is_dir():
            self.settings.last_sketch = str(path)
            preset = self.settings.package_presets.get(str(path), {})
            self.name_edit.setText(preset.get("name", ""))
            self.psram_combo.setCurrentIndex(
                next((i for i, (_, v) in enumerate(PSRAM_OPTIONS) if v == preset.get("psram")), 0)
            )
            self.keep_fs_check.setChecked(bool(preset.get("keep_fs", False)))

    def _show_details(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.builds):
            self.details.setPlainText(describe_build(self.builds[row]))

    def selected_builds(self) -> list[BuildInfo]:
        return [b for row, b in enumerate(self.builds) if self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    def _choose_nvs(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "File CSV nạp sẵn NVS", "", "CSV (*.csv)")
        if path:
            self.nvs_edit.setText(path)

    def _choose_out(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Thư mục chứa gói", self.out_edit.text() or str(Path.home()))
        if path:
            self.out_edit.setText(path)

    # ------------------------------------------------------------ create

    def options(self) -> PackageOptions:
        nvs = self.nvs_edit.text().strip()
        return PackageOptions(
            version=self.version_edit.text().strip(),
            name=self.name_edit.text().strip() or None,
            psram=self.psram_combo.currentData(),
            filesystem=self.fs_check.isChecked(),
            nvs_csv=Path(nvs) if nvs else None,
            keep_filesystem_on_update=self.keep_fs_check.isChecked(),
            mklittlefs=self.mklittlefs,
        )

    def create_package(self) -> None:
        builds = self.selected_builds()
        problems = []
        if not builds:
            problems.append("Chưa tích bản build nào.")
        if not self.version_edit.text().strip():
            problems.append("Nhập phiên bản firmware (ví dụ 2.1.4).")
        if not self.out_edit.text().strip():
            problems.append("Chọn thư mục lưu gói.")
        if problems:
            QMessageBox.warning(self, "Tạo gói", "\n".join(problems))
            return
        out = Path(self.out_edit.text().strip())
        opts = self.options()
        self.settings.package_out = str(out)
        self.settings.package_presets[self.sketch_edit.text()] = {
            "name": self.name_edit.text().strip(),
            "psram": opts.psram,
            "keep_fs": opts.keep_filesystem_on_update,
        }
        self.btn_create.setEnabled(False)
        self.btn_use.setEnabled(False)
        self.result_label.setText("Đang tạo gói...")
        self._thread = PackageThread(builds, out, opts, self)
        self._thread.finished_ok.connect(self._created)
        self._thread.failed.connect(self._failed)
        self._thread.finished.connect(lambda: self.btn_create.setEnabled(True))
        self._thread.start()

    def wait_idle(self) -> None:
        """Block until a running "Tạo gói" finishes (Qt aborts if a running QThread is destroyed)."""
        if self._thread is not None:
            self._thread.wait()

    def _created(self, result: PackageResult) -> None:
        self.last_result = result
        lines = [f"<b>Đã tạo gói:</b> {html.escape(str(result.root))}"]
        for t in result.targets:
            lines.append(html.escape(f"{t.chip}: {t.full_file.name} ({format_size(t.full_size)})"))
            lines += [f"&nbsp;&nbsp;- {html.escape(n)}" for n in t.notes]
        self.result_label.setText("<br>".join(lines))
        self.btn_use.setEnabled(True)
        self.package_created.emit(result.root)

    def _failed(self, message: str) -> None:
        self.result_label.setText(
            f"<span style='color:#b00020'><b>Không tạo được gói:</b> {html.escape(message)}</span>"
        )
