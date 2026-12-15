"""A tap retakes a photo locally without asking the model for another turn."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from roomkit_assistant import desktop_tools
from roomkit_assistant.cards.capture.model import Capture
from roomkit_assistant.engine_state import EngineState

if TYPE_CHECKING:
    from roomkit_assistant.cards.snapshots import Snapshots
    from roomkit_assistant.engine import Engine

logger = logging.getLogger(__name__)


def retake(engine: Engine, cards: Snapshots, previous: Capture) -> None:
    def allowed() -> bool:
        session = engine.state == EngineState.ACTIVE or (
            engine.state == EngineState.READY and engine.text_session_open
        )
        return (
            session
            and not engine.in_call
            and "show_card" not in engine.disabled_tools
            and "camera_capture" not in engine.disabled_tools
        )

    async def run() -> None:
        if cards.capture(previous) is None:
            return
        result = None
        if allowed() and desktop_tools.serves("camera_capture"):
            arguments = {"camera": previous.camera} if previous.camera else {}
            try:
                output = await desktop_tools.call_desktop_tool("camera_capture", arguments)
                result = Capture.from_result("camera_capture", arguments, output)
            except Exception:
                logger.debug("Could not retake camera photo", exc_info=True)
        # Dismissal, a newer capture or a session change invalidates the tap.
        view = cards.capture(previous)
        if view is not None:
            if result is not None and allowed():
                cards.show(result)
                engine.keep_photo(result)
            else:
                view.failed()

    if previous.photo:
        engine.create_session_task(run(), name="retake_photo")
