"""MLX Audio in the model library and Voice Channel, without a GPU or network."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import shiboken6

from roomkit_assistant import components, features, mlx_runtime, mlx_stt
from roomkit_assistant.engine_vc import VoiceChannelMixin
from roomkit_assistant.model_cache import ModelCache
from roomkit_assistant.model_licenses import MODEL_LICENSES
from roomkit_assistant.session_models import built_with, voice_channel_models
from roomkit_assistant.settings import _DEFAULTS
from roomkit_assistant.vc_agent import VCAgent
from roomkit_assistant.widgets.settings.model_library import model_groups
from roomkit_assistant.widgets.settings.voice_setup import VC_STT_PROVIDERS, VoiceSetup


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setattr(mlx_runtime, "data_dir", lambda: tmp_path)
    monkeypatch.delenv(mlx_runtime.OVERRIDE, raising=False)
    features.refresh()
    yield
    features.missing_modules.cache_clear()


def _write(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.truncate(size)


def _add(model):
    for name, size in model.files.items():
        _write(model.directory / name, size)


def _bridge(monkeypatch):
    monkeypatch.setattr(mlx_runtime, "supported", lambda: True)
    monkeypatch.setattr(features, "_module_present", lambda _module: True)


def test_runtime_requires_a_complete_install_and_keeps_the_venv_symlink(monkeypatch):
    _bridge(monkeypatch)
    python = mlx_runtime.directory() / "bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    assert mlx_runtime.interpreter() is None
    (mlx_runtime.directory() / ".ready").touch()
    assert mlx_runtime.interpreter() == python
    monkeypatch.setenv(mlx_runtime.OVERRIDE, "relative/python")
    assert mlx_runtime.interpreter() is None
    assert mlx_runtime.OVERRIDE in features.unavailable_reason("mlx-audio")
    monkeypatch.setenv(mlx_runtime.OVERRIDE, sys.executable)
    assert mlx_runtime.interpreter() == Path(sys.executable)


def test_component_checks_hardware_and_bridges_before_offering_a_runtime(monkeypatch):
    component = components.component_of("mlx-audio")
    monkeypatch.setattr(mlx_runtime, "supported", lambda: False)
    assert "Apple silicon" in components.install_plan(component).note
    assert not component.installed()
    monkeypatch.setattr(mlx_runtime, "supported", lambda: True)
    monkeypatch.setattr(features, "_module_present", lambda m: m not in mlx_runtime.BRIDGE)
    features.missing_modules.cache_clear()
    plan = components.install_plan(component)
    assert plan.how is components.Installer.NONE
    assert "StreamingSTTAdapter" in plan.note
    monkeypatch.setattr(features, "_module_present", lambda m: m != mlx_runtime.MLX_PROVIDER)
    features.missing_modules.cache_clear()
    plan = components.install_plan(component)
    assert plan.how is components.Installer.NONE
    assert "roomkit-providers" in plan.note
    assert "StreamingSTTAdapter" not in plan.note
    _bridge(monkeypatch)
    features.missing_modules.cache_clear()
    monkeypatch.setattr(components, "uv_path", lambda: "/test/uv")
    plan = components.install_plan(component)
    assert plan.how is components.Installer.APP
    assert plan.argv[:2] == ("/test/uv", "run")
    assert "--isolated" in plan.argv
    assert plan.argv[-2:] == (str(mlx_runtime.directory()), mlx_runtime.VERSION)
    assert not component.installed()


async def test_library_download_uses_the_pending_token_and_pinned_files(monkeypatch):
    import huggingface_hub

    monkeypatch.setattr(mlx_runtime, "supported", lambda: True)
    model = mlx_stt.NANO
    rows = {m.id: m for group in model_groups(lambda: "  pending  ") for m in group.models}
    row = rows[model.library_id]
    assert MODEL_LICENSES[row.id].url.endswith(model.repo)
    assert row.size == "469 MB"
    assert rows[mlx_stt.LARGE.library_id].size == "2.1 GB"
    assert not row.downloaded()
    calls = []

    def fetch(repo, name, *, revision, token, cache_dir, force_download, tqdm_class):
        assert repo == model.repo and revision == model.revision
        assert token == "pending"
        assert model.directory.is_relative_to(cache_dir)
        assert force_download == (name == "model.safetensors")
        calls.append(name)
        with tqdm_class(total=model.files[name]) as bar:
            bar.update(model.files[name] // 2)
        _write(model.directory / name, model.files[name])

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fetch)
    _write(model.directory / "model.safetensors", 40)
    _write(model.directory / "config.json", model.config_bytes)
    progress = []
    await row.download(lambda done, total: progress.append((done, total)))
    assert row.downloaded()
    assert set(calls) == set(model.files) - {"config.json"}
    total = sum(model.files.values())
    assert progress[0] == (0, total)
    assert progress[-1] == (total, total)
    assert any(total * 0.4 < done < total * 0.6 for done, _ in progress)
    calls.clear()
    await row.download(lambda *_: None)
    assert not calls


def test_delete_keeps_other_revisions_and_shared_blobs():
    model = mlx_stt.NANO
    _add(model)
    root = model.directory.parent.parent
    shared = root / "blobs" / "shared"
    shared.parent.mkdir()
    (model.directory / "config.json").rename(shared)
    (model.directory / "config.json").symlink_to(shared)
    other = root / "snapshots" / ("a" * 40)
    other.mkdir()
    (other / "config.json").symlink_to(shared)
    assert model.downloaded()
    model.delete()
    assert not model.downloaded()
    assert (other / "config.json").is_file()


def test_listen_keeps_the_two_local_models_and_refreshes_after_deletion(qapp, monkeypatch):
    monkeypatch.setattr(mlx_runtime, "supported", lambda: True)
    _add(mlx_stt.LARGE)
    page = VoiceSetup(
        {
            **_DEFAULTS,
            "vc_stt_provider": "mlx_audio",
            "vc_stt_model": "kroko-streaming-fr",
            "vc_llm_provider": "uzu",
            "vc_tts_provider": "phonon",
            "vc_stt_previews": False,
        }
    )
    try:
        fields = page._local.mlx
        assert [p.text() for p in page.pipeline.providers] == ["MLX Audio", "Uzu", "Phonon"]
        assert not fields.isHidden() and page._local.vc_stt_model.isHidden()
        assert fields.model.currentData() == mlx_stt.LARGE.id
        assert fields.download.isHidden()
        assert not page._local.previews.isChecked()
        (mlx_stt.LARGE.directory / "tokenizer.json").unlink()
        page.refresh_vc_model_combos()
        assert not fields.download.isHidden()
        page._local.previews.setChecked(True)
        page.vc_stt_provider.setCurrentIndex(
            VC_STT_PROVIDERS.index(("Sherpa-ONNX (local)", "local"))
        )
        assert fields.isHidden()
        assert [p.text() for p in page.pipeline.providers] == ["Sherpa-ONNX", "Uzu", "Phonon"]
        saved = page.get_settings()
        assert saved["vc_stt_model"] == "kroko-streaming-fr"
        assert saved["vc_mlx_model"] == mlx_stt.LARGE.id
        assert saved["vc_stt_previews"] is True
    finally:
        shiboken6.delete(page)


@pytest.mark.parametrize("model_id", ["removed", "../escape", mlx_stt.NANO.id])
def test_unavailable_model_never_falls_back_to_sherpa(model_id):
    with pytest.raises(ValueError, match="Download"):
        mlx_stt.selection({"vc_mlx_model": model_id})


async def test_voice_channel_uses_roomkit_previews_and_owns_the_models(monkeypatch):
    import roomkit.voice.stt

    _bridge(monkeypatch)
    monkeypatch.setattr("roomkit_assistant.vc_stt.supports_stt_modes", lambda: False)
    monkeypatch.setenv(mlx_runtime.OVERRIDE, sys.executable)
    _add(mlx_stt.NANO)
    settings = {"vc_stt_provider": "mlx_audio", "stt_language": "fr-CA"}
    cache = ModelCache()
    owner = SimpleNamespace(_model_cache=cache, loading_status=Mock())
    raw = Mock(side_effect=lambda *a, **kw: SimpleNamespace(warmup=AsyncMock(), close=AsyncMock()))
    wrapped = Mock(side_effect=lambda raw: SimpleNamespace(warmup=raw.warmup, close=raw.close))
    monkeypatch.setitem(
        sys.modules, "roomkit_providers.stt.mlx_audio", SimpleNamespace(MLXAudioSTTProvider=raw)
    )
    monkeypatch.setattr(roomkit.voice.stt, "StreamingSTTAdapter", wrapped, raising=False)

    async def build(**kwargs):
        return (await VoiceChannelMixin._build_stt(owner, settings, "cpu", **kwargs))[0]

    stt = await build()
    raw.assert_called_once_with(mlx_stt.NANO.directory, Path(sys.executable), language="fr-ca")
    wrapped.assert_called_once()
    assert await build() is stt
    stt.warmup.assert_awaited_once()
    fresh = await build(fresh=True)
    assert fresh is not stt and not cache.owns("stt", fresh)
    await fresh.close()
    settings["vc_stt_previews"] = False
    final = await build()
    assert wrapped.call_count == 2
    stt.close.assert_awaited_once()
    assert cache.owns("stt", final)
    vad = VoiceChannelMixin._build_vc_vad(settings, "mlx_audio", "cpu")
    assert type(vad).__name__ == "EnergyVADProvider"
    settings["stt_language"] = "ru"
    with pytest.raises(ValueError, match="language"):
        await build()
    await cache.close()
    final.close.assert_awaited_once()


async def test_modern_channels_reuse_the_warm_model_when_previews_change(monkeypatch):
    _bridge(monkeypatch)
    monkeypatch.setattr("roomkit_assistant.vc_stt.supports_stt_modes", lambda: True)
    monkeypatch.setenv(mlx_runtime.OVERRIDE, sys.executable)
    _add(mlx_stt.NANO)
    provider = SimpleNamespace(warmup=AsyncMock(), close=AsyncMock())
    factory = Mock(return_value=provider)
    monkeypatch.setitem(
        sys.modules,
        "roomkit_providers.stt.mlx_audio",
        SimpleNamespace(MLXAudioSTTProvider=factory),
    )
    owner = SimpleNamespace(_model_cache=ModelCache(), loading_status=Mock())
    for enabled in [True, False, True]:
        settings = {"vc_stt_provider": "mlx_audio", "vc_stt_previews": enabled}
        stt, _ = await VoiceChannelMixin._build_stt(owner, settings, "cpu")
        assert stt is provider
    factory.assert_called_once()
    provider.warmup.assert_awaited_once()
    provider.close.assert_not_awaited()
    await owner._model_cache.close()
    provider.close.assert_awaited_once()


def test_session_inventory_reports_the_selected_checkpoint_and_language(monkeypatch):
    _add(mlx_stt.NANO)
    monkeypatch.setenv(mlx_runtime.OVERRIDE, sys.executable)
    _, _, config = mlx_stt.selection({"stt_language": "fr"})
    stt = built_with(Mock(), config)
    row = voice_channel_models(
        {}, stt=stt, stt_provider="mlx_audio", llm=Mock(), tts=Mock(), agent=VCAgent()
    )[0]
    assert row["model"] == mlx_stt.NANO.name
    assert row["description"] == "Language · fr"


def test_the_preview_preference_moves_to_all_offline_models():
    from PySide6.QtCore import QSettings

    from roomkit_assistant.settings import load_settings

    qs = QSettings()
    qs.setValue("room/vc_mlx_previews", False)
    assert load_settings()["vc_stt_previews"] is False
    qs.setValue("room/vc_mlx_previews", True)
    assert load_settings()["vc_stt_previews"] is False


@pytest.mark.parametrize("model", ["whisper-small", "parakeet-offline"])
def test_offline_sherpa_uses_local_vad_and_shared_previews(model, monkeypatch):
    from roomkit_assistant import vc_stt

    monkeypatch.setattr(vc_stt, "supports_stt_modes", lambda: True)
    settings = {"vc_stt_provider": "local", "vc_stt_model": model}
    stt = SimpleNamespace(supports_streaming=False, supports_batch_previews=True)
    vad = VoiceChannelMixin._build_vc_vad(settings, "local", "cpu")
    assert type(vad).__name__ == "EnergyVADProvider"
    assert vc_stt.recognition_options(settings, stt) == {"stt_mode": "auto"}
    assert vc_stt.streams_words(settings, stt)
    settings["vc_stt_previews"] = False
    assert vc_stt.recognition_options(settings, stt) == {"stt_mode": "batch"}
    assert not vc_stt.streams_words(settings, stt)
    settings["vc_stt_model"] = "kroko-streaming-fr"
    assert VoiceChannelMixin._build_vc_vad(settings, "local", "cpu") is None
    assert vc_stt.recognition_options(settings, stt) == {}


def test_channel_selects_mlx_previews_for_current_and_previous_provider_wheels(monkeypatch):
    from roomkit_assistant import vc_stt

    monkeypatch.setattr(vc_stt, "supports_stt_modes", lambda: True)
    settings = {"vc_stt_provider": "mlx_audio"}
    stt = SimpleNamespace(supports_streaming=False)
    assert vc_stt.recognition_options(settings, stt) == {"stt_mode": "adapted"}
    assert vc_stt.streams_words(settings, stt)
    stt.supports_batch_previews = True
    assert vc_stt.recognition_options(settings, stt) == {"stt_mode": "auto"}
    settings["vc_stt_previews"] = False
    assert vc_stt.recognition_options(settings, stt) == {"stt_mode": "batch"}
    assert not vc_stt.streams_words(settings, stt)
    monkeypatch.setattr(vc_stt, "supports_stt_modes", lambda: False)
    assert vc_stt.recognition_options(settings, stt) == {}
