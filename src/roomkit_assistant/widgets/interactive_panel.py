"""Keep one native page alive while the user moves between the chat and the page."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.icons import svg_icon
from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.chat_view import fade_in
from roomkit_assistant.widgets.interactive_layout import icon, label
from roomkit_assistant.widgets.interactive_style import view_style
from roomkit_assistant.widgets.thinking_indicator import ThinkingIndicator

_COMPACT_HEIGHT = 322


def _action(name: str, description: str) -> KeyboardButton:
    button = KeyboardButton()
    button.setObjectName(name)
    button.setFixedSize(28, 28)
    button.setIconSize(QSize(18, 18))
    button.setCursor(Qt.PointingHandCursor)
    button.setAccessibleName(description)
    button.setToolTip(description)
    return button


class InteractivePanel(QFrame):
    immersive_changed = Signal(bool)
    voice_meter_changed = Signal(bool)
    dismissed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("interactiveView")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self._large = False
        self._voice = False
        self._meter_inside = False
        self._folded = False
        self._has_actions = False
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
        self._symbol = icon("layers")
        heading.addWidget(self._symbol)
        self._back = _action("viewBack", "Back to chat")
        self._back.setFixedWidth(62)
        self._back.setText("Chat")
        self._back.clicked.connect(self.back_to_chat)
        heading.addWidget(self._back)
        self._title = label("", "viewHeader")
        heading.addWidget(self._title, 1)
        self._resize = _action("viewResize", "Expand to conversation height")
        self._resize.clicked.connect(self._resize_view)
        heading.addWidget(self._resize)
        self._toggle = _action("viewToggle", "Collapse view")
        self._toggle.clicked.connect(self._toggle_body)
        heading.addWidget(self._toggle)
        self._close = _action("viewClose", "Close interactive view")
        self._close.setToolTip("Close and discard unsent answers")
        self._close.clicked.connect(self._dismiss)
        heading.addWidget(self._close)
        layout.addLayout(heading)
        self._body.setWidgetResizable(True)
        self._body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self._body, 1)
        self.footer = QHBoxLayout()
        self.footer.setSpacing(8)
        layout.addLayout(self.footer)
        self._hint = label("Replies go to this chat. Never enter secrets.", "viewHint")
        self.footer.addWidget(self._hint, 1)
        # Outside the scrolling form so a submitted (disabled) page still animates.
        self._progress = ThinkingIndicator(inset=12, inherit_style=True)
        self._progress.setObjectName("viewProgress")
        self._progress.setContentsMargins(12, 5, 36, 5)
        self._progress.hide()
        self.footer.addWidget(self._progress, 1, Qt.AlignHCenter)
        bind_theme(self, self._style)
        self.hide()

    @property
    def immersive(self) -> bool:
        return self._large and not self._body.isHidden()

    def _style(self) -> None:
        c = colors()
        self.setStyleSheet(view_style(c, immersive=self.immersive))
        self._close.setIcon(svg_icon("x-mark", c["TEXT_PRIMARY"], 18))
        self._back.setIcon(svg_icon("chevron-left", c["ACCENT_BRAND"], 18))
        self._style_actions()

    def _style_actions(self) -> None:
        collapsed = self._body.isHidden()
        self._symbol.setVisible(not self.immersive)
        self._back.setVisible(self.immersive)
        self._resize.setVisible(not collapsed)
        self._toggle.setVisible(not self.immersive)
        color = colors()["TEXT_PRIMARY"]
        for button, glyph, action in (
            (
                self._toggle,
                "chevron-right" if collapsed else "chevron-down",
                "Reopen view" if collapsed else "Collapse view",
            ),
            (
                self._resize,
                "collapse" if self.immersive else "expand",
                "Show alongside chat" if self.immersive else "Expand to conversation height",
            ),
        ):
            button.setAccessibleName(action)
            button.setToolTip(action)
            button.setIcon(svg_icon(glyph, color, 18))

    def _resize_view(self) -> None:
        self._large = not self._large
        self._expand(True)

    def back_to_chat(self) -> None:
        self._folded = True
        self._expand(False)

    def _toggle_body(self) -> None:
        if self._body.isHidden():
            self._folded = False
            self._expand(True)
        else:
            self.back_to_chat()

    def _expand(self, expanded: bool) -> None:
        self._body.setVisible(expanded)
        if self._meter_inside != (self._voice and expanded):
            self._meter_inside = self._voice and expanded
            self.voice_meter_changed.emit(self._meter_inside)
        self._hint.setVisible(expanded and self._has_actions and self._progress.isHidden())
        large = self.immersive
        if large != (self.sizePolicy().verticalPolicy() == QSizePolicy.Expanding):
            policy = QSizePolicy(
                QSizePolicy.Expanding, QSizePolicy.Expanding if large else QSizePolicy.Maximum
            )
            policy.setVerticalStretch(int(large))
            self.setSizePolicy(policy)
            self._style()
            self.immersive_changed.emit(large)
        else:
            self._style_actions()
        if expanded:
            self._fit()

    def _show_progress(self, text: str = "") -> None:
        self._progress.setText(text)
        self._progress.setAccessibleName(text)
        self._progress.setVisible(bool(text))
        self._hint.setVisible(not text and self._has_actions and not self._body.isHidden())

    def _dismiss(self) -> None:
        self._clear()
        self.dismissed.emit()

    def _clear(self) -> None:
        self.hide()
        self._has_actions = False
        self._show_progress()
        self._title.clear()
        self._large = self._folded = False
        self._expand(False)
        if page := self._body.takeWidget():
            page.deleteLater()

    def _present_page(self, title: str, content: QWidget, *, rich: bool, actions: bool) -> None:
        self._title.setText(title)
        self._body.setWidget(content)
        for tab in content.findChildren(QPushButton, "viewTab"):
            tab.clicked.connect(self._fit)
        content.ensurePolished()
        self._has_actions = actions
        self._large = self._voice or rich or self._page_height(content) > _COMPACT_HEIGHT
        self._body.verticalScrollBar().setValue(0)
        self._expand(not self._folded)
        self.show()
        if not self._folded:
            QTimer.singleShot(0, self, self._fit)
            fade_in(content)

    def _page_height(self, content: QWidget) -> int:
        width = self._body.viewport().width()
        if width < 240:
            width = 354
        return max(content.heightForWidth(width), content.minimumSizeHint().height()) + 4

    def _fit(self) -> None:
        if self.immersive:
            self._body.setMinimumHeight(0)
            self._body.setMaximumHeight(16777215)  # QWIDGETSIZE_MAX
        elif content := self._body.widget():
            self._body.setFixedHeight(min(_COMPACT_HEIGHT, self._page_height(content)))
