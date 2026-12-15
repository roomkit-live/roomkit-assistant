"""Event-loop cleanup for qasync state leaked by MCP/anyio."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import AsyncIterator, Collection
from time import monotonic

logger = logging.getLogger(__name__)

_SELECTOR_NOTIFIERS = ("_Selector__read_notifiers", "_Selector__write_notifiers")


def _orphaned_cancel_retry(callback: object) -> bool:
    """Only a retired scope with no living owner/children can lose its retry.

    Active CancelScope._timeout callbacks enforce MCP request deadlines. Treating
    every bound CancelScope callback as an orphan silently removed those deadlines.
    """
    scope = getattr(callback, "__self__", None)
    if type(scope).__name__ != "CancelScope" or getattr(callback, "__name__", "") != (
        "_deliver_cancellation"
    ):
        return False
    scopes, seen = [scope], set()
    while scopes:
        current = scopes.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if getattr(current, "_active", True):
            return False
        tasks = set(getattr(current, "_tasks", ()))
        if owner := getattr(current, "_host_task", None):
            tasks.add(owner)
        if any(not task.done() for task in tasks):
            return False
        scopes.extend(getattr(current, "_child_scopes", ()))
    return True


_app_requests = 0


@contextlib.asynccontextmanager
async def app_sockets() -> AsyncIterator[None]:
    """Around a request of the app's own (Settings, the update check).

    Begun while a session runs, its sockets are not among those
    ``registered_fds()`` saw, and nothing tells them from the session's: while
    one is open, the end of a session leaves every FD alone.  What that session
    leaked then waits for the next one's end.
    """
    global _app_requests
    _app_requests += 1
    try:
        yield
    finally:
        _app_requests -= 1


def registered_fds() -> frozenset[int]:
    """Every FD the running loop watches now, in both qasync notifier layers.

    Taken when a session starts, it names what the session must leave alone
    at its end: the sockets of the rest of the app (an MCP OAuth callback
    server or an httpx call in Settings, a skill install, a model download).
    """
    loop = asyncio.get_running_loop()
    fds: set[int] = set()
    for attr in ("_read_notifiers", "_write_notifiers"):
        fds.update(getattr(loop, attr, None) or ())
    selector = getattr(loop, "_selector", None)
    if selector is not None:
        for mangled in _SELECTOR_NOTIFIERS:
            fds.update(getattr(selector, mangled, None) or ())
        fds.update(getattr(selector, "_fd_to_key", None) or ())
    return frozenset(fds)


def _is_open(fd: int) -> bool:
    if sys.platform == "win32":
        return True  # a socket there is no file descriptor: nothing to ask
    try:
        os.fstat(fd)
    except OSError:
        return False
    return True


def cleanup_stale_fds(*, timers_only: bool = False, keep: Collection[int] = ()) -> None:
    """Purge all qasync event-loop state that MCP/anyio may have leaked.

    qasync has TWO notifier layers that can hold stale FDs:
    1. _QEventLoop._read_notifiers / _write_notifiers  (from _add_reader)
    2. _Selector.__read_notifiers / __write_notifiers   (from register)
    Layer 2 is especially dangerous because its notifier callbacks do NOT
    disable the notifier before invoking the callback, causing a tight
    busy-loop if the FD is always-ready.

    We also purge cancelled timer callbacks and stale asyncio handles.

    When *timers_only* is True, skip FD notifier cleanup (Layers 1-2).
    Use this during an active session where FDs may still be needed.
    FDs in *keep* — what ``registered_fds()`` saw when the session started —
    are not removed while they are open: they belong to the app, not to the
    session.  One closed since was an MCP server's, connected ahead and taken
    over by the session (``session_standby``).  Nor is any
    while the app has a request of its own under way (``app_sockets``).
    """
    loop = asyncio.get_running_loop()
    self_pipe_fd = getattr(getattr(loop, "_ssock", None), "fileno", lambda: -1)()
    spared = {self_pipe_fd, *filter(_is_open, keep)}

    removed = 0

    if not timers_only and not _app_requests:
        # --- Layer 1: _QEventLoop notifiers (_add_reader / _add_writer) ---
        for attr in ("_read_notifiers", "_write_notifiers"):
            notifiers: dict | None = getattr(loop, attr, None)
            if not notifiers:
                continue
            for fd in list(notifiers):
                if fd in spared:
                    continue
                try:
                    target = os.readlink(f"/proc/self/fd/{fd}")
                except OSError:
                    target = "?"
                logger.warning("cleanup L1: removing %s FD %d → %s", attr, fd, target)
                notifier = notifiers.pop(fd, None)
                if notifier is not None:
                    notifier.setEnabled(False)
                removed += 1

        # --- Layer 2: _Selector notifiers (register / unregister) ---------
        selector = getattr(loop, "_selector", None)
        if selector is not None:
            fd_to_key: dict = getattr(selector, "_fd_to_key", {})
            for mangled in _SELECTOR_NOTIFIERS:
                sel_notifiers: dict | None = getattr(selector, mangled, None)
                if not sel_notifiers:
                    continue
                for fd in list(sel_notifiers):
                    if fd in spared:
                        continue
                    logger.warning("cleanup L2: removing %s FD %d", mangled, fd)
                    notifier = sel_notifiers.pop(fd, None)
                    if notifier is not None:
                        notifier.setEnabled(False)
                    removed += 1
            # Clean corresponding selector keys (skip self-pipe and kept FDs)
            for fd in list(fd_to_key):
                if fd in spared:
                    continue
                logger.warning("cleanup L2: removing selector key FD %d", fd)
                del fd_to_key[fd]
                removed += 1

    # --- Layer 3: orphaned timer callbacks in _SimpleTimer -------------
    # After MCP/anyio cleanup, two non-cancelled callbacks can get stuck
    # in an infinite 0 ms timer loop:
    #   - CancelScope._deliver_cancellation()  (anyio cancel retry)
    #   - Task.task_wakeup()  (waking an orphaned task)
    # We kill cancelled timers AND these orphaned active ones.
    timer = getattr(loop, "_timer", None)
    if timer is not None:
        cbs: dict = getattr(timer, "_SimpleTimer__callbacks", {})
        live_tasks = asyncio.all_tasks(loop)
        kill_tids: list[int] = []
        for tid, handle in list(cbs.items()):
            if getattr(handle, "_cancelled", False):
                kill_tids.append(tid)
                continue
            # Inspect the callback to detect orphaned anyio/task handles
            cb = getattr(handle, "_callback", None)
            cb_self = getattr(cb, "__self__", None)
            if cb_self is None:
                continue
            # anyio CancelScope stuck in a cancel-delivery retry loop
            if _orphaned_cancel_retry(cb):
                logger.warning(
                    "cleanup L3: killing orphaned CancelScope timer %s",
                    tid,
                )
                handle.cancel()
                kill_tids.append(tid)
                continue
            # Task.task_wakeup for a task no longer tracked by asyncio
            if isinstance(cb_self, asyncio.Task) and cb_self not in live_tasks:
                logger.warning(
                    "cleanup L3: killing orphaned task timer %s → %s",
                    tid,
                    cb_self,
                )
                handle.cancel()
                kill_tids.append(tid)
        for tid in kill_tids:
            timer.killTimer(tid)
            del cbs[tid]
            removed += 1
        if kill_tids:
            logger.debug("cleanup L3: killed %d timers", len(kill_tids))

    # --- Layer 4: purge cancelled handles from asyncio _ready queue ---
    # Rotate through the deque in O(N): pop from left, re-append if active.
    # This is safe even if new handles are appended during the iteration
    # (they land at the right end, beyond our rotation count).
    ready = getattr(loop, "_ready", None)
    if ready is not None:
        dropped = 0
        for _ in range(len(ready)):
            h = ready.popleft()
            if h._cancelled:
                dropped += 1
            else:
                ready.append(h)
        if dropped:
            logger.debug("cleanup L4: dropped %d cancelled handles", dropped)
            removed += dropped

    # --- Summary -----------------------------------------------------
    if not logger.isEnabledFor(logging.DEBUG):
        return
    r_count = len(getattr(loop, "_read_notifiers", {}) or {})
    w_count = len(getattr(loop, "_write_notifiers", {}) or {})
    tasks = asyncio.all_tasks(loop)
    # The end-of-session pass is routine: its detail is for debugging; the
    # CPU monitor below still warns when something keeps spinning after it.
    logger.debug(
        "cleanup: removed %d items, %d read + %d write notifiers remain "
        "(self-pipe=%d), %d live tasks",
        removed,
        r_count,
        w_count,
        self_pipe_fd,
        len(tasks),
    )
    for t in tasks:
        logger.debug("cleanup: live task: %s", t)


async def post_cleanup_monitor() -> None:
    """Warn once if the process exceeds a third of a core in all three samples."""
    try:
        import resource
    except ImportError:
        return  # Unix-only diagnostic.

    def sample() -> tuple[float, float]:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return monotonic(), usage.ru_utime + usage.ru_stime

    start, initial_cpu = sample()
    previous, previous_cpu = start, initial_cpu
    for _ in range(3):
        await asyncio.sleep(3)
        now, cpu = sample()
        # Account for delayed wakeups and ignore bursts as standby resumes.
        if cpu - previous_cpu <= (now - previous) / 3:
            return
        previous, previous_cpu = now, cpu

    elapsed = now - start
    logger.warning(
        "cpu-monitor: sustained CPU use after cleanup averaged %.0f%% of one core over %.1fs",
        100 * (cpu - initial_cpu) / elapsed,
        elapsed,
    )
    if logger.isEnabledFor(logging.DEBUG):
        for task in asyncio.all_tasks():
            logger.debug("cpu-monitor: %s", task)
