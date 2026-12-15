"""The post-session monitor reports sustained CPU use in one line."""

import logging
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from roomkit_assistant import cleanup


def simulate(monkeypatch, samples, times=(0, 3, 6, 9)):
    readings = iter(samples)
    resource = SimpleNamespace(
        RUSAGE_SELF=0,
        getrusage=lambda _: SimpleNamespace(ru_utime=next(readings), ru_stime=0),
    )
    monkeypatch.setitem(sys.modules, "resource", resource)
    monkeypatch.setattr(cleanup, "monotonic", iter(times).__next__)
    monkeypatch.setattr(cleanup.asyncio, "sleep", AsyncMock())
    tasks = Mock(return_value=[SimpleNamespace(name="standby task", done=lambda: False)])
    monkeypatch.setattr(cleanup.asyncio, "all_tasks", tasks)
    return tasks


@pytest.mark.parametrize("samples", [(0, 2, 2.1, 2.2), (0, 2, 4, 5), (0, 0.1, 2, 4)])
async def test_brief_spikes_or_a_sample_at_the_threshold_stay_quiet(monkeypatch, caplog, samples):
    tasks = simulate(monkeypatch, samples)
    await cleanup.post_cleanup_monitor()
    assert not caplog.records
    tasks.assert_not_called()


async def test_delayed_wakeup_uses_actual_elapsed_time(monkeypatch, caplog):
    simulate(monkeypatch, (0, 2, 4, 6), times=(0, 3, 6, 15))
    await cleanup.post_cleanup_monitor()
    assert not caplog.records


@pytest.mark.parametrize("debug", [False, True])
async def test_persistent_load_warns_once_and_task_details_are_debug_only(
    monkeypatch, caplog, debug
):
    tasks = simulate(monkeypatch, (0, 1.5, 3, 4.5))
    caplog.set_level(logging.DEBUG if debug else logging.INFO, logger=cleanup.__name__)
    await cleanup.post_cleanup_monitor()
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "50%" in warnings[0] and "standby task" not in warnings[0]
    assert ("standby task" in caplog.text) is debug
    assert tasks.call_count == int(debug)
