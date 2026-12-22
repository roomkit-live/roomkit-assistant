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

from roomkit_assistant import desktop_profiles, operation_catalog
from roomkit_assistant.agent_profiles import DEFAULT_RULE, ToolPermissions, ToolRule
from roomkit_assistant.toolset import SESSION_TOOLS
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
from roomkit_assistant.widgets.settings.tool_rules import Operations, RuleFields, headings
from roomkit_assistant.widgets.tool_activity import ElidedLabel


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("agentToolButton")
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    return button


class ToolRow(QFrame):
    def __init__(
        self, option: Option, *, status: str | None = None, profile: bool = False
    ) -> None:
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
        self.fields: RuleFields | None = None
        self.expand: QPushButton | None = None
        if profile and not option.blocked:
            if option.group in {"MCP servers", "Accounts"}:
                self.expand = navigation_link("▸ Tools")
                self.expand.setCheckable(True)
                self.expand.setAccessibleName(f"Tools · {option.title}")
                layout.addWidget(self.expand)
            elif option.group not in {"Skills", "ACP projects"}:
                self.fields = RuleFields(option.title, session_only=option.key in SESSION_TOOLS)
                layout.addWidget(self.fields)
        if status is None and not option.batch and not option.blocked and not self.expand:
            status = "Individual"
        self.status = label(status, "settingsHint", wrap=False) if status else None
        if self.status:
            layout.addWidget(self.status)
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
        self.button = _button(group)
        self.button.setObjectName("agentToolDisclosure")
        self.button.setCheckable(True)
        self.button.setAccessibleName(group)
        layout.addWidget(self.button, 1)
        self.headings = headings(switch=True)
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
        self.permissions = ToolPermissions()
        self._history: deque[tuple[set[str], ToolPermissions]] = deque(maxlen=100)
        self._configs: dict[str, dict] = {}
        self._operations: dict[str, Operations] = {}
        self._open: set[str] = set()
        self._focused: set[str] = set()
        self._options: dict[str, Option] = {}
        self._rows: dict[str, ToolRow] = {}
        self._sections: dict[str, _Section] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._shown: dict[str, set[str]] = {}
        self._operation_matches: set[str] = set()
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
        self.disclosure = navigation_link("Expand all")
        self.disclosure.clicked.connect(self._toggle_sections)
        shortcuts.addWidget(self.disclosure)
        layout.addLayout(shortcuts)

        actions = QHBoxLayout()
        self.category_button = _button("▸ Categories")
        self.category_button.setCheckable(True)
        self.category_button.setAccessibleName("Show category filter")
        self.category_button.toggled.connect(self._toggle_categories)
        actions.addWidget(self.category_button)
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
        self.categories.hide()
        self.listing = QScrollArea()
        self.listing.setWidgetResizable(True)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        split.addWidget(self.listing, 1)
        layout.addWidget(card)

        footer = QHBoxLayout()
        footer.addWidget(
            label(
                "Bulk add skips sensitive tools. Ask requires approval for each call. "
                "Autonomy applies to agent tasks.",
                "settingsHint",
            ),
            1,
        )
        self.configure = navigation_link("Tools & Skills →")
        self.configure.clicked.connect(self._configure)
        footer.addWidget(self.configure)
        layout.addLayout(footer)
        self.search.textChanged.connect(self._filter_changed)
        self.filters.currentChanged.connect(self._filter_changed)
        self.categories.currentItemChanged.connect(self._category_changed)
        self.refresh(settings)

    def refresh(self, settings: dict) -> None:
        updated = options(settings)
        configs = {
            item.key: item.entry
            for item in desktop_profiles.integrations(settings)
            if item.group in {"MCP servers", "Accounts"} and isinstance(item.entry, dict)
        }
        if (
            updated != self._options
            or configs != self._configs
            or any(
                key.startswith("mcp:") and operation_catalog.read(key) != view.catalog
                for key, view in self._operations.items()
            )
        ):
            self._configs = configs
            self._options = updated
            self._history.clear()
            self._build()

    def select(self, tools: tuple[str, ...], permissions: ToolPermissions | None = None) -> None:
        self._history.clear()
        self.permissions = permissions or ToolPermissions()
        self._open.clear()
        self._selected = set(tools)
        with QSignalBlocker(self.search), QSignalBlocker(self.filters):
            self.search.clear()
            self.filters.setCurrentIndex(0)
        if self._selected - self._options.keys() != self._rows.keys() - self._options.keys():
            self._build()
        self._filter_changed()

    def cancel_pending(self) -> None:
        for view in self._operations.values():
            view.cancel_pending()

    def reveal(self, key: str) -> None:
        """Follow a Permissions link without putting a private identifier in the search box."""
        self.filters.setCurrentIndex(0)
        option = self._options.get(key)
        self.search.setText(option.title if option and option.external else key)
        if option:
            self._focused.add(option.group)
            if self._rows[key].expand:
                self._focused.add(key)
            self._render()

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
        self._operations.clear()
        self._sections.clear()
        missing = sorted(self._selected - self._options.keys())
        self._catalog = {**self._options, **{key: unavailable(key) for key in missing}}
        for key, option in self._catalog.items():
            group = option.group
            if group not in self._sections:
                section = _Section(group)
                section.action.clicked.connect(partial(self._group_action, group))
                section.button.clicked.connect(
                    lambda checked, group=group: self._fold(group, checked)
                )
                layout.addWidget(section)
                layout.addWidget(section.headings)
                self._sections[group] = section
            row = ToolRow(option, profile=True)
            if row.fields:
                row.fields.edited.connect(partial(self._rule, key, ""))
            row.toggle.clicked.connect(lambda checked, key=key: self._toggle(key, checked))
            layout.addWidget(row)
            self._rows[key] = row
            if row.expand:
                view = Operations(key, option.title, self._configs[key])
                view.edited.connect(partial(self._rule, key))
                view.preset.connect(partial(self._preset, key))
                view.refreshed.connect(self._render)
                row.expand.clicked.connect(lambda checked, key=key: self._fold(key, checked))
                layout.addWidget(view)
                self._operations[key] = view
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

    def _expanded(self) -> set[str]:
        if self._group() or self.search.text().strip() or self.filters.currentIndex():
            return self._focused
        return self._open

    def _fold(self, group: str, checked: bool) -> None:
        groups = self._expanded()
        if checked:
            groups.add(group)
        else:
            groups.discard(group)
        self._render()

    def _toggle_sections(self) -> None:
        groups = self._expanded()
        visible = {name for name in self._sections if self._shown[name]}
        if groups & visible:
            groups.difference_update(visible | self._operations.keys())
        else:
            groups.update(visible)
        self._render()

    def _toggle_categories(self, visible: bool) -> None:
        self.categories.setVisible(visible)
        self.category_button.setText("▾ Categories" if visible else "▸ Categories")
        if visible:
            self.categories.setFocus()
        else:
            self.categories.setCurrentItem(self._items[""])

    def _category_changed(self) -> None:
        words = normalized(self.search.text()).split()
        self._focused = set(self._sections)
        self._focused.update(
            key
            for key, view in self._operations.items()
            if not self._catalog[key].matches(words) and view.matches(words)
        )
        self._render()
        self.listing.verticalScrollBar().setValue(0)

    def _filter_changed(self) -> None:
        with QSignalBlocker(self.categories):
            self.categories.setCurrentItem(self._items[""])
        self._category_changed()

    def _destination(self) -> tuple[str, str]:
        group = self._group()
        if not group:
            matches = [name for name in self._sections if self._shown[name]]
            if len(matches) == 1:
                group = matches[0]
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
        page = (
            "integrations" if target in {"accounts", "acp", "communications"} else "tools_skills"
        )
        return page, target

    def _configure(self) -> None:
        page, target = self._destination()
        self.configure_requested.emit(f"{page}:{target}")

    def _filtered(self, words: list[str]) -> set[str]:
        candidates = self._options.keys() | self._selected
        matched = {k for k in candidates if self._catalog[k].matches(words)}
        self._operation_matches = {
            k for k, view in self._operations.items() if k not in matched and view.matches(words)
        }
        matched.update(self._operation_matches)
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
        opened = self._expanded()
        self.disclosure.setText(
            "Collapse all"
            if any(self._shown[n] for n in opened if n in self._sections)
            else "Expand all"
        )
        for name, section in self._sections.items():
            keys = self._shown[name]
            expanded = name in opened
            section.button.setChecked(expanded)
            section.button.setText(f"{'▾' if expanded else '▸'}  {name}")
            section.headings.setVisible(
                expanded and any(self._rows[k].fields for k in keys & self._selected)
            )
            section.setVisible(bool(keys))
            if keys:
                count = len(keys & self._selected)
                section.count.setText(f"{count}/{len(keys)}")
                adding = self._addable(keys)
                removing = (keys & self._selected) - self._operation_matches
                title = f"+ Add ({len(adding)})" if adding else f"Remove ({len(removing)})"
                section.action.setToolTip(self._preview(adding or removing))
                section.action.setText(title)
                section.action.setAccessibleName(f"{name} · {title}")
                section.action.setVisible(expanded and bool(adding or removing))

    def _render(self) -> None:
        words = normalized(self.search.text()).split()
        self._update_categories(self._filtered(words))
        self._update_sections()
        shown = self._shown[""]
        self.toggles.clear()
        for key, row in self._rows.items():
            visible = key in shown and self._catalog[key].group in self._expanded()
            row.setVisible(visible)
            selected = key in self._selected
            if row.fields:
                row.fields.setVisible(selected)
                if row.status:
                    row.status.setVisible(not selected)
                if selected:
                    row.fields.display(self.permissions.rule(key))
            if row.expand:
                view = self._operations[key]
                match = key in self._operation_matches
                expanded = key in self._expanded()
                row.expand.setChecked(expanded)
                size = f" ({len(view.catalog)})" if view.catalog is not None else ""
                row.expand.setText(f"{'▾' if expanded else '▸'} Tools{size}")
                view.setVisible(visible and expanded)
                if visible and expanded:
                    view.display(self.permissions, selected, words if match else [])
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
        page, _ = self._destination()
        self.configure.setText("Integrations →" if page == "integrations" else "Tools && Skills →")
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
        # Searching for a single operation must not revoke its whole integration.
        removing = (shown & self._selected) - self._operation_matches
        scope = (
            "matches"
            if self.search.text().strip() or self._group() or self.filters.currentIndex()
            else "all"
        )
        self.add.setText(f"Add {scope} ({len(adding)})")
        self.remove.setText(f"Remove {scope} ({len(removing)})")
        self.add.setToolTip(self._preview(adding))
        self.remove.setToolTip(self._preview(removing))
        self.add.setEnabled(bool(adding))
        self.remove.setEnabled(bool(removing))
        self.undo.setEnabled(bool(self._history))

    def _addable(self, keys: set[str]) -> set[str]:
        return {k for k in keys - self._selected if k in self._options and self._options[k].batch}

    def _rule(self, key: str, operation: str, rule: ToolRule) -> None:
        default = self.permissions.rule(key)
        entries = self.permissions.operations.get(key, {}).copy()
        if operation:
            if rule == default:
                entries.pop(operation, None)
            else:
                entries[operation] = rule
        else:
            default = rule
        self._preset(key, default, entries)

    def _preset(self, key: str, default: ToolRule, entries: dict[str, ToolRule]) -> None:
        if key not in self._selected:
            return
        rules = self.permissions.rules.copy()
        operations = self.permissions.operations.copy()
        if default == DEFAULT_RULE:
            rules.pop(key, None)
        else:
            rules[key] = default
        if entries:
            operations[key] = entries
        else:
            operations.pop(key, None)
        self._change(self._selected, ToolPermissions(rules=rules, operations=operations))

    def _change(self, selection: set[str], permissions: ToolPermissions | None = None) -> None:
        if permissions is None:
            permissions = ToolPermissions(
                rules={k: v for k, v in self.permissions.rules.items() if k in selection},
                operations={
                    k: v for k, v in self.permissions.operations.items() if k in selection
                },
            )
        if selection != self._selected or permissions != self.permissions:
            self._history.append((self._selected, self.permissions))
            self.permissions = permissions
            self._selected = selection
            self._render()
            self.changed.emit()

    def _toggle(self, key: str, checked: bool) -> None:
        self._change(self._selected | {key} if checked else self._selected - {key})

    def _group_action(self, group: str) -> None:
        keys = self._shown[group] - self._operation_matches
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
        self._focused = set(self._sections)
        self._change(self._selected | allowed)
        self.listing.verticalScrollBar().setValue(0)

    def _add_shown(self) -> None:
        self._change(self._selected | self._addable(self._shown[""]))

    def _remove_shown(self) -> None:
        self._change(self._selected - (self._shown[""] - self._operation_matches))

    def _undo(self) -> None:
        if self._history:
            self._selected, self.permissions = self._history.pop()
            self._render()
            self.changed.emit()
