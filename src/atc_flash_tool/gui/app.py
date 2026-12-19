"""Main window: two tabs (Đóng gói, Nạp hàng loạt) and a settings dialog."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
)

from .. import __version__
from .flash_tab import FlashTab
from .package_tab import PackageTab
from .settings import APP_NAME, Settings, app_dir


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt")
        self.settings = settings
        form = QFormLayout(self)
        self.bauds = QLineEdit(", ".join(str(b) for b in settings.bauds))
        self.bauds.setToolTip("Thử lần lượt khi lỗi; khối đọc lỗi xuống thẳng baud cuối")
        form.addRow("Baud (thử lần lượt):", self.bauds)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 64)
        self.parallel.setValue(settings.max_parallel)
        form.addRow("Số board chạy cùng lúc:", self.parallel)
        self.timeout = QSpinBox()
        self.timeout.setRange(30, 3600)
        self.timeout.setSuffix(" giây")
        self.timeout.setValue(settings.job_timeout_s)
        form.addRow("Hết giờ mỗi board:", self.timeout)
        row = QHBoxLayout()
        self.dump = QLineEdit(str(settings.dump_folder()))
        row.addWidget(self.dump, 1)
        btn = QPushButton("Chọn...")
        btn.clicked.connect(self._choose_dump)
        row.addWidget(btn)
        form.addRow("Lưu bản đọc full flash vào:", row)
        self.usb = QPlainTextEdit("\n".join(f"{k} {v}" for k, v in settings.usb_ids.items()))
        self.usb.setToolTip("Mỗi dòng: VID:PID và tên, ví dụ 10C4:EA60 CP210x")
        form.addRow("Chip USB-UART (VID:PID tên):", self.usb)
        btn = QPushButton("Đánh số lại các trạm")
        btn.setToolTip("Quên vị trí USB đã gán; trạm được đánh số lại theo thứ tự cắm")
        btn.clicked.connect(self._reset_stations)
        form.addRow("", btn)
        self._reset = False
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _choose_dump(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Thư mục lưu bản đọc", self.dump.text())
        if path:
            self.dump.setText(path)

    def _reset_stations(self) -> None:
        self._reset = True

    def accept(self) -> None:
        try:
            bauds = [int(x) for x in self.bauds.text().replace(",", " ").split()]
            if not bauds or any(b < 9600 for b in bauds):
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Cài đặt", "Baud phải là các số, ví dụ: 921600, 460800, 115200")
            return
        usb: dict[str, str] = {}
        for line in self.usb.toPlainText().splitlines():
            parts = line.split(maxsplit=1)
            if not parts:
                continue
            key = parts[0].upper()
            if len(key) != 9 or key[4] != ":":
                QMessageBox.warning(self, "Cài đặt", f"Dòng VID:PID không đúng: {line}")
                return
            usb[key] = parts[1] if len(parts) > 1 else key
        s = self.settings
        s.bauds = bauds
        s.max_parallel = self.parallel.value()
        s.job_timeout_s = self.timeout.value()
        s.dump_dir = self.dump.text().strip()
        s.usb_ids = usb
        if self._reset:
            s.stations = {}
        super().accept()


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None, port_lister=None):
        super().__init__()
        self.settings = settings or Settings.load()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1200, 760)
        self.tabs = QTabWidget()
        self.package_tab = PackageTab(self.settings)
        kwargs = {"port_lister": port_lister} if port_lister else {}
        self.flash_tab = FlashTab(self.settings, **kwargs)
        self.tabs.addTab(self.package_tab, "Đóng gói")
        self.tabs.addTab(self.flash_tab, "Nạp hàng loạt")
        self.tabs.setCurrentWidget(self.flash_tab)
        self.setCentralWidget(self.tabs)
        btn = QPushButton("Cài đặt")
        btn.clicked.connect(self.open_settings)
        self.tabs.setCornerWidget(btn)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.flash_tab.counts_changed.connect(self.status.setText)
        self.flash_tab._update_counts()
        self.package_tab.use_package.connect(self._use_package)

    def _use_package(self, path: Path) -> None:
        if self.flash_tab.set_package(path):
            self.tabs.setCurrentWidget(self.flash_tab)

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            if dlg._reset:
                self.flash_tab.registry.reset()
                for s in self.flash_tab.model.stations:
                    s.number = self.flash_tab.registry.station_for(s.key)
                self.flash_tab.model.set_stations(sorted(self.flash_tab.model.stations, key=lambda s: s.number))
            self.flash_tab.scan()
            self.settings.save()

    def closeEvent(self, event):
        if self.flash_tab.busy:
            ans = QMessageBox.question(
                self, APP_NAME, "Còn board đang nạp. Dừng tất cả và thoát? Board đang ghi dở cần nạp lại."
            )
            if ans != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.flash_tab.stop_all()
        self.package_tab.wait_idle()
        self.flash_tab.stop_scanning()
        try:
            self.settings.save()
        except OSError:
            pass
        event.accept()


def main(argv: list[str] | None = None) -> int:
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app_dir().mkdir(parents=True, exist_ok=True)
    win = MainWindow()
    win.show()
    return app.exec()
