"""Settings navigation uses stable page IDs; every way out persists edits."""

import json

import pytest
import shiboken6
from PySide6.QtCore import QPoint, QSettings, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

import roomkit_assistant.widgets.settings.panel as panel_mod
from roomkit_assistant import features
from roomkit_assistant.settings import _PROVIDER_KEYS, load_settings, save_settings
from roomkit_assistant.widgets.settings.page_registry import PAGE_SPECS
from roomkit_assistant.widgets.settings.panel import SettingsPanel
from roomkit_assistant.widgets.settings.voice_setup import VC_STT_PROVIDERS, VC_TTS_PROVIDERS


@pytest.fixture
def open_panel(qapp):
    """Open panels on demand and destroy them when the test ends.

    deleteLater() never runs here — no event loop turns between tests — and
    every panel left alive slows the next ones down: each save restyles
    every widget of the application.
    """
    opened: list[SettingsPanel] = []

    def _open() -> SettingsPanel:
        opened.append(SettingsPanel())
        return opened[-1]

    yield _open
    for p in opened:
        shiboken6.delete(p)


@pytest.fixture
def panel(open_panel):
    return open_panel()


def test_every_sidebar_label_has_a_page(panel):
    keys = [panel._sidebar.item(i).data(Qt.UserRole) for i in range(panel._sidebar.count())]
    assert [key for key in keys if key] == [spec.key for spec in PAGE_SPECS]
    assert panel._stack.count() == len(PAGE_SPECS)


def test_building_settings_opens_no_window_of_its_own(open_panel, monkeypatch, window_shows):
    # Every component missing: each provider combo shows its install offer.
    monkeypatch.setattr(features, "missing_modules", lambda _key: ("absent",))
    panel = open_panel()
    for spec in PAGE_SPECS:
        panel.page(spec.key)
    assert window_shows == []


def test_opening_builds_only_the_page_it_shows(panel):
    # Every page costs its restyling under the app's stylesheet: seconds on Windows.
    assert list(panel._page_widgets) == ["general"]

    panel._sidebar.select_page("audio")

    assert list(panel._page_widgets) == ["general", "audio"]
    assert panel._stack.currentWidget() is panel._scrolls["audio"]
    assert panel._scrolls["audio"].isAncestorOf(panel.page("audio"))


def test_catalogue_and_connections_have_separate_destinations(panel):
    tools = panel.page("tools_skills").tabs.bar
    assert [tools.tabText(i) for i in range(tools.count())] == [
        "General",
        "Built-in tools",
        "MCP servers",
        "CLI tools",
        "Skills",
    ]
    assert "integrations" not in panel._page_widgets
    tabs = panel.page("integrations").tabs.bar
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "Accounts",
        "Communications",
        "ACP agents",
        "Event sources",
    ]


@pytest.mark.parametrize("provider", ["google", "microsoft"])
def test_account_permissions_fit_each_row_after_sign_in(panel, qapp, monkeypatch, provider):
    from types import SimpleNamespace

    from roomkit_assistant import google_account, microsoft_account

    backend = google_account if provider == "google" else microsoft_account
    monkeypatch.setattr(backend, "current", lambda: None)
    panel.show()
    panel._sidebar.select_page("integrations")
    integrations = panel.page("integrations")
    integrations.tabs.bar.setCurrentIndex(0)
    if provider == "microsoft":
        integrations.account_tabs.bar.setCurrentIndex(1)
        page = integrations.microsoft
    else:
        page = integrations.accounts
    assert page.services.isHidden()

    account = SimpleNamespace(id="test", email="user@example.com", label="user@example.com")
    monkeypatch.setattr(backend, "current", lambda: account)
    page.refresh()
    for width in (1070, panel.minimumWidth(), 1360):
        panel.resize(width, 767)
        qapp.processEvents()
        assert page.services.isVisible()
        assert panel._scrolls["integrations"].horizontalScrollBar().maximum() == 0
        for choice in page.choices.values():
            row = choice.parentWidget()
            assert row.layout().contentsRect().contains(choice.geometry())
            assert choice.width() >= choice.sizeHint().width()


def test_acp_project_can_browse_cancel_edit_and_save_from_settings(
    panel, qtbot, tmp_path, monkeypatch
):
    from unittest.mock import Mock

    from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QPushButton

    from roomkit_assistant.acp_projects import ACPProject, acp_projects
    from roomkit_assistant.widgets.settings.acp_page import _ProjectDialog

    panel.show()
    panel._sidebar.select_page("integrations")
    integrations = panel.page("integrations")
    integrations.tabs.bar.setCurrentIndex(2)
    qtbot.mouseClick(integrations.acp.catalog.empty.button, Qt.LeftButton)
    editor = panel.findChild(_ProjectDialog)
    browse = next(b for b in editor.findChildren(QPushButton) if b.text() == "Browse…")
    choose = Mock(side_effect=[str(tmp_path), ""])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", choose)
    qtbot.mouseClick(browse, Qt.LeftButton)
    assert editor.folder.text() == str(tmp_path)
    assert editor.name.text() == tmp_path.name
    qtbot.mouseClick(browse, Qt.LeftButton)
    choose.assert_called_with(editor, "Choose project folder", str(tmp_path))
    assert editor.folder.text() == str(tmp_path)

    other = tmp_path / "dev"
    other.mkdir()
    editor.folder.selectAll()
    qtbot.keyClicks(editor.folder, str(other))
    editor.name.selectAll()
    qtbot.keyClicks(editor.name, "dev")
    qtbot.mouseClick(
        editor.findChild(QDialogButtonBox).button(QDialogButtonBox.Save), Qt.LeftButton
    )
    qtbot.mouseClick(panel._done_button, Qt.LeftButton)
    assert acp_projects(load_settings()) == [ACPProject("roomkit-code", "dev", str(other))]


@pytest.mark.parametrize("key", [spec.key for spec in PAGE_SPECS])
def test_each_navigation_destination_opens_its_own_page(panel, key):
    panel._sidebar.select_page(key)
    assert panel._stack.currentWidget() is panel._scrolls[key]
    assert panel._specs[key].title in panel._breadcrumb.text()


def test_group_headings_are_not_selectable(panel):
    headings = [
        panel._sidebar.item(i)
        for i in range(panel._sidebar.count())
        if not panel._sidebar.item(i).data(Qt.UserRole)
    ]
    assert len(headings) == 3
    assert all(not item.flags() & Qt.ItemIsSelectable for item in headings)


def test_keyboard_navigation_skips_group_headings(panel):
    panel.show()
    panel._sidebar.select_page("wakeword")
    QTest.keyClick(panel._sidebar, Qt.Key_Down)
    assert panel._stack.currentWidget() is panel._scrolls["providers"]
    QTest.keyClick(panel._sidebar, Qt.Key_Up)
    assert panel._stack.currentWidget() is panel._scrolls["wakeword"]


def test_general_dictation_link_navigates_without_saving(panel, monkeypatch):
    saves = []
    monkeypatch.setattr(panel_mod, "save_settings", saves.append)
    panel.page("general").dictation_link.click()
    assert panel._stack.currentWidget() is panel._scrolls["dictation"]
    assert saves == []


def test_settings_can_resize_and_restore_the_chosen_size(open_panel):
    panel = open_panel()
    assert panel.maximumWidth() > panel.minimumWidth()
    assert panel.maximumHeight() > panel.minimumHeight()
    panel.resize(panel.minimumSize())
    chosen = panel.size()
    panel.reject()
    assert QSettings().value("ui/settings_size") == chosen
    reopened = open_panel()
    assert reopened.size() == chosen


def test_oversized_saved_dimensions_fit_the_current_screen(open_panel):
    QSettings().setValue("ui/settings_size", QSize(10000, 10000))
    panel = open_panel()
    available = panel.screen().availableGeometry().size()
    assert panel.width() <= available.width()
    assert panel.height() <= available.height()


def test_general_fits_the_minimum_window_width(panel, qapp):
    panel.show()
    panel.resize(panel.minimumSize())
    qapp.processEvents()
    assert panel._scrolls["general"].horizontalScrollBar().maximum() == 0


def test_theme_choices_apply_immediately_from_the_keyboard(panel, qapp):
    from roomkit_assistant.theme import get_stylesheet

    panel.show()
    light = panel.page("general").theme_picker.options["light"]
    light.setFocus()
    QTest.keyClick(light, Qt.Key_Space)

    assert panel.page("general").theme_picker.value() == "light"
    assert not panel.page("general").theme_picker.options["dark"].isChecked()
    assert load_settings()["theme"] == "light"
    assert qapp.styleSheet() == get_stylesheet("light")
    assert panel.isVisible()
    panel._done_button.click()
    assert load_settings()["theme"] == "light"


def test_live_theme_keeps_pending_edits_and_existing_widgets(panel, qapp):
    from PySide6.QtGui import QPalette

    from roomkit_assistant.widgets.settings.style import settings_colors

    panel.show()
    prompt = panel.page("conversation").prompt
    prompt.setPlainText("A pending instruction.")
    panel.page("providers").fields["openai_api_key"].setText("unsaved-key")
    local_hint = panel.page("conversation").voice._local._vc_stt_no_models
    for theme in ("light", "dark", "light"):
        panel.page("general").theme_picker.options[theme].click()
        qapp.processEvents()
        assert panel.page("conversation").prompt is prompt
        assert prompt.toPlainText() == "A pending instruction."
        assert (
            local_hint.palette().color(QPalette.WindowText).name()
            == settings_colors(theme)["muted"].lower()
        )
        assert load_settings()["system_prompt"] != "A pending instruction."
        assert load_settings()["openai_api_key"] == ""
    panel.reject()
    assert load_settings()["system_prompt"] == "A pending instruction."
    assert load_settings()["openai_api_key"] == "unsaved-key"


def test_search_shortcut_and_escape_leave_pending_edits_untouched(panel, qapp):
    panel.show()
    panel.activateWindow()
    qapp.processEvents()
    panel.page("conversation").prompt.setPlainText("Pending.")
    QTest.keyClick(panel, Qt.Key_K, Qt.ControlModifier)
    assert panel._search.hasFocus()
    QTest.keyClicks(panel._search, "no-such-setting")
    assert panel._search_results.empty.isVisible()
    QTest.keyClick(panel._search, Qt.Key_Escape)
    assert panel.isVisible()
    assert panel._content_stack.currentWidget() is panel._stack
    assert panel._search.text() == ""
    assert panel.page("conversation").prompt.toPlainText() == "Pending."
    assert load_settings()["system_prompt"] != "Pending."


@pytest.mark.parametrize("key", [Qt.Key_K, Qt.Key_F])
def test_search_keys_do_not_steal_a_shortcut_being_recorded(panel, qapp, key):
    panel.show()
    panel.activateWindow()
    qapp.processEvents()
    button = panel.page("general").assistant_hotkey
    button.click()
    assert button.hasFocus()
    QTest.keyClick(button, key, Qt.ControlModifier)
    assert not panel._search.hasFocus()
    assert button.value().endswith("+" + chr(key).lower())


def test_escape_clears_search_even_after_tabbing_to_the_footer(panel):
    panel.show()
    panel._search.setText("theme")
    panel._done_button.setFocus()
    QTest.keyClick(panel._done_button, Qt.Key_Escape)
    assert panel.isVisible()
    assert panel._search.text() == ""


def test_search_opens_personality_and_focuses_instructions(panel, qapp):
    panel.show()
    panel.activateWindow()
    qapp.processEvents()
    panel._search.setText("instructions")
    panel._search.setFocus()
    QTest.keyClick(panel._search, Qt.Key_Down)
    assert panel._search_results.list.hasFocus()
    QTest.keyClick(panel._search_results.list, Qt.Key_Return)
    qapp.processEvents()
    assert panel._stack.currentWidget() is panel._scrolls["conversation"]
    assert panel.page("conversation").tabs.bar.currentIndex() == 3
    assert panel.page("conversation").prompt.hasFocus()
    assert panel.page("conversation").prompt.property("settingsSearchHit") is True


def test_mcpb_search_points_to_the_import_button_without_opening_a_picker(panel, qapp):
    panel.show()
    panel.activateWindow()
    qapp.processEvents()
    panel._search.setText("mcpb")
    QTest.keyClick(panel._search, Qt.Key_Return)
    qapp.processEvents()
    integrations = panel.page("tools_skills")
    assert integrations.tabs.bar.currentIndex() == 2
    assert integrations.mcp.install_button.hasFocus()
    assert integrations.mcp._stack.currentIndex() == 0


def test_task_model_search_pending_preview_and_independent_save(open_panel, qapp):
    save_settings({"vc_background_model": "anthropic", "vc_background_anthropic_model": "voice"})
    panel = open_panel()
    panel.show()
    panel._sidebar.select_page("conversation")
    page = panel.page("conversation")
    page.tabs.bar.setCurrentIndex(1)
    chat = page.text_chat.llm
    chat.provider.setCurrentIndex([value for _, value in chat.entries].index("local"))
    chat.fields["local_model"].setText("my-chat")
    panel._search.setText("modèle automatisations")
    QTest.keyClick(panel._search, Qt.Key_Return)
    qapp.processEvents()
    tasks = page.tasks.llm
    assert tasks.provider.isVisible() and tasks.provider.currentText() == "Same as Text chat"
    assert page.tasks.inherited.isVisible() and "my-chat" in page.tasks.inherited.text()
    tasks.provider.setCurrentIndex([value for _, value in tasks.entries].index("local"))
    tasks.fields["local_model"].setText("my-worker")
    assert page.tasks.inherited.isHidden()
    panel._sidebar.select_page("integrations")
    downloads = panel.page("integrations").events.downloads
    downloads.mode.setCurrentIndex(downloads.mode.findData("task"))
    assert "my-worker" in downloads.hint.text()
    panel.close()
    saved = load_settings()
    assert saved["task_llm_provider"] == "local" and saved["task_local_model"] == "my-worker"
    assert saved["text_local_model"] == "my-chat"
    assert saved["vc_background_anthropic_model"] == "voice"


def test_search_finds_credentials_by_french_alias_without_indexing_their_values(panel, qapp):
    panel.show()
    page = panel.page("providers")
    page.fields["azure_speech_api_key"].setText("unique-private-value")
    panel._search.setText("unique-private-value")
    assert panel._search_results.list.count() == 0
    page.search.setText("OpenAI")
    panel._search.setText("Azure clé API")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert page.search.text() == ""
    assert page.fields["azure_speech_api_key"].hasFocus()
    assert page.fields["azure_speech_api_key"].text() == "unique-private-value"


def test_search_never_changes_conversation_mode_to_reveal_a_setting(panel, qapp):
    panel.show()
    panel._search.setText("barge-in")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel.page("conversation").voice.get_settings()["conversation_mode"] == "realtime"
    assert panel.page("conversation").voice.mode_picker.options["realtime"].hasFocus()
    assert "Select Voice Channel" in panel._search_notice.text()


def test_search_lands_on_claude_thinking_in_the_llm_tab(open_panel, qapp):
    save_settings({"conversation_mode": "voice_channel", "vc_llm_provider": "anthropic"})
    panel = open_panel()
    panel.show()
    panel._search.setText("effort")
    panel._search_results.activate_current()
    qapp.processEvents()
    voice = panel.page("conversation").voice
    assert voice.pipeline_tabs.bar.currentIndex() == 1
    assert voice.llm.fields["anthropic_thinking"].hasFocus()
    assert panel._search_notice.text() == "Found: Thinking & effort"


def test_search_for_thinking_with_openai_says_where_it_applies(open_panel, qapp):
    save_settings({"conversation_mode": "voice_channel", "vc_llm_provider": "openai"})
    panel = open_panel()
    panel.show()
    panel._search.setText("thinking")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel.page("conversation").voice.get_settings()["vc_llm_provider"] == "openai"
    assert "Claude or Gemini" in panel._search_notice.text()


def test_search_expands_advanced_voice_detection_when_available(open_panel, monkeypatch, qapp):
    import roomkit_assistant.model_manager as models

    monkeypatch.setattr(models, "is_vad_model_downloaded", lambda _: True)
    save_settings({"vc_vad_model": models.VAD_MODELS[0].id})
    panel = open_panel()
    panel.show()
    panel._search.setText("VAD threshold")
    panel._search_results.activate_current()
    qapp.processEvents()
    processing = panel.page("audio").processing
    assert processing.vad_advanced.button.isChecked()
    assert processing.vad_threshold.hasFocus()


def test_silence_is_editable_with_the_automatic_energy_vad(open_panel, qapp):
    save_settings({"vc_stt_provider": "mlx_audio", "vc_vad_model": ""})
    panel = open_panel()
    panel.show()
    panel._search.setText("VAD silence")
    panel._search_results.activate_current()
    qapp.processEvents()
    processing = panel.page("audio").processing
    field = processing.vad_silence_ms
    assert field.hasFocus()
    assert field.placeholderText() == "600"
    assert processing.get_settings()["vad_silence_ms"] == ""
    assert not processing.vad_threshold.isVisible()
    field.setText(" 850 ")
    panel.reject()
    assert load_settings()["vad_silence_ms"] == "850"


@pytest.mark.parametrize("first", ["conversation", "audio"])
def test_silence_follows_pending_stt_changes_without_losing_edits(panel, first):
    panel.page(first)
    combo = panel.page("conversation").voice.vc_stt_provider
    processing = panel.page("audio").processing
    providers = [value for _, value in VC_STT_PROVIDERS]
    combo.setCurrentIndex(providers.index("azure_mai"))
    assert not processing.vad_advanced.isHidden()
    processing.vad_silence_ms.setText("750")
    combo.setCurrentIndex(providers.index("deepgram"))
    assert processing.vad_advanced.isHidden()
    combo.setCurrentIndex(providers.index("mlx_audio"))
    assert not processing.vad_advanced.isHidden()
    assert processing.get_settings()["vad_silence_ms"] == "750"
    processing.vad_silence_ms.clear()
    assert processing.get_settings()["vad_silence_ms"] == ""


def test_previews_and_automatic_vad_follow_the_selected_model(
    open_panel, all_models_downloaded, monkeypatch
):
    from roomkit_assistant.widgets.settings import vc_local_fields

    monkeypatch.setattr(vc_local_fields, "supports_stt_modes", lambda: True)
    models = all_models_downloaded.STT_MODELS
    offline = next(m for m in models if m.type == "offline")
    native = next(m for m in models if m.type == "streaming")
    save_settings(
        {
            "conversation_mode": "voice_channel",
            "vc_stt_provider": "local",
            "vc_stt_model": native.id,
            "vc_vad_model": "",
        }
    )
    panel = open_panel()
    voice = panel.page("conversation").voice
    local = voice._local
    tuning = panel.page("audio").processing.vad_advanced
    assert local.previews.isHidden() and tuning.isHidden()
    _pick(local.vc_stt_model, offline.id)
    assert not local.previews.isHidden() and not tuning.isHidden()
    local.previews.setChecked(False)
    _pick(local.vc_stt_model, native.id)
    assert local.previews.isHidden() and tuning.isHidden()
    providers = [value for _, value in VC_STT_PROVIDERS]
    voice.vc_stt_provider.setCurrentIndex(providers.index("mlx_audio"))
    assert not local.previews.isHidden() and not local.previews.isChecked()
    panel.reject()
    assert load_settings()["vc_stt_previews"] is False


@pytest.mark.parametrize("supported", [True, False])
def test_tts_streaming_follows_sdk_and_persists(open_panel, monkeypatch, supported):
    from roomkit_assistant.widgets.settings import voice_setup

    monkeypatch.setattr(voice_setup, "supports_tts_modes", lambda: supported)
    save_settings({"conversation_mode": "voice_channel", "vc_tts_streaming": supported})
    panel = open_panel()
    voice = panel.page("conversation").voice
    option = voice.vc_tts_streaming
    assert option.isHidden() is not supported
    assert option.isChecked() is supported
    if supported:
        option.setChecked(False)
        providers = [name for _, name in voice_setup.VC_TTS_PROVIDERS]
        for provider in ("elevenlabs", "vui", "gemini", "azure"):
            voice.vc_tts_provider.setCurrentIndex(providers.index(provider))
            assert option.isHidden()
        voice.vc_tts_provider.setCurrentIndex(providers.index("phonon"))
        assert not option.isHidden() and not option.isChecked()
    panel.reject()
    assert load_settings()["vc_tts_streaming"] is False


def test_all_search_destinations_resolve_to_live_controls(panel):
    from PySide6.QtWidgets import QWidget

    for spec in PAGE_SPECS:
        page = panel.page(spec.key)
        for target in spec.search:
            for path in (target.control, target.fallback, target.disclosure):
                if path:
                    assert isinstance(panel._resolve(page, path), QWidget), (spec.key, path)
            for path, index in target.tabs:
                tabs = panel._resolve(page, path)
                assert 0 <= index < tabs.bar.count()


def test_disabling_the_shortcut_preserves_its_value(panel):
    panel.show()
    toggle = panel.page("general").assistant_hotkey_enabled
    shortcut = panel.page("general").assistant_hotkey
    original = shortcut.value()
    toggle.setFocus()
    QTest.keyClick(toggle, Qt.Key_Space)

    assert not shortcut.isEnabled()
    assert shortcut.value() == original
    panel.reject()
    saved = load_settings()
    assert saved["assistant_hotkey_enabled"] is False
    assert saved["assistant_hotkey"] == original


def test_escape_during_shortcut_capture_does_not_close_settings(panel):
    panel.show()
    shortcut = panel.page("general").assistant_hotkey
    original = shortcut.value()
    shortcut.click()
    QTest.keyClick(shortcut, Qt.Key_Escape)

    assert panel.isVisible()
    assert shortcut.value() == original
    assert not shortcut._recording


def test_unvisited_audio_and_privacy_pages_still_contribute_to_the_save(open_panel):
    saved = {
        "aec_mode": "speex",
        "denoise": "gtcrn",
        "vad_threshold": "0.6",
        "vad_silence_ms": "800",
        "vad_min_speech_ms": "350",
        "vad_speech_pad_ms": "700",
        "vad_energy_silence_rms": "30",
        "vc_turn_threshold": "0.7",
        "vc_turn_incomplete_wait_ms": "2400",
        "conversation_memory": False,
    }
    save_settings(saved)
    panel = open_panel()
    panel.reject()
    result = load_settings()
    assert {key: result[key] for key in saved} == saved


@pytest.mark.parametrize("key", [spec.key for spec in PAGE_SPECS if spec.refresh])
def test_navigation_refreshes_the_correct_page(panel, monkeypatch, key):
    refreshed = []
    monkeypatch.setattr(panel.page(key), panel._specs[key].refresh, lambda: refreshed.append(key))
    panel._sidebar.select_page(key)
    assert refreshed == [key]


def test_integrations_contributes_each_nested_page_once(panel):
    tools = set(panel.page("tools_skills").get_settings())
    integrations = set(panel.page("integrations").get_settings())
    assert tools.isdisjoint(integrations)
    assert "tool_search_mode" in tools and "account_tools" in integrations
    assert tools | integrations == {
        "acp_projects",
        "cli_tools",
        "mcp_servers",
        "account_tools",
        "skill_sources",
        "enabled_skills",
        "tool_search_mode",
        "tool_search_threshold",
        "tool_search_threshold_tokens",
        "tool_search_window_pct",
        "disabled_tools",
        "file_tool_folders",
        "network_tools_enabled",
        "phone_enabled",
        "phone_sip_enabled",
        "phone_whatsapp_enabled",
        "phone_whatsapp_messages_enabled",
        "whatsapp_self_chat_account",
        "whatsapp_access",
        "whatsapp_owner_alerts",
        "whatsapp_owner_chat",
        "whatsapp_guests",
        "whatsapp_owner_number",
        "phone_whatsapp_enabled_second",
        "phone_whatsapp_messages_enabled_second",
        "whatsapp_self_chat_account_second",
        "whatsapp_access_second",
        "whatsapp_owner_alerts_second",
        "whatsapp_owner_chat_second",
        "whatsapp_guests_second",
        "whatsapp_owner_number_second",
        "whatsapp_groups_second",
        "whatsapp_enabled",
        "whatsapp_groups",
        "phone_user",
        "phone_host",
        "phone_port",
        "phone_codec",
        "phone_max_duration",
        "phone_profile_id",
        "phone_prepare_greeting",
        "phone_auto_from_uri",
        "phone_from_uri",
        "phone_password",
        "phone_contacts",
        "desktop_context_enabled",
        "desktop_context_applications",
        "desktop_context_domains",
        "desktop_context_terminal_activity",
        "desktop_context_browser_activity",
        "desktop_events_downloads",
        "desktop_events_downloads_folder",
        "desktop_events_folder",
        "desktop_events_downloads_mode",
        "desktop_events_downloads_room",
        "desktop_events_downloads_instruction",
        "desktop_events_downloads_read_file",
        "desktop_events_downloads_pdf_only",
        "desktop_events_folder_mode",
        "desktop_events_folder_room",
        "desktop_events_folder_instruction",
        "desktop_events_folder_read_file",
        "network_events",
        "network_events_include_returns",
        "network_events_grace_period_ms",
        "network_events_share_model",
        "network_events_share_services",
        "network_events_mode",
        "network_events_room",
        "network_events_instruction",
        "event_schedules",
        "home_provider",
        "home_mcp_server_id",
        "home_control_grant",
        "calendar_provider",
        "reminders_provider",
        "route_provider",
        "graphhopper_api_key",
        "weather_provider",
        "weather_location",
        "openweathermap_api_key",
        "stock_provider",
        "twelve_data_api_key",
        "web_search_provider",
        "web_search_openai_model",
    }


# -- saving on close ---------------------------------------------------------


def test_escape_keeps_the_changes(panel):
    """Esc rejects the dialog without any QCloseEvent — it must still save."""
    panel.show()
    panel.page("conversation").prompt.setPlainText("Answer like a pirate.")

    QTest.keyClick(panel, Qt.Key_Escape)

    assert load_settings()["system_prompt"] == "Answer like a pirate."


@pytest.mark.parametrize(
    "close", [SettingsPanel.reject, SettingsPanel.close, lambda p: p._done_button.click()]
)
def test_every_way_out_saves_exactly_once(panel, monkeypatch, close):
    saves: list[dict] = []
    monkeypatch.setattr(panel_mod, "save_settings", saves.append)
    panel.show()

    close(panel)

    assert len(saves) == 1


# -- centralized API keys ----------------------------------------------------


@pytest.mark.parametrize("key", sorted(_PROVIDER_KEYS))
def test_provider_keys_can_be_updated_and_removed(open_panel, key):
    save_settings({key: "old-value"})
    panel = open_panel()
    field = panel.page("providers").fields[key]
    assert field.text() == "old-value"
    field.setText("new-value")
    panel.reject()
    assert load_settings()[key] == "new-value"
    reopened = open_panel()
    reopened.page("providers").fields[key].clear()
    reopened.reject()
    assert load_settings()[key] == ""


def test_every_setting_has_only_one_owner(panel):
    owners = {}
    for key, page in ((spec.key, panel.page(spec.key)) for spec in PAGE_SPECS):
        if not hasattr(page, "get_settings"):
            continue
        for setting in page.get_settings():
            assert setting not in owners, f"{setting}: {owners.get(setting)} and {key}"
            assert not setting.startswith(("_rt_", "_vc_", "_dict_"))
            owners[setting] = key
    assert all(owners[key] == "providers" for key in _PROVIDER_KEYS)
    assert owners["agent_profiles"] == "agent_profiles"
    assert owners["phone_profile_id"] == "integrations"
    assert owners["phone_password"] == "integrations"
    assert owners["recording_enabled"] == "privacy"
    assert owners["conversation_memory"] == "privacy"
    assert owners["input_device"] == "audio"


def test_untouched_keys_survive_a_save(open_panel):
    from roomkit_assistant.settings import _SECRET_KEYS

    saved = {key: f"test-{key}" for key in _SECRET_KEYS}
    save_settings(saved)
    open_panel().reject()
    result = load_settings()
    assert {key: result[key] for key in saved} == saved


def test_provider_search_keeps_edits_and_remasks_keys_when_leaving(panel):
    from PySide6.QtWidgets import QLineEdit

    panel.show()
    panel._sidebar.select_page("providers")
    providers = panel.page("providers")
    field = providers.fields["openai_api_key"]
    field.setText("sk-test")
    providers.cards["openai_api_key"].manage.click()
    assert field.isVisible()
    providers._reveals[0].click()
    assert field.echoMode() == QLineEdit.Normal
    providers.search.setText("gemini")
    assert providers.cards["openai_api_key"].isHidden()
    assert not providers.cards["api_key"].isHidden()
    providers.search.clear()
    assert field.text() == "sk-test"
    panel._sidebar.select_page("conversation")
    assert field.echoMode() == QLineEdit.Password
    panel.reject()
    assert load_settings()["openai_api_key"] == "sk-test"


@pytest.mark.parametrize(
    ("page", "link", "destination"),
    [
        ("conversation", "providers_link", "providers"),
        ("dictation", "providers_link", "providers"),
        ("privacy", "files_link", "diagnostics"),
        ("general", "memory_link", "privacy"),
        ("general", "audio_link", "audio"),
        ("privacy", "providers_link", "providers"),
        ("diagnostics", "recordings.recording_link", "privacy"),
    ],
)
def test_context_links_open_the_new_destination_without_saving(
    panel, monkeypatch, page, link, destination
):
    saves = []
    monkeypatch.setattr(panel_mod, "save_settings", saves.append)
    panel._resolve(panel.page(page), link).click()
    assert panel._stack.currentWidget() is panel._scrolls[destination]
    assert saves == []


def test_context_links_open_personality_and_telemetry_tabs_without_saving(panel, monkeypatch):
    saves = []
    monkeypatch.setattr(panel_mod, "save_settings", saves.append)
    panel.page("general").personality_link.click()
    assert panel._current_page_key == "conversation"
    assert panel.page("conversation").tabs.bar.currentIndex() == 3
    panel.page("privacy").telemetry_link.click()
    assert panel._current_page_key == "diagnostics"
    assert panel.page("diagnostics").tabs.bar.currentIndex() == 2
    assert saves == []


def test_personality_can_be_viewed_with_enter_without_closing_settings(panel, qapp):
    panel.show()
    panel.page("general").personality_link.click()
    page = panel.page("conversation").attitudes
    page._att_list.setCurrentRow(0)
    QTest.keyClick(page._att_list, Qt.Key_Return)
    assert panel.isVisible()
    assert page._name_edit.isReadOnly()
    assert page._text_edit.isReadOnly()
    assert page._text_edit.toPlainText()
    page._show_list()
    page.entries.search.setText(page._att_list.item(0).text())
    assert not page.entries.remove_button.isEnabled()
    assert page.entries.edit_button.isEnabled()


def test_custom_personality_preview_tracks_edits_as_plain_text(panel):
    page = panel.page("conversation")
    page.attitudes._add_attitude()
    page.attitudes._name_edit.setText("Personal")
    page.attitude_combo.setCurrentIndex(page.attitude_combo.findData("Personal"))
    page.attitudes._text_edit.setPlainText("Keep literal <tags> and speak calmly.")
    assert page.personality_preview.text() == "Keep literal <tags> and speak calmly."
    assert page.personality_preview.textFormat() == Qt.PlainText
    page.attitudes._show_list()
    page.attitudes.entries.remove_button.click()
    assert page.attitude_combo.currentData() == ""
    assert page.get_settings()["custom_attitudes"] == "[]"


def test_search_reveals_speaker_tuning_without_changing_its_value(panel, qapp):
    panel.show()
    slider = panel.page("audio").speakers._threshold_slider
    value = slider.value()
    panel._search.setText("Recognition threshold")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel.page("audio").tabs.bar.currentIndex() == 1
    assert slider.isVisible()
    assert slider.hasFocus()
    assert slider.value() == value


def test_a_folder_typed_before_diagnostics_is_opened_reaches_it(panel, tmp_path):
    panel.page("privacy").output_dir.setText(str(tmp_path))
    assert panel.page("diagnostics").recordings._recording_dir == str(tmp_path)


def test_recording_browser_uses_the_unsaved_privacy_folder(panel, tmp_path):
    import wave

    recording = tmp_path / "session.wav"
    with wave.open(str(recording), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 160)
    panel.page("diagnostics").capture.directory.setText(str(tmp_path / "debug"))
    panel.page("privacy").recording_enabled.setChecked(True)
    panel.page("privacy").output_dir.setText(str(tmp_path))
    panel.page("privacy").files_link.click()
    assert [row.entry.path for row in panel.page("diagnostics").recordings._rows] == [recording]
    assert load_settings()["recording_output_dir"] == ""
    panel.reject()
    assert load_settings()["recording_output_dir"] == str(tmp_path)


def test_disabling_recording_preserves_its_configuration(open_panel):
    saved = {
        "recording_enabled": True,
        "recording_mode": "inbound_only",
        "recording_channels": "separate",
        "recording_output_dir": "/tmp/roomkit-recording-test",
    }
    save_settings(saved)
    panel = open_panel()
    panel.page("privacy").recording_enabled.setChecked(False)
    assert not panel.page("privacy").mode.isEnabled()
    panel.reject()
    result = load_settings()
    assert {key: result[key] for key in saved} == {**saved, "recording_enabled": False}


def test_new_personality_can_be_selected_and_saved_without_leaving_conversation(panel):
    import json

    page = panel.page("conversation")
    page.tabs.bar.setCurrentIndex(1)
    page.attitudes._add_attitude()
    page.attitudes._name_edit.setText("Calm")
    page.attitudes._text_edit.setPlainText("Speak calmly.")
    page.attitude_combo.setCurrentIndex(page.attitude_combo.findData("Calm"))
    page.tabs.bar.setCurrentIndex(0)
    page.tabs.bar.setCurrentIndex(1)
    panel.reject()
    saved = load_settings()
    assert saved["selected_attitude"] == "Calm"
    assert {"name": "Calm", "text": "Speak calmly."} in json.loads(saved["custom_attitudes"])


def test_temporarily_missing_devices_and_models_are_not_cleared(open_panel, monkeypatch):
    monkeypatch.setattr(
        "roomkit_assistant.widgets.settings.audio_page._list_audio_devices", lambda: ([], [])
    )
    monkeypatch.setattr("roomkit_assistant.model_manager.is_vad_model_downloaded", lambda _: False)
    monkeypatch.setattr("roomkit_assistant.model_manager.is_smart_turn_downloaded", lambda: False)
    saved = {
        "input_device": 123,
        "output_device": 456,
        "vc_vad_model": "saved-vad",
        "vc_turn_detector": "smart-turn",
    }
    save_settings(saved)
    panel = open_panel()
    panel._sidebar.select_page("audio")
    assert "unavailable" in panel.page("audio").processing.input_combo.currentText()
    assert "unavailable" in panel.page("audio").processing.vad_model.currentText()
    panel.reject()
    result = load_settings()
    assert {key: result[key] for key in saved} == saved


# -- voice-channel local models ----------------------------------------------


@pytest.fixture
def all_models_downloaded(monkeypatch):
    """Pretend every local STT model is on disk."""
    import roomkit_assistant.model_manager as model_manager

    monkeypatch.setattr(model_manager, "is_model_downloaded", lambda _id: True)
    return model_manager


def test_vc_models_survive_a_session_in_realtime_mode(open_panel, all_models_downloaded):
    stt = all_models_downloaded.STT_MODELS[-1].id
    save_settings({"conversation_mode": "realtime", "vc_stt_model": stt})

    open_panel().reject()  # opens on General: Conversation is never shown

    assert load_settings()["vc_stt_model"] == stt


# -- revisiting a tab ----------------------------------------------------------


def _leave_and_come_back(panel, tab: str) -> None:
    panel._sidebar.select_page("general")
    panel._sidebar.select_page(tab)


def _pick(combo, data) -> None:
    combo.setCurrentIndex(combo.findData(data))


def test_revisiting_conversation_keeps_the_picked_attitude(open_panel):
    save_settings({"selected_attitude": "Professional"})
    panel = open_panel()
    combo = panel.page("conversation").attitude_combo
    panel._sidebar.select_page("conversation")

    combo.setCurrentIndex(combo.findText("Concise"))
    _leave_and_come_back(panel, "conversation")
    panel.reject()

    assert load_settings()["selected_attitude"] == "Concise"


def test_revisiting_conversation_keeps_the_picked_vc_models(open_panel, all_models_downloaded):
    stt_models = all_models_downloaded.STT_MODELS
    save_settings({"conversation_mode": "voice_channel", "vc_stt_model": stt_models[0].id})
    panel = open_panel()
    panel._sidebar.select_page("conversation")

    _pick(panel.page("conversation").voice._local.vc_stt_model, stt_models[1].id)
    _leave_and_come_back(panel, "conversation")
    panel.reject()

    assert load_settings()["vc_stt_model"] == stt_models[1].id


def test_revisiting_the_dictation_tab_keeps_the_picked_model(open_panel, all_models_downloaded):
    stt_models = all_models_downloaded.STT_MODELS
    save_settings({"stt_provider": "local", "stt_model": stt_models[0].id})
    panel = open_panel()
    panel._sidebar.select_page("dictation")

    _pick(panel.page("dictation")._model_combo, stt_models[1].id)
    _leave_and_come_back(panel, "dictation")
    panel.reject()

    assert load_settings()["stt_model"] == stt_models[1].id


@pytest.mark.parametrize(
    ("query", "tab", "field"),
    [
        ("whisper small", 0, "models.rows.whisper-small"),
        ("local LLMs llama.cpp", 1, "llms.search"),
        ("gradium component", 2, "components.rows.gradium"),
    ],
)
def test_library_search_clears_filters_and_opens_the_exact_item(panel, qapp, query, tab, field):
    panel.show()
    panel.activateWindow()
    qapp.processEvents()
    library = panel.page("models")
    library.models.search.setText("hidden model")
    library.models.category.setCurrentIndex(2)
    library.models.availability.setCurrentIndex(1)
    library.components.search.setText("hidden component")
    library.components.availability.setCurrentIndex(1)
    panel._search.setText(query)
    panel._search_results.activate_current()
    qapp.processEvents()
    target = panel._resolve(library, field)
    assert panel._stack.currentWidget() is panel._scrolls["models"]
    assert library.tabs.bar.currentIndex() == tab
    assert target.isVisibleTo(library)
    assert target.hasFocus()
    assert target.property("settingsSearchHit") is True


@pytest.mark.parametrize("source", ["conversation", "audio", "dictation"])
def test_model_library_links_keep_pending_edits_and_restore_the_model_tab(panel, source):
    panel.page("conversation").prompt.setPlainText("Still pending.")
    panel.page("models").tabs.bar.setCurrentIndex(1)
    panel.page("models").models.search.setText("no result")
    panel.page(source).models_link.click()
    assert panel._stack.currentWidget() is panel._scrolls["models"]
    assert panel.page("models").tabs.bar.currentIndex() == 0
    assert panel.page("models").models.search.text() == ""
    assert panel.page("conversation").prompt.toPlainText() == "Still pending."
    assert load_settings()["system_prompt"] != "Still pending."


@pytest.mark.parametrize("tab", [0, 1, 2])
def test_library_fits_the_minimum_window_width(panel, qapp, tab):
    panel.show()
    panel.resize(panel.minimumSize())
    panel._sidebar.select_page("models")
    panel.page("models").tabs.bar.setCurrentIndex(tab)
    qapp.processEvents()
    assert panel._scrolls["models"].horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize(
    ("query", "tab", "control"),
    [
        ("Recorded audio", 0, "recordings.search"),
        ("Pipeline capture", 1, "capture.stages"),
        ("Capture folder", 1, "capture.directory"),
        ("Telemetry tracing", 2, "telemetry.provider"),
    ],
)
def test_diagnostics_search_opens_the_matching_tab(panel, qapp, query, tab, control):
    panel.show()
    before = panel.page("diagnostics").get_settings()
    panel._search.setText(query)
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel._stack.currentWidget() is panel._scrolls["diagnostics"]
    assert panel.page("diagnostics").tabs.bar.currentIndex() == tab
    assert panel._resolve(panel.page("diagnostics"), control).hasFocus()
    assert panel.page("diagnostics").get_settings() == before


def test_collector_search_explains_disabled_export_without_enabling_it(panel, qapp):
    panel.show()
    panel._search.setText("Collector endpoint")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel.page("diagnostics").tabs.bar.currentIndex() == 2
    assert panel.page("diagnostics").telemetry.provider.hasFocus()
    assert panel.page("diagnostics").get_settings()["telemetry_provider"] == "none"
    assert "Choose OpenTelemetry" in panel._search_notice.text()


def test_privacy_link_returns_to_recordings_after_visiting_telemetry(panel):
    panel.page("diagnostics").tabs.bar.setCurrentIndex(2)
    panel.page("diagnostics").recordings.search.setText("no match")
    panel.page("privacy").files_link.click()
    assert panel.page("diagnostics").tabs.bar.currentIndex() == 0
    assert panel.page("diagnostics").recordings.search.text() == ""


def test_license_search_expands_the_license(panel, qapp):
    panel.show()
    panel._search.setText("MIT license")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel.page("about").license.button.isChecked()
    assert panel.page("about").license.button.hasFocus()


def test_long_recording_names_fit_narrow_settings_and_confirmation(panel, qapp, tmp_path):
    import wave

    filename = "session_4fe7cf2187424989b58a9f067121543c_" * 4 + "05_post_vad_speech_001.wav"
    path = tmp_path / filename
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00" * 160)
    panel.page("diagnostics").capture.directory.setText(str(tmp_path / "debug"))
    panel.page("privacy").output_dir.setText(str(tmp_path))
    panel.show()
    panel.resize(panel.minimumSize())
    panel.page("privacy").files_link.click()
    qapp.processEvents()
    browser = panel.page("diagnostics").recordings
    assert panel._scrolls["diagnostics"].horizontalScrollBar().maximum() == 0
    browser.delete_shown.click()
    qapp.processEvents()
    assert panel._scrolls["diagnostics"].horizontalScrollBar().maximum() == 0
    assert browser._confirm_filename.accessibleName() == filename
    assert browser._confirm_filename.toolTip() == str(path)
    assert "…" in browser._confirm_filename.text()
    # An actively written recording is retained; its error also fits the page.
    path.write_bytes(path.read_bytes() + b"\x00\x00")
    browser.confirm_delete.click()
    qapp.processEvents()
    assert path.exists()
    assert panel._scrolls["diagnostics"].horizontalScrollBar().maximum() == 0
    assert filename in browser.feedback.toolTip()


def test_conversation_mode_cards_support_clicks_and_arrow_keys(panel, qapp):
    panel.show()
    panel._sidebar.select_page("conversation")
    voice = panel.page("conversation").voice
    realtime = voice.mode_picker.options["realtime"]
    channel = voice.mode_picker.options["voice_channel"]
    # The whole card is clickable, including the whitespace below the description.
    QTest.mouseClick(channel, Qt.LeftButton, pos=channel.rect().bottomRight() - QPoint(20, 20))
    qapp.processEvents()
    assert voice.get_settings()["conversation_mode"] == "voice_channel"
    assert channel.isChecked() and not realtime.isChecked()
    assert voice._realtime.isHidden()
    assert not voice._vc_section.isHidden()
    channel.setFocus()
    QTest.keyClick(channel, Qt.Key_Left)
    assert voice.get_settings()["conversation_mode"] == "realtime"
    assert realtime.hasFocus()
    assert not voice._realtime.isHidden()
    QTest.keyClick(realtime, Qt.Key_Right)
    assert channel.isChecked() and channel.hasFocus()


def test_pipeline_summary_follows_all_three_provider_choices(panel):
    voice = panel.page("conversation").voice
    assert voice.vc_stt_provider.currentText().startswith("Sherpa-ONNX (local)")
    assert voice.get_settings()["vc_stt_provider"] == "local"
    assert [item.text() for item in voice.pipeline.providers] == [
        "Sherpa-ONNX",
        "Anthropic",
        "Pocket TTS",
    ]
    voice.vc_stt_provider.setCurrentIndex(2)
    voice.llm.provider.setCurrentIndex([v for _l, v in voice.llm.entries].index("llamacpp"))
    tts_ids = [value for _label, value in VC_TTS_PROVIDERS]
    voice.vc_tts_provider.setCurrentIndex(tts_ids.index("elevenlabs"))
    assert [item.text() for item in voice.pipeline.providers] == [
        "Deepgram",
        "llama.cpp",
        "ElevenLabs",
    ]


def test_mode_navigation_and_live_theme_preserve_pending_conversation_edits(panel, qapp):
    from roomkit_assistant.theme_live import apply_theme

    panel.show()
    panel._sidebar.select_page("conversation")
    voice = panel.page("conversation").voice
    voice.llm.fields["openai_model"].setCurrentText("custom-model")
    voice._realtime.openai_voice.setCurrentIndex(1)
    voice.llm.provider.setCurrentIndex(1)
    voice.mode_picker.options["voice_channel"].click()
    before = voice.get_settings()
    for theme in ("light", "dark"):
        voice.mode_picker.options["realtime"].click()
        apply_theme(theme)
        panel.page("conversation").tabs.bar.setCurrentIndex(1)
        panel.page("conversation").tabs.bar.setCurrentIndex(0)
        voice.mode_picker.options["voice_channel"].click()
        qapp.processEvents()
        assert voice.get_settings() == before
    # Appearance is the only setting saved immediately.
    assert load_settings()["conversation_mode"] == "realtime"
    panel.reject()
    assert load_settings()["conversation_mode"] == "voice_channel"
    assert load_settings()["vc_openai_model"] == "custom-model"


def test_conversation_cards_fit_minimum_window_width(panel, qapp):
    panel.show()
    panel.resize(panel.minimumSize())
    panel._sidebar.select_page("conversation")
    voice = panel.page("conversation").voice
    for mode in ("realtime", "voice_channel"):
        voice.mode_picker.set_value(mode)
        qapp.processEvents()
        assert panel._scrolls["conversation"].horizontalScrollBar().maximum() == 0
        for card in voice.mode_picker.options.values():
            assert card.height() >= 172
            for copy in card.findChildren(QLabel):
                assert card.rect().contains(copy.geometry())
    assert not hasattr(voice, "mode_combo")


def test_mode_cards_preserve_missing_local_models_until_replaced(open_panel, monkeypatch):
    import roomkit_assistant.model_manager as models

    monkeypatch.setattr(models, "is_model_downloaded", lambda _id: False)
    save_settings({"vc_stt_model": "missing-stt"})
    panel = open_panel()
    voice = panel.page("conversation").voice
    for mode in ("voice_channel", "realtime", "voice_channel"):
        voice.mode_picker.set_value(mode)
        assert voice.get_settings()["vc_stt_model"] == "missing-stt"
    assert "not downloaded" in voice._local.vc_stt_model.currentText()
    assert not voice._local._vc_stt_no_models.isHidden()
    # Availability can change while Settings is open; an explicit replacement clears the hint.
    monkeypatch.setattr(models, "is_model_downloaded", lambda _id: True)
    voice.refresh_vc_model_combos()
    voice._local.vc_stt_model.setCurrentIndex(0)
    assert voice._local._vc_stt_no_models.isHidden()


def test_provider_management_keeps_one_editor_open_and_masks_collapsed_keys(panel):
    from PySide6.QtWidgets import QLineEdit

    panel.show()
    panel._navigate("providers")
    page = panel.page("providers")
    assert all(not field.isVisible() for field in page.fields.values())
    page.cards["openai_api_key"].manage.click()
    page.fields["openai_api_key"].setText("pending-secret")
    page._reveals[0].click()
    page.cards["api_key"].manage.click()
    assert page.fields["api_key"].isVisible()
    assert not page.fields["openai_api_key"].isVisible()
    assert page.fields["openai_api_key"].echoMode() == QLineEdit.Password
    assert page.get_settings()["openai_api_key"] == "pending-secret"
    assert load_settings()["openai_api_key"] == ""
    page.cards["api_key"].manage.click()
    assert all(not field.isVisible() for field in page.fields.values())


def test_provider_component_and_key_status_are_distinct(panel, monkeypatch):
    import roomkit_assistant.widgets.settings.providers_page as providers_mod

    page = panel.page("providers")
    monkeypatch.setattr(providers_mod, "unavailable_reason", lambda _: None)
    page.refresh()
    assert page.cards["api_key"].status.text() == "No key"
    page.fields["api_key"].setText("pending-key")
    assert page.cards["api_key"].status.text() == "Key added"
    monkeypatch.setattr(providers_mod, "unavailable_reason", lambda _: "Component missing")
    page.refresh()
    assert page.cards["api_key"].status.text() == "Component needed"
    assert "Key added" in page.cards["api_key"].status.toolTip()
    assert "not tested" in page.cards["api_key"].status.toolTip()


@pytest.mark.parametrize("first", ["providers", "models"])
def test_downloads_use_the_hugging_face_token_before_settings_saves_it(panel, first):
    panel.page(first)  # either page may be opened first
    panel.page("providers").fields["huggingface_token"].setText(" hf_typed_now ")
    assert panel.page("models").llms.token() == "hf_typed_now"
    assert load_settings()["huggingface_token"] == ""


def test_downloads_use_the_saved_token_while_providers_was_never_opened(open_panel):
    save_settings({"huggingface_token": "hf_saved"})
    panel = open_panel()
    assert panel.page("models").llms.token() == "hf_saved"
    assert "providers" not in panel._page_widgets


def test_the_llama_cpp_provider_row_opens_the_llm_tab(panel):
    panel.page("providers").llamacpp.manage.click()
    assert panel._stack.currentWidget() is panel._scrolls["models"]
    assert panel.page("models").tabs.bar.currentIndex() == 1


def test_phone_settings_are_opt_in_and_own_the_line_password(open_panel):
    from PySide6.QtWidgets import QLineEdit

    from roomkit_assistant.settings import load_setting

    panel = open_panel()
    phone = panel.page("integrations").communications.calls
    assert not phone.enabled.isChecked()
    assert phone.profiles.choice.isEnabled()
    profiles = panel.page("agent_profiles")
    profiles.catalog.rows[0].manage.click()
    assert phone.duration.value() == 120
    password = panel.page("integrations").communications.sip.fields["phone_password"]
    assert password.isEnabled()  # Editing the account does not grant permission to call.
    assert password.echoMode() == QLineEdit.EchoMode.Password
    phone.enabled.setChecked(True)
    assert password.isEnabled()
    phone.duration.setValue(75)
    profiles.editor.instructions.setPlainText(
        "Présente-toi comme mon assistant vocal.\nPropose un rappel."
    )
    password.setText("dummy")
    contacts = panel.page("integrations").contacts_editor
    contacts.load()
    contacts.add.click()
    contacts.rows[0].name.setText("Marie")
    contacts.rows[0].number.setText("101")
    panel.reject()
    assert load_settings()["phone_password"] == "dummy"
    with pytest.raises(ValueError, match="secret"):
        load_setting("phone_password")
    panel = open_panel()
    phone = panel.page("integrations").communications.calls
    assert phone.enabled.isChecked()
    assert panel.page("integrations").contacts_editor.serialize() == "Marie = 101"
    assert phone.duration.value() == 75
    profiles = panel.page("agent_profiles")
    profiles.catalog.rows[0].manage.click()
    editor = profiles.editor
    assert editor.instructions.toPlainText().endswith("Propose un rappel.")
    editor.instructions.setPlainText("a" * 2001)
    assert editor.instruction_warning.text()
    editor.instructions.clear()
    assert not editor.instruction_warning.text()
    panel.page("integrations").communications.sip.fields["phone_password"].clear()
    panel.reject()
    assert load_settings()["phone_password"] == ""


def test_phone_agent_can_choose_gemini_4_live_and_keep_its_voice(open_panel, monkeypatch):
    from roomkit.providers.gemini import GeminiLiveProvider

    from roomkit_assistant.phone_profiles import selected_profile
    from roomkit_assistant.realtime_providers import build_realtime_provider
    from roomkit_assistant.widgets.settings.agent_presets import NewProfileDialog

    previous = [m for m in GeminiLiveProvider.available_models() if m.id != "gemini-4-live"]
    monkeypatch.setattr(GeminiLiveProvider, "available_models", lambda: previous)
    save_settings({"model": "gemini-3.8-live", "voice": "Aoede"})
    panel = open_panel()
    page = panel.page("agent_profiles")

    def create_blank(dialog):
        dialog.name.setText("Test")
        dialog.create_button.click()
        return dialog.result()

    monkeypatch.setattr(NewProfileDialog, "exec", create_blank)
    page.catalog.add_button.click()
    profiles = page.editor
    profiles.provider.setCurrentIndex(profiles.provider.findData("gemini"))
    assert profiles.model.currentText() == "gemini-3.8-live"
    profiles.model.setCurrentText("gemini-4-live")
    assert profiles.model.currentText() == "gemini-4-live"
    page.make_default.click()
    panel.reject()
    settings = load_settings()
    assert settings["model"] == "gemini-3.8-live"
    saved_page = open_panel().page("agent_profiles")
    saved_page.catalog.rows[1].manage.click()
    reopened = saved_page.editor
    assert reopened.model.currentText() == "gemini-4-live"
    assert reopened.voice.currentData() == "Aoede"
    chosen = selected_profile(settings).apply(settings)
    provider, voice, model = build_realtime_provider("gemini", {**chosen, "api_key": "test"})
    assert provider._model == model == "gemini-4-live"
    assert voice == "Aoede"


def test_phone_agent_profiles_keep_separate_voices_and_instructions(open_panel, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from roomkit_assistant.phone_profiles import selected_profile

    panel = open_panel()
    phone = panel.page("integrations").communications.calls
    phone.enabled.setChecked(True)
    page = panel.page("agent_profiles")
    page.catalog.rows[0].manage.click()
    page.editor.instructions.setPlainText("Default introduction")
    phone.prepare_greeting.setChecked(False)
    panel.page("integrations").communications.sip.fields["phone_password"].setText("trunk-secret")
    profiles = page.editor
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("Rendez-vous", True))
    page.duplicate.click()
    assert profiles.instructions.toPlainText() == "Default introduction"
    profiles.provider.setCurrentIndex(profiles.provider.findData("openai_live"))
    assert profiles.model.count() and profiles.voice.count()
    profiles.instructions.setPlainText("Présente-toi au nom de Sylvain.")
    selected = profiles.voice.currentData()
    assert phone.profiles.choice.currentIndex() == 0
    phone.profiles.choice.setCurrentIndex(1)
    panel.reject()
    saved = load_settings()
    assert "trunk-secret" not in saved["agent_profiles"]
    agent = selected_profile(saved)
    assert agent.name == "Rendez-vous"
    assert agent.provider == "openai_live" and agent.voice == selected
    assert agent.instructions == "Présente-toi au nom de Sylvain."
    panel = open_panel()
    phone = panel.page("integrations").communications.calls
    assert not phone.prepare_greeting.isChecked()
    assert phone.profiles.choice.currentText() == agent.name
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    assert page.editor.instructions.toPlainText() == agent.instructions
    page.back.click()
    assert not page.catalog.rows[1].remove_button.isEnabled()
    phone.profiles.choice.setCurrentIndex(0)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    page.catalog.rows[1].remove_button.click()
    assert phone.profiles.choice.count() == 1
    panel.reject()
    saved = load_settings()
    assert "Rendez-vous" not in saved["agent_profiles"]
    assert saved["phone_profile_id"] == "conversation"
    assert selected_profile(saved).instructions == "Default introduction"


def test_phone_identity_and_codec_survive_reopening(open_panel):
    panel = open_panel()
    sip = panel.page("integrations").communications.sip
    sip.set_expanded(True)
    assert not sip.advanced.button.isChecked()
    sip.advanced.button.click()
    assert sip.codec.currentText() == "G722"
    assert sip.auto_from.isChecked() and sip.from_uri.isReadOnly()
    sip.fields["phone_host"].setText("proxy.example")
    sip.fields["phone_user"].setText("alice")
    assert sip.from_uri.text() == "sip:alice@proxy.example"
    sip.auto_from.setChecked(False)
    assert not sip.from_uri.isReadOnly()
    sip.from_uri.setText("bad")
    assert sip.warning.text()
    sip.from_uri.setText("sip:101@identity.example")
    assert not sip.warning.text()
    sip.fields["phone_user"].setText("bob")
    sip.fields["phone_port"].setText("5070")
    sip.codec.setCurrentText("PCMA")
    assert sip.from_uri.text() == "sip:101@identity.example"
    panel.reject()

    panel = open_panel()
    sip = panel.page("integrations").communications.sip
    assert sip.codec.currentText() == "PCMA"
    assert sip.fields["phone_port"].text() == "5070"
    assert not sip.auto_from.isChecked()
    assert sip.from_uri.text() == "sip:101@identity.example"
    sip.auto_from.setChecked(True)
    assert sip.from_uri.text() == "sip:bob@proxy.example"
    sip.fields["phone_host"].setText("pbx.example")
    assert sip.from_uri.text() == "sip:bob@pbx.example"
    sip.auto_from.setChecked(False)
    assert sip.from_uri.text() == "sip:101@identity.example"
    panel.reject()


@pytest.mark.parametrize("first", ["integrations", "tools_skills"])
def test_tool_search_is_only_in_general_and_edits_stay_shared(panel, qapp, first):
    from roomkit_assistant.widgets.settings.tool_search_section import ToolSearchSection

    panel.resize(820, 620)
    panel.show()
    panel._navigate(first)
    panel._navigate("tools_skills:general")
    catalog = panel.page("tools_skills")
    search = catalog.tool_search
    assert search.isVisible()
    assert not search.threshold.isVisible()
    search.advanced.button.click()
    assert search.threshold.isVisible()
    search.threshold.setValue(37)
    catalog.tools.toggles["web_search"].setChecked(False)
    for tab in ("tools", "mcp", "cli", "skills"):
        panel._navigate(f"tools_skills:{tab}")
        qapp.processEvents()
        assert not search.isVisible()
        assert not panel._scrolls["tools_skills"].horizontalScrollBar().maximum()
    panel._navigate("integrations:accounts")
    services = panel.page("integrations")
    assert panel.findChildren(ToolSearchSection) == [search]
    assert not search.isVisible()
    assert services.mcp is catalog.mcp
    assert services.tools is catalog.tools
    assert services.communications.send is catalog.tools.toggles["send_message"]
    services.communications.send.setChecked(False)
    panel._navigate("tools_skills:general")
    assert search.threshold.isVisible() and search.threshold.value() == 37
    panel.accept()
    settings = load_settings()
    assert settings["tool_search_threshold"] == 37
    assert "web_search" in settings["disabled_tools"]
    assert "send_message" in settings["disabled_tools"]


def test_apple_folders_link_opens_builtin_tools(panel, qapp, monkeypatch):
    from roomkit_assistant import apple_mail

    monkeypatch.setattr(apple_mail, "available", lambda: True)
    panel.show()
    panel.activateWindow()
    panel._navigate("integrations:accounts")
    services = panel.page("integrations")
    services.account_tabs.bar.setCurrentIndex(2)
    services.apple.manage.click()
    qapp.processEvents()
    tools = panel.page("tools_skills").tools
    assert panel._current_page_key == "tools_skills"
    assert tools.sections["Files"].button.isChecked()
    assert tools.add_folder.isVisible() and tools.add_folder.hasFocus()


@pytest.mark.parametrize(
    ("query", "control"),
    [
        ("seuil outils", "threshold"),
        ("tool search token budget", "tokens"),
        ("tool search context window", "window_pct"),
    ],
)
def test_search_opens_the_requested_tool_search_limit(panel, qapp, query, control):
    panel.show()
    panel.activateWindow()
    panel._search.setText(query)
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel._current_page_key == "tools_skills"
    section = panel.page("tools_skills").tool_search
    assert section.advanced.button.isChecked()
    assert getattr(section, control).hasFocus()


def stored():
    qs = QSettings()
    return {key: qs.value(key) for key in qs.allKeys() if key.startswith("room/")}


def visit_every_page(panel):
    for spec in PAGE_SPECS:
        panel.page(spec.key)


def test_looking_at_every_page_changes_nothing(open_panel):
    save_settings({"voice": "Puck", "disabled_tools": "[]"})
    before, settings = stored(), load_settings()
    panel = open_panel()
    visit_every_page(panel)
    panel.reject()
    # Only these two are worked out from older settings until a first save.
    assert stored().keys() - before.keys() <= {"room/whatsapp_enabled", "room/account_tools"}
    assert load_settings() == settings


def test_a_setting_changed_elsewhere_while_settings_is_open_is_kept(open_panel):
    # A skill finishes installing after another Settings window closed, for example.
    panel = open_panel()
    visit_every_page(panel)
    source = json.dumps([{"type": "local", "path": "/skills/demo"}])
    save_settings({"skill_sources": source, "inference_device": "cuda"})
    field = panel.page("tools_skills").tool_search.mode
    field.setCurrentIndex(field.findData("off"))
    panel.reject()
    after = load_settings()
    assert after["tool_search_mode"] == "off"  # the edit
    assert after["skill_sources"] == source and after["inference_device"] == "cuda"


def test_a_choice_no_longer_offered_is_saved_as_shown(open_panel):
    save_settings({"provider": "gemini", "voice": "Retired"})
    panel = open_panel()
    panel.page("conversation")
    panel.reject()
    assert load_settings()["voice"] not in ("", "Retired")


def test_editing_mcp_servers_keeps_the_accounts_of_an_older_version(open_panel):
    key = "apple-mail-" + "4" * 32
    mail = {"auth": "apple", "transport": "apple_mail", "id": key, "enabled": True}
    notes = {"name": "notes", "transport": "stdio", "command": "notes", "id": "n", "enabled": True}
    QSettings().setValue("room/mcp_servers", json.dumps([mail, notes]))
    panel = open_panel()
    mcp = panel.page("tools_skills").mcp
    mcp._servers[0]["command"] = "notes --all"
    panel.reject()
    after = load_settings()
    assert json.loads(after["account_tools"])[0]["id"] == key
    assert [s["command"] for s in json.loads(after["mcp_servers"])] == ["notes --all"]
