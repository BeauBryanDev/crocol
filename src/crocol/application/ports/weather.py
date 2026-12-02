from typing import Protocol

from crocol.domains.models.weathers import TownWeather, WeatherPlace


class WeatherForecast(Protocol):
    async def forecast(self,
                       places: list[WeatherPlace]) -> list[TownWeather]: ...
