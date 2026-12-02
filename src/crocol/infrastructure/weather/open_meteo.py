import asyncio
import logging
import math
import time
from datetime import datetime, timezone

import httpx

from config.logging import elapsed_ms
from crocol.domains.models.weathers import (
    CurrentWeather,
    DailyWeather,
    TownWeather,
    WeatherPlace,
    WeatherUnavailable,
)

LOGGER = logging.getLogger("crocol.weather")
CURRENT_VARS = (
    "temperature_2m",
    "apparent_temperature",
    "relative_humidity_2m",
    "precipitation",
    "wind_speed_10m",
    "wind_direction_10m",
    "weather_code",
)
DAILY_VARS = (
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "precipitation_probability_max",
)


def number(value: object) -> float | None:
    """A finite float from the payload, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def code_of(value: object) -> int | None:

    found = number(value)
    return int(found) if found is not None else None


def block_of(payload: dict, name: str) -> dict:

    block = payload.get(name)
    if not isinstance(block, dict):
        raise WeatherUnavailable(f"payload without '{name}'")
    return block


def parse_current(block: dict) -> CurrentWeather:

    return CurrentWeather(
        time=str(block.get("time", ""))[:16],
        temperature_c=number(block.get("temperature_2m")),
        apparent_c=number(block.get("apparent_temperature")),
        humidity_pct=number(block.get("relative_humidity_2m")),
        precipitation_mm=number(block.get("precipitation")),
        wind_kmh=number(block.get("wind_speed_10m")),
        wind_dir_deg=number(block.get("wind_direction_10m")),
        weather_code=code_of(block.get("weather_code")),
    )


def series(block: dict, name: str, size: int) -> list:

    values = block.get(name)
    if not isinstance(values, list):
        return [None] * size
    return (values + [None] * size)[:size]


def parse_days(block: dict, max_days: int) -> tuple[DailyWeather, ...]:

    dates = block.get("time")
    if not isinstance(dates, list):
        raise WeatherUnavailable("daily block without dates")

    size = min(len(dates), max_days)
    codes = series(block, "weather_code", size)
    highs = series(block, "temperature_2m_max", size)
    lows = series(block, "temperature_2m_min", size)
    rain = series(block, "precipitation_sum", size)
    chance = series(block, "precipitation_probability_max", size)

    days = []
    for index in range(size):
        days.append(DailyWeather(
            date=str(dates[index])[:10],
            t_max_c=number(highs[index]),
            t_min_c=number(lows[index]),
            precipitation_mm=number(rain[index]),
            precip_prob_pct=number(chance[index]),
            weather_code=code_of(codes[index]),
        ))
    return tuple(days)


def parse_town(place: WeatherPlace, payload: object, max_days: int,
               fetched_at: str, source: str) -> TownWeather:

    if not isinstance(payload, dict):
        raise WeatherUnavailable("location payload is not an object")

    return TownWeather(
        town_id=place.town_id,
        name=place.name,
        current=parse_current(block_of(payload, "current")),
        days=parse_days(block_of(payload, "daily"), max_days),
        fetched_at=fetched_at,
        source=source,
    )


def joined(values: list[float], digits: int) -> str:

    return ",".join(f"{value:.{digits}f}" for value in values)


class OpenMeteoForecast:
    """Open-Meteo forecast for several places in one request, cached."""

    def __init__(self,
                 url: str,
                 timeout_s: float,
                 cache_s: float,
                 forecast_days: int,
                 tz_name: str,
                 max_places: int,
                 max_bytes: int,
                 label: str) -> None:

        self._url = url
        self._timeout = httpx.Timeout(timeout_s)
        self._cache_s = cache_s
        self._days = forecast_days
        self._tz = tz_name
        self._max_places = max_places
        self._max_bytes = max_bytes
        self._label = label
        self._cache: dict[str, tuple[float, TownWeather]] = {}
        self._lock = asyncio.Lock()

    def _params(self, places: list[WeatherPlace]) -> dict:

        return {
            "latitude": joined([p.lat for p in places], 5),
            "longitude": joined([p.lon for p in places], 5),
            "elevation": joined([p.altitude_m for p in places], 0),
            "current": ",".join(CURRENT_VARS),
            "daily": ",".join(DAILY_VARS),
            "timezone": self._tz,
            "forecast_days": self._days,
        }

    async def _fetch(self, places: list[WeatherPlace]) -> list[TownWeather]:

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(self._url,
                                            params=self._params(places))
        except httpx.HTTPError as error:
            LOGGER.warning("weather towns=%d error=%s ms=%d", len(places),
                           type(error).__name__, elapsed_ms(started))
            raise WeatherUnavailable(type(error).__name__) from error

        LOGGER.info("weather towns=%d http=%d bytes=%d ms=%d", len(places),
                    response.status_code, len(response.content),
                    elapsed_ms(started))
        if response.status_code != 200:
            raise WeatherUnavailable(f"http {response.status_code}")
        if len(response.content) > self._max_bytes:
            raise WeatherUnavailable("payload too large")

        try:
            payload = response.json()
        except ValueError as error:
            raise WeatherUnavailable("payload is not JSON") from error

        located = payload if isinstance(payload, list) else [payload]
        if len(located) != len(places):
            raise WeatherUnavailable("location count mismatch")

        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        towns = []
        for place, item in zip(places, located):
            towns.append(parse_town(place, item, self._days, fetched_at,
                                    self._label))
        return towns

    async def forecast(self,
                       places: list[WeatherPlace]) -> list[TownWeather]:

        if not places:
            return []
        if len(places) > self._max_places:
            raise ValueError(f"at most {self._max_places} places")

        async with self._lock:
            now = time.monotonic()
            missing = []
            for place in places:
                cached = self._cache.get(place.town_id)
                if cached is None or now - cached[0] > self._cache_s:
                    missing.append(place)

            if missing:
                for town in await self._fetch(missing):
                    self._cache[town.town_id] = (time.monotonic(), town)

        return [self._cache[place.town_id][1] for place in places]
