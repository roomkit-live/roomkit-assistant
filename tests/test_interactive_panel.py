"""The host chooses the space and assets available to a view, not the model."""

import json
from pathlib import Path

import pytest
import roomkit_tools
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.interactive_views import InteractiveViews
from roomkit_assistant.view_assets import caption_asset, image_guidance, image_path
from roomkit_assistant.widgets.interactive_layout import ViewLayout
from roomkit_assistant.widgets.interactive_photo import ViewPhoto
from roomkit_assistant.widgets.interactive_view import InteractiveView

NATIVE = pytest.mark.skipif(not hasattr(roomkit_tools, "UiSession"), reason="pre-A2UI wheel")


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
