import math
import random
from collections.abc import Collection, Sequence

RESAMPLES = 10_000
CONFIDENCE = 0.95
SEED = 42
TOLERANCE = 1e-12

# One group per passage the question needs. The ids inside a group are
# interchangeable: exact copies, or chunks holding the same quote.
GoldGroups = Sequence[Collection[str]]


def check_inputs(gold: GoldGroups, k: int) -> None:
    if k < 1:
        raise ValueError("k must be at least 1")
    if not gold or not all(gold):
        raise ValueError("gold needs at least one non-empty group")


def group_ranks(ranked: Sequence[str],
                gold: GoldGroups,
                k: int) -> list[int | None]:
    """Best 1-based rank of each gold group in the top k, else None."""
    check_inputs(gold, k)
    top = ranked[:k]

    ranks: list[int | None] = []
    for group in gold:
        found = None
        for rank, item in enumerate(top, 1):
            if item in group:
                found = rank
                break
        ranks.append(found)

    return ranks


def hit_at_k(ranked: Sequence[str], 
             gold: GoldGroups, 
             k: int
             ) -> float:
    """1.0 when any gold passage is in the top k."""
    ranks = group_ranks(ranked, gold, k)
    return float(any(rank is not None for rank in ranks))


def recall_at_k(ranked: Sequence[str], 
                gold: GoldGroups, 
                k: int
                ) -> float:
    """Share of the needed passages found in the top k."""
    ranks = group_ranks(ranked, gold, k)
    found = [rank for rank in ranks if rank is not None]
    return len(found) / len(ranks)


def precision_at_k(ranked: Sequence[str], 
                   gold: GoldGroups, 
                   k: int
                   ) -> float:
    """Share of the k slots holding a gold chunk; empty slots are misses."""
    check_inputs(gold, k)
    relevant = set().union(*gold)
    return len(relevant.intersection(ranked[:k])) / k


def precision_ceiling(gold: GoldGroups, k: int) -> float:
    """Highest precision at k that the labelled chunks allow."""
    check_inputs(gold, k)
    return min(k, len(set().union(*gold))) / k


def all_found_at_k(ranked: Sequence[str], 
                   gold: GoldGroups, k: int
                   ) -> float:
    """1.0 when every needed passage is in
    the top k."""
    ranks = group_ranks(ranked, gold, k)
    return float(all(rank is not None for rank in ranks))


def reciprocal_rank(ranked: Sequence[str],
                    gold: GoldGroups,
                    k: int = 10
                    ) -> float:
    """1 / rank of the first gold passage, 0.0 when none is in the top k."""
    ranks = group_ranks(ranked, gold, k)
    found = [rank for rank in ranks if rank is not None]
    return 1.0 / min(found) if found else 0.0


def mean(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("mean of no values")
    return math.fsum(values) / len(values)


def percentile(ordered: Sequence[float], 
               share: float
               ) -> float:
    """Linear interpolation between the closest ranks of sorted values."""
    position = share * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def bootstrap_ci(values: Sequence[float],
                 resamples: int = RESAMPLES,
                 confidence: float = CONFIDENCE,
                 seed: int = SEED
                 ) -> tuple[float, float]:
    """Percentile interval of the mean, resampling questions."""
    if not values:
        raise ValueError("bootstrap of no values")

    rng = random.Random(seed)
    means = []
    for _ in range(resamples):
        means.append(mean(rng.choices(values, k=len(values))))
    means.sort()

    tail = (1 - confidence) / 2
    return percentile(means, tail), percentile(means, 1 - tail)


def paired_differences(first: Sequence[float],
                       second: Sequence[float]
                       ) -> list[float]:
    """first - second per question; both follow the same question order."""
    if not first or len(first) != len(second):
        raise ValueError("paired scores need the same non-zero length")
    return [a - b for a, b in zip(first, second)]


def sign_flip_test(first: Sequence[float],
                   second: Sequence[float],
                   resamples: int = RESAMPLES,
                   seed: int = SEED
                   ) -> float:
    """Two-sided paired permutation p-value for a difference in means."""
    differences = paired_differences(first, second)
    observed = abs(math.fsum(differences))

    rng = random.Random(seed)
    extreme = 0
    for _ in range(resamples):
        signs = rng.choices((-1, 1), k=len(differences))
        flipped = [s * d for s, d in zip(signs, differences)]
        if abs(math.fsum(flipped)) >= observed - TOLERANCE:
            extreme += 1

    # The observed labelling counts as one draw, so p is never zero.
    return (extreme + 1) / (resamples + 1)


def mcnemar_exact(first: Sequence[float],
                  second: Sequence[float]
                  ) -> tuple[int, int, float]:
    """Questions only first hits, only second hits, two-sided p-value."""
    differences = paired_differences(first, second)
    if not {*first, *second} <= {0.0, 1.0}:
        raise ValueError("McNemar needs scores of 0 or 1")

    wins = sum(1 for d in differences if d > 0)
    losses = sum(1 for d in differences if d < 0)
    discordant = wins + losses

    tail = 0
    for i in range(min(wins, losses) + 1):
        tail += math.comb(discordant, i)

    return wins, losses, min(1.0, 2 * tail / 2 ** discordant)


def holm(p_values: dict[str, float]) -> dict[str, float]:
    """Holm-adjusted p-values, comparable with the unadjusted alpha."""
    ordered = sorted(p_values, key=p_values.get)

    adjusted: dict[str, float] = {}
    running = 0.0
    for position, name in enumerate(ordered):
        scaled = p_values[name] * (len(ordered) - position)
        running = max(running, min(1.0, scaled))
        adjusted[name] = running

    return {name: adjusted[name] for name in p_values}
