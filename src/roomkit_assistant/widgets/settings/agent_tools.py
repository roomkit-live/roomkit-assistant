"""Per-agent tool choices. Never put integration credentials in profile drafts."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from roomkit_assistant import desktop_profiles, tool_catalog
from roomkit_assistant.widgets.settings.controls import SettingsSection, SettingsToggle, label
from roomkit_assistant.widgets.settings.search import normalized


@dataclass(frozen=True)
class _Option:
    key: str
    group: str
    title: str
    hint: str
    blocked: bool = False


_HINTS = {
    "MCP servers": "Allow tools, instructions and skills enabled for this server.",
    "CLI tools": "Allow this command with your computer’s permissions.",
    "Skills": "Allow this enabled skill in chat and Live.",
    "ACP projects": "Delegate coding tasks within this project’s access settings.",
}


class AgentTools(QWidget):
    changed = Signal()

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self._selected: set[str] = set()
        self._options: list[_Option] = []
        self.toggles: dict[str, SettingsToggle] = {}
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(14)
        self._layout.addWidget(
            label(
                "Choose tools for desktop chat and Live. Global permissions and provider limits "
                "still apply. External services appear here when enabled in Integrations.",
                "settingsHint",
            )
        )
        controls = QHBoxLayout()
        self.group = QComboBox()
        self.group.setAccessibleName("Tool category")
        controls.addWidget(self.group)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a tool across categories…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search agent tools")
        controls.addWidget(self.search, 1)
        self._layout.addLayout(controls)
        self.summary = label("", "settingsHint")
        self._layout.addWidget(self.summary)
        self._rows: SettingsSection | None = None
        self.group.currentIndexChanged.connect(self._render)
        self.search.textChanged.connect(self._render)
        self.refresh(settings)

    def refresh(self, settings: dict) -> None:
        off = tool_catalog.disabled_tools(settings)
        options = [
            _Option(
                t.name,
                t.group,
                "Background tasks" if t.name == "start_conversation_task" else t.label,
                "Allow work during Live and written tasks that continue after Live ends."
                if t.name == "start_conversation_task"
                else t.description,
                t.name in off,
            )
            for t in tool_catalog.CATALOG
        ]
        options.extend(
            _Option(item.key, item.group, item.title.replace("<", "‹"), _HINTS[item.group])
            for item in desktop_profiles.integrations(settings)
        )
        if options == self._options:
            return
        self._options = options
        with QSignalBlocker(self.group):
            selected = self.group.currentData()
            self.group.clear()
            self.group.addItem("Selected tools", "")
            for group in dict.fromkeys(o.group for o in options):
                self.group.addItem(group, group)
            self.group.setCurrentIndex(max(0, self.group.findData(selected)))
        self._render()

    def select(self, tools: tuple[str, ...]) -> None:
        self._selected = set(tools)
        with QSignalBlocker(self.search), QSignalBlocker(self.group):
            self.search.clear()
            self.group.setCurrentIndex(0 if tools else 1)
        self._render()

    def values(self) -> tuple[str, ...]:
        return tuple(sorted(self._selected))

    def _summary(self) -> None:
        available = {o.key for o in self._options if not o.blocked}
        self.summary.setText(
            f"{len(self._selected)} selected · "
            f"{len(self._selected - available)} disabled or unavailable in Integrations"
        )

    def _toggle(self, key: str, checked: bool) -> None:
        if checked:
            self._selected.add(key)
        else:
            self._selected.discard(key)
        self._summary()
        self.changed.emit()

    def _render(self) -> None:
        self._summary()
        if self._rows:
            self._layout.removeWidget(self._rows)
            self._rows.hide()
            self._rows.deleteLater()
        self.toggles.clear()
        words = normalized(self.search.text()).split()
        self.group.setEnabled(not words)
        group = self.group.currentData()
        title = "Search results" if words else self.group.currentText()
        self._rows = SettingsSection(title)
        self._layout.addWidget(self._rows)
        options = list(self._options)
        # A disappeared server can still be revoked without exposing its ID.
        missing = self._selected - {o.key for o in options}
        options.extend(
            _Option(k, "", "Unavailable tool", "Remove this permission.", True)
            for k in sorted(missing)
        )
        for option in options:
            selected = option.key in self._selected
            if words:
                text = normalized(f"{option.title} {option.group} {option.hint}")
                if not all(word in text for word in words):
                    continue
            elif not (option.group == group if group else selected):
                continue
            hint = option.hint
            if option.blocked:
                hint = "Disabled in Integrations. " + hint
            toggle = SettingsToggle(option.title, selected)
            toggle.setEnabled(not option.blocked or selected)
            if option.blocked:
                toggle.toggled.connect(toggle.setEnabled)
            toggle.toggled.connect(lambda on, key=option.key: self._toggle(key, on))
            self.toggles[option.key] = toggle
            self._rows.add_row(option.title, hint, toggle)
        if not self.toggles:
            empty = label(
                "No matching tools." if words else "Choose a category to add tools.",
                "settingsHint",
            )
            empty.setContentsMargins(16, 16, 16, 16)
            self._rows.add_widget(empty)
