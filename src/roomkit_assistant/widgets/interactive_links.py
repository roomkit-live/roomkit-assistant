"""Clickable web references in A2UI prose. Model output never becomes HTML."""

from __future__ import annotations

from functools import lru_cache

from markdown_it import MarkdownIt
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QTextCharFormat

from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.widgets.chat_bubble import open_link
from roomkit_assistant.widgets.reply_text import ReplyText


def may_have_link(text: str) -> bool:
    return "://" in text or "www." in text.lower()


@lru_cache(maxsize=1)
def _parser() -> MarkdownIt:
    return MarkdownIt("commonmark", {"html": False, "linkify": True}).enable("linkify")


def _web_link(href: str) -> str:
    url = QUrl(href, QUrl.StrictMode)
    if not url.isValid() or url.scheme() not in ("https", "http"):
        return ""
    if not url.host() or url.userInfo():
        return ""
    return url.toString(QUrl.FullyEncoded)


def linked_text(text: str, role: str) -> ReplyText | None:
    """Keep native, plain labels for text without a web link."""
    if not may_have_link(text):
        return None
    spans = []
    href = ""
    for token in _parser().parseInline(text)[0].children or []:
        if token.type == "link_open":
            href = _web_link(str(token.attrGet("href") or ""))
        elif token.type == "link_close":
            href = ""
        elif token.type in ("softbreak", "hardbreak"):
            spans.append(("\n", ""))
        elif token.content:
            # Use only literal text, including an image's alternative text.
            spans.append((token.content, href))
    if not any(url for _, url in spans):
        return None

    view = ReplyText("")
    view.setObjectName(role)
    view.setViewportMargins(0, 0, 0, 0)
    view.setTextInteractionFlags(Qt.TextBrowserInteraction | Qt.TextSelectableByKeyboard)
    view.anchorClicked.connect(lambda url: open_link(url.toString(QUrl.FullyEncoded)))

    def render() -> None:
        accent = QColor(colors()["ACCENT_BRAND"])
        view.clear()
        cursor = view.textCursor()
        cursor.beginEditBlock()
        for body, url in spans:
            style = QTextCharFormat()
            if url:
                style.setAnchor(True)
                style.setAnchorHref(url)
                style.setToolTip(url)
                style.setForeground(accent)
                style.setFontUnderline(True)
            cursor.insertText(body, style)
        cursor.endEditBlock()

    bind_theme(view, render)
    return view
