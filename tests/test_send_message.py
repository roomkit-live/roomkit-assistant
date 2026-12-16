"""Owner-only outbound text, without linking a device or running an inbox."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton
from roomkit.core.exceptions import ToolRefusedError
from roomkit.models.delivery import ProviderResult
from roomkit.tools.context import ToolCallContext, tool_turn_context

from roomkit_assistant import phone_tools
from roomkit_assistant.engine import Engine
from roomkit_assistant.live_backend import describe_tools
from roomkit_assistant.message_backends import SERVICES, WHATSAPP_MESSAGES, MessageService
from roomkit_assistant.message_tools import SEND, MessageBackend, SendStatus
from roomkit_assistant.phone_contacts import PhoneChoice
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage

NUMBER = "+12025550123"
TEXT = "Bonjour Chloé 👋\n<à bientôt> & merci !"
SETTINGS = {
    WHATSAPP_MESSAGES: True,
    "phone_enabled": False,
    "phone_whatsapp_enabled": False,
    "phone_contacts": f"Chloé A = +12025550122\nExtension = 101\nMarie = {NUMBER}",
}


@pytest.fixture
def device(monkeypatch):
    linked = Mock(label="WhatsApp · ••••2222", load_contacts=AsyncMock())
    linked.find_contacts.return_value = [("Chloé B", NUMBER)]
    linked.send_text = AsyncMock(
        return_value=ProviderResult(
            success=True, provider_message_id="private-id", metadata={"status": "acknowledged"}
        )
    )
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: linked)
    return linked


@pytest.fixture
async def phone(qapp, device):
    save_settings(SETTINGS)
    engine = Mock(_room_id="room", in_call=False)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())
    yield phone
    await phone.close()


async def invoke(phone, *, request="request", actor="ai", tool=SEND, **arguments):
    ctx = ToolCallContext(room_id=phone.room, channel_id=actor, tool_call_id=request)
    with tool_turn_context(room_id=phone.room, call=ctx):
        return json.loads(await phone.call(tool, arguments))


async def dialog_for(qapp, task, button="phone_destination"):
    async with asyncio.timeout(4):
        while not task.done():
            box = qapp.activeModalWidget()
            if box and box.findChildren(QPushButton, button):
                return box
            await asyncio.sleep(0.01)
    pytest.fail(f"No approval dialog before {await task}")


def test_messages_are_opt_in_independently_of_calls(qtbot, device):
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(6)
    comm = page.communications
    assert not comm.calls.enabled.isChecked()
    comm.whatsapp_enabled.click()
    comm.configure.click()
    assert not comm.whatsapp_messages.isChecked()
    assert comm.whatsapp_messages.isEnabled() and comm.whatsapp.button.isEnabled()
    assert not page.tools.toggles[SEND].isEnabled()
    comm.whatsapp_messages.click()
    assert page.tools.toggles[SEND].isEnabled()
    assert page.tools.toggles["whatsapp_find_contact"].isEnabled()
    assert not page.tools.toggles["telephony_call"].isEnabled()
    assert comm.contacts.isEnabled()
    save_settings(page.get_settings())
    assert load_settings()[WHATSAPP_MESSAGES]
    assert not load_settings()["phone_enabled"]
    page.tools.toggles[SEND].click()
    assert SEND in json.loads(page.get_settings()["disabled_tools"])
    device.send_text.assert_not_called()


async def test_text_engine_has_one_preview_no_inbox_and_private_activity(qapp, device):
    save_settings(SETTINGS)
    engine = Engine()
    started, finished = [], []
    engine.tool_started.connect(started.append)
    engine.tool_finished.connect(finished.append)
    try:
        tools = await engine._setup_tools(SETTINGS)
        names = {tool["name"] for tool in tools.builtin}
        assert SEND in SESSION_TOOLS and SEND in names
        assert "whatsapp_find_contact" in names
        assert "telephony_call" not in names and "whatsapp_send_message" not in names
        assert any("send_message" in line and "WhatsApp" in line for line in describe_tools(tools))
        assert "send_message" in engine._compose_session_prompt(SETTINGS)
        ctx = ToolCallContext(room_id=engine._room_id, channel_id="ai", tool_call_id="out")
        engine._tool_intents["out"] = TEXT
        with tool_turn_context(room_id=engine._room_id, call=ctx):
            task = asyncio.create_task(
                engine._handle_tool_call(SEND, {"contact": "Chloe", "message": TEXT})
            )
        box = await dialog_for(qapp, task)
        preview = box.findChild(QPlainTextEdit, "message_preview")
        assert preview.isReadOnly() and preview.toPlainText() == TEXT
        assert box.findChild(QLabel, "phone_service").text() == device.label
        assert box.findChild(QLabel, "phone_action").text() == "Send"
        buttons = box.findChildren(QPushButton, "phone_destination")
        assert len(buttons) == 2 and buttons[1].accessibleName() == f"Send Chloé B {NUMBER}"
        device.load_contacts.assert_awaited_once()
        device.send_text.assert_not_called()
        buttons[1].click()
        result = json.loads(await task)
        assert result["service"] == "whatsapp" and result["status"] == "accepted"
        assert result["owner_approved"] and not result["delivery_confirmed"]
        assert not qapp.activeModalWidget()
        device.send_text.assert_awaited_once()
        assert device.send_text.await_args.args == (NUMBER, TEXT)
        assert device.send_text.await_args.kwargs["can_send"]()
        assert started[0].arguments_json == "{}" and not started[0].intent
        assert finished[0].status == "completed"
        for private in [NUMBER, "Chlo", "private-id", "2222"]:
            assert private not in str((started, finished, result))
        device._start_text.assert_not_called()
        device.connect.assert_not_called()
    finally:
        await engine._cleanup()


@pytest.mark.parametrize("mode", ["auto", "joined", "off", "disabled", "unlinked"])
async def test_unavailable_contexts_do_not_advertise_send(qapp, device, mode):
    engine = Engine()
    settings = dict(SETTINGS)
    if mode == "joined":
        engine._call_apps = ["conference"]
    elif mode == "auto":
        engine._event_started = True
    elif mode == "off":
        settings[WHATSAPP_MESSAGES] = False
    elif mode == "disabled":
        settings["disabled_tools"] = json.dumps([SEND])
    else:
        device.label = None
    try:
        tools = await engine._setup_tools(settings)
        assert SEND not in {tool["name"] for tool in tools.builtin}
        device.send_text.assert_not_called()
    finally:
        await engine._cleanup()


async def test_explicit_number_skips_directory_and_cancel_is_final(phone, device, qapp):
    args = {"phone_number": NUMBER, "service": "whatsapp", "message": TEXT}
    task = asyncio.create_task(invoke(phone, **args))
    dialog = await dialog_for(qapp, task)
    assert dialog.request.fixed.number == NUMBER and not dialog.request.sources
    dialog.reject()
    with pytest.raises(ToolRefusedError, match="declined"):
        await task
    with pytest.raises(ToolRefusedError, match="already"):
        await invoke(phone, **args)
    device.load_contacts.assert_not_called()
    device.send_text.assert_not_called()


@pytest.mark.parametrize("service", [None, "whatsapp", "sms"])
async def test_second_backend_and_explicit_choice_never_fall_back(phone, device, qapp, service):
    deliver = AsyncMock(return_value=SendStatus.REJECTED)
    phone.messages.backends["sms"] = MessageBackend("SMS", "SMS · test", lambda: True, deliver)
    spec = next(item for item in phone.definitions() if item["name"] == SEND)
    assert spec["parameters"]["properties"]["service"]["enum"] == ["whatsapp", "sms", None]
    assert "2222" not in str(spec)
    args = {"message": TEXT, "phone_number": NUMBER, "service": service}
    task = asyncio.create_task(invoke(phone, **args))
    kind = "phone_route" if service is None else "phone_destination"
    box = await dialog_for(qapp, task, kind)
    buttons = box.findChildren(QPushButton, kind)
    if service is None:
        assert [button.text() for button in buttons] == ["Send via WhatsApp", "Send via SMS"]
    else:
        assert len(buttons) == 1 and box.request.routes == (service,)
    buttons[-1].click()
    result = await task
    if service == "whatsapp":
        assert result["status"] == "accepted"
        device.send_text.assert_awaited_once()
        deliver.assert_not_called()
    else:
        assert result["status"] == "rejected" and result["error"]
        deliver.assert_awaited_once()
        device.send_text.assert_not_called()
    with pytest.raises(ToolRefusedError, match="already"):
        await invoke(phone, **args)


@pytest.mark.parametrize(
    "arguments",
    [
        {"contact": "Chloe", "message": "   "},
        {"phone_number": "101", "message": TEXT},
        {"contact": "777@lid", "message": TEXT},
        {"contact": "Chloe", "phone_number": NUMBER, "message": TEXT},
        {"phone_number": NUMBER, "message": TEXT, "service": "sip"},
        {"phone_number": NUMBER, "message": "a" * 4097},
        {"phone_number": NUMBER, "message": "a\x00b"},
        {"phone_number": NUMBER, "message": TEXT, "approved": True},
        {"message": TEXT},
    ],
)
async def test_invalid_requests_never_prompt_or_send(phone, device, monkeypatch, arguments):
    confirm = AsyncMock()
    monkeypatch.setattr(phone_tools, "confirm", confirm)
    with pytest.raises(ToolRefusedError):
        await invoke(phone, **arguments)
    confirm.assert_not_called()
    device.send_text.assert_not_called()


@pytest.mark.parametrize("permission", ["whatsapp_enabled", WHATSAPP_MESSAGES])
async def test_revoke_at_click_and_during_reconnect(phone, monkeypatch, device, permission):
    async def confirm(request):
        save_settings({permission: False})
        return PhoneChoice(request.fixed)

    args = {"phone_number": NUMBER, "message": TEXT}
    monkeypatch.setattr(phone_tools, "confirm", confirm)
    with pytest.raises(ToolRefusedError, match="ended"):
        await invoke(phone, **args)
    device.send_text.assert_not_called()

    async def reconnect(number, text, *, can_send):
        assert can_send()
        save_settings({"disabled_tools": json.dumps([SEND])})
        assert not can_send()
        return ProviderResult(success=False, error="access_ended")

    save_settings({**SETTINGS, "whatsapp_enabled": True})
    monkeypatch.setattr(
        phone_tools, "confirm", AsyncMock(side_effect=lambda r: PhoneChoice(r.fixed))
    )
    device.send_text.side_effect = reconnect
    result = await invoke(phone, request="second", **args)
    assert result["status"] == "access_ended" and result["error"]


async def test_missing_ack_or_provider_exception_never_looks_successful(
    phone, device, monkeypatch
):
    monkeypatch.setattr(
        phone_tools, "confirm", AsyncMock(side_effect=lambda r: PhoneChoice(r.fixed))
    )
    device.send_text.side_effect = [
        ProviderResult(success=False, error="whatsapp_unconfirmed"),
        RuntimeError(f"{TEXT} {NUMBER}"),
        ProviderResult(success=True),
    ]
    for i in range(3):
        result = await invoke(phone, request=str(i), phone_number=NUMBER, message=TEXT)
        assert result["status"] == "unconfirmed" and result["error"]
        assert TEXT not in str(result) and NUMBER not in str(result)
    assert device.send_text.await_count == 3


async def test_shutdown_cancels_a_pending_approval(phone, device, qapp):
    task = asyncio.create_task(invoke(phone, phone_number=NUMBER, message=TEXT))
    await dialog_for(qapp, task)
    await phone.close()
    with pytest.raises(asyncio.CancelledError):
        await task
    device.send_text.assert_not_called()
    assert not qapp.activeModalWidget()


async def test_another_service_works_alone_without_whatsapp(qapp, monkeypatch):
    deliver = AsyncMock(return_value=SendStatus.ACCEPTED)
    backend = MessageBackend("SMS", "SMS · test", lambda: True, deliver)
    monkeypatch.setitem(SERVICES, "sms", MessageService("sms_enabled", lambda phone: backend))
    monkeypatch.setattr(phone_tools, "whatsapp_device", Mock(side_effect=AssertionError))
    settings = {"sms_enabled": True, "phone_contacts": SETTINGS["phone_contacts"]}
    engine = Engine()
    try:
        tools = await engine._setup_tools(settings)
        names = {t["name"] for t in tools.builtin}
        assert SEND in names and "whatsapp_find_contact" not in names
        assert "send_message" in engine._compose_session_prompt(settings)
        assert engine._clients.phone.messages.definition["parameters"]["properties"]["service"][
            "enum"
        ] == ["sms", None]
        task = asyncio.create_task(invoke(engine._clients.phone, contact="Marie", message=TEXT))
        dialog = await dialog_for(qapp, task)
        assert dialog.request.service == backend.account
        dialog.findChild(QPushButton, "phone_destination").click()
        assert (await task)["service"] == "sms"
        deliver.assert_awaited_once()
        assert deliver.await_args.args[:2] == (NUMBER, TEXT)
        phone_tools.whatsapp_device.assert_not_called()
    finally:
        await engine._cleanup()


async def test_private_lookup_reference_stays_with_its_actor(phone, device, qapp):
    search = asyncio.create_task(invoke(phone, tool="whatsapp_find_contact", query="Chloé"))
    dialog = await dialog_for(qapp, search)
    dialog.findChildren(QPushButton, "phone_destination")[1].click()
    reference = (await search)["contact"]
    with pytest.raises(ToolRefusedError, match="reference"):
        await invoke(phone, actor="someone-else", contact=reference, message=TEXT)
    task = asyncio.create_task(invoke(phone, contact=reference, message=TEXT))
    dialog = await dialog_for(qapp, task)
    assert dialog.request.fixed.number == NUMBER
    device.send_text.assert_not_called()
    dialog.findChild(QPushButton, "phone_destination").click()
    assert (await task)["status"] == "accepted"
    device.send_text.assert_awaited_once()
    device.load_contacts.assert_awaited_once()


async def test_shutdown_cancels_an_outstanding_send(phone, device, monkeypatch):
    started = asyncio.Event()

    async def waiting(number, text, *, can_send):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(
        phone_tools, "confirm", AsyncMock(side_effect=lambda r: PhoneChoice(r.fixed))
    )
    device.send_text.side_effect = waiting
    task = asyncio.create_task(invoke(phone, phone_number=NUMBER, message=TEXT))
    await asyncio.wait_for(started.wait(), timeout=2)
    with pytest.raises(ToolRefusedError, match="in progress"):
        await invoke(phone, request="another", phone_number=NUMBER, message=TEXT)
    await phone.close()
    with pytest.raises(asyncio.CancelledError):
        await task
    device.send_text.assert_awaited_once()


async def test_linked_provider_opens_only_one_outgoing_session(qapp, tmp_path, monkeypatch):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    account = "15550002222"
    (tmp_path / "account").write_text(account)
    (tmp_path / "device.db").touch()
    linked = storage.WhatsAppDevice(tmp_path, device_name="RoomKit Assistant")
    session = Mock(state="ready", account=account, finished=True)
    session.send_text_once.return_value.poll.return_value = ("acknowledged", "private-id")
    connect = Mock(return_value=session)
    monkeypatch.setattr(storage, "Session", connect)
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: linked)
    save_settings(SETTINGS)
    engine = Mock(_room_id="room", in_call=False)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())
    try:
        task = asyncio.create_task(invoke(phone, phone_number=NUMBER, message=TEXT))
        dialog = await dialog_for(qapp, task)
        connect.assert_not_called()
        dialog.findChild(QPushButton, "phone_destination").click()
        result = await task
        assert result["status"] == "accepted" and not result["delivery_confirmed"]
        connect.assert_called_once_with(tmp_path, account, device_name="RoomKit Assistant")
        session.send_text_once.assert_called_once_with(NUMBER, TEXT)
        session.read_text.assert_not_called()
        session.close.assert_called_once()
    finally:
        await phone.close()


async def test_calls_and_messages_keep_independent_permissions(qapp, device, monkeypatch):
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    settings = dict(SETTINGS, phone_enabled=True, phone_whatsapp_enabled=True)
    save_settings(settings)
    open_device = Mock(return_value=device)
    monkeypatch.setattr(phone_tools, "whatsapp_device", open_device)
    engine = Mock(_room_id="room", in_call=False)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, settings, frozenset())
    try:
        open_device.assert_called_once()
        assert phone.allowed("telephony_call") and phone.allowed(SEND)
        save_settings({WHATSAPP_MESSAGES: False})
        assert phone.allowed("telephony_call") and not phone.allowed(SEND)
        assert phone.allowed("whatsapp_find_contact")
        save_settings({WHATSAPP_MESSAGES: True, "phone_enabled": False})
        assert not phone.allowed("telephony_call") and phone.allowed(SEND)
        assert phone.allowed("whatsapp_find_contact")
        save_settings({WHATSAPP_MESSAGES: False})
        assert not phone.allowed("whatsapp_find_contact")
        device.send_text.assert_not_called()
    finally:
        await phone.close()
