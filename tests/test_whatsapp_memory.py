"""Dedicated WhatsApp owner memory and temporary reactions with synthetic devices."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMessageBox
from roomkit.models import ProviderResult
from roomkit.providers.ai.mock import MockAIProvider
from test_secret_store import _FakeKeyring
from test_whatsapp_access import MATCHA, OTHER, OWNER, message, verified
from test_whatsapp_accounts import make_device, open_page
from test_whatsapp_chat import until
from test_whatsapp_groups import jpeg
from test_whatsapp_owner_chat import MediaSource, opt_in

from roomkit_assistant import (
    paths,
    phone_tools,
    whatsapp_activity,
    whatsapp_media,
    whatsapp_replies,
)
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_memory as memory
from roomkit_assistant.secret_store import SecretStore, set_secret_store_for_tests
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot


class Source(MediaSource):
    async def react_to_private(self, original, emoji):
        raise AssertionError("Unexpected reaction")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    backend = _FakeKeyring()
    set_secret_store_for_tests(SecretStore(keyring_backend=backend))
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(chat, "source_type", lambda: Source)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "")
    monkeypatch.setattr(whatsapp_activity, "_EYES_SECONDS", 0.015)
    model = MockAIProvider(responses=["Private answer"], vision=True)
    model.close = AsyncMock()
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
    bot = make_device(tmp_path / "bot", MATCHA)
    human = make_device(tmp_path / "personal", OWNER[1:])
    devices = {Slot.PRIMARY: bot, Slot.SECOND: human}
    monkeypatch.setattr(phone_tools, "linked_device", devices.__getitem__)
    role = verified(bot)
    svc = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: svc)

    def configure(slot=Slot.PRIMARY, **options):
        devices.update({slot: bot, slot.other: human})
        save_settings(
            {
                "whatsapp_enabled": True,
                "text_llm_provider": "openai",
                "vc_stt_provider": "deepgram",
                **slot.store(
                    {
                        access.SETTING: role.model_dump_json(),
                        access.OWNER_CHAT: opt_in(role, **options),
                    }
                ),
                **slot.other.store(
                    {
                        access.SETTING: access.Access(
                            account=chat.account_key(human), role="personal"
                        ).model_dump_json()
                    }
                ),
            }
        )

    return SimpleNamespace(
        service=svc, backend=backend, bot=bot, role=role, model=model, configure=configure
    )


@pytest.fixture
async def active(setup):
    setup.configure(remember=True, photos=True, voice_notes=True)
    service = setup.service
    service.start()
    try:
        await until(lambda: service.listening_to_owner)
        yield setup
    finally:
        await service.stop()


async def restart(service):
    await service.stop()
    service.start()
    await until(lambda: service.listening_to_owner)


async def test_encrypted_snapshot_restores_text_photo_voice_and_no_download(active, monkeypatch):
    service, source = active.service, active.bot.source
    source.download_private_media.side_effect = [jpeg(), bytes(3200)]
    stt = SimpleNamespace(
        transcribe=AsyncMock(return_value=SimpleNamespace(text="Private transcript")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(whatsapp_media, "_recognizer", lambda _: stt)
    await source.receive(message("Private conversation"))
    await source.receive(message("Private caption", mid="photo", private_media="photo"))
    await source.receive(message("", mid="voice", private_media="voice"))
    assert not service.memory_problem
    path = memory._path(Slot.PRIMARY)
    contents = path.read_bytes()
    assert all(token not in contents for token in (b"Private", b"data:image", OWNER.encode()))
    assert not path.stat().st_mode & 0o077
    await service.stop()
    # Use a new listener instance, just as after restarting the app.
    fresh = chat.WhatsAppChat()
    fresh.start()
    try:
        await until(lambda: fresh.listening_to_owner)
        assert not fresh.memory_problem
        await active.bot.source.receive(message("What did I send?", mid="next"))
        messages = active.model.calls[-1].messages
        assert [m.content for m in messages[:2]] == ["Private conversation", "Private answer"]
        assert messages[2].content[0].text == "Private caption"
        assert messages[2].content[1].url.startswith("data:image/")
        assert messages[4].content == "Private transcript"
        assert messages[-1].content == "What did I send?"
        active.bot.source.download_private_media.assert_not_awaited()
    finally:
        await fresh.stop()


@pytest.mark.parametrize("slot", list(Slot))
async def test_controls_and_clear_are_per_account(qtbot, setup, monkeypatch, slot):
    setup.configure(slot)
    page = open_page(qtbot)
    ui = page.communications
    ui.reveal_search_target("communications.access.private_chat.toggle")
    options = ui.access.private_chat
    assert options.thinking_reaction.isChecked() and not options.remember.isChecked()
    options.remember.click()
    options.thinking_reaction.click()
    save_settings(ui.get_settings())
    policy = access.OwnerChat.read(slot.read(access.OWNER_CHAT), setup.role)
    assert policy.remember and not policy.thinking_reaction
    assert slot.other.read(access.OWNER_CHAT) == "{}"
    service = setup.service.for_slot(slot)
    setup.service.start()
    try:
        await until(lambda: service.listening_to_owner)
        await setup.bot.source.receive(message("Keep until cleared"))
        path = memory._path(slot)
        assert path.exists() and not memory._path(slot.other).exists()
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel)
        options.clear_memory.click()
        assert path.exists() and service._session.history
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
        options.clear_memory.click()
        assert not path.exists() and not service._session.history
        await setup.bot.source.receive(message("New history", mid="next"))
        assert [m.content for m in setup.model.calls[-1].messages] == ["New history"]
        assert path.exists()
    finally:
        await setup.service.stop()


@pytest.mark.parametrize("change", ["off", "owner", "photos", "unlink", "chat"])
async def test_revoking_saved_memory_removes_snapshot(active, change):
    service = active.service
    await active.bot.source.receive(message("Forget me"))
    path = memory._path(Slot.PRIMARY)
    assert path.is_file()
    if change == "unlink":
        await service.unlink(active.role.account)
    else:
        if change == "owner":
            role = verified(active.bot)
            save_settings(
                {
                    access.SETTING: role.model_dump_json(),
                    access.OWNER_CHAT: opt_in(role, remember=True, photos=True, voice_notes=True),
                }
            )
        elif change == "chat":
            save_settings({access.OWNER_CHAT: "{}"})
        else:
            active.configure(remember=change != "off", photos=change != "photos", voice_notes=True)
        service.apply()
        await asyncio.gather(*service._changes)
    assert not path.exists()
    assert not service._session or not service._session.history


async def test_restart_preserves_only_twelve_acknowledged_exchanges(active, monkeypatch):
    source = active.bot.source
    monkeypatch.setattr(whatsapp_replies, "answer", AsyncMock(return_value="Delivered"))
    for index in range(14):
        await source.receive(message(f"Question {index}", mid=f"in-{index}"))
    source.send_text.return_value = ProviderResult(success=False)
    await source.receive(message("Unconfirmed", mid="failed"))
    await restart(active.service)
    history = active.service._session.history
    assert len(history) == 24
    assert [item.content for item in history if item.role == "user"] == [
        f"Question {index}" for index in range(2, 14)
    ]


async def test_clearing_during_encryption_blocks_late_disk_commit(active, monkeypatch):
    source = active.bot.source
    await source.receive(message("Previous"))
    service = active.service
    encode = memory.Memory._encode
    loop = asyncio.get_running_loop()

    def clear_before_commit(*args):
        data = encode(*args)
        loop.call_soon_threadsafe(service.clear_memory)
        return data

    monkeypatch.setattr(memory.Memory, "_encode", clear_before_commit)
    await source.receive(message("New", mid="new"))
    assert source.send_text.await_count == 2
    assert not service._session.history
    assert not memory._path(Slot.PRIMARY).exists()


async def test_memory_off_never_writes_even_after_chat_restart(setup):
    setup.configure()
    setup.service.start()
    try:
        await until(lambda: setup.service.listening_to_owner)
        await setup.bot.source.receive(message("Temporary"))
        await restart(setup.service)
        assert not setup.service._session.history
        assert not memory._path(Slot.PRIMARY).exists()
        assert not setup.backend.values
    finally:
        await setup.service.stop()


async def test_unreadable_snapshot_and_locked_keyring_do_not_fall_back_or_overwrite(active):
    service = active.service
    await active.bot.source.receive(message("Saved secret"))
    path = memory._path(Slot.PRIMARY)
    original = path.read_bytes()
    active.backend.fail = True
    await restart(service)
    assert service.memory_problem == memory.UNAVAILABLE
    assert not service._session.history
    await active.bot.source.receive(message("Temporary only", mid="locked"))
    assert path.read_bytes() == original
    active.backend.fail = False
    damaged = original[:-1] + bytes([original[-1] ^ 1])
    path.write_bytes(damaged)
    await restart(service)
    assert service.memory_problem == memory.UNAVAILABLE
    await active.bot.source.receive(message("Another message", mid="bad"))
    assert path.read_bytes() == damaged
    assert service.clear_memory()
    await active.bot.source.receive(message("Fresh", mid="fresh"))
    await restart(service)
    assert service._session.history[0].content == "Fresh"


async def test_no_insecure_fallback_on_first_use(setup):
    setup.backend.fail = True
    setup.configure(remember=True)
    setup.service.start()
    try:
        await until(lambda: setup.service.listening_to_owner)
        assert setup.service.memory_problem == memory.UNAVAILABLE
        await setup.bot.source.receive(message("Test"))
        assert not memory._path(Slot.PRIMARY).exists()
        assert not any(key.startswith("room/secrets") for key in QSettings().allKeys())
        setup.bot.source.send_text.assert_awaited_once()
    finally:
        await setup.service.stop()


async def test_clear_during_generation_cannot_repopulate_history(active, monkeypatch):
    service = active.service
    source = active.bot.source
    await source.receive(message("Previous"))
    source.send_text.reset_mock()

    async def clear(*_):
        assert service.clear_memory()
        return "Stale reply"

    monkeypatch.setattr(whatsapp_replies, "answer", clear)
    await source.receive(message("While clearing", mid="next"))
    source.send_text.assert_not_awaited()
    assert not service._session.history
    assert not memory._path(Slot.PRIMARY).exists()


@pytest.mark.parametrize("photo", [False, True])
async def test_thinking_eyes_use_original_private_message_then_clear(active, monkeypatch, photo):
    source = active.bot.source
    source.download_private_media.return_value = jpeg()
    source.react_to_private = AsyncMock(return_value=ProviderResult(success=True))
    source.react_to_self = AsyncMock()
    item = message("Question", **({"private_media": "photo"} if photo else {}))
    await source.receive(message("Unknown", sender=OTHER, raw="34567@lid"))
    source.react_to_private.assert_not_called()

    async def slow(*_):
        await until(lambda: source.react_to_private.await_count == 1)
        return "Done"

    monkeypatch.setattr(whatsapp_replies, "answer", slow)
    await source.receive(item)
    assert source.react_to_private.await_args_list == [call(item, "👀"), call(item, "")]
    source.react_to_self.assert_not_called()
    source.react_to_group.assert_not_called()
    source.send_text.assert_awaited_once_with(OWNER, "Done")


async def test_owner_can_disable_eyes_independently_of_typing(setup, monkeypatch):
    setup.configure(thinking_reaction=False)
    setup.service.start()
    try:
        await until(lambda: setup.service.listening_to_owner)
        source = setup.bot.source
        source.react_to_private = AsyncMock()

        async def slow(*_):
            await asyncio.sleep(0.04)
            return "Done"

        monkeypatch.setattr(whatsapp_replies, "answer", slow)
        await source.receive(message("Slow"))
        source.react_to_private.assert_not_called()
        assert source.send_typing.await_count == 2
    finally:
        await setup.service.stop()
