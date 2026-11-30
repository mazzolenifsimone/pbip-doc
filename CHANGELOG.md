# Changelog

All notable changes to `pbip-doc` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.1] - 2026-11-30

### Fixed
- Fixed `test_no_nested_same_quote_inside_fstrings` path resolution so it scans `pbip_doc/` and `tests/` reliably in CI and local checkouts, enforcing `scanned_files > 0`.

### Changed
- Cleaned up stale `pbip-doc-gen` docstring reference in `pbip_doc/docgen/route_manifest.py`.

### Added
- Added `CHANGELOG.md`, `CONTRIBUTING.md`, `AGENTS.md` (for AI coding agents), and structured GitHub bug report YAML Issue Form (`.github/ISSUE_TEMPLATE/bug_report.yml`).

## [0.3.0] - 2026-11-30

### Added
- **Fabric & Semantic Model Coverage**: DirectLake and multi-partition Hybrid Table support; Calculation Groups/Items, Hierarchies, and dynamic format strings; `model.tmdl` metadata, Perspectives, and Cultures; expanded Fabric & enterprise Power Query (M) connectors.
- **Unified Workspace & Cross-Model Lineage**: Unified `WorkspaceDocGenerator` entry point, cross-model lineage resolution, root-only URLs for out-of-workspace upstream models, and formal separation of Ingestion Scope vs. Publication Scope.
- **Deterministic Routing & Zero-404**: `RouteManifest` symbol table, centralized `LinkResolver` & measure slug allocation, and deterministic filename collision disambiguation.
- **HTML / SVG / RAG Enhancements**: `--max-global-diagram-tables` threshold with Star Cluster-only fallback, theme-reactive empty relationship fallback SVG, `O(1)` aggregate-only YAML frontmatter across all Markdown builders, and deduplicated frontmatter tags.
- **CLI & Config**: `--version` flag, strict config validation, UTF-8 BOM support, and `include_etl` configuration nomenclature.

### Changed
- **Engine & Parsers**: Unified `dax_lexer`, stateless DAX formatter refactor, scope-stack DAX analyzer, and removal of redundant M/DAX regex fallbacks in favor of AST/lexer parsing; Star Schema topology classifier, `O(1)` DAX graph, and streaming writer.
- **Modular Architecture (`docgen/`)**: Decomposed `docgen/` into `docgen/html/` and `docgen/markdown/` subpackages, extracted `report_summary.py`, decomposed `workspace_engine.py`, and removed HTML regex rewriting in `layout_engine` / `section_engine`.
- **Configuration Pruning**: Consolidated `DocGenConfig` to 26 orthogonal settings and removed obsolete config keys.
- **Packaging, CI & Docs**: Aligned CI matrix through Python 3.14 with `ruff` lint and type-hint checks, added PyPI Trusted Publishing (`publish.yml`), and updated `README.md` for `pip install pbip-doc`.

### Removed
- Removed legacy MCP coupling from `pbip-doc-gen` and cleaned up 21 dead/unreferenced symbols.

## [0.2.0] - 2026-11-18

### Added
- Initial release of `pbip-doc`, a zero-dependency pure-Python static analysis and documentation generator for Microsoft Fabric and Power BI Project (`.pbip`) artifacts (TMDL & TMSL `model.bim` parsing, Power Query M AST & lineage, DAX measure DAG & depth, PBIR & legacy report parsing, Offline Zero-JS HTML Enterprise Wiki Portal, RAG-Ready Markdown Knowledge Base, `CodebaseScanner`, `RouteManifest`, `DocGenConfig`, and CLI).

[0.3.1]: https://github.com/mazzolenifsimone/pbip-doc/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/mazzolenifsimone/pbip-doc/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/mazzolenifsimone/pbip-doc/releases/tag/v0.2.0
