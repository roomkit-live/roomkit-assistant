"""Embedded Uzu as a local LLM, without any registry or inference requests."""

from types import SimpleNamespace

import pytest

from roomkit_assistant import features
from roomkit_assistant import mirai_models as mirai
from roomkit_assistant.engine_vc_helpers import local_window, reasoning_options, start_local_llm
from roomkit_assistant.providers import create_ai_provider, llm_settings, tools_enabled, uzu
from roomkit_assistant.task_model import model_label, task_role
from roomkit_assistant.text_chat import image_chat_unavailable, text_chat_unavailable


def test_legacy_mirai_cache_is_not_opened(tmp_path, monkeypatch):
    old = tmp_path / "models" / "mirai"
    old.mkdir(parents=True)
    monkeypatch.setenv("ROOMKIT_UZU_CACHE", str(tmp_path))
    with pytest.raises(ValueError, match="Older Uzu models"):
        mirai.cache_directory()
    assert old.is_dir()


def test_platform_diagnostic_preserves_unsupported_settings(monkeypatch):
    settings = {"text_llm_provider": "uzu", "text_uzu_model": "trymirai/Test"}
    with monkeypatch.context() as patch:
        patch.setattr(features.sys, "platform", "darwin")
        patch.setattr(features.platform, "machine", lambda: "arm64")
        patch.setattr(features.platform, "mac_ver", lambda: ("26.4", "", ""))
        features.refresh()
        try:
            assert "macOS 27" in text_chat_unavailable(settings)
            assert not features.is_available("uzu")
            assert "trymirai/Test" in model_label(settings)
        finally:
            features.refresh()


def test_uzu_role_settings_preserve_task_inheritance_and_context():
    settings = {
        "vc_llm_provider": "openai",
        "vc_uzu_context": "16384",
        "text_llm_provider": "uzu",
        "text_uzu_model": "trymirai/Chat",
        "text_uzu_thinking": True,
        "vc_background_model": "uzu",
        "vc_background_uzu_model": "trymirai/Worker",
        "vc_background_uzu_context": "4096",
        "vc_background_uzu_thinking": False,
    }
    inherited = llm_settings(settings, task_role(settings))
    assert inherited["vc_llm_provider"] == "uzu"
    assert inherited["vc_uzu_context"] == "16384"
    assert inherited["vc_uzu_model"] == "trymirai/Chat"
    assert inherited["vc_uzu_thinking"]
    worker = llm_settings(settings, "background")
    assert worker["vc_uzu_model"] == "trymirai/Worker"
    assert worker["vc_uzu_context"] == "4096"
    assert not worker["vc_uzu_thinking"]
    assert settings["vc_llm_provider"] == "openai"


async def test_preparation_controls_vision_tools_and_reasoning(monkeypatch):
    monkeypatch.setattr(features, "unavailable_reason", lambda _: None)
    monkeypatch.setattr(mirai, "_capabilities", {})
    model = "trymirai/Example"
    settings = {"vc_llm_provider": "uzu", "vc_uzu_model": model, "vc_uzu_context": "2048"}

    async def prepare():
        return SimpleNamespace(id=model, capabilities=["reasoning", "reasoning_toggle"])

    provider = SimpleNamespace(name="uzu", prepare_model=prepare, context_window=2048)
    await start_local_llm(provider, lambda _: None)
    assert local_window(provider) == 2048
    assert not tools_enabled(settings, "uzu")
    assert "does not accept images" in image_chat_unavailable(settings)
    assert reasoning_options(settings, "uzu") == {"enable_thinking": False}
    settings["vc_uzu_thinking"] = True
    assert reasoning_options(settings, "uzu") == {"enable_thinking": True, "max_tokens": 2048}
    mirai.remember(model, ["requires_tools", "vision"])
    assert tools_enabled(settings, "uzu")
    assert image_chat_unavailable(settings) == ""
    assert reasoning_options(settings, "uzu") == {}
    mirai.remember(model, ["reasoning"])
    settings["vc_uzu_thinking"] = False
    assert reasoning_options(settings, "uzu") == {}


async def test_shared_model_is_released_only_after_both_roles_close(monkeypatch):
    if not features.is_available("uzu"):
        pytest.skip("needs the native Mirai library")
    from roomkit_providers.llm.uzu import Uzu

    configs = []
    init = Uzu.__init__

    def track(self, config):
        configs.append(config)
        init(self, config)

    monkeypatch.setattr(Uzu, "__init__", track)
    settings = {"vc_llm_provider": "uzu", "vc_uzu_context": "8192"}
    voice = create_ai_provider("uzu", settings)
    task = create_ai_provider("uzu", settings, role="task")
    try:
        assert len(configs) == 1
        assert not configs[0].download_missing and not configs[0].persist_kv_cache
        assert task.model_name == mirai.DEFAULT_MODEL
        assert local_window(task) == 8192
        assert uzu.in_use(task.model_name)
        with pytest.raises(ValueError, match="context"):
            create_ai_provider("uzu", {"vc_uzu_context": "-3"})
    finally:
        await voice.close()
        assert uzu.in_use(task.model_name)
        await task.close()
    assert not uzu.in_use(task.model_name)
