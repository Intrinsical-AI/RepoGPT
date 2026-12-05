from __future__ import annotations

from typing import Any

import pytest

from repogpt.application.retrieval import (
    FLAT_PROFILE,
    STRUCTURED_PROFILE,
    compare_profiles,
    query_documents,
    rank_documents,
)


def _document(external_id: str, **overrides: Any) -> dict[str, Any]:
    path = overrides.get("path", f"src/{external_id}.py")
    content = overrides.get("content", "unrelated body\n")
    return {
        "external_id": external_id,
        "container_id": "missing",
        "scope": "repogpt:demo",
        "snapshot_id": "demo",
        "source_id": f"repogpt:demo:file:{path}",
        "path": path,
        "language": "py",
        "unit_type": "function",
        "qualified_name": external_id,
        "symbol": "unrelated",
        "start_line": 1,
        "end_line": 1,
        "content": content,
        "metadata": {"file": {"sha256": "a" * 64}},
        **overrides,
    }


def _ids(documents: list[dict[str, Any]], query: str, **options: Any) -> list[str]:
    result = query_documents(documents, query_text=query, view="metadata", **options)
    return [match["external_id"] for match in result["matches"]]


@pytest.mark.parametrize(
    ("symbol", "query"),
    [
        ("open_existing_index", "open existing"),
        ("openExistingIndex", "open existing"),
        ("HTTPClient2", "http client 2"),
        ("HTTPClient2", "httpclient2"),
        ("BM25Ranker", "bm25"),
        ("BM25Ranker", "bm 25"),
        ("sha256sum", "sha 256 sum"),
        ("_private_method", "private method"),
    ],
)
def test_identifier_components_and_full_forms_are_searchable(symbol: str, query: str) -> None:
    document = _document("candidate", symbol=symbol)
    assert _ids([document], query) == ["candidate"]


def test_acronym_digit_compound_is_kept_beyond_component_matches() -> None:
    compound = _document("z", symbol="BM25Ranker", qualified_name="same")
    components = _document("a", symbol="BMSeparate25", qualified_name="same")
    assert _ids([components, compound], "BM25") == ["z", "a"]


def test_compound_aliases_do_not_outweigh_independent_query_words() -> None:
    partial = _document("a", symbol="apply_delta", qualified_name="same")
    independent = _document("z", symbol="rollback_persistence", qualified_name="same")
    query = "apply_delta_atomic rollback persistence"
    assert _ids([partial, independent], query) == ["z", "a"]


def test_full_identifier_is_preferred_inside_multiword_queries() -> None:
    split = _document("a", symbol="applyDeltaAtomic", qualified_name="same", content="save\n")
    exact = _document("z", symbol="apply_delta_atomic", qualified_name="same", content="save\n")
    assert _ids([split, exact], "apply_delta_atomic save") == ["z", "a"]
    # Natural-language query words still match either naming convention equivalently.
    assert _ids([split, exact], "apply delta atomic save") == ["a", "z"]


def test_numeric_only_compound_alias_is_not_a_match() -> None:
    unrelated = _document("a", symbol="Version2", qualified_name="same")
    exact = _document("z", symbol="HTTPClient2", qualified_name="same")
    assert _ids([unrelated, exact], "HTTPClient2 retry") == ["z"]
    # A number explicitly requested as an independent lexeme remains searchable.
    assert _ids([unrelated, exact], "2") == ["a", "z"]


def test_better_weighted_field_can_supersede_partial_symbol_hit() -> None:
    partial = _document("a", symbol="index", qualified_name="Other", content="phase\n")
    qualified = _document(
        "z",
        symbol="index",
        qualified_name="Owner.open_existing_index",
        content="phase\n",
    )
    assert _ids([partial, qualified], "open_existing_index phase") == ["z", "a"]


def test_exact_qualified_name_outranks_competing_symbol_components() -> None:
    exact = _document("exact", symbol="parse", qualified_name="Compiler.parse")
    competing = _document("other", symbol="compiler_parse", qualified_name="a")
    assert _ids([competing, exact], "CoMpIlEr.PaRsE") == ["exact", "other"]


def test_exact_casefolded_symbol_outranks_split_identifier_collision() -> None:
    exact = _document("exact", symbol="StraßeCache")
    competing = _document("other", symbol="strasse_cache", qualified_name="a")
    assert _ids([competing, exact], " STRASSECache ") == ["exact", "other"]


def test_field_weight_order_and_no_double_counting() -> None:
    documents = [
        _document("body", content="needle\n"),
        _document("path", path="src/needle.py"),
        _document("name", qualified_name="needle.owner"),
        _document("symbol", symbol="needle_operation"),
    ]
    assert _ids(documents, "needle", top_k=4) == ["symbol", "name", "path", "body"]

    # Both candidates hit the strongest field; repeating it in weaker fields adds no points.
    a = _document("a", symbol="needle_operation", qualified_name="other.name")
    z = _document(
        "z",
        symbol="needle_operation",
        qualified_name="needle.foo",
        path="src/needle.py",
        content="needle needle needle\n",
    )
    assert _ids([z, a], "needle") == ["a", "z"]
    assert _ids([z, a], "needle needle needle") == ["a", "z"]


def test_broad_classes_and_headings_do_not_dominate_body_only_matches() -> None:
    compact = _document(
        "compact",
        unit_type="method",
        symbol="handle",
        qualified_name="Service.handle",
        content="    needle target\n",
    )
    body = "needle target " + " ".join(f"unrelated{i}" for i in range(256)) + "\n"
    klass = _document("klass", unit_type="class", symbol="C", qualified_name="C", content=body)
    heading = _document(
        "heading",
        path="README.md",
        language="md",
        unit_type="heading",
        symbol="Overview",
        qualified_name="Overview",
        content=body,
    )
    docs = [klass, heading, compact]
    assert _ids(docs, "needle target") == ["compact", "klass", "heading"]
    assert _ids(docs, "C")[0] == "klass"
    assert _ids(docs, "Overview")[0] == "heading"
    assert _ids(docs, "needle target", languages=["md"]) == ["heading"]


def test_empty_unmatched_missing_symbols_and_stable_ties() -> None:
    docs = [
        _document("z", symbol=None, qualified_name="same", content="needle\n"),
        _document("a", symbol=None, qualified_name="same", content="needle\n"),
        _document("b", symbol=None, qualified_name="long.name", content="needle\n"),
    ]
    assert _ids(docs, "needle") == ["a", "z", "b"]
    assert _ids(list(reversed(docs)), "needle") == ["a", "z", "b"]
    for query in ("", "    ", "unknown", "none"):
        assert _ids(docs, query) == []
    # A punctuation-only Markdown heading is an exact string but not a lexical term.
    punctuation = _document("p", symbol="!!!", qualified_name="!!!", unit_type="heading")
    assert _ids([punctuation], "!!!") == []


def test_identifier_components_select_deep_fragment_instead_of_prefix() -> None:
    target_line = "    return openExistingIndex()\n"
    document = _document(
        "candidate",
        symbol="other",
        content=("unrelated line\n" * 100) + target_line,
        end_line=101,
    )
    anchor = {**document, "start_line": 101, "content": target_line}
    exact = query_documents([anchor], query_text="existing index")
    result = query_documents(
        [document], query_text="existing index", max_context_chars=exact["context_characters"]
    )
    assert result["context"] == exact["context"]
    assert result["matches"][0]["included_ranges"] == [{"start_line": 101, "end_line": 101}]
    assert result["matches"][0]["partial"]


def test_fragment_anchors_count_original_query_lexemes_not_generated_aliases() -> None:
    target_line = "rollback persistence\n"
    document = _document(
        "candidate",
        symbol="other",
        content="apply_delta_atomic\n" + target_line,
        end_line=2,
    )
    anchor = {**document, "start_line": 2, "content": target_line}
    query = "apply_delta_atomic rollback persistence"
    exact = query_documents([anchor], query_text=query)
    result = query_documents(
        [document], query_text=query, max_context_chars=exact["context_characters"]
    )
    assert result["context"] == exact["context"]
    assert result["matches"][0]["included_ranges"] == [{"start_line": 2, "end_line": 2}]
    assert result["matches"][0]["partial"]


def test_residual_modules_still_match_and_empty_structural_modules_do_not() -> None:
    module = _document(
        "module",
        unit_type="module",
        symbol="Registry",
        content="DEFAULT_TIMEOUT = 20\n",
        content_ranges=[{"start_line": 1, "end_line": 1}],
    )
    empty = _document(
        "empty", unit_type="module", symbol="DEFAULT_TIMEOUT", content="", content_ranges=[]
    )
    assert _ids([empty, module], "default timeout") == ["module"]


def test_legacy_whole_unit_rank_and_compare_remain_unchanged() -> None:
    docs = [
        _document("old", content="existing index\n"),
        _document("new", symbol="openExistingIndex"),
    ]
    # The historical rank does not split identifiers; the public query now does.
    assert [document["external_id"] for document in rank_documents(docs, "existing index")] == [
        "old"
    ]
    comparison = compare_profiles(docs, query_text="existing index", top_k=2)
    for profile in (FLAT_PROFILE, STRUCTURED_PROFILE):
        assert comparison[profile]["external_ids"] == ["old"]
        assert comparison[profile]["seed_count"] == 1
    assert _ids(docs, "existing index") == ["new", "old"]
