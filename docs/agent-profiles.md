# Agent profiles

## Available today

**Settings → Agent profiles** is the shared library in Workspace.
[Outgoing SIP and WhatsApp calls](../README.md#agent-profiles) are its first
use. Create a profile, manage its voice and outgoing instructions, or
duplicate it without changing the default. A profile can follow Conversation
or select a realtime provider, model and voice. The built-in Conversation
entry always follows the current settings.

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

## Proposed expansion across Assistant

The following design covers later phases. Desktop conversations, WhatsApp
chats, groups and incoming calls still use their existing settings.

For example, use **Matcha** for desktop chat, voice and WhatsApp. Let one
guest call Matcha to look up a restaurant and receive its address by text.
Give another guest written replies only. Select **Reception** for outgoing
calls and switch to Matcha for one call at approval time. That choice leaves
both defaults untouched.

## The profile page

List profiles by name with a short description and the number of places using
each one. Offer **New**, **Duplicate** and **Edit**. A duplicate starts with
no assignments. The editor has four sections.

| Section | What the owner manages |
| --- | --- |
| Identity | Library label, public assistant name, instructions and a personality preset. Keep private owner instructions separate. |
| Models and voice | Follow the corresponding Conversation settings or choose supported overrides for text and voice. Show which service will process each format. Keep credentials in Providers & keys. |
| Tools | Select which tools this agent may use. Explain global switches and restrictions in the selected context. Newly installed tools require review. |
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
2. **Connect desktop chat and voice.** Reuse personality presets. Let owners
   preview a profile with the current tool settings. Verify that existing
   conversations retain their behavior and that a profile edit cannot
   expose personal instructions to other people.
3. **Connect WhatsApp.** Preserve existing names, group triggers, permissions
   and approvals. Test two accounts using the same profile, a guest override,
   a missing profile and revocation during a call. Verify that changing a
   profile never sends a second welcome or shares history across chats.
