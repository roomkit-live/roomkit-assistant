# Daily production reports with Obsidian

This example connects one Obsidian vault to RoomKit. The
[rapport-production skill](../obsidian-skills/rapport-production/SKILL.md)
reads open tasks, groups them by note and reports owners and deadlines.
The optional write operation creates a new dated Markdown file.

## Prepare the vault and server

1. Open the vault in Obsidian and enable its
   [command line interface](https://obsidian.md/help/cli). Keep Obsidian running.
   From inside the vault, run `obsidian vault info=path` to verify the selected
   folder. The example expects a standard `.obsidian` folder and a unique vault name.
2. Make `uv` and `obsidian` available on the application search path. The server
   uses Python 3.12 or later. On first launch, `uv` may download dependencies.
3. From the project root, build the bundle if you do not already have it.

   ```sh
   mkdir -p dist
   (cd examples/obsidian-mcp && zip ../../dist/Obsidian.mcpb manifest.json pyproject.toml server.py)
   ```

4. Open **Settings → Tools & Skills → MCP servers → My servers → Install bundle…**.
   Choose `dist/Obsidian.mcpb`, review the command, install, select the vault
   folder and turn on **Enable server**. The bundle runs as your local user.
   Only install code you trust.
5. Under **Tools & Skills → Skills**, add [examples/obsidian-skills](../obsidian-skills)
   as a local source. Enable **rapport-production**. Enable **Scheduled skills**
   and **Assistant cards** under **Built-in tools**.

## Configure Jack

Choose a tool-capable **Conversation → Tasks** model. To keep inference local,
use a locally installed model such as Qwen4 with Uzu for both chat and tasks.
A hosted Tasks model receives the skill, agent instructions and tool results,
including the text of open tasks from across the vault.

Under **Agent profiles → Manage → Tools**, select the skill, **Scheduled skills**,
**Assistant cards** and **Obsidian vault** for Jack. Expand the server tools,
choose **Refresh tools**, then set the permissions below.

| Operation | Conversation | Autonomy | Access |
| --- | --- | --- | --- |
| `obsidian_open_tasks` | Allow | Allow | Unfinished tasks with their note and line |
| `obsidian_create_report` | Ask | Ask | One new `Rapport YYYY-MM-DD.md` at the vault root |
| `obsidian_list_notes` | Deny | Deny | Optional listing of Markdown notes |
| `obsidian_read_note` | Deny | Deny | Optional reading of a listed Markdown note |

For a strictly read-only agent, set both columns for `obsidian_create_report`
to **Deny** as well. The server exposes no delete or overwrite operation.
A second write for the same date fails and preserves the earlier note.

## Try it

Start a new personal chat with Jack and ask in your own language.

> Jack, chaque matin à 8 h, heure de Toronto, lance le skill rapport-production
> pour me faire en français le bilan des tâches ouvertes de mon coffre Obsidian.
> Lecture seule, je veux le résultat dans RoomKit, sans créer de note.

The review should list only `obsidian_open_tasks`. Approval runs the first
check immediately. Keep RoomKit and Obsidian open for daily checks. Find
reports under **Automations → Scheduled skills → Details**.

To save a note, include “Enregistre aussi le rapport du jour dans le coffre”
in the request. Check that `obsidian_create_report` appears as **Ask each time**
in the review. Open **Activity** to review the date and Markdown before
approving that call. An unanswered request expires after five minutes.
If the vault or reviewed skill changes, review a new schedule for it.
