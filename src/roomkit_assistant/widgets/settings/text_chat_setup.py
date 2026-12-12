"""Separate model choices for typed messages and written tasks."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QFrame, QWidget

from roomkit_assistant.widgets.settings.controls import label
from roomkit_assistant.widgets.settings.llm_fields import LLMFields

_TEXT_CHAT_HINT = (
    "Typed messages run on this model, with the same instructions, tools and memory "
    "as the voice. Same as Voice Channel takes Think · LLM's model, in Realtime mode "
    "too. A model of its own has the same fields as Think · LLM; its reasoning left "
    "at Model default, it reasons as that model does. Sending images needs a model "
    "that sees them."
)

_TEXT_THINKING_HINT = (
    "Off, a reasoning model (Qwen3, DeepSeek-R1) answers at once. On, it thinks "
    "before each reply, which takes longer."
)


class _WrittenModelSetup(QFrame):
    role: str
    same_label: str
    title: str
    description: str

    def __init__(self, settings: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsCard")
        self.form = form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        form.setContentsMargins(20, 20, 20, 20)
        self.llm = LLMFields(
            settings,
            self.role,
            parent=self,
            same_label=self.same_label,
            thinking_hints=dict.fromkeys(("local", "llamacpp"), _TEXT_THINKING_HINT),
        )
        self.llm.add_rows(form, self.title)
        form.addRow("", label(self.description, "settingsHint"))
        self.llm.update_visibility()

    def get_settings(self) -> dict:
        return self.llm.get_settings()


class TextChatSetup(_WrittenModelSetup):
    role = "text"
    same_label = "Same as Voice Channel (Think · LLM)"
    title = "Typed messages run on"
    description = _TEXT_CHAT_HINT


class TaskSetup(_WrittenModelSetup):
    role = "task"
    same_label = "Same as Text chat"
    title = "Manual tasks and automations run on"
    description = (
        "This applies to New task and written automation work. Start Live uses your voice model. "
        "Changes apply the next time a task starts, including existing automations. "
        "Work in the background controls tasks delegated during a voice conversation."
    )

    def __init__(self, settings: dict, parent: QWidget | None = None) -> None:
        super().__init__(settings, parent)
        self.inherited = label("", "settingsHint")
        self.inherited.setTextFormat(Qt.PlainText)
        self.form.insertRow(1, "", self.inherited)
        self.inherited.setVisible(not self.llm.current())
        self.llm.provider.currentIndexChanged.connect(
            lambda: self.inherited.setVisible(not self.llm.current())
        )
