"""The host chooses the space and assets available to a view, not the model."""

import json
from pathlib import Path

import pytest
import roomkit_tools
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QPushButton

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.interactive_views import InteractiveViews
from roomkit_assistant.view_assets import caption_asset, image_guidance, image_path
from roomkit_assistant.widgets.interactive_layout import ViewLayout
from roomkit_assistant.widgets.interactive_photo import ViewPhoto
from roomkit_assistant.widgets.interactive_view import InteractiveView

NATIVE = pytest.mark.skipif(not hasattr(roomkit_tools, "UiSession"), reason="pre-A2UI wheel")


def test_long_unbroken_reference_keeps_the_page_within_the_viewport(qtbot):
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.resize(420, 480)
    reference = "ABCDEF" * 30
    page = {
        "surfaceId": "trip",
        "dataModel": {},
        "components": [{"id": "root", "component": "Text", "text": reference}],
    }
    panel.present({"revision": 1, "messages": [{"createSurface": page}]})
    text = panel._body.widget()
    qtbot.waitUntil(lambda: text.width() == panel._body.viewport().width())
    assert panel._body.horizontalScrollBar().maximum() == 0
    assert text.text() == reference
    assert text.height() >= text.heightForWidth(text.width()) > text.fontMetrics().height()


def test_long_control_captions_wrap_and_remain_clickable(qtbot):
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.resize(420, 490)
    panel.set_session(EngineState.READY, typed=True)
    option = "Travel on Wednesday morning in late June if the whole family can travel together"
    extra = "Compare flights from Montréal (YUL), including the trip from Québec City"
    submit = "Compare the available flights & continue with the selected dates and airports"
    nodes = [
        {"id": "root", "component": "Column", "children": ["when", "yul", "go"]},
        {
            "id": "when",
            "component": "ChoicePicker",
            "label": "Dates",
            "variant": "mutuallyExclusive",
            "options": [{"label": x, "value": x} for x in ("Early June", option)],
            "value": {"@path": "/when"},
        },
        {"id": "yul", "component": "CheckBox", "label": extra, "value": {"@path": "/yul"}},
        {
            "id": "go",
            "component": "Button",
            "child": "caption",
            "action": {
                "event": {
                    "name": "go",
                    "context": {
                        "revision": 1,
                        "when": {"@path": "/when"},
                        "yul": {"@path": "/yul"},
                    },
                }
            },
        },
        {"id": "caption", "component": "Text", "text": submit},
    ]
    page = {"surfaceId": "trip", "dataModel": {"when": [], "yul": False}, "components": nodes}
    panel.present({"revision": 1, "messages": [{"createSurface": page}]})
    pick = panel.findChildren(QPushButton, "viewChoice")[-1]
    check = panel.findChild(QCheckBox)
    button = panel.findChild(QPushButton, "viewSubmit")
    for _ in range(2):
        qtbot.waitUntil(lambda: panel._body.horizontalScrollBar().maximum() == 0)
        assert panel._body.widget().width() == panel._body.viewport().width()
        for control, text in ((pick, option), (check, extra), (button, submit)):
            assert control.accessibleName() == text
            caption = control.findChild(QLabel)
            assert caption.text() == text
            assert caption.height() >= caption.heightForWidth(caption.width())
            assert caption.contentsRect().height() > caption.fontMetrics().height()
        panel._resize.click()
    qtbot.mouseClick(pick, Qt.LeftButton)
    qtbot.mouseClick(check, Qt.LeftButton, pos=QPoint(check.width() - 12, check.height() - 7))
    assert check.isChecked() and pick.isChecked()
    qtbot.keyClick(check, Qt.Key_Space)
    assert not check.isChecked()
    qtbot.keyClick(check, Qt.Key_Space)
    with qtbot.waitSignal(panel.submitted) as submitted:
        qtbot.mouseClick(button, Qt.LeftButton)
    assert submitted.args[0]["action"]["context"] == {"revision": 1, "when": [option], "yul": True}


def test_progress_follows_the_turn_even_when_folded_or_cancelled(qtbot):
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.resize(420, 550)
    panel.set_session(EngineState.READY, typed=True)
    nodes = [
        {"id": "root", "component": "Column", "children": ["title", "step", "when", "go"]},
        {"id": "title", "component": "Text", "text": "# Kyoto"},
        {"id": "step", "component": "Text", "text": "## Which season?"},
        {
            "id": "when",
            "component": "ChoicePicker",
            "label": "Which season?",
            "variant": "mutuallyExclusive",
            "options": [{"label": x, "value": x} for x in ("Summer", "Winter")],
            "value": {"@path": "/when"},
        },
        {
            "id": "go",
            "component": "Button",
            "child": "caption",
            "action": {"event": {"name": "go", "context": {"revision": 1}}},
        },
        {"id": "caption", "component": "Text", "text": "Next"},
    ]
    page = {"surfaceId": "trip", "dataModel": {"when": []}, "components": nodes}
    panel.present({"revision": 1, "messages": [{"createSurface": page}]})
    assert sum(w.text() == "Which season?" for w in panel.findChildren(QLabel)) == 1
    assert not panel.immersive
    panel.findChild(QPushButton, "viewSubmit").click()
    assert panel._progress.isVisible() and panel._progress._timer.isActive()
    panel.set_session(EngineState.CONNECTING, typed=True)
    panel.set_session(EngineState.ACTIVE, typed=True)
    panel.back_to_chat()
    assert panel._progress.isVisible() and panel._body.isHidden()
    panel._toggle.click()
    assert panel._hint.isHidden() and panel._progress.isVisible()
    panel.set_session(EngineState.STOPPING, typed=True)
    assert panel.isHidden() and not panel._progress._timer.isActive()
    panel.set_session(EngineState.ACTIVE, typed=True)
    panel.present({"revision": 1, "messages": [{"createSurface": page}]})
    assert panel._progress.text() == "Finishing reply"
    panel.set_session(EngineState.READY, typed=True)
    assert panel._progress.isHidden() and panel._hint.isVisible()
    panel._resize.click()
    panel.findChild(QPushButton, "viewSubmit").click()
    panel.set_session(EngineState.ACTIVE, typed=True)
    panel.set_session(EngineState.READY, typed=True)
    assert panel._progress.isHidden() and panel._body.isHidden()
    panel._toggle.click()
    panel.set_session(EngineState.ACTIVE, typed=True)
    panel._close.click()
    assert panel.isHidden() and not panel._progress._timer.isActive()


def test_only_declared_local_jpegs_are_available(tmp_path, monkeypatch, qtbot):
    from shutil import copyfile

    from roomkit_assistant import view_assets

    monkeypatch.delenv("ROOMKIT_ASSISTANT_UI_CATALOG", raising=False)
    assert image_path("asset://roomkit/lake") is None
    folder = tmp_path / "gallery"
    folder.mkdir()
    photo = Path(view_assets.__file__).parent / "assets/lake-day.jpg"
    copyfile(photo, folder / "lake.jpg")
    copyfile(photo, folder / "private.jpg")
    (folder / "catalog.json").write_text(
        json.dumps({"lake": "Mountain lake", "unknown": "Missing", "../other": "Invalid"})
    )
    monkeypatch.setenv("ROOMKIT_ASSISTANT_UI_CATALOG", str(folder))
    assert "Mountain lake" in image_guidance() and str(folder) not in image_guidance()
    assert "Invalid" not in image_guidance() and "Missing" not in image_guidance()
    for key in ("../lake", "private", "lake.jpg", "unknown"):
        assert image_path("asset://roomkit/" + key) is None
    assert image_path("https://example.org/lake") is None
    image = ViewPhoto.load("asset://roomkit/lake", "A lake")
    assert image is not None and image.accessibleName() == "A lake"
    qtbot.addWidget(image)
    assert caption_asset("Mountain") is None
    assert caption_asset("Mountain lake") == "asset://roomkit/lake"
    nodes = {"root": {"component": "Text", "text": "Mountain lake"}}
    _, page = ViewLayout(nodes, lambda _: pytest.fail("Unexpected control")).page()
    qtbot.addWidget(page)
    assert page.findChild(ViewPhoto) is not None
    assert page.findChild(QLabel).text() == "Mountain lake"
    second = tmp_path / "duplicate"
    second.mkdir()
    for key in ("a", "b"):
        copyfile(photo, second / f"{key}.jpg")
    (second / "catalog.json").write_text(json.dumps({"a": "Lake", "b": "Lake"}))
    monkeypatch.setenv("ROOMKIT_ASSISTANT_UI_CATALOG", str(second))
    assert caption_asset("Lake") is None


@NATIVE
async def test_compact_confirmation_and_immersive_results(qtbot):
    service = InteractiveViews.create()
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.set_session(EngineState.READY, typed=True)
    changes = []
    panel.immersive_changed.connect(changes.append)
    confirm = [
        {"kind": "text", "id": "question", "text": "# Continue?"},
        {"kind": "button", "id": "yes", "label": "Yes"},
        {"kind": "button", "id": "no", "label": "No"},
    ]
    await service.call("show_ui", {"components": confirm}, lambda: True, panel.present)
    assert not panel.immersive
    panel.findChild(QPushButton, "viewResize").click()
    assert panel.immersive
    panel._resize.click()
    assert not panel.immersive
    rich = [
        {"kind": "image", "id": "place", "asset": "unknown", "description": "A city"},
        {"kind": "text_field", "id": "name", "label": "City"},
    ]
    await service.call(
        "update_ui",
        {"revision": 1, "replace": True, "components": rich},
        lambda: True,
        panel.present,
    )
    assert panel.immersive and any(w.text() == "A city" for w in panel.findChildren(QLabel))
    panel.findChild(QLineEdit).setText("Roma")
    panel._back.click()
    await service.call(
        "update_ui",
        {"revision": 2, "components": [dict(rich[1], label="Destination")]},
        lambda: True,
        panel.present,
    )
    assert not panel.immersive and panel._body.isHidden()
    panel._toggle.click()
    assert panel.immersive and panel.findChild(QLineEdit).text() == "Roma"
    panel.set_session(EngineState.ACTIVE, typed=True)
    panel.set_session(EngineState.READY, typed=True)
    assert not panel.immersive and panel._body.isHidden()
    panel._toggle.click()
    await service.call("dismiss_ui", {"revision": 3}, lambda: True, panel.present)
    assert panel.isHidden() and not panel.immersive
    assert changes == [True, False, True, False, True, False, True, False]
