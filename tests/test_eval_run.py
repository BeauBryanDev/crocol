import json
from pathlib import Path

import pytest

from eval import collect as collecting
from eval.collect import collect, load_run, pending_configs, save_run
from eval.funnel import (
    FOUND,
    FUSION_CAP,
    FUSION_RANK,
    NOT_RETRIEVED,
    RERANK_CAP,
    RERANK_RANK,
    cause_of,
    distinct_groups,
)
from eval.retrievers import CONFIGS, InvalidRun, Result
from eval.score import page_gold, score_run

IDENTITY = {"gold_sha1": "x", "configs": list(CONFIGS)}


def entry(name: str, gold: list[list[str]], kind: str = "factual") -> dict:
    return {
        "id": name,
        "question": f"question {name}",
        "gold": gold,
        "type": kind,
        "scope": "river",
        "language": "es",
    }


def result(ranked: list[str], **fields: object) -> dict:
    base = {
        "ranked": ranked,
        "synthetic": [],
        "lists": [],
        "reranked": [],
        "error": None,
    }
    return {**base, **fields}


def chunk(name: str, page: int, source: str = "a.pdf") -> dict:
    return {
        "chunk_id": name,
        "source_path": source,
        "page_start": page,
        "page_end": page,
    }


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Scripted analyzer and configs; each failure happens the set times."""
    script = {"analyze_fails": 0, "f_fails": 0, "asked": [], "analyzed": 0}

    async def analyze(question: str, deps: object) -> dict:
        script["analyzed"] += 1
        if script["analyze_fails"]:
            script["analyze_fails"] -= 1
            raise InvalidRun("analyzer fallback")
        return {"language": "es"}

    async def run(question: str, analysis: dict, deps: object,
                  channels: object, configs: list[str]) -> dict:
        script["asked"].append(list(configs))
        results = {name: Result(ranked=("g",)) for name in configs}
        if "F" in configs and script["f_fails"]:
            script["f_fails"] -= 1
            results["F"] = Result(error="rerank TimeoutError")
        return results

    monkeypatch.setattr(collecting, "analyze_question", analyze)
    monkeypatch.setattr(collecting, "run_configs", run)
    monkeypatch.setattr(collecting, "BACKOFF_S", (0.0, 0.0))
    return script


async def collected(path: Path, questions: int, run: dict | None = None,
                    jobs: int = 1) -> tuple[dict, int]:
    gold = [entry(f"q{i}", [["g"]]) for i in range(questions)]
    run = run or load_run(path, IDENTITY)
    invalid = await collect(gold, run, path, None, None, jobs)
    return run, invalid


@pytest.mark.anyio
async def test_only_the_failed_config_is_retried(services: dict,
                                                 tmp_path: Path) -> None:
    services["f_fails"] = 1
    run, invalid = await collected(tmp_path / "run.json", 1)
    assert invalid == 0
    assert services["asked"] == [list(CONFIGS), ["F"]]
    assert services["analyzed"] == 1
    assert pending_configs(run["questions"]["q0"]) == []


@pytest.mark.anyio
async def test_a_second_run_resumes_from_disk(services: dict,
                                              tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    services["f_fails"] = 3
    _, invalid = await collected(path, 1)
    assert invalid == 1

    services["asked"].clear()
    _, invalid = await collected(path, 2)
    assert invalid == 0
    assert services["asked"] == [["F"], list(CONFIGS)]
    assert services["analyzed"] == 2


@pytest.mark.anyio
async def test_repeated_failures_stop_the_run(services: dict,
                                              tmp_path: Path) -> None:
    services["analyze_fails"] = 1000
    run, invalid = await collected(tmp_path / "run.json", 20)
    assert invalid == collecting.MAX_INVALID
    assert services["analyzed"] == 3 * collecting.MAX_INVALID
    assert run["questions"]["q0"]["error"] == "analyzer fallback"


def test_another_setup_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    save_run(path, load_run(path, IDENTITY))
    assert load_run(path, IDENTITY)["questions"] == {}
    with pytest.raises(ValueError):
        load_run(path, {**IDENTITY, "gold_sha1": "y"})


def cause(gold: list[str], fused: list[str], final: list[str],
          lists: list[list[str]], reranked: list[str] = (),
          docs: dict[str, str] | None = None) -> str:
    return cause_of(gold, result(fused),
                    result(final, lists=lists, reranked=reranked), docs or {})


def test_funnel_names_the_stage_that_lost_the_passage() -> None:
    assert cause(["g"], ["g"], ["g"], [["g"]]) == FOUND
    assert cause(["g"], ["a"], ["a"], [["a"]]) == NOT_RETRIEVED

    same = {name: "d1" for name in ["g", *[f"p{i}" for i in range(6)]]}
    six = [f"p{i}" for i in range(6)]
    assert cause(["g"], six, six, [[*six, "g"]], docs=same) == FUSION_CAP

    many = [f"x{i}" for i in range(40)]
    assert cause(["g"], many, many, [[*many, "g"]]) == FUSION_RANK


def test_funnel_splits_reranker_losses() -> None:
    docs = {"g": "d1", "a": "d1", "b": "d1", "c": "d1"}
    fused = ["a", "b", "c", "g", "x"]
    final = ["a", "b", "c", "x"]
    assert cause(["g"], fused, final, [fused], ["a", "b", "c", "g", "x"],
                 docs) == RERANK_CAP
    assert cause(["g"], fused, final, [fused], ["a", "b", "c", "x", "g"],
                 {}) == RERANK_RANK


def test_facts_from_one_chunk_are_one_passage() -> None:
    assert distinct_groups([["a"], ["a"], ["b"]]) == [["a"], ["b"]]


def scored_run() -> tuple[list[dict], dict, list[dict]]:
    gold = [entry("q0", [["g"]]), entry("q1", [["g"], ["h"]], "multi_hop")]
    questions = {}
    for item in gold:
        results = {name: result(["x", "g"]) for name in CONFIGS}
        results["C1"] = result(["g", "h"])
        questions[item["id"]] = {"results": results}
    chunks = [chunk("g", 1), chunk("x", 1), chunk("h", 5), chunk("y", 9)]
    return gold, {"questions": questions}, chunks


def test_scores_by_hand() -> None:
    report = score_run(*scored_run())
    level = report["chunk_level"]
    assert level["C"]["mrr@10"]["mean"] == 0.5
    assert level["C1"]["mrr@10"]["mean"] == 1.0
    assert level["C"]["recall@16"]["mean"] == 0.75
    assert level["C"]["all_found@16"] == {
        "mean": 0.0, "low": 0.0, "high": 0.0, "n": 1}
    assert level["C1"]["precision@1"]["mean"] == 1.0
    assert report["page_level"]["C"]["mrr@10"]["mean"] == 1.0
    assert report["comparisons"]["C-C1"]["difference"] == -0.5
    assert report["comparisons"]["C-C1"]["p_holm"] is None
    assert report["comparisons"]["F-E"]["p_holm"] == 1.0
    assert report["splits"]["type=multi_hop"]["n"] == 1


def test_invalid_questions_leave_every_config() -> None:
    gold, run, chunks = scored_run()
    run["questions"]["q0"]["results"]["F"]["error"] = "rerank TimeoutError"
    report = score_run(gold, run, chunks)
    assert report["left_out"] == ["q0"]
    assert report["questions"] == 1
    assert report["chunk_level"]["A"]["mrr@10"]["n"] == 1

    run["questions"].clear()
    with pytest.raises(ValueError):
        score_run(gold, run, chunks)


def test_page_gold_stays_in_the_document() -> None:
    chunks = [chunk("g", 2), chunk("near", 2), chunk("far", 3),
              chunk("other", 2, "b.pdf")]
    wide = page_gold([entry("q", [["g"]])], chunks)
    assert wide[0]["gold"] == [{"g", "near"}]


def test_saved_results_survive_json(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    save_run(path, {"identity": IDENTITY, "questions": {}, "commits": []})
    assert json.loads(path.read_text())["identity"] == IDENTITY
    assert list(tmp_path.iterdir()) == [path]
