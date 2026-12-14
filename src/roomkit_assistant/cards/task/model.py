"""Project Activity and its permissions onto task previews."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from roomkit_assistant.acp_projects import action_summary
from roomkit_assistant.conversation_tasks import ConversationTask

if TYPE_CHECKING:
    from roomkit_assistant.acp_agents import ACPPermission, ACPTask

_STATES = {
    "running": ("Working", "#cbc7ff", "Details"),
    "waiting": ("Needs approval", "#ffcf86", "Review"),
    "completed": ("Completed", "#8dffda", "Read result"),
    "failed": ("Failed", "#ffb1a8", "Details"),
    "cancelled": ("Cancelled", "#ced6ee", "Details"),
}


def _line(text: str) -> str:
    return " ".join(text[:512].split())


@dataclass(frozen=True)
class TaskCard:
    id: str
    title: str
    source: str
    status: str
    summary: str
    can_stop: bool = False
    request: ACPPermission | None = None
    live: bool = False
    elapsed: str = ""

    @property
    def finished(self) -> bool:
        return self.status not in ("running", "waiting")

    @property
    def color(self) -> str:
        return _STATES[self.status][1]

    @property
    def label(self) -> str:
        status = _STATES[self.status][0]
        return f"{status}  ·  {self.elapsed}" if self.elapsed else status

    @property
    def link(self) -> str:
        return "Open chat" if self.live else _STATES[self.status][2]


def _elapsed(update: dict) -> str:
    if update.get("status") != "running":
        return ""
    minutes, seconds = divmod(update["elapsed_seconds"], 60)
    return f"{minutes:02d}:{seconds:02d}"


def _progress(update: dict, steps: int, action: str) -> str:
    plan = update.get("reported_plan", {})
    tools: list[str] = update.get("active_tools", [])
    if plan.get("total"):
        current = plan.get("in_progress") or tools
        steps_label = f"{plan['completed']}/{plan['total']} steps"
        return f"{steps_label} · {current[0]}" if current else steps_label
    if tools:
        return tools[0]
    if report := update.get("worker_update"):
        return str(report)
    if steps:
        return f"{steps} action{'s' if steps != 1 else ''} · {action}"
    return action or "In progress"


def task_cards(
    tasks: list[ACPTask | ConversationTask],
    requests: list[ACPPermission],
    updates: dict[str, dict],
) -> list[TaskCard]:
    cards = []
    for task in tasks:
        title = _line(task.instruction)
        if isinstance(task, ConversationTask):
            source = _line(task.title)
            if not source or title.startswith(source):
                source = {"voice": "Written task", "automation": "Automation"}.get(
                    task.origin, "RoomKit"
                )
        else:
            source = task.project.name
        status = task.status if task.status in _STATES else "running"
        update = updates.get(task.id, {})
        if status == "running":
            action = _line(task.last_action)
            if isinstance(task, ConversationTask):
                action = action.replace("_", " ")
            summary = _progress(update, task.steps, action)
        else:
            summary = _line(task.output) or "No output"
        can_stop = isinstance(task, ConversationTask) and status == "running"
        cards.append(
            TaskCard(task.id, title, source, status, summary, can_stop, elapsed=_elapsed(update))
        )

    for key, update in updates.items():
        if update["kind"] != "background":
            continue
        status = update["status"]
        if status == "running":
            actions = update["recent_actions"]
            summary = _progress(
                update, update["steps"], actions[-1] if actions else "Until Live ends"
            )
        else:
            summary = "See the conversation"
        cards.append(
            TaskCard(
                key,
                update["task"],
                "Live only",
                status,
                summary,
                live=True,
                elapsed=_elapsed(update),
            )
        )

    # Use the task's existing slot for its first request. Concurrent or unbound
    # requests must still be reachable, each with its own exact review target.
    slots = {card.id: i for i, card in enumerate(cards)}
    for request in requests:
        owner = request.task
        slot = slots.pop(owner.id, None) if owner else None
        action = action_summary(request.tool, request.arguments)
        card = TaskCard(
            cards[slot].id if slot is not None else f"request-{id(request)}",
            _line(owner.instruction) if owner else "Permission requested",
            request.project.name,
            "waiting",
            action[:1].upper() + action[1:] + "?",
            request=request,
        )
        if slot is None:
            cards.append(card)
        else:
            cards[slot] = card
    return cards
