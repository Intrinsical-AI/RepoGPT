from __future__ import annotations

import json
import math
import re
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any

from repogpt.utils.path_classification import is_test_path
from repogpt.utils.text_processing import physical_lines

FLAT_PROFILE = "flat_rag_v3"
STRUCTURED_PROFILE = "structured_rag_v3"
QUERY_PROFILES = (FLAT_PROFILE, STRUCTURED_PROFILE)
QUERY_VIEWS = ("metadata", "snippets", "context")
QUERY_UNIT_TYPES = ("module", "class", "function", "method", "heading", "code_block")
QUERY_LANGUAGES = ("py", "md")
QUERY_TESTS = ("all", "only", "exclude")
DEFAULT_QUERY_CONTEXT_CHARS = 12_000
SourceKey = tuple[str, str, str, str, str]
QueryLexeme = tuple[str, set[str]]
_QUERY_LEXEME = re.compile(r"\w+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_DIGIT_BOUNDARY = re.compile(r"(?<=\D)(?=\d)|(?<=\d)(?=\D)")


@dataclass
class _ContextSource:
    key: SourceKey
    lines: dict[int, str] = field(default_factory=dict)
    owners: dict[int, set[str]] = field(default_factory=dict)
    external_ids: list[str] = field(default_factory=list)


def validate_top_k(top_k: int) -> None:
    if type(top_k) is not int or top_k < 0:
        raise ValueError("top_k must be an integer >= 0")


def validate_query_options(
    *,
    top_k: int = 3,
    paths: list[str] | None = None,
    unit_types: list[str] | None = None,
    symbols: list[str] | None = None,
    languages: list[str] | None = None,
    tests: str = "all",
    profile: str = FLAT_PROFILE,
    view: str = "context",
    max_context_chars: int = DEFAULT_QUERY_CONTEXT_CHARS,
) -> None:
    validate_top_k(top_k)
    if type(max_context_chars) is not int or max_context_chars < 0:
        raise ValueError("max_context_chars must be an integer >= 0")
    for name, value, choices in (
        ("profile", profile, QUERY_PROFILES),
        ("view", view, QUERY_VIEWS),
        ("tests", tests, QUERY_TESTS),
    ):
        if value not in choices:
            raise ValueError(f"{name} must be one of {', '.join(choices)}")
    for name, values, allowed_values in (
        ("paths", paths, None),
        ("unit_types", unit_types, QUERY_UNIT_TYPES),
        ("symbols", symbols, None),
        ("languages", languages, QUERY_LANGUAGES),
    ):
        if values is None:
            continue
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError(f"{name} must be an array of non-empty strings")
        if allowed_values is not None and any(value not in allowed_values for value in values):
            raise ValueError(f"{name} must contain only {', '.join(allowed_values)}")


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def _query_tokens(text: str) -> set[str]:
    """Keep full lexemes and add snake/camel/acronym/digit identifier components."""
    tokens: set[str] = set()
    for lexeme in set(_QUERY_LEXEME.findall(text)):
        tokens.add(lexeme.casefold())
        if lexeme.isdecimal() or (lexeme.isalpha() and (lexeme.islower() or lexeme.isupper())):
            continue
        for compound in lexeme.split("_"):
            if not compound:
                continue
            tokens.add(compound.casefold())
            for part in _CAMEL_BOUNDARY.split(compound):
                folded = part.casefold()
                tokens.add(folded)
                if not folded.isalpha() and not folded.isdecimal():
                    tokens.update(_DIGIT_BOUNDARY.split(folded))
    return tokens


def _query_lexemes(text: str) -> list[QueryLexeme]:
    """Group generated aliases under their original normalized query lexemes."""
    groups: dict[str, set[str]] = {}
    for lexeme in set(_QUERY_LEXEME.findall(text)):
        full = lexeme.casefold()
        groups.setdefault(full, set()).update(_query_tokens(lexeme) - {full})
    return sorted(groups.items())


def _lexeme_quality(lexeme: QueryLexeme, vocabulary: set[str]) -> float:
    full, aliases = lexeme
    if full in vocabulary:
        return 1.0
    if not aliases:
        return 0.0
    hits = aliases & vocabulary
    # A shared number alone is not evidence for a compound identifier.
    if not any(not alias.isnumeric() for alias in hits):
        return 0.0
    return len(hits) / (1 + len(aliases))


def _retrievable(document: dict[str, Any]) -> bool:
    return document.get("unit_type") != "module" or bool(str(document.get("content", "")).strip())


def _document_search_text(document: dict[str, Any]) -> str:
    return " ".join(
        str(part)
        for part in (
            document.get("symbol", ""),
            document.get("qualified_name", ""),
            document.get("path", ""),
            document.get("content", ""),
        )
        if part
    )


def _context_text(document: dict[str, Any], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid context {name}: expected a non-empty string")
    return value


def _context_source_key(document: dict[str, Any]) -> SourceKey:
    metadata = document.get("metadata")
    file = metadata.get("file") if isinstance(metadata, dict) else None
    digest = file.get("sha256") if isinstance(file, dict) else None
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid context metadata.file.sha256")
    return (
        _context_text(document, "scope"),
        _context_text(document, "snapshot_id"),
        _context_text(document, "source_id"),
        _context_text(document, "path"),
        digest,
    )


def _context_line(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("Invalid context source coordinate: expected a positive integer")
    return value


def _context_document_lines(document: dict[str, Any]) -> list[tuple[int, str]]:
    start = _context_line(document.get("start_line"))
    end = _context_line(document.get("end_line"))
    if end < start:
        raise ValueError("Invalid context source span: end precedes start")
    content = document.get("content")
    if not isinstance(content, str):
        raise ValueError("Invalid context content: expected a string")
    lines = physical_lines(content, keepends=True)
    raw_ranges = document.get("content_ranges")
    if _context_text(document, "unit_type") == "module":
        if not isinstance(raw_ranges, list):
            raise ValueError("Invalid context module content_ranges: expected an array")
    else:
        if raw_ranges is not None:
            raise ValueError("Invalid context content_ranges: only modules have residual ranges")
        raw_ranges = [{"start_line": start, "end_line": end}]
    ranges: list[tuple[int, int]] = []
    previous_end = 0
    for interval in raw_ranges:
        if not isinstance(interval, dict):
            raise ValueError("Invalid context content_ranges entry")
        first = _context_line(interval.get("start_line"))
        last = _context_line(interval.get("end_line"))
        if not start <= first <= last <= end or first <= previous_end:
            raise ValueError(
                "Invalid context content_ranges: unordered, overlapping, or out of bounds"
            )
        ranges.append((first, last))
        previous_end = last
    if sum(last - first + 1 for first, last in ranges) != len(lines):
        raise ValueError("Invalid context content: source ranges do not match physical lines")
    positions = [number for first, last in ranges for number in range(first, last + 1)]
    return list(zip(positions, lines, strict=True))


def _merge_context_lines(
    source: _ContextSource, external_id: str, lines: Iterable[tuple[int, str]]
) -> None:
    if external_id not in source.external_ids:
        source.external_ids.append(external_id)
    for number, text in lines:
        previous = source.lines.get(number)
        if previous is not None and previous != text:
            raise ValueError(f"Conflicting context source line {source.key[3]}:{number}")
        source.lines[number] = text
        source.owners.setdefault(number, set()).add(external_id)


def _validate_context_sources(sources: Iterable[_ContextSource]) -> None:
    for source in sources:
        last_line = max(source.lines, default=0)
        if any(
            number < last_line and not text.endswith(("\n", "\r"))
            for number, text in source.lines.items()
        ):
            raise ValueError("Invalid context physical line: missing newline before a later line")


def _context_sources(items: list[dict[str, Any]]) -> list[_ContextSource]:
    sources: dict[SourceKey, _ContextSource] = {}
    for document in items:
        key = _context_source_key(document)
        source = sources.setdefault(key, _ContextSource(key))
        _merge_context_lines(
            source, _context_text(document, "external_id"), _context_document_lines(document)
        )
    _validate_context_sources(sources.values())
    return list(sources.values())


def _context_intervals(positions: Iterable[int]) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for number in sorted(positions):
        if intervals and number == intervals[-1][1] + 1:
            intervals[-1] = intervals[-1][0], number
        else:
            intervals.append((number, number))
    return intervals


def _context_header(key: SourceKey, start: int, end: int) -> str:
    _, snapshot_id, source_id, path, _ = key
    return (
        json.dumps(
            {
                "source_id": source_id,
                "snapshot_id": snapshot_id,
                "path": path,
                "start_line": start,
                "end_line": end,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    )


def _render_context(sources: Iterable[_ContextSource]) -> dict[str, Any]:
    text_parts: list[str] = []
    segments: list[dict[str, Any]] = []
    offset = 0
    for source in sources:
        scope, snapshot_id, source_id, path, file_hash = source.key
        for start, end in _context_intervals(source.lines):
            header = _context_header(source.key, start, end)
            separator = "\n\n" if text_parts else ""
            content = "".join(source.lines[number] for number in range(start, end + 1))
            owners = {owner for number in range(start, end + 1) for owner in source.owners[number]}
            offset += len(separator) + len(header)
            segments.append(
                {
                    "scope": scope,
                    "snapshot_id": snapshot_id,
                    "source_id": source_id,
                    "path": path,
                    "file_sha256": file_hash,
                    "start_line": start,
                    "end_line": end,
                    "text_start": offset,
                    "text_end": offset + len(content),
                    "external_ids": [key for key in source.external_ids if key in owners],
                }
            )
            text_parts.extend((separator, header, content))
            offset += len(content)
    return {"text": "".join(text_parts), "segments": segments}


def _assemble_context(items: list[dict[str, Any]]) -> dict[str, Any]:
    return _render_context(_context_sources(items))


def _bundle(
    items: list[dict[str, Any]], *, profile: str, query_text: str, seed_count: int
) -> dict[str, Any]:
    context = _assemble_context(items)
    characters = len(context["text"])
    return {
        "profile": profile,
        "query_text": query_text,
        "seed_count": seed_count,
        "expanded_count": max(0, len(items) - seed_count),
        "items": items,
        "context": context,
        "context_characters": characters,
        "context_segment_count": len(context["segments"]),
        "estimated_tokens": (characters + 3) // 4,
    }


def rank_documents(documents: list[dict[str, Any]], query_text: str) -> list[dict[str, Any]]:
    query_tokens = _tokenize(query_text)
    query_symbol = query_text.strip().lower()

    def score(document: dict[str, Any]) -> int:
        search_tokens = _tokenize(_document_search_text(document))
        overlap = len(query_tokens & search_tokens)
        symbol = document.get("symbol")
        exact_symbol_match = bool(
            query_symbol and isinstance(symbol, str) and symbol.lower() == query_symbol
        )
        return overlap + exact_symbol_match * 2

    scored = [(score(document), document) for document in documents if _retrievable(document)]
    return [
        document
        for rank, document in sorted(
            scored,
            key=lambda item: (
                -item[0],
                len(str(item[1].get("qualified_name", ""))),
                str(item[1].get("external_id", "")),
            ),
        )
        if rank > 0
    ]


def _rank_query_documents(
    documents: list[dict[str, Any]], query_text: str, query_lexemes: list[QueryLexeme]
) -> list[dict[str, Any]]:
    """Rank validated query candidates without changing historical profile helpers."""
    query_symbol = query_text.strip().casefold()
    if not query_lexemes:
        return []

    def score(document: dict[str, Any]) -> tuple[bool, float]:
        symbol = document["symbol"] or ""
        qualified_name = document["qualified_name"]
        exact = query_symbol in (symbol.casefold(), qualified_name.casefold())
        points = [0.0] * len(query_lexemes)
        # Each original query lexeme earns credit only for its best weighted field.
        for field_text, weight in (
            (symbol, 8.0),
            (qualified_name, 4.0),
            (document["path"], 2.0),
            (document["content"], 1.0),
        ):
            if all(point >= weight for point in points):
                break
            vocabulary = _query_tokens(field_text)
            if weight == 1.0:
                # Broad bodies have more opportunities for incidental overlap.
                weight /= 1 + math.log2(max(1.0, len(vocabulary) / 64))
            for index, lexeme in enumerate(query_lexemes):
                if points[index] < weight:
                    points[index] = max(points[index], weight * _lexeme_quality(lexeme, vocabulary))
        return exact, sum(points)

    scored = [(score(document), document) for document in documents if _retrievable(document)]
    return [
        document
        for (exact, points), document in sorted(
            scored,
            key=lambda item: (
                not item[0][0],
                -item[0][1],
                len(item[1]["qualified_name"]),
                item[1]["external_id"],
            ),
        )
        if exact or points > 0
    ]


def assemble_flat_bundle(
    documents: list[dict[str, Any]],
    *,
    query_text: str,
    top_k: int = 3,
) -> dict[str, Any]:
    validate_top_k(top_k)
    ranked = rank_documents(documents, query_text)
    items = ranked[:top_k]
    return _bundle(items, profile=FLAT_PROFILE, query_text=query_text, seed_count=len(items))


def _expand_bundle(
    documents: list[dict[str, Any]],
    seeds: list[dict[str, Any]],
    *,
    query_text: str,
) -> dict[str, Any]:
    by_external_id = {
        str(document.get("external_id")): document
        for document in documents
        if document.get("external_id")
    }
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for seed in seeds:
        external_id = str(seed.get("external_id", ""))
        if external_id and external_id not in seen:
            seen.add(external_id)
            items.append(seed)
        container_id = str(seed.get("container_id", ""))
        container = by_external_id.get(container_id)
        if container is None or not _retrievable(container):
            continue
        if container_id in seen:
            continue
        seen.add(container_id)
        items.append(container)

    return _bundle(items, profile=STRUCTURED_PROFILE, query_text=query_text, seed_count=len(seeds))


def assemble_structured_bundle(
    documents: list[dict[str, Any]],
    *,
    query_text: str,
    top_k: int = 3,
) -> dict[str, Any]:
    validate_top_k(top_k)
    seeds = rank_documents(documents, query_text)[:top_k]
    return _expand_bundle(documents, seeds, query_text=query_text)


def compare_profiles(
    documents: list[dict[str, Any]],
    *,
    query_text: str,
    top_k: int = 3,
) -> dict[str, Any]:
    flat = assemble_flat_bundle(documents, query_text=query_text, top_k=top_k)
    structured = _expand_bundle(documents, flat["items"], query_text=query_text)
    return {
        "query_text": query_text,
        "top_k": top_k,
        **{
            bundle["profile"]: {
                "seed_count": bundle["seed_count"],
                "expanded_count": bundle["expanded_count"],
                "estimated_tokens": bundle["estimated_tokens"],
                "context_characters": bundle["context_characters"],
                "context_segment_count": bundle["context_segment_count"],
                "external_ids": [item["external_id"] for item in bundle["items"]],
            }
            for bundle in (flat, structured)
        },
    }


def _query_documents_by_id(documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    # Validate fields used for filtering and ranking even when a document has no match.
    by_id: dict[str, dict[str, Any]] = {}
    for document in documents:
        if not isinstance(document, dict):
            raise ValueError("Invalid query document: expected an object")
        for name in ("external_id", "container_id", "path", "qualified_name"):
            _context_text(document, name)
        if document.get("language") not in QUERY_LANGUAGES:
            raise ValueError("Invalid query document language")
        if document.get("unit_type") not in QUERY_UNIT_TYPES:
            raise ValueError("Invalid query document unit_type")
        if "symbol" not in document or (
            document["symbol"] is not None and not isinstance(document["symbol"], str)
        ):
            raise ValueError("Invalid query document symbol")
        if not isinstance(document.get("content"), str):
            raise ValueError("Invalid query document content")
        external_id = document["external_id"]
        if external_id in by_id:
            raise ValueError(f"Duplicate query document external_id: {external_id}")
        by_id[external_id] = document
    return by_id


@dataclass(frozen=True)
class _QueryUnit:
    document: dict[str, Any]
    key: SourceKey
    lines: dict[int, str]
    role: str


class _BoundedContext:
    """Track source evidence separately from selected physical lines and exact rendered cost."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.sources: dict[SourceKey, _ContextSource] = {}
        self.selected: dict[SourceKey, set[int]] = {}
        # Interval endpoints permit O(1) marginal cost without rendering on every line.
        self.starts: dict[tuple[SourceKey, int], int] = {}
        self.ends: dict[tuple[SourceKey, int], int] = {}
        self.characters = 0
        self.reclaimed_characters = 0

    def register(self, document: dict[str, Any], role: str) -> _QueryUnit:
        key = _context_source_key(document)
        lines = dict(_context_document_lines(document))
        source = self.sources.setdefault(key, _ContextSource(key))
        _merge_context_lines(source, document["external_id"], lines.items())
        return _QueryUnit(document, key, lines, role)

    def covered(self, unit: _QueryUnit) -> set[int]:
        return self.selected.get(unit.key, set()) & unit.lines.keys()

    def try_all(self, units: list[_QueryUnit]) -> bool:
        proposed = {key: set(numbers) for key, numbers in self.selected.items()}
        for unit in units:
            proposed.setdefault(unit.key, set()).update(unit.lines)
        starts: dict[tuple[SourceKey, int], int] = {}
        ends: dict[tuple[SourceKey, int], int] = {}
        characters = 0
        for key, numbers in proposed.items():
            source = self.sources[key]
            for start, end in _context_intervals(numbers):
                characters += 2 if starts else 0
                characters += len(_context_header(key, start, end))
                characters += sum(len(source.lines[number]) for number in range(start, end + 1))
                if characters > self.limit:
                    return False
                starts[key, start] = end
                ends[key, end] = start
        self.selected = proposed
        self.starts = starts
        self.ends = ends
        self.characters = characters
        return True

    def try_line(self, unit: _QueryUnit, number: int) -> bool:
        key = unit.key
        selected = self.selected.setdefault(key, set())
        if number in selected:
            return True
        line_size = len(unit.lines[number])
        if line_size > self.limit:
            return False

        # Adding a line either starts, extends or joins adjacent rendered intervals.
        left = self.ends.get((key, number - 1))
        right = self.starts.get((key, number + 1))
        start = number if left is None else left
        end = number if right is None else right
        delta = line_size + len(_context_header(key, start, end))
        if left is not None:
            delta -= len(_context_header(key, left, number - 1))
        if right is not None:
            delta -= len(_context_header(key, number + 1, right))
        if left is None and right is None and self.starts:
            delta += 2
        elif left is not None and right is not None:
            delta -= 2
        if self.characters + delta > self.limit:
            return False

        if left is not None:
            del self.starts[key, left]
            del self.ends[key, number - 1]
        if right is not None:
            del self.starts[key, number + 1]
            del self.ends[key, right]
        self.starts[key, start] = end
        self.ends[key, end] = start
        selected.add(number)
        self.characters += delta
        self.reclaimed_characters += max(0, -delta)
        return True

    def render(self, units: list[_QueryUnit]) -> dict[str, Any]:
        # Order sources by their first included match, and owners by attempted match order.
        keys = dict.fromkeys(unit.key for unit in units if self.covered(unit))
        sources = []
        for key in keys:
            evidence = self.sources[key]
            numbers = self.selected[key]
            sources.append(
                _ContextSource(
                    key,
                    {number: evidence.lines[number] for number in numbers},
                    {number: evidence.owners[number] for number in numbers},
                    evidence.external_ids,
                )
            )
        context = _render_context(sources)
        if len(context["text"]) != self.characters:
            raise RuntimeError("Bounded context character accounting differs from rendering")
        return context


@dataclass
class _FragmentSelection:
    unit: _QueryUnit
    hits: deque[int]
    fallback: deque[int]
    neighbors: deque[int] = field(default_factory=deque)
    selected: set[int] = field(default_factory=set)

    def advance(self, context: _BoundedContext, candidates: deque[int]) -> bool:
        while candidates:
            number = candidates.popleft()
            if number in self.selected or not context.try_line(self.unit, number):
                continue
            self.selected.add(number)
            self.neighbors.extend(
                neighbor
                for neighbor in (number - 1, number + 1)
                if neighbor in self.unit.lines and neighbor not in self.selected
            )
            return True
        return False


def _fragment_selection(unit: _QueryUnit, query_lexemes: list[QueryLexeme]) -> _FragmentSelection:
    nonblank = [number for number, text in unit.lines.items() if text.strip()]
    scores = []
    for number in nonblank:
        vocabulary = _query_tokens(unit.lines[number])
        overlap = sum(_lexeme_quality(lexeme, vocabulary) for lexeme in query_lexemes)
        if overlap:
            scores.append((-overlap, number))
    hits = deque(number for _, number in sorted(scores))
    return _FragmentSelection(unit, hits, deque() if hits else deque(nonblank))


def _select_fragments(
    context: _BoundedContext, units: list[_QueryUnit], query_lexemes: list[QueryLexeme]
) -> None:
    # Validate the complete attempted source evidence, including lines outside the budget.
    _validate_context_sources(context.sources.values())
    if context.try_all(units) or context.limit == 0:
        return

    reclaimed_before = context.reclaimed_characters
    fragments = [_fragment_selection(unit, query_lexemes) for unit in units]
    # Give each candidate one feasible anchor before spending budget on further lexical hits.
    # Nonmatching anchors are only relevant to candidates matched via metadata.
    for fragment in fragments:
        if not fragment.advance(context, fragment.hits):
            fragment.advance(context, fragment.fallback)

    active = fragments
    while active:
        active = [fragment for fragment in active if fragment.advance(context, fragment.hits)]

    # Grow exact neighboring source lines fairly, without unrelated disconnected filler.
    active = fragments
    while active:
        active = [fragment for fragment in active if fragment.advance(context, fragment.neighbors)]

    # Joining two intervals can reclaim a header and separator. Give previously
    # uncovered candidates one bounded chance to use that newly available space.
    if context.reclaimed_characters > reclaimed_before:
        for unit in units:
            if not context.covered(unit):
                fragment = _fragment_selection(unit, query_lexemes)
                if not fragment.advance(context, fragment.hits):
                    fragment.advance(context, fragment.fallback)


def _query_match(unit: _QueryUnit, selected: set[int]) -> dict[str, Any]:
    scope, snapshot_id, _, _, file_sha256 = unit.key
    return {
        name: unit.document[name]
        for name in (
            "external_id",
            "source_id",
            "path",
            "language",
            "unit_type",
            "symbol",
            "qualified_name",
            "start_line",
            "end_line",
        )
    } | {
        "scope": scope,
        "snapshot_id": snapshot_id,
        "file_sha256": file_sha256,
        "role": unit.role,
        "included": bool(selected),
        "partial": bool(selected) and len(selected) != len(unit.lines),
        "included_ranges": [
            {"start_line": start, "end_line": end} for start, end in _context_intervals(selected)
        ],
    }


def query_documents(
    documents: list[dict[str, Any]],
    *,
    query_text: str,
    top_k: int = 3,
    paths: list[str] | None = None,
    unit_types: list[str] | None = None,
    symbols: list[str] | None = None,
    languages: list[str] | None = None,
    tests: str = "all",
    profile: str = FLAT_PROFILE,
    view: str = "context",
    max_context_chars: int = DEFAULT_QUERY_CONTEXT_CHARS,
) -> dict[str, Any]:
    """Retrieve ranked units or physical-line fragments within the canonical context budget."""
    validate_query_options(
        top_k=top_k,
        paths=paths,
        unit_types=unit_types,
        symbols=symbols,
        languages=languages,
        tests=tests,
        profile=profile,
        view=view,
        max_context_chars=max_context_chars,
    )
    if not isinstance(query_text, str):
        raise ValueError("query_text must be a string")
    by_id = _query_documents_by_id(documents)

    def matches_source(document: dict[str, Any]) -> bool:
        path = document["path"]
        return (
            (not paths or any(fnmatchcase(path, pattern) for pattern in paths))
            and (not languages or document["language"] in languages)
            and (tests == "all" or is_test_path(path) == (tests == "only"))
        )

    candidates = [
        document
        for document in documents
        if matches_source(document)
        and (not unit_types or document["unit_type"] in unit_types)
        and (not symbols or document["symbol"] in symbols or document["qualified_name"] in symbols)
    ]
    query_lexemes = _query_lexemes(query_text)
    seeds = _rank_query_documents(candidates, query_text, query_lexemes)[:top_k]
    selection = _BoundedContext(max_context_chars)
    seed_units = [selection.register(seed, "seed") for seed in seeds]
    _select_fragments(selection, seed_units, query_lexemes)
    container_units: list[_QueryUnit] = []
    if profile == STRUCTURED_PROFILE:
        seen = {seed["external_id"] for seed in seeds}
        for unit in seed_units:
            if not selection.covered(unit):
                continue
            seed = unit.document
            container_id = seed["container_id"]
            container = by_id.get(container_id)
            if container is None or not _retrievable(container):
                continue
            if _context_source_key(container) != _context_source_key(seed):
                raise ValueError("Invalid query container: different source provenance")
            if container_id in seen or not matches_source(container):
                continue
            seen.add(container_id)
            container_units.append(selection.register(container, "container"))
        _select_fragments(selection, container_units, query_lexemes)

    units = [*seed_units, *container_units]
    matches = [_query_match(unit, selection.covered(unit)) for unit in units]
    context = selection.render(units)
    omitted = sum(not match["included"] for match in matches)
    partial = sum(match["partial"] for match in matches)
    characters = len(context["text"])
    result = {
        "query_text": query_text,
        "profile": profile,
        "view": view,
        "top_k": top_k,
        "max_context_chars": max_context_chars,
        "seed_count": sum(match["included"] and match["role"] == "seed" for match in matches),
        "expanded_count": sum(
            match["included"] and match["role"] == "container" for match in matches
        ),
        "budget_omitted_count": omitted,
        "budget_partial_count": partial,
        "budget_exhausted": omitted > 0 or partial > 0,
        "context_characters": characters,
        "context_segment_count": len(context["segments"]),
        "estimated_tokens": (characters + 3) // 4,
        "matches": matches,
    }
    if view == "context":
        result["context"] = context
    elif view == "snippets":
        result["snippets"] = [
            segment | {"text": context["text"][segment["text_start"] : segment["text_end"]]}
            for segment in context["segments"]
        ]
    return result
