from collections import Counter

from config.roles import (
    CANDIDATE_PER_DOC_CAP,
    PER_DOC_CAP,
    RERANK_CANDIDATES,
)
from crocol.domains.services.fusion import rrf_merge

FOUND = "reached_grader"
NOT_RETRIEVED = "not_retrieved"
FUSION_CAP = "fusion_document_cap"
FUSION_RANK = "outranked_in_fusion"
RERANK_CAP = "final_document_cap"
RERANK_RANK = "outranked_by_reranker"
CAUSES = (
    FOUND,
    NOT_RETRIEVED,
    FUSION_CAP,
    FUSION_RANK,
    RERANK_CAP,
    RERANK_RANK,
)


def distinct_groups(gold: list[list[str]]) -> list[list[str]]:
    """Facts supported by the same chunks count as one passage."""
    unique = dict.fromkeys(tuple(group) for group in gold)
    return [list(group) for group in unique]


def capped(order: list[str], 
           group: list[str],
           doc_of: dict[str, str],
           cap: int, limit: int
           ) -> bool:
    """True when only the document cap kept the group out of the cut."""
    kept: Counter = Counter()
    for chunk_id in order:
        doc = doc_of.get(chunk_id, chunk_id)
        full = kept[doc] >= cap
        if chunk_id in group:
            return full
        if not full:
            kept[doc] += 1
        if sum(kept.values()) >= limit:
            return False
    return False


def merged_order(lists: list[list[str]]) -> list[str]:
    rows = [[{"id": name} for name in ranked] for ranked in lists]
    return [row["id"] for row in rrf_merge(rows, [1.0] * len(rows))]


def cause_of(group: list[str], 
             fused: dict, 
             final: dict,
             doc_of: dict[str, str]
             ) -> str:
    """Last stage of the production stack one gold passage survived."""
    wanted = set(group)
    if wanted & set(final["ranked"]):
        return FOUND

    if wanted & set(fused["ranked"]):
        limit = len(final["ranked"])
        if capped(final["reranked"], group, doc_of, PER_DOC_CAP, limit):
            return RERANK_CAP
        return RERANK_RANK

    order = merged_order(final["lists"])
    if not wanted & set(order):
        return NOT_RETRIEVED
    if capped(order, group, doc_of, CANDIDATE_PER_DOC_CAP,
              RERANK_CANDIDATES):
        return FUSION_CAP
    return FUSION_RANK


def losses(gold: list[dict], 
           rows: dict[str, dict],
           doc_of: dict[str, str]
           ) -> list[dict]:
    """One record per gold passage, with where it was lost."""
    records = []
    for entry in gold:
        results = rows[entry["id"]]["results"]
        for group in distinct_groups(entry["gold"]):
            records.append({
                "id": entry["id"],
                "question": entry["question"],
                "gold": group,
                "cause": cause_of(group, results["E"], results["F"], doc_of),
                "top": results["F"]["ranked"][:5],
            })
    return records
