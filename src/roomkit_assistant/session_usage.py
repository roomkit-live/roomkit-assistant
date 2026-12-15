"""One conversation's token counts and costs, independent of the channel and Qt."""

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


def _usage_int(usage: dict, key: str) -> int:
    """A usage counter as int, treating absent/None/garbage as zero."""
    try:
        return int(usage.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _model_pricing(provider: Any) -> Any:
    """The active model's catalog ``ModelPricing``, or None when unknown.

    ``catalog_entry()`` returns None for ids the offline catalog does not
    carry (local/custom models); vLLM providers ship an empty catalog on
    purpose.  Never raises — pricing is decoration, not session-critical.
    """
    try:
        entry = provider.catalog_entry()
    except Exception:
        return None
    return getattr(entry, "pricing", None) if entry is not None else None


@dataclass
class SessionUsage:
    pricing: Any = None
    task_pricing: Any = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    _images_priced: bool = False

    def add(self, usage: dict, *, task: bool = False) -> None:
        """Add one AI response's token usage to the session totals and emit.

        Called from the ON_AI_RESPONSE hook.  Cost is priced with the model
        that answered's catalog ``ModelPricing`` when roomkit carries one: the
        session LLM's, or with *task* the background tasks' model of its own.
        Without one (local models, unknown ids) only token counts are reported.
        """
        pricing = self.task_pricing if task else self.pricing
        self.input_tokens += (
            _usage_int(usage, "input_tokens")
            + _usage_int(usage, "cache_read_input_tokens")
            + _usage_int(usage, "cache_creation_input_tokens")
        )
        self.output_tokens += _usage_int(usage, "output_tokens")
        if pricing is not None:
            try:
                self.cost += pricing.cost_for(usage)
            except Exception:
                logger.debug("cost_for() failed for usage=%s", usage, exc_info=True)

    def add_image(self, usage: dict, pricing: Any) -> bool:
        """Add a drawing's cost: priced by its image model's catalog entry, or
        the amount the vendor reports it billed (``usage["cost"]``).  Its
        tokens are the image model's, kept out of the conversation's counts.
        A model billed per image with no price in roomkit adds nothing."""
        cost: float | None = None
        if pricing is not None:
            try:
                cost = pricing.cost_for(usage)
            except Exception:
                logger.debug("cost_for() failed for image usage=%s", usage, exc_info=True)
        elif isinstance(usage.get("cost"), int | float):
            cost = float(usage["cost"])
        if cost is None:
            return False
        self.cost += cost
        self._images_priced = True
        return True

    def snapshot(self) -> dict[str, float | int | None]:
        priced = self.pricing is not None or self.task_pricing is not None or self._images_priced
        return {
            "cost_usd": self.cost if priced else None,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }
