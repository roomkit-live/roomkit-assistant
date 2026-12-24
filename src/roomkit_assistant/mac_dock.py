"""A click on the app's Dock icon opens its closed window, as in other Mac apps.

macOS sends a running app a "reopen" Apple event for that click, and when the
app is opened again from Finder, Spotlight or the Terminal. Qt passes it on as
a mere activation, the same as Cmd+Tab's or the one macOS gives the next app
when another quits: the window must not open for those, so the event itself is
handled here.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import cache
from typing import Any

logger = logging.getLogger(__name__)

_CORE_EVENT = int.from_bytes(b"aevt")
_REOPEN = int.from_bytes(b"rapp")


@cache  # An Objective-C class is defined once per process.
def _handler_class() -> Any:
    from AppKit import NSObject

    class RoomKitReopenHandler(NSObject):  # type: ignore[misc]
        def handleReopen_withReplyEvent_(self, event, reply):  # noqa: N802
            try:
                self.callback()
            except Exception:  # none may cross into Objective-C
                logger.exception("Could not open the window from the Dock")

    return RoomKitReopenHandler


def on_reopen(callback: Callable[[], object]) -> Any:
    """Call *callback* for each reopen event. Keep what this returns: macOS does not.

    Call it once the event loop runs: AppKit installs its own handler as the
    app finishes launching. None without PyObjC, which the core install lacks.
    """
    try:
        from AppKit import NSAppleEventManager

        handler = _handler_class().alloc().init()
    except ImportError:
        logger.warning("The Dock icon cannot open the window: PyObjC is not installed")
        return None
    handler.callback = callback
    manager = NSAppleEventManager.sharedAppleEventManager()
    manager.setEventHandler_andSelector_forEventClass_andEventID_(
        handler, "handleReopen:withReplyEvent:", _CORE_EVENT, _REOPEN
    )
    return handler
