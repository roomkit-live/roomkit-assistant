"""Native A2UI panel, scoped to the current desktop conversation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.interactive_layout import ViewLayout, icon, label
from roomkit_assistant.widgets.interactive_style import view_style


def _caption(text: str) -> str:
    # A label chosen by a model must not create a keyboard shortcut.
    return text.replace("&", "&&")


def _answer(value: Any) -> str:
    if isinstance(value, bool):
        return "✓" if value else "✗"
    if isinstance(value, list):
        return ", ".join(value) or "—"
    return str(value) or "—"


def _action(name: str) -> KeyboardButton:
    button = KeyboardButton()
    button.setObjectName(name)
    button.setFixedSize(28, 28)
    button.setIconSize(QSize(18, 18))
    button.setCursor(Qt.PointingHandCursor)
    return button


class InteractiveView(QFrame):
    submitted = Signal(dict, str)
    dismissed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("interactiveView")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self._values: dict[str, Any] = {}
        self._nodes: dict[str, dict] = {}
        self._surface = ""
        self._buttons: list[QPushButton] = []
        self._ready = self._answered = False
        self._body = QScrollArea()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 6, 12, 0)
        panel = QFrame()
        panel.setObjectName("viewSurface")
        outer.addWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(13, 9, 11, 9)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.setSpacing(6)
        heading.addWidget(icon("layers"))
        self._title = label("", "viewHeader")
        heading.addWidget(self._title, 1)
        self._toggle = _action("viewToggle")
        self._toggle.clicked.connect(lambda: self._expand(self._body.isHidden()))
        heading.addWidget(self._toggle)
        self._close = _action("viewClose")
        self._close.setAccessibleName("Close interactive view")
        self._close.setToolTip("Close and discard unsent answers")
        self._close.clicked.connect(self._dismiss)
        heading.addWidget(self._close)
        layout.addLayout(heading)
        self._body.setWidgetResizable(True)
        self._body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self._body)
        self._hint = label("Replies go to this chat. Never enter secrets.", "viewHint")
        layout.addWidget(self._hint)
        bind_theme(self, self._style)
        self.hide()

    def _style(self) -> None:
        c = colors()
        self.setStyleSheet(view_style(c))
        self._close.setIcon(svg_icon("x-mark", c["TEXT_PRIMARY"], 18))
        self._style_toggle()

    def _style_toggle(self) -> None:
        collapsed = self._body.isHidden()
        action = "Expand view" if collapsed else "Collapse view"
        self._toggle.setAccessibleName(action)
        self._toggle.setToolTip(action)
        name = "chevron-right" if collapsed else "chevron-down"
        self._toggle.setIcon(svg_icon(name, colors()["TEXT_PRIMARY"], 18))

    def _expand(self, expanded: bool) -> None:
        self._body.setVisible(expanded)
        self._hint.setVisible(expanded and bool(self._buttons) and not self._answered)
        self._style_toggle()

    def _dismiss(self) -> None:
        self._clear()
        self.dismissed.emit()

    def _clear(self) -> None:
        self.hide()
        self._title.clear()
        self._surface = ""
        self._values.clear()
        self._buttons.clear()
        self._nodes.clear()
        if page := self._body.takeWidget():
            page.deleteLater()

    def set_session(self, state: str, typed: bool) -> None:
        if state in (EngineState.STOPPING, EngineState.IDLE, EngineState.ERROR):
            self._clear()
        self._ready = state == (EngineState.READY if typed else EngineState.ACTIVE)
        for button in self._buttons:
            button.setEnabled(self._ready and not self._answered)

    def present(self, result: dict) -> None:
        for message in result["messages"]:
            if "createSurface" in message:
                page = message["createSurface"]
                self._surface = page["surfaceId"]
                self._values = page["dataModel"].copy()
            elif not self._surface:
                # A local dismissal can land while Rust finishes an update.
                continue
            elif "deleteSurface" in message:
                self._clear()
                return
            elif "updateDataModel" in message:
                change = message["updateDataModel"]
                key = change["path"][1:]
                if change["value"] is None:
                    self._values.pop(key, None)
                else:
                    self._values[key] = change["value"]
                continue
            else:
                page = message["updateComponents"]
            self._nodes = {item["id"]: item for item in page["components"]}
            self._buttons.clear()
            self._answered = False
            title, content = ViewLayout(self._nodes, self._control).page()
            self._title.setText(title)
            self._body.setWidget(content)
            for tab in content.findChildren(QPushButton, "viewTab"):
                tab.clicked.connect(self._fit)
            content.ensurePolished()
            self._fit()
            self._body.verticalScrollBar().setValue(0)
            self._expand(True)
            self.show()
            QTimer.singleShot(0, self, self._fit)

    def _fit(self) -> None:
        if content := self._body.widget():
            width = self._body.viewport().width()
            if width < 240:
                width = 354
            height = max(content.heightForWidth(width), content.minimumSizeHint().height())
            self._body.setFixedHeight(min(322, height + 4))

    def _control(self, node: dict) -> QWidget:
        if node["component"] == "Button":
            button = KeyboardButton(_caption(self._nodes[node["child"]]["text"]))
            button.setObjectName("viewSubmit")
            button.setCursor(Qt.PointingHandCursor)
            button.setEnabled(self._ready)
            button.clicked.connect(lambda: self._submit(node))
            self._buttons.append(button)
            return button
        return self._input(node)

    def _input(self, node: dict) -> QWidget:
        key = node["value"]["@path"][1:]
        values = self._values
        title = node["label"]
        if node["component"] == "CheckBox":
            check = QCheckBox(_caption(title))
            check.setChecked(values[key])
            check.toggled.connect(lambda checked: values.update({key: checked}))
            return check
        group = QWidget()
        box = QVBoxLayout(group)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(label(title, "viewTitle"))
        if node["component"] == "TextField":
            field = QLineEdit(values[key])
            field.setAccessibleName(title)
            field.setMaxLength(2048)
            field.textChanged.connect(lambda text: values.update({key: text}))
            field.setProperty("fieldId", key)
            box.addWidget(field)
            return group

        choices = QButtonGroup(group)
        choices.setExclusive(node["variant"] == "mutuallyExclusive")
        grid = QGridLayout()
        box.addLayout(grid)
        widths = [self.fontMetrics().horizontalAdvance(o["label"]) for o in node["options"]]
        columns = 2 if len(widths) > 1 and max(widths) <= 120 else 1
        for index, option in enumerate(node["options"]):
            pick = KeyboardButton(_caption(option["label"]))
            pick.setObjectName("viewChoice")
            pick.setCursor(Qt.PointingHandCursor)
            pick.setCheckable(True)
            pick.setChecked(option["value"] in values[key])
            pick.setProperty("value", option["value"])
            choices.addButton(pick)
            grid.addWidget(pick, index // columns, index % columns)

        def selected() -> None:
            values[key] = [b.property("value") for b in choices.buttons() if b.isChecked()]

        choices.buttonToggled.connect(selected)
        return group

    def _submit(self, node: dict) -> None:
        if self._answered or not self._ready or self._nodes.get(node["id"]) is not node:
            return
        event = node["action"]["event"]
        context = {
            key: self._values[value["@path"][1:]] if isinstance(value, dict) else value
            for key, value in event["context"].items()
        }
        for field in self._body.findChildren(QLineEdit):
            value = context.get(field.property("fieldId"))
            if isinstance(value, str) and len(value.encode("utf-8")) > 2048:
                field.setFocus()
                field.selectAll()
                QToolTip.showText(
                    field.mapToGlobal(field.rect().bottomLeft()),
                    "Shorten this answer to 2048 UTF-8 bytes or fewer.",
                    field,
                )
                return
        # Only the values bound to this button belong in the transcript.
        summary = [self._nodes[node["child"]]["text"]]
        for key, value in context.items():
            if key != "revision":
                summary.append(f"{self._nodes[key]['label']} · {_answer(value)}")
        self._answered = True
        self._expand(False)
        if content := self._body.widget():
            content.setEnabled(False)
        for button in self._buttons:
            button.setEnabled(False)
        self.submitted.emit(
            {
                "version": "1.0",
                "action": {
                    "surfaceId": self._surface,
                    "sourceComponentId": node["id"],
                    "name": event["name"],
                    "timestamp": datetime.now(UTC).isoformat(),
                    "context": context,
                },
            },
            "\n".join(summary),
        )

    def retry(self) -> None:
        """Keep unsent answers editable if the composer is unavailable."""
        self._answered = False
        if content := self._body.widget():
            content.setEnabled(True)
        self._expand(True)
        for button in self._buttons:
            button.setEnabled(self._ready)
