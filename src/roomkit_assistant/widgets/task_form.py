"""One written task for a new or existing conversation, launched from Activity."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.settings import load_setting
from roomkit_assistant.task_model import model_label
from roomkit_assistant.widgets.buttons import KeyboardButton


class TaskForm(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("taskForm")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 12, 8, 0)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Save the answer in"))
        self.room = QComboBox()
        self.room.setAccessibleName("Destination conversation")
        self.room.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(self.room)
        layout.addWidget(QLabel("What should the assistant do?"))
        self.instruction = QPlainTextEdit()
        self.instruction.setAccessibleName("Task instructions")
        self.instruction.setMaximumHeight(150)
        self.instruction.setMinimumHeight(74)
        layout.addWidget(self.instruction)
        self.files = QCheckBox("Read files in allowed folders for this task")
        layout.addWidget(self.files)
        self.hint = QLabel()
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setToolTip("Settings → Conversation → Tasks")
        self.hint.setWordWrap(True)
        self.hint.setObjectName("taskHint")
        layout.addWidget(self.hint)
        self.error = QLabel()
        self.error.setTextFormat(Qt.PlainText)
        self.error.setWordWrap(True)
        self.error.setObjectName("taskError")
        layout.addWidget(self.error)
        layout.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.cancel = KeyboardButton("Cancel")
        self.cancel.setObjectName("cancelAction")
        self.run = KeyboardButton("Run task")
        self.run.setObjectName("primaryAction")
        for button in (self.cancel, self.run):
            button.setCursor(Qt.PointingHandCursor)
            actions.addWidget(button, 1)
        layout.addLayout(actions)
        self.room.currentIndexChanged.connect(self._destination_changed)
        self.instruction.textChanged.connect(self._ready)

    def prepare(self, rooms: dict[str, str], selected: str) -> None:
        self._model = model_label()
        self.room.clear()
        self.room.addItem("New conversation", None)
        for key, title in rooms.items():
            self.room.addItem(title, key)
            self.room.setItemData(self.room.count() - 1, title, Qt.ToolTipRole)
        self.room.setCurrentIndex(max(0, self.room.findData(selected)))
        self.instruction.clear()
        self.files.setChecked(False)
        self.error.clear()
        self.room.setEnabled(bool(load_setting("conversation_memory")))
        if not self.room.isEnabled():
            self.error.setText("Enable Remember conversations in Settings to run tasks.")
        self._destination_changed()

    def _destination_changed(self) -> None:
        new = self.room.currentData() is None
        self.instruction.setPlaceholderText(
            "Draft a checklist for planning a trip."
            if new
            else "Summarize our decisions and list the open questions."
        )
        context = "your instructions" if new else "your instructions and recent messages"
        self.hint.setText(
            f"Task model · {self._model}\n"
            f"The model receives {context}, plus any file content the task reads. "
            "You can close the window. Quitting stops the task."
        )
        self._ready()

    def _ready(self) -> None:
        self.run.setEnabled(
            self.room.isEnabled()
            and self.room.currentIndex() >= 0
            and bool(self.instruction.toPlainText().strip())
        )
