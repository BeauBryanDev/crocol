import pytest
from scipy.stats import binomtest

from eval.metrics import (
    all_found_at_k,
    bootstrap_ci,
    group_ranks,
    hit_at_k,
    holm,
    mcnemar_exact,
    mean,
    percentile,
    precision_at_k,
    precision_ceiling,
    recall_at_k,
    reciprocal_rank,
    sign_flip_test,
)

RANKED = ["a", "b", "c", "d", "e"]


def test_first_gold_passage_sets_the_reciprocal_rank() -> None:
    assert reciprocal_rank(RANKED, [{"c"}]) == pytest.approx(1 / 3)
    assert reciprocal_rank(RANKED, [{"e"}, {"b"}]) == 0.5
    assert reciprocal_rank(RANKED, [{"x"}]) == 0.0


def test_cutoff_is_inclusive() -> None:
    assert hit_at_k(RANKED, [{"c"}], 3) == 1.0
    assert hit_at_k(RANKED, [{"c"}], 2) == 0.0
    assert reciprocal_rank(RANKED, [{"c"}], 2) == 0.0


def test_copies_of_a_passage_count_once() -> None:
    copies = [{"b", "d"}]
    assert group_ranks(RANKED, copies, 5) == [2]
    assert recall_at_k(RANKED, copies, 5) == 1.0


def test_multi_hop_needs_every_passage() -> None:
    gold = [{"a"}, {"d"}]
    assert hit_at_k(RANKED, gold, 3) == 1.0
    assert recall_at_k(RANKED, gold, 3) == 0.5
    assert all_found_at_k(RANKED, gold, 3) == 0.0
    assert all_found_at_k(RANKED, gold, 4) == 1.0


def test_precision_counts_gold_chunks_over_k() -> None:
    gold = [{"a"}, {"a", "d"}]
    assert precision_at_k(RANKED, gold, 1) == 1.0
    assert precision_at_k(RANKED, gold, 4) == 0.5
    assert precision_at_k(RANKED, gold, 10) == 0.2
    assert precision_at_k([], gold, 5) == 0.0


def test_precision_ceiling_depends_on_the_labels() -> None:
    gold = [{"a"}, {"a", "d"}]
    assert precision_ceiling(gold, 1) == 1.0
    assert precision_ceiling(gold, 5) == 0.4


def test_empty_result_scores_zero() -> None:
    assert hit_at_k([], [{"a"}], 5) == 0.0
    assert recall_at_k([], [{"a"}], 5) == 0.0


@pytest.mark.parametrize(("gold", "k"), [([], 5), ([set()], 5), ([{"a"}], 0)])
def test_invalid_input_raises_instead_of_scoring(gold: list, k: int) -> None:
    with pytest.raises(ValueError):
        hit_at_k(RANKED, gold, k)


def test_percentile_interpolates() -> None:
    assert percentile([0.0, 1.0, 2.0, 3.0], 0.5) == 1.5
    assert percentile([0.0, 1.0, 2.0, 3.0], 1.0) == 3.0


def test_bootstrap_matches_the_normal_approximation() -> None:
    hits = [1.0] * 45 + [0.0] * 15
    low, high = bootstrap_ci(hits)
    assert low == pytest.approx(0.75 - 0.11, abs=0.02)
    assert high == pytest.approx(0.75 + 0.11, abs=0.02)
    assert (low, high) == bootstrap_ci(hits)


def test_bootstrap_of_a_constant_has_no_width() -> None:
    assert bootstrap_ci([0.5] * 20, resamples=100) == (0.5, 0.5)


def test_sign_flip_approaches_the_exact_value() -> None:
    # Only the all-plus and all-minus flips are as extreme: 2 / 2**6.
    p_value = sign_flip_test([1.0] * 6, [0.0] * 6)
    assert p_value == pytest.approx(2 / 64, abs=0.006)


def test_sign_flip_without_difference_is_one() -> None:
    scores = [0.5, 1.0, 0.0]
    assert sign_flip_test(scores, scores, 200) == 1.0


@pytest.mark.parametrize(("wins", "losses"), [(8, 1), (10, 2), (3, 3)])
def test_mcnemar_matches_the_binomial_test(wins: int, losses: int) -> None:
    first = [1.0] * wins + [0.0] * losses + [1.0] * 5
    second = [0.0] * wins + [1.0] * losses + [1.0] * 5
    expected = binomtest(wins, wins + losses, 0.5).pvalue
    assert mcnemar_exact(first, second)[:2] == (wins, losses)
    assert mcnemar_exact(first, second)[2] == pytest.approx(expected)


def test_mcnemar_edge_cases() -> None:
    assert mcnemar_exact([1.0, 0.0], [1.0, 0.0]) == (0, 0, 1.0)
    with pytest.raises(ValueError):
        mcnemar_exact([0.5], [1.0])


def test_unpaired_scores_are_refused() -> None:
    with pytest.raises(ValueError):
        sign_flip_test([1.0, 0.0], [1.0])
    with pytest.raises(ValueError):
        mean([])


def test_holm_scales_and_stays_monotonic() -> None:
    adjusted = holm({"a": 0.04, "b": 0.01, "c": 0.03, "d": 0.5})
    assert list(adjusted) == ["a", "b", "c", "d"]
    assert adjusted["b"] == pytest.approx(0.04)
    assert adjusted["c"] == pytest.approx(0.09)
    assert adjusted["a"] == pytest.approx(0.09)
    assert adjusted["d"] == pytest.approx(0.5)
