from dataclasses import dataclass


class WeatherUnavailable(Exception):
    """The weather provider failed or answered with an unusable payload."""


@dataclass(frozen=True)
class WeatherPlace:
    town_id: str
    name: str
    lat: float
    lon: float
    altitude_m: float


@dataclass(frozen=True)
class CurrentWeather:
    time: str
    temperature_c: float | None
    apparent_c: float | None
    humidity_pct: float | None
    precipitation_mm: float | None
    wind_kmh: float | None
    wind_dir_deg: float | None
    weather_code: int | None


@dataclass(frozen=True)
class DailyWeather:
    date: str
    t_max_c: float | None
    t_min_c: float | None
    precipitation_mm: float | None
    precip_prob_pct: float | None
    weather_code: int | None


@dataclass(frozen=True)
class TownWeather:
    town_id: str
    name: str
    current: CurrentWeather
    days: tuple[DailyWeather, ...]
    fetched_at: str
    source: str
