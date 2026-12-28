import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from config.settings import EMBED_DIMS, EMBED_MODEL, PIPELINE_VERSION
from crocol.infrastructure.vectors.lexical_index import LexicalIndex

MANIFEST = "manifest.json"
VECTORS = "vectors.npy"
CHUNKS = "chunks.jsonl"
VOCABULARY = "vocabulary.json"
STARTS = "bm25_starts.npy"
ROWS = "bm25_rows.npy"
WEIGHTS = "bm25_weights.npy"
FILES = (VECTORS, CHUNKS, VOCABULARY, STARTS, ROWS, WEIGHTS)
NORM_TOLERANCE = 1e-3


class SearchIndexError(RuntimeError):
    """The search index is missing, damaged or built for another setup."""


@dataclass(frozen=True)
class SearchIndex:
    """Row i of the matrix, the postings and the records is one chunk."""
    vectors: np.ndarray
    lexical: LexicalIndex
    records: list[dict]


def identity(count: int) -> dict:
    return {
        "chunks": count,
        "embed_model": EMBED_MODEL,
        "embed_dims": EMBED_DIMS,
        "pipeline_version": PIPELINE_VERSION,
    }


def check_index(index: SearchIndex) -> None:
    """Raise unless every part describes the same chunks."""
    count = len(index.records)
    if index.vectors.shape != (count, EMBED_DIMS):
        raise SearchIndexError(f"vectors {index.vectors.shape} for "
                               f"{count} chunks")
    if index.lexical.size != count:
        raise SearchIndexError("BM25 postings cover another number of chunks")
    if len({record["id"] for record in index.records}) != count:
        raise SearchIndexError("repeated chunk ids")

    norms = np.linalg.norm(index.vectors, axis=1)
    if not np.all(np.abs(norms - 1) < NORM_TOLERANCE):
        raise SearchIndexError("vectors are not unit length")


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_array(path: Path, array: np.ndarray) -> None:
    with path.open("wb") as handle:
        np.save(handle, array, allow_pickle=False)


def write_records(path: Path, records: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def save_index(index: SearchIndex, folder: Path) -> dict:
    """Write every file, the manifest last, so a cut run never loads."""
    check_index(index)
    folder.mkdir(parents=True, exist_ok=True)
    partial = {name: folder / f"{name}.tmp" for name in (*FILES, MANIFEST)}

    write_array(partial[VECTORS], index.vectors)
    write_records(partial[CHUNKS], index.records)
    partial[VOCABULARY].write_text(
        json.dumps(list(index.lexical.vocabulary), ensure_ascii=False),
        encoding="utf-8")
    write_array(partial[STARTS], index.lexical.starts)
    write_array(partial[ROWS], index.lexical.rows)
    write_array(partial[WEIGHTS], index.lexical.weights)

    manifest = {
        **identity(len(index.records)),
        "sha256": {name: file_sha256(partial[name]) for name in FILES},
    }
    partial[MANIFEST].write_text(json.dumps(manifest, indent=1),
                                 encoding="utf-8")
    for name in (*FILES, MANIFEST):
        os.replace(partial[name], folder / name)
    return manifest


def read_manifest(folder: Path) -> dict:
    """Manifest of a folder whose files are all present and unchanged."""
    path = folder / MANIFEST
    if not path.is_file():
        raise SearchIndexError(f"no search index in {folder}; run "
                          "pipelines/build_index.py")

    manifest = json.loads(path.read_text(encoding="utf-8"))
    expected = identity(manifest.get("chunks", 0))
    if any(manifest.get(key) != expected[key] for key in expected):
        raise SearchIndexError("the index was built with other settings; "
                               "rebuild it")

    for name in FILES:
        file = folder / name
        if not file.is_file():
            raise SearchIndexError(f"{name} is missing from the index")
        if file_sha256(file) != manifest["sha256"].get(name):
            raise SearchIndexError(f"{name} does not match the manifest")
    return manifest


def load_index(folder: Path) -> SearchIndex:
    manifest = read_manifest(folder)
    with (folder / CHUNKS).open(encoding="utf-8") as lines:
        records = [json.loads(line) for line in lines]
    terms = json.loads((folder / VOCABULARY).read_text(encoding="utf-8"))

    index = SearchIndex(
        vectors=np.load(folder / VECTORS, allow_pickle=False),
        lexical=LexicalIndex(
            vocabulary={term: i for i, term in enumerate(terms)},
            starts=np.load(folder / STARTS, allow_pickle=False),
            rows=np.load(folder / ROWS, allow_pickle=False),
            weights=np.load(folder / WEIGHTS, allow_pickle=False),
            size=manifest["chunks"],
        ),
        records=records,
    )
    check_index(index)
    return index
