"""The visible recipe is also the current position for voice navigation."""

from math import ceil

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.recipe.model import ManagedRecipe, Recipe

_PER_PAGE = 3


class RecipeButton(Panel):
    header_icon = "recipe"
    color = "#ffdcac"
    tint = "#69516b"
    lifetime = 1800
    data: Recipe

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.switch = QPushButton(self)
        self.switch.setCursor(Qt.PointingHandCursor)
        self.switch.clicked.connect(self._switch_view)

    def display(self, data: Recipe) -> None:
        self.data = data
        self.page = 0
        if isinstance(data, ManagedRecipe) and not data.showing_ingredients:
            self.page = data.step - 1
        self.present(self.current)

    def _switch_view(self) -> None:
        data = self.data
        if self.current and isinstance(data, ManagedRecipe) and data.ingredients:
            self.display(
                data.model_copy(update={"showing_ingredients": not data.showing_ingredients})
            )
            self.interacted.emit()

    def turn(self, delta: int) -> None:
        if not isinstance(self.data, ManagedRecipe):
            super().turn(delta)
            return
        if not self.current or not 0 <= self.page + delta < self.pages():
            return
        self.page += delta
        if not self.data.showing_ingredients:
            self.data = self.data.model_copy(update={"step": self.page + 1})
        self.interacted.emit()
        self.present(True)

    def present(self, current: bool) -> None:
        super().present(current)
        data = self.data
        managed = isinstance(data, ManagedRecipe)
        self.back.setEnabled(not managed or self.page > 0)
        self.forward.setEnabled(not managed or self.page + 1 < self.pages())
        self.switch.hide()
        if current and isinstance(data, ManagedRecipe) and data.ingredients:
            self.switch.setText(
                f"Step {data.step}"
                if data.showing_ingredients
                else f"Ingredients · {len(data.ingredients)}"
            )
            self.switch.show()

    def _layout(self) -> None:
        super()._layout()
        w, h = self.width(), self.height()
        height = max(25, round(h * 0.18))
        self.switch.setGeometry(round(w * 0.55), round(h * 0.78), round(w * 0.39), height)
        self.switch.setStyleSheet(
            f"QPushButton {{ color: {self.color}; font-size: {max(10, int(height * 0.44))}px;"
            f"font-weight: 600; border-radius: {height // 2}px; background: #1cffffff;"
            "border: 1px solid #32ffffff; padding: 0; }"
            "QPushButton:hover { background: #38ffffff; }"
            "QPushButton:focus { border-color: #a4e5ff; }"
        )

    def pages(self) -> int:
        if isinstance(self.data, ManagedRecipe) and self.data.showing_ingredients:
            return ceil(len(self.data.ingredients) / _PER_PAGE)
        return len(self.data.steps)

    def _ingredients(self) -> list[str]:
        start = self.page * _PER_PAGE
        if isinstance(self.data, ManagedRecipe) and self.data.showing_ingredients:
            return self.data.ingredients[start : start + _PER_PAGE]
        return []

    def summary(self) -> str:
        return ", ".join(self._ingredients()) or self.data.steps[self.page]

    def draw(self, c: Canvas) -> None:
        c.rule(0.25)
        ingredients = self._ingredients()
        if ingredients:
            for index, line in enumerate(ingredients):
                y = 0.27 + index * 0.165
                c.paragraph("•  " + line, y, y + 0.16, 1.06)
        else:
            c.paragraph(self.summary(), 0.27, 0.76, 1.34)

        step = self.data.step if isinstance(self.data, ManagedRecipe) else self.page + 1
        count = len(self.data.steps)
        caption = f"Step {step} of {count}"
        if isinstance(self.data, ManagedRecipe) and self.data.servings:
            caption += f"  ·  Serves {self.data.servings}"
        c.text(caption, 0.06, 0.826, 0.48, 0.81, MUTED, bold=True)
        width = c.w * (0.45 if self.switch.isVisibleTo(self) else 0.88) / count
        for i in range(count):
            c.p.fillRect(
                QRectF(0.06 * c.w + i * width, 0.91 * c.h, width * 0.94, max(3, c.h * 0.018)),
                QColor(self.color if i < step else "#36ffffff"),
            )
