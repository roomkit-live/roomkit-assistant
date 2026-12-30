# roomkit assistant

<p align="center">
  <img src="assets/logo.svg" width="80" height="80" alt="roomkit assistant">
</p>

A native desktop assistant for **text, images and Live voice**, built with [PySide6](https://doc.qt.io/qtforpython-6/) and [roomkit](https://github.com/roomkit-live/roomkit). Keep separate conversations, bring your own tools, and choose cloud or local models.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![License MIT](https://img.shields.io/badge/license-MIT-green)

<p align="center">
  <img src="assets/screenshots/conversation-dark.png" width="280" alt="A conversation with an image attachment in roomkit assistant">
  <img src="assets/screenshots/live-light.png" width="280" alt="Live voice with a transcript and tool activity in the light theme">
</p>

[Explore the interface](https://www.roomkit.live/roomkit-ui/) ·
[Feature guide](docs/features.md) · [Changelog](CHANGELOG.md)

This README describes `main`. [Run from source](#run-from-source) to try
**Unreleased** features. If you installed RoomKit UI, see
[Moving from RoomKit UI](#moving-from-roomkit-ui).

## Install with uv (recommended)

For now, the recommended install is [uv](https://docs.astral.sh/uv/)'s tool installer:
roomkit assistant gets an environment of its own and a `roomkit-assistant` command on your
PATH, on macOS, Linux and Windows alike.

```bash
uv tool install --python 3.12 "roomkit-assistant[all]"
roomkit-assistant
```

- `[all]` includes the cloud providers and common local components. The core
  includes the window, microphone pipeline, MCP and CLI tools. You can select
  individual backends with `"roomkit-assistant[anthropic,meta-stt,elevenlabs]"`.
  Run `roomkit-assistant --doctor` to see which components are installed.
- Four extras stay out of `all`: `qwen3-tts` and `smart-turn` pin conflicting
  `transformers` versions, so take at most one of them (`"roomkit-assistant[all,smart-turn]"`),
  and `pocket-tts` and `vui` pull in torch. `vui` installs on Python 3.12 only:
  `uv tool install --python 3.12 "roomkit-assistant[all,vui]"`.
- Upgrade from the app (it tells you when a release is out; Settings → About) or with
  `uv tool upgrade roomkit-assistant`; remove with `uv tool uninstall roomkit-assistant`. A
  backend the app installs (Settings → Models & components → Components) is recorded in the tool's
  receipt, so upgrades keep it. One installed by an earlier version is recorded on the
  next component install or update from the app.
- To try the `main` branch before it is released:
  `uv tool install --python 3.12 "roomkit-assistant[all] @ git+https://github.com/roomkit-live/roomkit-assistant"`.
- On macOS, the microphone permission goes to the terminal you start `roomkit-assistant` from.

Each release tag publishes the package to [PyPI](https://pypi.org/project/roomkit-assistant/).

## Moving from RoomKit UI

roomkit assistant was called RoomKit UI until 0.5.0. Its first start keeps what RoomKit UI
kept: settings, API keys and other secrets, conversations, models, skills and voices move
to the new name once, and RoomKit UI's settings file stays where it was.

- **uv tool, pipx or pip** — update as usual (Settings → About, or `uv tool upgrade
  roomkit-ui`): the last `roomkit-ui` release only installs `roomkit-assistant`, and the
  `roomkit-ui` command starts it. To install it under its new name, quit the app, then
  (Settings → About shows these commands with your extras):

  ```bash
  uv tool uninstall roomkit-ui
  uv tool install --python 3.12 "roomkit-assistant[all]"
  ```

  With pipx: `pipx uninstall roomkit-ui`, then `pipx install "roomkit-assistant[all]"`.
  Uninstall first: both packages install the `roomkit-ui` command, which the new one keeps
  for now beside `roomkit-assistant`.
- **Downloaded app** — download roomkit assistant from the
  [Releases](https://github.com/roomkit-live/roomkit-assistant/releases) page and start it
  once, then delete `RoomKit UI.app` (or the `RoomKit UI` folder).
- **On macOS**, the built app is a new app to the system: the keychain may ask once for
  each saved key ("roomkit assistant wants to use your confidential information stored in
  'RoomKit UI'"), and Allow keeps it. A refused key is asked again at the next start, three
  starts at most. Microphone, camera, Accessibility and screen recording are asked again.

## Download

Pre-built binaries are available for macOS, Linux, and Windows on the [Releases](https://github.com/roomkit-live/roomkit-assistant/releases) page.

### macOS

The DMG requires Apple silicon and macOS 26 (Tahoe) or later. If the
notarized DMG is still pending, you can
[install with uv](#install-with-uv-recommended).
Grant microphone permission when prompted.

### Windows

Run `roomkit-assistant-Windows-Setup.exe` (64-bit Windows 10 version 1809 or later).
It installs for your user account and does not need an administrator. The app
is then in the Start menu.

The installer is not signed with a Windows certificate, so SmartScreen can say
that the publisher is unknown. If you downloaded it from the page above, click
**More info**, then **Run anyway**.

The icon near the clock may be behind the **^** arrow. Right-click it to quit.

To update, run the installer of the new version. To remove the app, open
Windows **Settings → Apps → Installed apps**. Your conversations, settings and
saved keys stay on the computer.

`roomkit-assistant-Windows.zip` holds the same app without an installer. Extract
it and run `roomkit assistant.exe`.

## Features

- **Lower other apps** (Apple silicon, macOS 26+) — turn down music and video
  during Live while keeping the assistant at full volume. Choose the level in
  **Settings → Audio & voice → Devices**. Other apps return to their original
  volume when the session ends. This option is off by default.
- **Join a call** (Apple silicon, macOS 26+) — both Live voice modes can hear you and the
  other participants and speak into the call. Install the
  [RoomKit Microphone driver](https://github.com/roomkit-live/roomkit-devices/blob/v0.6.0/README.md#installing-the-driver)
  once, enable **Settings → Audio & voice → Join a call**, and choose **RoomKit Microphone**
  in Zoom, Meet or Teams. Start **Live** while the call is using that microphone. Wear
  headphones and allow system audio recording when macOS asks. GPT-Live’s **While speaking**
  setting defaults to **Automatic**. In a joined call it pauses the assistant’s listening
  during audible replies. With headphones, choose **Keep listening** to speak over it.
  Voice Channel transcribes the microphone and call application on separate streams.
  Enable **Transcribe call audio only** in **Audio & voice** to keep the
  application's words in the displayed transcript and send only microphone turns to the
  language model. A backend with a single mixed input transcribes the entire mix in this mode.
  “The first voice is me” applies to the local microphone. Realtime
  uses one mixed stream. A voice heard through the local microphone may be anyone in the room.
- **Text and images** — streaming replies, an input that grows to eight lines, image files, camera capture, clipboard paste and drag-and-drop; review attachments before sending
- **Dictate a message** — speak into the input, edit the transcript, then send when ready
- **Two conversation modes** — Speech-to-Speech (realtime) or Voice Channel (STT → LLM → TTS)
- **Realtime providers** — Gemini Live (including Live 1 and Duplex 1), Fish Audio, OpenAI Realtime, OpenAI GPT-Live (full-duplex), Deepgram Voice Agent, ElevenLabs Conversational AI, xAI Grok
- **Voice Channel providers** — LLM: Anthropic (Claude Sonnet 5.5 by default), OpenAI, Gemini, local vLLM / Ollama, llama.cpp or Uzu; STT: Sherpa-ONNX, [MLX Audio](#mlx-audio-setup), Deepgram, Gradium, Azure MAI-Transcribe, Meta Muse Voice Transcribe; TTS: Phonon, Pocket TTS, Vui, Qwen3-TTS, ElevenLabs, Gradium, Azure MAI-Voice. Model lists come from roomkit's catalogs
- **Local model library** — discover, install and assign Hugging Face GGUF models for llama.cpp or Mirai models for Uzu. llama.cpp can also download a pinned `llama-server` and GGUF model at first use.
- **Local TTS** — offline text-to-speech with Phonon (French and English, CPU), Pocket TTS (seven languages, voice clone), Vui (English, NVIDIA GPU, replies inside the conversation, voice clone), and Qwen3-TTS (voice clone)
- **Who is speaking** — with Meta Muse as the STT, the voices are told apart live, no enrolment: click a speaker in the chat to name them, the assistant names those who introduce themselves, and "Listen only to primary speaker" follows your name. With local STT, enrolled voices are recognised offline
- **Wake word** — type a phrase in French, say it to open a session; detection runs locally and nothing leaves the machine until it fires. Optional hang-up once the conversation goes quiet
- **Conversation history** — separate threads with automatic titles, 30 recent conversations, title search, rename and delete; reopen a thread with its own context, images and saved tool results
- **Real-time voice** — full-duplex voice conversation with interruption support; in Voice Channel mode, barge-in can be off, on any speech, or on words only (an "ok" or "mm-hmm" lets the assistant go on)
- **Clean speech** — the Voice Channel voice skips emoji, tool JSON and stage directions
- **Animated VU meter** — ambient glow visualization for mic and speaker audio levels
- **Chat transcript** — the assistant's text rolls out with its voice, markdown rendered; streaming transcriptions
- **Session usage** — token counts in the session panel, with a cost estimate in Voice Channel mode
- **System-wide dictation** — global hotkey triggers STT and pastes text into the focused app (macOS, Linux, Windows)
- **Desktop tools** — the assistant can look at your screen, name the window in front, read your selection and the clipboard, paste where you type, set the volume, play or pause, run timers and open applications (roomkit-tools)
- **Local STT models** — offline dictation with downloadable sherpa-onnx models (Whisper, Parakeet, Zipformer)
- **MCP tool support** — stdio, SSE and streamable HTTP, with Bearer, raw API key, Basic or OAuth 2.0 authentication
- **[Google account](docs/features.md#google-account-and-workspace)** — verify your email first, then choose which Google Workspace tools your agents can use
- **[Microsoft account](docs/features.md#microsoft-account-and-graph)** — sign in with a personal, work or school account and choose Outlook, OneDrive and To Do tools individually
- **MCP Apps** — interactive tool UIs inline in the chat; saved results reopen with the conversation without running tools again
- **CLI tools** — declare a local command-line binary and the assistant can run it
- **Echo cancellation** — WebRTC or Speex AEC for hands-free use
- **Noise suppression** — RNNoise, GTCRN or DPDFNet denoiser for noisy environments
- **GPU inference** — optional CUDA (NVIDIA) or CoreML (Apple) acceleration for local STT models
- **Audio device selection** — pick your microphone and speaker from settings
- **Dark & Light themes** — Apple-inspired UI with theme switcher
- **System tray** — tray icon with dictation status, quick toggle, and notifications.
  Closing the window leaves the app running for the wake word, dictation and schedules.
  On macOS, click its Dock icon to open the window again and press ⌘Q to quit.
  On Windows, click its icon near the clock, or start the app again; to quit,
  right-click that icon or use **Settings → About**
- **Multi-language STT** — 14+ languages for dictation (auto-detect, English, French, Spanish, etc.)
- **Whisper translation** — translate speech to English using Whisper models

## Requirements

- Python 3.12+
- On Mac, RoomKit Assistant supports Apple silicon with macOS 26 (Tahoe) or later.
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- An API key for your chosen provider — none for an all-local Voice Channel (local STT, a local LLM, Pocket TTS)
- PortAudio (`libportaudio2` on Linux, included on macOS)
- **Linux dictation deps** — `xclip` + `xdotool` (X11) or `wl-clipboard` (Wayland) for the system-wide STT dictation feature; on Wayland, GNOME and KDE press the paste keys through the desktop's remote-interaction permission (asked once), and Sway or Hyprland need `wtype`. macOS and Windows need no extra program: Windows pastes through the Win32 API

## Run from source

```bash
git clone https://github.com/roomkit-live/roomkit-assistant.git
cd roomkit-assistant
uv run --locked --extra all python -m roomkit_assistant
```

A bare `uv sync` installs the core only — the window, the microphone pipeline
with WebRTC echo cancellation, MCP and CLI tools. Every AI backend arrives
through an extra, so you install what you use.

On macOS, **+ → Take a photo** opens an isolated camera window with the app bundle
declaration required by the system. The main application keeps its original Python
executable and Keychain access; the camera helper never loads API keys. A reviewed
photo returns directly to your draft, without a temporary photo file. Camera access
is requested on opening the camera, not at startup. If you previously refused it,
the dialog links to **System Settings → Privacy & Security → Camera**.

### Gemini Live 1, Duplex 1 and Fish Audio

Open **Settings → Providers & keys** to add your Google Gemini or Fish Audio key.
Under **Conversation → Voice setup → Realtime**, select a provider and model.
You can also select them for individual agents under **Agent profiles**.

| Provider | Model | During a conversation |
| --- | --- | --- |
| Google Gemini | `gemini-live-1` | Speak and share photos. The provider also accepts text instructions. |
| Google Gemini | `gemini-live-duplex-1` | Speak while the assistant is talking. Give instructions before connecting. Use headphones to reduce echo. |
| Fish Audio | `realtime-1-mini` | Choose automatic language detection or a language such as French (Canada). Leave Voice ID blank for the default voice or enter a 32-character lowercase hexadecimal ID. |

Duplex and Fish Audio count connected time, including silence. Disconnect when
finished. Assistant disables photo prompts on both. The Duplex greeting is part
of the initial instructions, so you may need to speak first.

These options use `roomkit-providers` 0.31.x. The `native-realtime`
extra is included with `gemini` and `all`. Published wheels support CPython
on Apple silicon with macOS 26+ and on Linux x86-64 with glibc 2.34+.
Other Gemini models continue to use the existing Google adapter.

### Interactive views in chat, Voice Channel and Gemini Live

Try “Show me an interactive packing form with checkboxes and a submit button.”
The agent can use `show_ui`, `update_ui` and `dismiss_ui` to build and revise a
native panel above the composer. In text chat, simple questions share space
with the thread. Long forms, photos, tabs and comparisons use the conversation
area. In voice sessions, even a short question opens at full height. The audio
meter moves into the panel footer and the call controls stay available.
Use the resize button to switch
layouts. **Chat** or Esc returns to the thread. Reopen the panel with the
chevron to find your choices and selected tab. The × closes the view and
discards unsent answers without messaging the agent.
A button sends its ID and the selected fields to the same conversation. The
panel keeps your answers visible and shows an animated status at the bottom
while the agent works. In voice sessions the agent is prompted to ask each
new question aloud once. Answer by voice or use the controls. After a spoken
answer the panel shows the same progress indicator without submitting a second
reply. When a button leads to a reply without a new view, the panel folds to
reveal the chat. Submitted replies can
enter chat history. Never enter passwords or other secrets.

Markdown links and web addresses in the panel's text open in your default
browser when you click them. Hover over a link to see its destination.
Opening a link leaves the form and its answers in place.

RoomKit Assistant 0.11.1 includes the A2UI tools from
[roomkit-tools](https://github.com/roomkit-live/roomkit-tools/blob/v0.8.0/guide/ui.md) 0.8.0.

Use **Settings → Tools & Skills → Built-in tools → Conversation** to disable the tools.
For a custom agent, grant the three tools in its profile. For realtime voice,
choose Gemini Live (for example, `gemini-live-1`). Gemini Live Duplex cannot
accept the text turn sent by a form. Other realtime providers, calls,
background tasks and automations also do not receive these tools.

The panel uses image descriptions by default and never loads remote content.
For a local photo catalogue, set `ROOMKIT_ASSISTANT_UI_CATALOG` to a trusted
folder such as `../roomkit-examples/python/desktop/ui/travel/photos`. Its `catalog.json`
maps short asset keys to captions. Only listed `<key>.jpg` files in that
folder can be displayed. If a view omits images but repeats a unique caption
in full, the panel shows the matching photo with it. The model receives the
keys and captions, so use a catalogue you are comfortable sharing.

### Direct weather forecasts

Assistant includes the weather adapters from
[roomkit-tools](https://github.com/roomkit-live/roomkit-tools) 0.8.0.
From a source checkout, launch with the locked dependencies and voice backends.

```bash
uv run --locked --extra all python -m roomkit_assistant
```

In **Settings → Tools & Skills → Built-in tools → Weather**, select **Open-Meteo**
without a key or **OpenWeatherMap** with your key. You can also set a default
city. Press **F11**, start Live and ask about the weather. The forecast card
appears as soon as the tool returns. [Weather settings and data](docs/features.md#direct-weather-forecasts)

### Send a private text from a personal conversation

The `send_message` tool sends one plain text after you approve its contents,
recipient and service. WhatsApp Personal is the first service.

The `all` and `dev` extras include the
[roomkit-providers 0.31.1](https://pypi.org/project/roomkit-providers/0.31.1/)
package on CPython for Apple silicon with macOS 26 or newer and Linux x86-64.
The published Linux wheel requires glibc 2.34 or newer. Other Linux environments
may attempt a source build. Windows and Intel Macs can still use SIP.
Anyone on a supported platform can try WhatsApp Personal. Link a test
account and choose calls, messages or both. [Send feedback on GitHub](https://github.com/roomkit-live/roomkit-assistant/issues/new)
with your OS and the steps you tried. Omit phone numbers, QR codes,
private messages and account details.

From a source checkout, run the following command.

```bash
uv run --locked --extra all python -m roomkit_assistant
```

1. In **Settings → Integrations → Communications**, turn on **WhatsApp**.
   Open **Configure WhatsApp** and link a test account with the QR code if needed.
   Choose **My personal account** for contact messaging.
   This unofficial client can put the account at risk. Use a consenting recipient.
2. Under **Private messages**, turn on **Send WhatsApp messages to contacts** and leave **Send
   messages** enabled. Calls can stay off. You can also enable
   **Search WhatsApp contacts** for name searches. You can use
   saved contacts or an international number starting with `+`. A name search
   can load contacts from WhatsApp before approval. An explicit number skips
   this step.
3. Save and start a new conversation. Try “Send Chloé a WhatsApp message saying
   ‘I’ll arrive at six.’” Check the account, text and number. Click **Send** on
   the right match to approve once or **Cancel** to discard.

An accepted message has a service acknowledgement. Delivery and reading remain
unknown. Check the original app if the result is uncertain. Assistant never
retries automatically or switches to another service. Replies stay in WhatsApp.
Joined calls and background tasks cannot message contacts. During an incoming
WhatsApp call your dedicated assistant can [text the verified caller](#call-your-whatsapp-assistant).

### Choose the WhatsApp account role

Under **Settings → Integrations → Communications → Configure WhatsApp →
Account & permissions**, choose the role of the linked number. You can use
one account on its own or link one account of each role.

- **My personal account** supports calls, contact lookup, approved messages
  to contacts, Message yourself and explicitly enabled groups.
- **Dedicated assistant** supports approved groups, optional private chats
  with the verified owner and approved guests, and alerts to the owner. It cannot place
  personal calls, search or message contacts, or use Message yourself.
  Approval for a group never grants a member access to private replies.

For a dedicated assistant, scan the QR code with the assistant’s phone.
You can use **Only me**, chat privately and receive approved alerts without
linking your personal account. If the owner already shows **Verified**, keep
that verification.

1. Select **Verify my number…** and wait for six digits.
2. From your personal WhatsApp, send the digits privately to the assistant
   number shown. You can use **Copy code** or type them with or without
   the space. Never share the code with anyone else.
3. Check that RoomKit shows your personal number as the sender, then
   select **Confirm owner**. The check works without a model.

After five minutes or five incorrect attempts, select **New code** to try again.

To receive alerts, enable **Alerts to verified owner** and close Settings.
Review the masked sender and recipient when choosing WhatsApp for each
automation. If WhatsApp supplies only a hidden ID, **Only me** can match
that ID in groups. Alerts stay off until a phone number can be verified.

Changing roles or removing the owner invalidates previous approvals.
Re-enable the groups and alerts you want. Settings take effect on close.
WhatsApp controls who may add the number to groups. Adding the number
never activates replies in a new group.

### Link both WhatsApp accounts

If your assistant is already linked, open **Configure WhatsApp** and choose
**Add personal account…**. Scan the new QR code with your personal WhatsApp.
If you started with a personal account, choose **Add assistant account…**
and scan with the assistant’s WhatsApp. Use two different numbers.

Use the selector above the tabs to check the role and last four digits
before changing permissions. The new account starts with permissions off.
Adding it preserves the first account’s verification and group approvals.
Click **Done** to save.

- To send as yourself, select **Personal** and enable outgoing messages.
  Each message to a contact requires your approval.
- With a dedicated assistant configured, automation alerts use that account
  and the verified owner. If the assistant is unavailable, delivery stops.
  Check each automation if you previously used Message yourself.
- Only one account can answer in a given group. To move a group, disable
  replies on the first account, select the other account and enable it there.

### Change the linked WhatsApp account

In **Settings → Integrations → Communications**, turn on **WhatsApp** and
open **Configure WhatsApp → Account & permissions**. Select the account,
check its masked number and choose **Unlink…**. Finish any active call or
send on that account first. Confirming removal stops its listener and
immediately clears that account’s owner verification, alerts, calls,
messages, self-chat and group profiles. The other account, saved contacts
and SIP settings stay in place.

If WhatsApp cannot confirm removal, retry or explicitly choose **Remove
locally**. With local removal, check **WhatsApp → Linked devices** on
the old phone and remove Assistant there if it is still listed.

Choose **Link with QR code…** and scan with the new phone. Enable the
permissions and groups you want for this account. To pause WhatsApp and
keep your profiles, turn it off in Communications.

### Add an assistant to a WhatsApp group

1. Configure **Settings → Conversation → Text chat**. Turn on **WhatsApp**
   under **Integrations → Communications** and open **Configure WhatsApp**.
2. Select the account that should reply. Link it under **Account & permissions**
   if needed. In **Groups**, click **Load groups** and choose a group by name.
   Loading the list grants no access.
3. Ask members for consent before enabling replies. Turn on **Enable replies
   for this group**, give the assistant a name and add group-specific instructions.
4. Choose **Who can ask the assistant?** for this group. A dedicated assistant
   defaults to **Only me**, which recognizes your verified personal account
   and excludes all other texts from context. **Everyone, including me** also
   allows other members, including future ones. **Other members only** is
   available for a personal link. **Everyone in the group can still see replies.**
5. To ask from your phone, enable **Name** and start the message with the name,
   or enable **Command** and start with `!ia`. Use **Back to Communications** to
   review other settings. **Done** saves the changes.
6. For an assistant named Matcha with **Name** enabled, send “Matcha, are you
   there?” from your phone. Eligible members can also mention the linked account
   or, with **Replies** on, use WhatsApp’s **Reply** action on a recent text
   from the assistant in the current session. A quoted follow-up can omit
   the name. Ordinary follow-up messages still need a trigger. Incoming
   reactions do not start a turn.

#### Photos and voice notes

Both options start off for every group. Open **Configure WhatsApp → Groups**,
load the group, enable the options you want and click **Done**.

- **Photos** sends an addressed photo to the vision model in **Conversation
  → Text chat**. With **Name** enabled, send a photo with the caption
  “Matcha, what is this?” Members can also mention the linked account,
  start the caption with an enabled command or reply to Matcha with a photo.
  Send a normal WhatsApp photo (JPEG up to 8 MiB).
- **Voice notes** requires **Replies**. Use WhatsApp’s **Reply** on a recent
  message from Matcha in the same session, then record a voice note up to
  two minutes long. The **Conversation → Voice Channel → Listen · STT**
  provider transcribes the recording. This can send audio to a cloud service
  if you selected one. Text chat gets the transcript. Saying the name alone
  in a recording does not start a request.

The group and audience rules apply before downloading. **Group context**
never downloads other media. Assistant keeps only the caption or transcript
and confirmed answer in its recent history. Offline, disappearing and
view-once media, documents, audio files and videos are ignored. Check the
status under **Groups** if an attachment could not be processed.

#### Activity and privacy

**Typing indicator** and **Reactions** are separate switches, on by default.
Only an authorized request starts them. The linked account signals typing
while preparing a reply. WhatsApp controls what each device displays.
After five seconds, the assistant tries to show 👀 on the original message,
then clear it after sending the reply. It can also leave a reaction such as
👍 or ❤️ alongside a signed reply. Reactions appear under the linked
account and may replace a reaction you made manually. Group reactions
require a provider with `react_to_group`.

Each group uses its assigned agent's text model or the **Text chat** default.
It has its own history and no desktop tools.
By default, a request includes up to 12 previous messages exchanged with the AI.
**Group context** allows up to 20 recent messages, including other members’
discussion, to accompany a request. These messages can go to your model provider.
The assistant waits until addressed. It ignores offline deliveries and its own
outgoing messages. It never fetches old chat history. Your account includes
your phone and other linked devices. The **Message yourself** feature can stay off.

Settings store the assistant profiles and hashed account and group identifiers.
History stays in memory for the current connection. Turning WhatsApp off in
**Communications** pauses calls, messages and replies while preserving settings.
To remove group permissions, turn off replies for a group or click **Disable all groups**.

### Choose a WhatsApp agent

Existing links keep their local names and permissions. In **Configure WhatsApp**,
choose the account, then select **Agent profile** in the verified owner's private
chat, in a group or under **Permissions for this guest**. The **Default guest
agent** applies to guests who inherit it. **Use WhatsApp settings** restores
the local behavior. **Manage profiles →** opens the library, and **← Back to
WhatsApp** returns to the same selection. Click **Done** to apply changes.

An assigned profile supplies its [text model](docs/agent-profiles.md#choosing-a-text-model)
and, in private chats, its assistant name (or profile name). The verified
owner gets its private chat instructions and personality.
Guests and groups get only its **WhatsApp** instructions and any standard
personality preset. Group names, signatures, triggers and local instructions
stay in the group. Groups have no tools. Desktop tools stay on the desktop.

Search requires both the private chat permission and **Tools → Search the web**
on the assigned profile, subject to global settings. Texting during a call
also requires **WhatsApp → Text during WhatsApp calls** on the profile.
Changing agents clears saved owner chat memory. Changing a profile can
interrupt a call and clear temporary history on that account. It never
sends another welcome. A missing agent pauses that conversation until you
choose a replacement.

### Chat privately from WhatsApp

#### Message the dedicated assistant

1. Configure **Settings → Conversation → Text chat** or choose a text
   model in the agent profile you plan to assign. Open **Integrations →
   Communications → Configure WhatsApp** and select the **Assistant** number.
2. Under **Account & permissions**, [verify your personal number](#choose-the-whatsapp-account-role)
   if needed. Turn on **Reply to my private messages**. Private replies
   start off, even if you already receive alerts or use the assistant in groups.
3. Optionally set a **Private chat name** such as Matcha. This name is
   independent of any group profile. **Thinking reaction** adds 👀 to your
   message after five seconds of processing and removes it after the reply.
   It starts on and works independently of **Typing indicator**.
   **Allow web search** starts off and also requires **Search the web** in **Tools & Skills → Built-in tools**.
4. Enable **Photos** or **Voice notes** if you want to send media. Both
   start off and apply only to the verified owner.
5. Click **Done**. When you enable private replies, the dedicated account
   sends a short introduction to your verified WhatsApp once it connects.
   It uses the private chat name and lists the available ways to chat.
   Reply directly, without a mention or keyword. Leave RoomKit Assistant running.

The welcome is separate from alerts. It requires a configured chat model
and a verified address. If WhatsApp hides your number, enable private replies
in the same settings visit as verification to use the temporary WhatsApp ID.
Existing chats receive no welcome on upgrade, restart or rename. The welcome
uses **General → Spoken language**, or the system language with Auto-detect.
The template is in French for French speakers and in English otherwise.

Only live messages from the verified owner enter this conversation. A verified
hidden WhatsApp ID also works. Linking another personal account does not
grant it access. Replacing the owner or unlinking the assistant clears the
permission. The assistant ignores its own messages.

If Assistant was closed or the computer was asleep, it answers the private
messages it missed during the last hour when it reconnects, for you and
approved guests. Older messages, group messages and Message yourself are not
caught up.

The dedicated account shows WhatsApp's delivered and read check marks. A
message becomes read when the assistant starts handling it, for you, approved
guests and groups. A message it ignores stays unread. Read marks also depend
on the **Read receipts** privacy setting of both accounts. A personal account
never marks messages as read, so your own unread badges stay accurate.

The chat uses the agent's text model or the **Text chat** default and
keeps up to 12 recent exchanges in
memory, separate from groups and Message yourself. It can offer reply
buttons and links. It cannot use desktop tools, call people or send messages
to contacts. You can separately enable [incoming audio calls](#call-your-whatsapp-assistant).

- With **Photos**, send a normal WhatsApp JPEG (up to 8 MiB) to this
  chat's vision model. Add a question in the caption or send the
  photo alone for a short description. You can ask a follow-up like
  “Where on the label did you see that?” by text or voice.
- With **Voice notes**, the speech recognizer selected under
  **Conversation → Listen** receives the recording. The chat model receives
  the transcript. Record up to two minutes (4 MiB encoded). You can
  send a voice note directly without replying to an earlier message.

For follow-ups, Assistant keeps up to two recent photos in the owner's
chat history in memory. Each request can send those photos again to the
same chat model. If you change models, earlier photos are omitted.
Captions, voice transcripts and replies remain within the 12-exchange
window. By default this history ends when the listener stops.

Turn on **Remember private chat** to restore that window across restarts.
Assistant encrypts it on this device with a key kept in the system keyring.
Only confirmed exchanges are saved. Voice notes contribute their transcripts
only. If the keyring is unavailable, Assistant shows a warning and chat can
continue in memory. Guests, groups and Message yourself have separate sessions
and never use this saved history.

An assigned agent can [limit history](docs/agent-profiles.md#limiting-history).
Choosing **Current session** or **No history** for the verified owner
pauses both reading and updating the encrypted copy. Return to **Follow
private chat** to use it again if **Remember private chat** is still on.

**Clear memory…** erases both the active and saved owner conversation
immediately after confirmation. It leaves messages on WhatsApp and allows a
new history to begin. Turning off memory or private replies, changing photo
or voice note permissions, replacing the verified owner or unlinking also
removes the saved conversation. Turning WhatsApp off globally pauses access
and keeps opted-in memory.

Cloud models process the corresponding data remotely. View-once and
disappearing media, audio files, videos and documents are ignored. Group
media permissions and [each guest's permissions](#manage-whatsapp-guests)
are independent.

#### Call your WhatsApp assistant

1. Check that voice works in **Conversation**. Leave Assistant running.
2. Open **Configure WhatsApp** and select the dedicated assistant's account.
   Under **Account & permissions → Reply to my private messages**, enable
   **Answer my WhatsApp calls** and click **Done**. This option starts off.
3. From the verified owner's WhatsApp, open the direct chat with the assistant
   and place an audio call. The assistant answers automatically and greets you.
   Speak normally and interrupt when needed. End the call in WhatsApp or click
   **Hang up** in the same settings panel.

Incoming calls use the assigned profile's voice override when set. Otherwise
they use Conversation's realtime or speech recognition, chat and synthesis setup. The microphone on your computer stays
out of the call. Voice notes, reply mode and permission to place outgoing
calls are independent. **Maximum call duration** applies from pickup and
defaults to 120 seconds. Video, group calls and unrecognized callers are
ignored. An occupied line or a reply in progress for the caller can prevent
pickup. WhatsApp must supply an address matching the verified owner or
[a guest with calls enabled](#manage-whatsapp-guests).

Your configured providers process call audio and recent private chat text.
Photos stay out of the voice session. The last few complete transcribed
exchanges can inform your next private message. **Remember private chat**
controls whether that history survives a restart. Assistant saves no call
audio and sends no transcript to WhatsApp. Clearing memory ends an active call.

Under **Text me during calls**, choose when to receive a private text from
the assistant while you talk. The default **When useful or requested** lets
it send details worth keeping, such as a restaurant's address and hours.
Choose **Only when I ask** to have the model wait for a spoken request or
**Off** to remove the text tool. The destination is always the verified
caller on this WhatsApp account. The assistant cannot choose another chat.
A WhatsApp acknowledgement confirms that the service accepted the text.
Check the chat if the result is uncertain.

Enable **Allow web search** in the same panel and **Search the web** in
**Tools & Skills → Built-in tools**. Your selected search service receives the query. The assistant
can include a source link in its text. Try asking “Find a restaurant in
Old Québec and text me the address and a link.” Both actions require a
voice model with tool support. Calls have no desktop or outgoing phone tools.

#### WhatsApp voice replies

Choose your voice in **Conversation → Speak**. In **Configure WhatsApp**,
select the dedicated account and open **Account & permissions → Reply to
my private messages → Reply mode**. This setting applies only to the
verified owner. Choose the same modes separately for each guest under
**Guests → Permissions for this guest**. The initial welcome is always written.

| Reply mode | What the recipient receives |
| --- | --- |
| Text (default) | Written replies only. Speech synthesis stays off. |
| Adaptive | A voice reply to a voice note and text for everything else. Enable **Voice notes** for incoming recordings. |
| Voice | A voice note, including for a text question or a photo. |
| Voice + text | Both formats in the same conversation. |

In any voice-enabled mode, start a message with `/voice` or `/text` to
override one reply. Ordinary message text keeps the selected mode.
Links, code, buttons and long numbers stay available in writing. With
**Typing indicator** on, the assistant switches from typing to recording
while preparing the audio. No microphone or call is needed.

The selected speech service receives the words to speak. With a cloud
voice this sends text to that service. The app keeps one exchange in chat
history and saves no synthesized audio. If the voice is unavailable or
the reply would exceed the two-minute limit, the assistant replies in
text. If WhatsApp cannot confirm a voice note, check the conversation
before trying again. There is no automatic resend.

#### Manage WhatsApp guests

In **Configure WhatsApp**, select the dedicated assistant, verify the owner
and open **Guests**. Guest access starts empty. It works independently of
your own private replies, group permissions and alerts.

- **Add someone you know.** Enter their international number with the
  country code, such as `+14165550123`, click **Allow number**, then **Done**.
- **Review a request.** Turn on **Accept access requests**, then click
  **Done**. With Assistant running, ask the person to send `!access`
  privately to the assistant. Reopen **Guests**, select the request and
  verify their number or WhatsApp ID with them. **Approve** grants access
  immediately and sends a private welcome using the saved guest name.
  The panel shows the send status. **Dismiss** drops the request silently.
  This also works when WhatsApp hides their phone number.
- **Remove access.** Select the guest under **Approved guests** and choose
  **Remove**, then **Done**. Turning off requests leaves existing approvals in place.

**Done** applies the remaining changes, including guest name and typing preferences.
It never repeats the welcome for a request you already approved. A sent status
means WhatsApp acknowledged the message. Delivery to the phone can take longer.
Use only numbers whose owners have agreed to be contacted. A request alone
gets no reply. Pending welcomes expire after one minute. An unconfirmed
welcome is never automatically retried.

Select someone under **Approved guests**. In **Permissions for this guest**,
choose what they can do, then click **Done**. New and previously approved
guests start with text only. Removing and adding someone again resets their
options. You can leave your own private chat and calls off.

| Setting | What it allows for the selected guest |
| --- | --- |
| Photos | Send pictures to the vision model and ask follow-up questions. |
| Voice notes | Send recordings of up to two minutes for transcription. |
| [Reply mode](#whatsapp-voice-replies) | Receive text, adaptive replies, voice, or voice and text. |
| Answer audio calls | Call the assistant privately. End the call in WhatsApp or with **Hang up guest call**. |
| Text during calls | Receive details in the caller's chat. Choose **Off** (default), **Only when asked** or **When useful or requested**. |
| Allow web search | Search from chat and calls when **Search the web** is enabled in **Tools & Skills → Built-in tools** and the model supports it. |

**All guest conversations** controls typing and the name used by guests
without an assigned profile. Each guest's messages and calls share a short
history in memory. Restarting the listener clears it. Guests have no access
to your personal instructions, private history, desktop tools or other chats.
Tell guests that the configured providers may process messages, photos,
audio and search queries remotely.

**Notify me about new requests** is on by default while access requests are
enabled. Assistant asks the desktop to show a notification on macOS, Windows
and Linux, subject to system permissions and tray support. A local banner
takes over when Qt detects no notification host. The alert contains no
sender name, number or message. Repeating `!access` while a request is
pending does not trigger another alert.

Click the notification where supported, or choose **WhatsApp requests** in
the tray menu while requests are pending. Both lead to **Guests** on the
dedicated account when Settings is available. With multiple requests, choose
the person to review. Only **Approve** grants access. You can turn off these
alerts and still review the pending list.

Requests stay in memory for up to one hour and expire when Assistant quits.
Only the first 32 pending requests are kept. You can approve up to 64 guests
per assistant. Settings store hashed WhatsApp identifiers and the last four
digits for display. Removing the verified owner, changing roles or unlinking
the assistant clears guest access.

#### Message yourself on your personal account

The `all` extra includes WhatsApp self-chat with reactions, polls, reply
buttons and web links. Stop the standalone WhatsApp listener before
starting Assistant from this checkout.

```bash
uv run --locked --extra all python -m roomkit_assistant
```

1. Configure **Settings → Conversation → Text chat**. Enable WhatsApp in
   **Integrations → Communications** and link your account in **Configure WhatsApp**.
2. Under **Private messages**, enable **Chat with Assistant on WhatsApp** and close
   Settings. Calls and messages to contacts can stay off.
3. In WhatsApp, open **Message yourself** and send a new text. Assistant
   replies in that same chat while the app is running, including in the tray.
   Reopen **Configure WhatsApp** to check the connection or turn off self-chat.

**Every new note** from the phone or any other device linked to that WhatsApp
account goes to your configured Text chat model and can receive an automatic
reply. Anyone with access to those devices can use this chat. Check Linked
devices before enabling it. Messages from contacts, groups and the offline
queue are excluded. A different linked number requires fresh approval.

The chat uses your system prompt and attitude. It keeps up to six exchanges
in memory, separate from desktop conversations. Turning it off or quitting
clears this context. WhatsApp keeps the messages. The remote chat cannot
start calls, access desktop files or message contacts.

With **Search the web** enabled in **Tools & Skills → Built-in tools**, a model with
tool support can look up current information. Search queries go to the
configured service (Exa or OpenAI). Try “Search for the latest Python release
on python.org and summarize the changes.” Short replies can include up to
three source buttons. The chat cannot open pages or run desktop tools.

Assistant signals typing while preparing a reply.
WhatsApp decides whether your phone displays it in Message yourself. If a
reply takes over five seconds, Assistant adds 👀 to the note and removes it
when the reply is sent. Reactions chosen by the model stay in place. The
[WhatsApp skill](src/roomkit_assistant/channel_skills/whatsapp-chat/SKILL.md)
lets a model that supports tools react to your note when appropriate or
ask a question with two or three native reply buttons. Try “Give me three
lunch choices with buttons.” Ask explicitly for a poll to use voting instead.
You can also ask for a link button, for example “Make a button to open
https://github.com/roomkit-live/roomkit-providers”. A card can combine
links and replies, with up to three buttons in total. Opening a link sends
no response to Assistant. Assistant cannot tell whether you opened it.

Button display in Message yourself is experimental. If a card is missing,
you can type your answer or ask for a poll. The first valid selection on
the pending question counts. A new text also ends the wait for that choice.

### Outbound calls from a personal conversation

The `sip` extra includes the SIP backend and audio codecs. It is part of
`all` and `dev`. From the Assistant checkout, run the tests or start the app.

```bash
uv run --locked --extra dev python -m pytest -q tests/test_phone_tools.py
uv run --locked --extra all python -m roomkit_assistant
```

The tests use scripted models and loopback SIP peers. In **Settings →
Integrations → Communications**, open **Accounts → SIP account**. For a
local trial, use a test PBX with no external route. Enter its hostname or
IPv4 address, username and optional password. Turn on **Allow phone calls**
under **Calls** when ready. Assistant uses the OS keyring for secrets,
with a plaintext QSettings fallback when the keyring is unavailable.
The trunk must accept outbound calls directly, with optional Digest
authentication. The app uses RTP and does not register a line.

To use **SIP and WhatsApp Personal together**, start with the `all` extra
on a [supported platform](#send-a-private-text-from-a-personal-conversation).
In **Accounts**, set up SIP and enable WhatsApp. Open **Configure WhatsApp**,
link the account and enable **Allow WhatsApp calls**. Go **Back to Communications**.
In **Calls**, enable **Allow phone calls** and **Allow SIP calls**. Save
and start a new conversation. Ask “Call Marie via SIP and ask about Friday”
or “Call Marie on WhatsApp and ask about Friday”. Only the requested service
is offered for approval. If it is unavailable, the call stops. When you
leave the service open, each international number offers **Call via SIP**
and **Call via WhatsApp** if both are available. Either button approves
and starts that call. Only one call can be active at a time, across services.
The call report and status include the service used for that call.

Under **SIP account**, **Advanced settings** lets you change the proxy port (UDP 5060 by default),
audio codec and SIP identity. Calls offer **G722** by default for wideband
audio. Select **PCMU** or **PCMA** for a trunk that requires G.711. Only
one codec is offered per call. To use the From URI supplied by your operator,
uncheck the identity suggestion and enter a bare address such as
`sip:101@identity.example` with an optional port. This leaves the proxy and
Digest login unchanged.

In **Contacts**, add one entry per line, for example `Marie = 101`. Start a new personal
conversation and type or say “Call Marie and ask when she is free on Friday.”
SIP and WhatsApp share one call window. Check the service, goal and phone
agent. Each matching number has its own **Call** row. Clicking the row
approves that destination and starts the call. Even a single match waits
for your click. Edit the name to refine the list or enter an international
number starting with `+`. Extensions are limited to saved SIP contacts.
Each SIP blind transfer requires a separate **Transfer** click and support
for SIP REFER and NOTIFY.

With **Search WhatsApp contacts** enabled, asking to call someone by name
when WhatsApp is among the choices loads contacts into local memory
once per conversation. This can connect to WhatsApp before you approve the
call. An explicit SIP request only searches saved contacts. The call window
matches names without regard to accents or case and
combines entries sharing a number. You can disable this setting and still
use saved contacts and international numbers. A standalone contact search
only lets you **Choose** a contact. The agent gets a temporary reference
and must obtain call approval separately.

#### Agent profiles

Use **Settings → Agent profiles** to manage agents for desktop chat, Live,
[WhatsApp](#choose-a-whatsapp-agent) and outgoing SIP and WhatsApp calls. Existing phone profiles migrate
automatically. The built-in **Conversation** agent follows your general
conversation and integration settings.

1. Choose **New profile** and enter a name. **Blank** starts without tools.
   You can also choose a template, add a saved tool set and review the
   suggested permissions before creating the agent. **Manage → Duplicate…**
   copies another profile's explicit choices. Both defaults stay unchanged.
2. In **Profile**, choose the name people see, a personality and instructions
   for chat and Live. Under **Text replies**, keep **Follow Text chat** or
   [choose a provider and model](docs/agent-profiles.md#choosing-a-text-model)
   for this agent's desktop and WhatsApp chats. Voice can follow
   Conversation or use a realtime model and voice from OpenAI GPT-Live,
   OpenAI Realtime, Gemini Live, Fish Audio or Grok. A voice override applies
   to Live, outgoing calls and incoming WhatsApp calls using this profile.
   Credentials stay in **Providers & keys**.
3. In **Tools**, use the shortcuts for web research, document reading, timers
   or your agenda. Open **Tool sets…** to [save or reuse a selection](docs/agent-profiles.md#reusable-tool-sets).
   Expand a category or search for a tool. Review **Selected** or use **Undo**
   to reverse a change. On a selected tool, choose **Allow**, **Ask** or **Deny**
   separately for [Conversation and Autonomy](docs/agent-profiles.md#conversation-and-autonomy).
   For an MCP server, expand **Tools** and choose **Refresh tools** to review
   individual operations. Check its instructions and skills in **MCP servers**.
   Global permissions, model capabilities and approvals still apply.
4. In **Outgoing calls**, set separate call instructions of up to 2,000
   characters. For example, ask the agent to introduce itself and offer to
   relay callback requests. Keep private information out of the instructions.
5. In **[Permissions](docs/agent-profiles.md#effective-permissions)**, compare
   Chat, Live and the WhatsApp chats assigned to this agent. Select a result
   to see what controls it and open the relevant setting.
6. In **[Used in](docs/agent-profiles.md#managing-assignments)**, choose the
   defaults for new conversations and outgoing calls. Switch between **This
   agent** and **All chats** to review or reassign approved WhatsApp chats.
7. In **[Memory](docs/agent-profiles.md#limiting-history)**, choose how long
   to keep new messages in Chat and Live. Set separate limits for the
   verified WhatsApp owner, guests and groups. Existing profiles keep
   their previous behavior.
   Close Settings to save.

**Settings → Conversation** also lets you select the default agent for
new chats. For a single thread, open **Conversations**, pick an agent and
choose **New conversation**. Switching between chat and Live keeps the
thread's agent. Reopening a thread uses that profile's latest settings.
Conversations saved before this feature keep **Conversation**. If you
remove a profile, you can still read its history and start a new chat
with another agent.

**Call settings →** opens **Integrations → Communications → Calls**.
Choose a different **Outgoing call agent** there or override it when
approving one call. Each call gets a separate mission and the enabled
**Call tools**. Incoming WhatsApp calls follow the private chat selection. See [Agent profiles](docs/agent-profiles.md)
for permission and history details.

With GPT-Live, approval starts the model connection alongside SIP dialing.
The model receives the mission during ringing and the provider may charge
for that time even on unanswered calls. **Prepare the GPT-Live greeting
while ringing** is on by default in **Greeting and duration**. Audio stays
local until pickup. If pickup comes first, the model gets its cue as soon
as the voice session starts. Turning this off delays the cue until pickup
and keeps the early connection. The call uses adaptive inbound playout
and a local 220 ms outbound buffer to smooth irregular model delivery.
Check the logs for `preconnected=True`, `greeting_buffered=True` (active
audio ready at pickup), `answer_to_ready_ms` (voice channel
ready) and `answer_to_audio_ms` (first active audio sent to the trunk).
Both durations start at the SIP answer. They exclude downstream network
and handset delays.

After an approved WhatsApp or SIP call, the originating conversation gets
the full dialogue in the `transcript` field of its `call_ended` report. Each
entry has a `speaker` (`phone_agent` or `recipient`) and `text`. The entries
follow the order in which the speech provider finalized them. For a separate
speech recognition and synthesis pipeline, the agent's side comes from text
sent for speech. Drafts, internal instructions and tool arguments are excluded.
The report can be saved in conversation history and sent to the conversation
model. Consider this when choosing whom to call.

For follow-up questions, the same agent can retrieve the report with
`telephony_get_call_status` and the original `call_id` during this session.
The short `reply` stays within the 4,096-byte tool receipt limit. That limit
does not apply to `transcript`. Review the full exchange to interpret short
answers, corrections and goodbyes. Only the recipient's own words count as
evidence. The optional `availability` and `callback_request` quotes can be
empty even when the dialogue includes an answer. A callback request never
schedules a call on its own.

The first finish request ends the call after a short playback drain. An
explicit WhatsApp `telephony_hangup` stops playback immediately. The app
checks optional quotes against final transcripts after disconnection.
An unverifiable quote is omitted and cannot keep the line open.

On SIP and WhatsApp, the GPT-Live phone agent delegates hangup to its
own call controls. If it says a clear French or English goodbye such as
“Merci, au revoir.” after hearing the recipient and omits the tool call,
Assistant waits one second after the final transcript before ending the
line. A correction or continued conversation cancels the pending hangup.
Silence or “thank you” alone does not trigger it. The log records
`Phone hangup requested (spoken_goodbye)` when this fallback runs. The
phone's GPT-Live session closes separately from the original conversation,
which stays available to receive the report.

For a connected WhatsApp call, the provider waits up to two seconds after
local hangup for a matching acknowledgment. `hangup_status=acknowledged`
confirms that WhatsApp acknowledged the signal. The app cannot verify the
remote phone's screen. If the acknowledgment is missing or reports an
error, Assistant warns the owner and includes `hangup_warning` alongside
the conversation in the call report.

One call can run at a time in that session, with 30 seconds to answer.
**Maximum call duration** limits the connected call to 120 seconds by
default, adjustable from 15 to 3,600 seconds. Ending the session stops
the call. Joined calls and background tasks cannot initiate calls.

## Optional features

| Extra | What it adds |
| --- | --- |
| `anthropic` | Claude, as the Voice Channel LLM |
| `sip` | Outbound calls via SIP with G.722 and G.711 audio |
| `openai` | OpenAI Realtime, OpenAI GPT-Live, xAI Grok, the OpenAI LLM, and local vLLM / Ollama |
| `gemini` | Gemini Live and the Gemini LLM |
| `native-realtime` | [Gemini Live 1, Duplex 1 and Fish Audio](#gemini-live-1-duplex-1-and-fish-audio) |
| `deepgram` | Deepgram Voice Agent, transcription and dictation |
| `elevenlabs` | ElevenLabs Conversational AI and TTS |
| `gradium` | Gradium STT and TTS |
| `azure-speech` | Microsoft Foundry speech: Azure MAI-Transcribe (STT) and Azure Speech TTS with MAI-Voice |
| `meta-stt` | Meta's Muse Voice Transcribe (STT) |
| `typesafe` | TypeSafe's Jev, one of the classifiers that decide when the Voice Channel assistant speaks |
| `mlx-audio` | [Local Cohere transcription](#mlx-audio-setup) on Apple silicon with macOS 26 or newer. Install the speech runtime from Components. |
| `local-voice` | Offline speech: sherpa-onnx STT, VAD, speaker diarization |
| `llamacpp` | llama.cpp, a local GGUF model. RoomKit can fetch `llama-server` and the model at first use. |
| `uzu` | Embedded Uzu for Mirai models on Apple Silicon with macOS 27 or newer. |
| `dictation` | Global-hotkey dictation (implies `local-voice`) |
| `wakeword` | Wake word detection: `local-voice` for Kroko, `roomkit-providers` for TinyASR |
| `mcp-apps` | Embedded MCP App web UIs, notification sounds, audio preview |
| `camera` | Camera capture and review for image attachments |
| `telemetry` | OpenTelemetry / OTLP trace export |
| `qwen3-tts` | Qwen3-TTS voice cloning — see the note below |
| `phonon` | Gradium Phonon, local French and English speech on the CPU, included in `all` |
| `pocket-tts` | Kyutai's Pocket TTS: local, CPU-friendly, seven languages, voice cloning from a clip |
| `vui` | Vui Nano (fluxions.ai): local, English, an NVIDIA GPU, Python 3.12 only; replies generated inside the conversation, your voice included |
| `smart-turn` | Smart Turn detector for the Voice Channel (end-of-turn from the audio) |
| `cloud` | All eight cloud backends at once (`anthropic` to `typesafe`) |
| `all` | Everything above except `qwen3-tts`, `pocket-tts`, `vui` and `smart-turn` |

```bash
pip install 'roomkit-assistant[gemini,local-voice]'   # pick what you need
pip install 'roomkit-assistant[all]'                  # or take the lot
```

A plain `pip install roomkit-assistant` installs the core only, with no AI backend.

`qwen3-tts` and `smart-turn` **cannot be installed together** — they pin conflicting
`transformers` versions (qwen-tts `4.57.3`, Smart Turn `>=5.5`): pick at most one.
`qwen3-tts`, `pocket-tts` and `vui` also pull torch, several GB (Pocket TTS and Vui take
the CUDA build on Linux). The desktop binaries include Smart Turn and exclude
the three optional voices. `vui` requires Python 3.12.

**Qwen3-TTS** is an optional Python install. Its current dependencies have
[open security advisories](docs/release-0.6.0.md#qwen3-tts-follow-up).

To see what the current install carries and what completes it:

```bash
roomkit-assistant --doctor
```

The app never fails silently on a missing backend: unavailable providers are
marked in Settings, and starting a session with one says so in the chat. In a pip,
pipx or uv tool install, **Settings → Models & components → Components** installs them (as does the
Install button next to a provider marked "not installed", or in the chat); in a
source checkout it gives the `uv sync --inexact --extra …` command to run.

### GPU acceleration (optional)

Local STT models can run on GPU for faster inference. The inference device can be selected in Settings > Audio & voice > Devices & processing.

**NVIDIA CUDA** (Linux):

Requires cuDNN 9 and the sherpa-onnx CUDA wheel:

```bash
# Install cuDNN 9
sudo apt-get install cudnn9-cuda-12

# Install the CUDA wheel of the locked sherpa-onnx version (after uv sync)
uv pip install "sherpa-onnx==2.0.4+cuda12.cudnn9" \
    -f https://k2-fsa.github.io/sherpa/onnx/cuda.html
```

Match the version to what `uv pip show sherpa-onnx` reports (2.0.4 in the current
lock). Since 1.13 the CPU build keeps its native libraries in a separate
`sherpa-onnx-core` package, at the same paths the self-contained CUDA wheel
writes, so a CUDA wheel of another version mixes two builds' libraries.

> **Note:** `uv sync` and `uv run` will reinstall the CPU wheel from PyPI. Use `uv run --no-sync` to preserve the CUDA wheel, or reinstall after syncing.

**CoreML** (macOS): Available automatically with the standard sherpa-onnx package.

## Usage

1. Open **Conversations** with the top-left icon, then click **Settings** at the bottom
2. Add your provider's API key in **Providers & keys**, or configure a local model.
   For text and images, select your LLM under **Conversation → Voice Channel → Think · LLM**;
   for Live, choose **Realtime** or your **Voice Channel** pipeline
3. Click **Done** to save and return directly to your conversation. **Esc** and
   the window close button also save your changes and keep the conversation list
   open. Theme changes apply immediately.
4. Type a message and press **Enter** or the send arrow. **Shift+Enter** adds a line;
   the input grows to eight visual lines, then scrolls. Use **+** to choose images or
   take a photo, paste a copied image, or drop image files into the input. Review up to
   four attachments and send with or without text. Image understanding needs a model
   that supports vision
5. With an empty draft, press the **Live waveform icon** to start talking. The red
   hang-up icon ends Live while keeping the conversation on screen

The compact home has one input row: **+** for images and camera photos, text, a dictation
microphone, and the Live icon. Configure a chat model to send text and images. Click the
small microphone to dictate with the provider and language in **Settings → Dictation**;
click it again to finish. The transcription is inserted at the cursor for review before
sending. The cross cancels dictation and keeps the existing draft and images. This works
independently of the global dictation shortcut and needs no clipboard or Accessibility
access. Missing speech configuration is explained in the microphone tooltip.

During Live, the microphone and hang-up controls stay below the transcript.
The violet waveform follows voice activity; muting the microphone keeps playback
audible. The **information icon** opens a sliding panel with active models by role and voice,
personality, tools, skills and reported usage. Search tools and skills by name or
description, then expand an entry to read it. Usage updates while the panel is open;
the conversation continues. Close it with Escape, the cross or **Back to conversation**.
Settings is available in the conversation panel once the session ends.
Home, startup and conversation share the same background. Startup progress appears
in the conversation area with Cancel below it; speaking decisions stay in the logs.

Click the **full-screen icon** in the upper-right corner or press **F11** to open
**Assistant mode**. The clock, day and night landscapes and shortcuts work offline.
The center button starts or ends Live. Hover over the microphone to see its status
and the wake phrase while its listener is running. During Live, click the microphone
to mute or unmute your input to the assistant.

During Live, your words appear as RoomKit hears them. The screen shows when
RoomKit is thinking or using a tool, then reveals its reply at the same pace as
**Chat**. After a few seconds the captions clear and Live keeps listening.

Task cards appear as work starts. Swipe, drag, scroll or use the left and right
arrow keys to browse them. Select the main card for details or to review a request.
Tap the clock to hide captions, cards and shortcuts on a shared screen. Tap again to
restore them. Finished task cards leave the screen after 30 seconds. Written results
remain in **Activity**. Cards marked **Live only** open the chat and disappear
when Live ends.

Ask “Show the music card” to put playback controls alongside your tasks. The card
stays after Live ends. Click **×** to hide it without stopping playback.
On macOS, RoomKit can follow Spotify and Music while the card is visible.
Other players can supply track details through the assistant and use system media keys.

Ask “Set a five-minute timer for tea.” Each RoomKit timer gets a countdown
card. Pause, resume or cancel it by voice or on the card. Timers continue
after Live ends while the app stays open.

Try “What's the forecast for Montréal?” followed by “And tomorrow?” The
assistant updates the same card with the selected day's forecast. The arrows **inside**
a card browse its pages. Swipe to move between cards. Ask for a shopping list
to check off items locally, or a recipe to follow one step at a time.

[Other assistant cards](docs/features.md#temporary-assistant-cards) include
world time, conversions, directions, search results, camera photos, screenshots,
generated images and summaries from connected calendar, reminder and home services.

Open **Chat**, **History** or **Activity** beside the clock. Click the landscape to return home.
Press **Esc** on the home screen or **F11** to restore the compact window.
Switching views keeps your draft, conversation and Live session.

The **top-left history icon** opens a sliding panel with **Recent** (the 30 most recently
active conversations), search across all conversation titles, and **New conversation**.
Titles start with your first message, then the configured text model summarizes the
subject when available. Use **⋯ → Rename** or **F2** to choose your own title.
**⋯ → Delete…** removes a conversation and its locally saved content after confirmation.
Hanging up keeps the transcript on screen. Open a saved
conversation to read it, then press Live to continue that thread; the microphone stays
off while browsing. End Live before switching conversations. Earlier shared history
appears as **Earlier history**. With **Remember conversations** off, new exchanges
remain available only until the application closes.

Search Settings with **Ctrl/Cmd+K** or **Ctrl/Cmd+F**. Results open the matching
page and focus its control; Escape clears the search.

**Conversation** uses two large cards to choose **Realtime** or **Voice Channel**.
The Voice Channel overview shows the selected transcription, reasoning and speech
providers, with detailed controls below. Arrow keys switch between the mode cards;
pending settings remain intact when switching modes or themes.

**Models & components** contains **Local models**, **LLMs** and **Components**.
Use the first tab for speech and audio models and the last one to check installed
components. Downloads continue when you close Settings and keep Assistant running.

Under **LLMs → Discover**, search Hugging Face for a GGUF file to run with llama.cpp,
or choose a Mirai checkpoint for Uzu. **Downloads** shows progress and lets you cancel
and resume transfers. Open **Installed → Use for…** to choose a model for text chat,
Voice Channel, written tasks and automations, or voice delegation. The menu shows
which other roles inherit that choice. Downloading alone leaves every role unchanged.

Uzu requires an installed model before the first message. It shares the Mirai weights
with other apps and keeps conversation caches in memory. Set `ROOMKIT_UZU_CACHE` to
choose a separate cache. If the old `models/mirai` layout is present, Assistant stops
before Uzu can remove it. On Linux, Uzu requires a custom Vulkan-enabled build
and Vulkan 1.3.

On Apple silicon with macOS 27 or later, the published `roomkit-providers`
package includes Uzu and Mirai model management. From a source checkout,
run `uv run --locked --extra all python -m roomkit_assistant`.

**Tools & Skills** groups **General**, **Built-in tools**, **MCP servers**,
**CLI tools** and **Skills**. Use **General → Tool search** to choose when the
model looks up tools. Expand **Advanced settings** to adjust the thresholds.

**Integrations** groups **Accounts**, **Communications**, **ACP agents**
and **Event sources**.
In **Accounts**, connect [Google](docs/features.md#google-account-and-workspace)
with a Desktop OAuth client or [Microsoft](docs/features.md#microsoft-account-and-graph)
with a public application ID. You can keep both accounts connected. All
services start off.
Search each list by name, use **Manage** on an entry to edit it, or add a new one. Skills shows installed
skills with a **Browse skills.sh** button at the top and a **Manage sources** link for
folders/repositories. MCP and CLI editors keep
environment variables and other advanced options in a disclosure below the main fields.
Open **MCP servers → [Discover](docs/features.md#discovering-mcp-servers)** to
browse RoomKit picks offline. **Search registry** sends your query to the
[official MCP Registry](https://modelcontextprotocol.io/registry/about).
Review the provider address or bundle before adding it. New discoveries start
disabled, with skills and server instructions off. Configure access and turn on
**Enable server** only for providers you trust. **My servers** also lets you
add a server manually or [install a local `.mcpb` file](docs/features.md#installing-an-mcp-bundle).

To ask which devices are on your home network, turn on **Settings →
Tools & Skills → Built-in tools → Local network → Allow network tools**. This lets
your conversation model receive device names, addresses, models and
services. Use it only on trusted networks. Device automations have their
own sharing options.

Open the conversation sidebar and choose **Automations → New automation**
to make a rule. For example, choose **A download finishes**, turn on **PDFs
only**, then select **Keep in Activity**. The next PDF appears under
**Activity → Events**. Select **Draft question** to review a question in
chat, **Edit rule** to change what happens next time, or **Dismiss**.
The inbox shows up to 100 recent events. Watch alerts and their read status
stay with the saved checks across restarts. File, device and reminder
events clear when you quit. The compact window shows the result in place.
In full screen, **View details** opens Activity over the home screen.
Close it with **×** or **Esc** to return to your card.
Ask “What's new since yesterday?” to review saved alerts.

[Daily watches](docs/features.md#try-a-news-deal-or-event-watch) can find new
articles, offers and events on approved sites. A [morning briefing](docs/features.md#try-a-morning-briefing)
combines optional calendar, weather and news sections.

To install the optional skills, find your version on the
[Releases page](https://github.com/roomkit-live/roomkit-assistant/releases)
and extract `roomkit-assistant-skills.zip` to a folder you plan to keep.
In **Settings → Tools & Skills → Skills**, choose **+ Add skill source → Local folder**.
Select the extracted `skills` folder and choose **Add source**. Enable the skills
you want and review each schedule before it runs. Checks run while Assistant
is open. See [the price alert example](docs/features.md#try-a-price-alert-with-a-local-skill).

**Activity → Agent tasks → New task** and written automations use
the Text chat model by default. To pick a separate model for both, open
**Settings → Conversation → Tasks**. The choice applies to future runs of
existing rules too. The **Agent tasks** badge counts unread updates.

Under **Run a task → New conversation → Format**, keep **Text** for a
silent answer. **Audio · Start Live** opens the microphone and starts a
conversation about the event. **Audio · Announce result** runs a written
task first, then opens Live to summarize the result. Set quiet hours
(22:00–08:00 local time by default) and automatic hangup in **Settings →
Wake Word**. [How voice automations work](docs/features.md#voice-automations)

**Settings → Integrations → Event sources** edits these same rules.
In **Event sources**, choose how to handle finished downloads or files added to
a folder. For example, turn on **Watch downloads** and **PDFs only**, select
**Save and notify**, then pick a saved conversation. With the app running in
the tray, a new PDF gets a desktop notification and a silent entry in that
conversation. The file stays where it is. [Delivery options](docs/features.md#event-sources-settings--integrations--event-sources)

The same tab lets you opt in to new device notices and set reminders.
Enable **Include returning devices** to run the same automation when a
device comes back after a detected departure. Under **Local network**,
**Check for departures after** sets how much silence starts the checks
(10 seconds, 1 minute by default, or 5 minutes).
[How to test a return](docs/features.md#new-network-devices)
For help identifying a device, select **Run a task** and share its make,
model and advertised services. **Activity** shows the available clues.

For a scheduled reminder, use `0 8 * * 1-5` in `America/Toronto` to add a silent reminder
to a chosen conversation every weekday morning. Both features work while
the app is running, including in the tray.

**Desktop context** on macOS is off by default. In **Settings → Tools & Skills → Built-in tools → Desktop context**,
turn on **Share desktop context** and choose apps from **Add an app…** or enter their
bundle IDs. For example, add iTerm2 and Chrome, enter `google.com, www.google.com` under
**Sites**, and enable **Browser keyboard activity**. **Terminal keyboard activity** is
a separate choice. Leave **Sites** empty to skip browser automation. Chrome, Chromium,
Edge and Brave can share exact hostnames after macOS grants Automation access.
Private windows and denied access share no site.

Start **Live** or send a first text message. Once **Stop desktop sharing** appears,
bring Google to the front, let the tab settle, type, then return to iTerm2.
Ask “Where was I typing?” The assistant can distinguish your current app from
the last shared keyboard activity within two minutes. It cannot tell what you typed,
which field received it or whether you submitted a search. Brief transitions can be missed.

Text and Voice Channel include the current observation in the next model request.
Realtime can call `get_desktop_context` when needed if **Read context in Realtime** is on.
Changes alone never start a reply. The selected model, including a cloud provider, can
receive this information. The assistant keeps no event log of desktop context. A reply
that mentions a site can still appear in conversation history. Screen capture, window
titles and clipboard access are separate tools with their own switches.

Sharing continues between text messages. **Stop desktop sharing** clears local observations
and stops the source for the rest of the session. Ending the session also clears them.
Turn sharing off in Settings to disable it for future sessions. Joined calls and
background tasks receive no desktop context.

To ask for a written result by voice, turn on **Remember conversations** and
**Work in the background** under **Conversation → Voice setup → Voice Channel → Agent**.
Try “Summarize the decisions from this conversation and leave the result here after
I hang up.” Once the assistant confirms the written task, you can end Live and
switch conversations. Keep the app running. Follow or stop the task in
**Activity → Agent tasks**. Its answer goes back to the original conversation.
Work that needs live MCP or CLI tools or a spoken reply ends with the voice session.

In **ACP agents**, add a project name, its local folder and its coding agent. Install and
configure `roomkit-code` for the project (use `/setup` in RoomKit Code), or select **Codex** or **Claude Code** and click **Install adapter**.
The dialog detects existing adapters. If Node.js and npm are missing, **Get Node.js…**
opens the download page. After installing Node.js, return to the project to install the
adapter. RoomKit shares it across your projects for that agent.

When an agent needs you to sign in, the project shows the ways it offers. Codex signs in
to ChatGPT in your browser. Claude Code opens your terminal, as do the RoomKit Code
versions with `--setup`. The project shows the command first and checks the connection
again once you finish. If RoomKit finds no terminal, or Claude Code runs on Windows,
sign in with the agent's own command, then click **Test connection**. A
coding task whose agent is signed out says so and names this page.

The Codex adapter includes its own Codex CLI. If a model works in your terminal
but a coding task reports it as unsupported, check **ACP agents**. When a project
shows **Update available**, open **Manage** and click **Update adapter**. RoomKit
compares installed npm adapters with the versions tested for this release. It
installs the update in its own folder, leaves your global installation alone and
rechecks the connection. Start a new conversation once pending tasks finish.

Model and reasoning effort choices load automatically once you install the agent
and set the working folder. Choose a model to refresh its effort levels, then **Save**. Use
**Test connection** to retry if the agent is unavailable. The next conversation uses these settings
when it delegates a task. **Agent default** follows the agent’s own configuration.
Choose **Mode** per project. RoomKit Code offers **Ask** for approval before actions,
**Plan** for exploration and **YOLO** to run tools without routine approvals.
Other adapters list the modes they support. Codex exposes **Access mode** and
**Collaboration** separately, so you can choose Plan with the access level you want.
For RoomKit Code versions that manage the model in their own settings, **Choose model
in RoomKit Code…** opens the workspace. Under **Settings → Agents**, select the profile
and save its model, or use **/agents → Change model** in the terminal. In a text
or voice conversation, ask the assistant to delegate a task for that project. Permission
requests show the action, with the full command or details available before you choose
**Deny** or **Allow once**.
Click the activity strip above the message box or open **Conversations → Activity → Agent tasks**
to follow tasks across conversations during this app session. Select a task to see its
model at startup and latest reported action, review a pending request or read its result. You can also ask
the assistant to cancel a task.
In an open conversation, the assistant summarizes the findings in chat or by voice.
The full report is available in **Activity → Agent tasks**. Work continues after hangup while the
app stays open. When you return to the original conversation, you can ask about the result.

Ask “How far has the developer got?” or “What is waiting for my approval?” in
the conversation that owns the task. In text or Live, **Task progress** checks
coding projects, background work, manual tasks and automations on request.
It can report the last five tool actions, current tools, pending coding approvals,
the latest progress message and the current step of a shared plan. An agent
may work silently between updates. Checking progress sends it no new request.

The app keeps these summaries in memory for running tasks and up to 50 recent
finishes across conversations. Each check returns up to 10 tasks from the
current conversation, with active tasks first. You can turn the tool off in
**Settings → Tools & Skills → Built-in tools → Conversation**. It is unavailable when
joining a call.

While a task is running, ask in the same conversation, “Tell the developer to
add controller support too.” In text or Live, **Update a running task** sends
one instruction to the selected task. RoomKit queues it for the next step.
Coding agents such as Codex and Claude Code can confirm receipt when their
connector supports steering. Receipt does not guarantee the change is complete.
This tool never restarts a finished task or grants a pending approval. You can
disable it separately in **Settings → Tools & Skills → Built-in tools → Conversation**.

For an SSE or streamable HTTP server, select **Authentication** explicitly:

| Method | What to enter |
| --- | --- |
| None | No Authorization header |
| API token (Bearer) | Your token; the Bearer prefix is added automatically |
| API key (raw Authorization) | The exact value the server expects in Authorization |
| Username & password (Basic) | Separate username and password fields |
| OAuth 2.0 | Connect through the browser; optional client details under Advanced options |

Tokens and passwords are masked. Additional headers, such as `X-Workspace`, belong
under **Advanced options**; every header value uses the existing secret store.
Older `Authorization` headers are recognized and moved into the matching form fields.
Choosing None removes manual Authorization; OAuth manages its own authorization.

**Diagnostics** groups **Recorded audio**, **Pipeline capture** and **Telemetry**.
Filter WAV files by name or source, play them, or open either output folder. Deletion
asks you to confirm the displayed files; files outside the selection remain untouched.
Capture and trace-export changes apply to the next session. **About** includes the
installed version, a copy-version-info action, the full MIT license, the licenses of the
local models and the third-party notices.

### MLX Audio setup

Voice Channel can transcribe speech locally on Apple silicon with macOS 26
or later. Assistant includes the MLX Audio bridge. Install the speech runtime
and model separately using the steps below.

From a source checkout, start Assistant with the locked dependencies.

```bash
uv run --locked --extra all python -m roomkit_assistant
```

1. In **Settings → Models & components → Components**, install **MLX Audio
   speech recognition**. This creates a separate Python 3.12 environment
   with MLX Audio 0.6.12. To reuse an existing environment, set
   `ROOMKIT_MLX_AUDIO_PYTHON` to its absolute `bin/python` path before launch.
2. In **Models → Transcription**, download [Cohere Transcribe 2.0 Nano](https://huggingface.co/mlx-community/cohere-transcribe-2.0-nano-6bit)
   (469 MB) or [Cohere Transcribe 2.0 2B](https://huggingface.co/mlx-community/cohere-transcribe-2.0-6bit)
   (2.1 GB). Both are 6-bit MLX conversions. Assistant reuses the pinned
   snapshots in your Hugging Face cache. Deleting a model also removes that
   revision from the shared cache.
3. In **Conversation → Voice Channel → Listen · STT**, select **MLX Audio
   (local)** and your model. Set your spoken language in **General**.
   You can also download the selected model here.

**Show live previews while I speak** is shared by Cohere, offline Sherpa-ONNX
Whisper and Parakeet. Assistant keeps your previous MLX Audio preference.
Native streaming models use their own stream.

With previews enabled, RoomKit decodes the growing utterance every 600 ms
of new audio when the model can keep up. Each preview replaces the previous
one. The local voice activity detector (VAD) ends the turn and the model
reads the full utterance for the final transcript. The VAD silence delay is
a separate setting under **Devices & processing → Voice detection tuning**.
Offline models use the energy detector when no VAD model is selected.

Turn off previews for a single pass at speech end. Keep previewed turns
and all Cohere turns within 30 seconds. This setting applies to Voice
Channel conversations and phone calls. Dictation has its own settings.

#### When the assistant starts speaking

**Conversation → Voice Channel → Speak · TTS** offers
**Start speaking before the full reply is ready** for Phonon, Pocket,
Qwen3 and Gradium. It is on by default. Gradium accepts a text stream.
RoomKit sends each approved sentence to Phonon, Pocket or Qwen3 as soon as
it is ready. This includes the Rust version of Phonon. Turn the option off
to wait for the whole reply in conversations and phone calls. The engine can
still play audio in chunks.

ElevenLabs keeps its own streaming switch. Vui, Gemini and Azure MAI wait for
the complete reply.

#### Measure local voice latency without an LLM

On Apple silicon, install Cohere Nano and Phonon 40M French with the
Noémie voice. Use the isolated command above, replacing its last line with
the following command for a single French utterance in a mono 16 kHz
PCM16 WAV of up to 30 seconds.

```bash
  python scripts/voice_latency.py utterance.wav --runs 3 --silence-ms 800 600 400
```

Each run opens a new voice session and replays the file in real time with
live previews. Add `--no-previews` to measure a single final pass instead.
The script counts nonempty previews before the final transcript triggers
the same spoken reply every time. It measures from the last active input frame to the first
voiced block played by a simulated device and reports buffer underruns.
It skips silence thresholds that split the utterance. The microphone,
hardware playback and model loading time are outside the measurement.
The script leaves your settings unchanged.

Add `--stream-reply` to deliver two sentences through the voice channel.
The second sentence finishes 750 ms after the first piece of text is consumed.
A positive `voice lead` means playback began before the last words arrived.
Without this flag the benchmark calls `say()` with one complete sentence.

### Phonon local speech

On macOS 26 or later with Apple silicon and on Linux x86-64, Phonon runs
through the Rust extension in `roomkit-providers`. Other platforms use
RoomKit's `ptts` backend. Both keep your selected model and voice and reuse
the Hugging Face cache.

Open **Settings → Conversation → Voice setup → Voice Channel → Speak · TTS**.
Select **Phonon (local, CPU)**, choose **40M · French** or an English model
and click **Preview voice**. The preview uses the selected output device and
needs no microphone, transcription service, LLM or Gradium API key. Close
Settings to save. A conversation also needs **Listen · STT** and **Think · LLM**.

- **31M English** is public under Apache 2.0.
- **40M French**, **13M English**, **6.8M English** and **4.5M English** are
  [CC BY-NC 4.0](https://github.com/gradium-ai/xn-ptts#model-setup) for
  noncommercial use. Follow the license link under the model to accept its
  terms on Hugging Face. Add a read token in **Providers & keys → Hugging Face**
  or run `hf auth login`.
- **4.5M** includes nine voices. With the other models you can use the default,
  enter a catalog voice name or ID, or open a `.safetensors` voice exported by
  [Gradium Studio](https://studio.gradium.ai/).

Preview or Live fetches the selected weights on first use. To download them
ahead of time, open **Models & components → Local models → Speech & voices**.
Preview a catalog voice once online to cache its voice file too.

### Local STT dictation

1. Go to **Settings > Models & components > Local models** and download a speech-to-text model
2. Go to **Settings > Dictation**, enable dictation, choose your shortcut, and set
   **Speech recognition provider** to **Local**, then select your model
3. Press the global hotkey to record, then press it again to finish and paste

Streaming models, including Kroko, transcribe during recording. The local model loads
before recording starts and stays warm for the next dictation; batch models transcribe
after capture stops. The input microphone uses the same settings but inserts the result
into your draft instead of another app. On macOS, if automatic paste is blocked, the
transcript remains on the clipboard for manual ⌘V; check Accessibility and Automation
permissions for the app or terminal that launched it.

### Wake word

1. Go to **Settings > Wake Word** and type a French phrase with at least five
   spoken sounds. Separate phrases with commas ("Hey Nova, OK Nova"). No recording is needed.
2. Choose the **Recognizer** and download its model. Kroko (~57 MB) confuses similar phrases
   less often and is free for noncommercial use only. TinyASR (~34 MB) allows commercial use
   and needs macOS 26 or later on Apple silicon, or Linux x86-64. The download goes on if
   you close Settings
3. Switch on **Listen for the wake word**, then close Settings. Saying the phrase opens a
   session, and what you say right after it reaches the assistant. **Automatic hangup**
   ends that session after the configured quiet period and returns to listening; a
   session you start yourself stays open until you end it

The wake word stands down during a session, during dictation and while Settings
is open.

On Apple silicon with macOS 26 or later, **Cancel Mac playback echo** has
two independent switches. **Settings → Wake Word** covers standby.
**Settings → Audio & voice → Devices** covers Live and dictation, including
drafts, and skips joined calls. Both default to off. They use System Audio
Recording permission to read audio from all other apps, including calls.
The reference stays in memory on the Mac. Microphone audio sent to your
provider can still contain background sound.

The Live and dictation switch requires RoomKit's stereo playback provider.
For a checkout using the local SDK before its release, run
`uv run --no-sync --with-editable '../roomkit[sip]' python -m roomkit_assistant`.

To compare detection in quiet, with an external player and with the Mac speakers,
close the assistant and run the [wake word lab](docs/wake-word-lab.md) from a checkout.
It shows silent prompts and compares mono and stereo echo cancellation locally.

```bash
uv run --no-sync python -m roomkit_assistant.wakeword.lab --visual
```

## Documentation

- [Onboarding](docs/onboarding.md) — dev setup in under 30 minutes
- [Architecture](docs/architecture.md) — components, data flow, security model
- [Features](docs/features.md) — what the app does, workflows, limitations
- [Technical reference](docs/technical.md) — stack, patterns, testing, tech debt

## Project Structure

```
src/roomkit_assistant/
├── app.py, features.py         # Startup; optional-backend registry behind --doctor
├── engine*.py                  # Voice session: lifecycle, Voice Channel and realtime modes,
│                               #  audio pipeline, provider callbacks, tool dispatch
├── realtime_providers.py       # Realtime provider builders and per-provider audio wiring
├── live_backend.py             # What GPT-Live is told of the tools its backend holds
├── hooks.py, session_ending.py, cleanup.py                # UI events, auto-hangup, loop cleanup
├── builtin_tools.py, toolset.py, memory.py             # Built-in tools, tool grouping, conversation memory
├── mcp_*.py, url_policy.py     # MCP client, HTTP authentication, MCP Apps bridge and URL policy
├── cli_*.py, env_config.py     # CLI tools
├── skill_*.py, skills_sh_client.py                      # Agent Skills sources and skills.sh
├── stt_*.py, dictation_stream.py, hotkey.py, front_app.py, tray.py  # Composer and global dictation
├── desktop_tools.py     # roomkit-tools' desktop tools (and dictation's paste)
├── model_*.py, download_flight.py                       # Local model catalog and downloads
├── speaker_manager.py, enrollment.py                    # Speaker profiles for diarization
├── speaker_roster.py, speaker_naming.py                 # Voices Meta Muse tells apart, and their names
├── settings*.py, secret_store.py                        # QSettings + keyring
├── theme.py, icons.py, sounds.py, constants.py, aec_dump.py
├── providers/, tts/            # LLM and TTS factories (lazy registries)
├── wakeword/                   # Wake word: shared microphone, listener, typed phrase
└── widgets/                    # Main window, chat, MCP App views,
                                #  settings workspace with grouped navigation
```

Every module is described in the Architecture section of [CLAUDE.md](CLAUDE.md).

### Interface screenshots

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screenshots/settings-dark.png">
  <img src="assets/screenshots/settings-light.png" alt="Conversation settings with Realtime and Voice Channel cards, and the transcription, reasoning and speech pipeline" width="960">
</picture>

The [screenshot gallery](assets/screenshots/README.md) contains real widgets with demo
content in both themes. Regenerate it without connecting providers or opening devices:

```bash
.venv/bin/python scripts/capture_screenshots.py
```

## Building

```bash
./scripts/build_app.sh
```

The script is the reference build. It installs `--extra all` and carries the
PyInstaller flags a working bundle needs: `--collect-submodules=roomkit,roomkit_assistant`
(the backends load through string-keyed registries PyInstaller cannot follow), the
hidden imports and the native libraries. The release workflow
(`.github/workflows/build.yml`) passes the same flags, and
`tests/test_build_flags.py` fails when they differ — a bare `pyinstaller` call
produces an app without its backends. The app icon is used when present: generate
it first with `python scripts/generate_icons.py` (needs Pillow and cairosvg; use
`--force` after changing the logo). The generator also syncs the packaged icons;
macOS uses a padded version for both the Dock and the app bundle. On
macOS, the script builds a development DMG by default. For distribution,
set `CODESIGN_IDENTITY` to your Developer ID Application identity and
`APPLE_NOTARY_PROFILE` to a saved notarytool profile, or supply the Apple
credentials listed in the script. The shared packaging step validates the
privacy declarations, signs the bundle and verifies the notarization tickets
on both the app and the DMG. Without notarization the workflow keeps the
development DMG in Actions and skips publishing it to Releases and Homebrew.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Run the quality checks before opening a PR:

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy src/ && uv run pytest
```

## License

MIT License — Copyright (c) 2026 Sylvain Boily
