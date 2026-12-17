"""Review a profile template or a named tool set before editing a profile."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.agent_presets import BUILTIN_SETS, TEMPLATES, ToolSets
from roomkit_assistant.widgets.settings.agent_tool_choices import Option, unavailable
from roomkit_assistant.widgets.settings.agent_tools import ToolRow
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingsTabs, label


def _choice(title: str) -> QComboBox:
    combo = QComboBox()
    combo.setAccessibleName(title)
    combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return combo


def _field(layout: QVBoxLayout, title: str, field: QWidget) -> None:
    caption = label(title, "settingsSectionTitle")
    caption.setBuddy(field)
    layout.addWidget(caption)
    layout.addWidget(field)


def _actions(dialog: QDialog, layout: QVBoxLayout, title: str) -> QPushButton:
    buttons = QHBoxLayout()
    buttons.addStretch()
    cancel = QPushButton("Cancel")
    cancel.setAutoDefault(False)
    cancel.clicked.connect(dialog.reject)
    buttons.addWidget(cancel)
    primary = QPushButton(title)
    primary.setObjectName("settingsPrimary")
    primary.setDefault(True)
    buttons.addWidget(primary)
    layout.addLayout(buttons)
    return primary


def _development(keys: tuple[str, ...], choices: dict[str, Option]) -> tuple[str, ...]:
    # These integrations are offered for review, never checked by default.
    return keys + tuple(k for k in choices if k.startswith(("acp:", "cli:")))


class ToolReview(QWidget):
    """A snapshot preview. Existing grants are read-only and never re-applied."""

    changed = Signal()

    def __init__(self, choices: dict[str, Option]) -> None:
        super().__init__()
        self._choices = choices
        self.rows: dict[str, ToolRow] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = label("", "settingsSectionTitle")
        layout.addWidget(self.summary)
        self.listing = QScrollArea()
        self.listing.setWidgetResizable(True)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setMinimumHeight(124)
        self.listing.setAccessibleName("Review tools")
        layout.addWidget(self.listing, 1)

    def show_tools(
        self,
        keys: tuple[str, ...],
        *,
        existing: tuple[str, ...] = (),
        saving: bool = False,
        keep_choices: bool = False,
    ) -> None:
        previous = {k: r.toggle.isChecked() for k, r in self.rows.items()} if keep_choices else {}
        self.rows.clear()
        content = QWidget()
        self.listing.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for key in dict.fromkeys(keys):
            option = self._choices.get(key) or unavailable(key)
            granted = key in existing
            status = "Already selected" if granted else ("" if saving else None)
            row = ToolRow(option, status=status)
            checked = previous.get(key, saving or option.batch)
            row.toggle.setChecked(granted or (not option.blocked and checked))
            row.toggle.setEnabled(not granted and not option.blocked)
            row.toggle.toggled.connect(self._update)
            layout.addWidget(row)
            self.rows[key] = row
        if not self.rows:
            hint = "Select tools in the profile first." if saving else "No suggested tools."
            layout.addWidget(label(hint, "settingsHint"))
        layout.addStretch()
        self._update()

    def selection(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                k
                for k, row in self.rows.items()
                if row.toggle.isEnabled() and row.toggle.isChecked()
            )
        )

    def _update(self) -> None:
        self.summary.setText(f"Tools · {len(self.selection())} selected")
        self.changed.emit()


class NewProfileDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        choices: dict[str, Option],
        library: ToolSets,
        unique: Callable[[str], bool],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("New profile")
        self.resize(540, 552)
        self._unique = unique
        self._choices = choices
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        self.name = QLineEdit()
        self.name.setMaxLength(60)
        self.name.setAccessibleName("Profile name")
        self.name.setPlaceholderText("Give your agent a name")
        _field(layout, "Profile name", self.name)
        self.warning = FeedbackLabel()
        layout.addWidget(self.warning)
        self.template = _choice("Profile template")
        self.template.addItems([p.name for p in TEMPLATES])
        _field(layout, "Start from", self.template)
        self.description = label("", "settingsDescription")
        layout.addWidget(self.description)
        self.extra = _choice("Additional saved tool set")
        self.extra.addItem("No additional tool set", ())
        for name, keys in library.sets.items():
            self.extra.addItem(name, keys)
        if library.sets:
            _field(layout, "Add a saved tool set", self.extra)
        else:
            self.extra.setParent(self)
            self.extra.hide()
        self.review = ToolReview(choices)
        layout.addWidget(self.review, 1)
        layout.addWidget(
            label(
                "Choose individual tools explicitly. Assign this agent after creation.",
                "settingsHint",
            )
        )
        self.create_button = _actions(self, layout, "Create profile")
        self.create_button.clicked.connect(self.accept)
        self.name.textChanged.connect(self._validate)
        self.template.currentIndexChanged.connect(self._preview)
        self.extra.currentIndexChanged.connect(lambda: self._preview(keep_choices=True))
        self._preview()
        self._validate()

    def _validate(self) -> None:
        name = self.name.text().strip()
        valid = self._unique(name)
        self.create_button.setEnabled(valid)
        self.warning.set_status(
            "Choose a unique profile name." if name and not valid else "", "error"
        )

    def _preview(self, *, keep_choices: bool = False) -> None:
        preset = TEMPLATES[self.template.currentIndex()]
        text = "Start with no instructions or personality. Use the default conversation voice."
        if preset.personality:
            text = f"{preset.personality} · {preset.instructions}"
        if preset.call_instructions:
            text += f"\nOutgoing calls · {preset.call_instructions}"
        if preset.whatsapp_instructions:
            text += f"\nWhatsApp guests and groups · {preset.whatsapp_instructions}"
        self.description.setText(text)
        keys = preset.tools
        if preset.name == "Developer":
            keys = _development(keys, self._choices)
        self.review.show_tools(keys + tuple(self.extra.currentData()), keep_choices=keep_choices)

    def values(self) -> dict:
        preset = TEMPLATES[self.template.currentIndex()]
        return {
            "name": self.name.text().strip(),
            "personality": preset.personality,
            "instructions": preset.instructions,
            "call_instructions": preset.call_instructions,
            "whatsapp_instructions": preset.whatsapp_instructions,
            "tools": self.review.selection(),
        }


class ToolSetsDialog(QDialog):
    """Use a set once, or save a selection without changing the current profile."""

    def __init__(
        self,
        parent: QWidget,
        choices: dict[str, Option],
        selected: tuple[str, ...],
        library: ToolSets | None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tool sets")
        self.resize(525, 510)
        self.library = library
        self.additions: set[str] = set()
        self._choices = choices
        self._selected = selected
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 18)
        self.use = QWidget()
        use = QVBoxLayout(self.use)
        use.setContentsMargins(0, 0, 0, 0)
        use.setSpacing(10)
        self.choice = _choice("Choose a tool set")
        self.delete = QPushButton("Delete…")
        self.delete.setAutoDefault(False)
        self.delete.setObjectName("settingsDanger")
        self.delete.clicked.connect(self._delete)
        selection = QHBoxLayout()
        selection.addWidget(self.choice, 1)
        selection.addWidget(self.delete)
        use.addLayout(selection)
        self.review = ToolReview(choices)
        use.addWidget(self.review, 1)
        use.addWidget(
            label(
                "Choose individual tools explicitly. Existing permissions stay unchanged.",
                "settingsHint",
            )
        )
        self.save_tab = QWidget()
        save = QVBoxLayout(self.save_tab)
        save.setContentsMargins(0, 0, 0, 0)
        save.setSpacing(10)
        self.target = _choice("Save as a new set or update an existing set")
        self.target.addItem("New tool set", "")
        if library is not None:
            for name in library.sets:
                self.choice.addItem(f"Saved · {name}", name)
                self.target.addItem(f"Update · {name}", name)
        for name in BUILTIN_SETS:
            self.choice.addItem(f"Built-in · {name}", None)
            self.choice.setItemData(self.choice.count() - 1, name, Qt.UserRole + 1)
        save.addWidget(self.target)
        self.name = QLineEdit()
        self.name.setMaxLength(60)
        self.name.setAccessibleName("Tool set name")
        self.name.setPlaceholderText("Tool set name")
        save.addWidget(self.name)
        self.warning = FeedbackLabel()
        save.addWidget(self.warning)
        self.snapshot = ToolReview(choices)
        self.snapshot.show_tools(selected, saving=True)
        save.addWidget(self.snapshot, 1)
        save.addWidget(
            label(
                "Save these tools for reuse. Editing a set leaves existing profiles unchanged.",
                "settingsHint",
            )
        )
        self.tabs = SettingsTabs([("Add to profile", self.use), ("Save selection", self.save_tab)])
        layout.addWidget(self.tabs, 1)
        if library is None:
            self.tabs.bar.setTabEnabled(1, False)
            layout.addWidget(
                label(
                    "Saved tool sets could not be read. Their data will be preserved.",
                    "settingsError",
                )
            )
        self.submit = _actions(self, layout, "Add tools")
        self.submit.clicked.connect(self._submit)
        self.choice.currentIndexChanged.connect(self._preview)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.name.textChanged.connect(self._validate)
        self.tabs.current_changed.connect(self._validate)
        self.review.changed.connect(self._validate)
        self.snapshot.changed.connect(self._validate)
        self._preview()

    def _preview(self) -> None:
        saved = self.choice.currentData()
        self.delete.setVisible(bool(saved))
        if saved and self.library is not None:
            keys = self.library.sets[saved]
        else:
            name = self.choice.currentData(Qt.UserRole + 1)
            keys = BUILTIN_SETS[name]
            if name == "Development":
                keys = _development(keys, self._choices)
        self.review.show_tools(keys, existing=self._selected)

    def _target_changed(self) -> None:
        self.name.setText(self.target.currentData())
        self._validate()

    def _validate(self) -> None:
        if self.tabs.bar.currentIndex() == 0:
            count = len(self.review.selection())
            self.submit.setText(f"Add tools ({count})")
            self.submit.setEnabled(bool(count))
            return
        if self.library is None:
            self.submit.setEnabled(False)
            return
        name = self.name.text().strip()
        old = self.target.currentData()
        valid = ToolSets.valid_name(name) and not any(
            other.casefold() == name.casefold() and other != old for other in self.library.sets
        )
        self.submit.setText("Update set…" if old else "Save set")
        self.submit.setEnabled(bool(self.snapshot.selection()) and valid)
        self.warning.set_status(
            "Choose a unique tool set name." if name and not valid else "", "error"
        )

    def _submit(self) -> None:
        if self.tabs.bar.currentIndex() == 0:
            self.additions = set(self.review.selection())
        elif self.library is not None:
            old = self.target.currentData()
            if old and not self._confirm("Replace this set with the selected tools?"):
                return
            sets = self.library.sets.copy()
            sets.pop(old, None)
            sets[self.name.text().strip()] = self.snapshot.selection()
            self.library = ToolSets(sets=sets)
        self.accept()

    def _confirm(self, question: str) -> bool:
        buttons = QMessageBox.StandardButton
        return (
            QMessageBox.question(
                self,
                "Tool sets",
                f"{question} Existing profiles will keep their tools.",
                buttons.Yes | buttons.Cancel,
                buttons.Cancel,
            )
            == buttons.Yes
        )

    def _delete(self) -> None:
        name = self.choice.currentData()
        if name and self.library is not None and self._confirm("Delete this saved tool set?"):
            sets = self.library.sets.copy()
            del sets[name]
            self.library = ToolSets(sets=sets)
            self.accept()
