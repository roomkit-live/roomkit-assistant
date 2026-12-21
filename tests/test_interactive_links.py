"""A reference on a card opens only when activated and never submits the form."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import QLineEdit, QPushButton, QTextBrowser

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.theme import get_stylesheet
from roomkit_assistant.widgets.interactive_links import linked_text
from roomkit_assistant.widgets.interactive_view import InteractiveView


def _anchor(view: QTextBrowser, text: str) -> QTextCursor:
    cursor = view.document().find(text)
    assert not cursor.isNull()
    cursor.setPosition(cursor.selectionStart() + 1)
    return cursor


def test_click_a_flight_reference_without_losing_the_form(qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.setStyleSheet(get_stylesheet("dark") + panel.styleSheet())
    panel.resize(420, 540)
    panel.set_session(EngineState.READY, typed=True)
    destination = "https://www.aircanada.com/en-ca/flights-from-quebec-city-to-tokyo"
    body = f"[Air Canada]({destination}) : vérifiez le prix avec bagages."
    nodes = [
        {"id": "root", "component": "Column", "children": ["card", "price", "go"]},
        {"id": "card", "component": "Card", "child": "reference"},
        {"id": "reference", "component": "Text", "text": body},
        {"id": "price", "component": "TextField", "label": "Price", "value": {"@path": "/price"}},
        {
            "id": "go",
            "component": "Button",
            "child": "caption",
            "action": {"event": {"name": "go", "context": {"revision": 1}}},
        },
        {"id": "caption", "component": "Text", "text": "[Next](https://example.org)"},
    ]
    replies = []
    panel.submitted.connect(lambda *args: replies.append(args))
    page = {"surfaceId": "trip", "dataModel": {"price": ""}, "components": nodes}
    panel.present({"revision": 1, "messages": [{"createSurface": page}]})
    field = panel.findChild(QLineEdit)
    field.setText("1200")
    view = panel.findChild(QTextBrowser)
    qtbot.waitUntil(
        lambda: view.viewport().width() > 0 and view.verticalScrollBar().maximum() == 0
    )
    assert view.toPlainText() == "Air Canada : vérifiez le prix avec bagages."
    cursor = _anchor(view, "Air Canada")
    assert cursor.charFormat().toolTip() == destination
    assert not _anchor(view, "bagages").charFormat().isAnchor()
    assert not opened
    qtbot.mouseClick(view.viewport(), Qt.LeftButton, pos=view.cursorRect(cursor).center())
    assert [url.toString() for url in opened] == [destination]
    assert field.text() == "1200" and not replies and not panel.isHidden()
    panel.findChild(QPushButton, "viewSubmit").click()
    assert len(replies) == 1 and len(opened) == 1


def test_references_preserve_query_and_wrap_long_addresses(qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    destination = "https://example.org/a_(b)?from=YQB&to=NRT#flights"
    bare = "https://example.org/" + "a" * 180
    view = linked_text(f"See [flights]({destination}) or {bare}.", "viewText")
    assert view is not None
    qtbot.addWidget(view)
    view.resize(240, 80)
    view.show()
    qtbot.waitUntil(lambda: view.document().firstBlock().layout().lineCount() > 2)
    assert view.horizontalScrollBar().maximum() == 0
    assert _anchor(view, bare).charFormat().anchorHref() == bare
    assert not view.openLinks() and not view.openExternalLinks()
    view.setFocus()
    qtbot.keyClick(view, Qt.Key_Tab)
    qtbot.keyClick(view, Qt.Key_Return)
    assert [url.toString() for url in opened] == [destination]


def test_no_html_images_or_non_web_actions_in_a_linked_description(qtbot):
    view = linked_text(
        "Read [docs](https://example.org) <b>literal</b> ![photo](https://example.org/pic.jpg) "
        "[local](file:///tmp/foo) [app](roomkit://run) [js](javascript:alert(1)) "
        "[misleading](https://user@example.org) `https://example.org/code`",
        "viewText",
    )
    assert view is not None
    qtbot.addWidget(view)
    assert "<b>literal</b>" in view.toPlainText()
    assert _anchor(view, "docs").charFormat().isAnchor()
    for word in ("photo", "local", "app", "js", "misleading", "code"):
        fmt = _anchor(view, word).charFormat()
        assert not fmt.isAnchor() and not fmt.isImageFormat()
    assert linked_text("[app](roomkit://run)", "viewText") is None
