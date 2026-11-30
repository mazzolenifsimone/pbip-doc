# Architecture & Engine Design: `pbip-doc`

> **Technical Architecture Reference for Contributors and Coding Agents.**  
> Documents the repository layout, three-stage pipeline, public API boundary, internal modules, and verification workflow of `pbip-doc`.

---

## Core Architectural Constraints

Every change to `pbip-doc` must satisfy the following invariants:

1. **Zero External Runtime Dependencies**:
   - The package uses **100% Python Standard Library** modules (`argparse`, `base64`, `dataclasses`, `difflib`, `enum`, `hashlib`, `html`, `json`, `math`, `os`, `pathlib`, `re`, `sys`, `textwrap`, `typing`, `unittest`).
   - Third-party runtime dependencies are forbidden (`dependencies = []` in `pyproject.toml`, `requires-python = ">=3.8"`).
   - Keep f-strings compatible with Python 3.8 (avoid nested quotes and backslashes inside `{...}` expressions, which were introduced in PEP 701 / Python 3.12).
2. **Deterministic & Air-Gapped Execution**:
   - No network calls, telemetry, external binaries (e.g. Graphviz, Node.js), or live Analysis Services connections. All parsing and diagram generation run statically on local files.
3. **Zero-JS Offline HTML Portal**:
   - Generated HTML pages contain zero `<script>` tags (`pbip_doc/docgen/html/assets.py` defines `APP_JS = ""`) and zero external CDN requests.
   - Interactive navigation uses HTML5 and CSS only: `<details>`/`<summary>` sidebar trees, radio-input `:checked` tabs, CSS custom properties with build-time `--theme auto|light|dark` (`prefers-color-scheme: dark` in `auto` mode), and inline/linked vector SVGs.
   - Output supports custom page extensions via `--html-extension` (e.g. `aspx` for SharePoint Online Document Libraries).
4. **Canonical Pre-Documentation Contract & Pure Builders**:
   - Stage 1/2 produces canonical schemas (`PBIPSemanticModel`, `PBIPReportModel`, `WorkspaceScanResult`) serializable to JSON.
   - Stage 3 builders (`docgen/markdown/*`, `docgen/html/*`) operate as pure renderers over canonical dicts/models, `RouteManifest`, and `LinkResolver`, without re-implementing semantic parsing or lineage inference.
5. **Streaming Generation ($O(1)$ Memory)**:
   - `MarkdownDocGenerator.generate_documents()`, `HtmlDocGenerator.generate_documents()`, `WorkspaceDocGenerator.generate_markdown_documents()`, and `WorkspaceDocGenerator.generate_html_documents()` yield `(relative_path, content)` pairs lazily so large multi-model workspaces can be streamed to disk.
6. **Ingestion vs. Publication Scope & Zero-404 Routing**:
   - `DocGenConfig` separates **Ingestion Scope** (`read_models`, `read_reports`) from **Publication Scope** (`include_models`, `include_reports`, `include_etl`, `PublicationScope`).
   - `RouteManifest` pre-computes the exact set of published routes as a deterministic function of `(scan_result/model/report, PublicationScope, DocGenConfig)`. `LinkResolver` resolves links against the manifest and degrades unpublished targets to non-link text.
7. **Multi-Platform Portability**:
   - Never hardcode local absolute paths in source, tests, or generated outputs. All cross-document links use normalized relative forward-slash paths (`../tables/Orders.html`, `measures/Orders/Net_Profit_Margin.md`).

---

## Repository Structure

```text
pbip-doc/
├── pbip_doc/
│   ├── __init__.py                 # Public Python API exports (__all__) & __version__
│   ├── __main__.py                 # Enables `python -m pbip_doc`
│   ├── cli.py                      # `pbip-doc` CLI entrypoint & subcommand parsers
│   ├── tmdl_lexer.py               # Indentation-aware TMDL block lexer/parser
│   ├── parser.py                   # TMDL & TMSL (model.bim) semantic model parser
│   ├── model_schema.py             # Canonical semantic model dataclasses & enums
│   ├── dax_lexer.py                # O(N) DAX lexical scanner & identifier unescaper
│   ├── dax_formatter.py            # SQLBI-style DAX formatter consuming dax_lexer
│   ├── measure_analyzer.py         # Scope-aware DAX measure DAG & depth analyzer
│   ├── star_schema.py              # Topological Star/Snowflake/Bridge table classifier
│   ├── m_parser.py                 # Power Query (M) lexer & recursive-descent AST parser
│   ├── m_step_graph.py             # Intra-query M step dependency graph & backward slicer
│   ├── m_lineage.py                # Multi-hop Power Query lineage & source resolver
│   ├── m_formatter.py              # Power Query (M) expression formatter
│   ├── m_table_parser.py           # Inline M `#table(...)` parser & Markdown renderer
│   ├── report_schema.py            # Canonical PBIP report dataclasses
│   ├── report_parser.py            # PBIR & legacy report presentation parser
│   ├── codebase_scanner.py         # Multi-artifact workspace scanner & cross-model linker
│   └── docgen/
│       ├── __init__.py             # Docgen package exports
│       ├── config.py               # DocGenConfig & canonical output directory constants
│       ├── link_resolver.py        # PublicationScope & Zero-404 LinkResolver
│       ├── route_manifest.py       # Deterministic RouteManifest & RouteTarget symbol table
│       ├── layout_engine.py        # 3-level Layout-as-Code engine (Document -> Tab -> Block)
│       ├── section_engine.py       # DocSection & deterministic document assembly
│       ├── relationship_config.py  # Table role badge/diagram design tokens
│       ├── relationship_diagram.py # Pure-stdlib SVG relationship diagram generator
│       ├── report_summary.py       # Format-agnostic workspace & report summary helpers
│       ├── utils.py                # Slug disambiguation, YAML frontmatter & shared helpers
│       ├── workspace_engine.py     # Multi-artifact Markdown & HTML workspace orchestrator
│       ├── markdown/               # Modular Markdown builders & MarkdownDocGenerator
│       │   ├── __init__.py
│       │   ├── engine.py
│       │   ├── index.py
│       │   ├── table.py
│       │   ├── measure.py
│       │   ├── function.py
│       │   ├── expression.py
│       │   ├── dataflow.py
│       │   ├── report.py
│       │   └── visual.py
│       └── html/                   # Modular Zero-JS HTML builders & HtmlDocGenerator
│           ├── __init__.py
│           ├── engine.py
│           ├── layout.py
│           ├── assets.py
│           ├── common.py
│           ├── index.py
│           ├── table.py
│           ├── measure.py
│           ├── function.py
│           ├── expression.py
│           ├── dataflow.py
│           ├── report.py
│           └── visual.py
├── tests/                          # unittest suite (29 test modules)
├── samples/                        # Bundled sample PBIP & TMSL projects
├── assets/                         # Repository & default sidebar SVG/image assets
├── pyproject.toml                  # Package metadata & `pbip-doc` console script
├── README.md
└── ARCHITECTURE.md
```

---

## Three-Stage Decoupled Pipeline

```text
┌────────────────────────────────────────────────────────────────────┐
│                    STAGE 1: INGESTION & PARSING                    │
│  - TMDL Lexer / Parser       (tmdl_lexer.py, parser.py)            │
│  - TMSL / BIM Parser         (parser.py)                           │
│  - PBIR / Legacy Report      (report_parser.py)                    │
│  - Power Query M AST         (m_parser.py, m_step_graph.py,        │
│                               m_table_parser.py)                   │
│  - DAX Lexical Scanner       (dax_lexer.py)                        │
│  - Workspace Discovery       (codebase_scanner.py)                 │
└─────────────────────────────────┬──────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────┐
│             STAGE 2: SEMANTIC GRAPH & CANONICAL SCHEMA             │
│  - Canonical Contracts       (model_schema.py, report_schema.py)   │
│  - M Multi-Hop Lineage       (m_lineage.py)                        │
│  - Star/Snowflake Topology   (star_schema.py)                      │
│  - DAX DAG & Depth           (measure_analyzer.py)                 │
│  - Code Formatting           (dax_formatter.py, m_formatter.py)    │
│  - Cross-Model Bindings      (codebase_scanner.py)                 │
└─────────────────────────────────┬──────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────┐
│           STAGE 3: ROUTING, LAYOUT & DOCUMENT GENERATION           │
│  - Config & Scope            (docgen/config.py, link_resolver.py)  │
│  - Zero-404 Route Table      (docgen/route_manifest.py)            │
│  - Layout & Sections         (docgen/layout_engine.py,             │
│                               docgen/section_engine.py)            │
│  - SVG Topology Diagrams     (docgen/relationship_diagram.py)      │
│  - Workspace Orchestrator    (docgen/workspace_engine.py)          │
│  - Markdown Builders         (docgen/markdown/*.py)                │
│  - Zero-JS HTML Builders     (docgen/html/*.py)                    │
└────────────────────────────────────────────────────────────────────┘
```

---

## Public API vs. Internal Modules

### 1. Public Python API (`pbip_doc/__init__.py`)

`pbip_doc/__init__.py` defines the supported top-level programmatic surface (`__all__`):

Category | Exported Symbols
:--- | :---
**Schema Contracts & Enums** | `PBIPSemanticModel`, `TableDefinition`, `ColumnDefinition`, `RelationshipDefinition`, `MeasureDefinition`, `CalculationItemDefinition`, `HierarchyLevelDefinition`, `HierarchyDefinition`, `PerspectiveDefinition`, `CultureDefinition`, `PowerQuerySource`, `PowerQueryLineageNode`, `PowerQueryMergeJoin`, `SnowflakePath`, `TableRole`
**Parsing & Analysis** | `PBIPParser`, `MLineageResolver`, `StarSchemaResolver`, `MeasureDependencyResolver`
**Workspace Discovery** | `CodebaseScanner`, `WorkspaceScanResult`
**Lexers & Formatters** | `DaxToken`, `tokenize_dax`, `format_dax`, `strip_dax_comments`, `format_m`, `strip_m_comments`
**Documentation Generators & Config** | `DocGenConfig`, `MarkdownDocGenerator`, `HtmlDocGenerator`, `WorkspaceDocGenerator`

### 2. Public CLI (`pbip-doc` / `python -m pbip_doc`)

Defined in `pbip_doc/cli.py` (`build_parser()`, `main()`) and registered in `pyproject.toml` under `[project.scripts]` as `pbip-doc = "pbip_doc.cli:main"`:

Subcommand | Aliases | Responsibility
:--- | :--- | :---
`pbip-doc docgen <path>` | — | Scans a single model, report, canonical JSON, or workspace and writes Markdown and/or HTML documentation (`WorkspaceDocGenerator`).
`pbip-doc extract <path>` | `parse` | Parses a TMDL folder or `model.bim` via `PBIPParser` and writes canonical JSON (`PBIPSemanticModel.to_dict()`).
`pbip-doc inspect <path>` | `scan` | Prints an ASCII summary of semantic model topology, sources, and DAX measure depths to stdout.
`pbip-doc report-extract <path>` | — | Parses a `*.Report` directory or `report.json` via `ReportParser` and writes `PBIPReportModel.to_dict()` JSON.
`pbip-doc report-inspect <path>` | — | Prints a summary of report pages, spatial zones, visuals, and filter contexts to stdout.
`pbip-doc config` | — | Displays effective `DocGenConfig` JSON (`--show`) or writes a template `pbip_doc.config.json` (`--init`, `--force`).

Global early flag `--dump-default-layout [FILE]` outputs `get_default_layout_json()` from `pbip_doc/docgen/layout_engine.py` and exits.

---

### 3. Internal Modules: Ingestion, Lexing & Semantic Analysis (`pbip_doc/`)

These modules are internal implementation components unless explicitly re-exported by `pbip_doc/__init__.py`:

Module | Primary Role | Key Classes / Entry Points
:--- | :--- | :---
[`tmdl_lexer.py`](pbip_doc/tmdl_lexer.py) | Indentation-aware TMDL block tokenizer and declaration parser | `TMDLBlock`, `parse_tmdl()`, `find_blocks()`, `find_first_block()`, `parse_declaration_header()`, `unquote_tmdl_name()`, `clean_multiline_code()`, `clean_tmdl_description()`
[`parser.py`](pbip_doc/parser.py) | Semantic model parser for TMDL directories and TMSL (`model.bim`) JSON | `PBIPParser` (`parse()`, `parse_tmdl_dir()`, `parse_bim_file()`, `parse_bim_dict()`, `resolve_semantic_model()`, `compute_upstream_models()`)
[`model_schema.py`](pbip_doc/model_schema.py) | Strongly-typed canonical semantic model dataclasses, enums, and lineage helpers | `PBIPSemanticModel`, `TableDefinition`, `PartitionDefinition`, `ColumnDefinition`, `RelationshipDefinition`, `MeasureDefinition`, `FunctionDefinition`, `FunctionParameter`, `CalculationItemDefinition`, `HierarchyDefinition`, `PerspectiveDefinition`, `CultureDefinition`, `StarSchemaTopology`, `TableRoleClassification`, `UpstreamModelSummary`, `PowerQueryLineageNode`, `compute_upstream_models()`, `resolve_expression_type_and_inline()`
[`m_parser.py`](pbip_doc/m_parser.py) | Power Query (M) lexer and recursive-descent AST parser | `MLexer`, `MParser`, `parse_m()`, `MNode`, `MLetExpr`, `MStep`, `MFunctionExpr`, `MInvocationExpr`, `MSectionDocument`, `MUnresolvedExpr`
[`m_step_graph.py`](pbip_doc/m_step_graph.py) | Intra-query M `let...in` step dependency graph, backward slicing, and navigation resolver | `MStepGraph` (`get_lineage_steps()`, `get_unused_steps()`)
[`m_lineage.py`](pbip_doc/m_lineage.py) | Multi-hop M lineage resolver tracing staging queries and physical sources | `MLineageResolver` (`get_lineage_for_table()`, `get_lineage_for_query()`, `get_all_nodes()`, `get_all_root_sources()`)
[`m_formatter.py`](pbip_doc/m_formatter.py) | Power Query (M) code formatter and comment stripper | `format_m()`, `strip_m_comments()`
[`m_table_parser.py`](pbip_doc/m_table_parser.py) | Parser and Markdown table renderer for M inline `#table(...)` literals | `MInlineTable`, `parse_m_inline_table()`
[`dax_lexer.py`](pbip_doc/dax_lexer.py) | Single-source-of-truth $O(N)$ DAX lexical scanner and identifier unescaper | `DaxToken`, `tokenize_dax()`, `strip_dax_comments()`, `unescape_dax_table()`, `unescape_dax_bracket()`
[`dax_formatter.py`](pbip_doc/dax_formatter.py) | SQLBI-style DAX formatter consuming `dax_lexer` tokens | `format_dax()`
[`star_schema.py`](pbip_doc/star_schema.py) | Pure topological DAG classifier for Fact, Dimension, Snowflake Outrigger, Bridge, Date, Calculation Group, and Utility tables | `StarSchemaResolver` (`classify_tables()`, `resolve_topology_and_snowflakes()`)
[`measure_analyzer.py`](pbip_doc/measure_analyzer.py) | Scope-stack DAX dependency resolver, calculation depth, and downstream impact analyzer | `MeasureDependencyResolver` (`analyze()`), `compute_upstream_measure_refs()`
[`report_schema.py`](pbip_doc/report_schema.py) | Canonical dataclasses for report pages, spatial coordinates, visuals, and filter context | `PBIPReportModel`, `PageDefinition`, `VisualDefinition`, `CalculationContext`, `SpatialPosition`, `BoundingBox`, `EvaluatedMetric`, `SlicingCoordinate`, `ActiveFilter`, `PagePanelFilter`, `PageSlicer`, `ReportSummary`, `parse_measure_reference()`
[`report_parser.py`](pbip_doc/report_parser.py) | Parser for PBIR (`definition/pages/*/visual.json`) and legacy (`report.json`) reports | `ReportParser` (`parse()`)
[`codebase_scanner.py`](pbip_doc/codebase_scanner.py) | Recursive workspace discovery, report-to-model binding, and cross-model symbol/lineage indexing | `CodebaseScanner` (`scan()`), `WorkspaceScanResult`, `DiscoveredModel`, `DiscoveredReport`, `DiscoveredPbip`, `populate_model_symbols_from_dict()`

---

### 4. Internal Modules: Document Generation, Routing & Builders (`pbip_doc/docgen/`)

#### Core Orchestration, Configuration & Routing

Module | Primary Role | Key Symbols
:--- | :--- | :---
[`docgen/__init__.py`](pbip_doc/docgen/__init__.py) | Re-exports docgen generators, builders, config, layout, and routing primitives | `DocGenConfig`, `RouteManifest`, `LinkResolver`, `PublicationScope`, `WorkspaceDocGenerator`, `MarkdownDocGenerator`, `HtmlDocGenerator`
[`docgen/config.py`](pbip_doc/docgen/config.py) | Scoped configuration loader/validator (`pbip_doc.config.json`, `--set`, artifact overrides) and immutable canonical directory constants | `DocGenConfig`, `CANONICAL_MODELS_SUBDIR`, `CANONICAL_REPORTS_SUBDIR`, `CANONICAL_TABLES_SUBDIR`, `CANONICAL_MEASURES_SUBDIR`, `CANONICAL_FUNCTIONS_SUBDIR`, `CANONICAL_EXPRESSIONS_SUBDIR`, `CANONICAL_VISUALS_SUBDIR`, `CANONICAL_DIAGRAMS_SUBDIR`, `CANONICAL_ASSETS_SUBDIR`
[`docgen/route_manifest.py`](pbip_doc/docgen/route_manifest.py) | Pre-computes deterministic route symbol table with collision-disambiguated slugs and external/upstream URL targets | `RouteManifest` (`build()`, `resolve_*()`), `RouteTarget` (`get_url()`)
[`docgen/link_resolver.py`](pbip_doc/docgen/link_resolver.py) | Enforces Zero-404 link generation and graceful plain-text degradation outside `PublicationScope` | `PublicationScope`, `LinkResolver` (`for_builder()`, `for_entity_builder()`, `link_to_*()`, `resolve_*_url()`)
[`docgen/layout_engine.py`](pbip_doc/docgen/layout_engine.py) | 3-level declarative Layout-as-Code engine (`Document -> Tab -> Block -> Functions`) | `DocumentLayout`, `TabLayout`, `BlockLayout`, `DEFAULT_LAYOUT_CONFIG`, `normalize_document_layout()`, `get_effective_document_layout()`, `render_document_html()`, `render_document_markdown()`, `get_default_layout_json()`
[`docgen/section_engine.py`](pbip_doc/docgen/section_engine.py) | Ordered section assembly for Markdown and HTML documents | `DocSection`, `DEFAULT_PAGE_HTML_TEMPLATE`, `assemble_markdown_document()`, `assemble_html_document()`
[`docgen/relationship_config.py`](pbip_doc/docgen/relationship_config.py) | Single source of truth for table role labels, badge CSS classes, and diagram color tokens | `ROLE_CONFIG`, `normalize_role_key()`, `get_table_role_short()`, `get_table_role_badge_class()`
[`docgen/relationship_diagram.py`](pbip_doc/docgen/relationship_diagram.py) | Pure-stdlib SVG relationship diagram generator (global model, Star Cluster, 1-hop focal table, utility views) | `RelationshipSvgGenerator` (`generate_model_svg()`, `generate_star_cluster_svg()`, `generate_table_svg()`, `generate_utility_svg()`, `build_diagram_assets()`)
[`docgen/report_summary.py`](pbip_doc/docgen/report_summary.py) | Format-agnostic workspace KPIs and report-to-model binding summaries filtered by `RouteManifest` | `get_published_workspace_summary()`, `resolve_report_models_and_pages()`
[`docgen/utils.py`](pbip_doc/docgen/utils.py) | Deterministic filename sanitization, disambiguated slug maps, YAML frontmatter serialization, and manifest/upstream lookup helpers | `sanitize_filename()`, `build_disambiguated_slug_map()`, `format_yaml_frontmatter()`, `resolve_manifest_rel_doc_path()`, `collect_etl_data_sources()`, `collect_upstream_model_flows()`
[`docgen/workspace_engine.py`](pbip_doc/docgen/workspace_engine.py) | Multi-artifact workspace streaming orchestrator for Markdown and HTML portals | `WorkspaceDocGenerator` (`generate_markdown_documents()`, `generate_html_documents()`, `write_to_directory()`)

#### Markdown Builders (`pbip_doc/docgen/markdown/`)

Module | Primary Role | Key Symbols
:--- | :--- | :---
[`docgen/markdown/engine.py`](pbip_doc/docgen/markdown/engine.py) | Streaming Markdown generator for single semantic models and attached reports | `MarkdownDocGenerator` (`generate_documents()`, `write_to_directory()`)
[`docgen/markdown/index.py`](pbip_doc/docgen/markdown/index.py) | Model overview (`README.md`) builder | `IndexDocBuilder`
[`docgen/markdown/table.py`](pbip_doc/docgen/markdown/table.py) | Table data dictionary & lineage builder (`tables/<slug>.md`) | `TableDocBuilder`
[`docgen/markdown/measure.py`](pbip_doc/docgen/markdown/measure.py) | DAX measure specification & DAG builder (`measures/<table_slug>/<measure_slug>.md`) | `MeasureDocBuilder`
[`docgen/markdown/function.py`](pbip_doc/docgen/markdown/function.py) | DAX User-Defined Function (UDF) builder (`functions/<slug>.md`) | `FunctionDocBuilder`
[`docgen/markdown/expression.py`](pbip_doc/docgen/markdown/expression.py) | Power Query shared expression/parameter builder (`etl/<slug>.md`) | `ExpressionDocBuilder`
[`docgen/markdown/dataflow.py`](pbip_doc/docgen/markdown/dataflow.py) | Model ETL & Dataflow overview builder (`etl/README.md`) | `DataflowDocBuilder`
[`docgen/markdown/report.py`](pbip_doc/docgen/markdown/report.py) | Workspace catalog (`README.md`) and report overview (`reports/<report>/README.md`) builders | `WorkspaceIndexDocBuilder`, `ReportDocBuilder`
[`docgen/markdown/visual.py`](pbip_doc/docgen/markdown/visual.py) | Report page, canvas spatial layout, and visual SVG mini-map builder (`visuals/<page>.md`) | `PageVisualDocBuilder`, `VisualDocLabels`

#### HTML Portal Builders (`pbip_doc/docgen/html/`)

Module | Primary Role | Key Symbols
:--- | :--- | :---
[`docgen/html/engine.py`](pbip_doc/docgen/html/engine.py) | Streaming Zero-JS HTML portal generator for single models and attached reports | `HtmlDocGenerator` (`generate_documents()`, `write_to_directory()`)
[`docgen/html/layout.py`](pbip_doc/docgen/html/layout.py) | Universal HTML page shell, `<details>` sidebar tree, breadcrumbs, theme attributes, and logo resolver | `WorkspaceHtmlLayoutBuilder` (`wrap_page()`), `resolve_html_theme_mode()`, `get_html_theme_attr()`, `get_relative_root()`, `get_expression_badge_info()`, `resolve_logo_asset()`
[`docgen/html/assets.py`](pbip_doc/docgen/html/assets.py) | Embedded Light/Dark CSS stylesheet provider and Zero-JS stub | `STYLE_CSS`, `get_html_css()`, `get_html_js()` (`""`)
[`docgen/html/common.py`](pbip_doc/docgen/html/common.py) | HTML escaping, inline SVG icon helpers, and shared UDF dependency table renderer | `escape()`, `get_svg_galaxy()`, `get_svg_star()`, `get_svg_utility()`, `get_svg_dataflow()`, `get_svg_datamodel()`, `get_svg_report()`
[`docgen/html/index.py`](pbip_doc/docgen/html/index.py) | Model architecture overview page (`index.html`) | `HtmlIndexBuilder`
[`docgen/html/table.py`](pbip_doc/docgen/html/table.py) | Table detail page (`tables/<slug>.html`) | `HtmlTableBuilder`
[`docgen/html/measure.py`](pbip_doc/docgen/html/measure.py) | Measure detail page (`measures/<table_slug>/<measure_slug>.html`) | `HtmlMeasureBuilder`
[`docgen/html/function.py`](pbip_doc/docgen/html/function.py) | DAX UDF detail page (`functions/<slug>.html`) | `HtmlFunctionBuilder`
[`docgen/html/expression.py`](pbip_doc/docgen/html/expression.py) | Power Query expression detail page (`etl/<slug>.html`) | `HtmlExpressionBuilder`
[`docgen/html/dataflow.py`](pbip_doc/docgen/html/dataflow.py) | Model ETL & Dataflow overview page (`etl/index.html`) | `HtmlDataflowOverviewBuilder`
[`docgen/html/report.py`](pbip_doc/docgen/html/report.py) | Workspace catalog (`index.html`) and report overview (`reports/<report>/index.html`) | `HtmlWorkspaceIndexBuilder`, `HtmlReportBuilder`
[`docgen/html/visual.py`](pbip_doc/docgen/html/visual.py) | Report page & visual canvas page (`visuals/<page>.html`) | `HtmlVisualBuilder`

---

## Testing & Verification

All automated tests use Python's standard library `unittest` framework (`tests/`):

```bash
# Run the full unit test suite (29 test modules)
python -m unittest discover tests -v

# Run a single test module
python -m unittest tests/test_route_manifest.py -v

# CLI end-to-end smoke test (both Markdown and Zero-JS HTML)
pbip-doc docgen samples/Ecommerce_Sales -o temp_doc -f both
# Or without installing the package:
python -m pbip_doc docgen samples/Ecommerce_Sales -o temp_doc -f both

# Static lint checks (matches .github/workflows/ci.yml)
ruff check pbip_doc --select F,E9
```

### Contributor Test Conventions

- Use `unittest.TestCase` with self-contained fixtures or `tempfile.TemporaryDirectory`; do not introduce `pytest` or other external test dependencies.
- Name test files and test methods after the functional behavior under test (e.g. `test_route_manifest.py`, `test_slug_udf_casing_and_html_lists.py`), avoiding internal ticket IDs.
- Verify Zero-JS HTML invariants (`<script` absent), Zero-404 relative link integrity, and both `markdown` and `html` outputs when modifying builders or `RouteManifest`.
