# AGENTS.md — pbip-doc

Guidance for AI coding agents working in or reporting issues against `pbip-doc`.

## Non-Negotiable Constraints
- **Python >= 3.8 & Zero Runtime Dependencies**: Use only the Python Standard Library (`dependencies = []` in `pyproject.toml`). Never introduce third-party runtime packages.
- **Pre-PEP 701 f-strings**: Do not nest matching quotes or backslashes inside `{...}` f-string expressions (must pass `test_no_nested_same_quote_inside_fstrings`).
- **Zero-JS Offline HTML**: Generated HTML portal pages must contain zero `<script>` tags and zero external CDN/network requests.
- **Cross-Platform Portability**: Never hardcode OS-specific absolute paths; always use normalized relative forward-slash paths.
- **Pure Renderers**: Keep semantic/AST/DAG logic in `pbip_doc/*.py` parsers and analyzers (`parser.py`, `report_parser.py`, `measure_analyzer.py`, `m_lineage.py`, `star_schema.py`), not in `pbip_doc/docgen/`.

## Architecture & Contribution Docs
- Engine design & boundaries: `ARCHITECTURE.md`
- Contributor workflow & PR rules: `CONTRIBUTING.md`

## Verification Commands
Run before opening any PR or finalizing a fix:
- Full test suite: `python -m unittest discover tests -v`
- Lint (CI parity): `ruff check pbip_doc --select F,E9`
- CLI smoke check: `python -m pbip_doc docgen samples/Ecommerce_Sales -o temp_smoke -f both` (delete `temp_smoke/` afterward)

## Opening Bug Reports (via `gh` CLI / API)
If opening an issue programmatically instead of using the web form (`.github/ISSUE_TEMPLATE/bug_report.yml`), structure the body with these headings:
- `### Diagnostic Output` — output of:
  `python -c "import sys, platform, pbip_doc; print('pbip-doc:', pbip_doc.__version__, '| OS:', platform.platform(), '| Python:', sys.version.split()[0])"`
- `### Affected Area` — one of: TMDL, TMSL, Power Query (M), DAX / UDFs, PBIR Report, HTML / SVG, Markdown / RAG, Workspace / Cross-Model, CLI / Config
- `### Exact CLI Command / Python Call Executed`
- `### Minimal Anonymized Reproduction Snippet` — strip confidential table/column names, server URLs, and credentials
- `### Full Traceback / Terminal Output`
