"""macOS availability and the explicit Settings access check."""

from __future__ import annotations

import sys


class MailError(Exception):
    """Safe local access error."""


def available() -> bool:
    return sys.platform == "darwin"


async def test_access() -> None:
    try:
        from roomkit_tools import AppleMail, ToolError
    except ImportError:
        raise MailError("Apple Mail requires a newer version of roomkit-tools.") from None
    if not available():
        raise MailError("Apple Mail requires macOS.")
    try:
        await AppleMail().probe()
    except ToolError as exc:
        raise MailError(str(exc)) from None
