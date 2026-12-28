import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from config.settings import EMBED_DIMS
from crocol.application.tools.text_search import text_search
from crocol.domains.policy.filter_spec import FilterSpec
from crocol.infrastructure.vectors import lexical_index
from crocol.infrastructure.vectors.index_files import (
    FILES,
    MANIFEST,
    SearchIndex,
    SearchIndexError,
    load_index,
    save_index,
)
from crocol.infrastructure.vectors.lexical_index import (
    build_lexical_index,
    lexical_terms,
    saturated_frequency,
)
from crocol.infrastructure.vectors.numpy_store import NumpyVectorStore

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipelines"))

import build_index  # noqa: E402

TEXTS = ["galembo lutita", "lutita lutita arenisca", "arenisca",
         "arenisca porosidad"]


def unit(*values: float) -> np.ndarray:
    vector = np.zeros(EMBED_DIMS, dtype=np.float32)
    vector[:len(values)] = values
    return vector / np.linalg.norm(vector)


def record(name: str, **metadata: object) -> dict:
    base = {
        "collection": "VMM_Basin",
        "doc_id": f"d-{name}",
        "chunk_type": "text",
        "area": "",
    }
    return {"id": name, "text": f"text {name}",
            "metadata": {**base, **metadata}}


def make_index(records: list[dict] | None = None) -> SearchIndex:
    return SearchIndex(
        vectors=np.stack([unit(1, 0), unit(1, 1), unit(0, 1), unit(-1, 0)]),
        lexical=build_lexical_index(TEXTS),
        records=records or [record(name) for name in "abcd"],
    )


def make_store(records: list[dict] | None = None) -> NumpyVectorStore:
    return NumpyVectorStore(make_index(records), lambda query: unit(1, 0))


def ids(rows: list[dict]) -> list[str]:
    return [row["id"] for row in rows]


def test_bm25_by_hand() -> None:
    scores = build_lexical_index(TEXTS).scores("Lutita")
    # Lengths 2, 3, 1, 2: average 2. Lutita is in 2 of 4 chunks.
    idf = math.log(1 + (4 - 2 + 0.5) / (2 + 0.5))
    first = idf * 1 * 2.2 / (1 + 1.2 * (0.25 + 0.75 * 2 / 2))
    second = idf * 2 * 2.2 / (2 + 1.2 * (0.25 + 0.75 * 3 / 2))
    assert scores == pytest.approx([first, second, 0, 0])


def test_rare_terms_weigh_more() -> None:
    index = build_lexical_index(TEXTS)
    assert index.scores("galembo")[0] > index.scores("lutita")[0]


def test_query_is_normalized_and_repeats_count_once() -> None:
    index = build_lexical_index(TEXTS)
    once = index.scores("lutita")
    assert index.scores("¿la LUTITA, lutíta?") == pytest.approx(once)
    assert not index.scores("palabra ausente").any()
    assert not index.scores("").any()


def test_weights_match_the_chroma_encoder() -> None:
    functions = pytest.importorskip("chromadb.utils.embedding_functions")
    encoder = functions.ChromaBm25EmbeddingFunction(stopwords=[])
    text = "campos campo produccion vmm_53 lutitas lutita lutita"
    theirs = encoder([text])[0].values

    terms = lexical_terms(text)
    counts = np.asarray([terms.count(t) for t in dict.fromkeys(terms)])
    ours = saturated_frequency(counts, np.full(len(counts), len(terms)),
                               256.0)
    assert sorted(ours) == pytest.approx(sorted(theirs))


def test_stemming_is_safe_across_threads() -> None:
    words = [f"{root}{end}" for root in ("frack", "drill", "sediment")
             for end in ("ing", "ed", "s", "ation", "ational")] * 40
    lexical_index.stem.cache_clear()
    expected = [lexical_index.stem.__wrapped__(word) for word in words]
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lexical_index.stem.__wrapped__, words))
    assert found == expected


def test_dense_ranks_by_cosine() -> None:
    store = make_store()
    rows = store.dense_rows("q", store.allowed(None))
    assert rows.tolist() == [0, 1, 2, 3]


def test_ties_keep_corpus_order() -> None:
    index = make_index()
    same = SearchIndex(np.stack([unit(1, 0)] * 4), index.lexical,
                       index.records)
    store = NumpyVectorStore(same, lambda query: unit(1, 0))
    assert store.dense_rows("q", store.allowed(None)).tolist() == [0, 1, 2, 3]


def test_fusion_by_hand_keeps_single_channel_chunks() -> None:
    rows = make_store().search("porosidad", limit=10)
    # Dense ranks a, b, c, d; BM25 finds only d.
    assert ids(rows) == ["d", "a", "b", "c"]
    assert rows[0]["score"] == pytest.approx(1 / 64 + 1 / 61)
    assert rows[1]["score"] == pytest.approx(1 / 61)
    assert rows[0]["document"] == "text d"
    assert rows[0]["metadata"]["doc_id"] == "d-d"


def test_bm25_query_replaces_only_the_lexical_text() -> None:
    asked = []

    def embed(query: str) -> np.ndarray:
        asked.append(query)
        return unit(1, 0)

    store = NumpyVectorStore(make_index(), embed)
    rows = store.search("porosity", "cross_language", "porosidad")
    assert asked == ["porosity"]
    assert ids(rows)[0] == "d"


@pytest.mark.parametrize(("spec", "expected"), [
    (None, "abcd"),
    (FilterSpec(collections=("VMM_Basin",)), "acd"),
    (FilterSpec(exclude_doc_ids=("d-a", "d-d")), "bc"),
    (FilterSpec(chunk_types=("text", "table")), "abd"),
    (FilterSpec(equals={"area": "VMM 53"}), "d"),
    (FilterSpec(collections=("VMM_Basin",), chunk_types=("table_row",)), "c"),
    (FilterSpec(collections=("Other",)), ""),
])
def test_filters_apply_to_both_channels(spec: FilterSpec | None,
                                        expected: str) -> None:
    store = make_store([
        record("a"),
        record("b", collection="Magdalena_River"),
        record("c", chunk_type="table_row"),
        record("d", area="VMM 53"),
    ])
    found = store.search("arenisca lutita porosidad", spec=spec)
    assert sorted(ids(found)) == list(expected)


def test_text_search_runs_on_the_store() -> None:
    store = make_store([record("a"), record("b"), record("d"),
                        record("c", chunk_type="table_row")])
    prose = text_search(store, "arenisca")
    numeric = text_search(store, "arenisca", chunk_policy="numeric")
    assert "c" not in ids(prose)
    assert "c" in ids(numeric)


def test_index_survives_disk(tmp_path: Path) -> None:
    index = make_index()
    save_index(index, tmp_path)
    loaded = load_index(tmp_path)
    assert loaded.records == index.records
    assert np.array_equal(loaded.vectors, index.vectors)
    assert np.array_equal(loaded.lexical.scores("lutita"),
                          index.lexical.scores("lutita"))
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [*FILES, MANIFEST])


@pytest.mark.parametrize("name", FILES)
def test_damaged_or_missing_files_are_refused(tmp_path: Path,
                                              name: str) -> None:
    save_index(make_index(), tmp_path)
    data = bytearray((tmp_path / name).read_bytes())
    data[-2] ^= 1
    (tmp_path / name).write_bytes(data)
    with pytest.raises(SearchIndexError):
        load_index(tmp_path)
    (tmp_path / name).unlink()
    with pytest.raises(SearchIndexError):
        load_index(tmp_path)


def test_other_settings_or_no_index_are_refused(tmp_path: Path) -> None:
    with pytest.raises(SearchIndexError):
        load_index(tmp_path)
    save_index(make_index(), tmp_path)
    path = tmp_path / MANIFEST
    manifest = json.loads(path.read_text())
    path.write_text(json.dumps({**manifest, "embed_model": "other"}))
    with pytest.raises(SearchIndexError):
        load_index(tmp_path)


def test_mismatched_parts_are_never_saved(tmp_path: Path) -> None:
    index = make_index()
    broken = [
        SearchIndex(index.vectors[:3], index.lexical, index.records),
        SearchIndex(index.vectors * 2, index.lexical, index.records),
        SearchIndex(index.vectors, build_lexical_index(TEXTS[:2]),
                    index.records),
        SearchIndex(index.vectors, index.lexical, [record("a")] * 4),
    ]
    for index in broken:
        with pytest.raises(SearchIndexError):
            save_index(index, tmp_path)
    assert not list(tmp_path.iterdir())


def test_builder_refuses_chunks_changed_since_embedding(
        monkeypatch: pytest.MonkeyPatch) -> None:
    cache = {
        "x": {"row": 1, "hash": build_index.content_hash("same")},
        "y": {"row": 0, "hash": build_index.content_hash("old")},
    }
    matrix = np.asarray([[0.0], [1.0]])
    monkeypatch.setattr(build_index, "load_cache", lambda: (cache, matrix))
    same = {"chunk_id": "x", "embed_text": "same"}
    changed = {"chunk_id": "y", "embed_text": "new"}
    assert build_index.cached_vectors([same]).tolist() == [[1.0]]
    with pytest.raises(SearchIndexError):
        build_index.cached_vectors([same, changed])
