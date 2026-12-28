from pathlib import Path

import pytest

from eval import passages, questions


def chunk(chunk_id: str, text: str, source: str = "a.pdf") -> dict:
    return {
        "chunk_id": chunk_id,
        "text": text,
        "source_path": source,
        "citation": "Autor, 2020",
        "page_start": 3,
    }


def fact(chunk_id: object, quote: str) -> dict:
    return {
        "fact": "what it proves",
        "passages": [{"chunk_id": chunk_id, "quote": quote}],
    }


def entry(facts: list[dict], **fields: object) -> dict:
    base = {
        "id": "own01",
        "status": "proposed",
        "scope": "river",
        "topic": "sediments",
        "type": "mechanism",
        "language": "es",
        "question": "¿Por qué baja la carga?",
        "facts": facts,
    }
    return {**base, **fields}


POOL = [
    chunk("a", "La presa retiene <!-- page 4 --> el sedimento."),
    chunk("b", "El delta se hunde."),
    chunk("c", "El delta crece.", "b.pdf"),
]
BY_ID = {item["chunk_id"]: item for item in POOL}
DAM = fact("a", "la presa retiene el sedimento")
SINKS = fact("b", "el delta se hunde")
GROWS = fact("c", "el delta crece")


def problems(item: dict) -> list[str]:
    return questions.check(item, BY_ID, POOL)[1]


def test_shared_run_ignores_case_and_accents() -> None:
    source = "La Formación Umir es muy gruesa."
    run = passages.longest_shared_run
    assert run("¿La FORMACION Umir aflora?", source) == 3
    assert run("¿Umires?", source) == 0


def test_gold_group_holds_copies_and_same_document_overlap() -> None:
    seed = chunk("a", "El caudal es de 7.000 m3 en Calamar")
    pool = [
        seed,
        chunk("b", seed["text"], "copy.pdf"),
        chunk("c", "Se repite: caudal  es de 7.000 m3"),
        chunk("d", "caudal es de 7.000 m3, dice otro", "z.pdf"),
        chunk("e", "nada que ver"),
    ]
    group = passages.gold_group(seed, "Caudal es de 7.000", pool)
    assert group == ["a", "b", "c"]


def test_find_needs_every_term() -> None:
    assert passages.find(["DELTA", "crece"], POOL) == [POOL[2]]


def test_valid_question_has_one_group_per_fact() -> None:
    groups, found = questions.check(entry([DAM, SINKS]), BY_ID, POOL)
    assert groups == [{"a"}, {"b"}]
    assert found == []


@pytest.mark.parametrize(
    "evidence",
    [
        fact("a", "la presa libera sedimento"),
        fact("a", ""),
        fact("missing", "el delta crece"),
        fact(12345, "el delta crece"),
        {"fact": "no passage", "passages": []},
    ],
)
def test_bad_evidence_is_reported(evidence: dict) -> None:
    assert len(problems(entry([evidence]))) == 1


@pytest.mark.parametrize(
    ("kind", "facts", "valid"),
    [
        ("multi_hop", [DAM, SINKS], True),
        ("multi_hop", [DAM, DAM], False),
        ("multi_hop", [DAM], False),
        ("conflict", [SINKS, GROWS], True),
        ("conflict", [DAM, SINKS], False),
    ],
)
def test_types_that_need_several_passages(kind: str,
                                          facts: list[dict],
                                          valid: bool) -> None:
    assert (problems(entry(facts, type=kind)) == []) is valid


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "trivia"},
        {"scope": "flowers"},
        {"topic": ""},
        {"question": "Sin signo"},
        {"question": "¿Qué es? ¿Y por qué?"},
    ],
)
def test_wrong_fields_are_reported(fields: dict) -> None:
    assert len(problems(entry([DAM], **fields))) == 1


def test_blank_template_entries_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "q.yaml"
    path.write_text("- id: own01\n  question:\n", encoding="utf-8")
    assert questions.load(path) == []


def test_an_entry_swallowed_by_the_previous_one_is_rejected(tmp_path):
    path = tmp_path / "questions.yaml"
    path.write_text(
        "- id: own12\n"
        "  question: >-\n"
        "    first?\n"
        "    - id: own13\n"
        "  question: second?\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="line 5.*repeated"):
        questions.load(path)
