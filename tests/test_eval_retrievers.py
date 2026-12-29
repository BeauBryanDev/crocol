from dataclasses import dataclass, field, replace

import numpy as np
import pytest
from fakes import FakeGraph, FakeLLM, FakeStore, graph_rows, row

from crocol.application.agent.graph import build_graph
from crocol.application.agent.schemas import Analysis, EntityMention, Grade
from crocol.application.agent.state import AgentDeps, initial_state
from crocol.domains.models.chunks import Chunk
from crocol.application.tools.text_search import text_search
from crocol.infrastructure.vectors.index_files import SearchIndex
from crocol.infrastructure.vectors.lexical_index import build_lexical_index
from crocol.infrastructure.vectors.numpy_store import NumpyVectorStore
from eval.channels import ChannelSearch
from eval.retrievers import (
    CONFIGS,
    InvalidRun,
    analyze_question,
    run_configs,
)

QUESTION = "¿Qué miembros tiene La Luna?"
ANALYSIS = Analysis(
    language="es",
    mode="quick",
    intents=["conceptual"],
    corpus_scope="core",
    chunk_policy="prose_tables",
    query_type="conceptual",
    variants=["miembros de la Formación La Luna"],
    entities=[EntityMention(name="La Luna", kind="formation")],
)
NOTHING = Grade(relevant=[], sufficient=False, missing="", reason="no")


@dataclass
class FakeRerank:
    fail: bool = False

    async def rerank(self, query: str, chunks: list[Chunk]) -> list[Chunk]:
        if self.fail:
            raise RuntimeError("secret user text")
        return list(reversed(chunks))


@dataclass
class FakeChannels:
    fail: bool = False
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def dense(self, query: str) -> list[str]:
        self.calls.append(("dense", query))
        if self.fail:
            raise ConnectionError("down")
        return ["c1"]

    def bm25(self, query: str) -> list[str]:
        self.calls.append(("bm25", query))
        return ["c2"]

    def both(self, query: str, query_type: str,
             bm25_query: str) -> list[str]:
        self.calls.append(("both", query, query_type, bm25_query))
        return ["c1", "c2"]


def store() -> FakeStore:
    return FakeStore([row(f"c{i}", f"d{i % 6}", f"texto {i}", "Autor, 2020")
                      for i in range(20)])


def make_deps(analysis: Analysis | None = ANALYSIS,
              rerank_fails: bool = False,
              graph_fails: bool = False) -> AgentDeps:
    return AgentDeps(
        llm=FakeLLM({"analyze": [analysis], "grade": [NOTHING]}),
        store=store(),
        graph=FakeGraph(graph_rows(), fail=graph_fails),
        reranker=FakeRerank(rerank_fails),
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("corpus_only")
async def test_stack_matches_the_production_graph() -> None:
    deps = make_deps()
    final = await build_graph(deps).ainvoke(initial_state(QUESTION))
    events = {event.node: event for event in final["trace"]}
    fused = events["fuse"].summary["chunk_ids"]
    reranked = [chunk.chunk_id for chunk in final["chunks"]]

    analysis = await analyze_question(QUESTION, deps)
    results = await run_configs(QUESTION, analysis, deps, FakeChannels())

    kept = set(results["E"].synthetic)
    assert kept
    assert list(results["E"].ranked) == [i for i in fused if i not in kept]
    assert list(results["F"].ranked) == [i for i in reranked
                                         if i not in kept]
    assert results["F"].synthetic == results["E"].synthetic
    assert set(results["F"].reranked) == set(results["E"].ranked)


@pytest.mark.anyio
async def test_graph_channel_is_only_in_e_and_f() -> None:
    deps = make_deps()
    analysis = await analyze_question(QUESTION, deps)
    results = await run_configs(QUESTION, analysis, deps, FakeChannels())

    assert tuple(results) == CONFIGS
    assert "g1" not in results["D"].ranked
    assert "g1" in results["E"].ranked
    assert results["D"].synthetic == ()
    assert len(results["D"].lists) == 2
    assert len(results["E"].lists) == 4


@pytest.mark.anyio
async def test_cross_language_translates_bm25_only() -> None:
    question = "Which members does La Luna have?"
    analysis = ANALYSIS.model_copy(update={
        "query_type": "cross_language",
        "bm25_query": "miembros La Luna",
    })
    deps = make_deps(analysis)
    channels = FakeChannels()
    saved = await analyze_question(question, deps)
    await run_configs(question, saved, deps, channels,
                      ["A", "B", "C1"])
    assert channels.calls == [
        ("dense", question),
        ("bm25", "miembros La Luna"),
        ("both", question, "cross_language", "miembros La Luna"),
    ]


@pytest.mark.anyio
async def test_rerank_fallback_is_invalid_not_scored() -> None:
    deps = make_deps(rerank_fails=True)
    analysis = await analyze_question(QUESTION, deps)
    results = await run_configs(QUESTION, analysis, deps, FakeChannels())
    assert results["F"].error == "rerank RuntimeError"
    assert results["F"].ranked == ()
    assert results["E"].error is None

    no_reranker = replace(deps, reranker=None)
    results = await run_configs(QUESTION, analysis, no_reranker,
                                FakeChannels(), ["F"])
    assert results["F"].error == "no reranker"


@pytest.mark.anyio
async def test_graph_failure_leaves_text_configs_valid() -> None:
    deps = make_deps(graph_fails=True)
    analysis = await analyze_question(QUESTION, deps)
    results = await run_configs(QUESTION, analysis, deps, FakeChannels())
    invalid = {name for name in CONFIGS if results[name].error}
    assert invalid == {"E", "F"}
    assert results["E"].error == "graph RuntimeError"


@pytest.mark.anyio
async def test_channel_failure_is_recorded_per_config() -> None:
    deps = make_deps()
    analysis = await analyze_question(QUESTION, deps)
    results = await run_configs(QUESTION, analysis, deps,
                                FakeChannels(fail=True), ["A", "B"])
    assert results["A"].error == "ConnectionError"
    assert results["B"].ranked == ("c2",)


@pytest.mark.anyio
async def test_analyzer_fallback_is_refused() -> None:
    with pytest.raises(InvalidRun):
        await analyze_question(QUESTION, make_deps(analysis=None))


@pytest.mark.anyio
async def test_unknown_config_is_refused() -> None:
    with pytest.raises(ValueError):
        await run_configs(QUESTION, {}, make_deps(), FakeChannels(), ["Z"])


def channel_store() -> NumpyVectorStore:
    """Dense ranks a, b, c; BM25 for "lutita" finds c, then the card d."""
    texts = {"a": "arena", "b": "arena", "c": "lutita", "d": "lutita"}
    records = []
    for name in texts:
        records.append({
            "id": name,
            "text": texts[name],
            "metadata": {
                "collection": "VMM_Basin",
                "doc_id": name,
                "chunk_type": "table_row" if name == "d" else "text",
            },
        })
    vectors = np.asarray([[1, 0], [0.8, 0.6], [0, 1], [1, 0]])
    index = SearchIndex(vectors, build_lexical_index(texts.values()), records)
    return NumpyVectorStore(index, lambda query: np.asarray([1.0, 0.0]))


def test_channels_rank_core_prose_only() -> None:
    channels = ChannelSearch(channel_store())
    assert channels.dense("lutita") == ["a", "b", "c"]
    assert channels.bm25("lutita") == ["c"]


def test_old_rule_drops_what_one_channel_missed() -> None:
    store = channel_store()
    old = ChannelSearch(store).both("shale", "conceptual", "lutita")
    new = text_search(store, "shale", "conceptual", "lutita")
    assert old == ["c"]
    assert [row["id"] for row in new] == ["c", "a", "b"]
