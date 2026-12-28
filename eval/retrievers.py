import asyncio
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from config.roles import CANDIDATE_PER_DOC_CAP, RERANK_CANDIDATES
from crocol.application.agent.nodes.analyze import analyze
from crocol.application.agent.nodes.fuse import fuse_chunks
from crocol.application.agent.nodes.rerank import (
    SYNTHETIC_TYPES,
    rerank_chunks,
)
from crocol.application.agent.nodes.retrieve import (
    retrieve_graph,
    retrieve_text,
)
from crocol.application.agent.state import (
    AgentDeps,
    AgentState,
    initial_state,
)
from crocol.application.ports.reranker import Reranker
from crocol.application.tools.text_search import text_search
from crocol.domains.models.chunks import Chunk
from eval.channels import SINGLE_LIMIT, ChannelSearch

SINGLE_CONFIGS = ("A", "B", "C", "C2")
STACK_CONFIGS = ("D", "E", "F")
CONFIGS = SINGLE_CONFIGS + STACK_CONFIGS
ANALYSIS_FIELDS = (
    "language",
    "mode",
    "intents",
    "corpus_scope",
    "chunk_policy",
    "query_type",
    "query_variants",
    "bm25_query",
    "places",
    "entities",
)


class InvalidRun(RuntimeError):
    """A service failed, so the run must be retried and never scored."""


@dataclass(frozen=True)
class Result:
    """Chunk ids best first; error is set when the run is invalid."""
    ranked: tuple[str, ...] = ()
    synthetic: tuple[str, ...] = ()
    lists: tuple[tuple[str, ...], ...] = ()
    reranked: tuple[str, ...] = ()
    error: str | None = None


class RecordingReranker:
    """Keeps the full reranked order, which the final cut discards."""

    def __init__(self, inner: Reranker) -> None:
        self._inner = inner
        self.order: tuple[str, ...] = ()

    async def rerank(self, query: str, 
                     chunks: list[Chunk]
                     ) -> list[Chunk]:
        ranked = await self._inner.rerank(query, chunks)
        self.order = tuple(chunk.chunk_id for chunk in ranked)
        return ranked


async def analyze_question(question: str, deps: AgentDeps) -> dict:
    """Production analyzer output, saved once and reused by every config."""
    update, summary = await analyze(initial_state(question), deps)
    if summary["fallback"]:
        raise InvalidRun("analyzer fallback")
    return {name: update[name] for name in ANALYSIS_FIELDS}


def state_for(question: str, analysis: dict) -> AgentState:
    state = initial_state(question)
    for name in ANALYSIS_FIELDS:
        state[name] = analysis[name]
    return state


def translated_query(state: AgentState) -> str | None:
    """Corpus-language BM25 text, used only for cross-language questions."""
    if state["query_type"] != "cross_language":
        return None
    return state["bm25_query"]


def error_name(error: Exception) -> str:
    """Type only for service errors: their messages may hold user text."""
    if isinstance(error, InvalidRun):
        return str(error)
    return type(error).__name__


async def run_single(config: str, 
                     state: AgentState, 
                     deps: AgentDeps,
                     channels: ChannelSearch
                     ) -> Result:
    question = state["question"]
    translated = translated_query(state)

    if config == "A":
        ids = await asyncio.to_thread(channels.dense, question)
    elif config == "B":
        ids = await asyncio.to_thread(channels.bm25, translated or question)
    elif config == "C2":
        ids = await asyncio.to_thread(
            channels.union,
            question,
            state["query_type"],
            translated or question,
        )
    else:
        rows = await asyncio.to_thread(
            text_search,
            deps.store,
            question,
            state["query_type"],
            translated,
            limit=SINGLE_LIMIT,
        )
        ids = [row["id"] for row in rows]

    return Result(ranked=tuple(ids))


def chunk_ids(chunks: Sequence[Chunk]) -> tuple[str, ...]:
    return tuple(chunk.chunk_id for chunk in chunks)


def result_of(chunks: list[Chunk], 
              lists: list[list[Chunk]]
              ) -> Result:
    """Graph facts can never be gold, so they are kept apart."""
    prose = [c for c in chunks if c.doc_type not in SYNTHETIC_TYPES]
    synthetic = [c for c in chunks if c.doc_type in SYNTHETIC_TYPES]
    return Result(
        ranked=chunk_ids(prose),
        synthetic=chunk_ids(synthetic),
        lists=tuple(chunk_ids(ranked) for ranked in lists),
    )


async def text_lists(state: AgentState,
                     deps: AgentDeps
                     ) -> list[list[Chunk]]:
    update, _ = await retrieve_text(state, deps)
    return update["channels"]["text"]["lists"]


async def graph_lists(state: AgentState,
                      deps: AgentDeps) -> list[list[Chunk]]:
    """Empty when no entity matches; raises when the graph is down."""
    if deps.graph is None:
        raise InvalidRun("no graph store")

    update, _ = await retrieve_graph(state, deps)
    channel = update["channels"]["graph"]
    if channel["status"] == "error":
        raise InvalidRun(f"graph {channel['detail']}")
    return channel["lists"]


def fuse_candidates(lists: list[list[Chunk]]) -> list[Chunk]:
    return fuse_chunks(lists, RERANK_CANDIDATES, CANDIDATE_PER_DOC_CAP)


async def rerank_strict(question: str, 
                        chunks: list[Chunk], 
                        deps: AgentDeps
                        ) -> tuple[list[Chunk], tuple[str, ...]]:
    """Production rerank, but a skip or a fallback makes the run invalid."""
    if deps.reranker is None:
        raise InvalidRun("no reranker")

    recorder = RecordingReranker(deps.reranker)
    chosen, summary = await rerank_chunks(
        question, chunks, replace(deps, reranker=recorder))
    status = summary.get("status")
    if status is not None:
        raise InvalidRun(f"rerank {summary.get('error', status)}")
    return chosen, recorder.order


async def run_stack(state: AgentState, 
                    deps: AgentDeps,
                    configs: Collection[str]
                    ) -> dict[str, Result]:
    """D, E and F share one search, so only the added stage differs."""
    results: dict[str, Result] = {}
    try:
        text = await text_lists(state, deps)
        results["D"] = result_of(fuse_candidates(text), text)

        if "E" in configs or "F" in configs:
            # LangGraph merges the graph channel first, which decides ties.
            lists = [*await graph_lists(state, deps), *text]
            fused = fuse_candidates(lists)
            results["E"] = result_of(fused, lists)

        if "F" in configs:
            chosen, order = await rerank_strict(state["question"], fused,
                                                deps)
            results["F"] = replace(result_of(chosen, lists), reranked=order)
    except Exception as error:
        failed = Result(error=error_name(error))
        return {name: results.get(name, failed) for name in configs}

    return {name: results[name] for name in configs}


async def run_configs(question: str, 
                      analysis: dict, 
                      deps: AgentDeps,
                      channels: ChannelSearch,
                      configs: Collection[str] = CONFIGS
                      ) -> dict[str, Result]:
    """Ranked lists of one question; pass only failed configs to retry."""
    unknown = set(configs) - set(CONFIGS)
    if unknown:
        raise ValueError(f"unknown configs: {sorted(unknown)}")

    state = state_for(question, analysis)
    results: dict[str, Result] = {}

    for name in SINGLE_CONFIGS:
        if name not in configs:
            continue
        try:
            results[name] = await run_single(name, state, deps, channels)
        except Exception as error:
            results[name] = Result(error=error_name(error))

    stack = [name for name in STACK_CONFIGS if name in configs]
    if stack:
        results.update(await run_stack(state, deps, stack))
    return results
