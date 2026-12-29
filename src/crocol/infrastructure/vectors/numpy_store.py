import logging
import time
from collections.abc import Callable
from functools import lru_cache

import numpy as np

from config.logging import elapsed_ms
from config.settings import BM25_WEIGHTS, CANDIDATES, RRF_K
from crocol.domains.policy.filter_spec import FilterSpec
from crocol.domains.services.fusion import rrf_merge
from crocol.infrastructure.vectors.embeddings import embed_query
from crocol.infrastructure.vectors.index_files import SearchIndex

LOGGER = logging.getLogger("crocol.vectors")
FILTER_FIELDS = ("collection", "doc_id", "chunk_type")

Embedder = Callable[[str], np.ndarray]

# cache embedding numPy arrays for the lifetime of the process; they are read-only and can be shared across threads.
@lru_cache(maxsize=256)
def cached_embedding(query: str) -> np.ndarray:
    """One paid call per distinct query text and process."""
    vector = embed_query(query)
    vector.setflags(write=False)
    return vector


def best_rows(scores: np.ndarray, 
              allowed: np.ndarray,
              limit: int
              ) -> np.ndarray:
    """Allowed rows by falling score; ties keep the corpus order."""
    rows = np.flatnonzero(allowed)
    order = np.argsort(-scores[rows], kind="stable")
    return rows[order[:limit]]


class NumpyVectorStore:
    """Exact dense search and BM25 over the corpus held in memory."""

    def __init__(self, index: SearchIndex,
                 embed: Embedder = cached_embedding) -> None:
        self._index = index
        self._embed = embed
        self._fields = {}
        for name in FILTER_FIELDS:
            values = [r["metadata"][name] for r in index.records]
            self._fields[name] = np.asarray(values)

    def count(self) -> int:
        return len(self._index.records)

    def chunk_id(self, row: int) -> str:
        return self._index.records[row]["id"]

    def allowed(self, spec: FilterSpec | None) -> np.ndarray:
        """Boolean mask of the chunks a filter keeps."""
        mask = np.ones(self.count(), dtype=bool)
        if spec is None:
            return mask

        if spec.collections:
            mask &= np.isin(self._fields["collection"], spec.collections)
        if spec.exclude_doc_ids:
            mask &= ~np.isin(self._fields["doc_id"], spec.exclude_doc_ids)
        if spec.chunk_types:
            mask &= np.isin(self._fields["chunk_type"], spec.chunk_types)
        for key, value in spec.equals.items():
            mask &= np.asarray([r["metadata"][key] == value
                                for r in self._index.records])
        return mask

    def dense_rows(self, query: str, 
                   allowed: np.ndarray,
                   limit: int = CANDIDATES
                   ) -> np.ndarray:
        """Unit vectors, so the product with the query is the cosine."""
        scores = self._index.vectors @ self._embed(query)
        return best_rows(scores, allowed, limit)

    def bm25_rows(self, query: str, 
                  allowed: np.ndarray,
                  limit: int = CANDIDATES
                  ) -> np.ndarray:
        """Only chunks sharing a term with the query are ranked."""
        scores = self._index.lexical.scores(query)
        return best_rows(scores, allowed & (scores > 0), limit)

    def _result(self, row: int, score: float) -> dict:
        record = self._index.records[row]
        return {
            "id": record["id"],
            "document": record["text"],
            "metadata": record["metadata"],
            "score": score,
        }

    def search(
        self,
        query: str,
        query_type: str = "conceptual",
        bm25_query: str | None = None,
        spec: FilterSpec | None = None,
        limit: int = 10,
    ) -> list[dict]:
        """RRF of dense and BM25; one channel is enough to be returned."""
        started = time.perf_counter()
        allowed = self.allowed(spec)
        channels = [
            self.dense_rows(query, allowed),
            self.bm25_rows(bm25_query or query, allowed),
        ]
        lists = [[{"id": int(row)} for row in rows] for rows in channels]
        fused = rrf_merge(lists, [1.0, BM25_WEIGHTS[query_type]],
                          k=RRF_K, limit=limit)

        LOGGER.info("numpy search type=%s filtered=%s limit=%d dense=%d "
                    "bm25=%d rows=%d ms=%d", 
                    query_type, spec is not None,
                    limit, len(channels[0]), 
                    len(channels[1]), 
                    len(fused),
                    elapsed_ms(started))
        
        return [self._result(row["id"], row["fused_score"]) for row in fused]
