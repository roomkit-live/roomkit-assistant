"""Current conditions above an hourly or daily strip. A follow-up refreshes both."""

from PySide6.QtCore import Qt

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.weather.model import Forecast, Weather
from roomkit_assistant.cards.weather.sky import sky


def _degrees(value: float) -> str:
    return f"{round(value)}°"


class WeatherButton(Panel):
    header_icon = "sun"
    tint = "#305f8d"
    color = "#b5e6ff"
    data: Weather

    def heading(self) -> str:
        return self.data.location

    def pages(self) -> int:
        return max(1, (len(self.data.hourly) + 4) // 5 + (len(self.data.daily) + 4) // 5)

    def forecast(self) -> list[Forecast]:
        hourly = (len(self.data.hourly) + 4) // 5
        if self.page < hourly:
            start = self.page * 5
            return self.data.hourly[start : start + 5]
        start = (self.page - hourly) * 5
        return self.data.daily[start : start + 5]

    def summary(self) -> str:
        d = self.data
        parts = [d.period, _degrees(d.temperature) + d.unit, d.condition]
        if d.feels_like is not None:
            parts.append(d.apparent())
        for item in self.forecast():
            low = f", low {_degrees(item.low)}" if item.low is not None else ""
            parts.append(f"{item.label} {_degrees(item.temperature)}{low}")
        return ". ".join((*parts, d.source))

    def draw(self, c: Canvas) -> None:
        d = self.data
        strip = self.forecast()
        y = 0.416 if strip else 0.54
        x = 0.057
        if d.icon:
            sky(c.p, d.icon, 0.123 * c.w, y * c.h, c.unit * 3.1)
            x = 0.203
        temp = _degrees(d.temperature) + d.unit
        c.text(temp, x, y, 0.535 - x, min(2.54, 12 / len(temp)), bold=True)
        period = f"{d.period} · {d.source}" if strip and d.source else d.period
        c.text(period, 0.54, y - 0.1, 0.41, 0.84, self.color)
        c.text(d.condition, 0.54, y + 0.003, 0.41, 1.07, bold=True)
        if d.feels_like is not None:
            c.text(d.apparent(), 0.54, y + 0.106, 0.41, 0.86, MUTED)
        if not strip:
            c.text(d.source, 0.06, 0.843, 0.88, 0.86, MUTED)
            return
        c.rule(0.615)
        slot = 0.9 / len(strip)
        for i, item in enumerate(strip):
            left = 0.05 + i * slot
            c.text(item.label, left, 0.69, slot, 0.84, MUTED, align=Qt.AlignHCenter)
            if item.icon:
                sky(c.p, item.icon, (left + slot / 2) * c.w, c.h * 0.794, c.unit * 1.27)
            degrees = _degrees(item.temperature)
            if item.low is not None:
                degrees += " " + _degrees(item.low)
            c.text(
                degrees,
                left,
                0.896 if item.icon else 0.847,
                slot,
                0.8 if item.low is not None else 0.96,
                bold=True,
                align=Qt.AlignHCenter,
            )
