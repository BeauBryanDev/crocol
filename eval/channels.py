from typing import Any

from chromadb import K, Knn, Rrf, Search

from config.settings import BM25_KEY, BM25_WEIGHTS, CANDIDATES, RRF_K
from crocol.application.tools.text_search import spec_for
from crocol.infrastructure.vectors.bm25 import encode_query
from crocol.infrastructure.vectors.chroma_filters import to_where
from crocol.infrastructure.vectors.chroma_store import dense_query

SINGLE_LIMIT = 50
# Rank given to a chunk one channel missed: its RRF gain is about zero.
MISSING_RANK = 1_000_000.0


def dense_rank(query: str, 
               missing: float | None = None
               ) -> Knn:
    
    return Knn(
        query=list(dense_query(query)),
        return_rank=True,
        limit=CANDIDATES,
        default=missing,
    )


def bm25_rank(query: str, 
              missing: float | None = None
              ) -> Knn:
    
    return Knn(
        query=encode_query(query),
        key=BM25_KEY,
        return_rank=True,
        limit=CANDIDATES,
        default=missing,
    )


class ChannelSearch:
    """Chroma rankings that the production store does not offer."""

    def __init__(self, collection: Any) -> None:
        self._collection = collection

    def _ids(self, rank: Knn | Rrf) -> list[str]:
        where = to_where(spec_for("core", "prose_tables"))
        search = Search().rank(rank).limit(SINGLE_LIMIT).select(K.SCORE)
        rows = self._collection.search(search.where(where)).rows()[0]
        return [row["id"] for row in rows]

    def dense(self, query: str) -> list[str]:
        return self._ids(dense_rank(query))

    def bm25(self, query: str) -> list[str]:
        return self._ids(bm25_rank(query))

    def union(self, query: str, query_type: str,
              bm25_query: str) -> list[str]:
        """Production fusion, plus the chunks only one channel found."""
        return self._ids(Rrf(
            ranks=[
                dense_rank(query, MISSING_RANK),
                bm25_rank(bm25_query, MISSING_RANK),
            ],
            weights=[1.0, BM25_WEIGHTS[query_type]],
            k=RRF_K,
        ))
