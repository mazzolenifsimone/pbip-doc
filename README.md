# pbip-doc

> **Automated Documentation, Lineage Resolution, and Knowledge Extraction for Microsoft Fabric & Power BI Projects (`.pbip`).**

[![PyPI version](https://img.shields.io/pypi/v/pbip-doc.svg)](https://pypi.org/project/pbip-doc/)
[![Python](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Dependencies](https://img.shields.io/badge/dependencies-zero%20(standard%20library)-brightgreen.svg)]()
[![Air-Gap Safe](https://img.shields.io/badge/air--gap-100%25%20offline-success.svg)]()
[![CI Suite](https://github.com/mazzolenifsimone/pbip-doc/actions/workflows/ci.yml/badge.svg)](https://github.com/mazzolenifsimone/pbip-doc/actions/workflows/ci.yml)
[![Architecture](https://img.shields.io/badge/architecture-Zero--JS%20HTML%20%7C%20RAG--Ready%20MD-blueviolet.svg)](ARCHITECTURE.md)

![pbip-doc — Docs for people and AI](assets/pbip_doc_banner.jpg)

---

## 🎯 Context & Mission

With the emergence of Microsoft Fabric and Power BI Project files (`.pbip`), Business Intelligence development has shifted to modern software engineering practices: semantic models and reports are finally tracked as plain-text source files (TMDL, TMSL/BIM, PBIR) within Git repositories.

However, version-controlled text files do not automatically provide accessible knowledge:

* **The Human Knowledge Access Problem**: Business analysts, data engineers, and BI architects need holistic, immediate visibility into the semantic model:
  * **Obscure Calculation Hierarchies**: Business logic is buried across deeply nested DAX measures, table dependencies, and calculation groups, obscuring true calculation depth and dependency chains.
  * **Buried ETL Data Lineage**: Power Query (M) transformation steps, source connections, and dataflow ingestions are opaque and difficult to trace at a glance across separate table files.
  * **Heavyweight Desktop Lock-in**: Inspecting a data model or report schema traditionally requires launching heavyweight GUI tools (Power BI Desktop, Tabular Editor) that cannot run in headless CI/CD runners or automated environments.
  * **Absence of Dedicated Documentation Tooling**: The BI ecosystem lacks headless, CLI-driven living documentation generators. Teams are forced to manually maintain static Word/Excel data dictionaries or wiki pages that drift out of sync immediately.
* **The AI Knowledge Gap**: Generative AI coding assistants, enterprise copilots, and retrieval-augmented generation (RAG) engines require clean, structured, and pre-digested context:
  * **Broken Formula Boundaries**: Naive text splitters slice long DAX expressions and nested M queries mid-clause, destroying semantic integrity and syntax validity during chunking.
  * **Missing Graph & Topology Metadata**: Standard vector indexes lack calculation depth, table-relationship cardinalities, and upstream/downstream lineage needed for hybrid filtering and precise graph retrieval.
  * **Context Window Pollution**: Raw, unfiltered TMDL/TMSL dumps contain redundant visual formatting, display folders, and layout hashes that dilute model attention and waste token budget.
  * **Unstructured Ingestion Burden**: Without an automated compiler producing self-contained semantic markdown units (complete with YAML frontmatter), AI agents must parse and reconstruct relational topology on the fly.

**The Mission of `pbip-doc`**: Provide a fast, headless, zero-dependency static analysis engine that reads raw PBIP repositories and compiles their complete semantic architecture into two distinct, high-fidelity formats:
1. **For Humans**: A self-contained, offline Zero-JS HTML Enterprise Wiki Portal with collapsible `<details>` sidebar tree navigation, pure-CSS tab switching, embedded interactive vector relationship diagrams (hover-focus), and build-time Light/Dark/Auto theming.
2. **For AI Systems**: Atomic, pre-chunked Markdown documentation with structured YAML frontmatter, engineered specifically for vector databases and enterprise RAG retrieval.

---

## 💡 The Solution: How `pbip-doc` Delivers the Mission

Instead of connecting to a live Analysis Services database or launching external rendering processes, `pbip-doc` performs **direct static analysis** on source files in the file system.

```text
┌─────────────────────────────────┐
│     PBIP / Fabric Source        │
│  - TMDL / TMSL Semantic Models  │
│  - PBIR / Legacy Reports        │
└────────────────┬────────────────┘
                 │
                 ▼
┌─────────────────────────────────┐
│   Static Analysis Engine        │ ◄── Pure Python Standard Library
│  - Power Query M Lineage        │     (Zero runtime dependencies)
│  - Star/Snowflake Classifier    │
│  - DAX DAG & Depth Resolver     │
│  - Visual Canvas Geometry       │
└────────────────┬────────────────┘
                 │
        ┌────────┴────────┐
        ▼                 ▼
┌──────────────┐   ┌──────────────┐
│  For Humans  │   │   For AI     │
│  Offline HTML│   │  RAG-Ready   │
│  Wiki Portal │   │   Markdown   │
└──────────────┘   └──────────────┘
```

### Key Architectural Pillars

* **Zero External Dependencies**: Implemented entirely with the Python Standard Library (`re`, `json`, `pathlib`, `dataclasses`, `argparse`, `math`, `html`, `base64`). It runs in restricted, air-gapped corporate environments without `pip install` supply-chain risks.
* **Multi-Artifact Workspace Discovery**: Recursively detects all semantic models and reports across a repository, building a consolidated catalog with directory hierarchies and composite model mapping.
* **End-to-End M Lineage Resolution**: Parses Power Query M syntax (`let...in`, item access, custom functions) to trace data flows from physical storage endpoints (SQL Server, Lakehouse, SharePoint, OData, Web) through intermediate staging queries down to model tables.
* **Automated Topology & DAX DAG**: Automatically identifies Fact, Dimension, Snowflake Outrigger, and Bridge tables, while calculating directed acyclic graphs (DAGs) for DAX measures to determine calculation depth and downstream impact.
* **Pure Vector SVG Architecture**: Generates interactive Star/Snowflake relationship diagrams and visual mini-maps entirely in standard vector SVG, avoiding external renderers (Graphviz, Mermaid, Canvas) or JavaScript execution.
* **Zero-JS Offline Safety**: The generated HTML portal uses pure HTML5 & CSS (`<details>` collapsible sidebar tree, `:checked` tab switching, CSS grid/flexbox, and `prefers-color-scheme: dark` support in `auto` theme mode alongside build-time `--theme auto|light|dark`). It functions over the local `file://` protocol without JavaScript, hosting requirements, or browser security warnings.

---

## 🚀 Installation & Quickstart

### Installation

`pbip-doc` supports standard Python packaging as well as direct execution without installation:

```bash
# Option A: Install from PyPI (recommended)
# Exposes the `pbip-doc` command directly in your PATH
pip install pbip-doc

# Option B: Install from GitHub or editable mode for development
pip install git+https://github.com/mazzolenifsimone/pbip-doc.git

# Or clone and install in editable mode locally:
git clone https://github.com/mazzolenifsimone/pbip-doc.git
cd pbip-doc
pip install -e .

# Option C: Clone and run directly without installing (Zero setup)
git clone https://github.com/mazzolenifsimone/pbip-doc.git
cd pbip-doc
python -m pbip_doc --help
```

---

### Core Usage Examples

> [!TIP]
> **Try it immediately on the bundled sample:**
> ```bash
> pbip-doc docgen samples/Ecommerce_Sales -o ./docs -f both
> # Or running without installing:
> python -m pbip_doc docgen samples/Ecommerce_Sales -o ./docs -f both
> ```

#### 1. Document a Single Model or Workspace
Generate both the HTML Enterprise Wiki Portal and the AI RAG-ready Markdown docs:

```bash
# Generate both formats in ./docs
pbip-doc docgen path/to/model_or_workspace -o ./docs -f both
```

*(If running from a git clone without installing, simply use `python -m pbip_doc docgen ...`)*

#### 2. Generate Only the Offline HTML Wiki Portal
```bash
pbip-doc docgen path/to/model_or_workspace -o ./docs -f html
```

For direct hosting on Microsoft SharePoint Online or Microsoft Teams Document Libraries:
```bash
# Generate documentation with .aspx extension for direct SharePoint Online browsing
pbip-doc docgen path/to/model -o ./sharepoint_docs --html-extension aspx
```

#### 3. Generate Only Markdown for AI RAG Ingestion
```bash
pbip-doc docgen path/to/model_or_workspace -o ./kb_docs -f markdown
```

#### 4. Quick Terminal Inspection
Inspect model architecture and DAX depths directly in the console without writing files:

```bash
pbip-doc inspect path/to/model
```

---

## 📂 Output Structure & AI Knowledge Base Format

When compiled with `-f both`, `pbip-doc` always generates a unified **Workspace** structure (whether documenting a single PBIP project, a standalone `model.bim`, a pre-extracted canonical JSON, or an enterprise multi-model repository):

```text
docs/
├── html/                         ◄── Human Documentation (Open in any browser)
│   ├── index.html                │   Master workspace catalog & global lineage
│   ├── assets/style.css          │   Standalone CSS (Zero external network calls)
│   ├── models/<ModelName>/       │   Model overview (index.html), tables/, measures/, functions/, etl/, diagrams/
│   └── reports/<ReportName>/     │   Report overview (index.html) & visuals/ (canvas layouts, SVG mini-maps)
│
└── markdown/                     ◄── AI Knowledge Base (Ingest into Vector DB / LLM)
    ├── README.md                 │   Master repository index & dependency matrix
    ├── models/<ModelName>/       │   Atomic pages per model
    │   ├── README.md             │   Model catalog & architecture overview
    │   ├── tables/*.md           │   Data dictionaries and column origins
    │   ├── measures/**/*.md      │   DAX formulas with calculation depth metadata
    │   ├── functions/*.md        │   DAX User-Defined Functions (UDFs) & parameter specs
    │   ├── etl/*.md              │   Power Query M code and staging lineage
    │   └── diagrams/*.svg        │   Star/Snowflake & focal relationship SVG diagrams
    └── reports/<ReportName>/     │   Report overview (README.md) & visuals/*.md (visuals/assets/*.svg)
```

### Sample Machine-Readable YAML Frontmatter (Measure)

YAML frontmatter is **enabled by default in generated Markdown files** (can be omitted with `--no-frontmatter`) and is **not included in HTML files**. This allows vector chunkers (Azure AI Search, Pinecone, Qdrant, Chroma) to index semantic attributes as metadata filters:

```yaml
---
title: "Measure: [Net Profit Margin]"
pbip_project: Ecommerce_Sales
entity_name: Net Profit Margin
doc_type: dax_measure
table_name: Orders
calculation_depth: 2
is_base_measure: false
direct_dependencies_count: 2
upstream_dependencies_count: 2
referenced_functions_count: 0
downstream_measures_count: 1
referenced_tables_count: 1
referenced_columns_count: 2
tags:
  - semantic_model
  - dax_measure
  - depth_2
  - Orders
  - Net_Profit_Margin
  - Ecommerce_Sales
  - composite_measure
---
# Measure: `[Net Profit Margin]`
...
```

---

## 📋 Comprehensive CLI Reference

The `pbip-doc` command-line interface provides dedicated subcommands for documentation generation, metadata extraction, inspection, and configuration.

### Available Subcommands

Command | Description
:--- | :---
`docgen` | Generates modular Markdown and/or the HTML Enterprise Wiki Portal.
`extract` (alias: `parse`) | Parses a semantic model and exports a normalized, single-source-of-truth JSON metadata model.
`inspect` (alias: `scan`) | Outputs a detailed ASCII summary of model topology, data sources, and DAX DAG depths in the terminal.
`report-extract` | Parses a PBIP `*.Report` folder and exports its visual catalog as JSON.
`report-inspect` | Prints a summary of report pages, visuals, spatial zones, and calculation contexts.
`config` | Displays current defaults (`--show`) or initializes a custom `pbip_doc.config.json` (`--init`; use `--force` to overwrite an existing file).

---

### Detailed `docgen` Command Options

Below is the complete reference of parameters supported by `pbip-doc docgen <path>`:

#### 1. Core & Output Parameters
Flag | Type / Choices | Default | Description
:--- | :---: | :---: | :---
`-o, --output-dir` | Path | `docs/` | Destination directory for generated documentation files.
`-f, --format` | `markdown` \| `html` \| `both` | `html` | Output format to generate.
`--html-extension` | String | `html` | File extension for HTML pages (e.g. `html`, `aspx` for SharePoint Online browsing compatibility, or any custom extension).
`--project-name` | String | *Auto-detected* | Custom project name override for frontmatter metadata and headers.

#### 2. Scope & Inclusion Filters
Flag | Type / Choices | Default | Description
:--- | :---: | :---: | :---
`--no-read-models` | Flag | `False` | Ingestion Scope: skips scanning and ingesting semantic models into the knowledge graph.
`--no-read-reports` | Flag | `False` | Ingestion Scope: skips scanning and ingesting reports into the knowledge graph.
`--no-model, --no-models` | Flag | `False` | Publication Scope: excludes semantic model documentation (tables, measures, functions, model overview).
`--no-report, --no-reports` | Flag | `False` | Publication Scope: excludes report presentation documentation (pages, visuals, report overview).
`--no-etl` | Flag | `False` | Publication Scope: excludes Power Query ETL documentation (shared queries, expressions, ETL overview).
`--no-frontmatter` | Flag | `False` | Omits YAML frontmatter at the top of markdown documents.
`--include-auto-tables`| Flag | `False` | Includes Power BI internal auto-generated date/time tables.
`--include-inherited-entities`| Flag | `False` | Generates dedicated pages for inherited entities and remote measures.
`--exclude-tables` | Comma-separated | `None` | Comma-delimited list of table names to exclude from documentation.

#### 3. Styling, Branding & Visualization
Flag | Type / Choices | Default | Description
:--- | :---: | :---: | :---
`--theme` | `auto` \| `light` \| `dark` | `auto` | Color theme for the HTML portal (`auto` respects OS `prefers-color-scheme: dark`).
`--html-title` | String | *Auto-detected* | Custom title text displayed in the HTML portal header.
`--sidebar-icon` | Preset \| Path \| Inline SVG / Data-URI | `default` | Custom icon for HTML sidebar header: `'default'` (`pbip_doc_logo_large.svg`), preset name (`pbip_doc_logo`, `cube`, `database`, `barchart`, `fabric`, `catalog`), path to `.svg`/`.png`/`.jpg`/`.webp`/`.gif` file, inline `<svg>`/`<img>` snippet, or `Data-URI`.
`--no-diagrams, --no-relationship-diagrams` | Flag | `False` | Disables generation of SVG topological relationship diagrams.
`--max-global-diagram-tables` | Integer | `40` | Maximum tables in the global Star Schema SVG diagram before omitting it in favor of focused Star Cluster views only (`0` always omits global diagram; `< 0` disables limit).
`--workspace-grouping`| `folder` \| `flat` | `folder` | Catalog organization: `folder` (by directory) or `flat` (by artifact type).
`--workspace-folder-depth`| Integer | `1` | Subdirectory depth level when `workspace-grouping` is set to `folder`.

#### 4. Remote Linking
Flag | Type / Choices | Default | Description
:--- | :---: | :---: | :---
`--base-doc-url, --base-doc-path` | URL / Path | `None` | Base URL or path used to prefix internal documentation hyperlinks.
`--external-docs-base-url, --external-docs-base-path`| URL / Path | `None` | Base URL or path for cross-linking remote/external semantic models.
`--external-doc-path NAME=URL`| String (Repeated) | `None` | Explicit URL or directory path for a specific upstream external model (overrides `--external-docs-base-url`).

#### 5. Configuration File & Overrides
Flag | Type / Choices | Default | Description
:--- | :---: | :---: | :---
`-c, --config` | Path | `None` | Path to a custom `pbip_doc.config.json` configuration file.
`--layout-config` | Path | `None` | Path to a custom 3-level section layout JSON file.
`--dump-default-layout`| File Path | `None` | Exports default layout configuration JSON to stdout or file and exits.
`--set KEY=VALUE` | Key=Value | `None` | Directly overrides any configuration setting (can be repeated).
`--print-config` | Flag | `False` | Prints the resolved configuration to stdout before execution.

---

## ⚙️ Configuration File Reference (`pbip_doc.config.json`)

To standardize settings across your team or CI/CD pipelines, place a `pbip_doc.config.json` file in your repository root or target directory (run `pbip-doc config --init` to generate a template or `pbip-doc config --show` to inspect resolved values).

`DocGenConfig` exposes **27 orthogonal configuration parameters**:

Key | Type | Default | Description
:--- | :---: | :---: | :---
`read_models` | `bool` | `true` | Scan and ingest semantic models into the knowledge graph.
`read_reports` | `bool` | `true` | Scan and ingest reports into the knowledge graph.
`include_models` | `bool` | `true` | Publish semantic model documentation (overview, tables, measures, UDF functions).
`include_reports` | `bool` | `true` | Publish report presentation documentation (overview, visual pages, filters).
`include_etl` | `bool` | `true` | Publish Power Query ETL documentation (shared queries, expressions, ETL overview).
`exclude_auto_date_tables` | `bool` | `true` | Exclude Power BI auto-generated date tables (`LocalDateTable_*`, `DateTableTemplate_*`).
`excluded_tables` | `list[str]` | `[]` | Explicit list of table names to exclude.
`excluded_table_patterns` | `list[str]` | `["^LocalDateTable_.*", "^DateTableTemplate_.*", "^LocalDateTable\\b.*"]` | Regex patterns for table names to exclude from documentation.
`include_inherited_entities` | `bool` | `false` | Generate standalone pages for inherited entities (`partition = entity`) and external measures.
`include_yaml_frontmatter` | `bool` | `true` | Include structured YAML frontmatter at the top of generated Markdown documents.
`layout_config` | `dict \| str \| null` | `null` | Inline 3-level Layout-as-Code configuration dictionary or file path (`Document -> Tab -> Block -> Functions`).
`layout_config_path` | `str \| null` | `null` | Optional path to external layout configuration JSON file.
`output_dir` | `str` | `"docs"` | Target directory where documentation files are written.
`output_format` | `str` | `"html"` | Documentation format to emit (`"markdown"`, `"html"`, or `"both"`).
`html_extension` | `str` | `"html"` | File extension for HTML pages (e.g. `"html"` or `"aspx"` for SharePoint compatibility).
`html_theme` | `str` | `"auto"` | Default theme for HTML documentation portal (`"auto"`, `"light"`, or `"dark"`).
`html_title` | `str \| null` | `null` | Optional custom header title for HTML documentation portal.
`sidebar_icon` | `str \| null` | `"default"` | Custom icon for HTML sidebar header (`"default"`, preset name, path to `.svg`/`.png`/`.jpg`/`.webp`/`.gif` file, inline `<svg>`/`<img>` snippet, or `Data-URI`).
`include_relationship_diagrams` | `bool` | `true` | Generate responsive SVG relationship diagrams in the portal.
`max_global_diagram_tables` | `int` | `40` | Maximum tables in the global Star Schema SVG diagram before omitting it in favor of focused Star Cluster views only (`0` always omits; `< 0` disables limit).
`workspace_grouping` | `str` | `"folder"` | Grouping strategy for Workspace Catalog and Sidebar (`"folder"` or `"flat"`).
`workspace_folder_depth` | `int` | `1` | Directory depth level when `workspace_grouping` is `"folder"`.
`project_name` | `str \| null` | `null` | Explicit PBIP project name override for frontmatter indexing and portal titling.
`base_doc_url` | `str \| null` | `null` | Base URL or path for the documentation currently being generated.
`external_docs_base_url` | `str \| null` | `null` | Base URL or path containing documentation for external models (`<url>/<model_name>/`).
`external_doc_paths` | `dict[str, str]` | `{}` | Mapping of specific external model names to their documentation base URLs/paths.
`overrides` | `dict[str, dict]` | `{}` | Scoped configuration overrides keyed by relative artifact path, glob pattern, or artifact name.

### Example `pbip_doc.config.json`

```json
{
  "project_name": "Sales & Revenue Platform",
  "output_format": "both",
  "html_extension": "html",
  "html_theme": "auto",
  "sidebar_icon": "fabric",
  "exclude_auto_date_tables": true,
  "include_relationship_diagrams": true,
  "workspace_grouping": "folder",
  "workspace_folder_depth": 1,
  "excluded_tables": ["_DevScratch", "TempStaging"]
}
```

> [!TIP]
> Setting `"html_extension": "aspx"` enables native in-browser rendering when hosting generated documentation inside Microsoft SharePoint Online or Microsoft Teams Document Libraries.

---

## 🏗️ Technical Architecture & Internal Design

For detailed documentation on the internal engine architecture (Lexer/Parser implementations, AST data structures, Lineage Graph algorithms, and contribution standards), please consult [`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## 🧪 Testing

The test suite runs entirely on the standard Python `unittest` framework:

```bash
# Run all unit tests
python -m unittest discover tests -v
```

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
