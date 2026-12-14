"""A large result with room for context."""

from roomkit_assistant.cards.answer.model import Answer
from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel


class AnswerButton(Panel):
    data: Answer
    header_icon = "sparkles"
    color = "#d2cbff"
    tint = "#524c80"
    lifetime = 120

    def summary(self) -> str:
        return " ".join((self.data.value, self.data.detail))

    def draw(self, c: Canvas) -> None:
        c.paragraph(self.data.value, 0.26, 0.635 if self.data.detail else 0.82, 2.4, center=True)
        if self.data.detail:
            c.paragraph(self.data.detail, 0.655, 0.87, 1, MUTED, center=True)
