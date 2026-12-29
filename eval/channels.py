from collections.abc import Iterable

from config.settings import BM25_WEIGHTS, RRF_K
from crocol.application.tools.text_search import spec_for
from crocol.domains.services.fusion import rrf_merge
from crocol.infrastructure.vectors.numpy_store import NumpyVectorStore

SINGLE_LIMIT = 50


class ChannelSearch:
    """Rankings that production search does not return on their own."""

    def __init__(self, store: NumpyVectorStore) -> None:
        self._store = store
        self._allowed = store.allowed(spec_for("core", "prose_tables"))

    def _ids(self, rows: Iterable[int]) -> list[str]:
        return [self._store.chunk_id(int(row)) for row in rows]

    def dense(self, query: str) -> list[str]:
        rows = self._store.dense_rows(query, self._allowed)
        return self._ids(rows[:SINGLE_LIMIT])

    def bm25(self, query: str) -> list[str]:
        rows = self._store.bm25_rows(query, self._allowed)
        return self._ids(rows[:SINGLE_LIMIT])

    def both(self, query: str, query_type: str,
             bm25_query: str) -> list[str]:
        """The rule Chroma documented: chunks in both top lists only."""
        dense = self._store.dense_rows(query, self._allowed).tolist()
        bm25 = self._store.bm25_rows(bm25_query, self._allowed).tolist()
        lists = [[{"id": row} for row in rows] for rows in (dense, bm25)]
        fused = rrf_merge(lists, [1.0, BM25_WEIGHTS[query_type]], k=RRF_K)

        shared = set(dense) & set(bm25)
        kept = [row["id"] for row in fused if row["id"] in shared]
        return self._ids(kept[:SINGLE_LIMIT])
