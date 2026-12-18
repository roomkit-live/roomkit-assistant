"""Render only the Basic components produced by the local Rust UI session."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme

_HEADINGS = ("# ", "## ", "### ")
_ICONS = {
    "calendarToday": "▦",
    "locationOn": "◎",
    "person": "👥",
    "payment": "▤",
    "home": "⌂",
    "star": "★",
    "check": "✓",
    "info": "ⓘ",
}


def _label(text: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setText(re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text))
    return label


def _caption(text: str) -> str:
    # A label chosen by a model must not create a keyboard shortcut.
    return text.replace("&", "&&")


def _answer(value: Any) -> str:
    if isinstance(value, bool):
        return "✓" if value else "✗"
    if isinstance(value, list):
        return ", ".join(value) or "—"
    return str(value) or "—"


class InteractiveView(QFrame):
    submitted = Signal(dict, str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("interactiveView")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self._values: dict[str, Any] = {}
        self._nodes: dict[str, dict] = {}
        self._surface = ""
        self._buttons: list[QPushButton] = []
        self._ready = self._answered = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        heading = QHBoxLayout()
        hint = _label(
            "Interactive view  ·  Buttons send replies to this chat. Never enter secrets."
        )
        hint.setObjectName("viewHint")
        heading.addWidget(hint, 1)
        self._toggle = QPushButton("Hide")
        self._toggle.clicked.connect(self._toggle_body)
        heading.addWidget(self._toggle)
        layout.addLayout(heading)
        self._body = QScrollArea()
        self._body.setWidgetResizable(True)
        self._body.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self._body)
        bind_theme(self, self._style)
        self.hide()

    def _style(self) -> None:
        c = colors()
        self.setStyleSheet(f"""
            #interactiveView {{ background: {c["BG_SECONDARY"]}; }}
            #interactiveView QLabel, #interactiveView #viewChoice {{
                color: {c["TEXT_PRIMARY"]};
            }}
            #interactiveView QLabel, #interactiveView QScrollArea,
            #interactiveView QScrollArea QWidget {{ background: transparent; }}
            #interactiveView QLabel#viewHint {{ color: {c["TEXT_SECONDARY"]}; font-size: 12px; }}
            #interactiveView QFrame#viewCard {{
                background: {c["BG_PRIMARY"]}; border-radius: 10px;
            }}
            #viewHeading {{ font-size: 17px; font-weight: 600; }}
            #viewTitle {{ font-weight: 600; }}
            #interactiveView #viewChoice {{
                background: {c["BG_PRIMARY"]}; border-radius: 9px; padding: 8px;
            }}
            #interactiveView #viewChoice:hover {{ border: 1px solid {c["ACCENT_BRAND"]}; }}
            #interactiveView #viewChoice:checked, #interactiveView #viewSubmit:enabled {{
                color: {c["BG_PRIMARY"]}; background: {c["ACCENT_BRAND"]}; border-radius: 9px;
            }}
        """)

    def _toggle_body(self) -> None:
        self._body.setVisible(self._body.isHidden())
        self._toggle.setText("Show" if self._body.isHidden() else "Hide")

    def _clear(self) -> None:
        self.hide()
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
            if "deleteSurface" in message:
                self._clear()
                return
            if "updateDataModel" in message:
                change = message["updateDataModel"]
                key = change["path"][1:]
                if change["value"] is None:
                    self._values.pop(key, None)
                else:
                    self._values[key] = change["value"]
                continue
            if "createSurface" in message:
                page = message["createSurface"]
                self._surface = page["surfaceId"]
                self._values = page["dataModel"].copy()
            else:
                page = message["updateComponents"]
            self._nodes = {item["id"]: item for item in page["components"]}
            self._buttons.clear()
            self._answered = False
            content = self._widget("root")
            self._body.setWidget(content)
            content.ensurePolished()
            height = max(content.sizeHint().height(), content.minimumSizeHint().height())
            self._body.setMaximumHeight(min(294, height + 16))
            self._body.verticalScrollBar().setValue(0)
            self._body.show()
            self._toggle.setText("Hide")
            self.show()

    def _widget(self, key: str) -> QWidget:
        node = self._nodes[key]
        kind = node["component"]
        if kind == "Text":
            text = node["text"]
            if text.startswith(_HEADINGS):
                title, _, body = text.split(" ", 1)[1].partition("\n")
                label = _label(title)
                label.setObjectName("viewHeading")
                if body.strip():
                    block = QWidget()
                    lines = QVBoxLayout(block)
                    lines.setContentsMargins(0, 0, 0, 0)
                    lines.addWidget(label)
                    lines.addWidget(_label(body.strip()))
                    return block
                return label
            if text.startswith("**") and text.endswith("**"):
                label = _label(text[2:-2])
                label.setObjectName("viewTitle")
                return label
            return _label(text)
        if kind == "Image":
            # Desktop chat does not provide an asset catalogue. Never fetch model URLs.
            return _label(node["description"])
        if kind == "Icon":
            icon = _label(_ICONS[node["name"]])
            icon.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            return icon
        if kind == "Divider":
            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            return line
        if kind == "Tabs":
            tabs = QTabWidget()
            for tab in node["tabs"]:
                tabs.addTab(self._widget(tab["child"]), _caption(tab["title"]))
            return tabs
        if kind == "Button":
            button = QPushButton(_caption(self._nodes[node["child"]]["text"]))
            button.setObjectName("viewSubmit")
            button.setEnabled(self._ready)
            button.clicked.connect(lambda: self._submit(node))
            self._buttons.append(button)
            return button
        if kind in ("CheckBox", "ChoicePicker", "TextField"):
            return self._input(node)
        group = QFrame()
        box = QHBoxLayout(group) if kind == "Row" else QVBoxLayout(group)
        box.setContentsMargins(6, 4, 6, 4)
        if kind == "Card":
            group.setObjectName("viewCard")
            box.addWidget(self._widget(node["child"]))
        elif (
            key == "root"
            and kind == "Column"
            and all(self._nodes[child]["component"] == "Text" for child in node["children"])
        ):
            # Some models send an outline. Keep the introduction above the
            # sections and frame each subsequent heading with its paragraphs.
            section = box
            for index, child in enumerate(node["children"]):
                if index and self._nodes[child]["text"].startswith(_HEADINGS):
                    card = QFrame()
                    card.setObjectName("viewCard")
                    box.addWidget(card)
                    section = QVBoxLayout(card)
                    section.setContentsMargins(10, 8, 10, 8)
                section.addWidget(self._widget(child))
        else:
            for child in node["children"]:
                box.addWidget(self._widget(child))
        return group

    def _input(self, node: dict) -> QWidget:
        key = node["value"]["@path"][1:]
        values = self._values
        label = node["label"]
        if node["component"] == "CheckBox":
            check = QCheckBox(_caption(label))
            check.setChecked(values[key])
            check.toggled.connect(lambda checked: values.update({key: checked}))
            return check
        group = QWidget()
        box = QVBoxLayout(group)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(_label(label))
        if node["component"] == "TextField":
            field = QLineEdit(values[key])
            field.setAccessibleName(label)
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
            pick = QPushButton(_caption(option["label"]))
            pick.setObjectName("viewChoice")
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
        self._body.hide()
        if content := self._body.widget():
            content.setEnabled(False)
        self._toggle.setText("Show")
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
        self._body.show()
        self._toggle.setText("Hide")
        for button in self._buttons:
            button.setEnabled(self._ready)
