"""Per-agent tool choices for desktop chat and Live."""

from __future__ import annotations

from collections import defaultdict, deque
from functools import partial

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.widgets.settings.agent_tool_choices import (
    QUICK_ADD,
    Option,
    options,
    unavailable,
)
from roomkit_assistant.widgets.settings.controls import (
    SettingsToggle,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.search import normalized
from roomkit_assistant.widgets.tool_activity import ElidedLabel


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("agentToolButton")
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    return button


class ToolRow(QFrame):
    def __init__(self, option: Option, *, status: str | None = None) -> None:
        super().__init__()
        self.setObjectName("settingsLibraryItem")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 8, 5)
        layout.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(2)
        title = (
            ElidedLabel(option.title, self)
            if option.external
            else label(option.title, "settingsRowTitle")
        )
        title.setObjectName("settingsRowTitle")
        text.addWidget(title)
        if option.blocked:
            text.addWidget(label(option.blocked, "settingsError"))
        elif option.external:
            text.addWidget(label(option.hint, "settingsHint"))
        layout.addLayout(text, 1)
        if status is None and not option.batch and not option.blocked:
            status = "Individual"
        if status:
            layout.addWidget(label(status, "settingsHint", wrap=False))
        self.toggle = SettingsToggle(option.title)
        self.toggle.setAccessibleDescription(option.blocked or option.hint)
        if not option.external:
            title.setBuddy(self.toggle)
        layout.addWidget(self.toggle)
        self.setToolTip(option.hint)


class _Section(QFrame):
    def __init__(self, group: str) -> None:
        super().__init__()
        self.setObjectName("agentToolHeader")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 2, 8, 2)
        layout.setSpacing(6)
        layout.addWidget(label(group, "settingsSectionTitle"), 1)
        self.count = label("", "settingsHint", wrap=False)
        layout.addWidget(self.count)
        self.action = navigation_link("")
        layout.addWidget(self.action)


class AgentTools(QWidget):
    changed = Signal()
    configure_requested = Signal(str)

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self._selected: set[str] = set()
        self._history: deque[set[str]] = deque(maxlen=100)
        self._options: dict[str, Option] = {}
        self._rows: dict[str, ToolRow] = {}
        self._sections: dict[str, _Section] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._shown: dict[str, set[str]] = {}
        self.toggles: dict[str, SettingsToggle] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search tools and categories…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search agent tools")
        filters.addWidget(self.search, 1)
        self.filters = QTabBar()
        self.filters.setAccessibleName("Filter agent tools")
        self.filters.setObjectName("agentToolFilters")
        self.filters.setElideMode(Qt.ElideNone)
        self.filters.setDrawBase(False)
        self.filters.setExpanding(False)
        for name in ("All", "Selected", "Unavailable"):
            self.filters.addTab(name)
        filters.addWidget(self.filters)
        layout.addLayout(filters)

        shortcuts = QHBoxLayout()
        shortcuts.setSpacing(6)
        self.sets_button = _button("Tool sets…")
        self.sets_button.setToolTip("Add a tool set or save this selection for other profiles")
        shortcuts.addWidget(self.sets_button)
        self.shortcuts: dict[str, QPushButton] = {}
        for name, keys in QUICK_ADD.items():
            button = _button(f"+ {name}")
            button.clicked.connect(partial(self._quick_add, keys))
            self.shortcuts[name] = button
            shortcuts.addWidget(button)
        shortcuts.addStretch()
        layout.addLayout(shortcuts)

        actions = QHBoxLayout()
        self.summary = label("", "settingsHint")
        actions.addWidget(self.summary, 1)
        self.add = _button("")
        self.remove = _button("")
        self.undo = navigation_link("Undo")
        self.undo.setObjectName("agentToolUndo")
        self.undo.setToolTip("Undo the last permission change for this profile")
        self.add.clicked.connect(self._add_shown)
        self.remove.clicked.connect(self._remove_shown)
        self.undo.clicked.connect(self._undo)
        for control in (self.add, self.remove, self.undo):
            actions.addWidget(control)
        layout.addLayout(actions)

        card = QFrame()
        card.setObjectName("settingsCard")
        card.setFixedHeight(424)
        split = QHBoxLayout(card)
        split.setContentsMargins(5, 5, 5, 5)
        split.setSpacing(6)
        self.categories = QTreeWidget()
        self.categories.setObjectName("agentToolCategories")
        self.categories.setAccessibleName("Tool categories and selected counts")
        self.categories.setColumnCount(2)
        self.categories.setHeaderHidden(True)
        self.categories.setRootIsDecorated(False)
        self.categories.setFixedWidth(194)
        self.categories.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.categories.header().setStretchLastSection(False)
        self.categories.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.categories.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.categories.setIndentation(0)
        self.categories.setUniformRowHeights(True)
        split.addWidget(self.categories)
        self.listing = QScrollArea()
        self.listing.setWidgetResizable(True)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        split.addWidget(self.listing, 1)
        layout.addWidget(card)

        footer = QHBoxLayout()
        footer.addWidget(
            label(
                "Bulk add skips individual and unavailable tools. "
                "Global and provider limits still apply.",
                "settingsHint",
            ),
            1,
        )
        self.configure = navigation_link("Integrations →")
        self.configure.clicked.connect(self._configure)
        footer.addWidget(self.configure)
        layout.addLayout(footer)
        self.search.textChanged.connect(self._filter_changed)
        self.filters.currentChanged.connect(self._filter_changed)
        self.categories.currentItemChanged.connect(self._category_changed)
        self.refresh(settings)

    def refresh(self, settings: dict) -> None:
        updated = options(settings)
        if updated != self._options:
            self._options = updated
            self._history.clear()
            self._build()

    def select(self, tools: tuple[str, ...]) -> None:
        self._history.clear()
        self._selected = set(tools)
        with QSignalBlocker(self.search), QSignalBlocker(self.filters):
            self.search.clear()
            self.filters.setCurrentIndex(0)
        if self._selected - self._options.keys() != self._rows.keys() - self._options.keys():
            self._build()
        self._filter_changed()

    def values(self) -> tuple[str, ...]:
        return tuple(sorted(self._selected))

    def _build(self) -> None:
        """Reuse the same controls while filtering, selecting or undoing."""
        content = QWidget()
        self.listing.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._rows.clear()
        self._sections.clear()
        missing = sorted(self._selected - self._options.keys())
        self._catalog = {**self._options, **{key: unavailable(key) for key in missing}}
        for key, option in self._catalog.items():
            group = option.group
            if group not in self._sections:
                section = _Section(group)
                section.action.clicked.connect(partial(self._group_action, group))
                layout.addWidget(section)
                self._sections[group] = section
            row = ToolRow(option)
            row.toggle.clicked.connect(lambda checked, key=key: self._toggle(key, checked))
            layout.addWidget(row)
            self._rows[key] = row
        self.empty = label("No matching tools.", "settingsHint")
        self.empty.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.empty)
        layout.addStretch()
        current = self._group()
        with QSignalBlocker(self.categories):
            self.categories.clear()
            self._items.clear()
            for group in ("", *self._sections):
                caption = "Agenda" if group == "Calendar and reminders" else group
                item = QTreeWidgetItem(self.categories, [caption or "All categories", ""])
                item.setToolTip(0, group or "All categories")
                item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                item.setData(0, Qt.UserRole, group)
                self._items[group] = item
            self.categories.setCurrentItem(self._items.get(current, self._items[""]))
        self._render()

    def _group(self) -> str:
        item = self.categories.currentItem()
        return item.data(0, Qt.UserRole) if item else ""

    def _category_changed(self) -> None:
        self._render()
        self.listing.verticalScrollBar().setValue(0)

    def _filter_changed(self) -> None:
        with QSignalBlocker(self.categories):
            self.categories.setCurrentItem(self._items[""])
        self._category_changed()

    def _configure(self) -> None:
        group = self._group()
        target = {
            "Accounts": "accounts",
            "MCP servers": "mcp",
            "CLI tools": "cli",
            "Skills": "skills",
            "ACP projects": "acp",
            "Calls": "communications",
            "Messages": "communications",
            "Contacts": "communications",
        }.get(group, "tools")
        self.configure_requested.emit(f"integrations:{target}")

    def _filtered(self, words: list[str]) -> set[str]:
        candidates = self._options.keys() | self._selected
        matched = {k for k in candidates if self._catalog[k].matches(words)}
        if not matched:
            # "Web" should show Web tools, not Open app because its hint mentions a URL.
            matched = {k for k in candidates if self._catalog[k].matches(words, descriptions=True)}
        blocked = {k for k in matched if self._catalog[k].blocked}
        sets = (matched, matched & self._selected, blocked)
        for i, (name, keys) in enumerate(
            zip(("All", "Selected", "Unavailable"), sets, strict=True)
        ):
            self.filters.setTabText(i, f"{name} · {len(keys)}")
        return sets[self.filters.currentIndex()]

    def _update_categories(self, filtered: set[str]) -> None:
        groups: dict[str, set[str]] = defaultdict(set)
        for key in filtered:
            groups[self._catalog[key].group].add(key)
        group = self._group()
        for name, item in self._items.items():
            keys = groups[name] if name else filtered
            item.setText(1, f"{len(keys & self._selected)}/{len(keys)}")
            item.setHidden(bool(name and name != group and not keys))
        shown = groups[group] if group else filtered
        self._shown = {name: groups[name] & shown for name in self._sections}
        self._shown[""] = shown

    def _preview(self, keys: set[str]) -> str:
        return "\n".join(entry.title for k, entry in self._catalog.items() if k in keys)

    def _update_sections(self) -> None:
        for name, section in self._sections.items():
            keys = self._shown[name]
            section.setVisible(bool(keys))
            if keys:
                count = len(keys & self._selected)
                section.count.setText(f"{count}/{len(keys)}")
                adding = self._addable(keys)
                title = f"+ Add ({len(adding)})" if adding else f"Remove ({count})"
                section.action.setToolTip(self._preview(adding or (keys & self._selected)))
                section.action.setText(title)
                section.action.setAccessibleName(f"{name} · {title}")
                section.action.setVisible(bool(adding or count))

    def _render(self) -> None:
        words = normalized(self.search.text()).split()
        self._update_categories(self._filtered(words))
        self._update_sections()
        shown = self._shown[""]
        self.toggles.clear()
        for key, row in self._rows.items():
            row.setVisible(key in shown)
            if key in shown:
                row.toggle.setChecked(key in self._selected)
                row.toggle.setEnabled(not self._catalog[key].blocked or key in self._selected)
                self.toggles[key] = row.toggle
        self.empty.setVisible(not shown)
        self.empty.setText(
            "No tools selected."
            if not words and self.filters.currentIndex() == 1 and not self._selected
            else "No matching tools."
        )
        self._update_actions(shown)

    def _update_actions(self, shown: set[str]) -> None:
        unavailable_count = sum(bool(self._catalog[k].blocked) for k in self._selected)
        summary = f"{len(self._selected)} selected"
        if unavailable_count:
            summary += f" ({unavailable_count} unavailable)"
        self.summary.setText(summary)
        for name, button in self.shortcuts.items():
            available = self._addable(set(QUICK_ADD[name]))
            button.setEnabled(bool(available))
            button.setToolTip(self._preview(available) or "No more available tools to add.")
        adding = self._addable(shown)
        removing = shown & self._selected
        self.add.setText(f"Add shown ({len(adding)})")
        self.remove.setText(f"Remove shown ({len(removing)})")
        self.add.setToolTip(self._preview(adding))
        self.remove.setToolTip(self._preview(removing))
        self.add.setEnabled(bool(adding))
        self.remove.setEnabled(bool(removing))
        self.undo.setEnabled(bool(self._history))

    def _addable(self, keys: set[str]) -> set[str]:
        return {k for k in keys - self._selected if k in self._options and self._options[k].batch}

    def _change(self, selection: set[str]) -> None:
        if selection != self._selected:
            self._history.append(self._selected)
            self._selected = selection
            self._render()
            self.changed.emit()

    def _toggle(self, key: str, checked: bool) -> None:
        self._change(self._selected | {key} if checked else self._selected - {key})

    def _group_action(self, group: str) -> None:
        keys = self._shown[group]
        adding = self._addable(keys)
        self._change(self._selected | adding if adding else self._selected - keys)

    def choices(self) -> dict[str, Option]:
        return self._options.copy()

    def _quick_add(self, keys: tuple[str, ...]) -> None:
        self.add_reviewed(self._addable(set(keys)))

    def add_reviewed(self, keys: set[str]) -> None:
        """Add the choices from a single review as one undoable edit."""
        allowed = {k for k in keys if k in self._options and not self._options[k].blocked}
        if not allowed - self._selected:
            return
        with (
            QSignalBlocker(self.search),
            QSignalBlocker(self.filters),
            QSignalBlocker(self.categories),
        ):
            self.search.clear()
            self.filters.setCurrentIndex(1)
            self.categories.setCurrentItem(self._items[""])
        self._change(self._selected | allowed)
        self.listing.verticalScrollBar().setValue(0)

    def _add_shown(self) -> None:
        self._change(self._selected | self._addable(self._shown[""]))

    def _remove_shown(self) -> None:
        self._change(self._selected - self._shown[""])

    def _undo(self) -> None:
        if self._history:
            self._selected = self._history.pop()
            self._render()
            self.changed.emit()
