# Agent profiles

Design proposal for a later release. WhatsApp guest permissions work today
without profiles.

## Choosing an assistant

Create a profile once under **Settings → Agents**. Choose it for a private
owner conversation, an approved guest or a group. The same selection covers
chat, voice notes and live calls wherever the channel supports them. Keep
the current configuration as the default until the owner chooses a profile.

For example, Matcha could help a guest find a restaurant and send the address
during a call. Another guest could use the same Matcha profile for written
questions only. Changing the first guest's options would leave the second
guest's chat untouched.

| Decision | Where it belongs | Example |
| --- | --- | --- |
| How the assistant responds | A reusable profile with a stable ID, revision, name, instructions, tone and tool allowlist | Matcha answers in the caller's language and may search public sources. |
| Who can interact and how | The conversation on a specific linked account, with its own approval, profile choice and permissions | One approved guest can call and request a follow-up text. |
| Which actions can run | RoomKit checks global tool settings, channel and role restrictions, provider support and current consent | Search stays unavailable when disabled globally. A call text can only reach the caller. |

## What the owner sees

- Preview enabled actions before saving. Show why an action is unavailable
  and where to change it. Show the same capabilities in welcome messages.
- List the conversations using a profile. Preview the effect of changing it
  and require review before extending any conversation's access. Apply
  restrictions immediately. Allow duplicating a profile for one exception.
- Keep access requests and approval on the account. A guest cannot select
  an agent or gain tools by requesting one in a message.

## Enforcement and history

Resolve the authenticated account and conversation first. Intersect the
profile's allowed tools with the channel, role, conversation, global and
provider limits. Use the result both to describe tools to the model and
to authorize each invocation. Bind the destination outside the model.
Recheck permission when work resumes and before delivery. Stop affected
work when permission is revoked. A missing or deleted selected profile
pauses the affected conversation until the owner makes a new choice.

Keep credentials and private owner instructions out of shared profiles.
A shared profile never shares history. Scope context to the linked account,
approval, conversation and selected profile. A guest's calls and messages
can share recent turns within that scope. Owner storage remains opt-in,
guest history stays in memory and groups keep their own context. Switching
profiles starts a fresh context. Unlinking invalidates assignments.

## Rollout

1. Define the profile format and a single permission check. Test the existing
   owner, guest and group behavior as the compatibility baseline. Include
   unknown tool IDs, missing profiles and concurrent revocation.
2. Add the library, conversation picker and effective permissions preview.
   Start with the tools already supported for each WhatsApp conversation.
   Verify that two accounts using the same profile keep separate grants,
   destinations and histories.
3. Extend model and voice selection only after the picker can explain
   provider limitations and data destinations. Evaluate additional tools
   individually for each role. Reuse the same rules for future channels
   after the WhatsApp flow has been validated.
