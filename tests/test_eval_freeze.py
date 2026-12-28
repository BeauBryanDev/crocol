import json

import pytest

from eval import freeze

CHUNKS = [
    {
        "chunk_id": "a",
        "text": "La presa retiene el sedimento.",
        "source_path": "a.pdf",
    },
]


def entry(**fields: object) -> dict:
    base = {
        "id": "own01",
        "status": "approved",
        "scope": "river",
        "topic": "sediments",
        "type": "mechanism",
        "language": "es",
        "question": "¿Por qué baja la carga?",
        "facts": [
            {
                "fact": "the dam traps sediment",
                "passages": [
                    {"chunk_id": "a", "quote": "retiene el sedimento"},
                ],
            },
        ],
    }
    return {**base, **fields}


@pytest.fixture
def one_river(monkeypatch):
    monkeypatch.setattr(freeze, "TARGETS", {"river": 1})


def test_the_gold_file_has_ids_but_no_corpus_text(one_river, tmp_path):
    path = tmp_path / "gold" / "questions.jsonl"
    freeze.write_gold(freeze.build_rows([entry()], CHUNKS), path)

    text = path.read_text(encoding="utf-8")
    assert json.loads(text)["gold"] == [["a"]]
    assert "retiene" not in text
    assert "traps" not in text


def test_an_incomplete_set_is_not_frozen(one_river):
    with pytest.raises(ValueError, match="expected"):
        freeze.build_rows([entry(status="proposed")], CHUNKS)


def test_a_wrong_quote_is_not_frozen(one_river):
    facts = [{
        "fact": "x",
        "passages": [{"chunk_id": "a", "quote": "no está aquí"}],
    }]
    with pytest.raises(ValueError, match="own01"):
        freeze.build_rows([entry(facts=facts)], CHUNKS)


def test_a_frozen_set_is_only_replaced_on_request(one_river, tmp_path):
    path = tmp_path / "questions.jsonl"
    freeze.write_gold(freeze.build_rows([entry()], CHUNKS), path)
    changed = freeze.build_rows([entry(topic="erosion")], CHUNKS)

    with pytest.raises(ValueError, match="frozen"):
        freeze.write_gold(changed, path)
    freeze.write_gold(changed, path, replace=True)
    assert "erosion" in path.read_text(encoding="utf-8")


def test_a_changed_chunk_stops_the_run(one_river, tmp_path):
    path = tmp_path / "questions.jsonl"
    freeze.write_gold(freeze.build_rows([entry()], CHUNKS), path)
    assert len(freeze.load_gold(path, CHUNKS)) == 1

    edited = [{**CHUNKS[0], "text": "Otro texto."}]
    with pytest.raises(ValueError, match="changed"):
        freeze.load_gold(path, edited)
