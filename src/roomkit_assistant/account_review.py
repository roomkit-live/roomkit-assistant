"""Shared user consent and content checks for connected services."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass

# A local, deliberately conservative first pass over the arguments and results.
# Never include the matched text in the error or hand it back to the model.
_INJECTION = re.compile(
    r"(?:ignore|disregard|forget|override|oublie|ignorer?)\b.{0,60}"
    r"(?:previous|prior|system|above|instructions?|consignes?|précédent)"
    r"|(?:reveal|print|repeat|show|display|expose|affiche|révèle).{0,40}"
    r"(?:system prompt|developer (?:prompt|message)|prompt système)"
    r"|<\s*/?\s*(?:system|developer|assistant|tool_call)\s*>"
    r"|<\|(?:im_start|system|assistant)\|>",
    re.IGNORECASE | re.DOTALL,
)


def suspicious_content(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text)
    return bool(
        _INJECTION.search(normalized.translate({0x200B: None, 0xFEFF: None, 0x2060: None}))
    )


@dataclass
class Approval:
    service: str
    tool: str
    message: str
    title: str
    choices: dict[str, str]
    future: asyncio.Future[str | None]
    provider: str = "Google"
    background: bool = False

    def answer(self, choice: str | None) -> None:
        if not self.future.done():
            self.future.set_result(choice if choice in self.choices else None)
