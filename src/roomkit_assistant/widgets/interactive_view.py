"""Native A2UI panel, scoped to the current desktop conversation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QGridLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.interactive_layout import ViewLayout, label
from roomkit_assistant.widgets.interactive_panel import InteractivePanel
from roomkit_assistant.widgets.interactive_photo import ViewPhoto


def _button(title: str, role: str) -> KeyboardButton:
    # Plain text inside the control wraps and cannot create a keyboard shortcut.
    button = KeyboardButton()
    button.setObjectName(role)
    button.setAccessibleName(title)
    button.setCursor(Qt.PointingHandCursor)
    button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
    caption = label(title, "viewButtonText")
    caption.setAlignment(Qt.AlignCenter)
    caption.setAttribute(Qt.WA_TransparentForMouseEvents)
    inside = QVBoxLayout(button)
    inside.setContentsMargins(0, 0, 0, 0)
    inside.addWidget(caption)

    def selected(checked: bool) -> None:
        caption.setProperty("chosen", checked)
        caption.setStyleSheet(caption.styleSheet())

    button.toggled.connect(selected)
    return button


def _answer(value: Any) -> str:
    if isinstance(value, bool):
        return "✓" if value else "✗"
    if isinstance(value, list):
        return ", ".join(value) or "—"
    return str(value) or "—"


class _ViewCheckBox(QCheckBox):
    """Keep the native switch and let its caption share the available width."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setAccessibleName(title)
        self.setCursor(Qt.PointingHandCursor)
        indicator = self.sizeHint()
        self.setMinimumHeight(indicator.height())
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        line = QVBoxLayout(self)
        line.setContentsMargins(indicator.width() + 6, 2, 0, 2)
        caption = label(title)
        caption.setAttribute(Qt.WA_TransparentForMouseEvents)
        line.addWidget(caption)

    def hitButton(self, pos: QPoint) -> bool:  # noqa: N802
        return self.rect().contains(pos)


class InteractiveView(InteractivePanel):
    submitted = Signal(dict, str)

    def __init__(self) -> None:
        super().__init__()
        self._values: dict[str, Any] = {}
        self._nodes: dict[str, dict] = {}
        self._surface = ""
        self._buttons: list[QPushButton] = []
        self._ready = self._answered = False
        self._responding = self._waiting = False
        self._revision = 0
        self._voice_wait = QTimer(self)
        self._voice_wait.setSingleShot(True)
        self._voice_wait.setInterval(30_000)
        self._voice_wait.timeout.connect(self.finish_voice_turn)
        self._voice_pending = False
        self._voice_reply_started = False

    def _clear(self) -> None:
        self.finish_voice_turn()
        super()._clear()
        self._waiting = False
        self._answered = False
        self._surface = ""
        self._values.clear()
        self._buttons.clear()
        self._nodes.clear()

    def set_session(self, state: str, typed: bool) -> None:
        self._voice = not typed and state == EngineState.ACTIVE
        if state in (EngineState.STOPPING, EngineState.IDLE, EngineState.ERROR):
            self._clear()
        self._responding = typed and state in (EngineState.CONNECTING, EngineState.ACTIVE)
        if self._responding and self._surface:
            self._waiting = self.immersive
            # A submission already shows its own status. For ordinary chat turns
            # only mirror the chat's activity when the panel covers the thread.
            if self.immersive and self._progress.isHidden():
                self._show_progress("Thinking")
        elif typed and state == EngineState.READY:
            # A text-only answer must be readable even if the user was in a form.
            self._show_progress()
            if self._waiting and self.immersive:
                self._expand(False)
            self._waiting = False
        self._ready = state == (EngineState.READY if typed else EngineState.ACTIVE)
        for button in self._buttons:
            button.setEnabled(self._ready and not self._answered and not self._voice_pending)

    def voice_answer(self) -> None:
        # A spoken answer is a conversation turn. Do not submit the form,
        # consume a revision or send a second copy of the transcript.
        if self._voice and self._surface and not self._answered:
            self._voice_pending = True
            self._voice_reply_started = False
            self._voice_wait.start()
            self._show_progress("Preparing next step")
            for button in self._buttons:
                button.setEnabled(False)

    def voice_speaking(self, speaking: bool) -> None:
        if not self._voice_pending:
            return
        if speaking:
            self._voice_reply_started = True
        elif self._voice_reply_started:
            # An earlier utterance can end after the user has spoken over it.
            self.finish_voice_turn()

    def finish_voice_turn(self) -> None:
        if not self._voice_pending:
            return
        self._voice_wait.stop()
        self._voice_pending = False
        self._show_progress()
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
            self.finish_voice_turn()
            self._nodes = {item["id"]: item for item in page["components"]}
            self._revision = result["revision"]
            self._buttons.clear()
            self._answered = False
            title, content = ViewLayout(self._nodes, self._control, voice=self._voice).page()
            self._waiting = False
            kinds = [n["component"] for n in self._nodes.values()]
            fields = sum(k in ("TextField", "CheckBox", "ChoicePicker") for k in kinds)
            rich = (
                fields > 1
                or "Tabs" in kinds
                or "Image" in kinds
                or content.findChild(ViewPhoto) is not None
                or "Divider" in kinds
                or kinds.count("Card") > 1
            )
            self._present_page(title, content, rich=rich, actions=bool(self._buttons))
            self._show_progress("Finishing reply" if self._responding else "")

    def _control(self, node: dict) -> QWidget:
        if node["component"] == "Button":
            button = _button(self._nodes[node["child"]]["text"], "viewSubmit")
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
            check = _ViewCheckBox(title)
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
            pick = _button(option["label"], "viewChoice")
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
        if (
            self._voice_pending
            or self._answered
            or not self._ready
            or self._nodes.get(node["id"]) is not node
        ):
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
        self._has_actions = False
        self._show_progress("Preparing next step")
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

    def finish_action(self, message: dict) -> None:
        """Reveal the chat if the turn ended without replacing this exact page."""
        action = message["action"]
        if (
            self._answered
            and action["surfaceId"] == self._surface
            and action["context"]["revision"] == self._revision
        ):
            self._show_progress()
            self._expand(False)

    def retry(self) -> None:
        """Keep unsent answers editable if the composer is unavailable."""
        self._answered = False
        self._has_actions = bool(self._buttons)
        self._show_progress()
        if content := self._body.widget():
            content.setEnabled(True)
        self._expand(True)
        for button in self._buttons:
            button.setEnabled(self._ready)
