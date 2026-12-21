"""Button colours: one ATC green for every button, red only for the dangerous ones."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QPushButton

ATC_GREEN = "#00804a"
ATC_GREEN_HOVER = "#006b3e"
ATC_GREEN_PRESSED = "#005230"
DANGER = "#c62828"
DANGER_HOVER = "#a31f1f"
DANGER_PRESSED = "#861919"

BUTTON_STYLE = f"""
QPushButton {{
    background-color: {ATC_GREEN}; color: #ffffff;
    border: 1px solid {ATC_GREEN_HOVER}; border-radius: 4px; padding: 4px 12px;
}}
QPushButton:hover {{ background-color: {ATC_GREEN_HOVER}; }}
QPushButton:pressed {{ background-color: {ATC_GREEN_PRESSED}; }}
QPushButton:disabled {{ background-color: #e6e6e6; color: #9a9a9a; border: 1px solid #cfcfcf; }}
QPushButton[danger="true"] {{ background-color: {DANGER}; border: 1px solid {DANGER_HOVER}; }}
QPushButton[danger="true"]:hover {{ background-color: {DANGER_HOVER}; }}
QPushButton[danger="true"]:pressed {{ background-color: {DANGER_PRESSED}; }}
QPushButton[danger="true"]:disabled {{ background-color: #e6e6e6; color: #9a9a9a; border: 1px solid #cfcfcf; }}
"""


def mark_danger(button: QPushButton) -> QPushButton:
    """Shows the button in red (stop, delete): use only where a click loses or removes something."""
    button.setProperty("danger", True)
    return button


def apply_theme(app: QApplication) -> None:
    app.setStyleSheet(app.styleSheet() + BUTTON_STYLE)
