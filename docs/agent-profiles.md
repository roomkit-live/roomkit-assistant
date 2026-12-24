# Agent profiles

## Available today

**Settings → Agent profiles** is the shared library for [desktop chat, Live
and outgoing SIP and WhatsApp calls](../README.md#agent-profiles), as well as
[WhatsApp chats and incoming calls](../README.md#choose-a-whatsapp-agent).
The built-in **Conversation** agent follows global preferences. A custom
agent has its own display name, instructions, personality preset and allowed
tools. Each agent can follow Text chat or choose its own text model.
Live and outgoing calls can follow
Conversation or use the profile's realtime voice settings. Outgoing
instructions stay separate from the desktop prompt.

### Choosing a text model

Open **Settings → Agent profiles → Manage → Profile → Text replies**.
**Follow Text chat** shows the model inherited from **Conversation → Text chat**.
This is the default for existing and new profiles. To pin a model, choose
**Text provider** and **Text model**, then click **Done**. To customize the
built-in **Conversation** profile, duplicate it first.

For example, Matcha can use Gemini for written replies and OpenAI GPT-Live
for calls. Its text model processes desktop messages, automatic chat titles
and messages in assigned WhatsApp chats, including permitted photos and
voice note transcripts. A change can send recent conversation context to
the new provider. Review the assignment before switching providers.

The profile stores the provider name and model ID or local model reference.
Provider credentials, server addresses and advanced model options remain
shared. ChatGPT uses the signed-in account. **List ChatGPT models** queries
that account on request. The local model library shows profiles using a
downloaded GGUF or Mirai model.

If the chosen model is unavailable, RoomKit shows the configuration problem
and keeps the selection. **Permissions** checks the chosen model's image
and tool support alongside the channel's permissions. Choosing a model
grants no new permissions. Live, calls, speech recognition, audio synthesis
and the defaults for written tasks and automations keep their own settings.

### Desktop conversations

Choose the default for new conversations under **Settings → Conversation**.
To use another agent once, select it in **Conversations** before choosing
**New conversation**. The agent's ID stays with the thread even when you
rename it, switch between chat and Live or change the default. Threads
created before this feature use **Conversation**. Deleting an agent leaves
its threads readable. Start a new conversation to talk with another agent.
When available, history search only includes threads with the same agent ID.

A conversation that an automation or **New task** opens also starts with the
default agent, its tools and its memory. If that agent keeps messages
**Until app closes**, the app says why the task did not start. Choose a saved
conversation, or another default agent. If the default agent was deleted, the
task does not start either.

The [session resolver](../src/roomkit_assistant/desktop_profiles.py) uses
the selected profile at session start. A blank agent starts with no
tool grants. In **Tools**, choose individual app tools, CLI tools, local
skills, ACP projects, account services and MCP servers. **Accounts** lists
Apple Mail and the enabled Microsoft services. Each grant is bound to a
connection. Reconnecting requires a fresh grant for a custom agent.
Google Workspace stays under **MCP servers**. The MCP setting covers the server's
enabled tools, instructions and skills. **Background tasks** covers both
work during Live and written tasks that continue afterwards. Grant the
corresponding file or web tools under **Autonomy** for research.

#### Starting from a template

In **Settings → Agent profiles → New profile**, enter a name and choose
**Blank**, **Personal assistant**, **Family assistant**, **Research assistant**,
**Receptionist**, **Developer** or **WhatsApp assistant**. Review the
personality, instructions and suggested tools. You can add a saved tool set
and change individual choices before selecting **Create profile**.

The new agent opens for editing. It follows your Text chat and Conversation voice settings.
Assign it separately to a conversation, call or WhatsApp chat. The WhatsApp
template includes separate instructions for guests and groups. Creating it
leaves WhatsApp replies, call access and other chat permissions unchanged.

#### Reusable tool sets

1. Open a custom profile's **Tools → Tool sets… → Save selection**. Enter a
   name, switch off any tools to leave out and choose **Save set**.
2. On another profile, open **Tool sets… → Add to profile**. Choose a saved
   or built-in set and review the tools. Existing grants stay in place.
   Unavailable tools are skipped. Tools marked **Individual** start off each
   time you apply the set, including external integrations. Select **Add tools**
   to apply the choices in one edit. **Undo** reverses that edit.
3. To replace a set, select **Update** in **Save selection**, review the
   current profile's tools, edit the name if needed and confirm. To delete a
   saved set, choose it under **Add to profile** and select **Delete…**.

Sets store names and tool identifiers under `agent_tool_sets`. They leave
existing rules in place. Newly selected tools start with the default permissions.
Duplicate a profile to copy its detailed rules. Updating or deleting a set
leaves all profiles unchanged. Close Settings to save.

#### Choosing tools

- The shortcuts add the available tools for **Web research**, **Read documents**,
  **Timers** or **Agenda** to your current selection. Hover over a shortcut to
  see the tools it would add. **Read documents** lets the agent list folders
  and read text and PDFs within your configured folders.
- Both **Tools & Skills → Built-in tools** and the profile's **Tools** tab start with
  categories collapsed. Each heading shows the selected and total counts.
  Click a heading to open it, or choose **Expand all**. Folding a section
  leaves its settings unchanged.
- Search by name, category, built-in tool ID or discovered operation. Matches
  open automatically. Clear the search to restore the sections you had open.
  **Categories** shows a sidebar for filtering by group.
- **Add all** adds eligible choices across categories, including collapsed
  ones. With a search or filter, **Add matches** applies to the results.
  A category's **+ Add** applies only to that group. Hover to preview changes.
- File changes, calls and external integrations require individual selection.
  **Remove all** and **Remove matches** also revoke individual choices and
  unavailable entries in their scope.
- **Selected** lists grants. **Unavailable** includes disabled tools and
  previously selected integrations that have disappeared. Open **Tools & Skills** or **Integrations**
  to review global settings, then return to **Agent profiles** in the sidebar.
- **Undo** reverses one edit at a time. A shortcut or bulk change counts as one
  edit. Leaving the profile, changing the catalogue or closing Settings ends
  this undo history.

#### Conversation and Autonomy

Open a custom profile's **Tools** tab and select an app tool or CLI command.
For an account or MCP server, select the integration and expand **Tools**
beside it. Skills and ACP projects keep their own switches. Tool calls made
by the desktop agent while following a skill use the same permissions.

| Setting | Conversation | Autonomy |
| --- | --- | --- |
| **Allow** | The agent can call the tool in desktop chat and Live. | An eligible background agent can call it. |
| **Ask** | Review the arguments and approve one call in a dialog. | Review one request in **Activity** while the task waits. |
| **Deny** | The agent cannot call the tool. | Background agents cannot call it. |

Existing selections keep their conversation access. Autonomy starts at
**Deny**, including for newly discovered server tools. It can only be as
permissive as Conversation. Session-only tools stay unavailable to background
agents. Written research tasks can only use the requested read-only file or
web tools. Device and account approvals, global switches and model limits
still apply. The built-in Conversation profile follows global settings.

**Refresh tools** connects to the chosen MCP server, which can start its
configured local program. RoomKit keeps the latest list of operation names
and read-only hints locally. A failed refresh keeps the previous list.
Use **Deny all**, **Ask in chat**, **Allow in chat** or **Read only** as a
starting point. Each preset resets autonomy to **Deny**. **Read only**
allows only the current operations marked read-only by the service. Check
those claims before saving. Adjust individual rows for a custom policy.
Server instructions and published skills have separate switches.

For example, select **Deny all** on a notes server. Set its read operation
to **Allow** in both columns, its write operation to **Ask** in both, and
leave deletion denied. A new operation stays denied until you review it.

Closing Settings saves your changes. During a running session, RoomKit
checks saved restrictions again before dispatch, including after approval.
Approval requests expire after five minutes. Start a new session to pick up
newly granted tools. Scheduled searches and briefings use the separate
approval process below.

#### Scheduled skills

For a [daily search](features.md#try-a-daily-job-or-rental-digest), enable the
skill in **Tools & Skills → Skills**, then select it individually under the
agent's **Tools**. Allow **Scheduled skills**, **Search the web** and
**Read web pages** both globally and for that agent. The **Monitoring** tool
set includes both web tools. Applying a set keeps individual choices up to you.
Allow **Assistant cards** to approve changes. A [morning briefing](features.md#try-a-morning-briefing)
can use just weather or a connected calendar.

A custom profile can also run an enabled local `SKILL.md` every day.
Select the skill, **Scheduled skills** and **Assistant cards** in the profile.
Under **Autonomy**, allow only the operations the skill needs. The scheduler
supports `list`, `read`, `pdf_read`, web search, web fetch and individual MCP
operations. A server selection alone grants no operations. **Ask** waits up to
five minutes for an answer in **Activity**. A denial or timeout fails that run.
With the built-in **Conversation** profile, custom schedules can only use
instructions without tools.

The schedule uses the **Tasks** model and the agent's instructions. A review
shows the task, tools and any file folders or MCP servers. The approval covers
that version of the skill, the agent's name and instructions, and the selected
resources. If these change, restore the reviewed values or create a new schedule.
A schedule cannot run scripts from a skill, arbitrary CLI commands or skills
published directly by a server. See the [Obsidian example](../examples/obsidian-mcp/README.md).

**Permissions → Scheduled skills** shows which skills the profile can use
and how to resolve missing permissions. After saving, open **Session details**
in a new chat to check which tools the model received.

Each profile can manage only its own scheduled skills in chat
and Live. **Automations** shows them all on this device, including the agent
for each schedule. Changing the default agent leaves existing schedules with
their original agent. Older schedules saved without an agent belong to
**Conversation** and continue to follow global settings.

Removing a required skill or source, turning off **Scheduled skills** or
deleting the profile pauses affected schedules. After restoring access,
choose **Resume** in **Automations**. You can still remove a schedule there
if its agent is unavailable.

Follow-ups work the same way. Each profile sees and changes only the ones
approved in its own conversations, and reads only their alerts. Follow-ups
from earlier versions belong to **Conversation**. Turning off **Follow-ups**
or **Read web pages** for a profile pauses its follow-ups only. Their agent
appears under **Details** in **Automations**.

### Limiting history

Open **Settings → Agent profiles → Manage → Memory**. Each custom profile
can limit what RoomKit keeps for follow-ups. The built-in **Conversation**
agent follows **Privacy & memory**. Existing profiles keep the defaults below.

| Conversation | Default | Other choices |
| --- | --- | --- |
| Desktop Chat and Live | **Follow Privacy settings** uses the app's conversation memory setting. | **Until app closes** keeps new messages in this session and disables history search. |
| WhatsApp verified owner | **Follow private chat** keeps up to 12 exchanges. Restoring them across restarts requires **Remember private chat** on that account. | **Current session** keeps them while the listener runs. **No history** starts each message or call fresh. |
| WhatsApp guests | **Current session** keeps up to six exchanges per guest, including their own calls. | **No history** starts each message or call fresh. |
| WhatsApp groups | **Follow each group** keeps up to 12 messages exchanged with the assistant, or 20 recent messages if the group allows discussion context. | **AI exchanges only** excludes other discussion. **No history** uses only the current request. |

For example, Matcha can remember your private conversation across restarts,
start fresh for every guest request and only follow exchanges addressed to
Matcha in a family group. To do this, enable **Remember private chat** on
your verified chat. Choose **Follow private chat**, **No history** for
guests and **AI exchanges only** for groups. Check **Recent context** and
**Save history** in **Permissions**, then choose **Done**.

- **Desktop** keeps earlier saved conversations available to open. If you
  continue one with saving off, new turns stay temporary for that thread
  even if you enable saving again. Start a new conversation to save again.
- **WhatsApp** keeps each account, guest and group separate. Guest and
  group history stays in memory only. A call can follow the conversation
  until hangup even with **No history**. Changing a profile can interrupt
  an active call and clears temporary context when the listener restarts.
- **Saved owner history** stays encrypted and untouched while the profile
  limits it. Restoring **Follow private chat** can bring that earlier
  context back. To erase it, choose **Clear memory…** in the owner's
  [WhatsApp settings](../README.md#chat-privately-from-whatsapp).

These controls apply to RoomKit conversation history. They leave session
recording, automation logs, WhatsApp's own messages and the model provider's
data handling unchanged.

### Effective permissions

Open **Settings → Agent profiles → Manage → Permissions**. The table compares
desktop **Chat** and **Live** with the WhatsApp owner, guests and groups
assigned to this agent. It includes unsaved changes. Select a cell with the
mouse or arrow keys to see the reason and, when available, a shortcut to
the relevant setting. Return through **Agent profiles** in the sidebar to
check the effect before choosing **Done**.

| Result | Meaning |
| --- | --- |
| Allowed | The current settings permit this use. Service availability and any device or user approvals still apply. |
| Off | A setting, missing dependency or model restriction blocks this use. |
| Check | Availability depends on the session, such as connecting to an MCP server. |
| — | The channel does not offer this capability. |

Choose a masked guest or a group above the table. **Default** means the
guest inherits the account's guest agent. **New guests** shows the text-only
starting permissions after approval. A group is identified by its position,
account role and local assistant name. If the group list hasn't been loaded,
choose **Load groups** in WhatsApp settings to locate it.

For example, select **Web search** under **Guest**. If the guest's switch
is off, **Guest permissions** opens that guest on the correct account.
If the agent lacks the tool, **Agent tools** opens the filtered selection.
**Search during calls** is separate because calls can use a different model.
**Text during calls** can only send details to the current caller. Outgoing
calls follow the separate call controls in **Communications**.

The preview checks local configuration. It doesn't contact a chat, open a
provider session, fetch a group list or run a tool.

### Storage and outgoing calls

The [library](../src/roomkit_assistant/agent_profiles.py) stores a versioned
list under `agent_profiles`. Each entry has a stable ID and a revision.
[The phone adapter](../src/roomkit_assistant/phone_profiles.py) imports
`phone_profiles` and `phone_instructions` once. It maps the old
`phone_profile` name to the separate `phone_profile_id` setting. Renaming
preserves assignments. If the selected agent is missing, calls require an
explicit replacement. Invalid legacy data stays untouched.

[The editor](../src/roomkit_assistant/widgets/settings/agent_profiles.py)
and [the call picker](../src/roomkit_assistant/widgets/settings/phone_profiles.py)
share pending edits in Settings. The one-call override in the approval
dialog leaves the saved selection unchanged. The library stores no line
credentials, call permissions or conversation history.

## Managing assignments

Open **Settings → Agent profiles → Manage → Used in**. The two defaults are
independent. **Use this agent** assigns the open profile to new desktop
conversations or outgoing calls. Use the dropdown to switch back to
**Conversation** or to choose another agent. Existing desktop threads keep
their profile and each outgoing call still requires approval.

For a custom profile, **This agent** shows its WhatsApp assignments across
both accounts. Choose **All chats** to include other approved chats and
the guest default. Search by agent, group or the last four digits of a
guest's identifier. Choose the agent directly on a row. **Open** takes you
to the corresponding permission settings.

- **Verified owner** controls private messages and permitted incoming calls.
  Changing the owner's agent clears saved private chat memory on save.
- **Guest default** applies to new approvals and the indicated number of
  guests who follow it. For an individual guest, **Default** follows future
  changes, selecting an agent pins that choice, and **WhatsApp settings**
  uses the local configuration independently of the guest default.
- **Groups** show the account, group number and local assistant name.
  To identify a group by its actual title, choose **Open → Load groups**
  and return to **Agent profiles**. Titles stay in the open Settings window.

**Used in** and **Communications** share edits. Close Settings to save.
Reassignment leaves approvals, local instructions, triggers and permission
switches intact. The new agent can have a different model and tools. Review
**Permissions** before closing Settings. To remove an agent, reassign its
defaults and WhatsApp uses first.

### WhatsApp assignments

WhatsApp stores an agent ID in each account-bound owner chat, guest policy
and approved group. A guest can inherit the guest default, select a profile
or explicitly keep local settings. The [resolver](../src/roomkit_assistant/whatsapp_agents.py)
runs after identity and access checks. A selected private profile can narrow
web search and texting during calls. It never grants media or call access.
Voice notes retain Conversation's transcription and synthesis settings.

Owner instructions and custom personalities stay private. Groups and guests
receive the profile's shared WhatsApp instructions and a standard preset.
A group keeps its local name, trigger and instructions. **Used in** and
**Permissions** include guests who inherit the default for their account.

The listener checks referenced profiles along with account grants. A changed
assignment or profile invalidates the old session, including calls. Private
owner memory includes the agent ID in its scope, retaining the previous
format for unassigned chats. Changing agents removes the previous snapshot.
Welcomes remain keyed by approval and identity alone.

## Further design goals

## The profile page

List profiles by name with a short description and the number of places using
each one. Offer **New**, **Duplicate** and **Edit**. A duplicate starts with
no assignments. Keep related settings together in the editor.

| Section | What the owner manages |
| --- | --- |
| Identity | Library label, public assistant name, instructions and a personality preset. Keep private owner instructions separate. |
| Models and voice | Follow the corresponding Conversation settings or choose supported overrides for text and voice. Show which service will process each format. Keep credentials in Providers & keys. |
| Tools | Select which tools this agent may use. Explain global switches and restrictions in the selected context. Newly installed tools require review. |
| Memory | Limit history separately for the desktop, the verified owner, guests and groups. |
| Used in | Show assignments, preview the effect of edits and open the corresponding settings. Mask guest identifiers. Offer reassignment before deletion. |

Keep one editor. A channel shows an **Agent profile** picker, a short summary
of effective capabilities and a **Manage profiles** link. Return to the same
account, guest, group or call settings after editing, preserving unsaved
changes. The profile preview should answer questions such as “Why can
Matcha search on my desktop but not during this guest's call?”

## What stays with each use

| Use | Profile selection | Local settings and boundaries |
| --- | --- | --- |
| Desktop chat and voice | A default for personal conversations, with an optional choice when starting a new one | Conversation keeps the base text and voice configuration. Privacy & memory governs retention. |
| Outgoing SIP and WhatsApp calls | Keep the existing Phone agent default and the one-call choice at approval | Communications keeps the line, destination, approval, call controls and duration. The call gets a separate mission and session. |
| WhatsApp owner chat | Choose per dedicated account | Verification, private media, calls, alerts and saved memory remain account decisions. |
| WhatsApp guests | Choose a guest default per account and allow an override per approved guest | New approvals start with text only. Each guest keeps individual permissions for media, replies, calls, texts during calls and search. |
| WhatsApp groups | Choose per approved group | The group keeps its local instructions, audience, name trigger, mentions, reply rules and context settings. |

A WhatsApp private chat uses the same agent for messages, voice notes and
incoming audio calls. An outgoing call made on the owner's behalf uses
the outgoing call selection. A change to a profile's public name must not
silently change a group's trigger. Future channels can use the same library
after their own authorization rules are defined.

## Permissions and history

Resolve the authenticated account, role and conversation before selecting
an agent. An explicit local selection takes precedence over its own default.
Keep existing behavior for unassigned contexts. If an explicitly selected
profile is missing or invalid, pause that use and show how to fix it.
Guests cannot change the selection through a message.

Only offer tools allowed by the profile, global settings, channel, role,
local permissions and provider. Check those limits again at invocation and
before delivery. Apply restrictions immediately and stop affected work.
Review any expansion of access before it takes effect. A guest can never
gain desktop tools through a shared agent. The host binds a text sent
during a call to the current caller.

A profile contains no messages, credentials or approvals. Scope history by
channel, account, approval, conversation and profile. Keep outgoing missions
isolated. Within one WhatsApp guest conversation, calls and messages can
share recent turns in memory. Owner storage stays opt-in. Switching profiles
starts a fresh context. Unlinking invalidates that account's assignments.

## Rollout and compatibility checks

1. **Outgoing calls are connected.** Keep migration, rename, approval and
   one-call override tests as the compatibility baseline.
2. **Desktop chat and Live are connected.** Check session reuse, legacy
   history, thread selection, tool enforcement and the separate outgoing
   agent when changing the library.
3. **WhatsApp is connected.** Preserve existing names, group triggers, permissions
   and approvals. Test two accounts using the same profile, a guest override,
   a missing profile and revocation during a call. Verify that changing a
   profile never sends a second welcome or shares history across chats.
