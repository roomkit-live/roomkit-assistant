# Features

> _Generated: 2026-06-11 — updated 2026-10-12 for roomkit 0.99.0 — re-run /project-review to update_

Implementation details for each feature are in [technical.md](technical.md);
system context in [architecture.md](architecture.md).

## Core features

### Voice conversation — two modes

| | Realtime (speech-to-speech) | Voice Channel (STT → LLM → TTS) |
|---|---|---|
| Providers | Gemini Live, OpenAI Realtime, OpenAI GPT-Live, Deepgram Voice Agent, ElevenLabs ConvAI, xAI Grok | LLM: Anthropic, OpenAI, ChatGPT (your plan), Gemini, local (vLLM/Ollama), llama.cpp, Uzu |
| STT | provider-native | Sherpa-ONNX (local), MLX Audio (local), Gradium, Deepgram, Azure MAI-Transcribe, Meta Muse, Google Gemini |
| TTS | provider-native | Pocket TTS and Vui (local), Qwen3-TTS (voice clone), Gradium, ElevenLabs, Azure MAI-Voice, Google Gemini |
| Latency | lowest | depends on the three stages |
| Offline capable | no | yes (local STT + local LLM + a local TTS) |
| Usage shown | tokens | tokens + cost estimate (catalog pricing) |
| Code | `engine_realtime.py`, `realtime_providers.py` | `engine_vc.py`, `engine_vc_helpers.py`, `vc_stt.py` |

Both modes share: echo cancellation (WebRTC/Speex), barge-in interruption, optional WAV
recording, MCP + CLI + built-in tools, skills, attitudes, conversation memory, and the
wake word. Voice Channel sessions support the selected noise reduction, VAD (TEN/Silero),
speaker diarization, the Smart Turn detector, barge-in modes and TTS filtering. A
realtime session started with diarization enabled runs without it and says so in the chat.

Local voice detection waits for **600 ms** of silence to end a turn. To change
this delay, go to **Settings → Audio & voice → Devices & processing → Voice
detection tuning → Silence (ms)**. Clear the field to restore the default.
Sherpa-ONNX uses this setting with a selected VAD model. Offline Sherpa-ONNX
models, MLX Audio and Azure MAI-Transcribe also use it with **Automatic
(energy)** when no model is selected.
Providers that detect their own turns keep their own timing.

A missing backend never fails silently: the provider is marked in Settings with an
Install button under it, and a session started with it offers the same Install in the
chat; Settings → Models & components → Components lists them all (`features.py`, `components.py`).

### Realtime providers

- **Gemini Live** — options follow what the selected model takes (roomkit's
  `live_model_profile`). On the 3.8 family "AI can speak unprompted" and "Emotional
  responses" are disabled with a tooltip saying why; `gemini-3.8-live-extended-thinking`
  gets a Thinking level; the family gets transcription options (language may change
  mid-conversation, language hints, a custom vocabulary).
- **OpenAI Realtime** — reasoning effort (gpt-realtime-2+), voice speed (0.25–1.5).
- **OpenAI GPT-Live** — full-duplex: it listens while it speaks, can backchannel, and
  hands reasoning and tool calls to a backend model OpenAI hosts ("Tools Model" and its
  effort, gpt-6.1-terra at low by default). It sees none of the tools: it is told what
  they do, by purpose and by MCP server (`live_backend.py`). GPT-Live 1.1 by default, GPT-Live 1 still
  offered; voices include French (Brise, Sillage), German, Hindi, Japanese and Korean
  ones. Shares the OpenAI key field.
- **Deepgram Voice Agent** — listen/think/speak composition: STT model, language,
  think provider and model, the TTS vendor Deepgram hosts (Aura, ElevenLabs, OpenAI) with
  its voice and speed, and an opt-in half-duplex mode that mutes the mic while the agent
  speaks.
- **ElevenLabs Conversational AI** — agent ID; model, voice and turn detection live on
  the dashboard agent.
- **xAI Grok** — server-VAD tuning (threshold, silence, prefix padding).

Model and voice lists come from roomkit's offline catalogs; a saved id outside the list is
kept, never replaced. Agent Skills reach realtime sessions as well as Voice Channel ones.

### Voice Channel details

- **ChatGPT (your plan)** — no API key: Settings → Providers & keys → Continue with
  ChatGPT signs in through the browser; the conversation, text chat and tasks then run on
  the plan (OpenAI's Responses API), its models listed from the account. The tokens stay
  in the system keychain (a private file where there is none).
- **Model lists** from roomkit's catalogs (Claude, OpenAI, Gemini). Claude defaults to
  Claude Sonnet 5.5 and Gemini to Gemini 3.8 Flash; a stored retired default moves to the
  new one once, and the chat says so. A deprecated model the user picked is kept, with a
  notice at each session.
- **Uzu** runs Mirai checkpoints locally on Apple silicon with macOS 27 or newer.
  In **Models & components → LLMs**, discover Mirai or Hugging Face models, resume
  transfers in **Downloads** and choose **Installed → Use for…** to assign a role.
  Uzu requires the management bindings described in the [setup guide](../README.md#mlx-audio-setup).
- **llama.cpp** — a model downloaded in Models & components → LLMs (the GGUF field lists
  them), a Hugging Face `repo:quant` or a `.gguf` file; roomkit downloads a pinned
  `llama-server` build (SHA-256 checked), and the server outlives the session (one per
  model and context size). The context is 32,768 tokens unless set: the tools are in
  every prompt (Tool search stays off for a local model), and a prompt longer than the
  context says so in the chat with what to change. A downloaded `repo:quant` starts from
  its file, offline
  included; one not downloaded is fetched by llama-server at the first session. Under
  the field, whether the model is here and fits this computer (a warning, never a block).
- **Local model thinking** — "Model thinking (slower answers)", off by default, for vLLM,
  Ollama and llama.cpp: a reasoning model otherwise thinks for seconds before a spoken
  reply. A model that always reasons cannot be switched off; the hint says so. Its
  reasoning is never spoken. On llama.cpp the setting rides each request (the running
  server serves both), and a turn that thinks may fill the context window.
- **Thinking and effort** (Think · LLM, Claude and Gemini) — Claude: Thinking (model
  default / on / off) and Effort (model default, low to max), set apart since effort also
  shapes the answer with thinking off. Gemini: one thinking level, Off included. They
  reach roomkit's `AIChannel` as `enable_thinking` / `reasoning_effort`
  (`engine_vc_helpers.reasoning_options`), and roomkit sends each model what it takes: a
  model that always thinks runs at its lowest level for Off. Every cloud LLM turn gets
  `max_tokens` 16k (64k at Extra high and Max): roomkit's 1024 cut replies and tool
  calls, since reasoning counts against it and Claude 5.x and Gemini 3.x reason when
  nothing is set. A local model keeps its server's budget. The note under the fields
  reads roomkit's catalog for what the selected model does differently. OpenAI has none:
  a voice turn carries tools, and with tools roomkit sends GPT-5.4 and later no reasoning.
- **Pocket TTS** — the default TTS: Kyutai's local voice, CPU-friendly, in English,
  French, German, Spanish, Italian, Portuguese and Dutch (larger variants for all but
  English). By default it speaks the speech-recognition language (English when Pocket has
  no model for it); a pre-made voice or a WAV to clone (cloning needs the gated
  `kyutai/pocket-tts` weights).
- **Vui** — Vui Nano (fluxions.ai), local on an NVIDIA GPU, English only, Python 3.12
  only (the `vui` extra). Each reply is generated inside the conversation: the Voice
  Channel hands Vui the dialogue, your voice included, and cuts it to what you heard after
  a barge-in. One of its four voices (Maeve, Abraham, Rhian, Harry) or the clip in Ref
  Audio and Ref Text. The session's prompt asks for replies in English; with audio tags
  on, it lists the sounds Vui makes (`[laugh]`, `[sigh]`, `[breath]`…), and any other
  bracketed word is kept from the voice. Changing its voice frees the previous model
  before the next loads.
- **Azure MAI-Transcribe / MAI-Voice** — Microsoft Foundry speech, one resource and one
  key for both. MAI-Transcribe finds no turns itself, so the session always gets a VAD
  (the chosen model, else an energy VAD).
- **Live previews** in **Listen · STT** apply to local batch models.
  Whisper, Parakeet and MLX Audio share the same switch.
  Changing the model preserves the setting. Turn previews off for one
  pass at speech end. Native streaming and manual dictation keep their own
  behaviour.
- **[MLX Audio](../README.md#mlx-audio-setup)** runs Cohere Transcribe 2.0
  Nano and 2B locally on Apple silicon with a dedicated interpreter.
  Voice Channel uses RoomKit's streaming adapter for provisional text and
  transcribes the full turn after local silence detection. Each turn can
  last up to 30 seconds. Choose the model and live preview setting under
  **Listen · STT**. The model library and the provider share one download.
- **Meta Muse Voice Transcribe** — streaming STT on Meta's Model API (25 languages,
  French included). The model ends each turn itself, after about 550 ms of silence,
  so the session gets no VAD. The speech-recognition language becomes a bias (none
  set: Muse takes what it hears); a language Muse does not list (Russian) is refused
  at start. Optional keywords bias it toward names and terms.
- **Google Gemini STT / TTS** — on the Gemini key Gemini Live and the LLM use, so one
  key can run the whole pipeline. The STT is Google's live recogniser
  (`gemini-3.5-transcribe-live`): it streams words while the user speaks and ends each
  turn itself, so the session gets no VAD; the speech-recognition language is its hint
  (none set: it detects among 85+), and an optional vocabulary biases it toward names.
  The TTS defaults to `gemini-3.8-flash-lite-tts`, built for voice agents (3.8 Flash
  acts more, about half a second later), with the 30 prebuilt voices or any id from
  Google's catalogue and an optional style ("warm and calm"). It takes the whole reply,
  not each sentence as it is written, and speaks the reply's language.
- **Start speaking before the full reply is ready** under **Speak · TTS**
  lets Phonon, Pocket, Qwen3 and Gradium start as text arrives. It is on
  by default. Turn it off to give the engine the full reply in conversations
  and phone calls. Speech recognition, interruption settings and model
  caching are independent.
- **ElevenLabs streamed input** — "Stream text to ElevenLabs (lower latency)", on by
  default: each sentence is synthesized as soon as it is written (v4 / v4 Turbo and the
  v2 / v2.5 models). v4 is the default model; v3 has no streaming socket and keeps
  whole-reply synthesis.
- **Barge-in** (Settings → Conversation → Voice setup → Voice Channel → Listen · STT) — Off (the assistant finishes), Any
  speech interrupts, or Words only: roomkit's semantic strategy with its
  `PhraseBackchannelDetector`, so "ok", "mm-hmm", "d'accord" or "merci" let the assistant
  go on while other words stop it. With a streaming STT, sound without words never cuts
  in. A non-streaming (Whisper-type) local STT has no words before the speech ends, so
  there any speech that lasts stops the assistant; the Settings hint says so. It sits with
  the STT because what it can do depends on the STT.
- **TTS filtering** — the voice skips emoji, a JSON object the model wrote instead of
  calling a tool, notes to itself ("(Note: …)"), separators and bracketed stage
  directions; the chat shows the same filtered text. On a voice that performs audio tags
  (ElevenLabs v3, v4, v4 Turbo; Google Gemini), brackets pass through: "[laughs]" is a
  cue there.
- **Audio tags** (Speak · TTS → "Let the assistant direct its voice", off by default) —
  the system prompt hands the model the tags its voice performs ([laughs], [sighs],
  [whispers], [excited]…; `audio_tags.py`) to use where they fit, so the delivery varies.
  Enabled only for a voice that performs them; any other would read them aloud. The chat
  shows the tags as written.
- **Smart Turn** (`smart-turn` extra) — a turn detector that judges from the audio whether
  the user has finished; "Unfinished Wait (ms)" sets how long an unfinished turn waits for
  more speech. Without the extra the setting reads "not installed", and a session runs
  without it and says so.
- **Turn failures in the chat** — a turn the LLM could not answer (bad key, quota), a TTS
  or STT failure, and a local model without tool support each show a line in the chat. A
  transient provider refusal is retried twice before that.
- **Voice cues** — a reply's `[laughs]`, `[whispers]`, `[pause]` (or `<laugh>`,
  `[emotion=happy]`, whatever the voice takes) show in the chat as stage directions: the
  words in muted italics without brackets, a pause as "…". The voice still performs them,
  and the history keeps the text as written.
- **What a tool call does** — with each call, the Voice Channel's LLM and typed turns
  write a short sentence for the person (roomkit's tool-call intents): it is the title of
  the call's row in the chat ("Je cherche la fiche du modem"), the tool's name beside its
  status. The tool never receives it. Realtime models speak instead and write none.

### Voice Channel agent (Settings → Conversation → Voice setup → Voice Channel → Agent)

Three add-ons, all off by default. One that cannot run is left out of the session;
none fails the start. An unavailable speaking policy is explained in session details
and logs; the other add-ons report their absence in the chat.

- **Deciding when to speak** — roomkit's `ClassifierSpeakPolicy`: on each turn one
  classifier call judges whether the speaker finished, put it off, asked for quiet or
  spoke to the assistant, and the assistant answers, offers one short sentence, or stays
  quiet. These decisions stay in the logs. "Just listen" keeps it
  listening until spoken to by its name (the tab's Name field, "Assistant" by default).
  The judgments come from OpenAI Decisions (the OpenAI key), TypeSafe Jev (`typesafe`
  extra and key) or the conversation model (one that answers under a JSON schema). Every
  reply waits for the decision; a classifier that fails or misses roomkit's 2 s bound lets
  the assistant answer, with the fallback recorded in the logs.
- **Thinking while listening** — needs a speaking decision. On the turns the assistant
  stays quiet, the conversation model rewrites its thought (what is said, what it could
  add); with something worth saying it may offer it. Thoughts go to the log only.
- **Work in the background** requires a voice model with tool use enabled.
  In a saved personal conversation, ask for a written result, for example
  “Summarize this PDF and leave the answer here after I hang up.”
  The assistant can start a `start_conversation_task` job. Follow or stop it in
  **Activity → Agent tasks**. Live can return to standby and you can switch
  conversations. The app writes the answer to the originating conversation, without
  opening the microphone or speaking in another session. Keep the app running.
  The task starts with this conversation's messages. For a file request it can also
  read allowed folders, or for research it can use enabled web tools. It cannot
  modify files. Turn off **Continue after Live** in **Tools & Skills → Built-in tools → Conversation**
  to disable this option. It is unavailable in joined calls, private conversations
  and sessions opened by automations.

  For a spoken reply or work requiring the session's MCP or CLI tools, the assistant
  uses roomkit's `work_in_background`. The chat shows when it starts and how it ends.
  Idle hang-up waits for this work. Hanging up manually cancels it.

  **Voice tasks run on** selects the model for both kinds of voice work,
  the conversation's (the default), or any LLM Think · LLM offers — Anthropic, OpenAI,
  Gemini, a local vLLM/Ollama server, llama.cpp or Uzu — with its fields below it. A cloud
  model starts on Think · LLM's and uses that provider's key; a local field left empty
  takes Think · LLM's value. The rows are Think · LLM's, reasoning included (Claude's
  thinking and effort, Gemini's thinking level): left at Model default, a task reasons as
  its model does, never as Think · LLM's spoken replies are set, and a local model's Model
  thinking is on by default since nobody waits on a task's first word.
  A llama.cpp server starts while the session opens, without holding it up (the chat
  says if it cannot); the same GGUF and context as Think · LLM share one server, a
  different one runs beside it. The session details list the model as "Background
  tasks · LLM". Not installed or without its key, the tasks stay on the conversation
  model, and the chat says why. Whatever the model, a task is not given
  the tools that act on the live conversation or the desktop (`toolset.SESSION_TOOLS`:
  hang up, attitudes, voices' names, the desktop tools); roomkit refuses one called anyway.

The session's cost counts the turns of tasks tied to Live, priced as the model they
run on. It excludes independent written tasks, the classifier and the thinker.

### Wake word

Settings → Wake Word. Type a phrase in French, say it, and a session opens. Detection runs
locally and continuously; nothing leaves the machine until the phrase is heard.

- **Phrases** — enter French words and separate phrases with commas. Each phrase needs
  at least five sounds to limit false activations. The detector checks pronunciation
  as you type. If the phrase is too short, add a word. Spell out digits.
- **Recognizer** — Kroko's French streaming recognizer (~57 MB), free for noncommercial
  use only, or TinyASR (~34 MB), which allows commercial use and needs the native
  providers (macOS 26 or later on Apple silicon, Linux x86-64). The page shows the terms
  before the download. TinyASR works little in silence and uses less memory. Similar
  phrases activate it more often: choose a distinctive phrase, or Cautious. A download
  shares its progress and retry state with the library; closing Settings does not
  interrupt it.
- **Sensitivity** — Cautious, Balanced or Responsive: how far from the phrase speech may
  sound.
- **Music and background noise** — in Audio & voice → Processing, choose
  **Noise reduction** to listen to both the original microphone and a filtered
  copy. This works before a session starts in either mode and uses more CPU.
  DPDFNet and GTCRN need their local models. If the filter is unavailable,
  the original microphone still works. Select **None** to disable noise reduction.
- **Cancel Mac playback echo** in Wake Word uses the sound from all other
  Mac apps, including browser videos, music and calls, to reduce speaker
  echo in a copy of the microphone signal. The original microphone keeps
  listening in parallel. Stereo capture falls back to mono when needed.
  **Noise reduction** can also process a copy for detection.
- To keep filtering during conversations and dictation, turn on the separate
  **Cancel Mac playback echo** switch in **Audio & voice → Devices**.
  It covers both Live modes and dictation, including drafts. Joined calls skip it.
  It requires a RoomKit SDK with stereo playback suppression. The added audio
  delay is about 120 ms. **Lower other apps** controls volume independently.
- Both switches default to off. They need Apple silicon, macOS 26 or later
  and System Audio Recording permission. The reference stays in memory on
  the Mac. The selected provider receives microphone audio, which can still
  contain background sound. Loud music can mask speech. External speakers
  playing from a different device have no matching reference.
- When the wake word is on and cannot listen (no phrase, no model), a notification says
  what is missing.
- **Replay** — the request said right after the phrase reaches the provider: sessions
  subscribe to the shared microphone and replay from the wake mark (both modes, when the
  microphone's rate fits the session). When playback cancellation recognizes the
  phrase, the replay keeps the echo reduction on the corresponding microphone audio.
- **Ready sessions** — while the wake word is on, the MCP servers of the next session are
  connected ahead and stay so between sessions; one that stopped answering is connected
  again when a session starts. The voice provider opens, and bills, with the session.
- **Auto-hangup** — "Automatic hangup" after a set number of
  seconds (15 by default), never while a tool call is in flight or the assistant speaks;
  the wake word then listens again, and the chat says why the session closed. It applies
  to sessions opened by the wake phrase or an automation. A session started from the button or a shortcut
  stays open until the user ends it or asks the assistant to hang up.
- The listener stands down during a session, during dictation and while Settings is open.
  With the wake word off, the shared microphone is released.

(`wakeword/`, `session_standby.py`, `session_ending.py`, `wakeword` extra)

### Other apps lowered during Live (Settings → Audio & voice → Devices)

"Lower other apps" (off by default) plays every other application quieter while a Live
session lasts, at the level chosen below it (−10, −15 or −25 dB), and brings them back when
the session ends, a failed start included. The wake word lowers them as soon as the phrase
is heard, before the session exists. The assistant's voice and the app's sounds keep their
level. Typed turns, dictation and a joined call leave the other apps as they are; with
"Join a call" on, the wake word lowers nothing before the session knows whether it joins
one. macOS asks once to let the app record system audio. If you decline, the session goes on and
the chat says the others were not lowered. Nothing stays lowered if the app quits or dies.

It is roomkit's audio focus (RFC §12.13) over roomkit-devices' `SystemDucking`: each Live
session's local transport holds the app's one focus, and the wake word holds it under
"wake-word" until the start ends. This feature needs Apple silicon with macOS 26 or later.
The desktop app includes RoomKit 0.126.0 and RoomKit Devices 0.6.0 on Apple silicon.
On other platforms the switch is off and says why.
(`audio_focus.py`)

### Conversation memory

Settings → Privacy & memory → "Remember conversations", on by default. Each thread
has its own room in `conversations.db` (readable by its owner only), title, transcript
and tool results. Hanging up retains the thread. The top-left history icon opens a
full-width sliding panel with **Recent** (the 30 most recently active threads), search
across all conversation titles, **New conversation**, and **Settings** at the bottom;
opening an existing thread never starts audio. Press Live to continue it. Switching
threads is available once Live ends. Old shared history is imported once as **Earlier
history**, without changing its source events.

The first user message supplies a provisional title. After the first exchanges, one
background request asks the configured text model for a short subject in the user's
language: the model that answers in a typed conversation, the selected LLM in Voice
Channel, or the corresponding Gemini/OpenAI text model in Realtime. Other realtime providers, unavailable models and failed requests
keep the provisional title. **⋯ → Rename** or **F2** sets a name that automatic titles
cannot overwrite. Renaming does not reorder recent activity. Private threads keep
their titles in memory too. (`conversation_titles.py`)

**⋯ → Delete…** or the **Delete** key (Backspace on a Mac keyboard) removes a thread
after a confirmation, Cancel by default: its snapshot, roomkit's room for it (every
event and the search index `recall_conversations` reads) and the rooms its background
tasks ran in, then compacts the database so the deleted text does not linger in its
free pages. Deleting the open thread empties the chat. A text session waiting for the
next message is closed first; Live must end before. (`ConversationStore.delete`,
`memory.delete_room`)

Both modes receive a fenced recap of only the selected thread (up to 50 messages and
24,000 characters). When enabled, `recall_conversations` searches saved
conversations with the same agent, including earlier sessions of the open thread.
It excludes the current session. Each hit gives the title and local time with its
UTC offset. If nothing matches, it suggests the five most recent other threads
for this agent.
Times in the recap are local too, with their offset. Earlier requests
are context rather than new commands; cut answers are marked interrupted. Voice Channel
uses `session_window` for the current Live call, so older calls do not enter context
twice. The recap survives attitude changes. With history saving off, new exchanges
stay in memory until the app closes, including when continuing a saved thread; that
thread's saved version stays intact. (`conversations.py`, `memory.py`,
`widgets/conversation_history.py`)

### System-wide dictation

Press a global hotkey anywhere in the OS, speak, then press again — the transcription is pasted
into the focused application (macOS, Linux X11/Wayland, Windows). STT can be local
(sherpa-onnx models), OpenAI, or Deepgram. A tray icon shows recording state; a press
during a start or a stop is replayed once it settles. A single-modifier hotkey fires only
on a tap, not when the modifier is part of a chord. (`stt_engine.py`, `hotkey.py`,
`desktop_tools.py`, through roomkit-tools)

On macOS, automatic paste uses System Events and may need permission in Privacy &
Security → Accessibility and Automation → System Events for roomkit assistant (or the terminal
launching a checkout). If the paste is refused or times out after copying, the transcript
remains on the clipboard for manual ⌘V. The app reports this and does not retry the
keystroke automatically, because a timeout does not prove that nothing was inserted.

### Speaker diarization & primary-speaker mode (Voice Channel only)

**With Meta Muse as the STT**, Muse tells the voices apart itself, live: no speaker
model, no enrolment. The chat shows each turn under its voice ("Speaker A", "Speaker B",
in the order they first speak), and a change of voice ends a turn. Naming them:

- **A plain click** on a voice's name above its bubble asks who it is: a name typed, or
  picked among the enrolled speakers and the names given this session. Every turn of
  that voice, past and to come, takes the name.
- **The assistant** names those who introduce themselves ("I'm Julie") with its
  `name_speaker` tool, shown as "Speaker B → Julie". It never renames a voice you named,
  never gives your name or a name another voice carries, and takes plain names only.
- **The first voice is you** (Settings → Audio & voice → Speaker recognition, on by default): you open the session,
  so the first voice takes your name ("Your name", else the primary speaker profile's).
  Whoever speaks first is taken as you, though; a click puts it right.

Each turn's prompt ends with who is who once two voices have spoken, so the turns said
under a label before it was named still read as that person. *Primary speaker mode*
lets through only the voice carrying your name, and nothing while none does. Muse knows
nobody from one session to the next; a stream that starts over (after an hour, or an
error) tells the voices apart afresh ("Speaker A#1"), and the names are to give again.
(`speaker_roster.py`, `speaker_naming.py`, settings → Audio & voice → Speaker recognition)

**With local STT**, enroll speakers from a 10 s recording (split into overlapping windows for robust
embeddings) on the microphone sessions use. During a session each utterance is attributed
to the voice heard longest over it: the chat labels the enrolled name or "Unknown", and
the model reads the speakers' names once several people talk. *Primary speaker mode*
makes the assistant answer only utterances attributed to the enrolled primary speaker;
when nobody can be recognized (no speaker model, no voice detection, no primary speaker
enrolled with this model) it answers no one, and the chat says why.
(`enrollment.py`, `speaker_manager.py`, `hooks.py`, settings → Audio & voice → Speaker recognition)

### Tools: MCP + CLI + built-ins + MCP Apps

- **Session details**: the Live header's information icon opens a full-width panel
  matching conversation history. It groups the current model/personality, reported
  token usage and cost, tools, skills, assistant behavior and unavailable integrations.
  Search names or descriptions; expand entries to read their full descriptions.
  Updates preserve the search and expanded entries. Opening the panel leaves audio
  running and the transcript's layout intact; hangup closes and clears it. A written
  reply's session has the same icon while it is open. Once a session is over, Live or
  written, the conversation keeps what it ran: its header's information icon opens the
  panel on that last session (models, personality, usage, tools and skills), from
  history too.
- **Activity in Live**: compact rows show each tool's readable name and actual state
  (working, done, failed or stopped). Click a row to inspect its input and result;
  details are selectable plain text, with a bounded preview for large outputs.
  Interactive MCP output shares the same row. Repeated calls keep separate results.
- **Built-in tools** (on unless turned off in Settings → Tools & Skills → Built-in tools): date/time, roomkit info, attitudes (list, set),
  end-conversation (only on an explicit goodbye), and `recall_conversations` when memory
  is on. (`builtin_tools.py`, `engine_tools.py`)
- **Desktop tools** (roomkit-tools, those this desktop serves): look at the screen
  (`screen_capture`), list the cameras and take a photo when asked (`camera_capture`:
  the photo shows in the chat and the model looks at it; macOS asks for the camera the
  first time), name the
  window in front, read the selected text, read or write
  the clipboard and paste where the user types, set the volume and press the media keys,
  start, list, pause, resume and cancel timers (a notification when one ends), list and open
  applications or a web page. Not given to background tasks. (`desktop_tools.py`)
- **File tools** (roomkit-tools): list a folder, read a text file or a PDF, in the folders
  Settings → Tools & Skills → Built-in tools names (Downloads, Desktop and Documents by default);
  a path anywhere else (`~/.ssh`, the rest of the home folder) is refused before
  anything is read. Background tasks get them. (`file_tools.py`)
- **Local network** (roomkit-tools) requires **Settings → Tools & Skills → Built-in tools →
  Allow network tools**, which starts off. In a personal text or Live conversation,
  **List devices** (`network_devices`) lists devices that answer Bonjour or UPnP.
  **Check network settings** (`network_check`) reviews the settings they advertise.
  Both run on demand, accept no target and leave optional device probes off.
  Devices that are asleep or do not advertise may be missing. Only allow this
  on trusted networks. Names, models, addresses and advertised services can
  reach your conversation model, including a cloud provider. Joined calls and
  background tasks have no access. These switches are independent of device
  automations. (`network_tools.py`)
- **Web tools** (roomkit-tools): search the web (Exa without an account, or OpenAI's web
  search with the Providers key) and read a public page. Background tasks get them, to
  look things up while the conversation goes on. (`web_tools.py`)
- **[Agent profiles](../README.md#agent-profiles)** in Settings → Workspace
  lets you choose a desktop identity, personality, instructions and allowed tools
  for chat and Live. Set a default under Conversation or pick an agent for a new
  thread in Conversations. The outgoing SIP and WhatsApp call default is separate
  and can be overridden when approving a call. Existing phone profiles migrate
  automatically.
- **Communications** in Settings → Integrations groups accounts, calls, messages and
  contacts. Open **Configure WhatsApp** to [link a personal number and a
  dedicated assistant](../README.md#link-both-whatsapp-accounts) independently.
  Choose a number above the tabs to manage permissions. Each group can
  receive replies from only one account.
  Use **[Unlink…](../README.md#change-the-linked-whatsapp-account)** beside the
  saved number to remove the device and link a different account.
  Configure SIP in Accounts. Calls and outgoing
  private messages each require a separate opt-in. Both use the same saved contacts
  and ask for approval on each request. Replies stay in WhatsApp.
  Open **Manage contacts** to edit names and numbers side by side. Use
  **+ Add contact** to add a row and **×** to remove one. SIP calls also accept
  extensions. Choose **Import CSV…** to paste lines such as `Marie;+15145550123`
  or select a UTF-8 file with an optional `nom;tel` header. Review the count
  before importing. The import skips invalid rows and duplicate name and number
  pairs, and keeps existing contacts.
- The **[Dedicated assistant](../README.md#choose-the-whatsapp-account-role)**
  role verifies the human owner with a private code and local confirmation.
  It disables personal calls, contact searches, contact sends and self-chat.
  A group needs explicit approval and starts with **Only me**.
- **[Reply to my private messages](../README.md#message-the-dedicated-assistant)**
  gives the verified owner a private conversation with the dedicated
  assistant. Choose its name, typing indicator, photo analysis, voice note
  transcription and web search independently of groups, alerts and Message
  yourself. **Thinking reaction** shows 👀 after five seconds. **Remember
  private chat** can restore the last 12 exchanges, including up to two
  photos, across restarts. **Clear memory…** resets the conversation.
  Enabling replies sends a private welcome with the chosen name.
  **[Reply mode](../README.md#whatsapp-voice-replies)** defaults to Text.
  Adaptive responds to recordings with voice and other messages with text.
  Choose Voice or Voice + text for every reply. The selected speech service
  synthesizes the answer.
- **[WhatsApp guests](../README.md#manage-whatsapp-guests)** lets you approve
  a number, review private `!access` requests and revoke a guest. Each guest
  gets a private welcome and starts with a separate text conversation.
  Grant photos, voice notes, spoken replies, incoming calls, texts during
  calls and web search individually. Guest history stays in memory.
- **[WhatsApp groups](../README.md#add-an-assistant-to-a-whatsapp-group)** let members
  address an assistant by mention, quoted reply, name or command. Each enabled group
  has its own instructions, memory and optional context from the discussion.
  [Photos and voice notes](../README.md#photos-and-voice-notes) are separate
  opt-ins. A voice note must quote a recent assistant message.
- **Built-in tools** in Settings → Tools & Skills holds the other built-in tool switches.
  Turning a tool off hides it from the model and blocks execution. MCP servers
  and CLI tools keep their own switches. (`tool_catalog.py`, `widgets/settings/tools_page.py`)
- **CLI tools**: declare a local binary once (Settings → Tools & Skills → CLI tools) and the model can run
  it, its `--help` seeded into the tool description. The page warns that a declared CLI
  runs with the user's permissions and any arguments the assistant chooses, without
  asking — unless a skill an MCP server serves is active (below). (`cli_tools.py`,
  `cli_help.py`)
- **MCP servers**: stdio / SSE / streamable-HTTP transports, configured in
  Settings → Tools & Skills → MCP servers. HTTP authentication offers None, Bearer token,
  raw Authorization API key, Basic username/password or OAuth 2.0. Secret fields are
  masked; extra headers live under Advanced options and use the same secret store.
  Older Authorization headers populate the matching method automatically; OAuth owns
  its Authorization header, and choosing None removes it. Missing credentials are
  explained before connecting. An MCP tool named like a built-in or CLI tool, or with a
  name providers refuse, is left out and named in the chat. A session speaks the 2026
  protocol when the server offers it, the initialize handshake otherwise. (`mcp_manager.py`)
- **MCP discovery** — [browse RoomKit picks and search the official registry](#discovering-mcp-servers).
  Review the source before adding a disabled server.
- **Local MCP bundles**: [install a .mcpb file](#installing-an-mcp-bundle) from
  the MCP servers page. Imported servers, their skills and their instructions
  start disabled.
- **Skills from MCP servers** (MCP Skills extension, SEP-2640): a server that publishes
  skills brings them beside the user's own, named after it (`hugging_face:hf-cli`), in
  both modes. The model sees their names and descriptions; a skill's text is read from
  its server when the model activates it, checked against the listing, and given as that
  server's content. While one is active, a CLI tool runs only once the user allows it for
  the conversation ("Allow this skill to run programs?", Refuse by default, refused after
  60 s without an answer). "Use its skills" on a server's page turns them off; a listing
  that fails or a skill roomkit refuses is named in the chat. (`mcp_skills.py`,
  `skill_approval.py`, `widgets/skill_approval_dialog.py`)
- **Instructions from MCP servers**: what a server publishes on using its tools (dice to
  resolve, names it accepts, which skill unlocks which tools) reaches the model in every
  mode the server's tools do — Voice Channel, its background tasks, typed turns,
  realtime — after the user's prompt, under the server's label and set apart as that
  server's content. An attitude or the memory recap leaves them in place, once, and Tool
  Search does not hide them. "Pass its instructions to the model" on a server's page
  turns them off. (`mcp_manager.py`, `toolset.py`)
- **Time limit per call**: a call to an MCP server's tool is cancelled after 60 s. Raise
  the limit on the server's page, up to an hour, when its tools take minutes. For
  [OSKV](https://github.com/roomkit-live/roomkit-oskv/blob/main/docs/mcp.md), which controls
  the desktop and may wait for your approval, set 600 s. (`mcp_config.call_timeout`)
- Dispatch order: engine built-ins, built-ins, CLI tools, then the owning MCP session. A
  failed call is reported to the model as a failure on every provider.
- **Tool search** (Settings → Tools & Skills → General): with many tools, roomkit
  shows the model a few and hides the rest behind `find_tools`. Automatic (the default)
  decides on roomkit's thresholds, each editable: a realtime model searches above 20
  tools and sees at most that many at once; the Voice Channel's model searches once the
  tools' schemas pass 8000 tokens or 10 % of its context window (the tool count when the
  window is unknown). A local model (Ollama, vLLM, llama.cpp) gets every tool in its
  prompt: Automatic never searches for it. Always search and Never force it either way.
  The built-ins always stay visible. If a player offers compatible playback and
  device lookup tools together, both stay visible too. (`toolset.tool_search_options`)
- **MCP Apps**: tools that declare a `ui://` resource render their HTML UI inline in
  the chat (QWebEngineView + JSON-RPC bridge) and can call tools back through the app;
  they cannot reach local or LAN services. (`mcp_app_bridge.py`, `widgets/mcp_app_widget.py`)
  Their pages and original results now reopen with saved conversations, including
  after restarting roomkit assistant. History viewing needs no MCP connection and does not
  repeat the tool call. Server actions remain available during the active session;
  historical output stays readable after it ends.
  Data fetched by the page itself is saved too, so views such as the dice tray
  can retrieve their original display data when reopened.

#### Google account and Workspace

Open **Settings → Integrations → Accounts → Google** to connect one Google account
on this device. You can test your sign-in before granting access to any
Workspace data. This connection is independent of the API key for Gemini.

1. For a personal account, choose **Google Cloud setup**. In Google's
   [setup guide](https://developers.google.com/workspace/guides/configure-mcp-servers),
   follow **Quick setup for personal use** with **Desktop app** selected.
   Keep **Use this client for an AI-powered agent** checked and download
   the OAuth client JSON. Keep the file private and outside the project.
2. Choose **Connect with Google…** and select the downloaded JSON. Leave
   Settings open while you sign in through the browser. RoomKit uses PKCE
   and a temporary loopback listener. The first request asks only for
   `openid email`. **Test account** checks the verified email with Google.
   You can stop here with every service off.
3. To try Workspace, set **Calendar** to **Read only**, choose **Apply
   access** and approve the requested permissions with the same account.
   Each change requests the full set of selected permissions again.
   **Test Workspace** makes a read request, such as listing at most one
   event. It discards the response without sending it to a model.
   Docs, Sheets and Slides require a file ID, so their test reports
   discovery only. Public tool discovery alone cannot verify access.
4. Choose **Done** to save the service list. In a new conversation, try
   “What is my next meeting?” Custom agent profiles must also allow
   the corresponding MCP server under their tool permissions.

You can also enable Gmail, Drive, Docs, Sheets, Slides, Chat, Tasks and
People. **Read and write** adds tools that can change your data. For
People, **With directory** adds organization directory search. Chat
writes require a configured Google Chat app. On a shared Cloud project,
check the APIs, MCP services, consent screen and user access described
in Google's setup guide. An administrator can restrict access.

The available actions depend on the [tools published by Google](https://developers.google.com/workspace/guides/mcp-server-tools)
and your permissions. RoomKit uses the `/mcp/v1` endpoint for connected accounts.

| Google service | What you can do with extended access |
| --- | --- |
| Calendar | Find, create, edit and delete events |
| Tasks | List, create, edit, complete, reopen, delete and restore tasks. Create and rename lists |
| Gmail | Read, draft, edit drafts, send, label, move to Trash and restore messages |
| Drive | Find and create files, edit metadata, upload revisions and move files to Trash |
| Docs, Sheets, Slides | Read and edit content. Use Drive to manage the files |
| Chat | Read and send messages, manage memberships and reactions |
| People | Search contacts and the directory |

Google may request a [review](https://developers.google.com/workspace/guides/mcp-elicitation)
for a read or a write. Check the tool, recipients and contents before
approving. Closing the dialog or letting it expire grants no approval.
Some actions can run without a prompt. Keep unnecessary services off.

**Privacy and security.** RoomKit stores the connected account and
renewable credentials in the system keyring. If it is unavailable,
unlock or configure it before connecting. **Disconnect** forgets this
connection locally. To revoke Google's grant, visit
[Google Account connections](https://myaccount.google.com/connections).
Account changes take effect immediately. Adding the same service manually
under **MCP servers** creates a separate authorization. For that workflow,
use the exact Google URL, Streamable HTTP, OAuth 2.0 and the Desktop client
ID and secret in Advanced options. Empty scopes select read access.

During conversations the selected AI provider can receive tool results
and conversation history may retain them. RoomKit checks Workspace tool
arguments and returned text for common attempts to override instructions
or extract system prompts. These local pattern checks can miss disguised
attacks or block legitimate text. Treat mail and documents as untrusted.
Review [Google's security guidance](https://developers.google.com/workspace/guides/configure-mcp-security)
before enabling access, including project-level protection with Model Armor.

#### Microsoft account and Graph

Open **Settings → Integrations → Accounts → Microsoft**. RoomKit uses
[Microsoft Graph delegated permissions](https://learn.microsoft.com/en-us/graph/permissions-overview)
with one personal, work or school account. Google stays connected separately.

**First sign-in**

1. If you see **Application (client) ID**, paste the public ID provided by
   your organization or follow the registration steps below. A preconfigured
   installation skips this field.
2. Choose **Connect with Microsoft…**, pick an account in the browser and
   return to RoomKit. **Test account** checks your profile. The first request
   includes only `User.Read` and `offline_access` to read your profile and
   keep you signed in. All service selectors start at **Off**.
3. Try **Outlook Calendar → Read only → Apply access**. Pick the same account.
   Choose **Test services** to check each enabled service. RoomKit requests
   one list for Microsoft To Do and one item ID for other services, then
   discards the samples without calling a model.
4. Choose **Done** to save the service list. In a new conversation, try
   “What's my next Outlook meeting?” For a custom agent, allow the relevant
   Microsoft service under **Accounts** in its tool permissions. The native
   tools in `roomkit-tools` use the signed-in account to access Graph.
   Existing service grants follow the same connection after the upgrade.

**Register a desktop app once**

The person registering the app needs permission to create applications in
an Entra directory. An organization may require administrator approval.

1. Click **Entra setup** to open [App registrations](https://aka.ms/appregistrations).
   Choose **New registration**, name it and select **Any Entra ID Tenant +
   Personal Microsoft accounts**. See [Microsoft's registration guide](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app).
2. Under **Authentication → Add a platform → Mobile and desktop applications**,
   add the redirect URI `http://localhost` and save. RoomKit uses a temporary
   local port and PKCE with the [system browser](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration).
3. Copy **Application (client) ID** from **Overview**. RoomKit needs only this
   public ID. You can also set `ROOMKIT_MICROSOFT_CLIENT_ID` in RoomKit's
   launch environment to offer one-click sign-in with this registration.

If Microsoft shows `unauthorized_client` and “not enabled for consumers”,
check the **Application (client) ID** and **Supported account types** on
the app's **Overview** page. An organization-only registration excludes
personal accounts. For a dedicated RoomKit registration, follow
[Microsoft's instructions to change the supported accounts](https://learn.microsoft.com/en-us/entra/identity-platform/howto-modify-supported-accounts)
and choose the option that includes both organizations and personal accounts.
If the browser stays on the error page, click **Cancel** in RoomKit before
starting a new sign-in.

| Service | Read only | Additional action with approval |
| --- | --- | --- |
| Outlook Calendar | List events in the default calendar | Create a personal event without guests |
| Outlook Mail | List recent Inbox messages and read a message | Send plain text to one recipient |
| OneDrive | List files and folders | Create a folder |
| Outlook Contacts | List contacts or filter by name | Add a contact |
| Microsoft To Do | List task lists and tasks | Create, edit and delete tasks and lists, complete or reopen tasks |

With **Microsoft To Do → Read and write**, try “Create a task called Test
in my Production list”, then “Mark Test as completed”. You can change a
task's title, status, importance or due date. Before an edit or deletion,
RoomKit looks up the current name in Graph and shows it for your approval.
Deleting a list also deletes its tasks. Choose **Cancel** to leave it intact.

List tools return up to 20 items. RoomKit asks you to approve each change or
email. The [Microsoft permissions](https://learn.microsoft.com/en-us/graph/permissions-reference)
for writing to a service can cover more operations than the tools above.
During conversations your AI provider can receive tool results. Only enable
services you trust. The local screening of external text can miss malicious
instructions.

RoomKit stores credentials in the system keyring. **Off → Apply access**
disables a service locally. **Disconnect** forgets the Microsoft connection
on this device. To revoke a grant at Microsoft, use your account's application
permissions or contact your administrator. Reconnecting creates a new
connection with every service off.

#### Apple apps and iCloud Drive on Mac

Open **Settings → Integrations → Accounts → Apple** on macOS. RoomKit uses
accounts already configured on your Mac. It does not ask for an Apple password.

- **Apple Mail** starts off. Enable it and choose **Test Mail** to check
  access to the combined Inbox. The test reads a count and discards it.
  If prompted, [allow automation of Mail](https://support.apple.com/guide/mac-help/mchl07817563/mac).
  Save with **Done** and open a new conversation. Try “List five emails from
  Apple Mail, then summarize the second one.” RoomKit can list up to 20
  messages across all Inbox accounts and read up to 12,000 characters from
  a listed message. It has no tools to send mail, change flags, delete
  messages or open attachments. For a custom agent, allow **Apple Mail**
  under **Accounts** in the agent's permissions.
- **Apple Calendar** and **Apple Reminders** use the same
  [read-only providers](#calendar-and-reminders) as **Tools**. Selecting
  Apple Reminders replaces the local automations provider if selected.
  Choose **Test Calendar** or **Test Reminders** and allow access when macOS
  asks. The test reads the current day and discards it.
- Under **iCloud Drive**, click **Add folder…** and choose a folder in Finder.
  Use **Manage folders** to review or remove access. These are shared with
  **Tools → Files**. Enabled file tools can also move, copy or trash items
  in those folders. For cloud-only documents, choose
  [Download Now in Finder](https://support.apple.com/guide/mac-help/mchl1a02d711/mac).

During conversations, the AI provider can receive the results. Treat email
and documents as untrusted content.

#### Discovering MCP servers

Open **Settings → Tools & Skills → MCP servers → Discover**. Typing filters
**RoomKit picks** on your device by app or use case. Each pick has an example
question. The Blender pick downloads a pinned release directly from
[Blender Lab](https://www.blender.org/lab/mcp-server/). Other projects with
similar names may appear in the registry.

Choose **Search registry** or press Return to send the search text to the
[official MCP Registry](https://modelcontextprotocol.io/registry/about).
The search looks up server names and sends no conversation or server settings.
**Load more** requests another page. RoomKit shows active, latest listings with
supported connection or download options. Registry entries come from publishers.
Check the identifier and destination before trusting a provider.

- **Connect…** previews a public HTTPS endpoint using Streamable HTTP or SSE.
  **Add server** checks the address and opens the editor. Confirm the authentication
  method and configure access there. For example, the Notion pick suggests OAuth
  and the GitHub pick suggests a bearer token. No sign-in starts automatically.
- **Install…** previews a local bundle's source. **Download & review** checks the
  file against the expected SHA-256 and opens the [bundle preview](#installing-an-mcp-bundle).
  A matching checksum confirms the file matches the listing. Only install code
  you trust. Registry downloads require a GitHub or GitLab release with a
  checksum and a stdio `.mcpb`. RoomKit skips npm, PyPI and container packages.
- **Manage** opens a matching server already in **My servers**. RoomKit matches
  a remote by transport and URL, or a bundle by its SHA-256. Use the local file
  installer to review replacements.

Discovered servers, their skills and their instructions start off. Review the
settings and turn on **Enable server** when ready.

#### Installing an MCP bundle

1. In **Settings → Tools & Skills → MCP servers → My servers**, choose **Install bundle…**
   and select a local `.mcpb` file. Review the declared publisher, version,
   runtime requirements and launch command. Cancel to leave Settings unchanged.
2. Click **Install bundle** to copy the files into the app's data folder.
   Installation runs no package code. Fill in any required fields. Values
   marked sensitive are masked and use the existing MCP secret store.
3. Switch on **Enable server** only for code you trust. Close Settings to save.
   Enabled servers can start when a conversation opens or when voice standby
   prepares the next session. They run with your account's permissions.
   RoomKit does not sandbox them or verify publisher signatures.
4. Use **Manage** to change the settings or disable the server. To update,
   select the new file and review **Replace bundle**. Replacing a bundle
   removes the previous installation and settings, including saved credentials.
   The new copy starts disabled. The remove button deletes the managed copy
   and keeps the original download.

RoomKit accepts local [MCPB manifests](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)
through version 0.4 for stdio servers using Node.js, Python, a bundled native
executable, or `uv run`. Install the declared runtime on your system. The
preview checks the platform and looks for the executable. Version requirements
are shown as declared. Bundles with links, unsafe paths, unknown variables or
sensitive settings in command arguments are rejected. Limits are 256 MB
compressed, 512 MB extracted and 30,000 entries.

For example, the [Blender Lab bundle](https://www.blender.org/lab/mcp-server/)
uses `uv run blender-mcp` in its own directory. The first launch may download
Python and dependencies. Install the matching Blender add-on separately to
work with an open scene.

### Activity and Automations in the conversation sidebar

Click **×** or press **Esc** to go back one step. For example, closing
**Edit rule** returns you to the selected event if you opened it from
**Activity**, or to the list if you opened it from **Automations**.
Closing a task or automation form discards unsaved changes. Closing the
sidebar returns you to the conversation.

Open **Automations → New automation**. Choose **When** something happens and
**Then** what the app should do. **Save automation** applies immediately.
**Edit** lets you change **When** and **Then** together. The original rule
stays active until you save. **Remove** asks for confirmation and stops
future observations. You can set one rule for downloads, one for a second
folder, one for the local network, and multiple reminders. If a trigger is
marked **already in use**, edit the rule that uses it.

For example, select **A download finishes**, choose the folder, select
**PDFs only** and keep the default **Keep in Activity**. New PDFs appear
in **Activity → Events** without a system notification. Choose an event to
prepare a question, edit the rule or dismiss just that event. A draft is
placed in the linked conversation, or your current chat for an unlinked
event. You can change it before sending. The app preserves existing drafts.

The top-left sidebar button and **Activity** show the number of unseen events
plus tasks with unread updates. A download and the task it starts can count
as two new items. Opening the sidebar keeps that count. When only tasks have
unread updates, **Activity** opens directly on a task with an update. Above
99, the sidebar button shows **99+**. Hover for the full count.

- **Events** shows up to 100 recent events. Opening this tab marks temporary
  events as seen. File names, reminder labels and device notices clear when
  you quit. Watch alerts stay with their saved checks. The selected entry
  expands in place. Opening an alert marks it read. Use **Mark unread** to
  keep it for later. The tab counts all events. The line below the tabs shows
  how many are unread and offers **Mark all read** when needed. **Dismiss**
  removes one entry. When several remain, **Dismiss all events** clears the
  list. Saved notes, files and automation history stay intact.
- **Agent tasks** shows written tasks started by voice, manual tasks, automations
  and coding agent work.
  Its badge counts tasks with unread updates. Selecting a task marks it read.
  A result or approval request can mark it unread again. Activity keeps the
  last 50 tasks to finish until you quit, including failed and cancelled
  tasks. **Dismiss** removes one result and **Dismiss all finished** clears
  them all. Active tasks, approval requests and saved conversations stay intact.

### Catch up on watch alerts

In full screen the bell counts unread updates. When a numeric follow-up
matches or a daily search finds new results, the watch card shows a preview.
Use the arrows inside the card to browse alerts. Select the card to open the
exact result in **Activity → Events**. Select a listing link to open its page.
In the compact window, read the result and open its follow-up without changing
window mode. In full screen, the bell and **View details** open Activity over
the home screen. **×** or **Esc** takes you back one step. Closing Activity
returns to the home screen. **Show on home** brings another result to the
carousel, even if you have already read it. **Draft question** opens chat
so you can review the message before sending it.

Ask “What's new since yesterday?” or “Which alerts are unread?” in a personal
conversation. The **Watch notifications** tool reads saved matches in pages
of five. Dates start at local midnight. Asking leaves the read status alone.
The tool respects the **Follow-ups** and **Scheduled skills** switches and
the enabled search skills. It excludes file, device and reminder events.
Turn it off in **Settings → Tools & Skills → Built-in tools** to disable this request.

New alerts save their read status alongside the matching checks. Restarting
restores them silently. Older checks remain in **Automations**. Removing the
rule deletes its saved alerts. Entries already on screen remain available
until dismissed or until you quit.

### Choose how to receive alerts

Choose **Alerts** when approving a follow-up, search or briefing. You can
change the channels later under **Automations → Details → Alerts**. Save
applies to future results. Changing the schedule or criteria asks you to
choose again. Keep Assistant open for scheduled checks.

- **Activity → Events** always keeps the result. Turn off all three switches
  to keep alerts in the app.
- **Desktop** is on by default. The notification leaves out prices, links
  and calendar details.
- **Voice** uses the system voice to read the title and a numeric value
  when available. It leaves calendar entries and web results on screen.
  It skips announcements during conversations, detected calls, dictation,
  drafts and quiet hours. Check **Settings → Wake Word → Quiet hours for
  automations**. Voice requires Qt TextToSpeech and a system speech engine.
- **WhatsApp** sends results and links to your personal number. A calendar
  briefing can include event titles and times. With a personal account,
  enable WhatsApp messages and **Send message** for delivery to Message
  yourself. A dedicated account takes precedence when both are linked.
  Enable **Alerts to verified owner** on that account. If it is unavailable,
  Assistant skips the alert.
  Verify the masked numbers for each automation. Changing the account,
  role or verified owner requires fresh approval.

A follow-up can alert on its first check. Searches and briefings show their
initial preview in the conversation. To try the channels right away, approve a
weather briefing, end the conversation and choose **Check now** in Automations
outside quiet hours. Check **Activity → Events** for the result and delivery
status. WhatsApp acceptance does not confirm arrival or reading. Assistant
never retries an uncertain send or resends an alert when you restart.

### Run a task without Live

Open **Activity → Agent tasks → New task**. Choose **New conversation**
or a saved conversation and describe what you want. **Run task** starts
one task immediately, without an automation. **Remember conversations**
must be on.

**New conversation** starts a separate thread with your instruction as
its first message and uses it to suggest a title. The thread is created only
when you click **Run task**. No other chat's messages go to the model.
To summarize earlier decisions, choose the conversation where you made them.

You can keep chatting, switch conversations or close the window to the tray.
The task posts one written answer to the chosen conversation when it finishes.
It never opens the microphone or starts a spoken turn.

**Settings → Conversation → Tasks** controls the model for **New task** and
written automation work. The default, **Same as Text chat**, follows changes
to your chat model. Choose a provider and model here to keep them separate.
Both forms show which model will receive your instructions. A change applies
to future runs, including existing automations. **Work in the background**
under Voice setup controls delegation during voice conversations only.

The model receives your instructions and, for an existing conversation, recent messages.
Silent activity reports stay out of that context. Each task starts with
file access off. **Read files in allowed folders for this task** lets it use
the enabled list, text and PDF readers in the folders you allow under
**Settings → Tools & Skills → Built-in tools**. File contents it reads go to the model.
It cannot change files or control your desktop.

Check **Agent tasks** for progress, results and errors. Choose a running task
and click **Stop task** to cancel it. Quitting the app stops outstanding
tasks and clears this list. Answers already saved stay in the conversations.
Deleting a conversation cancels its tasks.

### Trigger a task automatically

Use **New task** for a single run. To repeat it on each matching event,
choose **Automations → New automation** or edit the existing rule for that
source. Select **Run a task** under **Then**, choose the destination, write
your instructions and click **Save automation**. The next matching event
starts work while the app is running, even in the tray. Each run can incur
model charges. Earlier events are not replayed.

Choose **New conversation** for a separate thread per event, or a saved
conversation to keep answers together and use its recent messages as context.
The model receives a file name, a generic device arrival or return notice,
or the reminder label. You can opt in to sharing the make and model or advertised services.
Device names, addresses and identifiers stay out of the trigger. By default,
the answer is written silently. **Activity → Agent tasks** shows the triggering event,
progress and result. **Stop task** cancels that run. Removing the rule stops
future runs.

For example, choose **A download finishes** and **PDFs only**, then **Run a
task** and **New conversation**. Enter “Summarize this PDF and suggest a
folder for it” and select **Allow reading the arriving file**. That option
starts off. It lets the task send content from that file to the model using
the enabled PDF or text reader in **Settings → Tools & Skills → Built-in tools**.
The watched folder must be inside an allowed folder. Automated tasks cannot
list the folder, read other files or change files through the written task.

### Voice automations

**Automations → Run a task → New conversation → Format** applies to files,
downloads, network devices and scheduled reminders. Saved conversations
and existing rules stay in writing unless you explicitly choose audio for
a new conversation.

| Format | What happens |
| --- | --- |
| Text | The task model writes the answer. The microphone stays closed. |
| Audio · Start Live | Live uses your voice model and its usual tools. It opens the microphone, speaks first about the event and listens for your reply. |
| Audio · Announce result | The task model writes the answer first. Live opens the microphone in that conversation and receives up to 4,000 characters of the result to summarize aloud. |

Audio can start while the app is in the tray. The first turn uses the
event summary and instructions or the result. No earlier microphone audio
is replayed. For a PDF summary, choose **Audio · Announce result** and
enable reading the arriving file. **Start Live** gets the file name only.

During a personal Live conversation, either audio choice runs the task in
writing. RoomKit uses `wait_for_idle` to tell you the result is ready in
**Activity**. The notice leaves the contents in the task's own conversation.
An ended session is never reopened to deliver a late notice.

In **Settings → Wake Word**, **Quiet hours for automations** defaults to
22:00–08:00 local time. Equal times silence the whole day. During quiet
hours, a detected call, dictation or an unfinished draft, tasks stay in
writing. There is no backlog of announcements when quiet hours end.
**Automatic hangup** applies the same silence timer to event and wake-word
sessions. When disabled, end Live manually. Event activation works with
**Listen for the wake word** off.

### Event sources (Settings → Integrations → Event sources)

Choose a delivery option independently for **Finished downloads** and **Event
folder**. Both start off. Existing folder settings keep **Live only** until you
change them. These settings edit the same rules as **Automations** and apply when you close the dialog.

| Delivery | When a file arrives |
| --- | --- |
| Live only | During a personal Live session the assistant can respond after the current speech finishes. Joined calls and typed sessions are excluded. |
| Keep in Activity | Review the event in the app, with no desktop notification or saved note. |
| Notify me | A desktop notification shows the file name. The conversation stays unchanged. |
| Save silently | A notice appears in the selected saved conversation. |
| Save and notify | The app adds the notice and shows a desktop notification. |
| Run a task | Run your instructions once per event. Choose text or audio for a new conversation. |

All options except **Live only** work while the app runs, even with its window
closed to the tray. Of these, only **Run a task** calls a model. Background
folder notices use file names only. The system may show notifications on the
lock screen.

If desktop notifications are unavailable, as can happen when running from
`uv` on macOS, **Notify me** and **Save and notify** show a silent RoomKit
banner for five seconds. It leaves keyboard focus where it is. Click the
banner to open **Activity**, or click the × to close just the banner.
The banner is outside the system notification center and its Focus settings.
Choose **Keep in Activity** to avoid banners.

Saving and running tasks require **Remember conversations** in Privacy & memory.
If you delete a rule's target conversation, choose another one to resume.
Silent reports stay out of the assistant's context.

- **Finished downloads** waits for a file to stop changing and skips browser
  placeholders. Choose **PDFs only** to match the `.pdf` extension regardless
  of case. Live can receive the full path for use with permitted file tools.
  Watching a folder grants no file tool permissions and moves no files.
- **Event folder** watches files added or rewritten directly in the chosen
  folder. In Live, a small text file can supply the text of a notification.
  A name starting with `urgent-` sets high priority. A name starting with
  `fyi-` stays silent in Live.

Watching starts with a snapshot. Files already present produce no notice.
Each folder is checked once a second. Hidden files, links and subfolders
are skipped. A folder holding more than 16,384 entries exceeds the limit.

#### New network devices

Turn on **New devices** on a trusted local network. RoomKit first checks
which devices are already present. These devices do not trigger an arrival.
It keeps no device inventory across restarts. The system may ask for local network access.
Turn the setting off before joining a network you do not want to monitor.

If the first network check cannot open or send a discovery request, RoomKit
retries after 5, 10, 20, 40 and then every 60 seconds. If the network is
unreachable, RoomKit waits for the first retry before showing a single warning.
The first successful check establishes which devices are already present.
It does not trigger tasks for devices that arrived during the outage.
Turning off the rule cancels the wait. The local log records the system error
number when available. For unreachable networks on macOS, RoomKit also asks
Apple's Network framework about the mDNS route from the running process.
`localNetworkDenied` means macOS blocked access. Check **System Settings →
Privacy & Security → Local Network** for the app or terminal that launched it.
`satisfied` means a route exists. The log confirms discovery has actually
started with `Device discovery ready` or `Device discovery resumed`.

For comparison, `python -m roomkit_assistant.macos_network` checks the route
from a terminal without sending discovery queries. macOS can assign different
permissions to the terminal and the app. For a source checkout, run the check
and launch RoomKit from the **same tab**. [iTerm2 can keep old sessions running across
updates](https://iterm2.com/documentation-restoration.html). If one tab reports
`satisfied` while RoomKit in another reports `localNetworkDenied`, quit RoomKit
and launch it from a fresh tab. Leave other terminal sessions running and
check for `Device discovery ready` in the app log.

To include devices that come back, choose **Automations → Edit** on the
device rule and turn on **Include returning devices**. The same action runs
for each new arrival and each detected return on the network. Departures
never trigger an action. **Activity** distinguishes **Device returned** from
**New device**.

In **Settings → Integrations → Event sources → Local network**, use
**Check for departures after** to choose how long a device can stay silent
before checks start. **Fast** waits 10 seconds, **Balanced** waits 1 minute
(the default), and **Conservative** waits 5 minutes. Shorter delays increase
local network traffic. Saving a new delay restarts the network listener and
establishes a fresh baseline.

After the delay, RoomKit must miss the device on three consecutive checks
before it considers the device gone. Checks are at least 10 seconds apart.
If a device explicitly announces its departure, one missed check is enough.
A quick restart can still go unnoticed.

To test a return, select **Fast** and enable **Include returning devices**
with the device online. Give RoomKit a minute to establish its baseline.
Then leave the device off for about a minute before reconnecting it.
Keep RoomKit running and leave the rule unchanged throughout the test.

For **Run a task**, **Share device make and model with AI** sends the
manufacturer and model, if advertised, to your selected model. The device
supplies these details and they may be inaccurate. **Share advertised
services with AI** lets the model see up to eight service labels or DNS-SD
types for that device. To help identify a device, enable both options.
A service like **Thread border router** describes a smart home function.
For example, a smart display can offer it alongside Google Cast. When a
Thread device reports no model, the source checks once more after ten
seconds for services that started later. The task still runs if the product
remains unidentified. These options and **Include returning devices** are independent
and start off. The task does not get the inventory of other devices or the
ability to query the network.

Check **Activity → Events** or **Triggered by** in **Agent tasks** to see
which details were available to the task. If the device announces none of
the selected details, the task still runs with the generic alert. Activity
explains when a sharing option is off. Device names, addresses, identifiers
and port numbers are excluded from the trigger. New conversation titles
show only **New device** or **Device returned**.

A desktop notification leaves out the device name. A silent note in your
chosen conversation can show the device's name or model. The app does not
save network addresses or device identifiers in these notes.

#### Scheduled reminders

Select **Add reminder**, give the reminder a label and choose a schedule.
Each reminder has its own delivery choice. The preview shows the next
occurrence in your computer's local time.

- **Once** uses a local date and time, stored as an absolute instant.
- **At intervals** counts elapsed minutes from a saved starting point, so a
  restart keeps the same cadence.
- **Cron** uses five numeric fields and an IANA time zone. For example,
  `0 8 * * 1-5` and `America/Toronto` give 8 a.m. on weekdays in Toronto.
  A missing minute at a spring clock change is skipped. A repeated minute
  at a fall clock change fires once, at its earlier occurrence.

After sleep an armed reminder may arrive late. The app skips missed repeats
and past reminders when reopened. A past one-time reminder stays visible in
Settings so you can change its date or remove it. Labels can appear on the
lock screen if you choose notifications.

Network arrivals and reminders offer **Keep in Activity**, **Notify me**, **Save silently**,
**Save and notify** and **Run a task**. Only an audio format can open Live. These
event sources are included in `roomkit-tools`.

### Images the assistant draws (Settings → Conversation → Images)

Off by default. Picked a provider (OpenAI, Google Gemini, xAI Grok or Meta Muse) and
its model from roomkit's catalog, the assistant gets a `generate_image` tool in every
mode, spoken or typed. Asked for a picture, it draws one and the image shows in the
chat as its entry, kept in the conversation's history; it then says in a few words
what it drew. The assistant sees what it drew: the tool gives it the image's id,
size and dominant colours (so "set my lights to its colours" needs no guess) and a
copy at most 768 px long; roomkit keeps the latest two in view on the next turns.
`edit` changes an image of the conversation, the latest (one the user shared or one
it drew) or a drawing by its id. It uses the provider's key from Providers & keys; a provider
not installed or without its key leaves the tool out, and the chat says why. Each
image is billed by the provider and one that fails is never drawn again on its own
(roomkit's rule); an image billed before a failure is still shown. The session's cost
counts an image when roomkit's catalog prices the model (OpenAI, Gemini). Under the
model, the tab offers the settings that model takes, from roomkit's catalog: GPT Image's
size and quality, Nano Banana's shape, resolution and thinking, Grok Imagine's resolution
(and quality on Imagine 2.0), Muse's size and thinking. Each starts at Model default; a
size the assistant names wins over the size, shape and resolution. Any image in
the chat, drawn or shared, opens larger on a click, with a Save… button; a right-click
offers Save image…. The file is the image as the chat keeps it (PNG or JPEG).

### Skills & attitudes

- **Skills**: instruction packages discovered from git repos or local folders;
  Settings → Tools & Skills → Skills shows installed skills, with **Browse skills.sh**
  at the top and **Manage sources** for folders/repositories. The online catalogue
  searches skills.sh through its public search endpoint. GitHub-backed
  results install as explicit Git sources; well-known results install over https into
  local skill folders after validating the public discovery index, then skills are enabled
  per-skill and registered into roomkit's `SkillRegistry`, in both modes.
  (`skill_manager.py`, `skill_git.py`, `skill_well_known.py`, `skills_sh_client.py`)
- **Attitudes**: persona presets (plus user-defined ones) appended to the system prompt;
  switchable mid-session by the user *or by the model itself* via the `set_attitude`
  tool. (`engine_tools.py`)

#### Try a price alert with a local skill

Assistant uses `WatchTool` from `roomkit-tools` 0.8.0. For the desktop app,
download `roomkit-assistant-skills.zip` from the
[release matching your version](https://github.com/roomkit-live/roomkit-assistant/releases)
and extract it to a permanent folder. A source checkout already has the skills.

1. In **Settings → Tools & Skills → Skills**, select **+ Add skill source**.
   Choose **Local folder**, open the extracted `skills` folder or the
   [source folder](../skills/) and select **Add source**. The new skills appear first.
   Turn on [price-watch](../skills/price-watch/SKILL.md) and choose **Done**.
   Enable **Follow-ups**, **Assistant cards** and **Read web pages** under Tools.
   Check the model in **Conversation → Tasks**.
2. Start a new personal conversation in Assistant mode (**F11**). Share a public
   product link and ask “Check this model every hour for seven days and alert me
   once if it costs less than 200 CAD.” You can also ask for a price first,
   then say “Let me know if it changes.” The earlier offer and source carry
   over. The verified price becomes the reference for a rise or drop.
   Use a direct HTTPS page without credentials or a fragment. The app strips
   recognized tracking parameters such as `utm_source` before review and rejects
   other query parameters that could select a different offer. The page must
   show the price without signing in or running scripts. Scheduled checks refuse redirects, errors and truncated pages.
3. Select **Review** on the card. In compact mode the review dialog opens
   automatically. Verify the product, currency, threshold, URL,
   frequency, duration and model. **Cancel** leaves the proposal unscheduled.
   **Start follow-up** saves it locally and runs an immediate check.
   The open conversation receives the review decision. In voice mode the
   assistant waits for a break to acknowledge it. Approval confirms the
   schedule only. A check can still return **No verified reading**.
4. Hang up. Open **Automations** from the conversations drawer to review
   the condition, last result and next check under **Follow-ups**. Select
   **Details** for the source, dates, recent checks and removal action.
   **Check now** runs one extra check. Pause or resume a follow-up here.
   Resuming runs a check immediately. Turning off `web_fetch` pauses Web rules.
5. To test the alert immediately, choose a limit above the current price.
   The first verified match stops the checks. The optional desktop alert
   keeps the product and price private. Open the bell in Assistant mode
   and choose **Activity → Events** to see the result. **View follow-up** opens
   its history. **Draft question** prepares a message for you to review.
   The alert does not start a conversation. It stays in Activity until
   dismissed or removed with the follow-up.

In another personal conversation, ask “What are you monitoring?”, “When
was that price last verified?” or “Check it now.” The `manage_watches` tool
reads saved rules independently of the previous card or conversation.
The model can propose a change to the schedule, threshold or label. Review
and approve each change locally. The source and measurement stay fixed.
An active watch may have no verified price. A failed attempt leaves the
condition unchanged.

For current weather, try “Let me know if the temperature in Ottawa falls
below zero Celsius. Check every hour for two days.” The app uses the weather
provider selected in Tools. Switching providers or disabling Weather pauses
affected checks. Current temperature, wind speed, precipitation and humidity
come directly from that provider without a Tasks model call.

The skill provides shopping instructions. Web checks use the same monitoring
tool and a public HTTPS page. Each check
sends the measure, unit and public page text to the configured Tasks model.
Model charges may apply. The model receives no conversation history, tools,
photos or threshold from the scheduler. The app requires the returned unit
and a quoted number from the page before comparing it locally. The model can
still misidentify a product or offer. Check the listing before buying.

The app uses the scheduler and WatchTool from `roomkit-tools`. Checks
run while the app is open. On restart an overdue rule still within its
duration runs once and resumes its original interval. Pausing does not
extend the deadline. The first storage backend keeps the approved rule,
last 32 attempts, status and next check in `follow-ups.sqlite3` in the
app data folder. It does not archive page content. Disabling the skill
changes future conversations. Use **Automations** to stop existing rules.

#### Try a stock alert

1. Under **Settings → Tools & Skills → Built-in tools**, enable **Follow-ups**
   and **Assistant cards**.
   Under **Stock follow-ups**, select **Twelve Data** and enter your personal
   API key in the password field. Keep the key out of conversations.
   For a quick test with Apple, you can use Twelve Data's
   [trial key](https://support.twelvedata.com/en/articles/5335783-trial)
   (`demo`). For ongoing use, check [plan limits and display access](https://twelvedata.com/pricing)
   and [exchange coverage](https://twelvedata.com/exchanges) for your listing.
2. For guided setup, enable [stock-watch](../skills/stock-watch/SKILL.md)
   from the local skills folder described above. In a new personal conversation,
   try “Check Apple on Nasdaq every 15 minutes for seven days and alert me
   if the share price is below 200 USD.” Review the listing (`AAPL:NASDAQ`),
   currency, threshold and schedule before selecting **Start follow-up**.
3. Keep the app open. Checks send the ticker and exchange to Twelve Data
   and use API credits even outside trading hours. At the default 15-minute
   interval, one watch runs 96 scheduled checks per full day. Only a regular
   session quote up to 20 minutes old can trigger the alert. **No recent
   session quote** can appear when the market is closed. End-of-day feeds
   alone cannot trigger this watch. Brief moves between checks can be missed.
4. The first match sends one notification and stops the checks. Open
   **Automations → Follow-ups** or ask “Did my Apple alert trigger? When
   was it checked and at what price?” The saved result remains available
   after restart. It describes the earlier check, even if the price has changed.

#### Try a daily job or rental digest

1. Open Assistant. From a source checkout, run
   `uv run --locked --extra all python -m roomkit_assistant`.
2. In **Settings → Tools & Skills → Skills**, add the local [skills folder](../skills/)
   if needed. Enable [job-watch](../skills/job-watch/SKILL.md),
   [rental-watch](../skills/rental-watch/SKILL.md) or both. Under **Tools**, enable
   **Scheduled skills**, **Assistant cards**, **Search the web** and **Read web pages**.
   Choose a working model under **Conversation → Tasks**.
3. In a personal conversation, try one of these requests.
   - “Every morning at 8 my time, show me new remote data engineering jobs
     open to applicants in my country. Ask where I live. Python is required.”
   - “Help me find a home to rent. Ask for my area, monthly budget including
     fees, utilities, minimum size and other requirements. Send new matches at 9.”
4. For jobs, the assistant can ask about seniority, language or location when
   these details change the search. Name the career sites you prefer or let the
   assistant suggest up to three. Review the sites, public query, filters and
   delivery time zone in the dialog or full-screen card. The delivery time zone
   can differ from the search area.
   Choose **Start search** to authorize the initial lookup and daily checks.
5. Approval starts one search immediately. The assistant reports the outcome
   in the conversation that requested it, including links in text chat. If you
   leave the conversation, find the results in **Automations → Scheduled skills
   → Details**. The first check sends no separate desktop notification.
6. Keep Assistant open for daily checks. Only new matches trigger a notification.
   See **Activity → Events → View results** for links. Empty or failed daily checks
   stay in history. **Check now** runs one extra check. Ask the assistant to check
   now to get the outcome in that conversation. Changing the filters resets the
   inventory. Pause and resume in Automations or ask the assistant.
   Disabling a skill pauses its searches. Disabling scheduled skills or either
   web tool pauses all scheduled searches. Resume explicitly after re-enabling.

Job results include the role, employer, location, link and pay when quoted.
The posting must mention the agreed location and essential keywords. The model
checks qualifications in the language of the posting. Aliases and translations
can be missed. The app never applies or contacts employers.
Rentals use the requested currency and size unit. The app checks quoted amounts
and the monthly total locally and never contacts landlords.

Open **Details → Sources** for the addresses checked and their outcomes,
including pages that could not be read. You can also ask which sources the
assistant checked. Older checks have no source log. Existing searches keep
their approved scope until you review new criteria.

The search service receives one query per selected site, or one general query
for searches with no sites. The Tasks model receives the
matching criteria and text from up to five public HTTPS pages per check.
Provider charges may apply. Search coverage is limited. The app cannot check
private listings, scripted pages or terms that are missing. Verify the details
on the original page before relying on a result.

The app stores approved criteria, result hashes for deduplication and the last
32 check reports with delivered links and source URLs in `skill-tasks.sqlite3`.
Job and rental searches identify a match by its final URL after removing tracking
parameters. The same listing advertised at two different URLs can appear twice. Results can be shared
with the conversation model after approval and when requested. Remove the search to delete
its inventory, history and saved alerts.

Try the [isolated scenarios](../tests/scenarios/README.md) with fictional job
and rental listings and no real schedule.

#### Try a news, deal or event watch

Enable the skill in **Settings → Tools & Skills → Skills** using the same local
folder and web tools as for daily job searches. Start a new personal conversation.
Review the query, one to three public sites, filters and local time before approving.

| Skill | Example request | What qualifies |
| --- | --- | --- |
| [news-watch](../skills/news-watch/SKILL.md) | “Every morning at eight, find recent battery recycling news from research institutes.” | A dated report with a headline and a short excerpt. The default maximum age is two days. |
| [deal-watch](../skills/deal-watch/SKILL.md) | “At nine each day, look for new Alpha X1 headphones in Italy for up to 130 EUR.” | An available offer with a quoted price in the requested currency. Check shipping and taxes with the seller. |
| [event-watch](../skills/event-watch/SKILL.md) | “Every day at noon, find upcoming jazz concerts in Osaka next month.” | A dated event in the requested place and date range, with a venue and direct link. |

The first results appear after local approval. Subsequent alerts only include
new matches. News also groups identical headlines published on the same date.
A new price at the same store URL can qualify again. To track a threshold on
one specific page use [price-watch](../skills/price-watch/SKILL.md).
A new date at the same event URL can qualify again. Time windows and freshness
use the approved schedule's time zone. Ambiguous dates can be skipped.
An event date range filters matches. Pause or remove the schedule when finished.

#### Schedule a custom skill

1. In **Settings → Tools & Skills → Skills**, add the local folder containing
   your skill and enable it. Choose a model in **Conversation → Tasks**.
   For a skill that calls tools, choose a model with tool calling enabled.
2. In your [agent profile](agent-profiles.md#scheduled-skills), select the skill,
   **Scheduled skills**, **Assistant cards** and any required tools. Choose
   **Allow** or **Ask** for each permitted operation under **Autonomy**.
3. Start a new personal conversation with the agent. For the
   [Obsidian example](../examples/obsidian-mcp/README.md), ask “Every morning
   at 8 Toronto time, run rapport-production and summarize my open tasks.
   Show the report in RoomKit. Leave my notes unchanged.”
4. Review the time, task and access. Approval starts the first run immediately.
   Keep RoomKit open for subsequent daily runs. Open **Automations → Scheduled
   skills → Details** to see the most recent 32 checks. The Tasks model receives
   the skill instructions and tool results. The originating agent can read
   saved reports while the corresponding access is still valid.

When authoring a skill, list exact dependencies in `requires`. RoomKit adds
them to the proposal and hides the skill from scheduling when a dependency
is unavailable. For a scheduled run, `allowed_tools` limits the optional
operations the agent may request. Neither field grants a permission.
RoomKit checks the agent's current settings again at execution and pauses
the schedule if reviewed access is lost.

#### Try a morning briefing

Enable [morning-briefing](../skills/morning-briefing/SKILL.md), **Scheduled skills**
and **Assistant cards**. Choose only the sections you need. For example, ask
“Every morning at 7:15 my time, show my agenda, the weather in Lisbon and
the latest public transit news from the city's transport authority.”

- Calendar requires a connected calendar provider and **Daily agenda**.
  Up to five event titles and times appear in the briefing. Calendar entries
  stay out of public queries and the Tasks model.
- Weather uses the selected weather provider and the requested city.
- News uses the same web tools and Tasks model as the other daily searches.
  A briefing without news works with both web tools off.

Review the selected sections and choose **Start briefing**. The first briefing
is available immediately in the requesting conversation and **Automations →
Scheduled skills → Details**. Subsequent successful briefings appear in
**Activity → Events** even on days without new headlines. A brief can include
partial results if a source fails. Check **Sources** to see what was available.
The app must be open to run a check. Briefings are saved locally and can appear
on the full-screen home and be shared with the conversation model. Disabling
an approved source pauses the task. Resume it explicitly after restoring access.

### Local model management

Settings → Models & components → Local models manages local models: STT (Whisper, Parakeet, Zipformer,
Kroko FR and EN, Nemotron 3.5 streaming in 35 languages), VAD (TEN, Silero), speaker
embeddings (TitaNet, WeSpeaker, CAM++), GTCRN and DPDFNet denoisers, Smart Turn v3.2 and the wake word
model. Vui's weights (model, codec, four voices; and the speaker encoder it clones a clip
with) and Pocket TTS's (the model and voice of the saved language) download here too,
into the Hugging Face cache those libraries read, so a session no longer fetches
gigabytes as it starts. Downloads resolve
GitHub LFS pointers, give up on a stalled connection, and run once per model even if
Settings is reopened mid-download; GPU inference (CUDA/CoreML) is selectable.
The catalogue groups models by use and filters by name, category and download status.
Download progress belongs to the application and reappears when Settings is reopened;
failed downloads expose an error and Retry. Downloading files does not change the chosen
provider or model. Links from Conversation, Dictation, Audio & voice and Wake Word open the library
while keeping pending edits. Global search can reveal an individual model or component.
(`model_catalog.py`, `model_download.py`, `model_library.py`, `model_jobs.py`, `models_page.py`)

The LLMs tab downloads GGUF models for llama.cpp from Hugging Face (`gguf_models.py`,
`llm_library_page.py`): seven recommended models checked for conversation and tool calls
(Liquid AI LFM2.5 1.2B to Qwen3 30B-A3B), a search of the models llama.cpp runs (most
downloaded first, by default no larger than this computer runs, through the API's
`apps=llama.cpp` and `num_parameters` filters; a result shows its parameters, downloads,
whether its chat template takes tools and whether it is gated, then its sizes on demand),
and every GGUF model already in the cache. Each size carries a badge — Runs well here,
Tight on memory, Too big for this computer — estimated from its file, the KV cache of the
configured context and a margin, against the memory a model may take (the GPU's share of
unified memory on Apple silicon, three quarters of the RAM elsewhere). It warns; the
download stays possible. Downloads land in the Hugging Face cache llama-server reads
(`~/.cache/huggingface/hub`, or `HF_HUB_CACHE`/`HF_HOME`), each part held to its size and
SHA-256, resumable after a cancel or a cut; they continue when Settings closes. An access
token (Providers & keys → Hugging Face, optional) serves gated models; only downloads use
it, never llama-server.

The Components tab lists the dependencies separately, with name and installation filters.
It preserves automatic installation, command copying in a source checkout, bundled-build
restrictions, conflict confirmation and cancellation. Installation output is expandable;
the last outcome and any required restart remain visible after reopening Settings.
In a uv tool install a component goes through the tool's receipt (`uv tool install`
with the environment's own Python), so `uv tool upgrade` keeps it.

### Diagnostics

Settings → Privacy & memory controls session recording and its output folder. Recordings
are plain, unencrypted WAV files. Settings → Diagnostics groups three tabs:

- **Recorded audio** searches both output folders by name and source, showing up to
  100 matching WAV files, newest first. It plays files with QtMultimedia (the `mcp-apps`
  extra), opens either folder and confirms deletion of the displayed selection only.
  Changed files are preserved and failures are reported. Playback stops when leaving
  the browser. Pending output-folder edits are used without saving Settings first.
- **Pipeline capture** enables debug taps and selects all or individual processing
  stages. Clearing the last selected stage turns capture off; re-enabling requires
  selecting a stage. Capture writes unencrypted WAV files from the next session.
- **Telemetry** selects disabled, local logs or OpenTelemetry export. OTLP settings
  retain their values when disabled, show the gRPC/HTTP default endpoint and offer
  installation guidance when the component is missing. Changes apply to the next session.

About shows the installed application version and runtime, copies those details for
support, links to the project website and keeps the complete MIT license in a disclosure. It also
lists the license of every local model and the notices of the third-party software.
Its Updates section turns the daily update check off (on by default, never in a source
checkout), says when a newer release is out with Update, Release notes and Check now, and
offers Restart now once updated. A newer release also shows one line on the home screen,
never during a session, with Update and Dismiss. Update runs `uv tool upgrade`, `pipx
upgrade` or pip in the app's own environment and refuses while a session is open; a
source checkout and Homebrew get the command to copy, the built app the release page, and
on Windows the command is copied to run once the app has quit (its files stay locked
while it runs).

### UI

**Assistant mode** opens from the expand button on the compact header or the Live
bar, or with **F11**. The full-screen clock uses local time and the system locale
for the date. Click the sun or moon to switch landscapes. Opening the view leaves
the microphone and wake word settings unchanged.

The center button controls Live. Hover over the microphone to check its status.
A white dot indicates standby, green indicates the wake listener or a live
microphone, and orange indicates muted input. The wake phrase appears in the
tooltip while the listener is active. In a session the microphone button controls
input to the assistant. For call controls, open **Chat**. During desktop context
sharing, the **Stop sharing** shortcut replaces **Session**.

During Live, the clock moves to the top as your words appear. An animated
indicator shows when RoomKit is thinking or using a tool. The spoken reply
appears word by word at the same pace as **Chat**. Timing depends on the voice
provider. Interrupting a reply clears its captions so you can see your next
question. Captions clear after five seconds of inactivity following a
reply. Open **Chat** to read the full exchange. Text-only sessions stay in Chat.

When work starts the clock shrinks to make room for task cards. Drag a card,
scroll on the trackpad, click a neighboring card or use the left and right arrows.
Cards show task instructions, reported progress and short previews of results.
Live captions fit above the cards. On a shared display, tap the clock to hide
captions, shortcuts and card previews. You can still see a count of active tasks
or pending approvals. Tap again to restore the view.

- Select the main card to open that task in **Activity**. **Stop** cancels an
  individual written task. Project tasks show **Review** when the agent needs a
  decision. Inspect the action in the side panel and choose **Allow once** or **Deny**.
- **Live only** cards open the current chat. These tasks end with Live and
  their cards leave the screen when you hang up.
- Finished cards disappear after 30 seconds. **Hide** removes one immediately.
  Both keep the task in **Activity** if it was listed there. The large clock
  returns once the last card and any Live captions have cleared.

Ask “Show the music card” or use a media command in the conversation. The
assistant can use `show_card` to display details from any music service, including
an MCP tool. Starting a particular track still requires a player integration.
One card follows the track through changes and stays after Live ends. Select
the card to reach previous, play/pause and next. **×** hides it without changing
playback. Ask for the card again to restore it.

When one MCP server provides both `play` with a `device_id` and a
`get_devices` lookup without required arguments, the assistant can refresh
the device list on a retry. If the target is unclear, specify which
device to use. A successful `play` on that server brings up the music card
automatically. Playback status comes from the player. Asking to see the
card again brings it to the center without issuing another playback command.

On macOS the visible card checks running Spotify and Music players. macOS may
ask for Automation access. When a player supplies a track, the buttons target
that player directly. Otherwise they send system media keys to the active
player. Other services need a fresh update from the assistant for external
track changes. Progress appears when both position and duration are known.
Artwork comes from Music or supported HTTPS cover hosts. A record illustration
takes its place when unavailable.

In **Settings → Tools & Skills → Built-in tools**, **Conversation → Assistant cards**
controls card creation. **Desktop → Media keys** controls the playback buttons
and local player checks.

Ask “Set a five-minute timer for tea.” Each timer managed by RoomKit has its
own card with the label, original duration and remaining time. Swipe to a
timer to use **Pause**, **Resume** or **Cancel**. The same actions work by
voice. If several timers exist, name the one you want. Pausing cancels the
desktop alarm and saves the seconds remaining. Resuming sets a new alarm
for that duration. The card keeps the same ID throughout.

Timers work after Live ends and while the clock hides the cards. Keep the
app open. The desktop sends the alert at zero. Choose **Dismiss** to remove
the finished card or wait 30 seconds. External Clock app timers stay in
Clock. The timer switches under **Tools & Skills → Built-in tools → Desktop** also
govern the card controls. Pausing requires the ability to cancel and restart.

After you approve an outgoing call, a single card follows it through dialing,
pickup and the final result. The card shows the approved contact name and
service. Elapsed time starts at pickup. You can swipe to another card while
the call continues. **Cancel** during dialing and **Hang up** during a call
control the outbound line only. Both require **Phone → Hang up**.

The card shows a short preview of the recipient's reply when available.
Select **View report** to read the full reply or a warning about an
unconfirmed hang-up. Close the card with **×** or leave it for two minutes.
Opening the report pauses this countdown. Leaving the conversation clears
the card.

The conversation opens as a side panel with the same draft, attachments, session
and permissions. Click outside the panel to return home. **Esc** steps back and
exits full screen from home. **F11** exits directly.

### Direct weather forecasts

Open **Settings → Tools & Skills → Built-in tools → Weather**. Select Open-Meteo
(the default, no key) or OpenWeatherMap (API key required). The assistant
uses `get_weather` independently of web search in personal Live and Chat
sessions. It is unavailable in joined calls and background tasks.

The selected service receives the requested city or the optional default
city. The tool does not read your device location. The app keeps the key
in the same secret store as your other integrations. Missing credentials
leave OpenWeatherMap unavailable until you configure a key.

A successful lookup supplies the card directly. Ask “What about tomorrow?”
to reuse the city. For a future day, the model receives the forecast for
that date in the city's local time. The card retains the full outlook.
The source, local time or forecast date, temperatures
in Celsius and available hourly and daily forecasts appear on the card.
The tool caches each city and language for ten minutes within a session.
Turning off **Assistant cards** still allows a spoken or written forecast.

### World clock and date information

Ask for the current time in
up to four cities at once. Each row shows the city's local date and UTC
offset. A day change is relative to the first city, or to this computer
when looking up one city. Live clocks keep running while the card is visible.

Ask for a specific time and date to keep a conversion fixed. For example,
14:00 in Montreal on March 10, 2026 is 19:00 in Paris. The conversion uses
the source city's date and checks clock changes on that date. For an
unknown place, specify the region or time zone. No web search or API key
is required.

Under **Tools & Skills → Built-in tools → Information**, the **Date** switch controls
the weekday, ISO week and quarter. **World clock** controls current time
and **Convert time** controls conversions. When both Date and World clock
are enabled, private text and Voice Channel turns include the current
local date, minute, zone identifier and UTC offset in the model context.
Private realtime voice sessions receive the same information at connection.
For an updated reading during a long conversation, the model can use
`get_current_time`.
Turn off **Assistant cards** to receive answers without a card.

### Calendar and reminders

In **Tools & Skills → Built-in tools → Calendar and reminders**, choose a source for
each tool you want to use. Both start disconnected.

- **Apple Calendar** reads events overlapping one local day from the
  calendar accounts configured on this Mac.
- **Apple Reminders** reads incomplete reminders. Ask for a day to limit
  results to items due that day. An unfiltered list includes undated items.
- **Local automations** shows the next occurrence of each active scheduled
  reminder in the requested range. No automation is triggered by a lookup.

Apple requests access separately on first use. These tools only read.
Results sent to the conversation model include titles, dates, times and
event locations. The model's reply may also contain these details.
Each card shows up to 18 items. Ask for another date to update that card.
Turn off **Assistant cards** to receive the answer without a card.
Disconnecting one source leaves the other unchanged.

### Travel estimates

Under **Tools & Skills → Built-in tools → Maps**, enable **Travel estimates** and choose
a route provider.

- **OSRM (Photon)** works without a key for occasional queries. Photon
  receives the place names and the OSRM service receives their coordinates.
- **GraphHopper** handles both steps when you select it and supply its API
  key. The key is saved with your other integration secrets.

Try “How long is the walk from Central Station to the Old Port in Montreal?”
and then “What about cycling?” Check the resolved places on the card.
Use a city and country to disambiguate. Travel times are estimates for
driving, walking or cycling, without live traffic or public transit. The
app does not read your device location. Turning off **Assistant cards**
keeps the tool available for voice and Chat. Joined calls and background
tasks have no access to the tool.

### Smart home

In **Tools & Skills → Built-in tools → Smart home**, select a saved Hubitat server
under **Connection**. The menu lists HTTP servers with the word **Hubitat**
in their name. Opening settings does not contact them. Keep the server off
in the main MCP list to expose only the permissions selected here. General
MCP access independently offers the server's other tools and commands.

**Device status** allows readings by room, device or category. Try “Which
lights are on?” If the hub has no room assignments, use a device name.
A stale value is the last reading from an inactive device. A partial result
contains up to 18 matches. Narrow the filters to see more.

**Control lights and switches** is off by default. Turn it on for the
selected connection to allow voice, chat and card controls. Changing the
server or its address requires a new opt-in. The control permission includes
the readings needed to identify the target and check the result, even if
standalone status queries are off. For example, ask “Set Desk lamp to 50%”
or “Turn off all lights in the Office”. Individual devices need an exact
name. Only an explicit group request can operate all lights in one room.

Tap a device on the full-screen card to see its controls. Switches have
On and Off. Dimmable lights have a brightness slider from 0 to 100%.
Choose **Color** for eight swatches or **White** to adjust warm to cool
light from 2,000 to 6,500 K. Each control appears only on compatible
devices. Dragging previews the value and releasing sends one command.
Switching between Color and White does not operate the lamp.

Voice and chat also accept requests such as “Turn the desk lamp blue
at 40%” or “Set the reading lamp to warm white at 2700 kelvin”. Color
and white commands turn the light on. If no brightness is requested,
the assistant leaves the brightness field unset. For group changes,
every target must support the requested settings.

Hubitat can take a moment to report a change.
The assistant checks immediately and up to three more times, sending the
command only once. **Not confirmed** means the latest report is inconclusive.
Ask for a fresh reading if needed.

The model receives matching names, rooms and readings for its requests.
The card clears after 90 seconds of inactivity or when the session ends.
Choose **Not connected** to disconnect both permissions.

### Cooking with a recipe

Enable **Recipes** under **Tools & Skills → Built-in tools → Conversation**. Ask the
assistant to guide you through your own recipe or suggest one for a given
number of people. The recipe tool manages the instructions and quantities
it receives. It does not search a catalog, scale quantities or start timers.

Use the arrows or say “Next step” and “Go to step three”. Tap **Ingredients**
or ask to see the ingredients. Tap the step number or say “Resume” to return
to the same instruction. “Which step am I on?” checks your progress even
after a tap. “Show my recipe again” brings back a dismissed card.

The card keeps one recipe per conversation for 30 minutes after the last
interaction, including while dismissed. Closing the app clears it. With
**Assistant cards** off, the recipe lasts only for the current session.
The assistant can still guide you by voice or in Chat.

### Temporary assistant cards

Ask for the information you want in Live or Chat. Some tools display their
results automatically. The assistant can also use `show_card` to show a
summary or bring back a card on request. Tap **×** to dismiss a card.
A swipe changes cards even when it starts on a button. The small arrows
inside a card change pages. A tap on a side card brings it to the centre.

With **Assistant cards** enabled, a web search shows the first available
sources automatically. Further searches for the same request add sources to
that card without changing your page or reopening a dismissed card. The
assistant can replace the sources with its final recommendations. Background
tasks leave the carousel alone.

With **Lists** enabled under **Tools & Skills → Built-in tools → Conversation**, try
“Make a shopping list with milk, coffee, eggs and chocolate”, then “Add
biscuits”. Tap an item or say “Check off milk and eggs” or “Uncheck milk”.
Ask “What’s left?” to read all pages, including changes you made by hand.
“Show my list again” brings back the list even after its card expires.
If the clock hid the cards, tap it again to reveal them.

Each conversation has one list of up to 18 items. A saved conversation
keeps its list locally with its history. A private one keeps it in memory.
Deleting the conversation removes the saved list. With **Assistant cards**
off, Lists still works by voice and in Chat.

| Card | How to use it | Lifetime |
| --- | --- | --- |
| Weather | Ask about a place and a time. Page through hourly and daily forecasts when the source provides them. | 3 min |
| World clock | Compare clocks in up to four cities, convert a specific time or inspect a calendar date. | 3 min |
| Answer | Ask for a calculation, percentage or unit conversion. If the model answers aloud without a card, ask it to display the result. Short translations also work. | 2 min |
| Search | Tap a headline for the summary and again to return. | 3 min |
| Agenda and reminders | Tap an event or reminder for details. | Up to 3 min |
| Home | Tap a device for details and any authorized light or switch controls. | Up to 90 s |
| Route | See the origin, destination and estimated travel time. | Up to 3 min |
| Checklist | Check and uncheck items by touch or voice. A refresh of the same list preserves checks on matching items. | 30 min |
| Recipe | Follow instructions by voice or touch and check ingredients without losing your place. | 30 min |
| Capture | Preview the most recent camera photo or screenshot. Tap to enlarge or save. The circular arrow takes a new photo with the same camera. | 1 min |
| Generated images | Browse the last drawing result. Tap to open the viewer and save an image. | Up to 3 min |

Page changes, row taps and check marks restart the countdown. Personal cards
for schedules, reminders, devices, routes, captures and generated images clear when
the session ends. The clock hides the whole carousel. Expiration continues in
compact mode. You can reopen temporary cards in the same conversation
before they expire, except for dismissed image previews. Starting a session
in a different conversation clears the temporary cards.
Leaving full screen also clears the capture card. Camera photos stay in Chat
and the latest photo can be edited. A retake updates Chat without starting
another model turn. Screenshots reach the model that requested them and
stay out of Chat and the image editor.

Web results depend on the available search tools or connected services.
For personal schedules, reminders and smart devices,
connect the relevant integration or provide the details yourself. The cards
display the returned information. Refresh by asking again. Creating a reminder
or operating a device requires a separate, enabled tool. Recipe progress
disappears when its card expires. When the assistant checks
the list, the model receives the item names and their current check marks.

### Compact chat

Compact chat window (420 px wide, height resizable): the user's turns in a subtle bubble, the assistant's
text typeset in the column and rolling out with its voice, cut back to what had been said
(estimated from the audio played) with an "Interrupted" mark (a raised hand) when
roomkit's barge-in stops the voice (speech it lets through, with barge-in off or an "ok",
leaves the reply whole). GPT-Live takes being talked over itself and goes on in the same
turn: the reply's entry ends where the user started speaking, marked, and the words it
says next come after the user's. A tool called in the middle of a spoken sentence lets
that sentence end above its row; markdown, whose web and mail addresses open in the browser on a
click, an animated VU meter and a sliding session panel with reported usage.

**Session details** shows separate totals for **Tools** and **Skills**.
Tools are grouped by category, CLI or MCP server. Skills are grouped by
MCP server or under **Local**. Hover over a skill to see its full identifier.
Search by source, name, identifier or description to open matching groups.
The panel lists the active STT, LLM, TTS, voice, speaking decision and
thinker models. Realtime shows integrated audio, separate transcription or delegated
reasoning when used, and Deepgram's three stages. ElevenLabs agent models managed remotely
are identified as not reported. Model details come from the resolved backends, including
their defaults; searching tools hides the overview until the search is cleared.
The composer starts on one line, grows to eight visual lines, then scrolls vertically.
Enter or the arrow sends; Shift+Enter adds a line, and pasted text keeps its line breaks.
It uses the LLM chosen in
**Settings → Conversation → Text chat**: by default the Voice Channel's (Think · LLM),
including when Live is set to Realtime, or a model of its own from the same providers,
with the same instructions, tools and memory, and the same rows as Think · LLM (its
reasoning left at Model default, it reasons as its model does); a local one has its own tool-use and thinking switches, and llama.cpp
keeps a server for typed messages beside the voice's when their GGUF or context differ.
Until that provider has its required key/model and installed backend, the input stays
grey with **Configure chat in Settings…**; its tooltip identifies what is missing. Closing Settings refreshes it immediately. This local check does not test
credentials or contact a server. An empty draft keeps the Live button; while a written
response streams, the button stops generation and retains all received text. A following
draft can be prepared during generation. Text uses the selected thread's context, tools,
instructions and history preference without opening microphone, STT or TTS. The `+`
menu offers **Choose images** and **Take a photo**. Images can also be pasted directly
into the input with Cmd/Ctrl+V or dragged onto the composer. Up to four images appear
as removable previews; click one to open it. Send images alone or with a message.
The camera opens only on request, offers **Retake** and **Use photo**, and stops after
capture or cancellation. Missing camera support offers the `camera` component; access
denied and missing devices have explicit feedback. PDFs remain unavailable.
Known text-only models show a setup hint; local endpoints decide
whether their loaded model accepts images. While Live, an image button
beside the mic shares one the same way (file or camera): it shows in the chat as the
user's, and the assistant answers aloud. On the Voice Channel it is the user's turn,
read by a Think · LLM model that sees; on a realtime voice it goes into the session
(Gemini Live, OpenAI Realtime). Otherwise the button is greyed, with the reason.

The small microphone dictates into the draft using **Settings → Dictation** (OpenAI,
Deepgram or a downloaded local model), its language and the selected input device.
Click to start, then click again to finish; the text is inserted at the cursor or replaces
the selection, with an ordinary Undo. It remains editable before sending with any images.
Preparing, listening and transcribing have compact feedback and a cancel button. Cancel
retains the existing draft; errors leave it editable. Missing STT setup disables only
the microphone. A chat model is required, as for typing. Dictation shares the microphone
with the global shortcut; Live, sending, Settings and thread changes wait until capture
and cleanup finish. It never sends a message, touches the clipboard or uses Accessibility,
and works even with the global shortcut disabled.

Image imports accept PNG, JPEG, WebP, GIF, BMP and HEIC where Qt has the decoder.
The first frame is normalized to PNG/JPEG, resized to a maximum 2048-pixel edge and
stripped of embedded metadata. Sources are limited to 20 MB; each prepared image is
at most 4 MB. Saved history contains the prepared bytes, so deleting the original file
does not break the conversation; private threads never save images to disk. Resuming
a typed session provides its four most recently shared images as visual context.

MCP connections, session details and
interactive tool outputs stay available between replies, including after stopping a
generation. Changing conversations, opening Settings, starting Live or closing the app
releases that text session and its embedded apps.
The Live header contains only history and information actions. Startup progress appears
within the conversation area, with a Cancel button. Other features include dark/light
themes and synthesized start/stop sounds. Settings is a resizable workspace with grouped
navigation. General contains appearance and shortcuts. Conversation groups voice setup
and personality. Audio & voice groups devices, processing and speaker recognition.
Providers & keys is the single editor for provider credentials, shared by conversation
and dictation. The footer explains that
Done, Escape and closing the window save pending edits. Light/dark theme changes apply
and persist immediately across existing widgets and chat messages. Popup menus share
the Settings palette, rounded corners and violet selection, including the image menu,
conversation actions and built-in editor context menus. Search (Ctrl/Cmd+K
or Ctrl/Cmd+F) recognizes setting names and English/French aliases, opens the matching
page/tab/disclosure, and focuses the control. Search indexes no entered values; dependent
settings explain their prerequisites without changing a provider or mode. Escape clears
an active search first.

**Tools & Skills** groups built-in tools, MCP servers, CLI tools and skills. Choose
a search mode under **General** and expand **Advanced settings** for thresholds and
budgets. **Integrations** groups accounts, communications, ACP agents and event sources.
Both pages retain edits when you switch tabs or pages. Filter installed skills by name
or activation. Removing a skill source keeps its files on disk. OAuth feedback follows its server and
URL, and downloading or updating a source reports on that source even if another is open.

The spoken language lives in General: every conversation's STT transcribes in it (none
set: detected, sentence by sentence). Listen · STT links to it. Dictation follows it unless
its own Dictation language sets another or Auto-detect.

Dictation separates activation and shortcut from transcription choices. Missing backends
offer installation; unavailable local models retain their saved ID until replaced by the
user. The translation control appears for local Whisper and keeps its value when hidden.
Wake Word goes from the phrase to its model, then activation and quiet-conversation
hangup; sensitivity choices have short labels and explanations. Search reveals unavailable
controls through an explanation and their prerequisite, preserving the current preferences.

## User roles & permissions

Single-user desktop app — no roles, no auth. The OS user owns all data
(settings, conversation history, speaker profiles, models, tokens).

## Workflows

### Voice session

```mermaid
sequenceDiagram
    actor U as User
    participant MW as MainWindow
    participant E as Engine
    participant RK as roomkit
    participant P as Provider (Gemini/OpenAI/…)

    U->>MW: click call button (or say the wake phrase)
    MW->>E: start(settings)
    E->>E: build STT/TTS/LLM or realtime provider, tools
    E->>RK: create kit + channel + LocalAudioBackend
    RK->>P: connect session
    E-->>MW: state_changed("active")
    loop conversation
        U->>RK: speech (mic)
        RK->>P: audio
        P-->>RK: transcription + response audio
        RK-->>E: hooks (transcription, levels, speaker)
        E-->>MW: Qt signals → chat, VU meter
        P-->>E: tool call
        E->>E: engine built-in? built-in? CLI? else MCP session
        E-->>P: tool result (or raised failure)
    end
    U->>MW: click stop (or end_conversation, or idle hang-up)
    MW->>E: stop()
    E->>RK: ordered teardown + qasync cleanup
    E-->>MW: state_changed("idle")
```

### Dictation

```mermaid
sequenceDiagram
    actor U as User
    participant HK as Hotkey listener
    participant S as STTEngine
    participant RK as roomkit STT
    participant OS as Focused app

    U->>HK: press hotkey
    HK->>S: toggle_recording()
    S->>RK: short-lived STT session (local/OpenAI/Deepgram)
    U->>RK: speech
    U->>HK: press hotkey again
    HK->>S: stop
    RK-->>S: final transcription
    S->>OS: clipboard copy + paste keystroke
```

## Integration points

| Integration | Direction | Notes |
|---|---|---|
| Gemini Live / OpenAI Realtime / GPT-Live / Deepgram Agent / ElevenLabs / Grok | bidirectional WS | speech-to-speech |
| Anthropic / OpenAI / Gemini / vLLM / Ollama APIs | outbound | voice-channel LLM turn |
| llama-server (local) | local HTTP | roomkit downloads the server build; the app or llama-server the GGUF model |
| Hugging Face API | outbound HTTPS | GGUF search, repository files and downloads (optional access token) |
| ElevenLabs / Gradium / Deepgram / Azure MAI / Gemini | outbound | cloud TTS / STT |
| MCP servers | bidirectional | user-configured; Bearer, raw API key, Basic or OAuth2 for HTTP |
| MCP Registry and bundle hosts | outbound HTTPS | explicit server searches and requested bundle downloads |
| skills.sh | outbound HTTPS / browser | skill search; GitHub sources install as Git, well-known sources as local folders |
| edge-ai-models GitHub repo, Hugging Face | outbound | model downloads (LFS; Smart Turn pinned by SHA-256) |

## Current limitations

- One session at a time.
- Text and image messages need a configured conversation LLM; image understanding
  also needs vision support in the selected model. The composer explains missing setup.
- Realtime mode requires a cloud provider; no local speech-to-speech.
- Realtime sessions run without speaker diarization (primary-speaker gating drops the
  audio before the pipeline that would diarize it).
- The Voice Channel agent's add-ons (speaking decision, thinking, background work) are
  Voice Channel only. A realtime model takes its own turns. Hanging up cancels tasks
  tied to Live. Written tasks in Activity continue while the app stays open.
- The pre-built binaries include Smart Turn and use a cloud TTS for Voice Channel.
  Pocket TTS, Vui and Qwen3-TTS are optional extras for Python installations.
  Vui needs Python 3.12 and an NVIDIA GPU and speaks English only.
- Azure MAI-Transcribe, Meta Muse and Gemini STT are not offered for dictation.
- MCP Apps require QtWebEngine (the tool's activity and text result remain available without it).
- The main window stays compact; Settings is resizable. History searches conversation
  titles, not message contents; transcript export is not available yet.

## Potential enhancements

(Not roadmap commitments — gaps that follow naturally from the current design.)

- Conversation transcript export.
- Diarization in realtime mode, once roomkit reports pipeline speaker changes there.
- A per-call confirmation for CLI and MCP tools.
- Broader integration/UI test coverage (see [technical.md — Testing](technical.md#testing-strategy)).
