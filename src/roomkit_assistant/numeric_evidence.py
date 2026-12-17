"""Check measurements against the source text before comparing them with a watch."""

from __future__ import annotations

import re
from functools import cache

from PySide6.QtCore import QLocale

# Always tokenize the original page. Cropping "1 199,99" to "199,99" in the
# model's quote must not turn a non-match into a match.
_NUMBER = re.compile(r"[-+−]?\d+(?:(?:[.,]|[ \u00a0\u202f](?=\d{3}\b))\d+)*")


def _number(raw: str) -> float | None:
    number = "".join(raw.split()).replace("−", "-")
    # A lone separator followed by three digits is ambiguous (1.200 or 1,200).
    if re.fullmatch(r"[-+]?\d+[.,]\d{3}", number):
        return None
    if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+\.\d+", number):
        number = number.replace(",", "")
    if re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})+,\d+", number):
        number = number.replace(".", "")
    try:
        return float(number.replace(",", "."))
    except ValueError:
        return None


@cache
def _currencies() -> frozenset[str]:
    locales = QLocale.matchingLocales(
        QLocale.Language.AnyLanguage, QLocale.Script.AnyScript, QLocale.Country.AnyTerritory
    )
    return frozenset(
        locale.currencySymbol(QLocale.CurrencySymbolFormat.CurrencyIsoCode) for locale in locales
    ) - {""}


def _consistent_currency(page: str, match: re.Match[str], expected: str) -> bool:
    # Read both sides of the original amount even when the quote omits the currency.
    # A bare dollar sign does not identify a country.
    prefix = page[max(0, match.start() - 9) : match.start()]
    suffix = page[match.end() : match.end() + 9]
    if ("€" in (prefix.rstrip()[-1:] + suffix.lstrip()[:1])) and expected != "EUR":
        return False
    left = re.search(r"(?<![a-zA-Z])([a-zA-Z]{3})\s*[$€£¥]?\s*$", prefix)
    right = re.match(r"\s*[$€£¥]?\s*([a-zA-Z]{3})(?![a-zA-Z])", suffix)
    for code in (left, right):
        if code and code[1] in _currencies() and code[1] != expected:
            return False
    return True


def quoted_number(page: str, quote: str, value: float, unit: str = "") -> float | None:
    """Require a complete numeric token in a verbatim excerpt with no conflicting currency."""
    page = " ".join(page.split())
    quote = " ".join(quote.split())
    start = page.find(quote)
    if start < 0 or not quote:
        return None
    end = start + len(quote)
    for match in _NUMBER.finditer(page):
        if start <= match.start() and match.end() <= end and _number(match[0]) == value:
            currency = unit.upper()
            if currency in _currencies() and not _consistent_currency(page, match, currency):
                return None
            return value
    return None
