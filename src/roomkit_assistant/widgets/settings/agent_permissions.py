"""Read-only comparison of a profile's desktop and assigned WhatsApp permissions."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import agent_permissions as checks
from roomkit_assistant import agent_whatsapp_permissions as wa
from roomkit_assistant.agent_profiles import CONVERSATION, AgentProfile
from roomkit_assistant.widgets.settings.agent_tool_choices import Option, unavailable
from roomkit_assistant.widgets.settings.controls import label, navigation_link
from roomkit_assistant.widgets.settings.style import settings_colors
from roomkit_assistant.widgets.tool_activity import ElidedLabel

_BASE = {
    "web_search": "Web search",
    "messages": "Text replies",
    "photos": "Receive photos",
    "voice_notes": "Voice notes",
    "incoming_calls": "Incoming calls",
    "call_search": "Search during calls",
    "call_text": "Text during calls",
    "read": "Read files",
    "get_agenda": "Daily agenda",
    "recent_context": "Recent context",
    "remember": "Save history",
}
_LINKS = {
    "profile:text": "Agent text model",
    "profile:tools": "Agent tools",
    "profile:whatsapp": "Agent WhatsApp settings",
    "profile:memory": "Agent memory",
    checks.TEXT: "Text chat",
    checks.VOICE: "Voice setup",
    "conversation:images": "Images",
    checks.TOOLS: "Built-in tools",
    "tools_skills:mcp": "MCP servers",
    "tools_skills:cli": "CLI tools",
    "tools_skills:skills": "Skills",
    checks.COMMUNICATIONS: "Communications",
    "models": "Models & components",
    "providers": "Providers & keys",
    "privacy": "Privacy & memory",
}
_COLORS = {"Allowed": "success", "Off": "error", "Check": "warning", "—": "muted"}


class PermissionPreview(QWidget):
    navigate = Signal(str, str, object)

    def __init__(self) -> None:
        super().__init__()
        self._profile = ""
        self._uses: dict[str, list[wa.Preview]] = {}
        self._columns: dict[str, dict[str, checks.Permission]] = {}
        self._titles: dict[str, str] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        self.heading = ElidedLabel("", self)
        self.heading.setObjectName("settingsSectionTitle")
        heading.addWidget(self.heading, 1)
        self.configure = navigation_link("WhatsApp settings →")
        self.configure.clicked.connect(lambda: self.navigate.emit(wa.CHAT, "", None))
        heading.addWidget(self.configure)
        layout.addLayout(heading)
        self.hint = label("", "settingsHint")
        layout.addWidget(self.hint)
        selectors = QHBoxLayout()
        self.pickers: dict[str, QComboBox] = {}
        for role in (wa.GUEST, wa.GROUP):
            combo = QComboBox()
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            combo.setAccessibleName(f"WhatsApp {role.lower()} to compare")
            combo.currentIndexChanged.connect(self._populate)
            selectors.addWidget(combo, 1)
            self.pickers[role] = combo
        layout.addLayout(selectors)
        self.table = QTableWidget()
        self.table.setObjectName("agentPermissions")
        self.table.setAccessibleName("Effective permissions by channel")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.currentCellChanged.connect(self._explain)
        layout.addWidget(self.table)
        card = QFrame()
        card.setObjectName("settingsCard")
        detail = QVBoxLayout(card)
        detail.setContentsMargins(14, 10, 14, 10)
        detail.setSpacing(4)
        row = QHBoxLayout()
        self.title = label("", "settingsRowTitle")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.title, 1)
        self.link = navigation_link("")
        self.link.clicked.connect(self._open)
        row.addWidget(self.link)
        detail.addLayout(row)
        self.reason = label("", "settingsHint")
        self.reason.setTextFormat(Qt.PlainText)
        detail.addWidget(self.reason)
        layout.addWidget(card)
        layout.addWidget(
            label(
                "Devices, providers and approvals are checked when you use a tool. "
                "Outgoing calls use separate controls.",
                "settingsHint",
            )
        )

    def refresh(self, settings: dict, profile: AgentProfile, options: dict[str, Option]) -> None:
        changed = self._profile != profile.id
        self.heading.set_full_text(f"Effective permissions · {profile.name}")
        self._profile = profile.id
        self._uses.clear()
        for preview in wa.previews(settings, profile):
            self._uses.setdefault(preview.assignment.role, []).append(preview)
        for role, picker in self.pickers.items():
            previous = picker.currentData() if not changed else None
            with QSignalBlocker(picker):
                picker.clear()
                for preview in self._uses.get(role, []):
                    picker.addItem(preview.assignment.label, preview.assignment)
                index = next(
                    (
                        i
                        for i, p in enumerate(self._uses.get(role, []))
                        if p.assignment == previous
                    ),
                    0,
                )
                picker.setCurrentIndex(index)
                picker.setVisible(bool(picker.count()))
        self.configure.setVisible(profile.id != CONVERSATION)
        context = (
            "WhatsApp columns show assigned chats."
            if self._uses
            else "This agent has no WhatsApp assignments."
            if profile.id != CONVERSATION
            else "Conversation uses global settings."
        )
        self.hint.setText(context + " Select a result to see why it applies.")
        keys = list(options) if profile.id == CONVERSATION else list(profile.tools)
        self._titles = _BASE.copy()
        if not self._uses:
            for key in ("voice_notes", "incoming_calls", "call_search", "call_text"):
                self._titles.pop(key)
        tools = list(dict.fromkeys(["web_search", "read", "get_agenda", *keys]))
        for key in tools:
            option = options.get(key) or unavailable(key)
            self._titles.setdefault(key, option.title)
        self._columns = {
            "Chat": checks.desktop(settings, profile, tools, live=False),
            "Live": checks.desktop(settings, profile, tools, live=True),
        }
        if changed:
            self.table.setCurrentCell(-1, -1)
        self._populate()

    def _selected(self, role: str) -> wa.Preview:
        return self._uses[role][self.pickers[role].currentIndex() if role in self.pickers else 0]

    def _populate(self) -> None:
        for role in (wa.OWNER, wa.GUEST, wa.GROUP):
            if role in self._uses:
                self._columns[role] = self._selected(role).cells
        table = self.table
        colors = settings_colors()
        previous = table.currentRow(), table.currentColumn()
        with QSignalBlocker(table):
            table.clear()
            table.setRowCount(len(self._titles))
            table.setColumnCount(1 + len(self._columns))
            table.setHorizontalHeaderLabels(["Capability", *self._columns])
            header = table.horizontalHeader()
            header.setSectionResizeMode(0, QHeaderView.Stretch)
            for col in range(1, table.columnCount()):
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                table.setColumnWidth(
                    col, max(66, table.fontMetrics().horizontalAdvance("Allowed") + 16)
                )
            height = max(31, table.fontMetrics().height() + 12)
            table.verticalHeader().setDefaultSectionSize(height)
            self.fit_table()
            if caption := table.horizontalHeaderItem(0):
                caption.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            for row, (key, name) in enumerate(self._titles.items()):
                title = QTableWidgetItem(name)
                title.setToolTip(name.replace("<", "‹"))
                title.setFlags(Qt.ItemIsEnabled)
                table.setItem(row, 0, title)
                for col, (role, cells) in enumerate(self._columns.items(), 1):
                    check = cells.get(key) or self._unsupported(role)
                    item = QTableWidgetItem(check.state)
                    item.setTextAlignment(Qt.AlignCenter)
                    item.setToolTip(check.reason)
                    item.setData(
                        Qt.AccessibleTextRole, f"{name}, {role}, {check.state}. {check.reason}"
                    )
                    item.setForeground(QColor(colors[_COLORS[check.state]]))
                    table.setItem(row, col, item)
            row, col = previous
            if not (0 <= row < table.rowCount() and 1 <= col < table.columnCount()):
                row, col = 0, 1
            table.setCurrentCell(row, col)
        self._explain()

    def fit_table(self) -> None:
        # Leave the selected explanation and its shortcut in view on short displays.
        table = self.table
        height = table.verticalHeader().defaultSectionSize()
        header = table.horizontalHeader().sizeHint().height()
        rows = max(4, min(9, (self.window().height() - 400 - header) // height))
        table.setFixedHeight(header + height * min(table.rowCount(), rows) + 4)

    @staticmethod
    def _unsupported(role: str) -> checks.Permission:
        if role == wa.GROUP:
            reason = "WhatsApp groups have no tool or call access."
        elif role in (wa.GUEST, wa.OWNER):
            reason = "Desktop tools stay private. WhatsApp cannot use this tool."
        else:
            reason = "This feature is unavailable in this desktop mode."
        return checks.Permission("—", reason)

    def _explain(self) -> None:
        row, col = self.table.currentRow(), self.table.currentColumn()
        if col < 1 or row < 0:
            self.link.hide()
            return
        role = list(self._columns)[col - 1]
        key = list(self._titles)[row]
        name = self._titles[key]
        check = self._columns[role].get(key) or self._unsupported(role)
        self.title.setText(f"{name} · {role}")
        self.reason.setText(check.reason)
        title = _LINKS.get(check.target, "Integrations")
        if check.target == wa.CHAT:
            title = {
                wa.GUEST: "Guest permissions",
                wa.OWNER: "Owner chat",
                wa.GROUP: "Group settings",
            }[role]
        self.link.setText(title.replace("&", "&&") + " →")
        self.link.setVisible(bool(check.target))

    def _open(self) -> None:
        row, col = self.table.currentRow(), self.table.currentColumn()
        if col > 0 and row >= 0:
            role = list(self._columns)[col - 1]
            check = self._columns[role].get(list(self._titles)[row])
            if not check or not check.target:
                return
            target = check.target
            assignment = self._selected(role).assignment if target == wa.CHAT else None
            self.navigate.emit(target, check.focus or list(self._titles)[row], assignment)
