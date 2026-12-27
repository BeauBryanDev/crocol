import csv
import json
from pathlib import Path

import pytest

from eval import questions


def chunk(chunk_id: str, text: str, **fields: object) -> dict:
    base = {
        "chunk_id": chunk_id,
        "text": text,
        "source_path": "a.pdf",
        "citation": "Autor, 2020",
        "page_start": 3,
        "chunk_type": "text",
        "tokens": 400,
        "heading_path": "Resultados",
    }
    return {**base, **fields}


def test_shared_run_ignores_case_and_accents() -> None:
    source = "La Formación Umir es muy gruesa."
    assert questions.longest_shared_run("¿La FORMACION Umir aflora?",
                                        source) == 3
    assert questions.longest_shared_run("¿Umires?", source) == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"chunk_type": "table"},
        {"tokens": 199},
        {"tokens": 901},
        {"heading_path": "AGRADECIMIENTOS"},
    ],
)
def test_unusable_chunks_are_not_sampled(fields: dict) -> None:
    assert questions.eligible(chunk("x", "texto"))
    assert not questions.eligible(chunk("x", "texto", **fields))


def test_sample_is_seeded_and_capped_per_document() -> None:
    pool = [chunk(f"c{i}", "texto") for i in range(9)]
    first = questions.sample(pool, 2)
    assert len(first) == 2
    assert first == questions.sample(list(reversed(pool)), 2)


def test_gold_group_holds_copies_and_same_document_overlap() -> None:
    seed = chunk("a", "El caudal es de 7.000 m3 en Calamar")
    pool = [
        seed,
        chunk("b", seed["text"], source_path="copy.pdf"),
        chunk("c", "Se repite: caudal  es de 7.000 m3"),
        chunk("d", "caudal es de 7.000 m3, dice otro", source_path="z.pdf"),
        chunk("e", "nada que ver"),
    ]
    group = questions.gold_group(seed, "Caudal es de 7.000", pool)
    assert group == ["a", "b", "c"]


@pytest.mark.parametrize("quote", ["", "caudal de 9.000"])
def test_quote_must_be_in_the_passage(quote: str) -> None:
    seed = chunk("a", "El caudal es de 7.000 m3")
    with pytest.raises(ValueError):
        questions.gold_group(seed, quote, [seed])


def test_review_never_overwrites_the_owners_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed = chunk("a", "El caudal es de 7.000 m3")
    draft = {
        "id": "q01",
        "type": "factual",
        "collection": "Magdalena_River",
        "language": "es",
        "question": "¿Cuánta agua lleva?",
        "gold": [[["a", "7.000 m3"]]],
    }
    drafts = tmp_path / "drafts.json"
    drafts.write_text(json.dumps([draft]), encoding="utf-8")
    review = tmp_path / "review.csv"
    monkeypatch.setattr(questions, "DRAFTS", drafts)
    monkeypatch.setattr(questions, "REVIEW", review)
    monkeypatch.setattr(questions, "core_chunks", [seed].__iter__)

    questions.build_review()
    with review.open(encoding="utf-8-sig") as lines:
        rows = list(csv.DictReader(lines))
    assert rows[0]["gold_ids"] == "a"
    assert rows[0]["keep"] == ""

    with pytest.raises(FileExistsError):
        questions.build_review()
