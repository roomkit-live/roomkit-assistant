"""Layout of the native A2UI Basic components in the assistant's 420 px chat."""

from __future__ import annotations

import re
from collections.abc import Callable

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.icons import svg_icon
from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.view_assets import caption_asset
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.interactive_links import linked_text, may_have_link
from roomkit_assistant.widgets.interactive_photo import ViewPhoto

_HEADINGS = ("# ", "## ", "### ")
_ICONS = {
    "calendarToday": "calendar",
    "locationOn": "map-pin",
    "person": "user-group",
    "payment": "credit-card",
    "home": "house",
    "star": "star",
    "check": "check",
    "info": "information-circle",
}


class _ViewLabel(QLabel):
    """Let a long word break only when normal word wrapping cannot fit it."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        # Three metric captions share the viewport with their icons and gutters.
        hint.setWidth(min(hint.width(), 80))
        return hint

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        if width >= super().minimumSizeHint().width():
            return super().heightForWidth(width)
        margins = self.contentsMargins()
        available = max(1, width - margins.left() - margins.right())
        bounds = self.fontMetrics().boundingRect(
            QRect(0, 0, available, 0), Qt.TextWrapAnywhere, self.text()
        )
        return bounds.height() + margins.top() + margins.bottom()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self.width() >= super().minimumSizeHint().width():
            super().paintEvent(event)
            return
        with QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            painter.drawText(
                self.contentsRect(), int(self.alignment()) | Qt.TextWrapAnywhere, self.text()
            )


def label(text: str, role: str = "viewText") -> QLabel:
    item = _ViewLabel()
    item.setObjectName(role)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    item.setText(plain(text))
    return item


def plain(text: str) -> str:
    return re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)


def icon(name: str, size: int = 18) -> QLabel:
    item = QLabel()
    item.setFixedSize(size, size)
    item.setAlignment(Qt.AlignCenter)

    def refresh() -> None:
        item.setPixmap(svg_icon(name, colors()["ACCENT_BRAND"], size).pixmap(size, size))

    bind_theme(item, refresh)
    return item


def _prose(text: str, role: str = "viewText") -> QWidget:
    # Only display text can navigate. Captions on controls belong to their action.
    return linked_text(text, role) or label(text, role)


def _text(text: str) -> QWidget:
    if text.startswith(_HEADINGS):
        title, _, body = text.split(" ", 1)[1].partition("\n")
        heading = _prose(title, "viewHeading")
        if body.strip():
            block = QWidget()
            lines = QVBoxLayout(block)
            lines.setContentsMargins(0, 0, 0, 0)
            lines.addWidget(heading)
            lines.addWidget(_prose(body.strip()))
            return block
        return heading
    if text.startswith("**") and text.endswith("**"):
        return _prose(text[2:-2], "viewTitle")
    return _prose(text)


def _tabs(tabs: list[dict], render: Callable[[str], QWidget]) -> QWidget:
    """Use all of the available width and wrap long titles instead of eliding them."""
    group = QWidget()
    column = QVBoxLayout(group)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(9)
    grid = QGridLayout()
    grid.setSpacing(5)
    column.addLayout(grid)
    buttons = QButtonGroup(group)
    longest = max(group.fontMetrics().horizontalAdvance(tab["title"]) for tab in tabs)
    count = len(tabs)
    columns = min(count, 4) if min(count, 4) * (longest + 24) <= 350 else min(count, 2)
    for index, tab in enumerate(tabs):
        title = tab["title"]
        button = KeyboardButton()
        button.setObjectName("viewTab")
        button.setCheckable(True)
        button.setAccessibleName(title)
        button.setCursor(Qt.PointingHandCursor)
        button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        caption = label(title, "viewTabTitle")
        caption.setAlignment(Qt.AlignCenter)
        caption.setAttribute(Qt.WA_TransparentForMouseEvents)
        inside = QVBoxLayout(button)
        inside.setContentsMargins(6, 7, 6, 7)
        inside.addWidget(caption)
        buttons.addButton(button)
        grid.addWidget(button, index // columns, index % columns)
        page = render(tab["child"])
        column.addWidget(page)
        page.hide()
        button.toggled.connect(page.setVisible)
        if index == 0:
            button.setChecked(True)
    return group


class ViewLayout:
    def __init__(
        self, nodes: dict[str, dict], control: Callable[[dict], QWidget], *, voice: bool = False
    ) -> None:
        self.nodes = nodes
        self.control = control
        self._voice = voice
        self._has_images = any(n["component"] == "Image" for n in nodes.values())

    def page(self) -> tuple[str, QWidget]:
        """Keep the agent's title visible while scrolling or reading the chat."""
        root = self.nodes["root"]
        if root["component"] == "Column" and len(root["children"]) > 1:
            first, *rest = root["children"]
            text = self.nodes[first].get("text", "")
            if (
                text.startswith(_HEADINGS)
                and "\n" not in text
                and len(text) <= 80
                and not may_have_link(text)
            ):
                return plain(text.split(" ", 1)[1]), self._column(rest, root=True)
        return "Interactive view", self._widget("root")

    def _widget(self, key: str) -> QWidget:
        node = self.nodes[key]
        kind = node["component"]
        if kind == "Text":
            text = node["text"]
            url = None if self._has_images else caption_asset(text)
            if url and (photo := ViewPhoto.load(url, text)):
                figure = QWidget()
                stack = QVBoxLayout(figure)
                stack.setContentsMargins(0, 0, 0, 0)
                stack.addWidget(photo)
                stack.addWidget(label(text, "viewCaption"))
                return figure
            if text.strip() != "---":
                return _text(text)
        if kind == "Image":
            return ViewPhoto.load(node["url"], node["description"]) or label(node["description"])
        if kind == "Icon":
            return icon(_ICONS[node["name"]])
        if kind in ("Divider", "Text"):
            line = QFrame()
            line.setObjectName("viewRule")
            line.setFixedHeight(1)
            return line
        if kind == "Tabs":
            return _tabs(node["tabs"], self._widget)
        if kind == "Card":
            card = QFrame()
            card.setObjectName("viewCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(12, 11, 12, 11)
            layout.addWidget(self._widget(node["child"]))
            return card
        if kind == "Column":
            return self._column(node["children"], root=key == "root")
        if kind == "Row":
            return self._row(node)
        return self.control(node)

    def _column(self, children: list[str], *, root: bool) -> QWidget:
        group = QWidget()
        column = QVBoxLayout(group)
        column.setContentsMargins(0, 0, 0, 0)
        if (
            root
            and len(children) in (2, 3)
            and all(
                self.nodes[key]["component"] == "Button"
                and len(self.nodes[self.nodes[key]["child"]]["text"]) <= 12
                for key in children
            )
        ):
            row = QHBoxLayout()
            for key in children:
                row.addWidget(self._widget(key), 1)
            column.addLayout(row)
            return group
        divided = any(self.nodes[key]["component"] == "Divider" for key in children)
        column.setSpacing(10 if root or divided else 5)
        last_action = (
            root
            and self.nodes[children[-1]]["component"] == "Button"
            and sum(self.nodes[key]["component"] == "Button" for key in children) == 1
        )
        if (
            self._voice
            and last_action
            and len(children) == 2
            and self.nodes[children[0]]["component"] == "ChoicePicker"
        ):
            # Centre a single spoken question between the header and the
            # pinned action. The spacers disappear first on shorter windows.
            group.setObjectName("viewVoiceQuestion")
            column.addStretch(1)
        outline = root and all(self.nodes[key]["component"] == "Text" for key in children)
        section = column
        for index, key in enumerate(children):
            # A picker can inherit its question from the preceding section heading.
            if index + 1 < len(children) and self.nodes[key]["component"] == "Text":
                following = self.nodes[children[index + 1]]
                if (
                    following["component"] == "ChoicePicker"
                    and self.nodes[key]["text"] == "## " + following["label"]
                ):
                    continue
            if last_action and key == children[-1]:
                column.addStretch(1)
            if outline and self.nodes[key]["text"].startswith(_HEADINGS):
                card = QFrame()
                card.setObjectName("viewCard")
                column.addWidget(card)
                section = QVBoxLayout(card)
                section.setContentsMargins(12, 10, 12, 10)
            section.addWidget(self._widget(key))
        if not last_action:
            # AlignTop caps a nested column at its unwrapped size hint on Qt.
            # A stretch keeps the text at the top and respects heightForWidth.
            column.addStretch(1)
        return group

    def _row(self, node: dict) -> QWidget:
        children = node["children"]
        if all(
            self.nodes[k]["component"] == "Card" and self.nodes[k].get("weight") == 1
            for k in children
        ):
            return self._metrics(children)
        group = QWidget()
        row = QHBoxLayout(group)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(9)
        for key in children:
            item = self._widget(key)
            if self.nodes[key]["component"] == "Icon":
                row.addWidget(item, 0, Qt.AlignTop)
            else:
                row.addWidget(item, self.nodes[key].get("weight", 0))
        return group

    def _metrics(self, children: list[str]) -> QWidget:
        # Rust expands metrics into equal-weight cards, each with an icon,
        # caption and value. Align values even when one caption needs two lines.
        block = QFrame()
        block.setObjectName("viewMetrics")
        grid = QGridLayout(block)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        columns = 2 if len(children) == 4 else len(children)
        for i, key in enumerate(children):
            row, col = divmod(i, columns)
            head, value = self.nodes[self.nodes[key]["child"]]["children"]
            symbol, caption = self.nodes[head]["children"]
            grid.addWidget(icon(_ICONS[self.nodes[symbol]["name"]], 15), row * 2, col * 2)
            caption_text = self.nodes[caption]["text"]
            title = _prose(caption_text, "viewCaption")
            grid.addWidget(title, row * 2, col * 2 + 1)
            grid.addWidget(
                _prose(self.nodes[value]["text"].removeprefix("## "), "viewValue"),
                row * 2 + 1,
                col * 2,
                1,
                2,
            )
            # Give a longer caption some room without crowding out its neighbours.
            width = max(76, min(108, title.fontMetrics().horizontalAdvance(caption_text)))
            grid.setColumnStretch(col * 2 + 1, max(width, grid.columnStretch(col * 2 + 1)))
        return block
