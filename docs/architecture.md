# Architecture

> _Generated: 2026-06-11 — updated 2026-10-12 for roomkit 0.99.0 — re-run /project-review to update_

roomkit assistant is a desktop assistant for text, images and Live voice. A PySide6 (Qt 6) GUI and an
asyncio engine share one thread through [qasync](https://github.com/CabbageDevelopment/qasync),
which drives the Qt event loop and the asyncio event loop as one. All voice, AI, and
audio-pipeline work is delegated to the [roomkit](https://github.com/roomkit-live/roomkit)
framework; the app's job is wiring roomkit's async events into Qt signals and back.
On macOS, camera capture runs in an isolated helper with its own permission declaration;
MCP stdio servers and local model servers also run as child processes.

See [technical.md](technical.md) for implementation details, [features.md](features.md)
for user-facing behavior, and [onboarding.md](onboarding.md) to get a dev environment running.

## High-level overview

```mermaid
graph TB
    subgraph QtUI["Qt UI — main thread"]
        MW[MainWindow]
        CB[ConversationComposer + Header<br/>Text / images / dictation / Live]
        CV[ChatView + ChatBubble]
        APPW[MCPAppWidget<br/>QWebEngineView]
        VU[VUMeter]
        SI[SessionInfoBar]
        LO[SessionLoading<br/>Conversation slot]
        SP[SettingsPanel<br/>Grouped navigation and search]
        TRAY[Tray icon]
        MW --> CB & CV & VU & SI & LO
        MW -.opens.-> SP
        CV --> APPW
    end

    subgraph Core["Engine — same thread, asyncio via qasync"]
        E[Engine<br/>engine.py + 5 mixins]
        STTE[STTEngine<br/>dictation]
        WW[WakeWordController<br/>wakeword/]
        MCP[MCPManager]
        SKM[skill_manager]
        MM[model_manager]
        MEM[memory<br/>SQLite store]
    end

    subgraph roomkit["roomkit framework"]
        RK[roomkit kit]
        VCH[VoiceChannel + AIChannel<br/>STT → LLM → TTS]
        RVC[RealtimeVoiceChannel<br/>speech-to-speech]
        LAB[LocalAudioBackend<br/>mic + speaker]
        SRC[LocalMicSource<br/>shared mic]
        PIPE[Audio pipeline<br/>AEC / denoise / VAD / diarization]
    end

    subgraph External["External services"]
        RT[Gemini Live / OpenAI Realtime / GPT-Live /<br/>Deepgram Agent / ElevenLabs / xAI Grok]
        LLM[Anthropic / OpenAI / Gemini APIs]
        LOC[vLLM / Ollama / llama-server]
        SPEECH[Deepgram / Gradium / ElevenLabs /<br/>Azure MAI speech]
        MCPS[MCP servers<br/>stdio / SSE / HTTP + authentication]
        HUB[skills.sh catalog]
        EDGE[edge-ai-models + Hugging Face<br/>model downloads]
    end

    MW <-->|Qt signals| E
    TRAY <--> STTE
    WW -->|wake phrase| MW
    WW --> SRC
    E --> RK
    RK --> VCH & RVC
    VCH & RVC --> LAB --> PIPE
    LAB -.subscribes when the wake word is on.-> SRC
    VCH --> LLM & LOC & SPEECH
    RVC --> RT
    E --> MCP --> MCPS
    E --> MEM
    SKM --> HUB
    MM --> EDGE
    STTE --> RK
```

## Component breakdown

| Component | Files | Responsibility |
|---|---|---|
| **App bootstrap** | `app.py` | Graphics environment decided before PySide6 loads (Linux-only OpenGL probe, Chromium flags), `--doctor`, QApplication + qasync loop, logging, hotkeys, tray, wake word |
| **Optional backends** | `features.py`, `components.py`, `component_installer.py`, `install_env.py`, `env_extras.py`, `widgets/install_offer.py` | Extras ↔ import probes ↔ install commands; a missing backend is reported, not raised as a fault, and offered for install: Settings → Models & components → Components, under the combo that picks it, in the chat after a failed start. The app installs only its own extras, and only where it may (not a source checkout, not a frozen build): in a uv tool environment through its receipt, so an upgrade keeps them; elsewhere pinned to its version |
| **Updates** | `updates.py`, `update_check.py`, `widgets/update_notice.py`, `widgets/settings/about_page.py` | A daily check for a newer final release (PyPI, or GitHub for the built app), opt-out in About; a notice on the home screen outside sessions; the update the install takes (uv tool, pipx, pip run by the app's installer; a command for a checkout, Homebrew and Windows; the release page for the built app), then a restart |
| **Engine shell** | `engine.py`, `engine_state.py` | Owns the shared kit and the state machine (`idle/connecting/active/ready/stopping/error`). Cancels an in-flight start before teardown. |
| **Engine mixins** | `engine_text.py`, `engine_vc.py`, `engine_realtime.py`, `engine_tools.py`, `engine_callbacks.py` | Mode-specific builders, dispatch and provider callbacks |
| **Session lifetime** | `session_kit.py`, `session_clients.py`, `session_cleanup.py`, `model_cache.py` | Session attachments, client shutdown and application-owned models |
| **Shared session behavior** | `session_prompt.py`, `session_skills.py`, `session_usage.py` | Instructions derived from available tools, local and remote skills, usage and cost |
| **Account tools** | `account_tools.py`, `account_config.py`, `microsoft_graph.py`, `account_review.py` | Select native Apple Mail and Microsoft Graph operations per conversation, bind credentials, review changes and screen results |
| **Conversation tools** | `session_tools.py`, `tool_history.py`, `widgets/tool_activity_controller.py` | Built-in services, saved activity and MCP widgets |
| **Session builders** | `engine_vc_helpers.py`, `vc_stt.py`, `realtime_providers.py`, `live_backend.py`, `engine_audio.py` | Stateless builders: VC STT (and the turn VAD a turnless one needs)/LLM/barge-in/TTS filter/Smart Turn; realtime provider configs and per-provider audio wiring; what GPT-Live is told of its backend's tools; AEC/denoiser/VAD/diarization/recorder pipelines |
| **Tools** | `toolset.py`, `builtin_tools.py`, `cli_tools.py`, `cli_exec.py`, `cli_help.py` | Tool grouping by source, channel options, built-ins, CLI tools seeded from `--help` |
| **Hooks** | `hooks.py` | roomkit hook registration: transcriptions, audio levels, per-utterance speaker (VC), primary-speaker gating (VC), turn and voice errors |
| **VC agent** | `vc_agent.py`, `agent_hooks.py`, `widgets/settings/vc_agent_fields.py` | The Voice Channel agent's speak policy, thinker and background work, built from the Agent tab; their chat lines and the running-task count |
| **Session standby** | `session_standby.py` | While the wake word is on, connects the next session's MCP servers ahead and loads the libraries it needs |
| **Session ending** | `session_ending.py` | Idle hang-up waits for speech, tool calls and work owned by the voice session. Written tasks in Activity run independently. |
| **Written tasks** | `voice_tasks.py`, `conversation_tasks.py`, `task_progress.py` | Personal voice requests, manual tasks and automations run on the app's kit. Activity and progress updates use the same task ID across sessions. |
| **Cleanup** | `cleanup.py` | Purge of orphaned qasync/anyio timers and of the FD notifiers a session registered (prevents 100 % CPU) |
| **Conversations** | `conversations.py`, `memory.py`, `widgets/conversation_history.py` | One roomkit room per thread, local catalogue and transcript snapshots, selected-thread recap, recall across threads, sliding history panel |
| **Navigation panels** | `widgets/sliding_panel.py`, `widgets/conversation_drawer.py`, `widgets/session_drawer.py`, `session_models.py` | Shared branded shell, animation and focus restoration; history or current session details over the unchanged transcript layout. Session signals carry the active models by role (resolved STT/LLM/TTS, decision, thinker, Realtime stages), tools, skills, usage and personality. Model metadata reads only named safe fields from SDK configurations; hangup clears the panel. |
| **Activity and Automations** | `automations.py`, `widgets/automations.py`, `widgets/event_inbox.py`, `widgets/agent_activity.py` | Edit the same rules as Integrations. Review session-only observations and agent tasks in the sidebar. |
| **Event sources** | `event_sources.py`, `desktop_events.py`, `scheduled_events.py`, `network_events.py` | App-owned subscriptions for folders, new devices and reminders, delivery rules and silent reports in a saved conversation |
| **Wake word** | `wakeword/` | Shared microphone lifetime, when to listen; roomkit recognizes the typed French phrase with a local streaming model |
| **Dictation** | `stt_engine.py`, `stt_sessions.py`, `dictation_stream.py`, `hotkey.py`, `desktop_tools.py`, `front_app.py`, `tray.py` | Composer or global hotkey → STT recording (OpenAI/local/Deepgram) → draft insertion or paste into the focused app |
| **Speakers** | `speaker_manager.py`, `enrollment.py`, `speaker_roster.py`, `speaker_naming.py`, `widgets/voice_name_dialog.py` | Speaker profile persistence (JSON) and embedding extraction for the local diarization; with Meta Muse, the voices it labels, the names put on them (a click in the chat, or the assistant's `name_speaker`), the user's voice for primary-speaker mode, and who is who in each turn's prompt |
| **MCP** | `mcp_manager.py`, `mcp_config.py`, `mcp_http_auth.py`, `mcp_auth.py`, `mcp_app_bridge.py`, `url_policy.py`, `widgets/mcp_app_*.py` | MCP server connections (stdio/SSE/HTTP) on the 2026 protocol when the server offers it, the instructions each server publishes (handed to roomkit's `server_instructions=` with the tools), explicit HTTP authentication and OAuth2 flow, MCP App hosting (local server, request filter, JSON-RPC bridge) |
| **Skills** | `skill_manager.py`, `skill_git.py`, `skill_well_known.py`, `skills_sh_client.py` | Skill discovery from git/local sources, skills.sh search and installs, registry building via `roomkit.skills` |
| **MCP skills** | `mcp_skills.py`, `skill_approval.py`, `widgets/skill_approval_dialog.py` | Skills MCP servers publish (SEP-2640) handed to roomkit's registry beside the user's own; the user's yes before a CLI tool runs while one is active |
| **Models** | `model_catalog.py`, `model_download.py`, `model_manager.py`, `download_flight.py` | Download/manage local STT/TTS/VAD/speaker/denoiser/turn models (GitHub LFS resolution, one download per model) |
| **Settings & secrets** | `settings.py`, `settings_secrets.py`, `secret_store.py` | QSettings persistence; API keys and secret env values in the OS keyring |
| **Former name** | `former_name.py` | The one-time move off RoomKit UI's data folder, QSettings store and keyring service, before anything reads them |
| **Providers** | `providers/`, `tts/` | Lazy factory registries for LLM providers and TTS backends; each LLM role's settings (conversation, background tasks, text chat) |
| **Widgets** | `widgets/` | Main window, chat, VU meter, compact welcome and composer, loading overlay, grouped settings workspace |

### Account tools and MCP

Implement reusable operations, input validation and provider-specific
request construction in `roomkit-tools`. Assistant selects the enabled
operations and handles desktop sign-in, keyring storage, per-agent grants,
approval dialogs and the authenticated HTTP transport. Apple Mail sessions
keep listed IDs within a single conversation. Microsoft Graph operations
carry an account ID and service-specific scopes on the host side.

`account_tools` holds connection metadata. The settings loader separates
older account entries from `mcp_servers` and keeps the connection IDs.
Agent profiles and saved tool sets upgrade those grants to `account:<id>`.
Only real MCP sessions, including Google Workspace, go to `MCPManager`.
A fallback without MCP keeps the native account tools.

For development with the matching sibling checkout, run
`uv run --no-sync --with ../roomkit-tools python -m roomkit_assistant`.
The published 0.6.0 wheel predates the account APIs.

## Conversation boundaries

- The application owns the shared RoomKit instance and `ModelCache`. A typed
  conversation in `READY` keeps its channels, client connections and MCP apps
  until a different conversation, changed settings or a full stop.
- Each conversation owns one `SessionKit`, `SessionClients` and `SessionTools`.
  The kit tracks channels, sources, tasks and hooks. Phone approvals close
  before detaching channels. The agent, provider, image client, MCP connections
  and CLI processes close afterwards. Teardown continues after a failed step
  and propagates cancellation at the end. A failed detach prevents kit reuse.
- The catalog reserves all built-in names, including aliases and disabled
  tools. CLI tools take precedence over MCP. The selected `ToolSet` drives
  provider declarations, tool origin and widget eligibility. A realtime
  retry without MCP drops its tool metadata and instructions together.
- Register a lookup such as weather or directions in `session_tools.py`.
  The adapter owns provider selection and arguments. Recheck access and the
  session identity before publishing a result after an asynchronous call.
- Each invocation has a unique `ToolCall` and matching `ToolResult`.
  `tool_history.py` projects private arguments and errors into safe rows
  separately from the model response. A pending call completes through its
  phone report. A widget response belongs to its original connection and row.

## Data flow

### Assistant cards

`widgets/assistant_mode.py` connects the window and engine to each controller.
`widgets/assistant_home.py` allocates space for the carousel beside the clock
and captions. The shared [carousel](../src/roomkit_assistant/cards/carousel.py)
owns placement, selection, keyboard navigation and gestures. It only depends on
the [CardButton](../src/roomkit_assistant/cards/base.py) interface.

| Package | Data source | Lifetime |
| --- | --- | --- |
| [task](../src/roomkit_assistant/cards/task/) | Activity, task progress and permission requests | Results leave the carousel after 30 seconds. Activity retains its own records. |
| [music](../src/roomkit_assistant/cards/music/) | Model metadata, media keys and supported local players | One slot survives Live. Player reads stop when hidden. |
| [timer](../src/roomkit_assistant/cards/timer/) | The engine's TimerService and structured results from the desktop tools | One slot per timer. Pausing replaces the native alarm with saved time. Resuming binds a new alarm to the original timer ID. |
| [Temporary cards](../src/roomkit_assistant/cards/snapshots.py) | Validated tool arguments or a generated image result | One slot per kind with [individual deadlines](features.md#temporary-assistant-cards). Personal cards also clear at session end. |

[ClockTools](../src/roomkit_assistant/clock_tools.py) shares a host clock
across three RoomKit adapters. The Date switch controls `get_date_info`
and the legacy `get_current_date` alias. Older packages keep the original
local date and time tools. The [clock card](../src/roomkit_assistant/cards/world_clock/reading.py)
uses one Qt instant per refresh for live comparisons and keeps converted
wall times fixed. All modes use the same carousel slot. The model can
still request a manual single clock with a validated time zone.
[Clock context](../src/roomkit_assistant/clock_context.py) refreshes the
current minute in the active room's turn notes for text and Voice Channel.
Private realtime sessions include the local date, minute, time zone and UTC
offset at connection when both date and time tools are enabled. The model
can request an updated reading during the session.

[AgendaService](../src/roomkit_assistant/agenda_tools.py) binds each of
`get_agenda` and `get_reminders` to its own configured provider. The session
only advertises connected sources in private, user-started conversations.
The [agenda](../src/roomkit_assistant/cards/agenda/reading.py) and
[reminders](../src/roomkit_assistant/cards/reminders/reading.py) projections
consume validated results. A newer query supersedes a pending display for
that card. A session change discards the old result. The saved tool row
contains status only. Local automation reads reuse the active rule checks
without opening streams or sending task instructions to the model.

[RouteTools](../src/roomkit_assistant/route_tools.py) builds one `RouteTool`
with the configured backend per private session. The tool resolves both
places, then estimates the distance and duration. A mode-only follow-up can
reuse the last successful pair in that session. Only the latest request can
update the [route card](../src/roomkit_assistant/cards/route/estimate.py).
The saved tool row omits the endpoints, which can still appear in the
conversation transcript. Only direct results enable the fixed attribution
and map feedback links.

[WeatherTools](../src/roomkit_assistant/weather_tools.py) builds a
`WeatherTool(backend=...)` for each private session. The model supplies
location, language and day offset. The RoomKit adapter returns text to
the model and structured data to the host. The [weather projection](../src/roomkit_assistant/cards/weather/reading.py)
turns the latest result into a validated card through the same display
signal as `show_card`. A newer request or a session change prevents an
older result from replacing the current card.

For temporary cards, `show_card` accepts `status` and `reopen` actions.
The [snapshot controller](../src/roomkit_assistant/cards/snapshots.py)
reads visibility and page information from the carousel. Dismissal detaches
the view until its deadline. Reopening reuses its connections and local state.

[PhoneTools](../src/roomkit_assistant/phone_tools.py) shares contact sources
and the approval dialog between calls and private texts. It builds separate
sets of voice lines and [message backends](../src/roomkit_assistant/message_backends.py).
The [send_message tool](../src/roomkit_assistant/message_tools.py) exposes
only the services configured for that conversation. A requested service
restricts the choices. Otherwise the owner chooses the service and number
together after reviewing the text. The tool rejects repeated request IDs
and omits the text and recipient from its activity row.

To add another service that addresses people by phone number, register a
`MessageService` with its settings key and backend factory. Give it an opt-in
control under Integrations → Communications. The factory returns
a `MessageBackend` bound to one account. Its send function must check the
approval callback just before transmission, make a single attempt and map
the provider receipt to a `SendStatus`. Keep network code in the provider.
WhatsApp Personal uses `WhatsAppDevice.send_text` for approved sends. This
tool never starts an incoming message source.

The app owns one [WhatsApp listener](../src/roomkit_assistant/whatsapp_chat.py)
per linked account. [Permissions](../src/roomkit_assistant/whatsapp_permissions.py)
negotiates text, media and call access independently. Each
[session](../src/roomkit_assistant/whatsapp_session.py) owns its inboxes and history.
[Call routing](../src/roomkit_assistant/whatsapp_incoming.py) and
[reply generation](../src/roomkit_assistant/whatsapp_replies.py) use these grants.
The [two device slots](../src/roomkit_assistant/whatsapp_accounts.py)
keep separate locks, settings, verification challenges and in-memory histories.
The first slot keeps the existing `whatsapp-personal` directory and keys.
The second uses `whatsapp-second` and keys ending in `_second`. Either can
hold the personal number. Calls, contact lookups and approved sends borrow
only the personal device. Automation alerts prefer the dedicated account
and stop if its route cannot be verified. The group editor reserves each
enabled group for one account. Both listeners ignore a group if conflicting
grants exist in storage.

The provider verifies both sides of
a self note against the linked account and filters its own replies. The
listener checks the self-note flag, sender, private delivery, offline flag
and message ID before passing any text to a model. It rechecks the saved
account grant and link before sending to the fixed account number.

[Account roles](../src/roomkit_assistant/whatsapp_access.py) bind permissions to
one link. Existing installations keep their personal permissions. After
unlinking, the next account requires a role. Adding a second account
selects the complementary role and starts with no permissions. A dedicated link
has no personal tools or self-chat. Verification borrows the listener or
starts a temporary live-only source without enabling group or self messages.
Only a direct, incoming message with the six-digit code can nominate a
sender. Five incorrect code attempts across all senders invalidate the
challenge. The settings dialog confirms locally against the same linked
account within five minutes. Owner fingerprints distinguish phone numbers
and hidden IDs. Only identifiers supplied together by the provider are
bound together. Missing or conflicting identities fail closed.

The verified phone number uses the app's secret store. Automation approvals
contain a fingerprint of the link, role, grant revision and destination.
The delivery guard checks the same route and authorization before handing
the alert to the SDK. An ID alone cannot authorize a phone destination.

The dedicated account's [private chat](../README.md#message-the-dedicated-assistant)
is an independent opt-in. Its grant binds the account, verification revision
and owner fingerprints. Only live inbound private messages with an authenticated
owner address can enter the private inbox. Group approval, contact names
and the other linked device confer no rights. The host replies to a phone
number or hidden ID that matched verification. A newly observed alternate
address cannot become the destination. The listener checks the account and
current grant again before model work and delivery. It keeps 12 recent
exchanges outside group histories. Web search needs both a local opt-in and
the global tool permission. Polls and self-reactions remain exclusive to
Message yourself.

Private photos and voice notes have separate permissions for the owner
and each guest. The listener enables `private_media` when at least one
person opts in. It checks the authenticated sender, media type and active
grant before requesting bytes through `download_private_media`. Captions
cannot grant guest access or verify an owner. Private and group media use
the same [bounded processing](../src/roomkit_assistant/whatsapp_media.py)
and one lock per account. A direct voice note needs no quoted reply.
The owner's in-memory history keeps at most two re-encoded photos on
their original messages. Requests include at most two images, including
any new photo. Acknowledged replies advance the window. When an image
expires before its caption, a marker preserves the fact that a photo was
sent. Switching models, local endpoints or ChatGPT accounts excludes prior
images from the request. The listener clears its active history on close.
Voice notes contribute only transcripts. Older providers keep text replies.

[Voice replies](../src/roomkit_assistant/whatsapp_voice.py) resolve the
private chat's delivery preference after transcription. Only an explicit
`/voice` or `/text` command can override a voice-enabled mode for one turn. The model
never chooses a recipient or a delivery mode. The listener uses the
configured TTS factory and speech filters. It holds one local voice for
the session, keyed like Voice Channel, and closes cloud providers after
each synthesis. Speech runs without a call or microphone. The typing
preference also governs the recording indicator.

The host validates mono PCM16LE and bounds the duration before submitting
a note to the linked source. It rechecks permissions between formats.
A confirmed note and its written copy count as one exchange. Only a
confirmed card enables a button response. Synthesis and upload failures
can fall back to writing. An ambiguous voice acknowledgement never
triggers a retry. An independently requested written copy can still
be delivered.

[Optional private memory](../src/roomkit_assistant/whatsapp_memory.py)
stores one encrypted snapshot per slot outside the desktop conversation
database. AES-GCM authenticates the slot, owner grant and media permissions.
The key stays in the system keyring with no settings fallback. Restoring
requires the same live grant. Only confirmed exchanges are written, with
no raw audio, pending actions, system instructions or tool metadata.
Clearing memory invalidates pending work before deleting the snapshot.
An unreadable snapshot stays untouched until explicitly cleared.

[Guest access](../src/roomkit_assistant/whatsapp_guests.py) binds a separate
approval list to the dedicated account and owner verification. A guest must
match exactly one approved identity. Conflicting phone and hidden ID matches
are discarded before typing, queuing or model work. Each guest has a bounded
inbox, message ID window and six exchanges of in-memory history. Optional
permissions are keyed by the complete approved identity. Missing entries
mean text only. Duplicate or orphaned entries invalidate the guest list.
Photo follow-ups retain one image per guest and two across the guest list.

Each guest's chat and audio calls share a lock and that guest's history.
Call pickup requires a matching approved address and explicit call permission.
The host builds a guest prompt without owner instructions, exposes only
opted-in web search and, during calls, optional texts to the caller. It
checks the active grant before processing and sending. The owner memory
store never receives guest exchanges.

The [agent library](agent-profiles.md) currently serves outgoing calls.
WhatsApp guests, owner chats, groups and incoming calls retain their own
permissions and prompts.

When requests are enabled, a live private `!access` message can register a
sender for local review. Pending entries contain the authenticated address
and expiry, with no message body or sender-supplied display name. Only local
approval enables subsequent messages. The listener can collect requests
before a text model is configured.

[Welcome messages](../src/roomkit_assistant/whatsapp_welcome.py) compare
saved private permissions per slot against the previous settings. The initial
load establishes a baseline. Only new activations and approvals can trigger a
private introduction. The saved owner number must match the current verified
owner. Guest addresses and newly verified hidden owner IDs are held only
in memory for the approval. The listener checks the active account and grant
again before sending on its existing connection. It consumes the welcome
before submission to avoid retries after an ambiguous acknowledgement.
The message uses a local template and never enters model history.

Self-chat uses RoomKit's text AI provider with a separate bounded
`AIContext`. A [channel skill](../src/roomkit_assistant/channel_skills/whatsapp-chat/SKILL.md)
guides reactions to the current note, reply buttons, links and single-choice
polls. The host builds RoomKit `RichContent.buttons` with the same `text`
and `callback_data` or `url` fields as Telegram. A link never creates a
pending reply or opens a browser on the host. The host fixes the target and verifies the
question ID, selection type and label before passing a choice to the model.
[Activity](../src/roomkit_assistant/whatsapp_activity.py) renews typing and
adds a temporary 👀 to a note after five seconds. For a dedicated assistant,
the owner's thinking reaction uses the original private message authenticated
by the provider. It has its own switch and never exposes a reaction tool to
the model. Cleanup preserves deliberate reactions. Typing logs report local
write status and timing only.

[Web search](../src/roomkit_assistant/whatsapp_search.py) follows the Tools
settings. It sends up to two independent queries in one round through the
selected search adapter. The model receives results with all tools removed.
The host builds source links from structured results. Raw results and tool
calls stay out of the history.
No desktop tool registry or desktop history is exposed. Only acknowledged
exchanges join the in-memory context. Closing a local conversation
releases its contact snapshot.

[Group replies](../src/roomkit_assistant/whatsapp_groups.py) require an
grant per group tied to the account and role revision. Only personal
links can opt into `own_group_messages`. For a dedicated assistant, the
owner sends from a different account. The native provider verifies
the originating account and device, then filters outgoing IDs before the
server acknowledges them. Each group checks the verified flag and normalized
sender against its saved audience before queuing a text. Owner-only groups
exclude other members even when the saved settings request shared context.

[Group media](../src/roomkit_assistant/whatsapp_media.py) is opt-in per group
and media type. The source announces only the type and caption alongside
the usual routing context. Only an allowed, addressed message can initiate
a download. Voice notes require a verified reply to the assistant. A shared
lock limits media preparation to one attachment at a time. Photos are
decoded at bounded resolution and re-encoded without metadata. The image
is present only in the current model request. The configured speech provider
receives 16 kHz mono PCM in a batch without opening a microphone. Captions
and transcripts use the same history rules as texts.

Each group has a bounded inbox, a RoomKit
`Room` and a short history of `RoomEvent` objects. In group mode self-chat
also has its own inbox so model calls run independently. Only a trigger
opens a turn with an `AIChannel`. Its context contains group-specific
instructions and room-local participant aliases. Group context can include
unaddressed texts only when explicitly enabled. The listener verifies the
account and permissions again before calling `reply_text` on the original
message. Typing updates target the group JID. A delayed 👀 and any
deliberate reaction target only the verified incoming text. The model
can suggest one supported emoji on a line before its text answer. The
host controls routing and checks permission again before sending. Only
confirmed exchanges join the history. Changing permissions
restarts the source and drops in-memory histories. Disabling WhatsApp
stops both listeners and blocks new WhatsApp calls and approved sends.

Unlinking checks the displayed account under the listener lock, waits
for the listener to stop and asks the provider to revoke the device.
An active borrowed line blocks removal. The provider also locks the
device store against independent sessions. Only confirmed removal or
an explicit local reset clears the selected account’s permissions and profiles in
both saved settings and the open form. A failed unlink preserves
permissions and allows the previous listener to reconnect.

[HomeService](../src/roomkit_assistant/home_tools.py) binds `get_home_status`
to a host-selected backend. [HubitatReader](../src/roomkit_assistant/home_sources.py)
accepts only a saved HTTP server chosen explicitly in Smart home settings.
A single selection sets the provider and server ID. The menu uses the
saved name for local discovery. On each read, the adapter verifies that
the server offers `hubitat_get_live_context` before sending filters.
It closes the temporary MCP connection even on errors. It never publishes
the server's tools, skills or instructions to the model. General MCP access
remains independent.
The Rust projection in `roomkit-tools` selects display fields, flags stale
readings and caps the response. The [home card](../src/roomkit_assistant/cards/home/reading.py)
uses that result directly. Activity rows omit filters and device details.

The [control adapter](../src/roomkit_assistant/home_control.py) offers
`control_home_device` only for an explicit grant bound to the server ID,
transport and URL. Each command opens a dedicated session. The shared
Rust contract resolves the target, selects a supported method and checks
fresh observations against the original IDs. The same connection handles
all verification reads. A late device report can trigger up to three more
reads without repeating the command. The host checks session access before
dispatch and each read. Only one change can run at a
time. A touch command is tied to the latest trusted reading, and only its
originating view accepts the update. Model-generated cards have no targets.
The [lighting controls](../src/roomkit_assistant/cards/home/controls.py)
use the backend's structured lighting capabilities. Sliders preview
changes locally and send one absolute value on release. Color actions use
hue in degrees and saturation in percent. The Hubitat adapter converts
hue to its native scale and verifies the active mode and observed values.

[RecipeTools](../src/roomkit_assistant/recipe_tools.py) reserves the recipe
slot for `manage_recipe`. Its local backend reads the [recipe card](../src/roomkit_assistant/cards/recipe/view.py)
on each call, including the position after a tap. Reads, validation and writes
run in one turn of the Qt event loop. Ingredient pages have their own cursor.
Only the internal read operation receives recipe content. Status preserves
visibility and show recenters the same card. Expiry removes the state.
Without a display the session uses an in-memory backend. Activity rows retain
only the action, step counts and display state.

The session reserves
the checklist slot for [manage_checklist](../src/roomkit_assistant/checklist_tools.py).
The host binds one tool to the current conversation. Voice and taps share
the same serialized edits. A check such as
`{"action":"check","labels":["Orange juice"]}` changes only the named item.
The tool returns the ordered items and check marks. The host reports the
actual display state, including when the carousel is hidden. `status` leaves
the display alone and `show` can rebuild the view after expiry.

The application restores and saves the snapshot with the conversation.
A private conversation keeps it in memory. The tool never receives a
database path or a room identifier from the model. The saved activity row
contains counts and display information without item names or the title.
Older installations can still display a temporary checklist via `show_card`.
Disabling Lists blocks both paths.

Gemini Live, the Voice Channel and GPT-Live’s delegated model receive the same
list and recipe tool definitions. GPT-Live’s speaking model gets a summary of
the available actions at session startup. A spoken reply alone never triggers
a card lookup, an edit or a second request to the model. After a tap, the
next explicit tool call reads the current state.

Music uses `show` for both display and redisplay. The shared tool discards
fields declared only for other cards before validating player metadata.
Blank or null optional fields are omitted. Unknown fields and invalid values
allow one corrected display request without repeating the playback command.

**Adding a temporary card**

1. Create a package in [cards/](../src/roomkit_assistant/cards/). Put the data
   in `model.py`. Use [Snapshot or Rows](../src/roomkit_assistant/cards/schema.py)
   and define a stable `kind` and a short `usage` instruction. Add it to
   [the tool model registry](../src/roomkit_assistant/cards/tools.py).
   Providers get one flat vocabulary of supported fields. Use the same meaning
   and wire type for shared fields. Before validating a snapshot, the parser
   drops fields advertised only for other cards. GPT-Live can send `title`
   alongside the weather's `location`, for example. Each model checks required
   fields, bounds and nested records and rejects unknown keys.
2. Put the Qt view in `view.py`. Extend [Panel](../src/roomkit_assistant/cards/panel.py)
   for custom drawing or [RowPanel](../src/roomkit_assistant/cards/rows.py) for a
   paged list. Set `lifetime` in seconds and `private = True` for session-only
   data. Emit `interacted` on custom actions to extend the deadline. Register
   the view in [VIEWS](../src/roomkit_assistant/cards/snapshots.py). The shared
   controller handles refresh, dismissal, visibility and expiry.
3. Cover validation in `tests/test_card_data.py` and interactions in
   `tests/test_snapshot_cards.py`. The carousel and engine need no type branches.

If a preview fails validation, the tool tells the model to answer directly
with the verified information. During a series of malformed calls for the
same type, Chat records one failure. A valid update still goes through
immediately. A new utterance or session state clears the failure marker.

`show_card` is a session tool. The engine checks the active conversation, call
mode and tool settings. The model cannot supply a widget, callback, carousel key
or image path. The [gallery](../src/roomkit_assistant/cards/gallery/) holds
generated images. The [capture card](../src/roomkit_assistant/cards/capture/)
uses a separate slot for the latest desktop tool image. Both use local
attachments and bypass the model's card schema. Camera photos also reach Chat
and the image editor. Screen previews stay out of both. A retake uses the
same camera tool and only applies if the originating card is still current.

**Adding a card with its own actions or lifetime**

Keep its data in `model.py`, its Qt presentation in `view.py` and event handling
in `controller.py` under its own package. Construct the
buttons before calling `carousel.add(key, button)` so the carousel can intercept
swipes on child controls. Keep the same key and widget across updates. Use
`carousel.remove(key)` when the controller retires a card. Business actions that
also work by voice belong in a service shared by the tool and controller.

### Typed conversation

`text_chat.py` checks the text chat's model locally for its required settings and
installed feature: the Text chat tab's (`text_llm_provider`), or Think · LLM's
(`vc_llm_provider`) while that is left empty, both read through `providers.llm_settings`. The composer refreshes this gate when Settings closes. A send
prepares the selected conversation and snapshots earlier context before appending the
new user message. `Engine.start(..., text=...)` dispatches to `engine_text.py`:
`AIChannel` plus a `WebSocketChannel` whose delivery callbacks run in-process (no server
or network socket for the UI transport). The selected thread owns its roomkit kit,
provider and tool sources across requests. On reply completion it becomes **READY**:
the composer accepts another message, and MCP Apps can finish loading or call their
server. The AI's session window retains subsequent turns and tool results without
repeating the initial resume context. Text skips voice backends, the speaking decision
and hangup tool. The same durable room stores events; private threads stay in memory.

Text deltas update chat bubbles directly; finalized text segments around tool calls
remain separate, and system events never become messages. Stop cancels startup or the
running response, preserves received text and marks an unfinished reply interrupted.
Once setup is complete, `cancel_response()` returns to READY without closing apps.
`stop()` closes the session when switching threads, opening Settings, starting Live
or closing the window. A changed engine configuration also replaces the session.
Generation blocks switching threads and duplicate sends, while allowing the next draft.
The existing engine teardown is reused; its delayed FD cleanup skips any newer session.
CancelScope timer cleanup preserves active deadlines and cancellation deliveries; only
cancelled handles and retries of retired scopes with no living tasks are removed.

`images.py` normalizes local files, clipboard rasters and camera frames into bounded
`ImageAttachment` values. Drafts and `ChatBubble` snapshots share this representation;
the normal conversation store persists its inline bytes only for persistent threads.
`image_messages.py` builds roomkit `CompositeContent` with text and `MediaContent`
data URLs. `ImageSessionWindow` also supplies up to four earlier images when reopening
a thread, alongside its fenced transcript. Provider vision capability is checked before
inbound processing, so a text-only provider cannot silently discard current images.

`image_generation.py` gives every mode the images the assistant draws. The Images tab
picks a provider of roomkit's image surface (RFC §25: OpenAI, Gemini, xAI, Meta), and
`Engine._setup_tools` declares one engine tool, `generate_image`, when it can run.
`ImageStudio.draw` calls the provider, `edit` passing the latest image drawn or shared
as its reference, and turns each result into an `ImageAttachment`. The engine emits
`image_generated`; the chat adds an assistant entry the history keeps; the model gets
a line saying the image is shown. A paid generation is never retried.

`CameraDialog` owns its permission callback, camera, capture session and preview.
It uses [`QImageCapture.capture()`](https://doc.qt.io/qtforpython-6/PySide6/QtMultimedia/QImageCapture.html)
to receive a `QImage` without saving to the system photo folder. A reviewed photo joins
the draft; neither taking it nor selecting **Use photo** sends a message. Dismissal,
thread changes and window closure stop capture. The optional `camera` extra supplies
Qt Multimedia, and both macOS builds declare camera permission and the entitlement.
For source macOS runs without a bundle declaration, `camera_process` opens only this
dialog in the `camera_capture` helper. `macos_app` supplies its cached bundle, leaving
the main process's interpreter and Keychain identity unchanged. The helper loads no
application settings or secrets; a bounded JSON pipe returns one normalized image.
Cancel, parent-pipe EOF and application exit close the helper. Other platforms and
packaged builds keep the dialog in process.

### Voice session (both modes)

1. `ConversationComposer` (or the wake word) asks `MainWindow` to start → `Engine.start(settings)`. The
   engine claims CONNECTING before its first await and runs the start as its own task, so a
   stop (the Cancel button on the loading overlay) can cancel it where it waits.
2. The engine builds the session from settings:
   - **Voice Channel mode** (`engine_vc.py`): STT provider (sherpa-onnx / Gradium / Deepgram / Azure MAI-Transcribe / Meta Muse) + LLM provider (Anthropic / OpenAI / Gemini / vLLM-Ollama / llama.cpp) + TTS provider (Pocket TTS / Vui / Qwen3 / Gradium / ElevenLabs / Azure MAI-Voice) composed into a `VoiceChannel` plus an `AIChannel`.
   - **Realtime mode** (`engine_realtime.py`, builders in `realtime_providers.py`): `GeminiLiveProvider`, `OpenAIRealtimeProvider`, OpenAI GPT-Live, `DeepgramAgentProvider`, `ElevenLabsRealtimeProvider` or `XAIRealtimeProvider` (Grok) in a `RealtimeVoiceChannel`. ElevenLabs runs a fixed 16 kHz contract; the others stream 24 kHz.
3. Both modes use `LocalAudioBackend` (mic/speaker) and a pipeline built by `engine_audio.py`.
   Voice Channel: AEC, denoiser, VAD, optional diarization with enrolled speakers, optional
   Smart Turn detector. Realtime: AEC only — in the pipeline or at the transport, per
   provider — plus a WebRTC noise suppressor for Deepgram and GPT-Live; no VAD and no
   diarization. The stages run on one roomkit DSP worker thread (`DSP_THREADS = 1`); their
   callbacks come back to the loop. When the wake word is on, the backend subscribes to the
   shared microphone and replays what was said since the wake phrase.
4. Tools: CLI tools are probed and MCP servers connected, then grouped with the built-ins
   (`ToolSet`), without the app tools the user turned off (`tool_catalog`). At dispatch, a
   tool turned off is refused, then engine built-ins (the desktop, file and web tools,
   end_conversation, set_attitude, recall_conversations) come first, then pure built-ins,
   CLI tools, MCP. If a realtime
   provider refuses the session config, the start is retried without MCP tools, on freshly
   built media.
5. roomkit hooks (`hooks.py`) and provider callbacks (`engine_callbacks.py`) translate framework events into Qt signals: `transcription`, `mic_audio_level`, `speaker_audio_level`, `speaker_identified`, `state_changed`, `error_occurred`, session notices and usage. Tool dispatch emits `tool_started` / `tool_finished` with an invocation ID (`tool_events.py`), so each activity row receives its own outcome.
6. `Engine.stop()` publishes STOPPING and cancels a start still in flight.
   `Engine._cleanup()` cancels session work, ends the voice session and closes
   uncached STT/TTS providers. `SessionKit.detach()` removes the session's channels,
   cancels its RoomKit background tasks and removes its hooks. Cleanup then closes the
   VC agent, LLM provider, MCP and CLI children and releases session resources.
   A failed start runs the same teardown before reporting ERROR.
   The app's kit remains available for written tasks and coding agents. App shutdown
   drains these workers before closing the kit.

### Dictation

Global hotkey (NSEvent on macOS, pynput elsewhere) → `STTEngine` records through a short-lived roomkit session → final transcription → clipboard copy + paste keystroke into whatever app has focus, through roomkit-tools' `clipboard_paste` (`desktop_tools.paste`: AppleScript on macOS; xdotool on X11; on Wayland the RemoteDesktop portal — GNOME and KDE, the desktop asks once and a restore token skips the question after — or wtype on Sway/Hyprland; Win32 on Windows). A press during a start or a stop is replayed once the transition settles.

The composer uses the same `STTEngine`, owned by `MainWindow`, through
`widgets/composer_dictation.py`. `start_input()` claims its destination synchronously;
`draft_ready` inserts at the saved QTextCursor without emitting the global `text_ready`
paste signal or restoring another application's focus. Navigation and sending are blocked
until the engine returns to IDLE **after** microphone cleanup. Cancellation suppresses a
pending result and waits for teardown, including during startup; window/app close drains
it. Wake word suspension follows `busy_changed`, through final transcription and cleanup.
For drafts, OpenAI disables server VAD and commits once after stopping capture, with the
dictation language passed in roomkit's provider configuration. Local streaming models and
Deepgram use `DictationStream` for both destinations: roomkit's `LocalAudioBackend` feeds
`STTProvider.transcribe_stream()` during capture. Stop drains captured frames then sends
EOF to finalize the last words without waiting for silence. The bounded queue reports
overflow instead of dropping speech. Offline models keep `VoiceChannel.flush_stt()`.
Local models warm up before recording. A completed streaming dictation keeps its model
loaded for the next capture, with a fresh decoder stream; changing the model, language,
translation task or inference device rebuilds it. Cancellation invalidates this cache,
since cancelling an asyncio task cannot stop native decoding already running in a thread.
Cancelling model warmup waits for that thread before releasing the provider. Shutdown
closes the retained provider as well as any capture still in progress.

### Wake word

While enabled, `WakeWordController` keeps a shared roomkit `LocalMicSource` running
at the rate the next session needs. On its own thread, roomkit's `WakeWordListener`
feeds the microphone to `SherpaOnnxWakeWordDetector`. Kroko's French streaming
model transcribes speech and compares the sounds with the typed phrase.

[wakeword/audio.py](../src/roomkit_assistant/wakeword/audio.py) converts each microphone
block once to 16 kHz for the wake model and its optional filters. Both staggered
decoders try unfiltered speech first. The shared capture and conversation replay
keep the session's sample rate. Noise reduction
and playback cancellation each have their own decoder state and share the recognizer
weights. The first match opens a session. The replay mark accounts for the matching
filter's delay and includes the request immediately following the phrase.

### Local playback suppression

The switches in Wake Word (`wakeword_cancel_playback`) and Audio & voice
(`cancel_playback`) are separate opt-ins. Both default to off. The former
covers standby. The latter covers Live and dictation. A joined call bypasses
the extra stage so the remote participants stay audible.

[SystemPlayback](../src/roomkit_assistant/wakeword/playback.py) opens a stereo
system tap on a worker. The tap covers other processes and excludes this app.
[PlaybackFilter](../src/roomkit_assistant/playback_filter.py) waits 60 ms to
pair 20 ms blocks by their monotonic capture times. RoomKit's
`PlaybackDenoiserProvider` (§12.3.2) adds 60 ms and suppresses correlated
playback at 16 kHz. A missing reference keeps the delayed microphone at unity
gain. A failed tap leaves the microphone usable. The reference stays in memory
on the Mac and never enters frame metadata, the microphone backlog or a model.
The filtered microphone can still contain audible background sound.

**Standby.** The original detector remains armed. When the microphone picks
up speaker echo, separate decoders listen to the filtered signal and an
optional noise-reduced copy. They stay active for 1.5 s after suppression.
The replay mark accounts for both delays and the copy denoiser's latency.
[WakeMicSource](../src/roomkit_assistant/wakeword/replay.py) replaces only
matching microphone blocks in the first replay, using up to four seconds of
filtered audio at the session rate. Detection-only processing stays out of
this replay. A match, suspension or shutdown releases the tap. On older
SDKs or a device that supports only mono, standby uses the original filter.

**Live.** [SessionPlayback](../src/roomkit_assistant/session_playback.py)
runs on the inbound DSP worker after the provider's usual AEC. Each session
opens its own tap. Historical blocks have no new reference. The adapter
restores the original sample rate and block length. In Voice Channel mode
with a local VAD and DPDFNet, `DenoisedVADProvider` uses a copy to find
speech and maps its boundaries back to the recognition samples, compensating
for DPDFNet's 50 ms delay. Other denoisers keep their existing role.

**Dictation.** [PlaybackDictationBackend](../src/roomkit_assistant/dictation_playback.py)
filters on a worker for offline, streaming and OpenAI dictation. Stop ends
microphone capture and drains pending samples before finalization. Cancelling
discards the remaining queue. A new dictation gets a fresh filter.

`wakeword/listener.py` pauses detection during sessions, dictation and Settings.
With the wake word off, the source stops and sessions open the device themselves.
While it is on, `Engine.keep_ready` connects the next session's MCP servers ahead
of time through `SessionStandby`. Each session checks them, takes them over and
closes them as its own.

### Conversation memory

With **Remember conversations** on (default), each conversation has its own durable
roomkit room. `Engine.start(conversation_id=..., resume_context=...)` either resumes
that room or generates a new ID. Live calls within a thread share a room; unrelated
threads never share context. Both modes receive a fenced recap of the selected thread
only in `Engine._session_prompt` (user prompt, recap, attitude). The Voice Channel's
AIChannel reads only the current call's events through `memory.session_window`, avoiding
duplicate history and treating old requests as quoted context. Recap input is bounded
to 50 messages and 24,000 characters.

Each desktop thread stores a stable agent ID in `ui_conversations.profile_id`.
Older rows use `conversation`. `ConversationHistory.prepare` pins this choice
before starting chat or Live. `desktop_profiles.session_settings` applies the
profile to a copy of the settings before the engine checks for session reuse.
It narrows the integrations before discovery and adds denied built-ins to
`disabled_tools`. Custom profiles also require a tool declaration at dispatch.

`recall_conversations` searches the catalogue for the same profile. Background
task rooms stay outside the catalogue. The search excludes events in the open
room since `Engine._session_since`. A reused text session keeps that timestamp.
Each hit includes the conversation title. If nothing matches, the five most
recent other conversations for the same agent appear as suggestions.
Recap and recall give times on the computer's clock with their UTC offset.

`ConversationStore` owns the `ui_conversations` table alongside roomkit's tables in
`conversations.db`. It saves titles, their source (fallback/generated/manual), timestamps
and display snapshots atomically, without
changing roomkit's schema or version. Snapshots retain interrupted text, speaker names
and tool outcomes, including the HTML of loaded MCP Apps. Replay recreates their
sandboxed views and delivers the saved input and result, with server tool calls disabled.
`ConversationHistory` autosaves changes and flushes on hangup, navigation and close.
It imports the former `main` room as **Earlier history** through roomkit's
`get_conversation()` (messages only, unlike `get_timeline()`). `ui_migrations` records
the import version: earlier snapshots containing lifecycle/system events are repaired
once, preserving subsequent Live exchanges, tool results and all source events.
With history saving off, both the catalogue and new roomkit events stay in memory;
private continuations leave the saved thread unchanged. The drawer opens over the whole
conversation surface and traps focus within it; switching threads requires Live to end.
It displays 30 recent threads by default and searches the full catalogue by title.
Settings lives in the drawer footer, available once Live ends.

`conversation_titles.py` summarizes a bounded excerpt through the configured text
provider, with no tools and a 15-second timeout. The engine owns title tasks so teardown
cancels and awaits their clients before cleaning up file descriptors. A request deferred
until hangup starts after the engine's final descriptor sweep. Results target the captured
conversation ID; generated titles cannot overwrite a manual name or retitle another
selected thread. Provider errors leave the first-message title intact.

### MCP Apps

A tool declaring a `ui://` resource URI triggers `MainWindow._fetch_and_show_app`: the HTML is fetched over MCP, served from a local `http://127.0.0.1` server with its own CSP, rendered in a `QWebEngineView` (one profile per widget), and wired to Python over QWebChannel JSON-RPC (`mcp_app_bridge.py`). Its output attaches to the existing `ToolActivity` row; results and app widgets are matched by invocation ID, including simultaneous calls to the same tool. The row retains an outcome received before the HTML loads. App-initiated `tools/call` requests are proxied through the engine's server-scoped MCP path. An app whose session ended while it loaded is dropped.

Loaded HTML belongs to the tool row's snapshot, even if WebEngine is unavailable.
History reopens the page from that snapshot without reconnecting MCP or repeating
the tool call. The bridge queues the original input and result until the page is
ready. Restored pages and pages whose session ended keep their display but reject
new server calls. Pages that fetch their display data with `tools/call` receive the
saved response for the same tool and arguments, using their new request ID. Each row
owns its `app_results`: up to 64 distinct requests, latest response per request.
Only changed data triggers autosave; responses arriving after navigation cannot
update another page. Clearing the conversation releases web views and HTTP content.
Late HTML arrival also triggers autosave. Older snapshots without HTML retain
their ordinary tool row and text result. Private conversations keep the HTML in memory.

## External integrations

- **AI providers**: Gemini Live + Gemini API, OpenAI Realtime, GPT-Live + API, Anthropic API, xAI Grok, Deepgram Voice Agent, ElevenLabs Conversational AI, vLLM/Ollama-compatible local endpoints, llama.cpp (roomkit downloads a pinned `llama-server` build and the GGUF model); ElevenLabs/Gradium/Deepgram/Azure MAI for voice.
- **MCP servers**: user-configured, three transports (stdio subprocess, SSE, streamable HTTP), Bearer, raw API key, Basic or OAuth2 for HTTP servers; OAuth2 uses a localhost callback server.
- **skills.sh**: public search endpoint used from settings; GitHub-backed results
  install through explicit git sources, while well-known results are downloaded over
  https into local skill folders after index/path validation.
- **edge-ai-models (GitHub)**: model distribution repo; downloads resolve Git LFS pointers to S3 URLs. Hugging Face serves the Smart Turn model, pinned to a commit and a SHA-256; sherpa-onnx's releases serve the wake word model, pinned to a SHA-256.
- **Update check**: PyPI's JSON (`/pypi/roomkit-assistant/json`) for a Python install, GitHub's latest release for the built app; at most once a day, with an ETag, a 10 s timeout and no other data than the app's version in the User-Agent. Off in About.

## Infrastructure & deployment

There is no server component. Distribution is a PyInstaller bundle built by GitHub Actions
(`.github/workflows/build.yml`, from a `v*` tag) for macOS (DMG), Linux (tar.gz), and
Windows (ZIP). The Linux job also archives the optional skills from the same tag.
The macOS job publishes a DMG only after Developer ID signing and notarization of
the app and disk image. Development builds remain Actions artifacts.
The same tag publishes the wheel to PyPI
(`release.yml`, Trusted Publishing) and, for a notarized app only, a Homebrew cask to
`roomkit-live/tap`. Both release workflows run CI (`ci.yml`: ruff, format check, bandit,
mypy, pytest, a Windows import check) as their first job, and refuse a tag that does not
match the project version (see [technical.md — Testing](technical.md#testing-strategy)).

## Security architecture

- **API keys, OAuth tokens, MCP OAuth client secrets, the header values of MCP HTTP servers, and secret-looking env values of MCP servers and CLI tools** are stored via `SecretStore` (`settings_secrets.py`): OS keyring first, with a QSettings fallback when no keyring backend is usable or a write was refused. MCP OAuth tokens are bound to the server URL they were issued for and dropped if it changes.
- **MCP stdio servers** are launched as subprocesses from user-entered commands (list form, no shell). The SDK inherits only a small default environment; roomkit assistant passes only explicitly configured env values (plus a search `PATH`), with secret-like values removed from plaintext settings.
- **CLI tools** run a declared binary with arguments the model chooses, with the user's permissions, without asking; the settings page says so. No shell is involved.
- **Skills are arbitrary code/instructions** loaded from git repos or local folders. skills.sh is used for discovery; GitHub-backed marketplace results become explicit Git sources (git runs bounded in time, without prompts, isolated from any inherited `GIT_DIR`), and well-known marketplace results become local sources fetched over https only, under byte caps. v0.2 `skill-md` well-known artifacts are checked against their SHA-256 digest, but legacy `files[]` well-known sources do not provide signatures — installation is still the trust decision.
- **MCP App HTML** runs inside QWebEngineView with the same-origin policy on (never `--disable-web-security`) and a request filter: a request or an opened link must target a public host — every address the name resolves to globally routable, numeric IPv4 forms parsed as a browser does (`url_policy.py`). App-initiated tool calls are limited to the owning MCP server.
- **Conversation history** (`conversations.db`) is created readable by its owner only (0600), side files included. Past lines reach a realtime prompt fenced as a record, not as instructions.
- **Session recordings** are plain WAV files in a folder the user picks; the settings say they are not encrypted.
- Input boundaries: tool arguments arrive as JSON and are passed to MCP servers verbatim; built-in tools validate their own inputs.

Known gaps (documented honestly): MCP stdio servers and CLI tools run with the user's full
trust. See [technical.md — Technical debt](technical.md#known-technical-debt).

## Scalability considerations & current limits

- **One voice session at a time** — enforced by the engine state machine; a second `start()` while non-idle is ignored.
- **Single process, one UI + async thread**; the audio DSP chain runs on one roomkit worker thread, the wake word's recognizer on a thread of its own, and blocking work (model downloads, paste and CLI subprocesses, git) on executor threads. The llama.cpp server runs on its own thread and event loop.
- Local models are cached across sessions (STT/TTS/diarization/Smart Turn keyed by config) to avoid multi-second reload on every call; the llama.cpp server outlives sessions.
- The fixed 420×700 window and single-room design are deliberate product constraints, not technical ones.
