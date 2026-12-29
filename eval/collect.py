import asyncio
import hashlib
import json
import os
import subprocess
from dataclasses import asdict
from pathlib import Path

import bootstrap
from config.roles import MODELS, RERANK_MODEL
from config.settings import INDEX_DIR, PIPELINE_VERSION, ROOT
from crocol.application.agent.schemas import load_prompt
from crocol.application.agent.state import AgentDeps
from crocol.infrastructure.repository.graphs import PgGraphStore
from crocol.infrastructure.repository.pool import build_pool
from crocol.infrastructure.vectors.index_files import read_manifest
from eval.channels import ChannelSearch
from eval.passages import CHUNKS
from eval.retrievers import (
    CONFIGS,
    InvalidRun,
    analyze_question,
    error_name,
    run_configs,
)

BACKOFF_S = (5.0, 20.0)
MAX_INVALID = 3


def run_identity(gold_sha1: str) -> dict:
    """Everything that must stay equal for saved rows to be reused."""
    prompt = load_prompt("analyst")
    return {
        "gold_sha1": gold_sha1,
        "pipeline_version": PIPELINE_VERSION,
        "analyzer": MODELS["analyze"],
        "analyzer_prompt": prompt.version,
        "reranker": RERANK_MODEL,
        "index_sha256": read_manifest(INDEX_DIR)["sha256"],
        "configs": list(CONFIGS),
    }


def code_sha1() -> str:
    """Hash of the code and prompts run, committed or not."""
    digest = hashlib.sha1()
    files = [*ROOT.glob("src/**/*.py"), *ROOT.glob("src/**/*.md"),
             *ROOT.glob("eval/*.py")]
    for path in sorted(files):
        digest.update(str(path.relative_to(ROOT)).encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def git_commit() -> str:
    """Current commit, marked when tracked files have changes."""
    command = ["git", "describe", "--always", "--dirty", "--abbrev=12"]
    done = subprocess.run(command, cwd=ROOT, capture_output=True,
                          text=True, check=True)
    return done.stdout.strip()


def load_run(path: Path, identity: dict) -> dict:
    """Saved run to continue, or a new one; a different setup is refused."""
    if not path.exists():
        return {"identity": identity, "commits": [], "code_sha1": [],
                "questions": {}}
    run = json.loads(path.read_text(encoding="utf-8"))
    if run["identity"] != identity:
        raise ValueError(f"{path.name} was made with another setup; "
                         "use a new --run file")
    return run


def save_run(path: Path, run: dict) -> None:
    """Atomic write, so an interrupted run keeps every paid result."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, path)


def pending_configs(row: dict | None) -> list[str]:
    """Configs of a question still missing or invalid."""
    results = (row or {}).get("results", {})
    pending = []
    for name in CONFIGS:
        if name not in results or results[name]["error"]:
            pending.append(name)
    return pending


async def collect_question(question: str, 
                           row: dict, 
                           deps: AgentDeps,
                           channels: ChannelSearch
                           ) -> list[str]:
    """Fill one row, retrying failures; returns what is still invalid."""
    for wait in (*BACKOFF_S, None):
        try:
            if "analysis" not in row:
                row["analysis"] = await analyze_question(question, deps)
                
            results = await run_configs(question, row["analysis"], deps,
                                        channels, 
                                        pending_configs(row))
            
            for name, result in results.items():
                row["results"][name] = asdict(result)
            row.pop("error", None)
        except Exception as error:
            row["error"] = error_name(error)

        if not pending_configs(row) or wait is None:
            break
        await asyncio.sleep(wait)

    return pending_configs(row)


def failure_text(row: dict, invalid: list[str]) -> str:
    if "error" in row:
        return row["error"]
    errors = [f"{name}: {row['results'][name]['error']}" for name in invalid]
    return ", ".join(errors)


async def collect(gold: list[dict], 
                  run: dict, 
                  path: Path, 
                  deps: AgentDeps,
                  channels: ChannelSearch, 
                  jobs: int
                  ) -> int:
    """Run every pending question; stops early when services keep failing."""
    slots = asyncio.Semaphore(jobs)
    invalid_ids: list[str] = []

    async def one(entry: dict) -> None:
        async with slots:
            row = run["questions"].setdefault(entry["id"], {"results": {}})
            if not pending_configs(row) or len(invalid_ids) >= MAX_INVALID:
                return
            invalid = await collect_question(entry["question"], row, deps,
                                             channels)
            save_run(path, run)
            if invalid:
                invalid_ids.append(entry["id"])
                print(f"{entry['id']} INVALID {failure_text(row, invalid)}")
            else:
                print(f"{entry['id']} ok")

    await asyncio.gather(*[one(entry) for entry in gold])
    return len(invalid_ids)


async def preflight(deps: AgentDeps, chunk_count: int) -> None:
    """Stop before any paid call when the index or the graph is not ready."""
    if deps.reranker is None:
        raise InvalidRun("COHERE_API_KEY is not set")

    with CHUNKS.open(encoding="utf-8") as lines:
        expected = sum(1 for _ in lines)
    if chunk_count != expected:
        raise InvalidRun(f"the index has {chunk_count} chunks, "
                         f"chunks.jsonl has {expected}")

    found = await deps.graph.run("resolve", {
        "name": "La Luna",
        "kinds": None,
        "max_rows": 1,
    })
    if not found.rows:
        raise InvalidRun("the knowledge graph is empty")


async def collect_live(gold: list[dict], 
                       run: dict, 
                       path: Path,
                       jobs: int
                       ) -> int:
    """Production services behind the configs; Postgres must be up."""
    pool = build_pool()
    if pool is None:
        raise InvalidRun("PG_DSN is not set")

    async with pool:
        store = bootstrap.build_store()
        deps = AgentDeps(
            llm=bootstrap.build_llm(),
            store=store,
            graph=PgGraphStore(pool),
            reranker=bootstrap.build_reranker(),
        )
        await preflight(deps, store.count())
        run["commits"] = sorted({*run["commits"], git_commit()})
        run["code_sha1"] = sorted({*run["code_sha1"], code_sha1()})
        channels = ChannelSearch(store)
        return await collect(gold, run, path, deps, channels, jobs)
