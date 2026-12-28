import argparse
import sys
import time
from pathlib import Path

import numpy as np

from config.settings import BM25_SOURCE_KEY, INDEX_DIR, ROOT
from crocol.infrastructure.vectors.index_files import (
    SearchIndex,
    SearchIndexError,
    load_index,
    save_index,
)
from crocol.infrastructure.vectors.lexical_index import build_lexical_index
from embeddings import content_hash, load_cache, read_chunks

DESCRIPTION = (
    "Build the in-memory search index (vectors, BM25 postings, chunk "
    "records) from chunks/. No service is called: run "
    "pipelines/embeddings.py first when chunks changed. Usage: "
    "magdalena/bin/python pipelines/build_index.py [--dry-run]"
)
METADATA_FIELDS = (
    "doc_id",
    "source_path",
    "citation",
    "title",
    "collection",
    "doc_type",
    "chunk_type",
    "heading_path",
    "page_start",
    "page_end",
    "table_id",
    "article",
    "clause",
    "area",
)


def cached_vectors(chunks: list[dict]) -> np.ndarray:
    """Vectors in chunk order; refuses chunks changed since embedding."""
    cache, matrix = load_cache()
    rows, stale = [], 0
    for chunk in chunks:
        entry = cache.get(chunk["chunk_id"])
        if entry is None or entry["hash"] != content_hash(
                chunk["embed_text"]):
            stale += 1
            continue
        rows.append(entry["row"])

    if stale:
        raise SearchIndexError(f"{stale} chunks have no current vector; run "
                               "pipelines/embeddings.py (paid)")
    return matrix[rows]


def record_of(chunk: dict) -> dict:
    return {
        "id": chunk["chunk_id"],
        "text": chunk["text"],
        "metadata": {name: chunk[name] for name in METADATA_FIELDS},
    }


def build(chunks: list[dict]) -> SearchIndex:
    return SearchIndex(
        vectors=cached_vectors(chunks),
        lexical=build_lexical_index(c[BM25_SOURCE_KEY] for c in chunks),
        records=[record_of(chunk) for chunk in chunks],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--chunks", type=Path,
                        default=ROOT / "chunks" / "chunks.jsonl")
    parser.add_argument("--out", type=Path, default=INDEX_DIR)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    started = time.perf_counter()
    try:
        index = build(read_chunks(args.chunks))
        if not args.dry_run:
            save_index(index, args.out)
            index = load_index(args.out)
    except SearchIndexError as error:
        sys.exit(str(error))

    where = "dry run, nothing written" if args.dry_run else str(args.out)
    print(f"{len(index.records)} chunks, {len(index.lexical.vocabulary)} "
          f"terms, {len(index.lexical.rows)} postings "
          f"({time.perf_counter() - started:.1f} s): {where}")


if __name__ == "__main__":
    main()
