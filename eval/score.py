from collections import defaultdict

from eval.collect import pending_configs
from eval.metrics import (
    all_found_at_k,
    bootstrap_ci,
    hit_at_k,
    holm,
    mcnemar_exact,
    mean,
    paired_differences,
    precision_at_k,
    precision_ceiling,
    recall_at_k,
    reciprocal_rank,
    sign_flip_test,
)
from eval.retrievers import CONFIGS

CUTOFFS = (1, 3, 5, 10, 16)
PRIMARY = (("C", "A"), ("C", "B"), ("D", "C"), ("F", "E"))
EXPLORATORY = (("C2", "C"),)
MULTI_PASSAGE = ("multi_hop", "conflict")
SPLITS = ("scope", "language", "type")


def complete_questions(gold: list[dict],
                       run: dict) -> tuple[list[dict], list[str]]:
    """Questions valid in every config, and the ids left out."""
    complete, left_out = [], []
    for entry in gold:
        if pending_configs(run["questions"].get(entry["id"])):
            left_out.append(entry["id"])
        else:
            complete.append(entry)
    return complete, left_out


def page_groups(gold: list[list[str]], 
                by_id: dict[str, dict],
                by_source: dict[str, list[dict]]
                ) -> list[set[str]]:
    """Each gold group plus same-document chunks on overlapping pages."""
    groups = []
    for group in gold:
        wide = set(group)
        for chunk_id in group:
            seed = by_id[chunk_id]
            for chunk in by_source[seed["source_path"]]:
                if (chunk["page_start"] <= seed["page_end"]
                        and chunk["page_end"] >= seed["page_start"]):
                    wide.add(chunk["chunk_id"])
        groups.append(wide)
    return groups


def page_gold(gold: list[dict], 
              chunks: list[dict]
              ) -> list[dict]:
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    by_source = defaultdict(list)
    for chunk in chunks:
        by_source[chunk["source_path"]].append(chunk)

    wide = []
    for entry in gold:
        groups = page_groups(entry["gold"], by_id, by_source)
        wide.append({**entry, "gold": groups})
    return wide


def question_scores(gold: list[dict],
                    run: dict,
                    config: str
                    ) -> dict[str, list[float]]:
    """Every metric per question, in gold order."""
    scores = defaultdict(list)
    for entry in gold:
        result = run["questions"][entry["id"]]["results"][config]
        ranked, groups = result["ranked"], entry["gold"]
        scores["mrr@10"].append(reciprocal_rank(ranked, groups, 10))
        for k in CUTOFFS:
            scores[f"hit@{k}"].append(hit_at_k(ranked, groups, k))
            scores[f"recall@{k}"].append(recall_at_k(ranked, groups, k))
            scores[f"precision@{k}"].append(
                precision_at_k(ranked, groups, k))
        if entry["type"] in MULTI_PASSAGE:
            scores["all_found@16"].append(all_found_at_k(ranked, groups, 16))
    return dict(scores)


def summary_of(scores: dict[str, list[float]]) -> dict[str, dict]:
    summary = {}
    for name, values in scores.items():
        low, high = bootstrap_ci(values)
        summary[name] = {
            "mean": mean(values),
            "low": low,
            "high": high,
            "n": len(values),
        }
    return summary


def compare(first: dict, second: dict) -> dict:
    """Paired MRR@10 difference, and hit@5 wins and losses."""
    left, right = first["mrr@10"], second["mrr@10"]
    differences = paired_differences(left, right)
    low, high = bootstrap_ci(differences)
    wins, losses, hit_p = mcnemar_exact(first["hit@5"], second["hit@5"])
    return {
        "difference": mean(differences),
        "low": low,
        "high": high,
        "p": sign_flip_test(left, right),
        "hit5_wins": wins,
        "hit5_losses": losses,
        "hit5_p": hit_p,
    }


def comparisons(scores: dict[str, dict]) -> dict[str, dict]:
    """Primary pairs get Holm-adjusted p-values; the rest stay raw."""
    pairs = {}
    for first, second in PRIMARY + EXPLORATORY:
        pairs[f"{first}-{second}"] = compare(scores[first], scores[second])

    names = [f"{first}-{second}" for first, second in PRIMARY]
    adjusted = holm({name: pairs[name]["p"] for name in names})
    for name, pair in pairs.items():
        pair["p_holm"] = adjusted.get(name)
    return pairs


def split_means(gold: list[dict], 
                scores: dict[str, dict]
                ) -> dict:
    """Descriptive MRR@10 and hit@5 count per scope, language and type."""
    splits: dict[str, dict] = {}
    for field in SPLITS:
        for value in sorted({entry[field] for entry in gold}):
            rows = [i for i, e in enumerate(gold) if e[field] == value]
            cell = {"n": len(rows)}
            for config in CONFIGS:
                mrr = [scores[config]["mrr@10"][i] for i in rows]
                hits = [scores[config]["hit@5"][i] for i in rows]
                cell[config] = {"mrr@10": mean(mrr), "hits@5": int(sum(hits))}
            splits[f"{field}={value}"] = cell
    return splits


def score_run(gold: list[dict], 
              run: dict, 
              chunks: list[dict]
              ) -> dict:
    """All scores of a saved run over the questions valid everywhere."""
    complete, left_out = complete_questions(gold, run)
    if not complete:
        raise ValueError("no question is valid in every config")

    wide = page_gold(complete, chunks)
    scores = {c: question_scores(complete, run, c) for c in CONFIGS}
    pages = {c: question_scores(wide, run, c) for c in CONFIGS}

    ceilings = {}
    for k in CUTOFFS:
        best = [precision_ceiling(entry["gold"], k) for entry in complete]
        ceilings[f"precision@{k}"] = mean(best)

    return {
        "questions": len(complete),
        "left_out": left_out,
        "chunk_level": {c: summary_of(scores[c]) for c in CONFIGS},
        "page_level": {c: summary_of(pages[c]) for c in CONFIGS},
        "precision_ceilings": ceilings,
        "comparisons": comparisons(scores),
        "splits": split_means(complete, scores),
    }
