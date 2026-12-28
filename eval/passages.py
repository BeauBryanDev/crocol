import json
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path

from config.settings import (
    CORE_COLLECTIONS,
    ROOT,
    default_excluded_sources,
)

CHUNKS = ROOT / "chunks" / "chunks.jsonl"
MARKER_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def fold(text: str) -> str:
    """Lowercase, accent-free text without page markers or extra spaces."""
    decomposed = unicodedata.normalize("NFKD", MARKER_RE.sub(" ", text))
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def words(text: str) -> list[str]:
    return re.findall(r"\w+", fold(text))


def core_chunks(path: Path = CHUNKS) -> Iterator[dict]:
    """Chunks a default search can return."""
    excluded = set(default_excluded_sources())
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            chunk = json.loads(line)
            if chunk["collection"] not in CORE_COLLECTIONS:
                continue
            if chunk["source_path"] not in excluded:
                yield chunk


def longest_shared_run(question: str, source: str) -> int:
    """Longest run of consecutive words the question copies."""
    asked = words(question)
    text = f" {' '.join(words(source))} "

    longest = 0
    for start in range(len(asked)):
        size = longest + 1
        while start + size <= len(asked):
            if f" {' '.join(asked[start:start + size])} " not in text:
                break
            longest = size
            size += 1
    return longest


def gold_group(seed: dict, quote: str, chunks: list[dict]) -> list[str]:
    """Seed, its exact copies, and same-document chunks with the quote."""
    wanted = fold(quote)
    if not wanted or wanted not in fold(seed["text"]):
        raise ValueError(f"quote not verbatim in {seed['chunk_id']}")

    group = []
    for chunk in chunks:
        copy = chunk["text"] == seed["text"]
        same_source = chunk["source_path"] == seed["source_path"]
        if copy or (same_source and wanted in fold(chunk["text"])):
            group.append(chunk["chunk_id"])
    return group


def find(terms: list[str], chunks: list[dict]) -> list[dict]:
    """Passages holding every term, the most mentions first."""
    wanted = [fold(term) for term in terms]
    scored = []
    for chunk in chunks:
        text = fold(chunk["text"])
        counts = [text.count(term) for term in wanted]
        if all(counts):
            scored.append((sum(counts), chunk))

    scored.sort(key=mentions, reverse=True)
    return [chunk for _, chunk in scored]


def mentions(item: tuple[int, dict]) -> int:
    return item[0]


def source_line(chunk: dict) -> str:
    page = chunk["page_start"]
    return f"{chunk['citation']}, {chunk['source_path']}, p. {page}"
