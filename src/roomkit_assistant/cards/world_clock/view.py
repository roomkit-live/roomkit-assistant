"""Keep the destination's date, time and daylight saving offset current."""

from PySide6.QtCore import Qt

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.world_clock.model import WorldClock


class ClockButton(Panel):
    header_icon = "clock"
    color = "#a9e3ff"
    data: WorldClock

    def heading(self) -> str:
        return self.data.location

    def summary(self) -> str:
        return self.data.now().toString("dddd d MMMM HH:mm t")

    def tick(self) -> None:
        if self.summary() not in self.accessibleName():
            self.describe()
            self.update()

    def draw(self, c: Canvas) -> None:
        now = self.data.now()
        c.text(now.toString("HH:mm"), 0.06, 0.49, 0.88, 3.45, bold=True, align=Qt.AlignHCenter)
        c.text(
            now.toString("ddd d MMM  ·  t"), 0.06, 0.793, 0.88, 1.12, MUTED, align=Qt.AlignHCenter
        )
