from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from repogpt.application.retrieval import (
    DEFAULT_QUERY_CONTEXT_CHARS,
    FLAT_PROFILE,
    STRUCTURED_PROFILE,
    query_documents,
)
from repogpt.domain.analysis import AnalysisRequest
from repogpt.runtime import build_analyze_repo


def _document(external_id: str, **overrides: Any) -> dict[str, Any]:
    path = overrides.get("path", "src/sample.py")
    return {
        "external_id": external_id,
        "container_id": "missing",
        "scope": "repogpt:demo",
        "snapshot_id": "snapshot",
        "source_id": f"repogpt:demo:file:{path}",
        "path": path,
        "language": "py",
        "unit_type": "function",
        "qualified_name": external_id,
        "symbol": "needle",
        "start_line": 1,
        "end_line": 1,
        "content": "needle\n",
        "metadata": {"file": {"sha256": "a" * 64}},
        **overrides,
    }


def _match_ids(result: dict[str, Any]) -> list[str]:
    return [match["external_id"] for match in result["matches"]]


def _source_contents(result: dict[str, Any]) -> list[str]:
    context = result["context"]
    return [
        context["text"][segment["text_start"] : segment["text_end"]]
        for segment in context["segments"]
    ]


def _ranges(*pairs: tuple[int, int]) -> list[dict[str, int]]:
    return [{"start_line": start, "end_line": end} for start, end in pairs]


def _assert_match_coverage(
    match: dict[str, Any], *pairs: tuple[int, int], partial: bool = False
) -> None:
    assert match["included"] is bool(pairs)
    assert match["partial"] is partial
    assert match["included_ranges"] == _ranges(*pairs)


def test_reclaimed_interval_header_allows_previously_uncovered_seed() -> None:
    shared = "needle\nbridge\nnonmatch\n"
    first = _document("a", end_line=3, content=shared)
    overlap = _document("b", start_line=3, end_line=3, content="nonmatch\n")
    other = _document("c", path="src/other.py")
    expected = query_documents([first, overlap, other], query_text="needle")
    oversized = {**first, "end_line": 4, "content": shared + "x" * 10000 + "\n"}
    result = query_documents(
        [oversized, overlap, other],
        query_text="needle",
        max_context_chars=expected["context_characters"],
    )
    assert result["context"] == expected["context"]
    assert result["seed_count"] == 3
    assert result["budget_partial_count"] == 1
    assert result["budget_omitted_count"] == 0
    _assert_match_coverage(result["matches"][0], (1, 3), partial=True)
    _assert_match_coverage(result["matches"][1], (3, 3))
    _assert_match_coverage(result["matches"][2], (1, 1))


def test_views_share_selection_and_provenance_without_copying_full_documents(
    tmp_path: Path,
) -> None:
    content = 'class Demo:\n    def method(self):\n        return "needle"\n'
    (tmp_path / "sample.py").write_text(content, encoding="utf-8")
    _, projection = build_analyze_repo().run(
        AnalysisRequest(repo_root=tmp_path, projection="code-units")
    )
    documents = projection.json_payload["documents"]
    original = deepcopy(documents)
    options: dict[str, Any] = {
        "query_text": "method",
        "unit_types": ["method"],
        "symbols": ["Demo.method"],
        "languages": ["py"],
        "profile": STRUCTURED_PROFILE,
    }
    context = query_documents(documents, **options)
    metadata = query_documents(documents, **options, view="metadata")
    snippets = query_documents(documents, **options, view="snippets")

    assert documents == original
    assert metadata == {
        **{key: value for key, value in context.items() if key != "context"},
        "view": "metadata",
    }
    assert snippets == {
        **metadata,
        "view": "snippets",
        "snippets": [
            {
                **context["context"]["segments"][0],
                "text": content,
            }
        ],
    }
    assert set(context) == {
        "query_text",
        "profile",
        "view",
        "top_k",
        "max_context_chars",
        "seed_count",
        "expanded_count",
        "budget_omitted_count",
        "budget_partial_count",
        "budget_exhausted",
        "context_characters",
        "context_segment_count",
        "estimated_tokens",
        "matches",
        "context",
    }
    assert context["max_context_chars"] == DEFAULT_QUERY_CONTEXT_CHARS
    assert context["seed_count"] == context["expanded_count"] == 1
    assert context["budget_omitted_count"] == 0
    assert context["budget_partial_count"] == 0
    assert context["budget_exhausted"] is False
    assert context["context_characters"] == len(context["context"]["text"])
    assert context["estimated_tokens"] == (context["context_characters"] + 3) // 4
    assert context["context_segment_count"] == 1
    assert _source_contents(context) == [content]
    method, parent = context["matches"]
    assert [method["role"], parent["role"]] == ["seed", "container"]
    assert [method["unit_type"], parent["unit_type"]] == ["method", "class"]
    assert method["qualified_name"] == "Demo.method"
    _assert_match_coverage(method, (2, 3))
    _assert_match_coverage(parent, (1, 3))
    segment = context["context"]["segments"][0]
    for key in ("scope", "snapshot_id", "file_sha256"):
        assert method[key] == parent[key] == segment[key]
    assert set(method) == {
        "external_id",
        "source_id",
        "scope",
        "snapshot_id",
        "file_sha256",
        "path",
        "language",
        "unit_type",
        "symbol",
        "qualified_name",
        "start_line",
        "end_line",
        "role",
        "included",
        "partial",
        "included_ranges",
    }


def test_filters_combine_before_ranking_and_match_paths_crossing_directories() -> None:
    documents = [
        _document("a", path="tests/test_sample.py"),
        _document("b", path="src/internal/nested/sample.py", symbol="Needle"),
        _document("c", path="lib/sample.py", unit_type="method", qualified_name="Demo.method"),
        _document("d", path="src/sample.md", language="md", unit_type="heading"),
        _document("e", path="src/classes.py", unit_type="class"),
        _document("f", path="src/other.py", symbol="other"),
    ]
    options: dict[str, Any] = {
        "paths": ["src/*", "lib/*"],
        "unit_types": ["function", "method"],
        "symbols": ["Needle", "Demo.method"],
        "languages": ["py"],
        "tests": "exclude",
    }
    result = query_documents(documents, query_text="needle", top_k=2, **options)

    assert _match_ids(result) == ["b", "c"]
    assert _match_ids(query_documents(documents, query_text="needle", top_k=1, **options)) == ["b"]
    assert (
        _match_ids(query_documents([documents[1]], query_text="needle", symbols=["needle"])) == []
    )
    assert query_documents(
        documents, query_text="needle", paths=[], unit_types=[], symbols=[], languages=[]
    ) == query_documents(documents, query_text="needle")


@pytest.mark.parametrize(
    ("path", "is_test"),
    [
        ("src/test/helper.py", True),
        ("src/tests/helper.md", True),
        ("src/test_helper.py", True),
        ("src/test-helper.py", True),
        ("src/helper_test.py", True),
        ("src/conftest.py", True),
        ("src/helper.py", False),
        ("src/test.py", False),
        ("src/TESTS/helper.py", False),
        ("src/testsuite/helper.py", False),
    ],
)
def test_test_filter_matches_the_collector_convention(path: str, is_test: bool) -> None:
    if path.endswith(".md"):
        document = _document("match", path=path, language="md", unit_type="heading")
    else:
        document = _document("match", path=path)
    assert _match_ids(query_documents([document], query_text="needle", tests="all")) == ["match"]
    assert _match_ids(query_documents([document], query_text="needle", tests="only")) == (
        ["match"] if is_test else []
    )
    assert _match_ids(query_documents([document], query_text="needle", tests="exclude")) == (
        [] if is_test else ["match"]
    )


def test_budget_counts_rendered_context_including_headers_and_unicode() -> None:
    document = _document("match", content="needle 👋\r\nlast line", end_line=2, path="src/á.py")
    result = query_documents([document], query_text="needle")
    limit = result["context_characters"]
    assert limit > len(document["content"])
    assert _source_contents(result) == [document["content"]]
    assert result["profile"] == FLAT_PROFILE
    exact = query_documents([document], query_text="needle", max_context_chars=limit)
    too_small = query_documents([document], query_text="needle", max_context_chars=limit - 1)

    assert exact == {**result, "max_context_chars": limit}
    _assert_match_coverage(exact["matches"][0], (1, 2))
    _assert_match_coverage(too_small["matches"][0], (1, 1), partial=True)
    assert too_small["budget_omitted_count"] == 0
    assert too_small["budget_partial_count"] == 1
    assert too_small["budget_exhausted"] is True
    assert too_small["seed_count"] == 1
    assert _source_contents(too_small) == ["needle 👋\r\n"]
    assert too_small["context_characters"] <= limit - 1
    assert len(too_small["context"]["text"]) == too_small["context_characters"]
    assert too_small["context"]["segments"][0]["end_line"] == 1


def test_oversized_seed_is_reported_and_smaller_seed_fits_within_top_k() -> None:
    oversized = _document("big", content=f"needle {'x' * 1000}\n")
    small = _document("small", path="a.py", symbol="other", qualified_name="other")
    later = _document("later", path="b.py", symbol="other", qualified_name="zzz.other")
    limit = query_documents([small], query_text="needle")["context_characters"]
    result = query_documents(
        [later, small, oversized],
        query_text="needle",
        max_context_chars=limit,
        top_k=2,
    )

    assert _match_ids(result) == ["big", "small"]
    _assert_match_coverage(result["matches"][0])
    _assert_match_coverage(result["matches"][1], (1, 1))
    assert result["seed_count"] == 1
    assert result["expanded_count"] == 0
    assert result["budget_omitted_count"] == 1
    assert result["budget_partial_count"] == 0
    assert result["context_characters"] == limit
    assert result["budget_exhausted"] is True
    assert _source_contents(result) == [small["content"]]


def test_large_units_share_budget_before_either_consumes_it_entirely() -> None:
    short_a = _document("a", path="a.py", content="needle first\n")
    short_b = _document("b", path="b.py", content="needle second\n")
    short_docs = [short_a, short_b]
    anchors = query_documents(short_docs, query_text="needle")
    limit = anchors["context_characters"]
    # A greedy whole-unit selection of either seed could consume the entire cap.
    big_docs = []
    for doc in short_docs:
        own = query_documents([doc], query_text="needle")["context_characters"]
        filler = "x" * (limit - own - 1) + "\n"
        big_docs.append({**doc, "end_line": 2, "content": doc["content"] + filler})
    result = query_documents(big_docs, query_text="needle", max_context_chars=limit)

    assert _match_ids(result) == ["a", "b"]
    assert result["seed_count"] == result["budget_partial_count"] == 2
    assert result["budget_omitted_count"] == 0
    assert result["budget_exhausted"] is True
    assert result["context"] == anchors["context"]
    assert result["context_characters"] == limit
    for match in result["matches"]:
        _assert_match_coverage(match, (1, 1), partial=True)


def test_deep_match_is_used_instead_of_an_unrelated_unit_prefix() -> None:
    target_line = "    needle unique 👋\r\n"
    content_lines = ["short unrelated\r\n"] * 100 + [target_line, "tail"]
    document = _document(
        "deep",
        symbol="unrelated",
        content="".join(content_lines),
        end_line=len(content_lines),
    )
    anchor = {
        **document,
        "start_line": 101,
        "end_line": 101,
        "content": target_line,
    }
    expected = query_documents([anchor], query_text="needle unique")
    result = query_documents(
        [document], query_text="needle unique", max_context_chars=expected["context_characters"]
    )
    _assert_match_coverage(result["matches"][0], (101, 101), partial=True)
    assert result["matches"][0]["start_line"] == 1
    assert result["matches"][0]["end_line"] == len(content_lines)
    assert result["context"] == expected["context"]
    assert _source_contents(result) == [target_line]


def test_an_unfit_best_matching_line_does_not_block_a_later_fitting_line() -> None:
    target_line = "needle\n"
    document = _document(
        "oversized",
        end_line=2,
        content="needle unique " + "x" * 4000 + "\n" + target_line,
    )
    anchor = {**document, "start_line": 2, "content": target_line}
    limit = query_documents([anchor], query_text="needle unique")["context_characters"]
    result = query_documents([document], query_text="needle unique", max_context_chars=limit)

    _assert_match_coverage(result["matches"][0], (2, 2), partial=True)
    assert _source_contents(result) == [target_line]
    assert result["context_characters"] == limit


def test_metadata_only_match_uses_nonblank_anchor_but_infeasible_body_hits_do_not_use_filler() -> (
    None
):
    filler = "short unrelated\n"
    document = _document("metadata", end_line=2, content="\n" + filler)
    anchor = {**document, "start_line": 2, "content": filler}
    limit = query_documents([anchor], query_text="needle")["context_characters"]
    result = query_documents([document], query_text="needle", max_context_chars=limit)
    _assert_match_coverage(result["matches"][0], (2, 2), partial=True)
    assert _source_contents(result) == [filler]

    with_hit = {**document, "content": "needle " + "x" * 4000 + "\n" + filler}
    omitted = query_documents([with_hit], query_text="needle", max_context_chars=limit)
    _assert_match_coverage(omitted["matches"][0])
    assert omitted["context"] == {"text": "", "segments": []}


def test_disconnected_residual_windows_keep_physical_gaps_and_offsets() -> None:
    first_line = "needle one 👋\r\n"
    last_line = "needle two"
    module = _document(
        "module",
        unit_type="module",
        symbol="sample",
        container_id="module",
        end_line=100,
        content=first_line + ("x" * 4000 + "\r\n") + last_line,
        content_ranges=_ranges((1, 2), (100, 100)),
    )
    expected_document = {
        **module,
        "content": first_line + last_line,
        "content_ranges": _ranges((1, 1), (100, 100)),
    }
    expected = query_documents([expected_document], query_text="needle")
    options: dict[str, Any] = {
        "query_text": "needle",
        "max_context_chars": expected["context_characters"],
    }
    before = deepcopy(module)
    result = query_documents([module], **options)
    _assert_match_coverage(result["matches"][0], (1, 1), (100, 100), partial=True)
    assert result["context"] == expected["context"]
    assert result["context_characters"] == len(result["context"]["text"])
    assert result["context_characters"] == options["max_context_chars"]
    assert result["context_segment_count"] == 2
    assert _source_contents(result) == [first_line, last_line]
    assert (
        result["context"]["segments"][1]["text_start"]
        > (result["context"]["segments"][0]["text_end"])
    )
    metadata = query_documents([module], **options, view="metadata")
    snippets = query_documents([module], **options, view="snippets")
    assert metadata == {
        **{name: value for name, value in result.items() if name != "context"},
        "view": "metadata",
    }
    assert snippets == {
        **metadata,
        "view": "snippets",
        "snippets": [
            {**segment, "text": line}
            for segment, line in zip(
                result["context"]["segments"], (first_line, last_line), strict=True
            )
        ],
    }
    assert module == before


def test_clipping_never_masks_conflicting_source_lines_outside_the_window() -> None:
    prefix = "needle\n"
    left = _document("left", end_line=2, content=prefix + "x" * 4000 + "\n")
    right = _document("right", end_line=2, content=prefix + "y" * 4000 + "\n")
    limit = query_documents([_document("anchor")], query_text="needle")["context_characters"]
    with pytest.raises(ValueError, match="Conflicting context source line"):
        query_documents([left, right], query_text="needle", max_context_chars=limit)


def test_overlapping_fragments_share_source_lines_and_match_coverage() -> None:
    one = "needle 👋\r\n"
    left = _document("left", symbol="needle", end_line=3, content=one + "x" * 4000 + "\r\nlast")
    right = {**left, "external_id": "right", "qualified_name": "right"}
    anchor = {**left, "end_line": 1, "content": one}
    limit = query_documents([anchor], query_text="needle")["context_characters"]
    result = query_documents([right, left], query_text="needle", max_context_chars=limit)

    assert _match_ids(result) == ["left", "right"]
    assert result["seed_count"] == result["budget_partial_count"] == 2
    assert result["budget_omitted_count"] == 0
    assert result["context_characters"] == limit
    assert _source_contents(result) == [one]
    assert result["context"]["segments"][0]["external_ids"] == ["left", "right"]
    for match in result["matches"]:
        _assert_match_coverage(match, (1, 1), partial=True)
    assert result == query_documents([left, right], query_text="needle", max_context_chars=limit)


def test_structured_context_accepts_all_fitting_seeds_before_parent_expansion() -> None:
    seed = _document(
        "method",
        container_id="parent",
        qualified_name="C.needle",
        unit_type="method",
        start_line=2,
        end_line=2,
        content="    def needle(): pass\n",
    )
    parent = _document(
        "parent",
        unit_type="class",
        symbol="C",
        end_line=3,
        content="class C:\n" + seed["content"] + f"    # {'x' * 800}\n",
    )
    other = _document("other", path="other.py", symbol="other")
    docs = [parent, seed, other]
    options: dict[str, Any] = {
        "query_text": "needle",
        "unit_types": ["function", "method"],
        "top_k": 2,
    }
    flat = query_documents(docs, **options)
    result = query_documents(
        docs, **options, profile=STRUCTURED_PROFILE, max_context_chars=flat["context_characters"]
    )

    assert result["context"]["text"] == flat["context"]["text"]
    assert result["context"]["segments"][0] == {
        **flat["context"]["segments"][0],
        "external_ids": ["method", "parent"],
    }
    assert result["context"]["segments"][1:] == flat["context"]["segments"][1:]
    assert _match_ids(result) == ["method", "other", "parent"]
    _assert_match_coverage(result["matches"][0], (2, 2))
    _assert_match_coverage(result["matches"][1], (1, 1))
    _assert_match_coverage(result["matches"][2], (2, 2), partial=True)
    assert [match["role"] for match in result["matches"]] == ["seed", "seed", "container"]
    assert result["seed_count"] == 2
    assert result["expanded_count"] == 1
    assert result["budget_omitted_count"] == 0
    assert result["budget_partial_count"] == 1


def test_shared_parent_and_overlapping_seeds_have_single_context_and_unique_matches() -> None:
    method_a = _document("a", container_id="parent", unit_type="method", start_line=2, end_line=2)
    method_b = _document("b", container_id="parent", unit_type="method", start_line=3, end_line=3)
    parent = _document(
        "parent",
        unit_type="class",
        symbol="C",
        content="class C:\n" + method_a["content"] + method_b["content"],
        end_line=3,
    )
    documents = [parent, method_a, method_b]
    options: dict[str, Any] = {"query_text": "needle", "profile": STRUCTURED_PROFILE}
    result = query_documents(documents, **options, top_k=2)

    assert _match_ids(result) == ["a", "b", "parent"]
    assert result["seed_count"] == 2
    assert result["expanded_count"] == 1
    assert _source_contents(result) == [parent["content"]]
    assert result["context"]["segments"][0]["external_ids"] == ["a", "b", "parent"]
    all_seeds = query_documents(documents, **options, top_k=3)
    assert _match_ids(all_seeds) == ["a", "b", "parent"]
    assert all_seeds["expanded_count"] == 0
    assert all_seeds["context"] == result["context"]


def test_structured_context_uses_residual_module_ranges_for_budget_and_provenance() -> None:
    seed = _document(
        "seed",
        container_id="module",
        start_line=2,
        end_line=3,
        content="def needle():\r\n    pass\r\n",
    )
    module = _document(
        "module",
        container_id="module",
        unit_type="module",
        symbol="sample",
        end_line=6,
        content="# first\r\n# distant 👋",
        content_ranges=[{"start_line": 1, "end_line": 1}, {"start_line": 6, "end_line": 6}],
    )
    args: dict[str, Any] = {
        "query_text": "needle",
        "unit_types": ["function"],
        "profile": STRUCTURED_PROFILE,
    }
    result = query_documents([module, seed], **args)
    assert _source_contents(result) == ["# first\r\n" + seed["content"], "# distant 👋"]
    _assert_match_coverage(result["matches"][0], (2, 3))
    _assert_match_coverage(result["matches"][1], (1, 1), (6, 6))
    assert [(part["start_line"], part["end_line"]) for part in result["context"]["segments"]] == [
        (1, 3),
        (6, 6),
    ]
    assert (
        query_documents([module, seed], **args, max_context_chars=result["context_characters"])[
            "context"
        ]
        == result["context"]
    )
    too_small = query_documents(
        [module, seed], **args, max_context_chars=result["context_characters"] - 1
    )
    assert too_small["expanded_count"] == 1
    assert too_small["budget_partial_count"] == 1
    _assert_match_coverage(too_small["matches"][1], (1, 1), partial=True)
    assert _source_contents(too_small) == ["# first\r\n" + seed["content"]]


@pytest.mark.parametrize("field", ["scope", "snapshot_id", "source_id", "path", "file_hash"])
def test_structured_context_rejects_cross_source_parent_links(field: str) -> None:
    seed = _document("seed", container_id="parent", unit_type="method")
    parent = _document("parent", unit_type="class")
    if field == "file_hash":
        parent["metadata"]["file"]["sha256"] = "b" * 64
    else:
        parent[field] += "-different"
    with pytest.raises(ValueError, match="different source provenance"):
        query_documents(
            [seed, parent],
            query_text="needle",
            unit_types=["method"],
            profile=STRUCTURED_PROFILE,
        )


def test_structured_context_does_not_expand_across_language_filter() -> None:
    seed = _document("seed", container_id="parent")
    parent = _document("parent", language="md", unit_type="heading")
    result = query_documents(
        [seed, parent], query_text="needle", languages=["py"], profile=STRUCTURED_PROFILE
    )
    assert _match_ids(result) == ["seed"]
    assert result["expanded_count"] == 0


def test_zero_budget_zero_top_k_and_no_match_have_distinct_descriptors() -> None:
    document = _document("seed")
    zero_budget = query_documents([document], query_text="needle", max_context_chars=0)
    zero_k = query_documents([document], query_text="needle", top_k=0)
    unmatched = query_documents([document], query_text="unmatched")
    assert _match_ids(zero_budget) == ["seed"]
    _assert_match_coverage(zero_budget["matches"][0])
    assert zero_budget["budget_exhausted"] is True
    assert zero_budget["budget_omitted_count"] == 1
    for result in (zero_k, unmatched):
        assert result["matches"] == []
        assert result["budget_exhausted"] is False
    for result in (zero_budget, zero_k, unmatched):
        assert result["seed_count"] == result["expanded_count"] == 0
        assert result["budget_partial_count"] == 0
        assert result["context"] == {"text": "", "segments": []}
        assert result["estimated_tokens"] == result["context_segment_count"] == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("top_k", True),
        ("top_k", -1),
        ("max_context_chars", False),
        ("max_context_chars", -1),
        ("max_context_chars", 2.0),
        ("paths", "src/*"),
        ("paths", [" "]),
        ("symbols", [None]),
        ("unit_types", ["invalid"]),
        ("languages", ["js"]),
        ("tests", "no"),
        ("profile", "invalid"),
        ("view", "invalid"),
        ("query_text", None),
    ],
)
def test_invalid_options_rejected_before_ranking(name: str, value: Any) -> None:
    args = {"query_text": "needle", name: value}
    with patch("repogpt.application.retrieval._rank_query_documents") as rank:
        with pytest.raises(ValueError, match=name):
            query_documents([_document("seed")], **args)
        rank.assert_not_called()


@pytest.mark.parametrize("field", ["language", "unit_type", "symbol", "path", "qualified_name"])
def test_invalid_document_filter_fields_are_rejected_even_if_excluded(field: str) -> None:
    document = _document("excluded", path="tests/test_excluded.py")
    del document[field]
    with pytest.raises(ValueError, match=field):
        query_documents([document], query_text="needle", tests="exclude")
