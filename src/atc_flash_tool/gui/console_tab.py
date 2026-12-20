"""Console tab: read the serial output of the ESP32 boards, and send them commands.

Left: the connected ports (tick to open, baud next to the name). Middle: one entry per open port.
Right: that port's console. Bottom: one command line that goes to every ticked port.
Every open port writes its own log file (see core/console_log.py).
"""

from __future__ import annotations

import html
import re
from collections import deque
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.ansi import segments, strip_ansi
from ..core.console_log import ConsoleLogFile
from ..core.mac_resolver import MacResolver
from ..core.serial_session import SerialSession, open_serial
from .port_arbiter import CONSOLE, FLASH, PortArbiter
from .ports import PortInfo, filter_ports, usb_chip_name
from .settings import Settings

BAUDS = [9600, 74880, 115200, 230400, 460800, 921600]
EOLS = {"Không": "", "LF": "\n", "CR": "\r", "CRLF": "\r\n"}
FLUSH_MS = 50  # lines are shown in batches, so 20 chatty boards do not freeze the window
_ERR = re.compile(r"(^E \(|\[E\]|\bERROR\b|\bFAIL|Guru Meditation|abort\(\)|\blỗi\b)", re.IGNORECASE)
_WARN = re.compile(r"(^W \(|\[W\]|\bWARN)", re.IGNORECASE)


def line_color(text: str) -> str | None:
    if _ERR.search(text):
        return "#ff6b6b"
    if _WARN.search(text):
        return "#e5c07b"
    return None


class _Bridge(QObject):
    """Carries lines and state changes from the serial reader thread to the GUI thread."""

    line = Signal(float, str)
    state = Signal(str, str)


class ConsolePane(QWidget):
    """The text view of one port with its own toolbar."""

    reset_clicked = Signal()

    def __init__(self, title: str, max_lines: int, parent: QWidget | None = None):
        super().__init__(parent)
        self.lines: deque[tuple[float, str]] = deque(maxlen=max_lines)
        self._pending: list[tuple[float, str]] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(FLUSH_MS)
        self._timer.timeout.connect(self._flush)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.title = QLabel(f"<b>{html.escape(title)}</b>")
        bar.addWidget(self.title)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Tìm / lọc dòng...")
        self.filter.setClearButtonEnabled(True)
        self.filter.setMaximumWidth(200)
        self.filter.textChanged.connect(self._render_all)
        bar.addWidget(self.filter)
        self.chk_scroll = QCheckBox("Tự cuộn")
        self.chk_scroll.setChecked(True)
        bar.addWidget(self.chk_scroll)
        self.chk_ts = QCheckBox("Dấu thời gian")
        self.chk_ts.setChecked(True)
        self.chk_ts.toggled.connect(self._render_all)
        bar.addWidget(self.chk_ts)
        self.btn_clear = QPushButton("Xóa")
        self.btn_clear.setToolTip("Xóa màn hình; file log vẫn giữ nguyên")
        self.btn_clear.clicked.connect(self.clear)
        bar.addWidget(self.btn_clear)
        self.btn_logs = QPushButton("Mở thư mục logs")
        bar.addWidget(self.btn_logs)
        self.btn_reset = QPushButton("Reset board")
        self.btn_reset.setToolTip("Nhấp chân EN qua RTS (DTR giữ thấp để board khởi động bình thường)")
        self.btn_reset.clicked.connect(self.reset_clicked)
        bar.addWidget(self.btn_reset)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.file_label = QLabel()
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.file_label.setStyleSheet("color: #444;")
        lay.addWidget(self.file_label)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(max_lines)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setStyleSheet(
            "QPlainTextEdit { background-color: #0c0c0c; color: #d4d4d4; "
            "selection-background-color: #264f78; font-family: Consolas, 'Courier New', monospace; }"
        )
        lay.addWidget(self.view, 1)

    def set_file(self, name: str, mac_known: bool) -> None:
        note = "" if mac_known else "  (chưa biết MAC: tạm dùng UNKNOWN, sẽ đổi tên khi biết)"
        self.file_label.setText(f"● Đang ghi log tự động: logs\\{name}{note}")

    def add(self, ts: float, text: str) -> None:
        self._pending.append((ts, text))
        if not self._timer.isActive():
            self._timer.start()

    def _matches(self, text: str) -> bool:
        needle = self.filter.text().lower()
        return not needle or needle in strip_ansi(text).lower()

    def _format(self, ts: float, text: str) -> str:
        from datetime import datetime

        prefix = ""
        if self.chk_ts.isChecked():
            t = datetime.fromtimestamp(ts)
            prefix = f"<span style='color:#7f7f7f'>[{t:%H:%M:%S}.{t.microsecond // 1000:03d}]</span> "
        parts = segments(text)
        if any(c for _t, c in parts):  # the firmware colours its own log (ESP-IDF): keep its colours
            body = "".join(
                f"<span style='color:{c}'>{html.escape(t)}</span>" if c else html.escape(t) for t, c in parts
            )
        else:
            plain = strip_ansi(text)
            color = line_color(plain)
            body = html.escape(plain) or "&nbsp;"
            if color:
                body = f"<span style='color:{color}'>{body}</span>"
        return f"<span style='white-space:pre'>{prefix}{body}</span>"

    def _flush(self) -> None:
        batch, self._pending = self._pending, []
        bar = self.view.verticalScrollBar()
        keep = bar.value()
        for ts, text in batch:
            self.lines.append((ts, text))
            if self._matches(text):
                self.view.appendHtml(self._format(ts, text))
        bar.setValue(bar.maximum() if self.chk_scroll.isChecked() else min(keep, bar.maximum()))

    def _render_all(self, *_args) -> None:
        self.view.clear()
        self.view.setUpdatesEnabled(False)
        try:
            for ts, text in self.lines:
                if self._matches(text):
                    self.view.appendHtml(self._format(ts, text))
        finally:
            self.view.setUpdatesEnabled(True)
        if self.chk_scroll.isChecked():
            self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def clear(self) -> None:
        self._pending.clear()
        self.lines.clear()
        self.view.clear()

    def flush_now(self) -> None:
        self._timer.stop()
        self._flush()

    def text(self) -> str:
        return self.view.toPlainText()


class PortConsole(QObject):
    """Everything that belongs to one open port: serial session, log file, MAC lookup and the pane."""

    state_changed = Signal(str)

    def __init__(self, tab: ConsoleTab, key: str, port: PortInfo, baud: int):
        super().__init__(tab)
        self.tab = tab
        self.key = key
        self.port = port
        s = tab.settings
        self.resolver = MacResolver(s.macs, key, port.vid, port.serial)
        self.log = ConsoleLogFile(s.log_folder(), port.device, self.resolver.mac)
        self.pane = ConsolePane(port.device, s.console_max_lines)
        self.pane.btn_logs.clicked.connect(tab.open_logs_folder)
        self.pane.reset_clicked.connect(self.reset)
        self._refresh_file_label()
        self.state = "closed"
        self.bridge = _Bridge(self)
        self.bridge.line.connect(self._on_line)
        self.bridge.state.connect(self._on_state)
        self.session = SerialSession(
            port.device,
            baud,
            on_line=self.bridge.line.emit,
            on_state=self.bridge.state.emit,
            opener=tab.opener,
            resolve_port=lambda: tab.current_device(key),
        )

    def start(self) -> None:
        self.session.start()  # raises when the port cannot be opened
        self._note(f"— Đã mở {self.port.device} @ {self.session.baud} —")

    def close(self) -> bool:
        ok = self.session.close()
        self.pane.flush_now()
        self.log.close()
        return ok

    def _refresh_file_label(self) -> None:
        self.pane.set_file(self.log.path.name, self.log.mac is not None)

    def _note(self, text: str) -> None:
        """A line written by the tool itself (not by the board)."""
        import time

        ts = time.time()
        self.pane.add(ts, text)
        self.log.write_line(ts, text)

    def _on_line(self, ts: float, text: str) -> None:
        self.pane.add(ts, text)  # colour codes are kept for the screen only
        plain = strip_ansi(text)
        self.log.write_line(ts, plain)
        if (mac := self.resolver.feed(plain)) is not None and self.log.set_mac(mac):
            self.tab.settings.macs[self.key] = mac
            self._refresh_file_label()
            self._note(f"— Đã biết MAC {mac}, đổi tên file log —")

    def _on_state(self, state: str, detail: str) -> None:
        if state == self.state:
            return
        if state == "lost":
            self._note("— Mất kết nối, đang thử nối lại —")
        elif state == "open" and self.state == "lost":
            self._note(f"— Đã nối lại {detail} —")
            self.port = self.tab.port_info(self.key) or self.port
        self.state = state
        self.state_changed.emit(state)

    @property
    def can_send(self) -> bool:
        return self.session.state == "open" and self.state != "lost"

    def send(self, text: str, eol: str) -> bool:
        if not self.can_send or not self.session.write((text + eol).encode("utf-8")):
            return False
        self._note(f"> {text}")
        return True

    def reset(self) -> None:
        if self.tab.settings.locked or not self.can_send:
            return
        if self.session.reset_board(invert=self.tab.settings.console_reset_invert):
            self._note("— Reset board (RTS/EN) —")


class PortRow(QWidget):
    """One line of the left list: tick box with the port name, baud drop-down, and a small status line."""

    toggled = Signal(str, bool)
    baud_changed = Signal(str, int)

    def __init__(self, key: str, name: str, baud: int):
        super().__init__()
        self.key = key
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(0)
        top = QHBoxLayout()
        self.check = QCheckBox(name)
        self.check.setStyleSheet("font-weight: bold;")
        self.check.toggled.connect(lambda on: self.toggled.emit(self.key, on))
        top.addWidget(self.check, 1)
        self.baud = QComboBox()
        for b in BAUDS:
            self.baud.addItem(str(b), b)
        self.set_baud(baud)
        self.baud.currentIndexChanged.connect(lambda _i: self.baud_changed.emit(self.key, int(self.baud.currentData())))
        top.addWidget(self.baud)
        lay.addLayout(top)
        self.info = QLabel()
        self.info.setStyleSheet("color: #777; font-size: 11px;")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)

    def set_baud(self, baud: int) -> None:
        i = self.baud.findData(baud)
        if i < 0:
            self.baud.addItem(str(baud), baud)
            i = self.baud.findData(baud)
        self.baud.blockSignals(True)
        self.baud.setCurrentIndex(i)
        self.baud.blockSignals(False)

    def set_checked(self, on: bool) -> None:
        self.check.blockSignals(True)
        self.check.setChecked(on)
        self.check.blockSignals(False)


class ConsoleTab(QWidget):
    counts_changed = Signal(str)

    def __init__(
        self,
        settings: Settings,
        arbiter: PortArbiter,
        station_for: Callable[[str], int],
        opener=open_serial,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.settings = settings
        self.arbiter = arbiter
        self.station_for = station_for
        self.opener = opener
        self.ports: dict[str, PortInfo] = {}  # visible ports by station key
        self.rows: dict[str, tuple[QListWidgetItem, PortRow]] = {}
        self.consoles: dict[str, PortConsole] = {}
        self.strip_items: dict[str, QListWidgetItem] = {}
        self.targets: dict[str, QCheckBox] = {}
        self.messages: list[str] = []
        self._all_ports: list[PortInfo] = []
        self._build_ui()
        self.arbiter.changed.connect(self._arbiter_changed)
        self.arbiter.console_closer = self._flash_wants_port
        self.apply_lock()

    # ------------------------------------------------------------ ui

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.btn_open_all = QPushButton("Mở tất cả")
        self.btn_open_all.clicked.connect(lambda: self.set_all_open(True))
        self.btn_close_all = QPushButton("Đóng tất cả")
        self.btn_close_all.clicked.connect(lambda: self.set_all_open(False))
        self.chk_all = QCheckBox("Hiện mọi cổng USB")
        self.chk_all.setToolTip(
            "Mặc định chỉ hiện cổng có chip USB-UART của board ESP32 (danh sách VID:PID trong Cài đặt).\n"
            "Ô này dùng chung với tab Nạp hàng loạt."
        )
        self.chk_all.setChecked(self.settings.show_all_ports)
        bar.addWidget(self.btn_open_all)
        bar.addWidget(self.btn_close_all)
        bar.addWidget(self.chk_all)
        bar.addSpacing(16)
        bar.addWidget(QLabel("Baud mặc định:"))
        self.default_baud = QComboBox()
        for b in BAUDS:
            self.default_baud.addItem(str(b), b)
        self.default_baud.setCurrentIndex(max(0, self.default_baud.findData(self.settings.console_baud)))
        self.default_baud.activated.connect(lambda _i: self._default_baud_chosen())
        bar.addWidget(self.default_baud)
        bar.addStretch(1)
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.list_title = QLabel("<b>Cổng đang kết nối</b>")
        ll.addWidget(self.list_title)
        self.port_list = QListWidget()
        self.port_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.port_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        ll.addWidget(self.port_list, 1)
        hint = QLabel("Tích để mở console cho cổng. 🔒 = cổng đang nạp flash.")
        hint.setStyleSheet("color: #777; font-size: 11px;")
        hint.setWordWrap(True)
        ll.addWidget(hint)
        split.addWidget(left)

        right = QWidget()
        rl = QHBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.strip = QListWidget()  # the vertical tabs: one entry per open port
        self.strip.setMaximumWidth(140)
        self.strip.currentRowChanged.connect(self._strip_changed)
        rl.addWidget(self.strip)
        self.stack = QStackedWidget()
        self.empty = QLabel("Chưa mở cổng nào. Tích một hoặc nhiều cổng ở khung bên trái để mở console.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet("color: #777;")
        self.stack.addWidget(self.empty)
        rl.addWidget(self.stack, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 900])
        lay.addWidget(split, 1)

        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 4, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("<b>Gửi lệnh tới:</b>"))
        self.targets_box = QHBoxLayout()
        row.addLayout(self.targets_box)
        self.btn_t_all = QPushButton("Tất cả")
        self.btn_t_all.clicked.connect(lambda: self._tick_targets(True))
        self.btn_t_none = QPushButton("Bỏ hết")
        self.btn_t_none.clicked.connect(lambda: self._tick_targets(False))
        row.addWidget(self.btn_t_all)
        row.addWidget(self.btn_t_none)
        row.addStretch(1)
        bl.addLayout(row)
        row = QHBoxLayout()
        self.cmd = QLineEdit()
        self.cmd.setPlaceholderText("Nhập lệnh rồi Enter để gửi tới các cổng đã tích...")
        self.cmd.returnPressed.connect(self.send_command)
        self.eol = QComboBox()
        for name in EOLS:
            self.eol.addItem(name)
        self.eol.setCurrentText("LF")
        self.eol.setToolTip("Ký tự kết thúc dòng gửi kèm lệnh")
        self.btn_send = QPushButton("Gửi")
        self.btn_send.clicked.connect(self.send_command)
        row.addWidget(self.cmd, 1)
        row.addWidget(self.eol)
        row.addWidget(self.btn_send)
        bl.addLayout(row)
        self.lock_note = QLabel()
        self.lock_note.setStyleSheet("color: #b7791f;")
        bl.addWidget(self.lock_note)
        lay.addWidget(box)

    # ------------------------------------------------------------ the port list

    def set_show_all(self, on: bool) -> None:
        """Follow the shared “Hiện mọi cổng USB” setting (changed on the Nạp hàng loạt tab)."""
        self.chk_all.blockSignals(True)
        self.chk_all.setChecked(on)
        self.chk_all.blockSignals(False)
        self.apply_ports(self._all_ports)

    def apply_ports(self, all_ports: list[PortInfo]) -> None:
        self._all_ports = list(all_ports)
        visible = filter_ports(all_ports, self.settings.usb_ids, self.settings.show_all_ports)
        self.ports = {p.station_key: p for p in visible}
        for key in list(self.rows):
            if key not in self.ports and key not in self.consoles:
                self._remove_row(key)
        for key, port in sorted(self.ports.items(), key=lambda kv: self.station_for(kv[0])):
            if key not in self.rows:
                self._add_row(key, port)
        for key in self.rows:
            self._refresh_row(key)
        self._update_targets()
        self.counts_changed.emit(self.summary())

    def _baud_for(self, key: str) -> int:
        return self.settings.console_bauds.get(key, self.settings.console_baud)

    def _add_row(self, key: str, port: PortInfo) -> None:
        row = PortRow(key, port.device, self._baud_for(key))
        row.toggled.connect(self._row_toggled)
        row.baud_changed.connect(self._baud_chosen)
        item = QListWidgetItem()
        item.setSizeHint(row.sizeHint())
        self.port_list.addItem(item)
        self.port_list.setItemWidget(item, row)
        self.rows[key] = (item, row)

    def _remove_row(self, key: str) -> None:
        item, _row = self.rows.pop(key)
        self.port_list.takeItem(self.port_list.row(item))

    def _refresh_row(self, key: str) -> None:
        item, row = self.rows[key]
        console = self.consoles.get(key)
        port = self.ports.get(key) or (console.port if console else None)
        if port is None:
            return
        row.check.setText(port.device)
        locked = self.arbiter.owner(key) == FLASH
        row.check.setEnabled(not locked or console is not None)
        if locked and console is None:
            row.check.setText(f"🔒 {port.device}")
            row.check.setToolTip("Cổng đang nạp flash (tab Nạp hàng loạt): chưa mở được console")
        else:
            row.check.setToolTip("")
        row.set_checked(console is not None)
        row.baud.setEnabled(not locked)
        chip = usb_chip_name(port, self.settings.usb_ids)
        if not chip or port.usb_id is None or port.usb_id not in {k.upper() for k in self.settings.usb_ids}:
            chip = f"{chip or 'USB'} (không phải chip ESP32)"
        if locked:
            state = "khóa: đang nạp flash"
        elif key not in self.ports:
            state = "mất kết nối"
        elif console is not None:
            state = "đang mở" if console.state != "lost" else "mất kết nối, đang nối lại"
        else:
            state = "chưa mở"
        row.info.setText(f"{chip} · Trạm {self.station_for(key)} · {state}")
        item.setSizeHint(row.sizeHint())

    def _arbiter_changed(self, key: str) -> None:
        if key in self.rows:
            self._refresh_row(key)
        self.counts_changed.emit(self.summary())

    def summary(self) -> str:
        busy = sum(1 for k in self.rows if self.arbiter.owner(k) == FLASH)
        return f"{len(self.rows)} cổng · {len(self.consoles)} đang mở · {busy} đang nạp flash (khóa)"

    # ------------------------------------------------------------ open / close

    def _row_toggled(self, key: str, on: bool) -> None:
        if on:
            self.open_port(key)
        else:
            self.close_port(key)

    def set_all_open(self, on: bool) -> None:
        for key in list(self.rows):
            if on:
                self.open_port(key)
            elif key in self.consoles:
                self.close_port(key)

    def open_port(self, key: str) -> bool:
        if key in self.consoles:
            return True
        port = self.ports.get(key)
        if port is None:
            return False
        if reason := self.arbiter.acquire_console(key):
            self._say(f"{port.device}: {reason}")
            self._refresh_row(key)
            return False
        console = PortConsole(self, key, port, self._baud_for(key))
        try:
            console.start()
        except Exception as e:  # port busy in another program, no permission, unplugged right now
            console.log.close()
            self.arbiter.release(key, CONSOLE)
            self._say(f"{port.device}: không mở được ({e})")
            self._refresh_row(key)
            return False
        self.consoles[key] = console
        console.state_changed.connect(lambda _s, k=key: self._console_state(k))
        self.stack.addWidget(console.pane)
        item = QListWidgetItem()
        self.strip_items[key] = item
        self.strip.addItem(item)
        self._refresh_strip_item(key)
        self.strip.setCurrentItem(item)
        self._refresh_row(key)
        self._update_targets()
        self.apply_lock()
        self.counts_changed.emit(self.summary())
        return True

    def close_port(self, key: str) -> None:
        console = self.consoles.pop(key, None)
        if console is None:
            return
        console.close()
        self.stack.removeWidget(console.pane)
        console.pane.deleteLater()
        item = self.strip_items.pop(key)
        self.strip.takeItem(self.strip.row(item))
        self.arbiter.release(key, CONSOLE)
        if key in self.rows:
            if key not in self.ports:
                self._remove_row(key)
            else:
                self._refresh_row(key)
        self._update_targets()
        self.counts_changed.emit(self.summary())

    def close_all(self) -> None:
        for key in list(self.consoles):
            self.close_port(key)

    def _flash_wants_port(self, key: str) -> bool:
        """Called by the arbiter when a flash job needs a port this tab has open."""
        console = self.consoles.get(key)
        if console is None:
            return True
        name = console.port.device
        if not self.confirm_close_for_flash(name):
            return False
        self.close_port(key)
        return True

    def confirm_close_for_flash(self, device: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Cổng đang mở trong Console")
        box.setText(
            f"Tab Nạp hàng loạt muốn nạp flash cho {device}, nhưng console đang mở cổng này.\n\n"
            "Đóng console để nạp? Log đã ghi vẫn được giữ trong file. Nạp xong console không tự mở lại."
        )
        yes = box.addButton("Đóng console để nạp", QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton("Từ chối", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def current_device(self, key: str) -> str | None:
        """The port's current name, for a session that lost its port; None while it is not plugged in."""
        port = self.ports.get(key)
        return port.device if port else None

    def port_info(self, key: str) -> PortInfo | None:
        return self.ports.get(key)

    # ------------------------------------------------------------ vertical tabs

    def _refresh_strip_item(self, key: str) -> None:
        console = self.consoles[key]
        item = self.strip_items[key]
        mark = "● " if console.state != "lost" else "○ "
        item.setText(f"{mark}{console.port.device}\nTrạm {self.station_for(key)} · {console.session.baud}")
        item.setData(Qt.ItemDataRole.UserRole, key)

    def _console_state(self, key: str) -> None:
        if key in self.consoles:
            self._refresh_strip_item(key)
            self._refresh_row(key)
            self._update_targets()

    def _strip_changed(self, row: int) -> None:
        item = self.strip.item(row)
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        console = self.consoles.get(key) if key else None
        self.stack.setCurrentWidget(console.pane if console else self.empty)

    # ------------------------------------------------------------ baud

    def _baud_chosen(self, key: str, baud: int) -> None:
        self.settings.console_bauds[key] = baud
        console = self.consoles.get(key)
        if console is not None:
            console.session.set_baud(baud)
            console._note(f"— Đổi baud: {baud} —")
            self._refresh_strip_item(key)

    def _default_baud_chosen(self) -> None:
        baud = int(self.default_baud.currentData())
        self.settings.console_baud = baud
        self.settings.console_bauds.clear()  # the default applies to every port
        for key, (_item, row) in self.rows.items():
            row.set_baud(baud)
            console = self.consoles.get(key)
            if console is not None:
                console.session.set_baud(baud)
                console._note(f"— Đổi baud: {baud} —")
                self._refresh_strip_item(key)

    # ------------------------------------------------------------ sending commands

    def _update_targets(self) -> None:
        keep = {k for k, c in self.targets.items() if c.isChecked()}
        known = set(self.targets)
        for chk in self.targets.values():
            self.targets_box.removeWidget(chk)
            chk.deleteLater()
        self.targets = {}
        for key, console in self.consoles.items():
            chk = QCheckBox(f"{console.port.device} (Trạm {self.station_for(key)})")
            chk.setChecked(key in keep or (key not in known and len(self.consoles) == 1))
            chk.setEnabled(console.can_send and not self.settings.locked)
            self.targets_box.addWidget(chk)
            self.targets[key] = chk

    def _tick_targets(self, on: bool) -> None:
        for chk in self.targets.values():
            if chk.isEnabled():
                chk.setChecked(on)

    def send_command(self) -> list[str]:
        """Send the command line to every ticked port. Returns the names of the ports it went to."""
        text = self.cmd.text()
        if self.settings.locked or not text:
            return []
        eol = EOLS[self.eol.currentText()]
        sent = []
        for key, chk in self.targets.items():
            console = self.consoles.get(key)
            if chk.isChecked() and console is not None and console.send(text, eol):
                sent.append(console.port.device)
        if sent:
            self.cmd.clear()
            self._say("Đã gửi tới " + ", ".join(sent))
        elif self.targets:
            self._say("Chưa tích cổng nhận lệnh")
        return sent

    # ------------------------------------------------------------ lock, misc

    def apply_lock(self) -> None:
        """“Khóa cấu hình”: logs stay readable, sending commands and Reset board are locked."""
        locked = self.settings.locked
        for w in (self.cmd, self.eol, self.btn_send, self.btn_t_all, self.btn_t_none):
            w.setEnabled(not locked)
        for console in self.consoles.values():
            console.pane.btn_reset.setEnabled(not locked)
        self.lock_note.setText("Đang khóa cấu hình: chỉ xem log, không gửi lệnh / Reset board được." if locked else "")
        self._update_targets()

    def sync_from_flash_tab(self, show_all_enabled: bool) -> None:
        self.chk_all.setEnabled(show_all_enabled)

    def open_logs_folder(self) -> None:
        folder = self.settings.log_folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _say(self, text: str) -> None:
        self.messages.append(text)
        self.counts_changed.emit(text)
