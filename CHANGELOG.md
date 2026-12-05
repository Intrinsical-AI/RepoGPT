# Changelog

## 0.15.0

- Direct queries can retain relevant physical-line fragments when whole
  units exceed the rendered-context budget. Seed fragments precede container
  expansion; source coordinates, provenance, file hashes and overlapping
  content validation are preserved.
- Query responses and the MCP output schema explicitly expose
  `partial`, `included_ranges` and `budget_partial_count` in every view.
  Budget omissions count only wholly excluded units.
- Query-specific lexical ranking prioritizes exact symbol and qualified-name
  matches, weights symbol, name, path and content, and recognizes identifier
  components without counting generated aliases as independent query terms.
  Broad body matches receive a length discount.
- Existing CLI flags, artifact formats, unbounded bundle helpers and profile
  comparison behavior remain unchanged.

## 0.14.0

- Add `repogpt query`, `repogpt_query` and the Python
  `query_documents` helper for direct retrieval from code-units v6.
- Filter ranked seeds by repository-relative path, unit type, symbol,
  language and test-file classification. Select seeds before optional
  one-hop container expansion under an explicit rendered-context budget.
- Return metadata, provenance-bearing snippets or deduplicated context with
  selection and budget evidence. AST v3, code-units v6 and the existing
  comparison and retrieval helper contracts remain unchanged.

## 0.13.0

- **Breaking CLI change.** Use `repogpt analyze` for inspection, `repogpt export`
  for artifact publication and `repogpt compare` for retrieval comparisons.
  Move `--emit` to `--projection` and pass `--output PATH` or `--stdout`
  explicitly for exports. The MCP entry point is `repogpt mcp` with the
  `[mcp]` extra installed. AST v3 and code-units v6 remain the artifact formats.
- **Python integration.** Install the distribution before importing RepoGPT.
  Import `assemble_flat_bundle` and `assemble_structured_bundle` from
  `repogpt.application.retrieval`.
- Source reads recheck file identity, size and metadata at the point of use.
  Analysis, comparison and export receipts handle a closed stdout consumer
  during the write, including small buffered results.

## 0.12.1

- Update the optional MCP SDK to 1.30.0, preserve AnyIO 4.14.2, and declare certifi/PyJWT/cryptography/pydantic-settings security floors in that extra. AST v3, code-units v6 and CLI/MCP output contracts remain unchanged.
- Isolate pre-commit and fixed filelock/virtualenv tooling in a stable Python 3.12 hook environment, installed before source sync; preserve Python 3.10 runtime and test compatibility.
- Refresh only the targeted dependency closure and its marker references; retain the existing package and native SDK acceptance routes.

## 0.12.0 (2026-10-23)

- **Breaking CLI and MCP surface:** `--extensions` replaces `--languages`; native MCP tools are `repogpt_analyze`, `repogpt_compare_profiles`, and `repogpt_export`. Update callers directly. The optional official SDK handles framing, lifecycle, version negotiation, schemas, and notifications; the internal runtime initializes with `2025-11-25`.
- Analysis and comparison are read-only. Export requires an explicit destination and returns a publication receipt with path, byte size, format, and SHA-256. Scope replacement remains opt-in and requires a complete analysis.
- Oversized export responses retain a compact receipt with `details_truncated: true` and the actual completeness/error state. If even that receipt cannot fit, the prepared file is discarded before publication and any existing destination is preserved.
- CLI destination checks run before analysis. The base-install `repogpt-mcp` entry point explains how to install the optional `[mcp]` extra. SDK logs start at WARNING and retain sanitized diagnostics.

## 0.11.0 (2026-10-21)

- Atomic artifact writes synchronize temporary-file bytes with `fsync` before replacement. Synchronization failures preserve the prior artifact and remove temporary files.
- Both distributions include the PEP 561 `py.typed` marker. The shared type-check gate covers `scripts/` and root `benchmark_*.py` helpers.
- CI requires Python 3.10 through 3.14; Python 3.15 is experimental and non-blocking, with prereleases allowed and no support classifier. Workflow permissions are limited to `contents: read`.
- The incompatible `audit/tools-20261004` snapshot at `8586131` is retired as the local `archive/audit-tools-20261004` branch. Preserve it for historical inspection; do not merge its different code-units v6 contract into this release line.
- **Breaking artifact contracts:** AST v3 and code-units v6 replace their prior generations. Regenerate artifacts and update consumers together; the retrieval loader accepts v6 only. Schemas reject unknown fields throughout recursive nodes, failures, statistics, metadata, and parser-specific attributes and metrics.
- AST import names are canonical in `dependencies`; remove `attributes.imported_names`. Links use `name`, `attributes.url`, and node `start_column`, without duplicate text/column attributes or link dependencies. Modules use `path`, without `attributes.relative_path`. Code-units metadata contains exactly `file`, `tags`, and `attributes`; per-document `repo_key`, `scope`, `snapshot_id`, and `source_id` remain.
- MCP supports only protocol 2025-06-18 and returns native `structuredContent` plus identical compact JSON text. Inline AST NDJSON uses an object containing `schema_version`, `format`, and `records`. Tool discovery includes strict output schemas covering artifacts, receipts, and execution-error objects.
- MCP comparison accepts `top_k` (integer >= 0, default 3), validating it before artifact reads. Emit tools accept `output_path`; file mode atomically replaces an existing regular artifact and returns path, format, schema version, byte size, SHA-256, and statistics. The receipt hashes the written UTF-8 chunks without rereading the destination. Path protections reject standard-I/O aliases, symlink/non-regular leaves, and existing repository source files, including filtered or fail-fast-unvisited files. Missing parent directories are not created.
- Retrieval profiles v3 preserve raw selected `items` and add deduplicated model context through `context.text` and provenance segments. The public `assemble_flat_bundle` and `assemble_structured_bundle` helpers merge overlapping physical source lines only within the same scope, snapshot, source, path, and file hash. Module residual ranges remain exact; conflicting coordinates fail. Token estimates use rendered context characters, including headers and separators. Comparison exposes context sizes; downstream RAG prompt builders are unchanged.
- Python integration uses concrete module imports instead of package-level reexports. File/request fields and comment extraction use extension names consistently; CLI `--languages` and MCP `languages` remain unchanged. File models reject empty relative paths. Projectors use canonical paths, digest ordering, and statistics without redundant fallbacks or summary construction.
- `make clean` uses a scoped helper for bytecode and pytest caches. `make distclean` additionally removes explicit root build/distribution/tool caches and root/`src` egg-info. Cleanup prunes named metadata and virtual environments of any name, never follows directory symlinks, and refuses protected removal trees before deleting anything.

## 0.10.0 (not released separately; included in 0.11.0)

- AST v2 derives node IDs from source origin and exports character-based `start_column`; syntax errors use relative paths and portable formatting.
- Code-units v5 emits a residual module for every parsed file with exact `content_ranges`, resolves every container to an emitted ancestor, and keeps empty modules as structural nodes. Retrieval profiles v2 ignore blank modules and zero-score matches.
- Collection reports pruned directories and distinguishes language filtering. `env`, `build`, and `dist` are no longer global ignores; each repository can exclude them in `.repogptignore`.
- Markdown parsing corrects ATX headings, links inside code and images, and TODO/comment detection. The external-parser experiment did not pass exact source-column mapping, so the existing parser remains.
- The local `rag-prototype` integration moves to v5 in the same change. There is no v4 alias or automatic migration; regenerate local artifacts and reingest them.
- Markdown decoding rejects invalid UTF-8 instead of replacing bytes, retaining the original digest and refusing scope replacement after a decode failure.
- Python special methods such as `__init__` and `__repr__` have public visibility. Markdown inline links handle nested labels, escaped delimiters, balanced destinations, and optional titles without including titles in URL attributes.
- MCP execution failures return JSON text `{"error":"message"}` with `isError: true`; successful and partial artifact payloads retain their existing shapes under protocol 2024-11-05.
- CLI distinguishes input I/O and internal consistency diagnostics from output failures while preserving exit codes. Collection records non-regular files with the internal skip reason `non_regular_file`.
- Development tools move from a published extra to the `dev` dependency group.

## 0.9.0

AST schema v1 and code-units schema v4 are retained. This version changes identity and replacement behavior.

### Changes

- `AnalyzeRepo.run` returns `(result, projection)` after validation, without writing output. CLI owns destinations and calls the writer explicitly; the writer port, `OutputTarget`, and MCP capture writer are removed.
- MCP tool results contain the artifact or comparison directly as JSON text with native `isError`; the extra envelope, CLI `exit_code`, and reserved `stderr` fields are removed. Request construction is inline in the analysis handler.

- Code-units metadata contains only file digest, tags, parser attributes, and dependencies; duplicate retrieval fields are removed. Loaded files retain decoded text and digest without retaining raw bytes. Python signatures use `ast.unparse`, and retrieval comparison ranks once for both profiles.
- JSON Schemas live under `src/repogpt/schemas` and are included as package resources in both wheel and source distributions.

- Blank repository paths are rejected before CLI path resolution; same-line Python imports use columns in their node identities, and directory ignore negations preserve rule precedence. MCP execution failures use native error results, retaining partial artifacts when available.

- Python retains declarations and imports inside all control-flow branches, exception handlers, finalizers, and match cases. Relative imports expose `attributes.import_level`.
- Source spans use physical LF/CRLF/CR lines. Python accepts valid BOMs and encoding cookies; invalid decoding produces a file failure with the original size and SHA-256.
- Python property accessors, overloads, and repeated declarations have distinct semantic IDs. Markdown heading suffixes avoid natural sibling slugs; same-line links include their starting column in internal IDs. Residual collisions abort emission.
- Markdown fences track the opening character and length, rejecting premature or malformed closers and suppressing headings/links inside code blocks.
- List-contained fences use their container indentation and stop at an outdent; block headings inside lists no longer turn following indented code into paragraph links. Original source spans and link columns are preserved.
- Oversized numeric JSON input that exceeds Python's decoder limit returns MCP `-32700`; the following request remains usable.
- CLI and MCP use STDERR for logs. MCP ignores notifications without responses or tool execution, validates tool arguments without coercion, distinguishes JSON-RPC error classes, and recovers for subsequent requests.
- Collection and input-read errors abort before artifact emission. An unreadable or invalid existing `.repogptignore` fails closed. File writes use an atomic replacement and preserve existing permissions.
- Retrieval comparison rejects malformed v4 inputs and duplicate identities. Negative/non-integer `top_k` values fail before ranking; zero yields empty bundles.
- Ruff and Mypy hooks use the lockfile versions. `make validate` is shared by local development and the existing Python 3.10–3.12 CI matrix.
- CLI and MCP terminate with `0` when the STDOUT consumer closes early, including buffered flush failures. Other output errors have one contextual diagnostic and return `3`; atomic destination protection is retained.
- CLI rejects `--stdout` together with `-o` and explicit `--flatten` with code-units before analysis. Remove the conflicting flag from scripts; `-o /dev/stdout` remains supported on its own.
- AST v1 validates nested children recursively while retaining both flat-node and whole-file-tree layouts. Invalid child shapes previously tolerated by the schema are now rejected; valid existing payloads keep their shape.
- Markdown no longer extracts links from indented code, while retaining paragraph/list continuation links. This adds no new IR nodes. Python comments preserve hashes after their initial delimiter; regenerate artifacts when relying on those extracted fields.
- Ruff import sorting is enabled, pytest configuration is centralized in `pyproject.toml`, and layer dependency tests match the documented architecture.
- Packaging uses SPDX metadata (`MIT`, `project.license-files`) and requires Setuptools 77.0.3 or newer for builds. Runtime dependencies and supported Python versions are unchanged.

### Identity and replacement rules

1. Automatic keys are `local-` plus a full SHA-256 of the canonical absolute path; moving a repository or using another clone changes its automatic identity. Pass `--repo-key my-project` (MCP `repo_key`) for a portable identity. Explicit keys must match `[a-z0-9][a-z0-9._-]{0,127}` without normalization.
2. The first occurrence of a Python declaration keeps its name segment; later siblings append `~2`, `~3`, etc., propagated into descendants. `symbol` is unchanged. Markdown `A`, `A`, `A-2` now uses `a`, `a-3`, `a-2`. AST link IDs change to include `start_column`.
3. Scope is `repogpt:{repo_key}`; filtering languages or tests does not create another scope.
4. Scope replacement is now explicit: use `--replace-scope --include-tests` and all supported languages, or MCP `replace_scope: true` and `include_tests: true`. Incomplete selectors are rejected before analysis. Empty results, parse/decode failures, early stop, and eligible files omitted by size/binary guards refuse replacement without overwriting an existing artifact. Ignore rules and symlink exclusions define the collection universe.
5. RepoGPT emits artifacts; importing data and deleting previous scopes are outside its responsibilities.

Top-level Markdown code fences now use the reserved `@module` section in their
external IDs and qualified names. This changes preamble IDs previously using
`root`; it prevents them from aliasing fences under a literal `# Root` heading
and makes heading code IDs independent of preamble edits. Existing artifacts
remain readable. Regenerate observations with the same explicit repository key;
replace an existing consumer scope only through its reviewed full-snapshot
import route. No compatibility alias or automatic data migration is provided.

Normal partial or empty exports remain available with `replace_scope: false`. Parse/decode failures return CLI `2` (`1` with fail-fast); invalid arguments use `2` without output; I/O failures and refused replacements use `3`. Early STDOUT consumer close returns `0`, which does not certify a complete analysis or delivery. MCP uses `-32602` for arguments and tool results with `isError: true` for analysis failures or refused replacement.

### Removed internal surface

Removed the unused `calculate_file_hash` helper and its `CHUNK_SIZE`, `extract_todos_fixmes`, the redundant `should_ignore` wrapper/export, and never-populated `AnalysisStats.emitted_records` / `emitted_documents` fields. Public emitted counts remain in projection statistics. The remaining code uses the loader's `FileDigest`, parsed tags/comments, and `ignore_reason`.

Also removed `AnalysisRequest.log_level` and the unused `AnalysisStats.skipped_files` counter. Logging remains an entrypoint concern, and the full `AnalysisResult.skipped_files` list still supports replacement safety. The `domain` facade now exports `InvalidRequestError` and `UnsafeReplacementError` consistently with the other domain errors.

`all_comments`, the reachable AST path fallback, parser-specific tags, and test-name selection are retained. Signature whitespace follows `ast.unparse`. Python integrations should inspect comments directly for TODO/FIXME; Markdown module tags remain available.
