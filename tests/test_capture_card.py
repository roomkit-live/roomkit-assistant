"""Drive actual tool events and the carousel without accessing a device."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtGui import QImage
from roomkit import MockImageProvider
from roomkit.providers.ai import AIImagePart

from roomkit_assistant import desktop_tools
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.image_generation import ImageStudio
from roomkit_assistant.images import ImageAttachment
from roomkit_assistant.widgets.main_window import MainWindow


@pytest.fixture
def window(qtbot, monkeypatch):
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w._header.assistant.click()
    w._engine._set_state(EngineState.ACTIVE)
    monkeypatch.setattr(
        desktop_tools, "serves", lambda name: name in ("camera_capture", "screen_capture")
    )
    yield w
    w._engine._set_state(EngineState.IDLE)
    w.assistant_mode.snapshots.clear()


def capture(color):
    image = QImage(48, 32, QImage.Format_RGB32)
    image.fill(color)
    photo = ImageAttachment.from_image(image)
    return [AIImagePart(url=photo.data_url, mime_type=photo.mime_type)]


async def test_capture_preview_uses_the_real_result_and_keeps_only_photos(window, monkeypatch):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    provider = MockImageProvider()
    engine._clients.images = ImageStudio(provider, "gemini")
    photo, screen = capture(0xFF2222), capture(0x00DD22)
    take = AsyncMock(side_effect=[photo, screen])
    monkeypatch.setattr(desktop_tools, "call_desktop_tool", take)
    chat = []
    engine.images_shown.connect(chat.append)
    assert await engine._handle_tool_call("camera_capture", {}) is photo
    view = deck.cards["card:capture"]
    assert view.heading() == "Camera photo" and view.retake.isVisible()
    assert not view.grab().isNull()
    assert await engine._handle_tool_call("screen_capture", {}) is screen
    assert view is deck.cards["card:capture"]
    assert view.heading() == "Screenshot" and not view.retake.isVisible()
    assert not view.grab().isNull()
    assert view.data.images[0].data_url == screen[0].url
    assert len(chat) == 1 and chat[0][0].data_url == photo[0].url
    preview = Mock()
    monkeypatch.setattr("roomkit_assistant.cards.gallery.view.show_image", preview)
    view.click()
    preview.assert_called_once_with(view.data.images[0], window)
    await engine._handle_tool_call("generate_image", {"prompt": "In graphite", "edit": True})
    assert provider.calls[0][-1][0].url == photo[0].url
    assert set(deck.cards) == {"card:capture", "card:gallery"}
    engine._set_state(EngineState.IDLE)
    assert not deck.cards
    await engine._cleanup()


@pytest.mark.parametrize("state", [EngineState.ACTIVE, EngineState.READY])
async def test_retake_keeps_the_camera_and_recovers_from_failure(window, monkeypatch, state):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    first, second = capture(0xFF2222), capture(0x00DD22)
    take = AsyncMock(side_effect=[first, RuntimeError("Camera busy"), second])
    monkeypatch.setattr(desktop_tools, "call_desktop_tool", take)
    engine._clients.images = ImageStudio(MockImageProvider(), "gemini")
    await engine._handle_tool_call("camera_capture", {"camera": "Desk"})
    if state == EngineState.READY:
        engine._text_request = "Take a photo"
        engine._text_ready = True
    engine._set_state(state)
    shown = Mock()
    monkeypatch.setattr(window._chat, "add_assistant_images", shown)
    view = deck.cards["card:capture"]
    view.retake.click()
    view.retake.click()
    await asyncio.sleep(0)
    assert take.await_count == 2 and view.retake.isEnabled()
    assert view.data.images[0].data_url == first[0].url
    view.retake.click()
    await asyncio.sleep(0)
    take.assert_awaited_with("camera_capture", {"camera": "Desk"})
    assert take.await_count == 3 and view.data.images[0].data_url == second[0].url
    assert engine._clients.images.last == view.data.images[0]
    shown.assert_called_once_with(view.data.images)
    await engine._cleanup()


async def test_dismiss_during_retake_drops_the_late_photo(window, monkeypatch):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    pending = asyncio.Event()
    chat = []
    engine.images_shown.connect(chat.append)

    async def take(name, arguments):
        if chat:
            await pending.wait()
        return capture(0xFF2222)

    monkeypatch.setattr(desktop_tools, "call_desktop_tool", take)
    await engine._handle_tool_call("camera_capture", {})
    view = deck.cards["card:capture"]
    view.retake.click()
    await asyncio.sleep(0)
    view.dismiss.click()
    pending.set()
    await asyncio.sleep(0)
    assert not deck.cards and len(chat) == 1
    assert window.assistant_mode.snapshots.capture(view.data) is None


async def test_capture_visibility_and_disabled_tools(window, monkeypatch):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    take = AsyncMock(return_value=capture(0xFF2222))
    monkeypatch.setattr(desktop_tools, "call_desktop_tool", take)
    engine._disabled_tools = frozenset({"show_card"})
    await engine._handle_tool_call("camera_capture", {})
    assert not deck.cards
    engine._disabled_tools = frozenset()
    await engine._handle_tool_call("camera_capture", {})
    view = deck.cards["card:capture"]
    engine._disabled_tools = frozenset({"camera_capture"})
    view.retake.click()
    await asyncio.sleep(0)
    assert take.await_count == 2
    window.showNormal()
    assert not deck.cards
    await engine._handle_tool_call("screen_capture", {})
    window.assistant_mode.show_home()
    assert not deck.cards
    take.return_value = [
        AIImagePart(url="https://example.org/picture.jpg", mime_type="image/jpeg")
    ]
    await engine._handle_tool_call("screen_capture", {})
    assert not deck.cards
