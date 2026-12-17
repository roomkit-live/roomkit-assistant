"""Edit agent references on existing WhatsApp grants without looking up linked devices."""

from __future__ import annotations

from dataclasses import dataclass, field

from roomkit_assistant import agent_whatsapp_permissions as wa
from roomkit_assistant import whatsapp_groups, whatsapp_guests
from roomkit_assistant.whatsapp_access import OWNER_CHAT, Access, OwnerChat
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_guests import GuestPermissions, Guests


@dataclass(frozen=True)
class Binding:
    target: wa.Assignment
    # None follows the guest default. An empty string explicitly uses WhatsApp settings.
    key: str | None
    grant: str = field(repr=False)
    default: str = ""
    blocked: bool = False

    @property
    def effective(self) -> str:
        return self.default if self.key is None else self.key


def bindings(settings: dict) -> list[Binding]:
    """Include inherited guests and approved chats that have no agent yet."""
    result = []
    for slot in Slot:
        raw = slot.raw(settings)
        access = Access.read(raw)
        values = slot.scoped(settings)
        conflict = slot.conflicts(settings)
        if owner := OwnerChat.read(values.get(OWNER_CHAT), access):
            target = wa.Assignment(slot, wa.OWNER, "Verified owner")
            result.append(Binding(target, owner.agent_id, owner.grant, blocked=conflict))
        if guests := Guests.read(values.get(whatsapp_guests.SETTING), access):
            target = wa.Assignment(slot, wa.GUEST, "Guest default")
            result.append(Binding(target, guests.agent_id, guests.grant, blocked=conflict))
            choices = {p.guest: p.agent_id for p in guests.permissions}
            for index, guest in enumerate(guests.approved, 1):
                label = f"Guest {index} · ••••{guest.suffix}"
                target = wa.Assignment(slot, wa.GUEST, label, guest)
                result.append(
                    Binding(target, choices.get(guest), guests.grant, guests.agent_id, conflict)
                )
        groups = whatsapp_groups.Grants.read(values.get(whatsapp_groups.SETTING))
        if not groups:
            continue
        peer = whatsapp_groups.Grants.read(settings.get(slot.other.key(whatsapp_groups.SETTING)))
        for index, (group, profile) in enumerate(groups.profiles.items(), 1):
            blocked = conflict or bool(wa.group_problem(raw, access, groups, peer, group))
            target = wa.Assignment(slot, wa.GROUP, f"Group {index} · @{profile.name}", group=group)
            result.append(
                Binding(
                    target,
                    profile.agent_id,
                    groups.account + groups.access_revision,
                    blocked=blocked,
                )
            )
    return result


def reassign(settings: dict, binding: Binding, key: str | None) -> dict[str, str]:
    """Produce a one-setting patch. Reject stale targets, including a replaced approval."""
    target = binding.target
    if binding.blocked or binding not in bindings(settings) or (key is None and not target.guest):
        return {}
    slot = target.slot
    values = slot.scoped(settings)
    access = Access.read(slot.raw(settings))
    if target.role == wa.OWNER:
        owner = OwnerChat.read(values.get(OWNER_CHAT), access)
        if not owner:
            return {}
        updated = owner.model_copy(update={"agent_id": key})
        return slot.store({OWNER_CHAT: updated.model_dump_json()})
    if target.role == wa.GROUP:
        grants = whatsapp_groups.Grants.read(values.get(whatsapp_groups.SETTING))
        if not grants:
            return {}
        profile = grants.profiles[target.group]
        grants.profiles[target.group] = profile.model_copy(update={"agent_id": key})
        return slot.store({whatsapp_groups.SETTING: grants.model_dump_json()})
    guests = Guests.read(values.get(whatsapp_guests.SETTING), access)
    if not guests:
        return {}
    if guest := target.guest:
        options = {p.guest: p for p in guests.permissions}
        base = GuestPermissions(guest=guest)
        choice = options.get(guest, base).model_copy(update={"agent_id": key})
        if choice == base:
            options.pop(guest, None)
        else:
            options[guest] = choice
        guests = guests.model_copy(update={"permissions": tuple(options.values())})
    else:
        guests = guests.model_copy(update={"agent_id": key})
    return slot.store({whatsapp_guests.SETTING: guests.model_dump_json()})
