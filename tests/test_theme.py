from atc_flash_tool.gui.settings import Settings
from atc_flash_tool.gui.theme import ATC_GREEN, BUTTON_STYLE, apply_theme
from tests.test_gui import FakeComBackend


def test_apply_theme_sets_green_buttons(qapp):
    apply_theme(qapp)
    assert ATC_GREEN in qapp.styleSheet()
    assert 'QPushButton[danger="true"]' in BUTTON_STYLE


def test_only_destructive_buttons_are_red(qtbot, tmp_path):
    from atc_flash_tool.gui.com_tab import ComPortsTab

    tab = ComPortsTab(Settings(log_dir=str(tmp_path / "logs")), lambda: None, backend=FakeComBackend())
    qtbot.addWidget(tab)
    assert tab.btn_clean.property("danger") is True
    assert tab.btn_printer.property("danger") is True
    assert not tab.btn_reload.property("danger")
