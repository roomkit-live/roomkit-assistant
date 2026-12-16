"""Private activity must be safe to persist regardless of the handler exit path."""

import json
from dataclasses import asdict

import pytest

from roomkit_assistant.tool_catalog import NETWORK_TOOL_NAMES, PHONE_TOOLS
from roomkit_assistant.tool_history import failure_row, finish_row, start_row


@pytest.mark.parametrize(
    "name",
    [
        *PHONE_TOOLS,
        *NETWORK_TOOL_NAMES,
        "get_agenda",
        "get_reminders",
        "get_home_status",
        "control_home_device",
        "get_route",
        "list_notifications",
        "manage_checklist",
        "manage_recipe",
        "show_card",
        "get_desktop_context",
        "task_progress",
    ],
)
def test_private_activity_hides_details_on_each_exit_path(name):
    secret = "PRIVATE_MARKER"
    call = start_row(name, {"type": secret, "digits": secret, "action": secret}, secret, None)
    raised = failure_row(call, RuntimeError(secret))
    failed, _ = finish_row(call, json.dumps({"error": secret, "details": secret}))
    success, _ = finish_row(call, json.dumps({"details": secret, "status": {"person": secret}}))
    assert raised.status == failed.status == "failed"
    assert success.status == "completed"
    for result in (raised, failed, success):
        assert result.call_id == call.id
        assert secret not in json.dumps([asdict(call), asdict(result)])


def test_private_history_keeps_safe_counts_and_action():
    call = start_row("manage_checklist", {"action": "check", "labels": ["Coffee"]}, "", None)
    result, pending = finish_row(call, '{"checked_count":1, "item_count":2, "labels":["Coffee"]}')
    assert json.loads(call.arguments_json) == {"action": "check"}
    assert json.loads(result.text) == {"checked_count": 1, "item_count": 2}
    assert pending is None


def test_call_id_is_only_for_correlating_the_delayed_result():
    call = start_row("telephony_call", {"contact": "Sam"}, "Contact Sam", None)
    result, pending = finish_row(
        call, '{"outcome_pending":true,"call_id":"call-1","contact":"Sam"}'
    )
    assert pending == "call-1"
    assert "call-1" not in result.text and "Sam" not in result.text
