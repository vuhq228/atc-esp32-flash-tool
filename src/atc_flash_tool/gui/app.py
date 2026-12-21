"""Main window: menu bar, tabs (Đóng gói, Nạp hàng loạt, Dọn COM) and a settings dialog."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QWidget,
)

from .. import __version__
from .branding import app_icon, emblem_pixmap, logo_pixmap, set_windows_app_id
from .com_tab import ComPortsTab
from .console_tab import BAUDS, ConsoleTab
from .flash_tab import FlashTab
from .package_tab import PackageTab
from .port_arbiter import PortArbiter
from .settings import APP_NAME, Settings, app_dir
from .theme import apply_theme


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
        self.logs = QLineEdit(str(settings.log_folder()))
        row.addWidget(self.logs, 1)
        btn = QPushButton("Chọn...")
        btn.clicked.connect(lambda: self._choose_dir(self.logs, "Thư mục lưu kết quả (CSV)"))
        row.addWidget(btn)
        form.addRow("Lưu kết quả CSV vào:", row)
        row = QHBoxLayout()
        self.dump = QLineEdit(str(settings.dump_folder()))
        row.addWidget(self.dump, 1)
        btn = QPushButton("Chọn...")
        btn.clicked.connect(lambda: self._choose_dir(self.dump, "Thư mục lưu bản đọc"))
        row.addWidget(btn)
        form.addRow("Lưu bản đọc full flash vào:", row)
        self.console_baud = QComboBox()
        for b in BAUDS:
            self.console_baud.addItem(str(b), b)
        self.console_baud.setCurrentIndex(max(0, self.console_baud.findData(settings.console_baud)))
        form.addRow("Console: baud mặc định:", self.console_baud)
        self.console_lines = QSpinBox()
        self.console_lines.setRange(500, 100000)
        self.console_lines.setSingleStep(500)
        self.console_lines.setSuffix(" dòng")
        self.console_lines.setValue(settings.console_max_lines)
        self.console_lines.setToolTip("Số dòng giữ trên màn hình mỗi cổng (cổng mở sau này); file log luôn đủ")
        form.addRow("Console: dòng giữ trên màn hình:", self.console_lines)
        self.console_invert = QCheckBox("Đảo cực RTS/DTR khi Reset board")
        self.console_invert.setToolTip("Chỉ bật nếu Reset board không làm board khởi động lại (mạch tự nạp đấu ngược)")
        self.console_invert.setChecked(settings.console_reset_invert)
        form.addRow("", self.console_invert)
        self.usb = QPlainTextEdit("\n".join(f"{k} {v}" for k, v in settings.usb_ids.items()))
        self.usb.setToolTip("Mỗi dòng: VID:PID và tên, ví dụ 10C4:EA60 CP210x")
        form.addRow("Chip USB-UART (VID:PID tên):", self.usb)
        btn = QPushButton("Đặt mật khẩu khóa cấu hình...")
        btn.clicked.connect(lambda: ask_new_password(self, self.settings))
        form.addRow("", btn)
        btn = QPushButton("Đánh số lại các trạm")
        btn.setToolTip("Quên vị trí USB đã gán; trạm được đánh số lại theo thứ tự cắm")
        btn.clicked.connect(self._reset_stations)
        form.addRow("", btn)
        self._reset = False
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _choose_dir(self, edit: QLineEdit, title: str) -> None:
        path = QFileDialog.getExistingDirectory(self, title, edit.text())
        if path:
            edit.setText(path)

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
        s.log_dir = self.logs.text().strip()
        s.usb_ids = usb
        s.console_baud = int(self.console_baud.currentData())
        s.console_max_lines = self.console_lines.value()
        s.console_reset_invert = self.console_invert.isChecked()
        if self._reset:
            s.stations = {}
        super().accept()


def ask_new_password(parent, settings: Settings) -> bool:
    pw, ok = QInputDialog.getText(parent, "Mật khẩu khóa cấu hình", "Mật khẩu mới:", QLineEdit.EchoMode.Password)
    if not ok:
        return False
    if len(pw) < 4:
        QMessageBox.warning(parent, "Mật khẩu", "Mật khẩu cần ít nhất 4 ký tự.")
        return False
    again, ok = QInputDialog.getText(parent, "Mật khẩu khóa cấu hình", "Nhập lại:", QLineEdit.EchoMode.Password)
    if not ok or again != pw:
        QMessageBox.warning(parent, "Mật khẩu", "Hai lần nhập không giống nhau.")
        return False
    settings.set_password(pw)
    return True


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None, port_lister=None):
        super().__init__()
        self.settings = settings or Settings.load()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1200, 760)
        self.tabs = QTabWidget()
        self.package_tab = PackageTab(self.settings)
        kwargs = {"port_lister": port_lister} if port_lister else {}
        self.arbiter = PortArbiter(self)
        self.flash_tab = FlashTab(self.settings, arbiter=self.arbiter, **kwargs)
        self.tabs.addTab(self.package_tab, "Đóng gói")
        self.tabs.addTab(self.flash_tab, "Nạp hàng loạt")
        self.com_tab = ComPortsTab(self.settings, self._com_change_refused)
        self.tabs.addTab(self.com_tab, "Dọn COM")
        self.console_tab = ConsoleTab(self.settings, self.arbiter, self.flash_tab.registry.station_for)
        self.tabs.addTab(self.console_tab, "Console")
        self.flash_tab.scanner.ports_found.connect(self.console_tab.apply_ports)
        self.flash_tab.chk_all_ports.toggled.connect(self.console_tab.set_show_all)
        self.console_tab.chk_all.toggled.connect(self.flash_tab.chk_all_ports.setChecked)
        self.console_tab.counts_changed.connect(self._console_status)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.flash_tab.start_blocker = self._flash_blocker
        self.tabs.setCurrentWidget(self.flash_tab)
        self.setCentralWidget(self.tabs)
        corner = QWidget()
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 0, 0)
        self.btn_lock = QPushButton()
        self.btn_lock.clicked.connect(self.toggle_lock)
        row.addWidget(self.btn_lock)
        self.logo = QLabel()
        self.logo.setPixmap(emblem_pixmap(28))
        self.logo.setToolTip("ATC Energy - Giải pháp năng lượng mặt trời")
        row.addWidget(self.logo)
        self.tabs.setCornerWidget(corner)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.flash_tab.counts_changed.connect(self.status.setText)
        self.flash_tab._update_counts()
        self.package_tab.use_package.connect(self._use_package)
        self._build_menu()
        self._apply_lock()

    # ------------------------------------------------------------ menu bar

    def _action(self, menu, text: str, slot, shortcut: str | None = None, checkable: bool = False) -> QAction:
        act = menu.addAction(text)
        act.setCheckable(checkable)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        act.triggered.connect(slot)
        return act

    def _build_menu(self) -> None:
        """File | Settings | Help. Items only call what the tabs already do; their enabled/checked state is read
        from the real widgets each time a menu opens, so the lock and auto-run rules cannot be bypassed here."""
        flash = self.flash_tab
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        self.act_package = self._action(file_menu, "Chọn gói firmware...", flash.btn_pkg.click, "Ctrl+O")
        self.act_sketch = self._action(file_menu, "Chọn thư mục sketch...", self._menu_choose_sketch)
        file_menu.addSeparator()
        self._action(file_menu, "Xuất Excel...", flash.btn_excel.click, "Ctrl+E")
        self._action(file_menu, "Mở thư mục kết quả", flash._open_log_folder)
        self._action(file_menu, "Mở thư mục bản đọc flash", lambda: self._open_folder(self.settings.dump_folder()))
        file_menu.addSeparator()
        self._action(file_menu, "Thoát", self.close, "Ctrl+Q")

        settings_menu = bar.addMenu("&Settings")
        self.act_settings = self._action(settings_menu, "Cài đặt...", self.open_settings, "Ctrl+,")
        self.act_lock = self._action(settings_menu, "Khóa cấu hình", self.toggle_lock)
        self.act_password = self._action(
            settings_menu, "Đổi mật khẩu khóa...", lambda: ask_new_password(self, self.settings)
        )
        settings_menu.addSeparator()
        self.act_auto = self._action(
            settings_menu, "Tự chạy khi cắm", lambda on: flash.chk_auto.setChecked(on), checkable=True
        )
        self.act_skip = self._action(
            settings_menu, "Bỏ qua board đã nạp", lambda on: flash.chk_skip.setChecked(on), checkable=True
        )
        self.act_all_ports = self._action(
            settings_menu, "Hiện mọi cổng USB", lambda on: flash.chk_all_ports.setChecked(on), checkable=True
        )
        settings_menu.addSeparator()
        self.act_renumber = self._action(settings_menu, "Đánh số lại các trạm", self._menu_renumber)
        self.act_com = self._action(
            settings_menu, "Cổng COM trên Windows (tab Dọn COM)", lambda: self.tabs.setCurrentWidget(self.com_tab)
        )

        help_menu = bar.addMenu("&Help")
        self._action(help_menu, "Hướng dẫn nhanh", self._show_quick_guide, "F1")
        self._action(help_menu, "Mở thư mục cài đặt và nhật ký", lambda: self._open_folder(app_dir()))
        help_menu.addSeparator()
        self._action(help_menu, "Giới thiệu", self._show_about)

        for menu in (file_menu, settings_menu):
            menu.aboutToShow.connect(self._sync_menus)

    def _sync_menus(self) -> None:
        flash = self.flash_tab
        locked = self.settings.locked
        self.act_package.setEnabled(flash.btn_pkg.isEnabled())
        self.act_sketch.setEnabled(self.package_tab.isEnabled())
        self.act_settings.setEnabled(not locked)
        self.act_password.setEnabled(not locked)
        self.act_lock.setText("Mở khóa cấu hình..." if locked else "Khóa cấu hình")
        for act, chk in (
            (self.act_auto, flash.chk_auto),
            (self.act_skip, flash.chk_skip),
            (self.act_all_ports, flash.chk_all_ports),
        ):
            act.setChecked(chk.isChecked())
            act.setEnabled(chk.isEnabled())
        self.act_renumber.setEnabled(not locked and not flash.busy)
        self.act_com.setEnabled(self.tabs.isTabEnabled(self.tabs.indexOf(self.com_tab)))

    def _open_folder(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _menu_choose_sketch(self) -> None:
        self.tabs.setCurrentWidget(self.package_tab)
        self.package_tab._choose_sketch()

    def _menu_renumber(self) -> None:
        ans = QMessageBox.question(self, APP_NAME, "Quên vị trí USB đã gán và đánh số lại các trạm theo thứ tự cắm?")
        if ans == QMessageBox.StandardButton.Yes:
            self._renumber_stations()
            self.flash_tab.scan()
            self.settings.save()

    def _renumber_stations(self) -> None:
        self.flash_tab.registry.reset()
        for s in self.flash_tab.model.stations:
            s.number = self.flash_tab.registry.station_for(s.key)
        self.flash_tab.model.set_stations(sorted(self.flash_tab.model.stations, key=lambda s: s.number))

    def _show_quick_guide(self) -> None:
        QMessageBox.information(
            self,
            "Hướng dẫn nhanh",
            "1. Tab Đóng gói: chọn thư mục sketch (đã Export Compiled Binary), nhập tên, phiên bản, PSRAM,\n"
            "   rồi bấm Tạo gói.\n"
            "2. Tab Nạp hàng loạt: chọn gói và chế độ, cắm board, tích các trạm rồi bấm Bắt đầu.\n"
            "   Tự chạy khi cắm: board cắm vào là chạy ngay. Bỏ qua board đã nạp: không ghi lại board đã nạp OK.\n"
            "3. Kết quả ghi vào file CSV (File > Mở thư mục kết quả), xuất Excel bằng File > Xuất Excel.\n"
            "4. Tab Dọn COM (Windows): dọn cổng COM của board đã rút, cố định số COM theo lỗ cắm, "
            "dọn danh sách cổng của Add Printer.\n"
            "5. Khóa cấu hình: đặt mật khẩu để công nhân chỉ bấm Bắt đầu và Dừng.",
        )

    def _show_about(self) -> None:
        from importlib import metadata

        try:
            esptool = metadata.version("esptool")
        except metadata.PackageNotFoundError:
            esptool = "?"
        box = QMessageBox(self)
        box.setWindowTitle(f"Giới thiệu {APP_NAME}")
        box.setIconPixmap(logo_pixmap(200))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            f"<b>{APP_NAME}</b> {__version__}<br>Đóng gói firmware ESP32 và nạp hàng loạt.<br>"
            "ATC Energy - Giải pháp năng lượng mặt trời.<br><br>"
            f"esptool {esptool}<br>Giấy phép GPL-2.0-or-later.<br>"
            "<a href='https://github.com/vuhq228/atc-esp32-flash-tool'>github.com/vuhq228/atc-esp32-flash-tool</a>"
        )
        box.exec()

    # ------------------------------------------------------------ lock

    def toggle_lock(self) -> None:
        s = self.settings
        if s.locked:
            pw, ok = QInputDialog.getText(self, "Mở khóa cấu hình", "Mật khẩu:", QLineEdit.EchoMode.Password)
            if not ok:
                return
            if not s.check_password(pw):
                QMessageBox.warning(self, "Mở khóa cấu hình", "Sai mật khẩu.")
                return
            s.locked = False
        else:
            if not s.lock_hash and not ask_new_password(self, s):
                return
            s.locked = True
        self._apply_lock()
        self.settings.save()

    def _apply_lock(self) -> None:
        locked = self.settings.locked
        self.btn_lock.setText("Mở khóa" if locked else "Khóa cấu hình")
        self.btn_lock.setToolTip(
            "Nhập mật khẩu để đổi gói, chế độ, cài đặt"
            if locked
            else "Khóa gói, chế độ, cài đặt và tab Đóng gói bằng mật khẩu (công nhân chỉ bấm Bắt đầu/Dừng)"
        )
        self.package_tab.setEnabled(not locked)
        self.tabs.setTabEnabled(self.tabs.indexOf(self.package_tab), not locked)
        self.tabs.setTabEnabled(self.tabs.indexOf(self.com_tab), not locked)
        if locked and self.tabs.currentWidget() is self.com_tab:
            self.tabs.setCurrentWidget(self.flash_tab)
        self.flash_tab._apply_lock_state()
        self.console_tab.apply_lock()
        self._sync_menus()  # shortcuts follow the lock without waiting for a menu to open

    def _flash_blocker(self) -> str | None:
        return "Đang dọn/cố định cổng COM: chờ xong rồi mới nạp." if self.com_tab.busy else None

    def _console_status(self, text: str) -> None:
        if self.tabs.currentWidget() is self.console_tab:
            self.status.setText(text)

    def _tab_changed(self, _index: int) -> None:
        if self.tabs.currentWidget() is self.console_tab:
            self.console_tab.sync_from_flash_tab(self.flash_tab.chk_all_ports.isEnabled())
            self.console_tab.apply_ports(self.console_tab._all_ports)
        elif self.tabs.currentWidget() is self.flash_tab:
            self.flash_tab._update_counts()
        if self.tabs.currentWidget() is self.com_tab:
            self.com_tab.ensure_loaded()

    def _use_package(self, path: Path) -> None:
        if self.flash_tab.set_package(path):
            self.tabs.setCurrentWidget(self.flash_tab)

    def open_settings(self) -> None:
        if self.settings.locked:  # also reached by the Ctrl+, shortcut, whose enabled state is only synced on menu open
            return
        self.flash_tab.auto_run_off()  # new VID:PID list would look like boards just plugged in
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            if dlg._reset:
                self._renumber_stations()
            self.flash_tab.set_log_folder(self.settings.log_folder())
            self.flash_tab.scan()
            self.settings.save()

    def _com_change_refused(self) -> str | None:
        if self.arbiter.any_console():
            return "Đang mở console: đóng các cổng trong tab Console trước khi dọn hoặc cố định cổng COM."
        if self.flash_tab.busy:
            return "Đang nạp board: chờ xong rồi mới dọn hoặc cố định cổng COM."
        if self.flash_tab.auto_run:
            return "Tắt “Tự chạy khi cắm” trước khi dọn hoặc cố định cổng COM."
        return None

    def closeEvent(self, event):
        if self.flash_tab.busy:
            ans = QMessageBox.question(
                self, APP_NAME, "Còn board đang nạp. Dừng tất cả và thoát? Board đang ghi dở cần nạp lại."
            )
            if ans != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.flash_tab.stop_all()
        self.console_tab.close_all()
        self.package_tab.wait_idle()
        self.com_tab.wait_idle()
        self.flash_tab.stop_scanning()
        self.flash_tab.auto_run_off()
        if not self.flash_tab.flush_rows():
            saved = self.flash_tab.save_unsaved_elsewhere()
            QMessageBox.warning(
                self,
                APP_NAME,
                "File kết quả vẫn đang bị khóa (mở trong Excel?), các dòng chưa ghi được "
                + (f"đã lưu riêng vào:\n{saved}" if saved else "KHÔNG lưu được; hãy chụp lại bảng trước khi đóng."),
            )
        try:
            self.settings.save()
        except OSError:
            pass
        event.accept()


def main(argv: list[str] | None = None) -> int:
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    set_windows_app_id()
    apply_theme(app)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())
    app_dir().mkdir(parents=True, exist_ok=True)
    win = MainWindow()
    win.show()
    return app.exec()
