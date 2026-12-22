"""Edit and import the local contact directory for calls and messages."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.phone_contacts import compact_number, valid_number
from roomkit_assistant.widgets.settings.contact_import import ContactImportForm
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    focus_in_view,
    label,
    navigation_link,
)

_REMOVE_WIDTH = 32


class _ContactRow(QWidget):
    def __init__(self, line: str) -> None:
        super().__init__()
        self._original = line
        name, _, number = line.partition("=")
        self._initial = name.strip(), number.strip()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        fields = QHBoxLayout()
        fields.setSpacing(12)
        self.name = QLineEdit(self._initial[0])
        self.number = QLineEdit(self._initial[1])
        for field, title in ((self.name, "Name"), (self.number, "Phone number")):
            field.setProperty("settingsFormField", True)
            field.setAccessibleName(title)
            # A pasted separator or line break must never create another contact.
            field.setValidator(
                QRegularExpressionValidator(QRegularExpression(r"[^=\p{Cc}\p{Zl}\p{Zp}]*"), field)
            )
            fields.addWidget(field, 1)
        self.name.setPlaceholderText("Name")
        self.number.setPlaceholderText("+15145550123 or 101")
        self.remove = QPushButton("×")
        self.remove.setObjectName("settingsRemoveEntry")
        self.remove.setAutoDefault(False)
        self.remove.setFixedWidth(_REMOVE_WIDTH)
        self.remove.setCursor(Qt.PointingHandCursor)
        fields.addWidget(self.remove)
        layout.addLayout(fields)
        self.feedback = FeedbackLabel()
        layout.addWidget(self.feedback)
        self.name.returnPressed.connect(self.number.setFocus)
        self.name.textChanged.connect(self._update_labels)
        self._update_labels()
        for field in (self.name, self.number):
            field.textChanged.connect(self.feedback.hide)
            field.editingFinished.connect(self._validate)
        self._validate()

    def _update_labels(self) -> None:
        name = self.name.text().strip()
        self.number.setAccessibleName(f"Phone number for {name}" if name else "Phone number")
        action = f"Remove {name}" if name else "Remove contact"
        self.remove.setAccessibleName(action)
        self.remove.setToolTip(action)

    def line(self) -> str:
        name, number = self.name.text().strip(), self.number.text().strip()
        if (name, number) == self._initial:
            return self._original
        if not name and not number:
            return ""
        compact = compact_number(number)
        if valid_number(compact, extensions=True):
            number = compact
        return f"{name} = {number}"

    def _validate(self) -> None:
        name, _, number = self.line().partition("=")
        problem = ""
        if number.strip() and not name.strip():
            problem = "Enter a name for this number."
        elif name.strip() and not valid_number(number.strip(), extensions=True):
            if not number.strip() and self.number.hasFocus():
                return
            problem = "Enter an international number starting with + or a SIP extension."
        self.feedback.set_status(problem, "error")


class SavedContactsPage(QWidget):
    def __init__(self, directory: str) -> None:
        super().__init__()
        self._directory = directory
        self._loaded = False
        self.rows: list[_ContactRow] = []
        self._removed: list[tuple[int, _ContactRow]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        heading = QHBoxLayout()
        heading.addWidget(label("Saved contacts", "settingsPageTitle"), 1)
        self.back = navigation_link("← Back to Communications")
        heading.addWidget(self.back)
        layout.addLayout(heading)
        layout.addWidget(
            label(
                "Use an international number starting with + for calls and messages. "
                "Extensions work with SIP calls only.",
                "settingsDescription",
            )
        )
        card = QFrame()
        card.setObjectName("settingsCard")
        content = QVBoxLayout(card)
        content.setContentsMargins(16, 16, 16, 16)
        content.setSpacing(12)
        self.header = QWidget()
        columns = QHBoxLayout(self.header)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(12)
        columns.addWidget(label("Name", "settingsRowTitle"), 1)
        columns.addWidget(label("Phone number", "settingsRowTitle"), 1)
        columns.addSpacing(_REMOVE_WIDTH + columns.spacing())
        content.addWidget(self.header)
        self.empty = label("No saved contacts yet.", "settingsHint")
        content.addWidget(self.empty)
        self._list = QVBoxLayout()
        self._list.setSpacing(10)
        content.addLayout(self._list)
        actions = QHBoxLayout()
        self.add = QPushButton("+ Add contact")
        self.add.setAutoDefault(False)
        self.add.setObjectName("settingsPrimary")
        self.add.clicked.connect(self._add)
        actions.addWidget(self.add)
        self.import_button = QPushButton("Import CSV…")
        self.import_button.setAutoDefault(False)
        self.import_button.clicked.connect(self._open_import)
        actions.addWidget(self.import_button)
        actions.addStretch()
        self.undo = navigation_link("Undo removal")
        self.undo.clicked.connect(self._undo)
        actions.addWidget(self.undo)
        content.addLayout(actions)
        self.importer = ContactImportForm(self.serialize)
        self.importer.cancel.clicked.connect(self._close_import)
        self.importer.confirm.clicked.connect(self._import)
        self.back.clicked.connect(self.importer.reset)
        content.addWidget(self.importer)
        layout.addWidget(card)
        layout.addStretch()

    def load(self) -> None:
        if self._loaded:
            return
        for line in self._directory.splitlines():
            if line.strip():
                self._append(line)
        self._loaded = True
        self._update_actions()

    def serialize(self) -> str:
        if not self._loaded:
            return self._directory
        return "\n".join(line for row in self.rows if (line := row.line()))

    def _open_import(self) -> None:
        self.importer.show()
        self.importer.refresh()
        focus_in_view(self.importer.text, reveal=self.importer)

    def _close_import(self) -> None:
        self.importer.reset()
        focus_in_view(self.import_button)

    def _import(self) -> None:
        for line in self.importer.lines:
            self._append(line).show()
        self._close_import()
        self._update_actions()

    def _append(self, line: str) -> _ContactRow:
        row = _ContactRow(line)
        self._list.addWidget(row)
        self.rows.append(row)
        row.remove.clicked.connect(partial(self._remove, row))
        for field in (row.name, row.number):
            field.textChanged.connect(self.importer.refresh)
        return row

    def _add(self) -> None:
        row = self._append("")
        row.show()
        self._update_actions()
        focus_in_view(row.name)

    def _remove(self, row: _ContactRow) -> None:
        self._removed.append((self.rows.index(row), row))
        self.rows.remove(row)
        row.hide()
        self._update_actions()
        self.undo.setFocus()

    def _undo(self) -> None:
        index, row = self._removed.pop()
        self.rows.insert(index, row)
        row.show()
        self._update_actions()
        focus_in_view(row.name)

    def _update_actions(self) -> None:
        self.empty.setVisible(not self.rows)
        self.header.setVisible(bool(self.rows))
        self.undo.setVisible(bool(self._removed))
        self.importer.refresh()
