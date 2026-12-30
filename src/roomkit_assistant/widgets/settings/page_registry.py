"""Stable settings page identities shared by navigation and the page stack."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtWidgets import QWidget

from roomkit_assistant import apple_mail
from roomkit_assistant.components import components
from roomkit_assistant.widgets.settings.about_page import _AboutPage
from roomkit_assistant.widgets.settings.agent_profiles import AgentProfilesPage
from roomkit_assistant.widgets.settings.audio_page import AudioPage
from roomkit_assistant.widgets.settings.conversation_page import ConversationPage
from roomkit_assistant.widgets.settings.diagnostics_page import DiagnosticsPage
from roomkit_assistant.widgets.settings.dictation_page import _DictationPage
from roomkit_assistant.widgets.settings.general_page import _GeneralPage
from roomkit_assistant.widgets.settings.integrations_page import INTEGRATION_TABS, IntegrationsPage
from roomkit_assistant.widgets.settings.library_page import LibraryPage
from roomkit_assistant.widgets.settings.model_library import model_groups
from roomkit_assistant.widgets.settings.privacy_page import PrivacyPage
from roomkit_assistant.widgets.settings.providers_page import (
    PROVIDERS,
    ProvidersPage,
    credential_name,
)
from roomkit_assistant.widgets.settings.search import SearchTarget
from roomkit_assistant.widgets.settings.tools_skills_page import TOOL_TABS, ToolsSkillsPage
from roomkit_assistant.widgets.settings.wakeword_page import _WakeWordPage


@dataclass(frozen=True)
class PageSpec:
    key: str
    title: str
    group: str
    icon: str
    create: Callable[[dict], QWidget]
    refresh: str = ""
    search: tuple[SearchTarget, ...] = ()


def _apple_targets() -> tuple[SearchTarget, ...]:
    if not apple_mail.available():
        return ()
    tabs = (("tabs", INTEGRATION_TABS["accounts"]), ("account_tabs", 2))
    return (
        SearchTarget("Apple Mail", "account comptes iCloud courriel courrier", "apple.mail", tabs),
        SearchTarget("iCloud Drive", "Apple files folders dossiers", "apple.add_folder", tabs),
        SearchTarget("Apple Calendar", "iCloud calendrier agenda", "apple.calendar", tabs),
        SearchTarget("Apple Reminders", "iCloud", "apple.reminders", tabs, aliases=("rappels",)),
    )


PAGE_SPECS = (
    PageSpec(
        "general",
        "General",
        "Workspace",
        "squares-2x2",
        _GeneralPage,
        search=(
            SearchTarget(
                "Appearance & theme", "light dark clair sombre apparence", "theme_picker"
            ),
            SearchTarget(
                "Assistant shortcut",
                "hotkey keyboard raccourci clavier",
                "assistant_hotkey",
                fallback="assistant_hotkey_enabled",
                unavailable="Enable the assistant shortcut to change its keys.",
            ),
            SearchTarget(
                "Enable assistant shortcut", "hotkey activer raccourci", "assistant_hotkey_enabled"
            ),
            SearchTarget(
                "Spoken language",
                "language transcription speech recognition stt detect",
                "spoken_language",
            ),
        ),
    ),
    PageSpec(
        "conversation",
        "Conversation",
        "Workspace",
        "chat-bubble",
        ConversationPage,
        "refresh",
        search=(
            SearchTarget(
                "Default conversation agent",
                "profil agent pour nouvelles conversations chat Live par défaut",
                "agent",
            ),
            SearchTarget(
                "Conversation mode",
                "AI provider realtime voice channel intelligence Fish Audio Gemini Live Duplex",
                "voice.mode_picker",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Text chat model",
                "typed messages text chat written discussion texte écrit llm model modèle",
                "text_chat.llm.provider",
                (("tabs", 1),),
            ),
            SearchTarget(
                "Task model",
                "tasks automation automations manual activity agent modèle tâches automatisations",
                "tasks.llm.provider",
                (("tabs", 4),),
            ),
            SearchTarget(
                "Image generation",
                "images draw drawing picture illustration génération d'images dessin "
                "openai gemini nano banana grok imagine muse",
                "images.provider",
                (("tabs", 2),),
            ),
            SearchTarget(
                "System instructions",
                "system prompt instructions système",
                "prompt",
                (("tabs", 3),),
            ),
            SearchTarget(
                "Default personality",
                "attitudes persona personnalité ton",
                "attitude_combo",
                (("tabs", 3),),
            ),
            SearchTarget(
                "Personality presets",
                "attitudes custom personnalités",
                "attitudes",
                (("tabs", 3),),
            ),
            SearchTarget(
                "Listen · STT",
                "transcription speech recognition reconnaissance vocale "
                "Sherpa-ONNX Whisper Parakeet MLX Audio Cohere Transcribe Nano live previews",
                "voice.vc_stt_provider",
                (("tabs", 0), ("voice.pipeline_tabs", 0)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to configure transcription.",
            ),
            SearchTarget(
                "Think · LLM",
                "language model intelligence modèle langage",
                "voice.llm.provider",
                (("tabs", 0), ("voice.pipeline_tabs", 1)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to configure reasoning.",
            ),
            SearchTarget(
                "Thinking & effort",
                "reasoning effort thinking réflexion raisonnement claude gemini",
                "voice.llm.reasoning",
                (("tabs", 0), ("voice.pipeline_tabs", 1)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode with Claude or Gemini to set "
                "thinking and effort.",
            ),
            SearchTarget(
                "Speak · TTS",
                "speech synthesis voix synthèse phonon streaming start speaking full reply",
                "voice.vc_tts_provider",
                (("tabs", 0), ("voice.pipeline_tabs", 2)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to configure speech synthesis.",
            ),
            SearchTarget(
                "Audio tags",
                "expressive voice whisper laugh sigh tags delivery elevenlabs gemini",
                "voice._cloud.vc_tts_audio_tags",
                (("tabs", 0), ("voice.pipeline_tabs", 2)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to let the assistant direct its voice.",
            ),
            SearchTarget(
                "Agent behavior",
                "turn taking jev thinker speaking decision",
                "voice._agent.speak_policy",
                (("tabs", 0), ("voice.pipeline_tabs", 3)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to configure agent behavior.",
            ),
            SearchTarget(
                "Assistant role",
                "role rôle jev classifier deciding what it is asked questions owner",
                "voice._agent.agent_role",
                (("tabs", 0), ("voice.pipeline_tabs", 3)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode and a deciding model to set its role.",
            ),
            SearchTarget(
                "Voice background tasks model",
                "work in the background tasks worker llm model tâches de fond",
                "voice._agent.tasks_llm.provider",
                (("tabs", 0), ("voice.pipeline_tabs", 3)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to configure background tasks.",
            ),
            SearchTarget(
                "Barge-in",
                "interruption interrompre semantic",
                "voice.vc_interruption_mode",
                (("tabs", 0), ("voice.pipeline_tabs", 0)),
                fallback="voice.mode_picker",
                unavailable="Select Voice Channel mode to configure barge-in here.",
            ),
        ),
    ),
    PageSpec(
        "agent_profiles",
        "Agent profiles",
        "Workspace",
        "cube",
        AgentProfilesPage,
        search=(
            SearchTarget(
                "Manage agent profiles",
                "profil agent profils agents phone agents "
                "voice model voix modèle instructions duplicate dupliquer "
                "agent tools outils personnalité effective permissions droits accès WhatsApp "
                "used in assignments affectations réaffecter",
                "catalog.search",
            ),
            SearchTarget(
                "Agent profiles → Manage → Memory",
                "profil mémoire historique history context contexte",
                "catalog.search",
            ),
        ),
    ),
    PageSpec(
        "audio",
        "Audio & voice",
        "Workspace",
        "waveform",
        AudioPage,
        "refresh",
        search=(
            SearchTarget(
                "Microphone",
                "input device entrée micro périphérique",
                "processing.input_combo",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Audio output",
                "speaker output device haut parleur sortie",
                "processing.output_combo",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Lower other apps",
                "duck music volume quieter baisser musique son autres applications",
                "processing.lower_other_apps",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Other apps' level",
                "duck level dB volume niveau autres applications",
                "processing.lower_other_apps_level",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Join a call",
                "call meeting Zoom Meet Teams appel réunion roomkit microphone",
                "processing.join_call",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Transcribe call audio only",
                "STT transcription réunion Voice Channel",
                "processing.call_transcription_only",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Echo cancellation", "AEC écho webrtc speex", "processing.aec", (("tabs", 0),)
            ),
            SearchTarget(
                "Noise reduction",
                "denoise rnnoise gtcrn dpdfnet bruit",
                "processing.denoise",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Voice detection",
                "VAD détection parole silero",
                "processing.vad_model",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Silence (ms)",
                "VAD voice detection tuning silence fin de parole",
                "processing.vad_silence_ms",
                (("tabs", 0),),
                "processing.vad_advanced",
                "processing.vad_model",
                "Choose a VAD or use offline Sherpa-ONNX, MLX Audio or Azure MAI-Transcribe.",
            ),
            SearchTarget(
                "Voice detection threshold",
                "VAD threshold seuil sensibilité advanced",
                "processing.vad_threshold",
                (("tabs", 0),),
                "processing.vad_advanced",
                "processing.vad_model",
                "Select a voice detection model to tune its threshold.",
            ),
            SearchTarget(
                "Turn detector",
                "smart turn fin parole",
                "processing.turn_detector",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Inference device",
                "CPU GPU CUDA CoreML",
                "processing.inference_device",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Speaker recognition",
                "speakers identification diarization enrollment locuteurs voix",
                "speakers._enable_cb",
                (("tabs", 1),),
            ),
            SearchTarget(
                "Speaker model",
                "speaker local identification modèle locuteur",
                "speakers._model_combo",
                (("tabs", 1),),
            ),
            SearchTarget(
                "Recognition threshold",
                "speaker sensitivity seuil reconnaissance locuteur",
                "speakers._threshold_slider",
                (("tabs", 1),),
                "speakers.threshold_advanced",
            ),
            SearchTarget(
                "Primary speaker",
                "listen only primary speaker principal locuteur",
                "speakers._primary_cb",
                (("tabs", 1),),
            ),
            SearchTarget(
                "Your name with Meta Muse",
                "muse speaker first voice nom première voix",
                "speakers._muse.user_name",
                (("tabs", 1),),
            ),
        ),
    ),
    PageSpec(
        "dictation",
        "Dictation",
        "Workspace",
        "microphone",
        _DictationPage,
        "refresh_model_combo",
        search=(
            SearchTarget("Enable dictation", "dictée activer activation", "enabled"),
            SearchTarget("Dictation provider", "dictée transcription STT local", "stt_provider"),
            SearchTarget(
                "Dictation shortcut",
                "dictée hotkey raccourci clavier",
                "hotkey",
                fallback="enabled",
                unavailable="Enable dictation to change its shortcut.",
            ),
            SearchTarget(
                "Dictation local model",
                "dictée modèle téléchargé whisper parakeet",
                "_model_combo",
                fallback="stt_provider",
                unavailable="Select Local to choose a dictation model.",
            ),
            SearchTarget("Dictation language", "dictée langue français english", "language"),
            SearchTarget(
                "Translate dictation to English",
                "dictée traduction anglais whisper",
                "translate",
                fallback="stt_provider",
                unavailable="Translation requires Local dictation with a Whisper model.",
            ),
        ),
    ),
    PageSpec(
        "wakeword",
        "Wake Word",
        "Workspace",
        "bolt",
        _WakeWordPage,
        "refresh",
        search=(
            SearchTarget("Wake phrases", "mot réveil éveil phrase activation", "_phrases"),
            SearchTarget("Wake word recognizer", "mot réveil éveil kroko tinyasr", "_engine"),
            SearchTarget(
                "Wake word model", "mot réveil éveil kroko modèle fichiers prérequis", "_model_row"
            ),
            SearchTarget(
                "Listen for the wake word",
                "mot réveil éveil activer écouter hands-free",
                "_enabled",
                fallback="_phrases",
                unavailable="Type a phrase and download its model to listen for it.",
            ),
            SearchTarget("Cancel Mac playback echo", "music browser wake word AEC", "_playback"),
            SearchTarget("Wake word sensitivity", "mot réveil sensibilité phrase", "_sensitivity"),
            SearchTarget(
                "Automatic hangup", "idle session timeout raccrocher silence", "_hangup_enabled"
            ),
            SearchTarget(
                "Quiet hours for automations",
                "silence nuit heures silencieuses events audio automatisations",
                "quiet_enabled",
            ),
            SearchTarget(
                "Quiet period",
                "idle timeout délai silence raccrocher",
                "_hangup_seconds",
                fallback="_hangup_enabled",
                unavailable="Enable automatic hangup to change its delay.",
            ),
        ),
    ),
    PageSpec(
        "providers",
        "Providers & keys",
        "Capabilities",
        "plug",
        ProvidersPage,
        "refresh",
        search=tuple(
            SearchTarget(
                f"{name} {credential_name(key)}",
                f"{uses} clé clef jeton token credentials secret fournisseur",
                f"fields.{key}",
            )
            for key, name, uses in PROVIDERS
        ),
    ),
    PageSpec(
        "models",
        "Models & components",
        "Capabilities",
        "layers",
        LibraryPage,
        "refresh",
        search=(
            SearchTarget(
                "Download local models",
                "AI Models modèles télécharger whisper pocket phonon vui VAD TTS STT smart turn",
                "models.search",
                (("tabs", 0),),
            ),
            SearchTarget(
                "Local LLMs (llama.cpp)",
                "GGUF Hugging Face llama.cpp LLM modèles locaux télécharger recommended "
                "recommandés search recherche quantization quant RAM mémoire memory",
                "llms.search",
                (("tabs", 1),),
            ),
            SearchTarget(
                "Local LLMs (Uzu)",
                "Mirai Uzu LLM modèles locaux télécharger Metal Vulkan vision reasoning",
                "llms.mirai_search",
                (("tabs", 1),),
            ),
            SearchTarget(
                "Install components",
                "backends extras installer composants dependencies dépendances",
                "components.search",
                (("tabs", 2),),
            ),
            *(
                SearchTarget(
                    model.name,
                    f"local model modèles télécharger {group.title} {model.detail}",
                    f"models.rows.{model.id}",
                    (("tabs", 0),),
                )
                for group in model_groups()
                for model in group.models
            ),
            *(
                SearchTarget(
                    f"{component.title} component",
                    f"install backend extra composant {component.description}",
                    f"components.rows.{component.extra}",
                    (("tabs", 2),),
                )
                for component in components()
            ),
        ),
    ),
    PageSpec(
        "tools_skills",
        "Tools & Skills",
        "Capabilities",
        "command-line",
        ToolsSkillsPage,
        "refresh",
        search=(
            SearchTarget(
                "Installed skills",
                "compétences activation instructions activer skills",
                "skills._my_skills_tab.search",
                (("tabs", TOOL_TABS["skills"]),),
                fallback="skills._my_skills_tab.empty.button",
            ),
            SearchTarget(
                "Online skills · skills.sh",
                "compétences skills marketplace recherche installer en ligne",
                "skills._marketplace_tab._search_input",
                (("tabs", TOOL_TABS["skills"]),),
            ),
            SearchTarget(
                "Skill sources",
                "sources compétences repository dépôt git local folder dossier",
                "skills.sources.search",
                (("tabs", TOOL_TABS["skills"]),),
                fallback="skills.sources.empty.button",
            ),
            SearchTarget(
                "MCP servers",
                "serveurs outils integrations OAuth autorisation skills compétences publiées "
                "instructions consignes headers en-têtes authorization bearer token basic api key",
                "mcp.catalog.search",
                (("tabs", TOOL_TABS["mcp"]),),
                fallback="mcp.catalog.empty.button",
            ),
            SearchTarget(
                "Install MCP bundle",
                "MCPB installer paquet extension serveur local",
                "mcp.install_button",
                (("tabs", TOOL_TABS["mcp"]),),
            ),
            SearchTarget(
                "Discover MCP servers",
                "registry registre catalogue découvrir serveurs MCPB",
                "mcp.discover.search",
                (("tabs", TOOL_TABS["mcp"]),),
            ),
            SearchTarget(
                "CLI tools",
                "command line outils commandes integrations environment variables",
                "cli.catalog.search",
                (("tabs", TOOL_TABS["cli"]),),
                fallback="cli.catalog.empty.button",
            ),
            SearchTarget(
                "Built-in tools",
                "outils intégrés activer désactiver built-in tools enable disable bureau "
                "desktop clipboard presse-papiers screen écran timers minuteries",
                "tools.first_toggle",
                (("tabs", TOOL_TABS["tools"]),),
                aliases=("tools", "outils", "outils intégrés"),
            ),
            SearchTarget(
                "Local network tools",
                "network_devices network_check réseau local appareils diagnostic "
                "Bonjour mDNS UPnP Google Home Cast",
                "tools.network_access",
                (("tabs", TOOL_TABS["tools"]),),
            ),
            SearchTarget(
                "File folders",
                "fichiers dossiers files folders read lire pdf downloads téléchargements "
                "documents bureau desktop",
                "tools.add_folder",
                (("tabs", TOOL_TABS["tools"]),),
            ),
            SearchTarget(
                "Calendar provider",
                "get_agenda Apple calendar appointments meetings",
                "tools.agenda.calendar",
                (("tabs", TOOL_TABS["tools"]),),
                fallback="tools.toggles.get_agenda",
                unavailable="Enable Daily agenda and install a compatible provider.",
            ),
            SearchTarget(
                "Reminders provider",
                "get_reminders Apple reminders local automations",
                "tools.agenda.reminders",
                (("tabs", TOOL_TABS["tools"]),),
                fallback="tools.toggles.get_reminders",
                unavailable="Enable Open reminders and install a compatible provider.",
            ),
            SearchTarget(
                "Route provider",
                "get_route maps directions travel distance OSRM Photon GraphHopper",
                "tools.maps.provider",
                (("tabs", TOOL_TABS["tools"]),),
                fallback="tools.toggles.get_route",
                unavailable="Turn on Travel estimates to select a provider.",
            ),
            SearchTarget(
                "Stock follow-ups",
                "stocks alerts shares symbol ticker exchange price Twelve Data API key",
                "tools.stocks.provider",
                (("tabs", TOOL_TABS["tools"]),),
                fallback="tools.toggles.manage_watches",
                unavailable="Turn on Follow-ups and install roomkit-tools with stock support.",
            ),
            SearchTarget(
                "Weather provider",
                "get_weather météo prévisions ville city forecast Open-Meteo OpenWeatherMap",
                "tools.weather.provider",
                (("tabs", TOOL_TABS["tools"]),),
                fallback="tools.toggles.get_weather",
                unavailable="Turn on Weather and forecasts to select a provider.",
            ),
            SearchTarget(
                "Web search",
                "web recherche internet search fetch page exa openai",
                "tools.search_provider",
                (("tabs", TOOL_TABS["tools"]),),
            ),
            SearchTarget(
                "Tool search",
                "find_tools automatic catalogue recherche outils",
                "tool_search.mode",
                (("tabs", TOOL_TABS["general"]),),
                aliases=("recherche d’outils",),
            ),
            SearchTarget(
                "Tool search threshold",
                "realtime tool count seuil nombre outils",
                "tool_search.threshold",
                (("tabs", TOOL_TABS["general"]),),
                disclosure="tool_search.advanced",
                fallback="tool_search.mode",
                unavailable="Choose Automatic or Always search to adjust the threshold.",
            ),
            SearchTarget(
                "Tool search token budget",
                "Voice Channel tokens budget jetons",
                "tool_search.tokens",
                (("tabs", TOOL_TABS["general"]),),
                disclosure="tool_search.advanced",
                fallback="tool_search.mode",
                unavailable="Choose Automatic to adjust the token budget.",
            ),
            SearchTarget(
                "Tool search context window",
                "Voice Channel share percentage fenêtre contexte",
                "tool_search.window_pct",
                (("tabs", TOOL_TABS["general"]),),
                disclosure="tool_search.advanced",
                fallback="tool_search.mode",
                unavailable="Choose Automatic to adjust the context share.",
            ),
        ),
    ),
    PageSpec(
        "integrations",
        "Integrations",
        "Capabilities",
        "sparkles",
        IntegrationsPage,
        "refresh",
        search=(
            SearchTarget(
                "Google account and Workspace",
                "comptes connexion sign in OAuth Gmail Calendar agenda Drive Docs Sheets Slides "
                "Chat Tasks People contacts MCP",
                "accounts.sign_in",
                (("tabs", INTEGRATION_TABS["accounts"]), ("account_tabs", 0)),
                fallback="accounts.verify",
            ),
            SearchTarget(
                "Microsoft account and services",
                "comptes connexion OAuth Entra Graph Outlook mail calendrier agenda OneDrive "
                "contacts tâches To Do Microsoft 365",
                "microsoft.sign_in",
                (("tabs", INTEGRATION_TABS["accounts"]), ("account_tabs", 1)),
                fallback="microsoft.verify",
            ),
            *_apple_targets(),
            SearchTarget(
                "ACP agents",
                "agents projets code roomkit-code Claude Code Codex install adapter adaptateur",
                "acp.catalog.search",
                (("tabs", INTEGRATION_TABS["acp"]),),
                fallback="acp.catalog.empty.button",
            ),
            SearchTarget(
                "Enable WhatsApp",
                "communications activer désactiver",
                "communications.whatsapp_enabled",
                (("tabs", INTEGRATION_TABS["communications"]),),
            ),
            SearchTarget(
                "WhatsApp groups",
                "communications groupe groupes mentions agent réponses contexte",
                "communications.groups.load",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Enable WhatsApp and check the linked account to load groups.",
            ),
            SearchTarget(
                "WhatsApp account",
                "communications accounts comptes appareil connexion appairage QR code link",
                "communications.whatsapp.button",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Enable WhatsApp and open Configure WhatsApp to check the link.",
            ),
            SearchTarget(
                "WhatsApp account role",
                "communications owner verify vérifier numéro code propriétaire dédié "
                "assistant matcha permissions role rôle",
                "communications.access.role",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Link a WhatsApp account before choosing its role.",
            ),
            SearchTarget(
                "Unlink WhatsApp",
                "communications dissocier déconnecter changer de compte switch change account",
                "communications.whatsapp.unlink_button",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Unlink is available when WhatsApp is on and an account is linked.",
            ),
            SearchTarget(
                "SIP account",
                "communications accounts comptes téléphone trunk proxy codec identifiant password",
                "communications.sip.fields.phone_host",
                (("tabs", INTEGRATION_TABS["communications"]),),
                disclosure="communications.sip",
            ),
            SearchTarget(
                "Phone calls",
                "communications appels sortants téléphone SIP WhatsApp telephony_call",
                "communications.calls.enabled",
                (("tabs", INTEGRATION_TABS["communications"]),),
                aliases=("appels",),
            ),
            SearchTarget(
                "Call agent",
                "communications agent téléphonique profil outgoing default sélection voice",
                "communications.calls.profiles.choice",
                (("tabs", INTEGRATION_TABS["communications"]),),
            ),
            SearchTarget(
                "Greeting and duration",
                "communications appels durée limite greeting maximum call duration",
                "communications.calls.duration",
                (("tabs", INTEGRATION_TABS["communications"]),),
                disclosure="communications.calls.agent",
                fallback="communications.calls.enabled",
                unavailable="Allow phone calls to configure the greeting and duration.",
            ),
            SearchTarget(
                "WhatsApp calls",
                "communications appels téléphone voix",
                "communications.whatsapp_calls",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Enable WhatsApp to configure calls.",
            ),
            SearchTarget(
                "WhatsApp messages",
                "communications envoyer envoi message texte privé send_message",
                "communications.whatsapp_messages",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Enable WhatsApp to configure messages.",
            ),
            SearchTarget(
                "WhatsApp guests",
                "communications invités utilisateurs autorisés demandes accès contacts privés "
                "guest access requests approbation autoriser accueil bienvenue welcome "
                "notify desktop notification alerte bureau permissions invités guest calls "
                "appels photos voice notes vocales réponses vocales web search",
                "communications.guests.number",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Choose a dedicated assistant and verify your number first.",
            ),
            SearchTarget(
                "WhatsApp private replies to owner",
                "communications messages privés propriétaire vérifié assistant dédié "
                "matcha réponses conversation personnelle saisie typing owner chat "
                "photos images notes vocales vocaux audio voice notes réaction yeux thinking "
                "mémoire memory remember history effacer historique accueil bienvenue welcome "
                "reply mode réponses vocales adaptatif adaptive synthèse vocale tts "
                "answer my WhatsApp calls incoming calls appels entrants décrocher "
                "text me during calls texto pendant l’appel recherche web search",
                "communications.access.private_chat.toggle",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Choose a dedicated assistant and verify your number first.",
            ),
            SearchTarget(
                "Chat with Assistant on WhatsApp",
                "communications self-chat message yourself notes à soi-même assistant à distance",
                "communications.self_chat.toggle",
                (("tabs", INTEGRATION_TABS["communications"]),),
                fallback="communications.whatsapp_fallback",
                unavailable="Enable WhatsApp and check the linked account and provider.",
            ),
            SearchTarget(
                "Contacts",
                "communications WhatsApp carnet numéros annuaire directory whatsapp_find_contact",
                "communications.manage_contacts",
                (("tabs", INTEGRATION_TABS["communications"]),),
            ),
            SearchTarget(
                "Manage contacts",
                "communications saved contacts enregistrés gérer ajouter modifier supprimer "
                "nom numéro add edit remove phone number",
                "contacts_editor.add",
                (("tabs", INTEGRATION_TABS["communications"]),),
            ),
            SearchTarget(
                "Import contacts",
                "communications CSV paste file nom tel importer coller fichier numéros",
                "contacts_editor.import_button",
                (("tabs", INTEGRATION_TABS["communications"]),),
            ),
            SearchTarget(
                "Event sources",
                "events desktop notifications conversation downloads téléchargements dossier "
                "événements sources pdf silent live",
                "events.downloads_events",
                (("tabs", INTEGRATION_TABS["events"]),),
            ),
            SearchTarget(
                "New network devices",
                "network local devices appareil réseau printer imprimante",
                "events.devices",
                (("tabs", INTEGRATION_TABS["events"]),),
            ),
            SearchTarget(
                "Device departure delay",
                "local network grace period returning devices délai absence retour réseau",
                "events.departure_delay",
                (("tabs", INTEGRATION_TABS["events"]),),
                fallback="events.devices",
                unavailable="Turn on New devices to set the departure delay.",
            ),
            SearchTarget(
                "Scheduled reminders",
                "schedule cron reminder interval time rappel heure planifier horaire",
                "events.schedules.add",
                (("tabs", INTEGRATION_TABS["events"]),),
            ),
        ),
    ),
    PageSpec(
        "privacy",
        "Privacy & memory",
        "System",
        "user-group",
        PrivacyPage,
        search=(
            SearchTarget(
                "Conversation memory",
                "conversations confidentialité",
                "conversation_memory",
                aliases=("memory", "mémoire", "history", "historique"),
            ),
            SearchTarget(
                "Session recording",
                "record audio enregistrement wav confidentialité",
                "recording_enabled",
            ),
            SearchTarget(
                "Recording folder",
                "output dossier destination enregistrement wav",
                "output_dir",
                fallback="recording_enabled",
                unavailable="Enable session recording to edit its output folder.",
            ),
        ),
    ),
    PageSpec(
        "diagnostics",
        "Diagnostics",
        "System",
        "waveform",
        DiagnosticsPage,
        "refresh",
        search=(
            SearchTarget(
                "Recorded audio",
                "recordings fichiers enregistrements WAV audio debug",
                "recordings.search",
                tabs=(("tabs", 0),),
            ),
            SearchTarget(
                "Pipeline capture",
                "diagnostics debug taps capture audio débogage stages",
                "capture.stages",
                tabs=(("tabs", 1),),
            ),
            SearchTarget(
                "Capture folder",
                "debug dossier output WAV",
                "capture.directory",
                tabs=(("tabs", 1),),
            ),
            SearchTarget(
                "Telemetry & tracing",
                "diagnostics traces métriques observabilité",
                "telemetry.provider",
                tabs=(("tabs", 2),),
            ),
            SearchTarget(
                "Collector endpoint",
                "OTLP OpenTelemetry export protocol service",
                "telemetry.otlp_endpoint",
                tabs=(("tabs", 2),),
                fallback="telemetry.provider",
                unavailable="Choose OpenTelemetry to configure the collector connection.",
            ),
            SearchTarget(
                "Include error messages",
                "telemetry traces errors sensitive personal data addresses",
                "telemetry.sensitive_data",
                tabs=(("tabs", 2),),
                fallback="telemetry.provider",
                unavailable="Choose where traces go to set what they record.",
            ),
        ),
    ),
    PageSpec(
        "about",
        "About",
        "System",
        "information-circle",
        _AboutPage,
        search=(
            SearchTarget("About roomkit assistant", "credits à propos version", "copy_info"),
            *(
                ()
                if sys.platform == "darwin"
                else (SearchTarget("Quit roomkit assistant", "exit quitter", "quit_button"),)
            ),
            SearchTarget(
                "Check for updates automatically",
                "update upgrade new version mise à jour nouvelle version",
                "update_check",
            ),
            SearchTarget(
                "MIT license", "licence copyright", "license.button", disclosure="license"
            ),
            SearchTarget(
                "Licenses of the local models",
                "licence attribution commercial use",
                "model_licenses.button",
                disclosure="model_licenses",
            ),
            SearchTarget(
                "Third-party licenses", "licence notices open source libraries qt", "third_party"
            ),
        ),
    ),
)
