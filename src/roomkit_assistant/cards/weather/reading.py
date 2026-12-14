"""Project a roomkit-tools weather result onto the existing provider-neutral card."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from roomkit_assistant.cards.weather.model import Weather

# Left to right: icon, English, French. Unknown codes never imply clear skies.
_CONDITIONS = {
    "clear": ("sun", "Clear", "Ciel dégagé"),
    "mainly_clear": ("sun", "Mostly clear", "Peu nuageux"),
    "partly_cloudy": ("partly_cloudy", "Partly cloudy", "Éclaircies"),
    "cloudy": ("cloud", "Cloudy", "Nuageux"),
    "fog": ("fog", "Fog", "Brouillard"),
    "drizzle": ("rain", "Drizzle", "Bruine"),
    "rain": ("rain", "Rain", "Pluie"),
    "freezing_rain": ("rain", "Freezing rain", "Pluie verglaçante"),
    "rain_showers": ("rain", "Showers", "Averses"),
    "snow": ("snow", "Snow", "Neige"),
    "snow_showers": ("snow", "Snow showers", "Averses de neige"),
    "thunderstorm": ("storm", "Thunderstorms", "Orages"),
}
_DAYS = {
    "fr": ("Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}


def _sky(record: dict[str, Any], lang: str) -> tuple[str | None, str]:
    icon, en, fr = _CONDITIONS.get(record["condition"], (None, "Unavailable", "Indisponible"))
    if icon == "sun" and record.get("is_day") is False:
        icon = "moon"
    return icon, fr if lang == "fr" else en


def weather_card(data: dict[str, Any], language: str) -> Weather:
    lang = "fr" if language.lower() == "fr" else "en"
    observed = datetime.fromisoformat(data["observed_at"])
    target = date.fromisoformat(data["target_date"])
    days = _DAYS[lang]
    daily = [
        dict(
            label=days[date.fromisoformat(row["day"]).weekday()],
            temperature=row["temperature_max_c"],
            low=row["temperature_min_c"],
            icon=_sky(row, lang)[0],
        )
        for row in data["daily"]
    ]
    hourly = [
        dict(
            label=datetime.fromisoformat(row["time"]).strftime("%H:%M"),
            temperature=row["temperature_c"],
            icon=_sky(row, lang)[0],
        )
        for row in data["hourly"]
    ]
    if target == observed.date():
        period = observed.strftime("%H:%M")
        icon, condition = _sky(data, lang)
        temperature = data["temperature_c"]
        feels_like = data.get("apparent_temperature_c")
    else:
        day = next(row for row in data["daily"] if row["day"] == data["target_date"])
        icon, condition = _sky(day, lang)
        temperature = day["temperature_max_c"]
        feels_like = None
        period = f"{days[target.weekday()]} {target.day} · Max"
    card = Weather.model_validate(
        {
            "location": data["location"],
            "period": period,
            "condition": condition,
            "unit": "C",
            "temperature": temperature,
            "feels_like": feels_like,
            "icon": icon,
            "hourly": hourly,
            "daily": daily,
            "source": {"open-meteo": "Open-Meteo", "openweathermap": "OpenWeatherMap"}[
                data["provider"]
            ],
        }
    )
    card._language = lang
    return card
