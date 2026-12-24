"""A private, host-built watch summary or approval request."""

from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.follow_ups.model import FollowUp, Proposal, watch_key

ACTIONS = {
    "create": "Start follow-up",
    "update": "Update follow-up",
    "check_now": "Check now",
    "pause": "Pause",
    "resume": "Resume",
    "remove": "Remove",
}


class FollowUpCard(Snapshot):
    kind = "follow_up"
    action: str
    request: Proposal
    before: FollowUp | None = None
    listing: tuple[str, ...] = ()
    profile_id: str = CONVERSATION

    @property
    def key(self) -> str:
        if self.before:
            return self.before.watch_id
        return watch_key(self.request, self.profile_id)

    @property
    def title(self) -> str:
        return self.request.title

    def pending(self, current: FollowUp | None) -> bool:
        return self.action in ACTIONS and current == self.before
