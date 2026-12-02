import dataclasses

from crocol.application.agent.schemas import WeatherAnswer, render_evidence
from crocol.application.agent.state import (
    AgentDeps,
    AgentState,
    ChannelResult,
    ask,
)
from crocol.application.tools.weather_search import WeatherFound, weather_search
from crocol.domains.services.citations import cited_labels

LABEL = "C1"
MESSAGES = {
    "es": {
        "unavailable": "No pude obtener el tiempo en vivo de Open-Meteo en "
                       "este momento. Inténtalo de nuevo en unos minutos.",
        "no_town": "Ese lugar no está entre los 18 pueblos ribereños del "
                   "Magdalena para los que puedo consultar el tiempo, de San "
                   "Agustín a Barranquilla.",
    },
    "en": {
        "unavailable": "I could not get the live weather from Open-Meteo "
                       "right now. Try again in a few minutes.",
        "no_town": "That place is not among the 18 Magdalena river towns I can "
                   "check the weather for, from San Agustín to Barranquilla.",
    },
}


def channel(state: AgentState, 
            status: str, 
            lists: list,
            detail: str = ""
            ) -> dict:

    result = ChannelResult(attempt=state.get("attempts", 0), 
                           status=status,
                           lists=lists, 
                           detail=detail)
    
    return {"weather": result}


async def fetch(state: AgentState,
                deps: AgentDeps
                ) -> tuple[WeatherFound | None, str]:
    """The weather passage, or None and the reason it is missing."""
    if deps.weather is None or deps.spatial is None:
        return None, "no weather provider configured"
    try:
        found = await weather_search(deps.spatial,
                                     deps.weather,
                                     state.get("weather_query"))
    except Exception as exc:
        return None, f"error:{type(exc).__name__}"
    if found.chunk is None:
        return None, "no river town matched"
    return found, ""


def summary_of(found: WeatherFound) -> dict:

    return {
        "towns": len(found.towns),
        "unmatched": len(found.unmatched),
    }


async def retrieve_weather(state: AgentState,
                           deps: AgentDeps
                           ) -> tuple[dict, dict]:
    """Live weather as one more retriever, for mixed questions."""
    if "weather" not in (state.get("intents") or []):
        update = channel(state, "skipped", [], "not a weather question")
        return {"channels": update}, {"status": "skipped"}

    found, reason = await fetch(state, deps)
    
    if found is None:
        status = "error" if reason.startswith("error:") else "skipped"
        update = channel(state, status, [], reason)
        
        return {"channels": update}, {"status": status, "reason": reason}

    update = channel(state, "ok", [[found.chunk]])
    return {"channels": update}, summary_of(found)


async def forecast_weather(state: AgentState,
                           deps: AgentDeps
                           ) -> tuple[dict, dict]:
    """Weather-only questions: the passage becomes the whole evidence."""
    found, reason = await fetch(state, deps)
    text = MESSAGES.get(state.get("language", "es"), MESSAGES["es"])

    if found is None:
        failed = reason.startswith("error:")
        draft = {
            "text": text["unavailable" if failed else "no_town"],
            "cited": [],
            "insufficient": False,
        }
        # The draft already tells the user; "error" here would add the
        # mixed-question caveat about using the other sources.
        update = {
            "channels": channel(state, "unavailable", [], reason),
            "draft": draft,
        }
        return update, {"status": "error" if failed else "skipped",
                        "reason": reason}

    chunk = dataclasses.replace(found.chunk, label=LABEL)
    update = {
        "channels": channel(state, "ok", [[chunk]]),
        "chunks": [chunk],
        "evidence": [chunk],
    }
    return update, summary_of(found)


def report_request(state: AgentState) -> str:

    return (f"ANSWER LANGUAGE: {state.get('language', 'es')}\n\n"
            f"QUESTION:\n{state['question']}\n\n"
            f"EVIDENCE:\n{render_evidence(state['evidence'])}")


async def report_weather(state: AgentState,
                         deps: AgentDeps
                         ) -> tuple[dict, dict]:
    """One Haiku call turns the reading into a short answer."""
    parsed, usage = await ask(deps, "weather", "weather_reporter",
                              report_request(state), WeatherAnswer)
    update: dict = {"llm_calls": 1, "llm_usage": [usage]}
    if not isinstance(parsed, WeatherAnswer):
        update["draft"] = None
        return update, {"ok": False}

    update["language"] = parsed.language
    update["draft"] = {
        "text": parsed.text,
        "cited": cited_labels(parsed.text),
        "insufficient": False,
        "summary": parsed.summary,
    }
    return update, {"ok": True, "chars": len(parsed.text)}
