from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..models import DEFAULT_EXCLUDED_APPS


class ExcludedAppsDialog(QDialog):
    def __init__(self, excluded_apps: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Excluded Applications")
        self.resize(480, 420)

        heading = QLabel("Excluded Applications")
        heading.setObjectName("windowTitle")

        intro = QLabel(
            "FlitKey ignores typing and hotkeys when any of these applications are focused. "
            "Match by process name, window title, or WM_CLASS substring (e.g. keepassxc, 1password, bash)."
        )
        intro.setObjectName("mutedText")
        intro.setWordWrap(True)

        self.list_widget = QListWidget()
        for app in excluded_apps:
            if app.strip():
                self.list_widget.addItem(QListWidgetItem(app.strip()))

        # Add row
        self.add_input = QLineEdit()
        self.add_input.setPlaceholderText("e.g. keepassxc, 1password, csgo")
        self.add_button = QPushButton("Add")
        self.add_button.clicked.connect(self._add_app)
        self.add_input.returnPressed.connect(self._add_app)

        add_layout = QHBoxLayout()
        add_layout.addWidget(self.add_input, 1)
        add_layout.addWidget(self.add_button)

        self.remove_button = QPushButton("Remove Selected")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self._remove_selected)

        self.reset_button = QPushButton("Reset to Secure Defaults")
        self.reset_button.setToolTip("Restore default exclusions for password managers, authentication tools, and terminals")
        self.reset_button.clicked.connect(self._reset_to_defaults)
        self.list_widget.itemSelectionChanged.connect(self._sync_buttons)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Save")
        ok_button.setObjectName("primaryButton")
        for button in buttons.buttons():
            button.setIcon(QIcon())
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(10)
        card_layout.addWidget(intro)
        card_layout.addWidget(self.list_widget, 1)
        card_layout.addLayout(add_layout)

        action_layout = QHBoxLayout()
        action_layout.addWidget(self.remove_button)
        action_layout.addWidget(self.reset_button)
        card_layout.addLayout(action_layout)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(heading)
        layout.addWidget(card, 1)
        layout.addWidget(buttons)

    def _sync_buttons(self) -> None:
        self.remove_button.setEnabled(bool(self.list_widget.selectedItems()))

    def _reset_to_defaults(self) -> None:
        self.list_widget.clear()
        for app in DEFAULT_EXCLUDED_APPS:
            self.list_widget.addItem(QListWidgetItem(app))
        self._sync_buttons()

    def _add_app(self) -> None:
        text = self.add_input.text().strip()
        if not text:
            return
        # Check duplicate
        for i in range(self.list_widget.count()):
            if self.list_widget.item(i).text().lower() == text.lower():
                QMessageBox.information(self, "Duplicate", f"'{text}' is already in the exclusion list.")
                return
        self.list_widget.addItem(QListWidgetItem(text))
        self.add_input.clear()

    def _remove_selected(self) -> None:
        for item in self.list_widget.selectedItems():
            self.list_widget.takeItem(self.list_widget.row(item))
        self._sync_buttons()

    def get_excluded_apps(self) -> list[str]:
        result = []
        for i in range(self.list_widget.count()):
            text = self.list_widget.item(i).text().strip()
            if text and text not in result:
                result.append(text)
        return result
