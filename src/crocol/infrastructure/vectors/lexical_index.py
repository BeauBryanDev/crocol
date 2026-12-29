from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

import numpy as np
import snowballstemmer

from config.settings import BM25_B, BM25_K1, BM25_TOKEN_MAX
from crocol.domains.services.lexical import normalize_lexical


STEMMER = snowballstemmer.stemmer("english")
# The stemmer keeps state between steps and searches run in threads.
STEMMER_LOCK = Lock()


@lru_cache(maxsize=200_000)
def stem(word: str) -> str:
    with STEMMER_LOCK:
        return STEMMER.stemWord(word)


def lexical_terms(lexical_text: str) -> list[str]:
    """Stemmed terms of text already passed through normalize_lexical."""
    words = [w for w in lexical_text.split() if len(w) <= BM25_TOKEN_MAX]
    return [stem(word) for word in words]


@dataclass(frozen=True)
class LexicalIndex:
    """BM25 postings: term t owns rows[starts[t]:starts[t + 1]]."""
    vocabulary: dict[str, int]
    starts: np.ndarray
    rows: np.ndarray
    weights: np.ndarray
    size: int

    def scores(self, query: str) -> np.ndarray:
        """BM25 of every chunk; each distinct query term counts once."""
        scores = np.zeros(self.size, dtype=np.float32)
        for term in dict.fromkeys(lexical_terms(normalize_lexical(query))):
            position = self.vocabulary.get(term)
            if position is None:
                continue
            span = slice(self.starts[position], self.starts[position + 1])
            scores[self.rows[span]] += self.weights[span]
        return scores


def inverse_frequency(holding: np.ndarray, size: int) -> np.ndarray:
    """ln(1 + (N - n + 0.5) / (n + 0.5)): rare terms weigh more."""
    return np.log1p((size - holding + 0.5) / (holding + 0.5))


def saturated_frequency(counts: np.ndarray, 
                        lengths: np.ndarray,
                        average: float
                        ) -> np.ndarray:
    """tf (k1 + 1) / (tf + k1 (1 - b + b |d| / avgdl))."""
    norm = BM25_K1 * (1 - BM25_B + BM25_B * lengths / average)
    return counts * (BM25_K1 + 1) / (counts + norm)


def build_lexical_index(lexical_texts: Iterable[str]) -> LexicalIndex:
    vocabulary: dict[str, int] = {}
    terms, rows, counts, lengths = [], [], [], []

    for row, text in enumerate(lexical_texts):
        found = lexical_terms(text)
        lengths.append(len(found))
        for term, count in Counter(found).items():
            terms.append(vocabulary.setdefault(term, len(vocabulary)))
            rows.append(row)
            counts.append(count)
    if not terms:
        raise ValueError("no terms to index")

    term_ids = np.asarray(terms, dtype=np.int64)
    order = np.argsort(term_ids, kind="stable")
    row_ids = np.asarray(rows, dtype=np.int32)[order]
    holding = np.bincount(term_ids, minlength=len(vocabulary))
    length_of = np.asarray(lengths, dtype=np.float64)

    weights = saturated_frequency(
        np.asarray(counts, dtype=np.float64)[order],
        length_of[row_ids],
        float(length_of.mean()),
    )
    weights *= np.repeat(inverse_frequency(holding, len(lengths)), holding)

    return LexicalIndex(
        vocabulary=vocabulary,
        starts=np.concatenate(([0], np.cumsum(holding))),
        rows=row_ids,
        weights=weights.astype(np.float32),
        size=len(lengths),
    )
