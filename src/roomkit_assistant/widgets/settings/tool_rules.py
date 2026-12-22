"""Conversation and background access for callable tools of a desktop profile."""

from __future__ import annotations

import asyncio
from functools import partial

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from shiboken6 import isValid

from roomkit_assistant import operation_catalog
from roomkit_assistant.agent_profiles import DENIED, ToolPermissions, ToolRule
from roomkit_assistant.widgets.settings.controls import SettingsChoice, label, navigation_link
from roomkit_assistant.widgets.settings.search import normalized
from roomkit_assistant.widgets.tool_activity import ElidedLabel

_WIDTH = 90


def headings(*, switch: bool) -> QWidget:
    bar = QWidget()
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(10, 4, 64 if switch else 8, 0)
    layout.setSpacing(6)
    layout.addStretch()
    for title in ("Conversation", "Autonomy"):
        caption = label(title, "settingsHint", wrap=False)
        caption.setFixedWidth(_WIDTH)
        caption.setAlignment(Qt.AlignCenter)
        layout.addWidget(caption)
    return bar


class RuleFields(QWidget):
    edited = Signal(object)

    def __init__(self, title: str, *, session_only: bool = False) -> None:
        super().__init__()
        self.session_only = session_only
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.conversation = SettingsChoice(f"{title} · Conversation")
        self.autonomous = SettingsChoice(f"{title} · Autonomy")
        for combo, mode in ((self.conversation, "Conversation"), (self.autonomous, "Autonomy")):
            combo.setObjectName("agentToolRule")
            combo.setFixedWidth(_WIDTH)
            combo.setFocusPolicy(Qt.StrongFocus)
            combo.setToolTip(f"{mode} · {title}")
            for value in ("deny", "ask", "allow"):
                combo.addItem(value.title(), value)
            layout.addWidget(combo)
            combo.currentIndexChanged.connect(self._edit)

        if session_only:
            self.autonomous.setToolTip("This tool is unavailable to background agents.")

    def display(self, rule: ToolRule) -> None:
        with QSignalBlocker(self.conversation), QSignalBlocker(self.autonomous):
            self.conversation.setCurrentIndex(self.conversation.findData(rule.conversation))
            self.autonomous.setCurrentIndex(self.autonomous.findData(rule.autonomous))
            for index in range(3):
                self.autonomous.model().item(index).setEnabled(
                    index <= self.conversation.currentIndex()
                )
            self.autonomous.setEnabled(not self.session_only and rule.conversation != "deny")

    def _edit(self) -> None:
        chat = self.conversation.currentIndex()
        auto = min(chat, self.autonomous.currentIndex())
        self.edited.emit(
            ToolRule(
                conversation=self.conversation.itemData(chat),
                autonomous=self.autonomous.itemData(auto),
            )
        )


class Operations(QWidget):
    """Load the cached list on demand. Only Refresh initiates a connection."""

    edited = Signal(str, object)
    preset = Signal(object, dict)
    refreshed = Signal()

    def __init__(self, key: str, title: str, config: dict) -> None:
        super().__init__()
        self.key = key
        self._config = config
        self._title = title
        self.catalog = operation_catalog.for_integration(key, config)
        self._task: asyncio.Task | None = None
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(12, 4, 0, 8)
        self._body.setSpacing(4)
        actions = QHBoxLayout()
        self.presets = SettingsChoice(f"{title} · Set all tool permissions")
        self.presets.setFixedWidth(146)
        self.presets.addItems(["Custom", "Deny all", "Ask in chat", "Read only", "Allow in chat"])
        self.presets.setToolTip(
            "Presets reset autonomy to Deny. Read only uses operations marked read-only "
            "by this service. Review them before saving."
        )
        self.presets.activated.connect(self._apply)
        actions.addWidget(self.presets)
        actions.addStretch()
        self.refresh = navigation_link("Refresh tools")
        self.refresh.setVisible(key.startswith("mcp:"))
        self.refresh.clicked.connect(self._start)
        actions.addWidget(self.refresh)
        self._body.addLayout(actions)
        self.status = label("", "settingsHint")
        self._body.addWidget(self.status)
        self.columns = headings(switch=False)
        self._body.addWidget(self.columns)
        self.fields: dict[str, RuleFields] = {}
        self._rows: dict[str, QWidget] = {}
        self._error = False

    def matches(self, words: list[str]) -> bool:
        return bool(words and any(self._match(words, name) for name in self.catalog or {}))

    def _match(self, words: list[str], name: str) -> bool:
        text = normalized(f"{self._title} {name}")
        return all(word in text for word in words)

    def _row(self, name: str) -> None:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 2, 8, 2)
        layout.setSpacing(4)
        caption = ElidedLabel(name, row)
        caption.setObjectName("settingsRowTitle")
        layout.addWidget(caption, 1)
        fields = RuleFields(f"{self._title} · {name}")
        fields.edited.connect(partial(self.edited.emit, name))
        layout.addWidget(fields)
        self.fields[name] = fields
        self._rows[name] = row
        self._body.addWidget(row)

    def display(self, permissions: ToolPermissions, enabled: bool, words: list[str]) -> None:
        entries = self.catalog or {}
        default = permissions.rule(self.key)
        overrides = permissions.operations.get(self.key, {})
        for name in entries:
            if name not in self.fields:
                self._row(name)
        for name, row in self._rows.items():
            visible = name in entries and self._match(words, name)
            row.setVisible(visible)
            if visible:
                self.fields[name].display(permissions.rule(self.key, name))
                self.fields[name].setEnabled(enabled)
        self.columns.setVisible(bool(entries))
        self.presets.setEnabled(enabled and not words)
        self.presets.model().item(3).setEnabled(any(entries.values()))
        index = 0
        if not overrides:
            if default == ToolRule():
                index = 4
            elif default == DENIED:
                index = 1
            elif default.conversation == "ask":
                index = 2
        elif default == DENIED and overrides == {
            k: ToolRule() for k, read in entries.items() if read
        }:
            index = 3
        self.presets.setCurrentIndex(index)
        if self._task:
            text = "Connecting…"
        elif self._error:
            text = "Refresh failed. The previous list is unchanged."
        elif self.catalog is None:
            text = (
                "Refresh to discover tools."
                if self.key.startswith("mcp:")
                else "Account tools unavailable. Check Integrations → Accounts."
            )
        elif not entries:
            text = "No tools reported by this service."
        elif not enabled:
            text = "Select this integration to edit permissions."
        else:
            text = f"New tools · {default.conversation.title()} in chat · Deny in autonomy"
        self.status.setText(text)

    def _apply(self, index: int) -> None:
        if index == 0:
            return
        default = {2: ToolRule(conversation="ask"), 4: ToolRule()}.get(index, DENIED)
        allowed = {
            k: ToolRule() for k, read in (self.catalog or {}).items() if read and index == 3
        }
        self.preset.emit(default, allowed)

    def _start(self) -> None:
        if self._task:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.status.setText("Connection unavailable. Try again later.")
            return
        self.refresh.setEnabled(False)
        self.status.setText("Connecting…")
        self._task = loop.create_task(self._discover())
        self.destroyed.connect(self._task.cancel)

    def cancel_pending(self) -> None:
        if self._task:
            self._task.cancel()

    async def _discover(self) -> None:
        try:
            ok = await operation_catalog.refresh(self._config)
        except asyncio.CancelledError:
            if isValid(self):
                self._task = None
                self.refresh.setEnabled(True)
            raise
        except Exception:
            ok = False
        if isValid(self):
            self._task = None
            self.refresh.setEnabled(True)
            self._error = not ok
            if ok:
                self.catalog = operation_catalog.read(self.key)
            self.refreshed.emit()
