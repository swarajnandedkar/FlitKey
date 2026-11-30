from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..models import Snippet, normalize_hotkey


class HotkeyEdit(QKeySequenceEdit):
    """Captures a single key combo and exposes it in FlitKey's normalized form."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # Both setters are Qt 6.4+; distro PyQt6 packages may predate them.
        if hasattr(self, "setMaximumSequenceLength"):
            self.setMaximumSequenceLength(1)
        if hasattr(self, "setClearButtonEnabled"):
            self.setClearButtonEnabled(True)
        self.keySequenceChanged.connect(self._truncate)

    def _truncate(self, sequence: QKeySequence) -> None:
        if sequence.count() > 1:
            first = sequence.toString(QKeySequence.SequenceFormat.PortableText).split(", ")[0]
            self.setKeySequence(QKeySequence(first))

    def hotkey(self) -> str:
        return normalize_hotkey(self.keySequence().toString(QKeySequence.SequenceFormat.PortableText))

    def set_hotkey(self, value: str) -> None:
        # Qt spells the Super/Windows key "Meta".
        self.setKeySequence(QKeySequence(normalize_hotkey(value).replace("Win+", "Meta+")))


class SnippetDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, snippet: Snippet | None = None):
        super().__init__(parent)
        self.setWindowTitle("New Snippet" if snippet is None else "Edit Snippet")
        self.resize(560, 440)

        heading = QLabel(self.windowTitle())
        heading.setObjectName("windowTitle")

        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("e.g. Meeting follow-up")
        self.trigger_type_combo = QComboBox()
        self.trigger_type_combo.addItems(["keyword", "hotkey"])
        self.keyword_edit = QLineEdit()
        self.keyword_edit.setMaxLength(100)
        self.keyword_edit.setPlaceholderText("e.g. /follow")
        self.word_boundary_checkbox = QCheckBox("Word boundary only (expand after space/punctuation)")
        self.hotkey_edit = HotkeyEdit()
        self.hotkey_edit.setToolTip("Click here, then press the key combination")
        self.expansion_edit = QPlainTextEdit()
        self.expansion_edit.setPlaceholderText("The text that gets inserted…")
        self.enabled_checkbox = QCheckBox("Enabled")
        self.enabled_checkbox.setChecked(True)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.addRow("Label", self.label_edit)
        form.addRow("Trigger type", self.trigger_type_combo)
        form.addRow("Keyword", self.keyword_edit)
        form.addRow("", self.word_boundary_checkbox)
        form.addRow("Hotkey", self.hotkey_edit)
        form.addRow("Expansion", self.expansion_edit)
        form.addRow("", self.enabled_checkbox)

        hint = QLabel(
            "Placeholders: {{date}} · {{date:+7d}} · {{date:%d %b %Y}} · {{time}} · {{datetime}} · "
            "{{clipboard}} · {{cursor}}\n"
            "Fill-in fields: {{field:Name}} · {{field:Name=default}} · {{choice:Name=A|B|C}}"
        )
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)

        form_card = QFrame()
        form_card.setObjectName("card")
        card_layout = QVBoxLayout(form_card)
        card_layout.setContentsMargins(16, 16, 16, 14)
        card_layout.setSpacing(12)
        card_layout.addLayout(form)
        card_layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Save Snippet")
        ok_button.setObjectName("primaryButton")
        for button in buttons.buttons():
            button.setIcon(QIcon())
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(heading)
        layout.addWidget(form_card, 1)
        layout.addWidget(buttons)
        self.setLayout(layout)

        self.trigger_type_combo.currentTextChanged.connect(self._refresh_fields)
        self._snippet = snippet
        self._snippet_id = snippet.id if snippet else None

        if snippet:
            self.label_edit.setText(snippet.label)
            self.trigger_type_combo.setCurrentText(snippet.trigger_type)
            self.keyword_edit.setText(snippet.keyword)
            self.word_boundary_checkbox.setChecked(snippet.word_boundary)
            self.hotkey_edit.set_hotkey(snippet.hotkey)
            self.expansion_edit.setPlainText(snippet.expansion_text)
            self.enabled_checkbox.setChecked(snippet.enabled)
        self._refresh_fields()

    def _refresh_fields(self) -> None:
        trigger_type = self.trigger_type_combo.currentText()
        is_keyword = trigger_type == "keyword"
        self.keyword_edit.setEnabled(is_keyword)
        self.word_boundary_checkbox.setEnabled(is_keyword)
        self.word_boundary_checkbox.setVisible(is_keyword)
        self.hotkey_edit.setEnabled(trigger_type == "hotkey")

    def _accept(self) -> None:
        snippet = self.snippet()
        if not snippet.label:
            QMessageBox.warning(self, "Validation", "Label is required.")
            return
        if not snippet.expansion_text:
            QMessageBox.warning(self, "Validation", "Expansion text is required.")
            return
        if snippet.trigger_type == "keyword" and not snippet.keyword:
            QMessageBox.warning(self, "Validation", "Keyword is required for keyword snippets.")
            return
        if snippet.trigger_type == "hotkey" and not snippet.hotkey:
            QMessageBox.warning(self, "Validation", "Hotkey is required for hotkey snippets.")
            return
        self.accept()

    def snippet(self) -> Snippet:
        pack_id = self._snippet.pack_id if self._snippet else ""
        use_count = self._snippet.use_count if self._snippet else 0
        trigger_type = self.trigger_type_combo.currentText()
        return Snippet(
            id=self._snippet_id or Snippet("", "").id,
            label=self.label_edit.text().strip(),
            trigger_type=trigger_type,
            keyword=self.keyword_edit.text().strip(),
            hotkey=self.hotkey_edit.hotkey(),
            expansion_text=self.expansion_edit.toPlainText(),
            enabled=self.enabled_checkbox.isChecked(),
            pack_id=pack_id,
            use_count=use_count,
            word_boundary=self.word_boundary_checkbox.isChecked() if trigger_type == "keyword" else False,
        )
