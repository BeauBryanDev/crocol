import argparse
from collections import Counter
from pathlib import Path

import yaml

from config.settings import ROOT
from eval.passages import (
    core_chunks,
    find,
    gold_group,
    longest_shared_run,
    source_line,
)

PRIVATE = ROOT / "docs" / "eval"
FILES = (
    PRIVATE / "owner_questions.yaml",
    PRIVATE / "claude_questions.yaml",
)
TARGETS = {
    "geology_petroleum": 40,
    "river": 20,
}
TYPES = (
    "factual",
    "mechanism",
    "comparison",
    "multi_hop",
    "conflict",
)
LANGUAGES = ("es", "en")
STATUSES = ("proposed", "approved", "rejected")
CHOICES = {
    "scope": tuple(TARGETS),
    "type": TYPES,
    "language": LANGUAGES,
    "status": STATUSES,
}
MAX_SHARED_WORDS = 3
SHOWN = 10


class UniqueKeyLoader(yaml.SafeLoader):
    """Rejects a repeated field: PyYAML would silently keep the last one."""

    def construct_mapping(self, node: yaml.MappingNode,
                          deep: bool = False) -> dict:
        seen = set()

        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)

            if key in seen:
                line = key_node.start_mark.line + 1
                raise ValueError(
                    f"line {line}: '{key}' is repeated in one entry; "
                    "check the indentation of the next '- id:'"
                )
            seen.add(key)

        return super().construct_mapping(node, deep)


def load(path: Path) -> list[dict]:
    """Questions of one file, without the blank template entries."""
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    entries = yaml.load(text, Loader=UniqueKeyLoader) or []
    return [entry for entry in entries if entry.get("question")]


def field_problems(entry: dict) -> list[str]:
    problems = []
    for field, allowed in CHOICES.items():
        if entry.get(field) not in allowed:
            problems.append(f"{field} must be one of {', '.join(allowed)}")
    if not entry.get("topic"):
        problems.append("topic is empty")
    if not entry["question"].strip().endswith("?"):
        problems.append("question must end with ?")
    if entry["question"].count("?") > 1:
        problems.append("more than one question mark: ask one thing")
    return problems


def fact_group(fact: dict,
               by_id: dict[str, dict],
               chunks: list[dict]) -> set[str]:
    """Every chunk that proves one fact; raises on unusable evidence."""
    if not fact.get("fact"):
        raise ValueError("a fact has no description")
    if not fact.get("passages"):
        raise ValueError(f"no passage for: {fact['fact']}")

    group: set[str] = set()
    for passage in fact["passages"]:
        chunk_id = passage.get("chunk_id")
        if not isinstance(chunk_id, str) or not chunk_id:
            raise ValueError("chunk_id is empty or needs double quotes")
        if chunk_id not in by_id:
            raise ValueError(f"{chunk_id} is not a searchable core chunk")
        quote = passage.get("quote") or ""
        group.update(gold_group(by_id[chunk_id], quote, chunks))
    return group


def group_problems(kind: str,
                   groups: list[set[str]],
                   by_id: dict[str, dict]) -> list[str]:
    """Multi-hop needs two chunks and a conflict needs two documents."""
    if kind == "multi_hop":
        if len(groups) < 2 or set.intersection(*groups):
            return ["multi_hop: one chunk alone proves every fact"]
    if kind == "conflict":
        sources = set()
        for group in groups:
            sources.update(by_id[item]["source_path"] for item in group)
        if len(groups) < 2 or len(sources) < 2:
            return ["conflict: needs facts from two documents"]
    return []


def check(entry: dict,
          by_id: dict[str, dict],
          chunks: list[dict]) -> tuple[list[set[str]], list[str]]:
    """Gold groups of a question and everything wrong with it."""
    problems = field_problems(entry)
    groups = []
    for fact in entry.get("facts") or []:
        try:
            groups.append(fact_group(fact, by_id, chunks))
        except ValueError as error:
            problems.append(str(error))

    if not entry.get("facts"):
        problems.append("no facts")
    elif len(groups) == len(entry["facts"]):
        problems += group_problems(entry.get("type"), groups, by_id)
    return groups, problems


def copied_words(entry: dict, by_id: dict[str, dict]) -> int:
    longest = 0
    for fact in entry["facts"]:
        for passage in fact["passages"]:
            text = by_id[passage["chunk_id"]]["text"]
            run = longest_shared_run(entry["question"], text)
            longest = max(longest, run)
    return longest


def report(entry: dict, by_id: dict[str, dict], chunks: list[dict]) -> bool:
    """Print one question's result; True when it has no problems."""
    groups, problems = check(entry, by_id, chunks)
    state = "PROBLEM" if problems else "OK"
    print(f"{state} {entry.get('id')}: {entry['question'].strip()}")
    for problem in problems:
        print(f"    {problem}")
    if problems:
        return False

    sizes = [len(group) for group in groups]
    print(f"    {len(groups)} facts, gold chunks per fact: {sizes}")
    copied = copied_words(entry, by_id)
    if copied > MAX_SHARED_WORDS:
        print(f"    note: copies {copied} words in a row from its source")
    return True


def check_all() -> int:
    """Check both files and count progress; returns the failure count."""
    chunks = list(core_chunks())
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    ids: Counter = Counter()
    approved: Counter = Counter()
    failed = 0

    for path in FILES:
        for entry in load(path):
            ids[entry.get("id")] += 1
            if not report(entry, by_id, chunks):
                failed += 1
            elif entry["status"] == "approved":
                approved[entry["scope"]] += 1

    repeated = [name for name, count in ids.items() if count > 1]
    if repeated:
        failed += len(repeated)
        print(f"PROBLEM repeated ids: {repeated}")
    for scope, target in TARGETS.items():
        print(f"{scope}: {approved[scope]} approved of {target}")
    return failed


def show(terms: list[str]) -> None:
    matches = find(terms, list(core_chunks()))
    print(f"{len(matches)} passages")
    for chunk in matches[:SHOWN]:
        print(f"\n{chunk['chunk_id']} | {source_line(chunk)}")
        print(chunk["text"])


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    search = commands.add_parser("find")
    search.add_argument("terms", nargs="+")
    args = parser.parse_args()

    if args.command == "find":
        show(args.terms)
    elif check_all():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
