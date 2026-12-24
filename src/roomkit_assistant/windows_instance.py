"""One running app on Windows: started again, it shows the window already open.

The Start menu starts a program each time it is clicked. With its window closed the
app still runs near the clock, and a second copy listened to the same microphone.

The copies meet at a named Windows event. The first one creates it, the next ones are
handed the same one, set it, and end. Windows forgets the event with the last process
holding it, so a crash leaves nothing behind. The name covers one Windows session and
one data folder.
"""

from __future__ import annotations

import ctypes
import hashlib
import sys
from collections.abc import Callable
from functools import cache
from typing import Any

from roomkit_assistant.paths import data_dir

_ERROR_ALREADY_EXISTS = 183
_ANY_PROCESS = 0xFFFFFFFF  # ASFW_ANY


def _event_name() -> str:
    folder = hashlib.sha256(str(data_dir()).lower().encode()).hexdigest()[:16]
    return rf"Local\roomkit-assistant-{folder}"


class RunningApp:
    """The app as this Windows session runs it: this process, or a copy already open."""

    def __init__(self) -> None:
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.CreateEventW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_wchar_p,
        ]
        self._kernel.CreateEventW.restype = ctypes.c_void_p
        for call in (self._kernel.SetEvent, self._kernel.CloseHandle):
            call.argtypes = [ctypes.c_void_p]
        self._notifier: Any = None
        # Reset by Windows as the first copy sees it; without a handle (a copy run
        # as administrator refuses it) the app starts as if it were alone.
        self._event = self._kernel.CreateEventW(None, False, False, _event_name())
        self.already_open = bool(self._event) and (
            ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
        )

    def show_the_open_one(self) -> None:
        """Ask the copy already open to show its window. Windows lets only the
        program the user just started bring one to the front: pass that on."""
        ctypes.WinDLL("user32").AllowSetForegroundWindow(ctypes.c_uint32(_ANY_PROCESS))
        self._kernel.SetEvent(self._event)
        self.release()

    def on_started_again(self, callback: Callable[[], None]) -> None:
        """Call *callback* on the Qt thread each time the app is started again."""
        if not self._event:
            return
        from PySide6.QtCore import QWinEventNotifier
        from shiboken6 import VoidPtr

        # PySide takes no plain int as a handle, and cannot give a slot the signal's.
        self._notifier = QWinEventNotifier(VoidPtr(self._event))
        self._notifier.activated.connect(lambda: callback())
        self._notifier.setEnabled(True)

    def release(self) -> None:
        """Let the next start be the app: this one is quitting."""
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier = None
        if self._event:
            self._kernel.CloseHandle(self._event)
            self._event = None


@cache
def running_app() -> RunningApp | None:
    """The one of this process, claimed at the first call. None off Windows."""
    return RunningApp() if sys.platform == "win32" else None


def another_is_open() -> bool:
    """Whether the app is open already. It then shows its window, and this process
    has nothing more to do."""
    running = running_app()
    if running is None or not running.already_open:
        return False
    running.show_the_open_one()
    return True
