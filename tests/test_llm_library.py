"""Settings for local LLMs: the LLMs tab of Models & components, the GGUF
field every LLM picker shares, and the Hugging Face token."""

from __future__ import annotations

import asyncio
import hashlib
import os
import threading
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from roomkit_assistant import gguf_models as hub
from roomkit_assistant.settings import _DEFAULTS
from roomkit_assistant.widgets.settings import llm_fields
from roomkit_assistant.widgets.settings.controls import FeedbackLabel
from roomkit_assistant.widgets.settings.llm_library_page import LLMLibrary, model_id
from roomkit_assistant.widgets.settings.model_jobs import ModelDownloads
from roomkit_assistant.widgets.settings.providers_page import ProvidersPage
from roomkit_assistant.widgets.settings.text_chat_setup import TextChatSetup

COMMIT = "c" * 40
SIXTEEN = hub.Machine(16 * hub.GiB, int(16 * hub.GiB * 2 / 3), unified=True)
QWEN4B = "unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M"


def _download_into_cache(reference: str, data: bytes = b"gguf") -> Path:
    """A model in the cache, as a finished download leaves it."""
    repo, _, quant = reference.partition(":")
    root = hub.repo_dir(repo, hub.hub_cache())
    blob = root / "blobs" / hashlib.sha256(data).hexdigest()
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(data)
    link = root / "snapshots" / COMMIT / f"{repo.split('/')[1].removesuffix('-GGUF')}-{quant}.gguf"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(os.path.relpath(blob, link.parent))
    (root / "refs").mkdir(exist_ok=True)
    (root / "refs" / "main").write_text(COMMIT)
    return link


async def _until(done, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not done() and loop.time() < deadline:
        await asyncio.sleep(0.01)
    assert done(), "the expected state never came"


@pytest.fixture
def world(qapp, monkeypatch):
    runner = ModelDownloads(qapp)
    monkeypatch.setattr(qapp, "_roomkit_model_downloads", runner, raising=False)
    monkeypatch.setattr(hub, "machine", lambda: SIXTEEN)
    llm_fields._machine.cache_clear()
    widgets: list = []

    def open_widget(factory, *args):
        widget = factory(*args)
        widgets.append(widget)
        return widget

    yield runner, open_widget
    for widget in widgets:
        if shiboken6.isValid(widget):
            shiboken6.delete(widget)
    llm_fields._machine.cache_clear()
    shiboken6.delete(runner)


class FakeHub:
    """Hugging Face as the tab sees it: a search, a repository."""

    tokens: list[str] = []
    models: list[hub.HubModel] = []
    info: hub.RepoInfo | None = None
    error: Exception | None = None

    def __init__(self, token: str = "") -> None:
        FakeHub.tokens.append(token)

    async def search(self, query, *, max_params=0, limit=20):
        if FakeHub.error is not None:
            raise FakeHub.error
        return list(FakeHub.models)

    async def repo(self, repo):
        assert FakeHub.info is not None
        return FakeHub.info


@pytest.fixture
def fake_hub(monkeypatch):
    FakeHub.tokens, FakeHub.models, FakeHub.info, FakeHub.error = [], [], None, None
    monkeypatch.setattr(hub, "HubClient", FakeHub)
    return FakeHub


def _quant(repo: str, label: str, size: int) -> hub.GGUFFile:
    part = hub.GGUFPart(f"M-{label}.gguf", size, "0" * 64)
    return hub.GGUFFile(repo, label, (part,))


def test_recommended_models_say_whether_they_fit_this_computer(world):
    _runner, open_widget = world
    page = open_widget(LLMLibrary, {})
    badges = {
        page.rows[model_id(rec.reference)].model.name: page.rows[
            model_id(rec.reference)
        ].badge.text()
        for rec in hub.RECOMMENDED
    }
    assert badges["Qwen3 4B Instruct 2507"] == "Runs well here"
    assert badges["gpt-oss 20B"] == "Too big for this computer"
    # A warning only: it can still be downloaded.
    row = page.rows[model_id("ggml-org/gpt-oss-20b-GGUF:MXFP4")]
    assert not row.action_btn.isHidden()
    page.views.setCurrentIndex(1)
    assert page.local_empty.isVisibleTo(page)


def test_a_downloaded_model_is_listed_and_deleted_from_this_computer(world, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    runner, open_widget = world
    _download_into_cache(QWEN4B)
    page = open_widget(LLMLibrary, {})
    page.views.setCurrentIndex(1)
    recommended = page.rows[model_id(QWEN4B)]
    assert recommended.phase == "downloaded"
    local = page.local_rows[model_id(QWEN4B)]
    assert local.model.name == "Qwen3-4B-Instruct-2507-Q4_K_M"
    assert not page.local_empty.isVisibleTo(page)

    local.delete_btn.click()
    assert hub.cached(QWEN4B) is None
    assert recommended.phase == "available"
    assert not page.local_rows
    assert page.local_empty.isVisibleTo(page)


async def test_search_shows_the_latest_answer_only(world, fake_hub):
    _runner, open_widget = world
    page = open_widget(LLMLibrary, {"huggingface_token": "hf_saved"})
    fake_hub.models = [hub.HubModel("acme/Small-GGUF", 3_000_000_000, 4200, False, True)]
    page._seq = 2
    await page.run_search("small", 0, 1)  # an older search, answering late
    assert page.results == []
    await page.run_search("small", 0, 2)
    assert [r.model.repo for r in page.results] == ["acme/Small-GGUF"]
    texts = [child.text() for child in page.results[0].findChildren(QLabel)]
    assert "3B parameters · 4k downloads · tool calls" in texts
    assert fake_hub.tokens == ["hf_saved", "hf_saved"]

    fake_hub.error = hub.HubError("Hugging Face could not be reached: offline")
    await page.run_search("small", 0, 2)
    assert page.status.text() == "Search failed: Hugging Face could not be reached: offline"


async def test_a_result_downloads_the_size_that_fits_into_the_cache(world, fake_hub, monkeypatch):
    runner, open_widget = world
    repo = "acme/Small-GGUF"
    model = hub.HubModel(repo, 3_000_000_000, 10, False, True)
    fake_hub.info = hub.RepoInfo(
        model,
        COMMIT,
        (
            _quant(repo, "Q2_K", 1_200_000_000),
            _quant(repo, "Q4_K_M", 1_900_000_000),
            _quant(repo, "BF16", 30_000_000_000),
        ),
    )
    page = open_widget(LLMLibrary, {})
    page._render([model])
    result = page.results[0]
    await page.read_sizes(result)
    assert result.selected().quant == "Q4_K_M"
    assert result.quants.itemData(2, Qt.ToolTipRole) == "Too big for this computer"
    gate = threading.Event()
    calls = []

    def fake_download(file, commit, *, token, progress, cancelled):
        calls.append((file.reference, commit, token))
        progress(0, file.size)
        gate.wait(5)
        _download_into_cache(file.reference)

    monkeypatch.setattr(hub, "download", fake_download)
    result.download_btn.click()
    await _until(lambda: not result.cancel_btn.isHidden())
    assert not result.quants.isEnabled()
    gate.set()
    await _until(lambda: model_id(f"{repo}:Q4_K_M") not in runner.states)
    assert calls == [(f"{repo}:Q4_K_M", COMMIT, "")]
    assert result.badge.text() == "Downloaded"
    assert result.download_btn.isHidden()
    assert model_id(f"{repo}:Q4_K_M") in page.local_rows


async def test_cancel_stops_a_download_between_chunks(world, fake_hub, monkeypatch):
    runner, open_widget = world
    rec = hub.RECOMMENDED[0]
    fake_hub.info = hub.RepoInfo(
        hub.HubModel(rec.repo), COMMIT, (_quant(rec.repo, rec.quant, rec.size),)
    )
    stopped = threading.Event()

    def fake_download(file, commit, *, token, progress, cancelled):
        progress(1, file.size)
        assert cancelled.wait(5)
        stopped.set()
        raise hub.DownloadCancelledError(file.reference)

    monkeypatch.setattr(hub, "download", fake_download)
    page = open_widget(LLMLibrary, {})
    row = page.rows[model_id(rec.reference)]
    row.action_btn.click()
    await _until(lambda: row.phase == "downloading")
    assert not row.cancel_btn.isHidden()
    row.cancel_btn.click()
    await _until(lambda: not runner._tasks)
    assert stopped.is_set()
    assert row.phase == "available"
    assert row.cancel_btn.isHidden()


def test_the_gguf_field_offers_downloaded_models_and_warns(world):
    runner, open_widget = world
    _download_into_cache(QWEN4B)
    setup = open_widget(TextChatSetup, {**_DEFAULTS, "text_llm_provider": "llamacpp"})
    gguf = setup.llm.fields["llamacpp_model"]
    assert [gguf.itemText(i) for i in range(gguf.count())] == [QWEN4B]
    assert gguf.text() == ""  # Think · LLM's model, until chosen
    assert "As in Think · LLM" in gguf.placeholderText()
    status = next(w for w in setup.llm._rows["llamacpp"] if isinstance(w, FeedbackLabel))
    # Think · LLM's model, the default one, is downloaded.
    assert status.text() == "Downloaded · 0.00 GB · Runs well here"

    gguf.setCurrentIndex(0)
    assert setup.llm.get_settings()["text_llamacpp_model"] == QWEN4B
    gguf.setText("LiquidAI/LFM2.5-2.6B-GGUF:Q4_K_M")
    assert status.text() == "Not downloaded yet (1.67 GB) · Runs well here"

    gguf.setText("unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF:Q4_K_M")
    assert status.text().startswith("Not downloaded yet (19 GB) · Too big for this computer")
    gguf.setText("/no/such/model.gguf")
    assert status.text() == "No file at this path."

    # A download finished elsewhere: the list follows, the text stays.
    other = "acme/Small-GGUF:Q8_0"
    _download_into_cache(other)
    runner.changed.emit(model_id(other))
    assert gguf.count() == 2
    assert gguf.text() == "/no/such/model.gguf"


def test_hugging_face_is_a_local_provider_with_an_optional_token(qapp):
    page = ProvidersPage({**_DEFAULTS, "huggingface_token": ""})
    try:
        card = page.cards["huggingface_token"]
        assert card.parent() is page.local.card
        assert card.status.text() == "Token optional"
        field = page.fields["huggingface_token"]
        assert field.placeholderText() == "Optional access token"
        field.setText(" hf_abc ")
        assert card.status.text() == "Token added"
        assert page.get_settings()["huggingface_token"] == "hf_abc"
    finally:
        shiboken6.delete(page)


def test_keys_kept_outside_the_keychain_are_said_to_be(qapp):
    from roomkit_assistant.secret_store import SecretStore, set_secret_store_for_tests

    class Keychain:
        def get_password(self, service, account):
            return None

    page = ProvidersPage(dict(_DEFAULTS))  # the tests' store has no keyring
    try:
        assert "unencrypted" in page.storage_note.text()
        assert "API keys" in page.storage_note.text()
        assert "ChatGPT sign-in uses separate storage" in page.storage_note.text()
        assert page.storage_note.toolTip() == "keyring package is unavailable"
        set_secret_store_for_tests(SecretStore(keyring_backend=Keychain()))
        page.refresh()
        assert page.storage_note.text() == ""
    finally:
        shiboken6.delete(page)


def test_keys_the_keychain_refused_are_said_to_be_kept(qapp):
    from roomkit_assistant.secret_store import SecretStore, set_secret_store_for_tests

    class Refusing:
        def get_password(self, service, account):
            raise RuntimeError("User canceled the operation (-128)")

    store = SecretStore(keyring_backend=Refusing())
    set_secret_store_for_tests(store)
    store.get_secret("settings:openai_api_key")
    page = ProvidersPage(dict(_DEFAULTS))
    try:
        assert "They are kept" in page.storage_note.text()
    finally:
        shiboken6.delete(page)


@pytest.fixture
def mirai_registry(monkeypatch):
    from roomkit_assistant import mirai_models as mirai
    from roomkit_assistant.widgets.settings import mirai_store

    model = mirai.Checkpoint(
        "trymirai/Chat-M", "rev-a", 1000, "M", False, 4096, frozenset({"vision", "tools"})
    )

    async def read():
        return (model,)

    monkeypatch.setattr(mirai_store, "unavailable_reason", lambda _: None)
    monkeypatch.setattr(mirai, "catalogue", read)
    return model


def test_mirai_updates_only_reach_open_settings(world, mirai_registry):
    runner, open_widget = world
    model = mirai_registry
    runner.mirai.models = (model,)
    settings = {**_DEFAULTS, "text_llm_provider": "uzu", "text_uzu_model": model.id}
    closed = open_widget(TextChatSetup, settings)
    current = open_widget(TextChatSetup, settings)
    # Python can still hold the old page when Qt has destroyed its widgets.
    shiboken6.delete(closed)
    runner.mirai.set_installed(model.key, True)
    assert current.llm.uzu.count() == 1
    assert "Installed" in current.llm.uzu_status.text()


async def test_agent_can_choose_installed_uzu_models_before_opening_library(
    world, monkeypatch, mirai_registry
):
    from dataclasses import replace

    from roomkit_assistant import mirai_models as mirai
    from roomkit_assistant.agent_profiles import AgentProfile
    from roomkit_assistant.widgets.settings.agent_text_model import AgentTextModel

    runner, open_widget = world
    first = replace(mirai_registry, id=mirai.DEFAULT_MODEL, installed=True)
    second = replace(mirai_registry, id="trymirai/Qwen4-35B-A3B-M", installed=True)
    installed = [first, second]

    async def catalogue():
        return (*installed, mirai_registry)

    monkeypatch.setattr(mirai, "catalogue", catalogue)
    editor = open_widget(AgentTextModel, {**_DEFAULTS, "text_uzu_model": first.id})
    editor.show_profile(AgentProfile(id="a" * 32, name="Jack"))
    assert runner.mirai.loading is None
    editor.provider.setCurrentIndex(editor.provider.findData("uzu"))
    assert runner.mirai.loading is not None
    await runner.mirai.loading
    assert [editor.model.itemText(i) for i in range(editor.model.count())] == [first.id, second.id]
    assert editor.values()["text_model"] == editor.model.currentText() == first.id
    editor.model.setCurrentIndex(1)
    assert editor.values()["text_model"] == second.id
    installed.remove(first)
    editor.list_models.click()
    await runner.mirai.loading
    assert editor.model.count() == 1
    assert editor.values()["text_model"] == editor.model.currentText() == second.id


async def test_agent_can_retry_mirai_after_an_error_without_losing_a_pinned_id(
    world, monkeypatch, mirai_registry
):
    from roomkit_assistant import mirai_models as mirai
    from roomkit_assistant.agent_profiles import AgentProfile
    from roomkit_assistant.widgets.settings.agent_text_model import AgentTextModel

    async def offline():
        raise OSError("offline")

    runner, open_widget = world
    editor = open_widget(AgentTextModel, _DEFAULTS)
    profile = AgentProfile(id="a" * 32, name="Jack", text_provider="uzu", text_model="saved-id")
    with monkeypatch.context() as patch:
        patch.setattr(mirai, "catalogue", offline)
        editor.show_profile(profile)
        assert not editor.list_models.isEnabled()
        await runner.mirai.loading
    assert "offline" in editor.note.text() and editor.list_models.isEnabled()
    editor.list_models.click()
    await runner.mirai.loading
    assert "No Mirai models installed" in editor.note.text()
    assert editor.values()["text_model"] == editor.model.currentText() == profile.text_model


async def test_mirai_transfer_survives_settings_and_requires_explicit_assignment(
    world, monkeypatch, mirai_registry
):
    from roomkit_assistant import mirai_models as mirai

    runner, open_widget = world
    model = mirai_registry
    gate = asyncio.Event()
    attempts = []

    async def install(selected, progress):
        attempts.append(selected.key)
        progress(450, 1000)
        await gate.wait()
        progress(1000, 1000)

    monkeypatch.setattr(mirai, "install", install)
    page = open_widget(LLMLibrary, {})
    assert runner.mirai.loading is None
    page.browse("mirai")
    await runner.mirai.loading
    row = page.mirai_rows[model.key]
    page.mirai_search.setText("absent")
    assert row.isHidden()
    page.mirai_search.setText("vision chat")
    assert not row.isHidden()
    row.action_btn.click()
    await _until(lambda: runner.states[model.key].percent == 45)
    shiboken6.delete(page)
    page = open_widget(LLMLibrary, {})
    page.views.setCurrentIndex(2)
    assert page.views.tabText(2) == "Downloads (1)"
    transfer = page.transfers.rows[model.key]
    assert transfer.progress.value() == 45
    transfer.action.click()
    await _until(lambda: transfer.action.text() == "Resume")
    transfer.action.click()
    await _until(lambda: len(attempts) == 2)
    gate.set()
    await _until(lambda: transfer.action.text() == "Dismiss")
    assert attempts == [model.key, model.key]
    page.views.setCurrentIndex(1)
    chosen = []
    page.use_requested.connect(lambda *args: chosen.append(args))
    row = page.mirai_rows[model.key]
    assert row.phase == "downloaded" and not row.isHidden()
    assert not chosen
    menu = row.use_btn.menu()
    assert len(menu.actions()) == 4
    menu.actions()[0].trigger()
    assert chosen == [("text", "uzu", model.id)]


async def test_mirai_removal_protects_roles_and_sessions(world, monkeypatch, mirai_registry):
    from PySide6.QtWidgets import QMessageBox

    from roomkit_assistant import mirai_models as mirai
    from roomkit_assistant.providers import uzu

    runner, open_widget = world
    model = mirai_registry
    page = open_widget(LLMLibrary, {})
    page.views.setCurrentIndex(1)
    await runner.mirai.loading
    page.pending = lambda: {"text_llm_provider": "uzu", "text_uzu_model": model.id}
    runner.mirai.set_installed(model.key, True)
    row = page.mirai_rows[model.key]
    messages, removed = [], []

    async def remove(selected):
        removed.append(selected.key)

    monkeypatch.setattr(mirai, "remove", remove)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
    assert "Written tasks" in row.roles.text()
    row.delete_btn.click()
    assert "Text chat" in messages[-1] and "Written tasks" in messages[-1]
    page.pending = dict
    monkeypatch.setattr(uzu, "in_use", lambda _: True)
    row.delete_btn.click()
    assert "still loaded" in messages[-1]
    monkeypatch.setattr(uzu, "in_use", lambda _: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    row.delete_btn.click()
    assert not runner.removals
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    row.delete_btn.click()
    await _until(lambda: not runner.removals)
    assert removed == [model.key]
    assert page.mirai_rows[model.key].isHidden()


async def test_mirai_registry_failure_leaves_hugging_face_usable(
    world, monkeypatch, mirai_registry
):
    from roomkit_assistant import mirai_models as mirai

    async def fail():
        raise OSError("offline")

    monkeypatch.setattr(mirai, "catalogue", fail)
    runner, open_widget = world
    page = open_widget(LLMLibrary, {})
    page.browse("mirai")
    await runner.mirai.loading
    assert "offline" in page.mirai_status.text()
    page.browse("hf")
    assert not page.recommended.isHidden()
    assert page.mirai_section.isHidden()


def test_library_applies_only_requested_role_in_pending_settings(world, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from roomkit_assistant.widgets.settings.panel import SettingsPanel

    _, open_widget = world
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    panel = open_widget(SettingsPanel)
    models = panel.page("models").llms
    panel.page("providers").fields["huggingface_token"].setText("hf_pending")
    for role, field, key in (
        ("text", "text_uzu_model", "text_llm_provider"),
        ("task", "task_uzu_model", "task_llm_provider"),
        ("conversation", "vc_uzu_model", "vc_llm_provider"),
        ("background", "vc_background_uzu_model", "vc_background_model"),
    ):
        models.use_requested.emit(role, "uzu", f"trymirai/{role}")
        current = panel.page("conversation").get_settings()
        assert current[key] == "uzu"
        assert current[field] == f"trymirai/{role}"
        assert current["text_uzu_model"] == "trymirai/text"
        assert panel._huggingface_token() == "hf_pending"
    assert current["vc_background"]


def test_installed_gguf_uses_the_selected_snapshot_and_shows_inherited_roles(world):
    _, open_widget = world
    file = _download_into_cache(QWEN4B)
    page = open_widget(LLMLibrary, {"vc_llm_provider": "llamacpp", "vc_llamacpp_model": QWEN4B})
    page.views.setCurrentIndex(1)
    row = page.local_rows[model_id(QWEN4B)]
    assert "Voice Channel" in row.roles.text()
    assert "Text chat" in row.roles.text()
    assert "Written tasks" in row.roles.text()
    assert "Voice delegation" not in row.roles.text()
    menu = row.use_btn.menu()
    menu.aboutToShow.emit()
    assert "Written tasks" in menu.actions()[0].text()
    selected = []
    page.use_requested.connect(lambda *args: selected.append(args))
    menu.actions()[0].trigger()
    assert selected == [("text", "llamacpp", str(file))]
    second = file.with_name("another-Q4_K_M.gguf")
    second.write_bytes(b"other")
    page.refresh()
    assert len(page.local_rows) == 2
    assert page.rows[model_id(QWEN4B)].action_btn.isHidden()
    assert "Several files" in llm_fields.gguf_status(QWEN4B, 8192)[0]
    page.local_rows[model_id(str(second))].use_btn.menu().actions()[2].trigger()
    assert selected[-1] == ("task", "llamacpp", str(second))


async def test_mirai_cancel_before_first_loop_tick_can_be_retried(world, mirai_registry):
    runner, open_widget = world
    page = open_widget(LLMLibrary, {})
    page.browse("mirai")
    await runner.mirai.loading
    row = page.mirai_rows[mirai_registry.key]
    row.action_btn.click()
    runner.cancel(mirai_registry.key)
    await _until(lambda: mirai_registry.key not in runner.states)
    assert runner.transfers[mirai_registry.key].state.phase == "cancelled"
    assert not row.action_btn.isHidden()
