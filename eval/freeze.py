import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from config.settings import ROOT
from eval.passages import core_chunks
from eval.questions import FILES, TARGETS, check, load

GOLD = ROOT / "eval" / "gold" / "questions.jsonl"


def text_sha1(chunk: dict) -> str:
    return hashlib.sha1(chunk["text"].encode("utf-8")).hexdigest()


def gold_row(entry: dict,
             groups: list[set[str]],
             by_id: dict[str, dict]
             ) -> dict:
    """Public form of a question: chunk ids only, never corpus text."""
    chunk_ids = sorted(set.union(*groups))
    return {
        "id": entry["id"],
        "question": entry["question"].strip(),
        "language": entry["language"],
        "type": entry["type"],
        "scope": entry["scope"],
        "topic": entry["topic"],
        "gold": [sorted(group) for group in groups],
        "sha1": {name: text_sha1(by_id[name]) for name in chunk_ids},
    }


def build_rows(entries: list[dict], 
               chunks: list[dict]
               ) -> list[dict]:
    """Rows of every approved question; raises if the set is not ready."""
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    rows = []

    for entry in entries:
        if entry["status"] != "approved":
            continue
        groups, problems = check(entry, by_id, chunks)
        if problems:
            raise ValueError(f"{entry['id']}: {'; '.join(problems)}")
        rows.append(gold_row(entry, groups, by_id))

    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("repeated question ids")
    counts = Counter(row["scope"] for row in rows)
    if dict(counts) != TARGETS:
        raise ValueError(f"expected {TARGETS}, found {dict(counts)}")
    return rows


def write_gold(rows: list[dict],
               path: Path, 
               replace: bool = False
               ) -> str:
    """Write the gold file and return its sha1; a frozen set is kept."""
    lines = [json.dumps(row, ensure_ascii=False) for row in rows]
    data = ("\n".join(lines) + "\n").encode("utf-8")

    if path.exists() and path.read_bytes() != data and not replace:
        raise ValueError(f"{path.name} is frozen; use --replace")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha1(data).hexdigest()


def load_gold(path: Path, chunks: list[dict]) -> list[dict]:
    """Read the frozen set; raises if a gold chunk changed or is gone."""
    current = {chunk["chunk_id"]: text_sha1(chunk) for chunk in chunks}
    rows = []

    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        for chunk_id, sha1 in row["sha1"].items():
            if current.get(chunk_id) != sha1:
                raise ValueError(f"{row['id']}: {chunk_id} changed")
        rows.append(row)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()

    entries = []
    for path in FILES:
        entries += load(path)
    chunks = list(core_chunks())

    try:
        sha1 = write_gold(build_rows(entries, chunks), GOLD, args.replace)
        rows = load_gold(GOLD, chunks)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(f"{len(rows)} questions frozen, sha1 {sha1}")


if __name__ == "__main__":
    main()
