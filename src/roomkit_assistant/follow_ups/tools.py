"""One private model tool across approved sources and conversations."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from roomkit_assistant.alert_channels import AlertStore
from roomkit_assistant.cards.follow_up.model import ACTIONS, FollowUpCard
from roomkit_assistant.desktop_profiles import session_scope
from roomkit_assistant.follow_ups import stock
from roomkit_assistant.follow_ups.model import COMPARISONS, FollowUp, Proposal, watch_key
from roomkit_assistant.follow_ups.reading import blocked
from roomkit_assistant.follow_ups.service import FollowUps, available
from roomkit_assistant.settings import load_settings

NAME = "manage_watches"


def _sources(settings: dict, off: frozenset[str]) -> dict[str, str]:
    allowed = {}
    if "web_fetch" not in off and not blocked("web", settings):
        allowed["web"] = "web"
    provider = f"weather:{settings.get('weather_provider') or 'open-meteo'}"
    if "get_weather" not in off and not blocked(provider, settings):
        allowed["weather"] = provider
    if not stock.blocked(settings):
        allowed["stock"] = stock.BACKEND
    return allowed


def definition(settings: dict, off: frozenset[str]) -> dict | None:
    if NAME in off or not available():
        return None
    from roomkit_tools import WatchTool

    spec = WatchTool.definition()
    fields = spec["input_schema"]["properties"]
    for field in fields.values():
        if isinstance(field["type"], list):
            field["type"] = next(t for t in field["type"] if t != "null")
    fields["action"]["enum"] = ["list", "status", "history", *ACTIONS]
    fields["comparison"]["enum"] = list(COMPARISONS)
    sources = _sources(settings, off)
    description = spec["description"] + (
        " Checks run while the app is open. The first verified match stops checks "
        "and creates one local notification in Activity → Events. Owners choose voice and "
        "WhatsApp in the review dialog or Automations. Never call send_message for alerts."
    )
    if sources:
        fields["source"] = {
            "type": "string",
            "enum": list(sources),
            "description": "For create only.",
        }
    if "web" in sources:
        description += (
            " For web use the verified direct public HTTPS URL as resource. "
            "Specify the exact offer, variant and conditions in measure."
        )
    if "weather" in sources:
        description += (
            " For weather use a city as resource and current temperature_c (°C), "
            "humidity_percent (%), wind_kph (km/h) or precipitation_mm (mm)."
        )
    if "stock" in sources:
        description += (
            " For stock price alerts use source stock, resource SYMBOL:EXCHANGE "
            "(AAPL:NASDAQ), measure price and reading_unit USD or the exact listing currency. "
            "Clarify ambiguous listings. Regular sessions only. Default interval 15 minutes."
        )
    else:
        description += " Stock alerts require a Twelve Data key in Tools. Never use web instead."
    if not sources:
        fields["action"]["enum"] = ["list", "status", "history", "pause", "remove"]
    return {
        "type": "function",
        "name": NAME,
        "description": description,
        "parameters": spec["input_schema"],
    }


def _summary(manager: FollowUps, item: FollowUp, history: bool = False) -> dict[str, Any]:
    rule = item.proposal
    result: dict[str, Any] = {
        "watch_id": item.watch_id[:12],
        "title": rule.title,
        "source": rule.host,
        "measure": rule.measure,
        "condition": rule.target,
        "state": item.state,
        "check_pending": item.checking,
        "every_minutes": rule.every_minutes,
        "duration_days": rule.duration_days,
        "expires": item.expires.astimezone().isoformat(timespec="seconds"),
        "next_check": item.due.astimezone().isoformat(timespec="seconds")
        if item.due and not item.checking and item.due < item.expires
        else None,
        "last_attempt": item.checked.astimezone().isoformat(timespec="seconds")
        if item.checked
        else None,
        "value": item.value,
        "unit": rule.reading_unit,
        "problem": item.problem or None,
    }
    if isinstance(manager.store, AlertStore):
        result["alert_channels"] = manager.store.channels(item.watch_id).label
    if item.value is None:
        verified = next((a for a in reversed(item.history) if a.value is not None), None)
        if verified:
            result["last_verified"] = {
                "value": verified.value,
                "at": verified.checked.astimezone().isoformat(timespec="seconds"),
            }
    if history:
        result["history"] = [entry.label(rule.reading_unit) for entry in item.history]
    return result


async def call(
    manager: FollowUps,
    arguments: dict,
    off: frozenset[str],
    display: Callable[[FollowUpCard], None] | None,
    *,
    session: dict | None = None,
) -> str:
    from roomkit_tools import ToolError

    profile_id, settings, off = session_scope(load_settings(), session, off)
    if NAME in off or not available():
        return '{"error":"Follow-ups unavailable"}'
    args = {k: v for k, v in arguments.items() if v is not None and v != ""}
    action = args.get("action")
    if not isinstance(action, str):
        return '{"error":"Missing action"}'
    try:
        # Another agent's follow-ups stay with it.
        entries = [item for item in manager.store.entries() if item.profile_id == profile_id]
        if action == "list":
            if args.keys() != {"action"}:
                return '{"error":"Use list with no other fields"}'
            if entries and display:
                display(
                    FollowUpCard(
                        action="list",
                        request=entries[0].proposal,
                        before=entries[0],
                        listing=tuple(item.watch_id for item in entries[:32])
                        if len(entries) > 1
                        else (),
                    )
                )
            return json.dumps(
                {
                    "watches": [_summary(manager, item) for item in entries[:32]],
                    "total": len(entries),
                }
            )
        before = None
        if action == "create":
            sources = _sources(settings, off)
            source = args.pop("source", "web")
            backend = sources.get(source)
            if source == "stock":
                if not backend:
                    return (
                        '{"error":"Set up Stock follow-ups in Tools & Skills → Built-in tools."}'
                    )
                args.setdefault("measure", "price")
                args.setdefault("every_minutes", 15)
            if not backend:
                return '{"error":"Watch source unavailable"}'
        else:
            matches = [item for item in entries if item.watch_id[:12] == args.get("watch_id")]
            if len(matches) != 1:
                return '{"error":"Use list first and copy an exact watch_id."}'
            before = matches[0]
            backend = before.proposal.backend
            args["watch_id"] = before.watch_id
            if (
                action in ("update", "resume", "check_now")
                and backend not in _sources(settings, off).values()
            ):
                return '{"error":"Original watch source unavailable"}'
        result = (await manager.tool(backend, profile_id=profile_id).call(args))["data"]
        if before and before.snapshot() != result["watches"][0] and result["approval_required"]:
            return '{"error":"Watch changed. Check status again."}'
        if result["proposal"]:
            rule = Proposal.model_validate(result["proposal"])
        elif before:
            rule = before.proposal
        else:
            return '{"error":"Missing watch"}'
        if action == "create":
            existing = next((item for item in entries if item.proposal.key == rule.key), None)
            if existing:
                before = existing
                rule = existing.proposal
                action = "status"
            elif original := manager.store.get(watch_key(rule, profile_id)):
                # Edits preserve the original ID. Restoring these settings is an
                # update of that watch and must go through its normal review.
                changes = rule.model_dump(
                    include={"title", "threshold", "comparison", "every_minutes", "duration_days"}
                )
                return await call(
                    manager,
                    dict(action="update", watch_id=original.watch_id[:12], **changes),
                    off,
                    display,
                    session=session,
                )
        if before and before.checking and action == "check_now":
            return json.dumps(_summary(manager, before))
        if action in ACTIONS and not display:
            return '{"error":"Enable Assistant cards to review changes."}'
        if display:
            display(
                FollowUpCard(action=action, request=rule, before=before, profile_id=profile_id)
            )
        if action in ACTIONS:
            return json.dumps(
                {
                    "approval_required": True,
                    "action": action,
                    "instruction": (
                        "Ask the user to review on this device, then wait for the decision. "
                        "Do not poll, repeat the request or claim it succeeded."
                    ),
                }
            )
        if before:
            return json.dumps(_summary(manager, before, history=action == "history"))
    except (ToolError, ValueError, TypeError):
        if action == "create" and arguments.get("source") == "stock":
            return json.dumps(
                {
                    "error": (
                        "Use one SYMBOL:EXCHANGE such as AAPL:NASDAQ, measure price, the exact "
                        "three-letter currency, a positive threshold and valid timing."
                    )
                }
            )
        return '{"error":"Invalid follow-up. Check status and the requested settings."}'
    except (OSError, sqlite3.Error):
        return '{"error":"Follow-up storage unavailable"}'
    return '{"error":"Unknown follow-up action"}'
