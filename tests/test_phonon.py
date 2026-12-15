"""Phonon integration without a network, microphone, speaker or real weights."""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import shiboken6

from roomkit_assistant import engine_vc, gguf_models, tts_weights
from roomkit_assistant.engine import Engine
from roomkit_assistant.model_licenses import MODEL_LICENSES
from roomkit_assistant.session_models import _config, _tts_model
from roomkit_assistant.settings import _DEFAULTS, load_settings, save_settings
from roomkit_assistant.tts import is_cached_tts, phonon
from roomkit_assistant.widgets.settings import phonon_fields
from roomkit_assistant.widgets.settings.panel import SettingsPanel
from roomkit_assistant.widgets.settings.voice_setup import VC_TTS_PROVIDERS, VoiceSetup

_FR = "phonon-40m-fr"
_SMALL = "phonon-4.5m-en-9voices"
_EN = "phonon-13.3m-en"


def _settings(key=_FR, voice=""):
    return {"vc_tts_provider": "phonon", "vc_phonon_model": key, "vc_phonon_voice": voice}


@pytest.mark.parametrize("model", phonon.MODELS.values(), ids=lambda m: m.key)
def test_model_voice_prompt_and_download_agree(model):
    s = _settings(model.key)
    tts, rate = phonon.create(s)
    config = _config(tts)
    assert config.language == model.language
    assert config.model == str(model.directory)
    assert config.voice is None
    assert rate == 24000 and config.quant == "q8"
    assert ("French" if model.key == _FR else "English") in engine_vc._voice_note(s)
    assert _tts_model(s, tts)["model"] == model.name
    (weights,) = tts_weights.weights_for(model.key)
    assert weights.repo_id == model.repo and weights.revision == model.revision
    assert ("default-voice.safetensors" in weights.files) == (model.key != _SMALL)
    assert "model.q8.gguf" in weights.files
    assert tts_weights.feature_of(model.key) == "phonon"
    assert MODEL_LICENSES[model.library_id].name == (
        "Apache-2.0" if model.key == "phonon-31m-en" else "CC-BY-NC-4.0"
    )


def test_first_model_follows_french_recognition_and_an_explicit_model_wins():
    assert phonon.selected({"stt_language": "fr-CA"}).key == _FR
    assert phonon.selected({"vc_stt_model": "kroko-streaming-fr"}).key == _FR
    assert phonon.selected({}).key == "phonon-31m-en"
    assert phonon.selected({**_settings(_EN), "stt_language": "fr"}).key == _EN
    with pytest.raises(ValueError, match="supported Phonon"):
        phonon.create(_settings("../../unknown"))


def test_catalog_and_studio_voices_and_the_nine_voice_limit(tmp_path):
    tts, _ = phonon.create(_settings(_FR, "Noémie"))
    assert tts.default_voice == "Noémie"
    path = tmp_path / "private-voice.safetensors"
    path.write_bytes(b"file")
    s = _settings(_EN, str(path))
    tts, _ = phonon.create(s)
    assert _config(tts).voices == {"custom": str(path)}
    assert tts.default_voice == "custom"
    assert str(tmp_path) not in str(_tts_model(s, tts))
    before = phonon.cache_fields(s)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert before != phonon.cache_fields(s)
    with pytest.raises(ValueError, match="nine"):
        phonon.create(_settings(_SMALL, str(path)))
    with pytest.raises(ValueError, match="nine"):
        phonon.create(_settings(_SMALL, "Noémie"))
    small = _settings(_SMALL, "Harper")
    tts, _ = phonon.create(small)
    assert tts.default_voice == "4SZHfMpw-p46Ywgs.ba7a5a45@300"
    assert _tts_model(small, tts)["description"] == "Voice · Harper"
    path.unlink()
    with pytest.raises(ValueError, match="safetensors"):
        phonon.create(s)


async def test_first_session_uses_the_app_token_then_reuses_the_local_provider(qapp, monkeypatch):
    monkeypatch.setattr(phonon, "_prepare_voice", lambda *args: None)
    provider = type(phonon.create(_settings())[0])

    assert is_cached_tts("phonon")
    monkeypatch.setattr("roomkit_assistant.features.require", lambda _: None)
    monkeypatch.setattr(tts_weights, "is_downloaded", lambda _: False)
    fetch = AsyncMock()
    monkeypatch.setattr(tts_weights, "download", fetch)
    monkeypatch.setattr(provider, "warmup", AsyncMock())
    before = os.getenv("HF_TOKEN")
    engine = Engine()
    try:
        s = {**_settings(), "huggingface_token": "test-read-token"}
        first, rate = await engine._build_tts(s, "cpu")
        assert rate == 24000
        assert (await engine._build_tts(s, "cpu"))[0] is first
        fetch.assert_awaited_once_with(_FR, token="test-read-token")
        assert os.getenv("HF_TOKEN") == before
        monkeypatch.setattr(tts_weights, "is_downloaded", lambda _: True)
        second, _ = await engine._build_tts(_settings(_FR, "Noémie"), "cpu")
        third, _ = await engine._build_tts(_settings(_EN), "cpu")
        assert len({id(first), id(second), id(third)}) == 3
        assert fetch.await_count == 1
    finally:
        await engine.shutdown()


def test_cached_speech_weights_are_not_chat_models(tmp_path, monkeypatch):
    pytest.importorskip("huggingface_hub")
    monkeypatch.setattr(tts_weights, "is_available", lambda _: True)
    model = phonon.MODELS[_FR]
    model.directory.mkdir(parents=True)
    for name in model.files:
        (model.directory / name).write_bytes(b"x")
    unrelated = model.directory / "model.safetensors"
    unrelated.write_bytes(b"x")
    assert tts_weights.is_downloaded(_FR)
    assert not gguf_models.cached_models()
    tts_weights.delete(_FR)
    assert unrelated.is_file()
    assert not tts_weights.is_downloaded(_FR)
    assert not any((model.directory / name).exists() for name in model.files)


def test_model_change_resets_voice_and_hides_incompatible_fields(qapp):
    page = VoiceSetup({**_DEFAULTS, **_settings(_FR, "Noémie")})
    try:
        f = page._local.phonon
        assert not f.isHidden()
        assert f.voice.currentText() == "Noémie"
        assert f.voice.isEditable() and not f.browse.isHidden()
        assert page._local.vc_tts_ref_audio.isHidden()
        f.model.setCurrentIndex(f.model.findData(_SMALL))
        assert not f.voice.isEditable() and f.browse.isHidden()
        assert f.voice.count() == 9 and f.voice.currentText() == "Tilly"
        f.voice.setCurrentText("Harper")
        out = page.get_settings()
        assert all(out[k] == v for k, v in _settings(_SMALL, "Harper").items())
        f.model.setCurrentIndex(f.model.findData("phonon-31m-en"))
        assert page.get_settings()["vc_phonon_voice"] == ""
        assert "Apache" in f.terms.text()
        page.vc_tts_provider.setCurrentIndex([v for _, v in VC_TTS_PROVIDERS].index("pocket"))
        assert f.isHidden()
    finally:
        shiboken6.delete(page)


async def test_pending_credentials_reach_phonon_downloads_and_preview(qapp, monkeypatch):
    panel = SettingsPanel()
    try:
        fields = panel.page("conversation").voice._local.phonon
        library = panel.page("models").models
        panel.page("providers").fields["huggingface_token"].setText(" hf_pending ")
        assert fields.token() == "hf_pending"
        download = AsyncMock()
        monkeypatch.setattr(tts_weights, "download", download)
        row = library.rows[phonon.MODELS[_FR].library_id]
        await row.model.download(lambda done, total: None)
        assert download.await_args.kwargs["token"] == "hf_pending"
        assert load_settings()["huggingface_token"] == ""
    finally:
        shiboken6.delete(panel)


def test_settings_roundtrip_keeps_a_catalog_name(qapp):
    s = _settings(_FR, "Maëlys")
    save_settings(s)
    page = VoiceSetup(load_settings())
    try:
        out = page.get_settings()
        assert all(out[k] == v for k, v in s.items())
    finally:
        shiboken6.delete(page)


async def test_preview_plays_french_pcm_and_releases_the_provider(qapp, monkeypatch):
    async def synth(text):
        assert "Montréal" in text
        yield SimpleNamespace(data=b"audio")
        yield SimpleNamespace(data=b"")

    provider = SimpleNamespace(warmup=AsyncMock(), close=AsyncMock(), synthesize_stream=synth)
    monkeypatch.setattr(phonon, "prepare", AsyncMock())
    monkeypatch.setattr(phonon, "create", lambda settings: (provider, 24000))
    heard = []
    monkeypatch.setattr(phonon_fields, "_play", lambda *args: heard.append(args[:3]))
    fields = phonon_fields.PhononFields({**_settings(), "output_device": 7})
    try:
        fields.preview.click()
        await fields._task
        assert heard == [(b"audio", 24000, 7)]
        provider.close.assert_awaited_once()
        assert fields.preview.text() == "Preview voice"
    finally:
        shiboken6.delete(fields)


async def test_changing_voice_stops_a_pending_preview(qapp, monkeypatch):
    gate = asyncio.Event()
    monkeypatch.setattr(phonon, "prepare", lambda settings: gate.wait())
    fields = phonon_fields.PhononFields(_settings())
    try:
        fields.preview.click()
        task = fields._task
        await asyncio.sleep(0)
        fields.voice.setCurrentText("Lucien")
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fields._task is None and not fields.feedback.text()
    finally:
        shiboken6.delete(fields)


async def test_gated_model_error_explains_how_to_use_the_right_account(monkeypatch):
    from huggingface_hub.errors import HfHubHTTPError

    def refused(*args):
        response = SimpleNamespace(status_code=403, headers={}, request=None)
        raise HfHubHTTPError("access refused", response=response)

    monkeypatch.setattr(tts_weights, "_download_sync", refused)
    with pytest.raises(ValueError, match="gradium/phonon-40m-fr.*Providers & keys") as exc:
        await tts_weights.download(_FR, token="test-token")
    assert "test-token" not in str(exc.value)


def test_stale_model_does_not_prevent_repair_in_settings(qapp):
    fields = phonon_fields.PhononFields(_settings("retired", "stale brand voice"))
    try:
        assert fields.get_settings()["vc_phonon_model"] == "phonon-31m-en"
        assert fields.get_settings()["vc_phonon_voice"] == ""
    finally:
        shiboken6.delete(fields)


async def test_native_phonon_caches_only_the_chosen_voice(tmp_path, monkeypatch):
    import huggingface_hub

    monkeypatch.setattr(phonon, "native_phonon", lambda: True)
    monkeypatch.setattr("roomkit_assistant.features.require", lambda _: None)
    monkeypatch.setattr(tts_weights, "is_downloaded", lambda _: True)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    fetched = []

    def download(repo, name, *, revision, token, cache_dir):
        assert token == "hf_pending"
        assert cache_dir == tmp_path
        fetched.append(name)
        target = gguf_models.repo_dir(repo) / "snapshots" / revision / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == "voices.jsonl":
            target.write_text(
                '{"name":"Noémie","voice_id":"id1","filename":"voices/id1.safetensors"}\n'
                '{"name":"Test","voice_id":"id2","filename":"voices/id2.safetensors"}\n',
                encoding="utf-8",
            )
        else:
            target.write_bytes(b"voice")
        return str(target)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    await phonon.prepare(_settings())
    await phonon.prepare(_settings(_SMALL, "Harper"))
    studio = tmp_path / "export.safetensors"
    studio.write_bytes(b"private")
    await phonon.prepare(_settings(_FR, str(studio)))
    assert not fetched
    for voice in ("Noemie", "Noémie", "id1"):
        await phonon.prepare({**_settings(_FR, voice), "huggingface_token": " hf_pending "})
    with pytest.raises(ValueError, match="Unknown Phonon voice"):
        await phonon.prepare(_settings(_FR, "Unknown"))
    assert fetched == ["voices.jsonl", "voices/id1.safetensors"]


def test_phonon_uses_the_shared_extension_when_installed():
    if phonon.native_phonon():
        from roomkit_providers.tts.phonon import PhononTTSProvider as Expected
    else:
        from roomkit.voice.tts import PhononTTSProvider as Expected
    provider, rate = phonon.create(_settings())
    assert isinstance(provider, Expected)
    assert rate == 24000


@pytest.mark.parametrize("runtime", ["roomkit_providers.tts.phonon", "ptts", None])
def test_phonon_requires_one_runtime_and_the_hub(monkeypatch, runtime):
    from roomkit_assistant import features

    available = {"huggingface_hub", runtime}
    monkeypatch.setattr(features, "_module_present", available.__contains__)
    features.missing_modules.cache_clear()
    try:
        assert features.is_available("phonon") == bool(runtime)
        available.remove("huggingface_hub")
        features.missing_modules.cache_clear()
        assert not features.is_available("phonon")
    finally:
        features.missing_modules.cache_clear()
