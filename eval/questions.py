import argparse
import csv
import hashlib
import json
import random
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from config.settings import (
    CORE_COLLECTIONS,
    ROOT,
    default_excluded_sources,
)

CHUNKS = ROOT / "chunks" / "chunks.jsonl"
PRIVATE = ROOT / "docs" / "eval"
DRAFTS = PRIVATE / "draft_questions.json"
REVIEW = PRIVATE / "questions_review.csv"
REVIEW_FIELDS = (
    "id",
    "keep",
    "notes",
    "extra_gold_ids",
    "type",
    "collection",
    "language",
    "question",
    "answer_quotes",
    "sources",
    "gold_ids",
    "copied_words",
)
SEED = 42
MIN_TOKENS = 200
MAX_TOKENS = 900
MAX_SHARED_WORDS = 3
SKIP_HEADING_RE = re.compile(
    r"agradec|acknowledg|bibliogra|referenc|literature cited|contenido"
    r"|dedicatoria|lista de|list of|prologo|creditos|autores|indice",
)


def fold(text: str) -> str:
    """Lowercase, accent-free text with single spaces."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def words(text: str) -> list[str]:
    return re.findall(r"\w+", fold(text))


def text_sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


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


def eligible(chunk: dict) -> bool:
    """Prose long enough to hold an answer, outside front and back matter."""
    if chunk["chunk_type"] != "text":
        return False
    if not MIN_TOKENS <= chunk["tokens"] <= MAX_TOKENS:
        return False
    return not SKIP_HEADING_RE.search(fold(chunk["heading_path"] or ""))


def sample(chunks: list[dict],
           per_document: int,
           seed: int = SEED) -> list[dict]:
    """Seeded draw of up to per_document eligible chunks per source."""
    pool = sorted((c for c in chunks if eligible(c)), key=chunk_key)
    random.Random(seed).shuffle(pool)

    taken: Counter = Counter()
    chosen = []
    for chunk in pool:
        source = chunk["source_path"]
        if taken[source] < per_document:
            taken[source] += 1
            chosen.append(chunk)
    return chosen


def chunk_key(chunk: dict) -> str:
    return chunk["chunk_id"]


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


def source_line(chunk: dict) -> str:
    page = chunk["page_start"]
    return f"{chunk['citation']}, {chunk['source_path']}, p. {page}"


def review_row(draft: dict,
               by_id: dict[str, dict],
               chunks: list[dict]) -> dict:
    """One CSV row; raises when a quote is not in its passage."""
    quotes, sources, groups = [], [], []
    copied = 0
    for passage in draft["gold"]:
        group: set[str] = set()
        for chunk_id, quote in passage:
            seed = by_id[chunk_id]
            group.update(gold_group(seed, quote, chunks))
            quotes.append(quote)
            sources.append(source_line(seed))
            run = longest_shared_run(draft["question"], seed["text"])
            copied = max(copied, run)
        groups.append(" ".join(sorted(group)))

    return {
        "id": draft["id"],
        "keep": "",
        "notes": "",
        "extra_gold_ids": "",
        "type": draft["type"],
        "collection": draft["collection"],
        "language": draft["language"],
        "question": draft["question"],
        "answer_quotes": " || ".join(quotes),
        "sources": " || ".join(sources),
        "gold_ids": " || ".join(groups),
        "copied_words": copied,
    }


def build_review(overwrite: bool = False) -> list[dict]:
    """Check every draft and write the CSV the owner fills in."""
    if REVIEW.exists() and not overwrite:
        raise FileExistsError(f"{REVIEW} exists; use --overwrite")

    chunks = list(core_chunks())
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    drafts = json.loads(DRAFTS.read_text(encoding="utf-8"))
    rows = [review_row(draft, by_id, chunks) for draft in drafts]

    with REVIEW.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("review",))
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    rows = build_review(args.overwrite)
    print(f"{len(rows)} questions written to {REVIEW}")
    for row in rows:
        if row["copied_words"] > MAX_SHARED_WORDS:
            print(row["id"], row["copied_words"], row["question"])


if __name__ == "__main__":
    main()
