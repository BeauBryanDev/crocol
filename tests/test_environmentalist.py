import pytest
from fakes import FakeLLM, FakeStore, row

from config.roles import ENVIRONMENT_LLM_CALLS, LLM_CALL_BUDGET, RECURSION_LIMIT
from crocol.application.agent import routing
from crocol.application.agent.graph import build_graph
from crocol.application.agent.nodes.enviromentalist import brief_block, brief_of
from crocol.application.agent.schemas import (
    Analysis,
    ClaimCheck,
    DraftAnswer,
    EnvironmentalBrief,
    Grade,
    Verification,
)
from crocol.application.agent.state import AgentDeps, initial_state

ROWS = [
    row("c1", "d1", "Las ciénagas son zonas de cría del bocachico.",
        "Jiménez-Segura & Lasso, 2020", page=40),
    row("c2", "d2", "La deforestación aumenta la carga de sedimentos del río.",
        "Restrepo Ángel, 2005", page=12),
]
SUFFICIENT = Grade(relevant=["C1", "C2"], sufficient=True, missing="",
                   reason="ok")
DRAFT = DraftAnswer(text="Las ciénagas crían al bocachico [C1].", cited=["C1"])
PASSED = Verification(claims=[ClaimCheck(
    claim="Las ciénagas crían al bocachico", labels=["C1"],
    verdict="supported")])
BRIEF = EnvironmentalBrief(
    ecosystems="Ciénagas como zonas de cría [C1].",
    species="Bocachico, Prochilodus magdalenae [C1].",
    pressures="Deforestación y sedimentación [C2].",
    processes="Pulso de inundación [KG].",
    governance="none in the evidence",
    risks="Pérdida de conectividad río–ciénaga.",
    labels=["C1", "[C2]", "C9"],
)


def analysis(intents: list[str]) -> Analysis:
    return Analysis(language="es", mode="quick", intents=intents,
                    corpus_scope="core", chunk_policy="prose_tables",
                    query_type="conceptual", variants=["ciénagas bocachico"])


async def run(intents: list[str], brief: object = BRIEF) -> tuple[dict, FakeLLM]:
    llm = FakeLLM({"analyze": [analysis(intents)], "grade": [SUFFICIENT],
                   "environment": [brief], "synthesize": [DRAFT],
                   "verify": [PASSED]})
    graph = build_graph(AgentDeps(llm=llm, store=FakeStore(ROWS)))
    final = await graph.ainvoke(initial_state("¿Por qué importan las ciénagas?"),
                                config={"recursion_limit": RECURSION_LIMIT})
    return final, llm


@pytest.mark.anyio
async def test_environmental_question_gets_a_brief_before_the_writer() -> None:
    final, llm = await run(["ecology", "biodiversity"])
    assert llm.roles() == ["analyze", "grade", "environment", "synthesize", "verify"]
    assert final["llm_calls"] == LLM_CALL_BUDGET["quick"] + ENVIRONMENT_LLM_CALLS
    writer_request = dict(llm.calls)["synthesize"]
    assert "ENVIRONMENTAL SPECIALIST BRIEF" in writer_request
    assert writer_request.index("ENVIRONMENTAL SPECIALIST BRIEF") < writer_request.index("EVIDENCE:")
    assert final["answer"].status == "answered"


@pytest.mark.anyio
async def test_geology_question_skips_the_specialist() -> None:
    final, llm = await run(["conceptual_geology"])
    assert "environment" not in llm.roles()
    assert "environmentalist" not in [event.node for event in final["trace"]]
    assert "ENVIRONMENTAL SPECIALIST BRIEF" not in dict(llm.calls)["synthesize"]


@pytest.mark.anyio
async def test_failed_brief_still_answers() -> None:
    final, llm = await run(["environmental_impact"], brief=None)
    assert llm.roles()[-2:] == ["synthesize", "verify"]
    assert "ENVIRONMENTAL SPECIALIST BRIEF" not in dict(llm.calls)["synthesize"]
    assert final["answer"].status == "answered"


def test_brief_keeps_only_known_labels_and_skips_empty_text() -> None:
    brief = brief_of(BRIEF, {"C1", "C2"})
    assert brief["labels"] == ["C1", "C2"]
    block = brief_block(brief)
    assert block.startswith("ENVIRONMENTAL SPECIALIST BRIEF")
    assert "SPECIES: Bocachico" in block
    assert brief_block(None) == ""
    assert brief_of(None, {"C1"}) is None


def test_image_questions_are_never_environmental() -> None:
    state = {"intents": ["ecology"], "image": b"jpg"}
    assert routing.environmental(state) is False
    assert routing.brief_calls(state) == 0


def test_writer_needs_room_for_brief_and_synthesis() -> None:
    state = {"intents": ["hydrology"], "mode": "quick", "llm_calls": 3}
    assert routing.writer(state) == "synthesize"
    state["llm_calls"] = 2
    assert routing.writer(state) == "environmentalist"
    state["briefed"] = True
    assert routing.writer(state) == "synthesize"
