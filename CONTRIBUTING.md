# Contributing to `pbip-doc`

Thank you for your interest in contributing to `pbip-doc`! Before opening a pull request, please review the architectural constraints and development workflow below.

## Core Requirements

1. **Python >= 3.8 Compatibility**: All code in `pbip_doc/` and `tests/` must run cleanly on Python 3.8 through 3.14.
   - Avoid Python 3.12+ PEP 701 f-string syntax (do not nest matching quotes or backslashes inside `{...}` f-string expressions).
2. **Zero Runtime Dependencies**: `pbip_doc` uses **100% Python Standard Library** modules (`dependencies = []` in `pyproject.toml`). Do not add third-party runtime dependencies.
3. **Zero-JS & Offline-First HTML**: Generated HTML portal pages must remain free of `<script>` tags and external network/CDN requests.
4. **Cross-Platform Portability**: Never hardcode OS-specific absolute paths in source files, tests, or generated outputs; always use normalized relative forward-slash paths.

For detailed engine design and module boundaries, see [ARCHITECTURE.md](ARCHITECTURE.md).

## Development Setup

```bash
git clone https://github.com/mazzolenifsimone/pbip-doc.git
cd pbip-doc
python -m pip install -e .
```

You can also run `pbip-doc` directly from the repository root without installing:

```bash
python -m pbip_doc --help
```

## Running Tests & Linting

Run the full `unittest` suite (zero external dependencies required):

```bash
python -m unittest discover tests -v
```

Run the CLI smoke check against the bundled sample:

```bash
python -m pbip_doc docgen samples/Ecommerce_Sales -o temp_smoke -f both
```

If you have `ruff` installed locally, run static checks matching CI:

```bash
ruff check .
ruff check pbip_doc --select F,E9
```

## Pull Request Guidelines

- Keep pull requests focused and include unit tests in `tests/` for any bug fix or new feature.
- Ensure all `unittest` checks (including `test_no_nested_same_quote_inside_fstrings`) and `ruff` checks pass before submitting.
- Document user-facing changes in `CHANGELOG.md` under an `[Unreleased]` section when appropriate.
- Do not commit generated sample outputs or temporary directories (`temp_*`, `docs/`).
