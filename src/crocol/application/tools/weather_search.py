import hashlib
from dataclasses import dataclass

from config.settings import WEATHER_LABEL, WEATHER_MAX_PLACES
from crocol.application.ports.spatial import SpatialSearch
from crocol.application.ports.weather import WeatherForecast
from crocol.domains.models.chunks import Chunk
from crocol.domains.models.weathers import (
    CurrentWeather,
    DailyWeather,
    TownWeather,
    WeatherPlace,
)
from crocol.domains.services.weather_codes import compass, describe, reach_name

TITLE = "Open-Meteo – tiempo en vivo de los pueblos ribereños del Magdalena"
HEADING = "geo.river_towns/open-meteo"
NOTE = (
    "Nota: valores de un modelo numérico de pronóstico en la coordenada del "
    "casco urbano, no de una estación; la lluvia local puede diferir. Hora "
    "local de Colombia. Weather data by Open-Meteo.com (CC BY 4.0)."
)


@dataclass(frozen=True)
class WeatherFound:
    places: tuple[WeatherPlace, ...]
    towns: tuple[TownWeather, ...]
    unmatched: tuple[str, ...]
    chunk: Chunk | None


def value(number: float | None, unit: str, digits: int = 1) -> str:

    return "sin dato" if number is None else f"{number:.{digits}f} {unit}"


def current_line(now: CurrentWeather) -> str:

    return (f"Ahora ({now.time.replace('T', ' ')}): "
            f"{describe(now.weather_code)}, "
            f"{value(now.temperature_c, '°C')} "
            f"(sensación {value(now.apparent_c, '°C')}), "
            f"humedad {value(now.humidity_pct, '%', 0)}, "
            f"precipitación {value(now.precipitation_mm, 'mm')}, "
            f"viento {value(now.wind_kmh, 'km/h')} del "
            f"{compass(now.wind_dir_deg)}.")


def day_line(day: DailyWeather) -> str:

    return (f"{day.date}: {describe(day.weather_code)}, "
            f"máx {value(day.t_max_c, '°C')}, "
            f"mín {value(day.t_min_c, '°C')}, "
            f"lluvia {value(day.precipitation_mm, 'mm')} "
            f"(prob. {value(day.precip_prob_pct, '%', 0)}).")


def town_block(place: WeatherPlace, town: TownWeather, row: dict) -> str:

    lines = [
        f"{row['river_order']}. {place.name} ({row['department']}), "
        f"{reach_name(row['reach'])}, {place.altitude_m:.0f} m s. n. m.",
        current_line(town.current),
        "Pronóstico: " + " ".join(day_line(d) for d in town.days),
    ]
    return "\n".join(lines)


def render(places: list[WeatherPlace], 
           towns: list[TownWeather],
           rows: list[dict], 
           unmatched: list[str]
           ) -> str:

    fetched = towns[0].fetched_at if towns else ""
    count = ("1 pueblo ribereño" if len(towns) == 1
             else f"{len(towns)} pueblos ribereños")
    lines = [
        f"Tiempo en vivo ({WEATHER_LABEL}) de {count} del río Magdalena, "
        f"en orden aguas abajo; consultado {fetched} (UTC).",
    ]
    for place, town, row in zip(places, towns, rows):
        lines.append(town_block(place, town, row))
    if unmatched:
        lines.append("SIN COINCIDENCIA entre los 18 pueblos ribereños de "
                     f"Crocol: {', '.join(unmatched)}.")
    lines.append(NOTE)
    return "\n\n".join(lines)


def to_chunk(places: list[WeatherPlace], text: str) -> Chunk:

    ids = ",".join(p.town_id for p in places)
    digest = hashlib.sha1(ids.encode()).hexdigest()[:12]
    return Chunk(
        chunk_id=f"weather-{digest}",
        doc_id=f"weather-{digest}",
        text=text,
        citation=WEATHER_LABEL,
        title=TITLE,
        collection="Open_Meteo",
        doc_type="weather_reading",
        chunk_type="weather",
        heading_path=HEADING,
    )


def place_of(row: dict) -> WeatherPlace:

    return WeatherPlace(
        town_id=row["town_id"],
        name=row["name"],
        lat=float(row["lat"]),
        lon=float(row["lon"]),
        altitude_m=float(row["altitude_m"]),
    )


def unmatched_names(asked: list[str], 
                    rows: list[dict]
                    ) -> list[str]:

    matched = {str(row["matched"]).casefold() for row in rows}
    return [name for name in asked if name.casefold() not in matched]


async def weather_search(spatial: SpatialSearch,
                         forecaster: WeatherForecast,
                         query: dict | None
                         ) -> WeatherFound:
    """Live weather of the river towns asked for, as one evidence passage."""
    query = query or {}
    asked = [str(t).strip() for t in query.get("towns") or [] if str(t).strip()]
    asked = asked[:WEATHER_MAX_PLACES]
    
    found = await spatial.run("river_towns", {
        "towns": asked or None,
        "reach": query.get("reach"),
    })
    rows = list(found.rows)[:WEATHER_MAX_PLACES]
    unmatched = unmatched_names(asked, rows)
    
    if not rows:
        return WeatherFound((), (), tuple(unmatched), None)

    places = [place_of(row) for row in rows]
    towns = await forecaster.forecast(places)
    text = render(places, towns, rows, unmatched)
    
    return WeatherFound(tuple(places), 
                        tuple(towns), 
                        tuple(unmatched),
                        to_chunk(places, text))
