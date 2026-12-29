import argparse
import asyncio
import csv
import hashlib
import json
import random
import time
from collections import Counter
from pathlib import Path

from config.settings import ROOT
from crocol.infrastructure.vectors.index_files import SearchIndexError
from eval.collect import (
    collect_live,
    load_run,
    pending_configs,
    run_identity,
)
from eval.freeze import GOLD, load_gold
from eval.funnel import CAUSES, FOUND, losses
from eval.metrics import SEED
from eval.passages import core_chunks, source_line
from eval.retrievers import CONFIGS, InvalidRun
from eval.score import complete_questions, score_run

# Misses hold corpus text, so everything stays in the ignored folder.
RUN = ROOT / "docs" / "eval" / "run.json"
SNIPPET = 200
SHOWN = ("mrr@10", "hit@1", "hit@5", "hit@16", "recall@5", "recall@16",
         "precision@5")


def print_plan(gold: list[dict], run: dict) -> None:
    pending = {}
    for entry in gold:
        names = pending_configs(run["questions"].get(entry["id"]))
        if names:
            pending[entry["id"]] = names

    reranks = sum("F" in names for names in pending.values())
    analyses = sum("analysis" not in run["questions"].get(name, {})
                   for name in pending)
    print(f"{len(pending)} of {len(gold)} questions pending")
    print(f"planned: {analyses} analyzer calls (Haiku), {reranks} Cohere "
          "reranks, plus OpenAI query embeddings; "
          "failures are retried up to twice")


def run_collect(args: argparse.Namespace, 
                gold: list[dict],
                sha1: str
                ) -> None:
    run = load_run(args.run, run_identity(sha1))
    if args.sample:
        gold = random.Random(SEED).sample(gold, min(args.sample, len(gold)))

    print_plan(gold, run)
    if not args.yes:
        print("nothing sent; add --yes to run")
        return

    started = time.perf_counter()
    invalid = asyncio.run(collect_live(gold, run, args.run, args.jobs))
    print(f"done in {time.perf_counter() - started:.0f} s, {invalid} invalid")
    if invalid:
        raise SystemExit("run the same command again to retry them")


def print_scores(report: dict) -> None:
    print(f"\n{report['questions']} questions, chunk level")
    print("config " + " ".join(f"{name:>12}" for name in SHOWN))
    for config, metrics in report["chunk_level"].items():
        cells = [f"{metrics[name]['mean']:>12.3f}" for name in SHOWN]
        print(f"{config:<6} {' '.join(cells)}")
    ceiling = report["precision_ceilings"]["precision@5"]
    print(f"highest possible precision@5: {ceiling:.3f}")

    print("\nMRR@10 difference, 95 % interval, p (Holm for primary pairs)")
    for name, pair in report["comparisons"].items():
        p_value, label = pair["p_holm"], "primary"
        if p_value is None:
            p_value, label = pair["p"], "exploratory"
        verdict = "resolved" if p_value < 0.05 else "not resolved"
        print(f"{name:<5} {pair['difference']:+.3f} "
              f"[{pair['low']:+.3f}, {pair['high']:+.3f}] "
              f"p={p_value:.4f} {verdict} ({label})")


def write_misses(records: list[dict], 
                 by_id: dict[str, dict],
                 path: Path
                 ) -> None:
    """Lost passages with the top 5 returned, for the owner to inspect."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "question", "cause", "gold_ids", "gold_source",
                         "gold_text", "top_5"])
        for record in records:
            if record["cause"] == FOUND:
                continue
            seed = by_id[record["gold"][0]]
            top = [source_line(by_id[name]) if name in by_id else name
                   for name in record["top"]]
            writer.writerow([
                record["id"],
                record["question"],
                record["cause"],
                " ".join(record["gold"]),
                source_line(seed),
                " ".join(seed["text"].split())[:SNIPPET],
                "\n".join(top),
            ])


def run_score(args: argparse.Namespace, 
              gold: list[dict], 
              sha1: str,
              chunks: list[dict]
              ) -> None:
    if not args.run.exists():
        raise ValueError(f"{args.run} does not exist; run collect first")
    run = json.loads(args.run.read_text(encoding="utf-8"))
    if run["identity"]["gold_sha1"] != sha1:
        raise ValueError("the run used another gold set")
    if run["identity"]["configs"] != list(CONFIGS):
        raise ValueError("the run used other configs")

    report = score_run(gold, run, chunks)
    if report["left_out"]:
        print(f"WARNING: PARTIAL, {len(report['left_out'])} questions are "
              f"missing or invalid: {' '.join(report['left_out'])}")
    print_scores(report)

    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    doc_of = {name: chunk["doc_id"] for name, chunk in by_id.items()}
    complete, _ = complete_questions(gold, run)
    records = losses(complete, run["questions"], doc_of)
    counts = Counter(record["cause"] for record in records)
    report["funnel"] = {cause: counts[cause] for cause in CAUSES}
    report["identity"] = run["identity"]
    report["commits"] = run["commits"]
    report["code_sha1"] = run["code_sha1"]

    print(f"\nwhere {len(records)} gold passages ended (F)")
    for cause in CAUSES:
        print(f"{cause:<24} {counts[cause]}")

    scores = args.run.with_name(f"{args.run.stem}_scores.json")
    misses = args.run.with_name(f"{args.run.stem}_misses.csv")
    scores.write_text(json.dumps(report, indent=1), encoding="utf-8")
    write_misses(records, by_id, misses)
    print(f"\nwrote {scores}\nwrote {misses}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Offline retrieval evaluation of configs "
                    + ", ".join(CONFIGS))
    commands = parser.add_subparsers(dest="command", required=True)
    collecting = commands.add_parser("collect", help="calls paid services")
    collecting.add_argument("--yes", action="store_true")
    collecting.add_argument("--sample", type=int, default=0)
    collecting.add_argument("--jobs", type=int, default=4,
                            choices=range(1, 9))
    scoring = commands.add_parser("score", help="no network")
    for command in (collecting, scoring):
        command.add_argument("--run", type=Path, default=RUN)
    args = parser.parse_args()

    chunks = list(core_chunks())
    sha1 = hashlib.sha1(GOLD.read_bytes()).hexdigest()
    try:
        gold = load_gold(GOLD, chunks)
        if args.command == "collect":
            run_collect(args, gold, sha1)
        else:
            run_score(args, gold, sha1, chunks)
    except (ValueError, InvalidRun, SearchIndexError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
