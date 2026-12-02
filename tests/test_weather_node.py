from dataclasses import dataclass, field

import pytest
from fakes import FakeLLM, FakeStore
from test_graph import DRAFT, PASSED, ROWS

from config.roles import RECURSION_LIMIT
from config.settings import WEATHER_LABEL
from crocol.application.agent.graph import build_graph
from crocol.application.agent.nodes.response import MESSAGES as CAVEATS
from crocol.application.agent.nodes.weather import (
    MESSAGES,
    retrieve_weather,
)
from crocol.application.agent.schemas import (
    Analysis,
    Grade,
    WeatherAnswer,
    WeatherQuery,
)
from crocol.application.agent.state import AgentDeps, initial_state
from crocol.domains.models.spatials import SpatialResult
from crocol.domains.models.weathers import (
    CurrentWeather,
    DailyWeather,
    TownWeather,
    WeatherPlace,
    WeatherUnavailable,
)

HONDA = {
    "town_id": "honda", "name": "Honda", "matched": "Honda",
    "department": "Tolima", "reach": "medio_magdalena", "river_order": 5,
    "altitude_m": 229, "lat": 5.2045, "lon": -74.7417,
}
REPORT = WeatherAnswer(language="es", text="En Honda llueve, 27 °C [C1].",
                       summary="lluvia en Honda")
SUFFICIENT = Grade(relevant=["C1", "C2"], sufficient=True, missing="",
                   reason="ok")


@dataclass
class FakeTowns:
    rows: tuple[dict, ...] = (HONDA,)
    calls: list[tuple[str, dict]] = field(default_factory=list)

    async def run(self, function: str, arguments: dict) -> SpatialResult:
        self.calls.append((function, arguments))
        if function != "river_towns":
            return SpatialResult(function, (), "")
        return SpatialResult(function, self.rows, "core.river_towns")


@dataclass
class FakeForecast:
    broken: bool = False
    places: list[WeatherPlace] = field(default_factory=list)

    async def forecast(self, places: list[WeatherPlace]) -> list[TownWeather]:
        if self.broken:
            raise WeatherUnavailable("open-meteo down")
        self.places.extend(places)
        now = CurrentWeather("2026-12-01T20:00", 27.0, 30.5, 84, 1.2,
                             6.0, 180, 61)
        day = DailyWeather("2026-12-02", 33.0, 23.0, 8.4, 70, 63)
        return [TownWeather(p.town_id, p.name, now, (day,),
                            "2026-12-02T01:00", "open-meteo")
                for p in places]


def analysis(intents: list[str], towns: list[str]) -> Analysis:
    return Analysis(language="es", mode="quick", intents=intents,
                    corpus_scope="core", chunk_policy="prose_tables",
                    query_type="conceptual", variants=["tiempo en Honda"],
                    weather=WeatherQuery(towns=towns, reach=None))


async def run(intents: list[str], towns: list[str],
              spatial: FakeTowns, forecast: FakeForecast
              ) -> tuple[dict, FakeLLM]:
    llm = FakeLLM({"analyze": [analysis(intents, towns)],
                   "weather": [REPORT], "grade": [SUFFICIENT],
                   "synthesize": [DRAFT], "verify": [PASSED]})
    deps = AgentDeps(llm=llm, store=FakeStore(ROWS), spatial=spatial,
                     weather=forecast)
    final = await build_graph(deps).ainvoke(
        initial_state("¿Está lloviendo en Honda?"),
        config={"recursion_limit": RECURSION_LIMIT})
    return final, llm


@pytest.mark.anyio
async def test_weather_only_question_takes_the_short_path() -> None:
    spatial, forecast = FakeTowns(), FakeForecast()
    final, llm = await run(["weather"], ["Honda"], spatial, forecast)
    assert llm.roles() == ["analyze", "weather"]
    assert spatial.calls == [("river_towns",
                              {"towns": ["Honda"], "reach": None})]
    assert [p.town_id for p in forecast.places] == ["honda"]
    reporter_request = dict(llm.calls)["weather"]
    assert "Honda (Tolima)" in reporter_request
    assert "[C1]" in reporter_request
    answer = final["answer"]
    assert answer.status == "answered"
    assert [c.label for c in answer.citations] == ["C1"]
    assert WEATHER_LABEL in answer.citations[0].rendered
    assert CAVEATS["es"]["weather"] in answer.caveats


@pytest.mark.anyio
async def test_unknown_town_answers_without_the_reporter() -> None:
    spatial = FakeTowns(rows=())
    final, llm = await run(["weather"], ["Bogotá"], spatial, FakeForecast())
    assert llm.roles() == ["analyze"]
    assert final["answer"].text.startswith(MESSAGES["es"]["no_town"])
    assert final["channels"]["weather"]["detail"] == "no river town matched"


@pytest.mark.anyio
async def test_provider_outage_says_the_weather_is_unavailable() -> None:
    final, llm = await run(["weather"], ["Honda"], FakeTowns(),
                           FakeForecast(broken=True))
    assert llm.roles() == ["analyze"]
    assert final["answer"].text.startswith(MESSAGES["es"]["unavailable"])
    assert final["channels"]["weather"]["status"] == "unavailable"
    assert CAVEATS["es"]["weather_failed"] not in final["answer"].caveats


@pytest.mark.anyio
async def test_mixed_question_outage_is_a_caveat_not_a_failure() -> None:
    final, llm = await run(["weather", "hydrology"], ["Honda"], FakeTowns(),
                           FakeForecast(broken=True))
    assert "weather" not in llm.roles()
    assert llm.roles()[-2:] == ["synthesize", "verify"]
    assert final["channels"]["weather"]["status"] == "error"
    assert final["answer"].status == "answered"
    assert CAVEATS["es"]["weather_failed"] in final["answer"].caveats


@pytest.mark.anyio
async def test_retriever_skips_questions_without_the_weather_intent() -> None:
    spatial, forecast = FakeTowns(), FakeForecast()
    deps = AgentDeps(llm=FakeLLM({}), store=FakeStore(ROWS),
                     spatial=spatial, weather=forecast)
    state = {**initial_state("¿Qué es la Formación La Luna?"),
             "intents": ["conceptual_geology"]}
    update, summary = await retrieve_weather(state, deps)
    assert summary == {"status": "skipped"}
    assert update["channels"]["weather"]["lists"] == []
    assert spatial.calls == []
    assert forecast.places == []
