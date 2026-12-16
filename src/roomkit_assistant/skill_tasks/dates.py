"""Check an extracted local date against the original publication or event date."""

from __future__ import annotations

import re
from datetime import date
from functools import cache

from PySide6.QtCore import QLocale


@cache
def _months() -> dict[str, set[int]]:
    names: dict[str, set[int]] = {}
    for locale in QLocale.matchingLocales(
        QLocale.AnyLanguage, QLocale.AnyScript, QLocale.AnyTerritory
    ):
        for month in range(1, 13):
            for form in (QLocale.LongFormat, QLocale.ShortFormat):
                for name in (
                    locale.monthName(month, form),
                    locale.standaloneMonthName(month, form),
                ):
                    key = name.casefold().rstrip(".")
                    if key:
                        names.setdefault(key, set()).add(month)
    return names


def verified_date(page: str, quote: str, day: date) -> bool:
    """Require a complete date. Ambiguous numeric dates need an ISO source."""
    if not quote or quote not in page:
        return False
    numbers = [int(value) for value in re.findall(r"\d+", quote)]
    y, m, d = day.year, day.month, day.day
    if len(numbers) == 3:
        return numbers == [y, m, d] or ((d > 12 or d == m) and numbers in ([d, m, y], [m, d, y]))
    if numbers not in ([d, y], [y, d]):
        return False
    return any(m in _months().get(word, ()) for word in re.findall(r"[^\W\d_]+", quote.casefold()))
