"""
Master Index Markdown Document Builder for Semantic Models.

Owns: IndexDocBuilder (root README.md catalog linking tables, measures, functions, ETL, and report pages).
Inputs: Canonical semantic model dict, DocGenConfig, optional PBIPReportModel and RouteManifest.
Outputs: Dual-purpose Markdown index document with YAML frontmatter and external SVG diagram links.
Depends on: docgen.config, docgen.link_resolver, docgen.route_manifest, docgen.layout_engine, docgen.relationship_diagram, docgen.utils, dax_formatter.
"""

from typing import Dict, Any, List, Optional
from ..config import DocGenConfig
from ..link_resolver import LinkResolver, PublicationScope
from ..route_manifest import RouteManifest
from ..section_engine import DocSection
from ..layout_engine import render_document_markdown
from ..utils import (
    WS_REL_ROOT_FROM_INDEX,
    format_yaml_frontmatter,
    sanitize_filename,
    clean_project_name,
    get_model_upstream_summaries,
    normalize_data_source_entry,
    filter_local_scope_relationships,
    resolve_bound_reports_count,
    resolve_remote_table_context,
    resolve_remote_table_url,
    resolve_remote_measure_context,
    resolve_remote_measure_url,
    is_dataflow_table,
    resolve_manifest_entity_slug,
    get_known_udf_names,
)
from ..relationship_diagram import RelationshipSvgGenerator
from ...dax_formatter import format_dax


class IndexDocBuilder:
    """
    Builds the master catalog INDEX.md linking all generated table and measure documents.
    """

    def __init__(
        self,
        model_data: Dict[str, Any],
        config: Optional[DocGenConfig] = None,
        report_model: Optional[Any] = None,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.model = model_data
        self.config = config or DocGenConfig()
        self.report_model = report_model
        rep_name = getattr(report_model, "report_name", None) if report_model else None
        self.project_name = clean_project_name(
            project_name or self.config.project_name or model_data.get("project_name") or model_data.get("model_name") or rep_name
        )
        resolved_manifest = route_manifest
        if resolved_manifest is None:
            manifest_model = model_data
            if isinstance(model_data, dict) and not model_data.get("model_name") and not model_data.get("project_name"):
                manifest_model = {**model_data, "project_name": self.project_name}
            resolved_manifest = RouteManifest.build(
                model=manifest_model,
                report=report_model,
                scope=PublicationScope.from_config(self.config),
                config=self.config,
                is_workspace=False,
            )
        self.route_manifest = resolved_manifest
        self.link_resolver = LinkResolver.for_builder(
            self.config,
            self.route_manifest,
            rel_doc_path="README.md",
            is_html=False,
            model_data=self.model,
            target_model_name=(self.model.get("model_name") if isinstance(self.model, dict) else None) or self.project_name,
            target_report_name=rep_name,
        )

        self.valid_tables = [
            t for t in self.model.get("tables", [])
            if not self.config.is_table_excluded(t.get("name"))
        ]
        self.valid_measures = [
            m for m in self.model.get("measures", [])
            if not self.config.is_table_excluded(m.get("table"))
        ]
        self.valid_functions = self.model.get("functions", [])
        self.known_udfs = get_known_udf_names(self.model)
        self.expr_list = self.model.get("expressions") or self.model.get("shared_queries") or []
        self.data_sources = self.model.get("data_sources_summary") or []
        self.bound_reports_info = self.model.get("bound_reports_info") or []

    def build_markdown(self) -> str:
        frontmatter_str = self._build_frontmatter() if self.config.include_yaml_frontmatter else None
        header_block = self._build_header_block()

        registry = {
            "description": self._section_description,
            "star_schema_diagram": self._section_star_schema_diagram,
            "architecture": self._section_star_schema_diagram,
            "physical_data_sources": self._section_sources,
            "data_source_summary": self._section_sources,
            "sources": self._section_sources,
            "published_tables": self._section_tables,
            "tables": self._section_tables,
            "relationship_table": self._section_relationship_table,
            "relationships": self._section_relationship_table,
            "udf_functions": self._section_functions,
            "functions": self._section_functions,
            "measures": self._section_measures,
            "consuming_reports": self._section_consuming_reports,
            "reports": self._section_consuming_reports,
            "details": self._section_details,
            "dataflow": self._section_expressions,
            "expressions": self._section_expressions,
            "power_query": self._section_expressions,
        }

        return render_document_markdown(
            doc_type="model",
            frontmatter_str=frontmatter_str,
            header_block=header_block,
            registry=registry,
            config=self.config,
        )

    def _build_frontmatter(self) -> str:
        frontmatter = {
            "title": f"Semantic Model Documentation: {self.model.get('model_name')}",
            "pbip_project": self.project_name,
            "doc_type": "semantic_model_catalog",
            "format": self.model.get("source_format"),
            "tables_count": len(self.valid_tables),
            "measures_count": len(self.valid_measures),
            "functions_count": len(self.valid_functions),
            "expressions_count": len(self.expr_list),
            "data_sources_count": len(self.data_sources),
            "excluded_tables_count": self.model.get("excluded_tables_count", 0),
            "tags": ["semantic_model", "catalog", "pbip", sanitize_filename(self.project_name), self.model.get("model_name", "model")],
        }
        if self.report_model and self.config.read_reports:
            rep_pages = getattr(self.report_model, "pages", []) if hasattr(self.report_model, "pages") else self.report_model.get("pages", [])
            rep_name = getattr(self.report_model, "report_name", "") if hasattr(self.report_model, "report_name") else self.report_model.get("report_name", "")
            frontmatter["report_name"] = rep_name
            frontmatter["report_pages_count"] = len(rep_pages)
            if rep_name:
                frontmatter["tags"].append(sanitize_filename(rep_name))
            frontmatter["tags"].append("report")

        return format_yaml_frontmatter(frontmatter)

    def _build_header_block(self) -> str:
        bound_reports_cnt = resolve_bound_reports_count(
            self.model,
            bound_reports_info=self.bound_reports_info,
            report_model=self.report_model,
        )

        total_cols = sum(len(t.get("columns", [])) for t in self.valid_tables)

        lines = [
            f"# Semantic Model Documentation: `{self.model.get('model_name')}`",
            "",
            f"**Tables**: `{len(self.valid_tables)}` | **Measures**: `{len(self.valid_measures)}` | **Physical Columns**: `{total_cols}` | **Bound Reports**: `{bound_reports_cnt}`",
        ]
        return "\n".join(lines)

    def _get_upstream_models(self) -> List[Dict[str, Any]]:
        return get_model_upstream_summaries(self.model, self.config, route_manifest=self.route_manifest)

    # 1. Description
    def _section_description(self) -> DocSection:
        lines = [
            "## Description",
            "",
        ]
        if self.model.get("description"):
            lines.append(f"> {self.model['description']}")
            lines.append("")
        lines.append(
            f"Technical documentation and data dictionary catalog for semantic model **`{self.model.get('model_name')}`**. "
            "Every table, DAX measure, User-Defined Function, and ETL expression features a dedicated Markdown document complete with structured YAML frontmatter for search, retrieval, and technical reference."
        )

        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            content="\n".join(lines),
        )

    # 2. Physical Data Sources
    def _section_sources(self) -> DocSection:
        lines = [
            "## Detected Physical Data Sources",
            "",
            "| Connector Type | Connection / Target | Server | Database |",
            "| :--- | :--- | :--- | :--- |",
        ]
        up_models = self._get_upstream_models()
        up_names = {m.get("name", "") for m in up_models}
        known_expr_names = {
            (e.get("query_name") or e.get("name"))
            for e in self.expr_list
            if (e.get("query_name") or e.get("name"))
        }

        for raw_src in self.data_sources:
            src = normalize_data_source_entry(
                raw_src, self.model, self.config, up_names, route_manifest=self.route_manifest
            )
            stype = f"`{src.get('source_type')}`"
            raw_conn = src.get('connection_string', '—')
            param_q = src.get("parameter_query_name")
            if param_q and self.config.include_etl:
                p_val = src.get("parameter_value") or ""
                p_url = self.link_resolver.resolve_expression_url(param_q, model_scoped=True)
                val_note = f" *({p_val})*" if p_val else ""
                conn = f"[`{raw_conn}`]({p_url}){val_note}" if p_url else f"`{raw_conn}`{val_note}"
            elif param_q:
                p_val = src.get("parameter_value") or ""
                val_note = f" *({p_val})*" if p_val else ""
                conn = f"`{raw_conn}`{val_note}"
            elif raw_conn in known_expr_names and self.config.include_etl:
                p_url = self.link_resolver.resolve_expression_url(raw_conn, model_scoped=True)
                conn = f"[`{raw_conn}`]({p_url})" if p_url else f"`{raw_conn}`"
            else:
                conn = f"`{raw_conn}`"
            raw_server = src.get("server") or ""
            server = f"`{raw_server}`" if raw_server else "—"
            raw_db = src.get("database") or ""
            if raw_db and raw_db != "—":
                is_remote_model = src.get("is_remote_model", False)
                resolved_db_url = self.link_resolver.resolve_model_overview_url(raw_db)
                if resolved_db_url:
                    db = f"[**{raw_db}**]({resolved_db_url})"
                elif is_remote_model:
                    db = f"`{raw_db}` *(External Remote Model)*"
                else:
                    db = f"`{raw_db}`"
            else:
                db = "—"
            lines.append(f"| {stype} | {conn} | {server} | {db} |")

        if up_models:
            lines.extend([
                "",
                "### Upstream Models",
                "",
                "| Upstream Semantic Model | Connection Mode | Inherited Tables | External Measures |",
                "| :--- | :---: | :---: | :---: |",
            ])
            for up in up_models:
                up_name = up.get("name") or "Remote Semantic Model"
                t_cnt = up.get("tables_count", 0)
                m_cnt = up.get("measures_count", 0)
                mode_lbl = up.get("mode", "DirectQuery")
                via_model = up.get("via_model")
                via_suffix = f" *(via `{via_model}`)*" if via_model else ""
                up_url = self.link_resolver.resolve_model_overview_url(up_name)
                if up_url:
                    up_cell = f"[**{up_name}**]({up_url}){via_suffix}"
                elif up.get("target_model_slug"):
                    up_cell = f"**{up_name}**{via_suffix}"
                else:
                    up_cell = f"`{up_name}` *(External Remote Model)*{via_suffix}"
                lines.append(f"| {up_cell} | `{mode_lbl}` | {t_cnt} | {m_cnt} |")

        has_etl = bool(self.expr_list) or any(
            self.config.is_table_published(t) and is_dataflow_table(t)
            for t in self.valid_tables
        )
        if has_etl and self.config.include_etl:
            df_overview_url = self.link_resolver.resolve_etl_overview_url()
            if df_overview_url:
                lines.append("")
                lines.append(f"> 🔄 **Dataflow Overview**: View centralized ingestion pipelines and transformation architecture in [{self.project_name} Dataflow Overview]({df_overview_url}).")

        return DocSection(
            section_id="tab-sources",
            title="Physical Data Sources",
            nav_label=f"Data Sources ({len(self.data_sources)})",
            content="\n".join(lines),
        )

    def _resolve_unpublished_table_url(self, tbl: Dict[str, Any], name: str) -> Optional[str]:
        return resolve_remote_table_url(
            tbl,
            name,
            self.model,
            self.config,
            WS_REL_ROOT_FROM_INDEX,
            ".md",
            route_manifest=self.route_manifest,
            from_doc_path=self.link_resolver.current_doc_path,
        )

    def _resolve_table_link(self, name: str) -> str:
        tbl = next((t for t in self.model.get("tables", []) if t.get("name") == name), None)
        if tbl and not self.config.is_table_published(tbl):
            t_ctx = resolve_remote_table_context(tbl, name, self.model, route_manifest=self.route_manifest)
            origin_suffix = f" *(Origin: `{t_ctx['remote_table_name']}`)*" if t_ctx["is_renamed"] else ""
            ext_url = self._resolve_unpublished_table_url(tbl, name)
            if ext_url:
                return f"[`{name}`]({ext_url}) *(Inherited Entity)*{origin_suffix}"
            return f"`{name}` *(Inherited Entity)*{origin_suffix}"
        tbl_url = self.link_resolver.resolve_table_url(name, model_scoped=True)
        return f"[`{name}`]({tbl_url})" if tbl_url else f"`{name}`"

    # 3. Published Data Model Tables
    def _section_tables(self) -> DocSection:
        content = self._build_tables_catalog(self.valid_tables, self.valid_measures)
        return DocSection(
            section_id="tab-tables",
            title="Published Data Model Tables",
            nav_label=f"Tables ({len(self.valid_tables)})",
            content=content,
        )

    def _build_tables_catalog(self, tables: Optional[List[Dict[str, Any]]] = None, measures: Optional[List[Dict[str, Any]]] = None) -> str:
        lines = [
            "## Published Data Model Tables",
            "",
            "Tables analyzed and classified according to topological and heuristic criteria:",
            "",
            "| Table | Role | Refresh Policy | Columns | Measures |",
            "| :--- | :--- | :---: | :---: | :---: |",
        ]

        if tables is None:
            tables = self.valid_tables
        if measures is None:
            measures = self.valid_measures

        role_order = {"FACT": 0, "DIMENSION": 1, "LOOKUP_OUTRIGGER": 2, "DATE_DIMENSION": 3, "BRIDGE": 4, "PARAMETER_UTILITY": 5}
        sorted_tables = sorted(tables, key=lambda t: (role_order.get(t.get("role"), 99), t.get("name")))

        for t in sorted_tables:
            name = t.get("name")
            role = f"`{t.get('role')}`"
            inc_pol = t.get("incremental_refresh_policy")
            if inc_pol and inc_pol.get("is_enabled"):
                mode = inc_pol.get("mode")
                if mode == "hybrid":
                    refresh_badge = "⚡ Hybrid"
                else:
                    refresh_badge = "🔄 Incremental"
            elif t.get("is_inherited"):
                refresh_badge = "📦 Inherited"
            elif t.get("source_type") == "CalculatedTable":
                refresh_badge = "🧮 DAX Calc"
            else:
                refresh_badge = "Full"
            col_count = len(t.get("columns", []))
            m_count = len([m for m in measures if m.get("table") == name])
            if self.config.is_table_published(t):
                tbl_url = self.link_resolver.resolve_table_url(name, model_scoped=True)
                link = f"[`{name}`]({tbl_url})" if tbl_url else f"`{name}`"
                if t.get("is_inherited") or t.get("source_type") == "InheritedEntity":
                    t_ctx = resolve_remote_table_context(t, name, self.model, route_manifest=self.route_manifest)
                    if t_ctx["is_renamed"]:
                        link += f" *(Origin: `{t_ctx['remote_table_name']}`)*"
            else:
                t_ctx = resolve_remote_table_context(t, name, self.model, route_manifest=self.route_manifest)
                origin_suffix = f" *(Origin: `{t_ctx['remote_table_name']}`)*" if t_ctx["is_renamed"] else ""
                ext_url = self._resolve_unpublished_table_url(t, name)
                if ext_url:
                    link = f"[`{name}`]({ext_url}) *(External)*{origin_suffix}"
                else:
                    link = f"`{name}` — *(Inherited Entity)*{origin_suffix}" if t_ctx["is_renamed"] else "— *(Inherited Entity)*"
            lines.append(f"| {link} | {role} | {refresh_badge} | {col_count} | {m_count} |")

        return "\n".join(lines)

    def _format_star_schema_diagram_lines(self, heading_prefix: str = "##") -> List[str]:
        """Formats the Star Schema Relationship Diagram & Star Clusters Markdown lines."""
        svg_gen = RelationshipSvgGenerator(self.model, config=self.config)
        omit_global = svg_gen.should_omit_global_diagram()
        fact_tables = svg_gen.get_fact_tables()

        lines = [
            f"{heading_prefix} Star Schema Relationship Diagram",
            "",
        ]
        if omit_global:
            global_cnt = svg_gen.get_global_diagram_table_count()
            threshold = self.config.max_global_diagram_tables
            lines.append(
                f"> **Note:** Global relationship diagram omitted ({global_cnt} tables exceed configured threshold of `{threshold}`; override with `--max-global-diagram-tables`). Showing focused Star Cluster views only."
            )
        else:
            diag_url = self.config.resolve_model_diagram_svg_url()
            lines.extend([
                f"![Star Schema Relationship Diagram]({diag_url})",
                "",
                "*Visual entity relationship topology and role partitions across the semantic model.*",
            ])

        # Render Star Clusters summary table:
        # - When global diagram is omitted: render for all fact_tables (>= 1)
        # - When global diagram is present: render for Multi-Fact Galaxy (>= 2)
        try:
            if (omit_global and len(fact_tables) >= 1) or (not omit_global and len(fact_tables) >= 2):
                cluster_heading = (
                    "### Star Clusters by Fact Table"
                    if omit_global
                    else "### Star Clusters by Fact Table (Multi-Fact Galaxy Topology)"
                )
                cluster_intro = (
                    "Each Star Cluster isolates a Fact table with its conformed and dedicated dimensions, bridges, and snowflake outriggers."
                    if omit_global
                    else "The semantic model contains multiple Fact tables forming distinct dimensional Star Clusters. Each cluster isolates a Fact table with its conformed and dedicated dimensions, bridges, and snowflake outriggers."
                )
                lines.extend([
                    "",
                    cluster_heading,
                    "",
                    cluster_intro,
                    "",
                    "| Fact Table | Role | Connected Dimensions | Connected Bridges | Outriggers (Lookups) | Star Cluster Diagram |",
                    "| :--- | :--- | :---: | :---: | :---: | :--- |",
                ])
                for f_name in fact_tables:
                    cluster = svg_gen.extract_star_cluster(f_name)
                    c_dims = len(cluster.get("dimensions", []))
                    c_bridges = len(cluster.get("bridges", []))
                    c_outriggers = len(cluster.get("outriggers", []))
                    f_link = self._resolve_table_link(f_name)
                    pref_model = (self.model.get("model_name") if isinstance(self.model, dict) else None) or self.project_name
                    f_slug = resolve_manifest_entity_slug(
                        self.route_manifest,
                        "table",
                        f_name,
                        preferred_model=pref_model,
                    )
                    diag_table_url = self.config.resolve_index_table_diagram_svg_url(f_name, table_slug=f_slug)
                    lines.append(
                        f"| {f_link} | `FACT` | {c_dims} | {c_bridges} | {c_outriggers} | [📊 View Star Cluster]({diag_table_url}) |"
                    )
            elif omit_global and len(fact_tables) == 0:
                lines.extend([
                    "",
                    "No Fact tables were identified for Star Cluster views. Focused 1-hop relationship diagrams are available on each individual table page.",
                ])
        except Exception:
            pass

        return lines

    # 4. Star Schema and Diagram
    def _section_star_schema_diagram(self) -> Optional[DocSection]:
        if not self.config.include_relationship_diagrams:
            return None
        relationships = filter_local_scope_relationships(
            self.model.get("relationships", []),
            self.model.get("tables", []),
            self.config,
        )
        up_models = self._get_upstream_models()
        if not relationships and not up_models:
            return None

        lines = self._format_star_schema_diagram_lines(heading_prefix="##")

        return DocSection(
            section_id="star_schema_diagram",
            title="Star Schema Diagram",
            nav_label="Diagram",
            content="\n".join(lines),
        )

    def _format_upstream_composite_lines(self) -> List[str]:
        up_models = self._get_upstream_models()
        if not up_models:
            return []
        lines: List[str] = []
        for up in up_models:
            up_name = up["name"]
            t_cnt = up.get("tables_count", 0)
            m_cnt = up.get("measures_count", 0)
            target_model_slug = up.get("target_model_slug")
            up_url = self.link_resolver.resolve_model_overview_url(up_name)
            if up_url:
                l_badge = f"[**{up_name}**]({up_url})"
            elif target_model_slug:
                l_badge = f"**{up_name}**"
            else:
                l_badge = f"`{up_name}` *(External Remote Model)*"
            mode_lbl = up.get("mode", "DirectQuery")
            via_model = up.get("via_model")
            via_suffix = f" *(via `{via_model}`)*" if via_model else ""
            lines.append(
                f"> **Upstream Composite Link**: Inherits entities from {l_badge}{via_suffix} ({t_cnt} tables, {m_cnt} measures via `{mode_lbl}`)."
            )
        lines.append("")
        return lines

    def _section_relationship_table(self) -> Optional[DocSection]:
        relationships = filter_local_scope_relationships(
            self.model.get("relationships", []),
            self.model.get("tables", []),
            self.config,
        )
        if not relationships:
            return None

        lines = [
            "## Model Relationships",
            "",
        ]
        lines.extend(self._format_upstream_composite_lines())

        lines.extend([
            "### Active Relationships Matrix",
            "",
            "| From Table | From Column | Cardinality | Cross-Filtering | To Table | To Column | Status |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ])

        for r in relationships:
            status = "Active" if r.get("is_active", True) else "Inactive"
            from_t = r.get("from_table", "")
            to_t = r.get("to_table", "")
            from_c = r.get("from_column", "")
            to_c = r.get("to_column", "")
            card = r.get("cardinality", "")
            cross = r.get("cross_filtering_behavior", "")

            from_link = self._resolve_table_link(from_t)
            to_link = self._resolve_table_link(to_t)

            lines.append(
                f"| {from_link} | `{from_c}` | {card} | {cross} | {to_link} | `{to_c}` | {status} |"
            )

        return DocSection(
            section_id="relationship_table",
            title="Model Relationships",
            nav_label="Relationships",
            content="\n".join(lines),
        )


    def _build_architecture_and_relationships_section(self) -> Optional[str]:
        """Star Schema Architecture Diagram & Active Relationships Matrix."""
        relationships = filter_local_scope_relationships(
            self.model.get("relationships", []),
            self.model.get("tables", []),
            self.config,
        )
        if not relationships:
            return None

        lines = [
            "## Model Architecture & Relationships",
            "",
        ]
        lines.extend(self._format_upstream_composite_lines())

        lines.extend([
            "### Active Relationships Matrix",
            "",
            "| From Table | From Column | Cardinality | Cross-Filtering | To Table | To Column | Status |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ])

        for r in relationships:
            status = "Active" if r.get("is_active", True) else "Inactive"
            from_t = r.get("from_table", "")
            to_t = r.get("to_table", "")
            from_c = r.get("from_column", "")
            to_c = r.get("to_column", "")
            card = r.get("cardinality", "")
            cross = r.get("cross_filtering_behavior", "")

            from_link = self._resolve_table_link(from_t)
            to_link = self._resolve_table_link(to_t)

            lines.append(
                f"| {from_link} | `{from_c}` | {card} | {cross} | {to_link} | `{to_c}` | {status} |"
            )

        if self.config.include_relationship_diagrams:
            lines.append("")
            lines.extend(self._format_star_schema_diagram_lines(heading_prefix="###"))

        return "\n".join(lines)

    # 5. Power Query & Dataflow
    def _section_expressions(self) -> Optional[DocSection]:
        if not self.config.include_etl:
            return None
        content = self._build_expressions_catalog(self.expr_list)
        if not content:
            return None
        dataflow_tables = [
            t for t in self.valid_tables
            if is_dataflow_table(t)
        ]
        total_cnt = len(self.expr_list) + len(dataflow_tables)
        return DocSection(
            section_id="tab-expressions",
            title="Dataflow",
            nav_label=f"Dataflow ({total_cnt})",
            content=content,
        )

    def _build_expressions_catalog(self, expressions: Optional[List[Dict[str, Any]]] = None) -> str:
        exprs = expressions if expressions is not None else self.expr_list
        dataflow_tables = [
            t for t in self.valid_tables
            if is_dataflow_table(t)
        ]

        if not exprs and not dataflow_tables:
            return ""

        params = [
            e for e in exprs
            if e.get("expression_kind") == "parameter"
            or "IsParameterQuery" in e.get("full_m_expression", "")
            or "IsParameterQueryRequired" in e.get("full_m_expression", "")
        ]
        etls = [e for e in exprs if e not in params]

        df_overview_url = self.link_resolver.resolve_etl_overview_url()
        sections_md = [
            "## Power Query Dataflow & Expressions",
            "",
        ]
        if df_overview_url:
            sections_md.append(
                f"> 🔄 **Dataflow Overview**: View the centralized Power Query ingestion pipelines and transformation architecture in [{self.project_name} Dataflow Overview]({df_overview_url})."
            )

        # 1. Block: Loaded Model Tables Ingestion
        if dataflow_tables:
            tbl_lines = [
                f"### Loaded Model Tables Ingestion ({len(dataflow_tables)})",
                "",
                "Power Query M ingestion pipelines feeding data directly into the semantic model:",
                "",
                "| Ingested Table | Star Schema Role | Steps | Power Query Pipeline | Semantic Model Doc |",
                "| :--- | :--- | :---: | :--- | :--- |",
            ]
            for t in sorted(dataflow_tables, key=lambda x: x.get("name", "")):
                t_name = t.get("name", "Table")
                role = t.get("role", "DIM")
                lineage = t.get("power_query_lineage") or {}
                steps_cnt = len(lineage.get("steps", []))
                expr_url = self.link_resolver.resolve_expression_url(t_name, model_scoped=True)
                model_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
                expr_cell = f"[`{t_name}`]({expr_url})" if expr_url else f"`{t_name}`"
                model_cell = f"[`{t_name}`]({model_url})" if model_url else f"`{t_name}`"
                tbl_lines.append(f"| **`{t_name}`** | `{role}` | {steps_cnt} | {expr_cell} | {model_cell} |")
            sections_md.append("\n".join(tbl_lines))

        # 1. Dedicated Block: Power Query Parameters
        if params:
            param_lines = [
                f"### Query Parameters M ({len(params)})",
                "",
                "Configurable environment and deployment parameters governing connections, endpoints, and filters:",
                "",
                "| Parameter | Current Value | Data Type | Required | Consuming Queries & Tables | Document Link |",
                "| :--- | :--- | :---: | :---: | :--- | :--- |",
            ]
            for p in sorted(params, key=lambda x: x.get("query_name", "")):
                p_name = p.get("query_name") or "parameter"
                p_val = p.get("parameter_value") or "—"
                p_type = p.get("parameter_type") or "Any"
                p_req = "Yes" if p.get("parameter_required") else "No"

                # Downstream impact
                impacted = []
                for dt in p.get("downstream_tables", []):
                    dt_url = self.link_resolver.resolve_table_url(dt, model_scoped=True)
                    impacted.append(f"[`{dt}`]({dt_url})" if dt_url else f"`{dt}`")
                for dq in p.get("downstream_queries", []):
                    dq_url = self.link_resolver.resolve_expression_url(dq, model_scoped=True)
                    impacted.append(f"[`{dq}`]({dq_url})" if dq_url else f"`{dq}`")
                impact_str = ", ".join(impacted) or "— *(Unused)*"

                p_doc_url = self.link_resolver.resolve_expression_url(p_name, model_scoped=True)
                doc_link = f"[`{p_name}`]({p_doc_url})" if p_doc_url else f"`{p_name}`"
                param_lines.append(f"| `{p_name}` | `{p_val}` | `{p_type}` | {p_req} | {impact_str} | {doc_link} |")

            sections_md.append("\n".join(param_lines))

        # 2. Block: Shared ETL & Staging Queries
        if etls:
            etl_lines = [
                f"### Shared ETL & Staging Queries ({len(etls)})",
                "",
                "Intermediate data transformations, custom M functions, and static lookup tables:",
                "",
                "| Expression | Pipeline Role | Target Table | Downstream Tables | Root Sources | Document Link |",
                "| :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
            for expr in sorted(etls, key=lambda e: e.get("query_name", "")):
                name = expr.get("query_name") or "expression"
                is_inline = expr.get("is_inline_table", False)
                full_m = expr.get("full_m_expression", "")

                if is_inline or "#table" in full_m:
                    col_cnt = len(expr.get("inline_table_columns", []))
                    row_cnt = len(expr.get("inline_table_rows", []))
                    type_badge = f"📊 Inline Table (`{row_cnt}r × {col_cnt}c`)" if (col_cnt or row_cnt) else "📊 Inline Table"
                elif expr.get("is_m_function"):
                    type_badge = "λ Custom Function M"
                elif expr.get("is_staging", True):
                    type_badge = "🔄 Staging Query"
                else:
                    type_badge = "📦 Model Entity"

                target_t = expr.get("target_table") or "—"

                downstream = [
                    t for t in expr.get("downstream_tables", [])
                    if not self.config.is_table_excluded(t)
                ]
                if downstream:
                    t_links = []
                    for dt in downstream:
                        dt_url = self.link_resolver.resolve_table_url(dt, model_scoped=True)
                        t_links.append(f"[`{dt}`]({dt_url})" if dt_url else f"`{dt}`")
                    downstream_str = ", ".join(t_links)
                else:
                    downstream_str = "— *(Unloaded)*"

                sources = expr.get("root_sources", [])
                if sources:
                    src_types = sorted(list({s.get("source_type", "GENERIC") for s in sources}))
                    sources_str = ", ".join(f"`{st}`" for st in src_types)
                else:
                    sources_str = "—"

                expr_url = self.link_resolver.resolve_expression_url(name, model_scoped=True)
                doc_link = f"[`{name}`]({expr_url})" if expr_url else f"`{name}`"
                etl_lines.append(f"| `{name}` | {type_badge} | {target_t} | {downstream_str} | {sources_str} | {doc_link} |")

            sections_md.append("\n".join(etl_lines))

        return "\n\n".join(sections_md)

    # 6. UDF Functions (immediately before Measures)
    def _section_functions(self) -> Optional[DocSection]:
        content = self._build_functions_catalog(self.valid_functions)
        if not content:
            return None
        return DocSection(
            section_id="tab-functions",
            title="UDF Functions",
            nav_label=f"UDF Functions ({len(self.valid_functions)})",
            content=content,
        )

    def _build_functions_catalog(self, functions: Optional[List[Dict[str, Any]]] = None) -> str:
        funcs = self.valid_functions if functions is None else functions
        if not funcs:
            return ""

        lines = [
            f"## User-Defined Functions Catalog (UDFs) ({len(funcs)})",
            "",
            "DAX User-Defined Functions (UDFs) defined at semantic model scope (`functions.tmdl`):",
            "",
            "| Function Name | Return Type | Signature | Downstream Measures | Document Link |",
            "| :--- | :---: | :--- | :---: | :--- |",
        ]

        sorted_funcs = sorted(funcs, key=lambda f: f.get("name", ""))

        for fn in sorted_funcs:
            fn_name = fn.get("name")
            ret_type = fn.get("return_type") or "Variant"
            sig = fn.get("parameters_signature") or "()"
            down_count = len(fn.get("downstream_measures", []))
            fn_url = self.link_resolver.resolve_function_url(fn_name, model_scoped=True)
            link = f"[`{fn_name}`]({fn_url})" if fn_url else f"`{fn_name}`"
            lines.append(f"| `{fn_name}` | `{ret_type}` | `{sig}` | {down_count} | {link} |")

        # Detailed block per UDF: Description, Parameters List, and DAX
        for fn in sorted_funcs:
            fn_name = fn.get("name")
            ret_type = fn.get("return_type") or "Variant"
            sig = fn.get("parameters_signature") or "()"
            desc = fn.get("description")
            params = fn.get("parameters", [])
            expr = fn.get("expression") or fn.get("body") or ""
            fn_url = self.link_resolver.resolve_function_url(fn_name, model_scoped=True)
            fn_heading = f"[`{fn_name}`]({fn_url})" if fn_url else f"`{fn_name}`"

            lines.extend([
                "",
                f"### UDF: {fn_heading}",
                "",
                f"- **Description**: {desc if desc else '*No description provided.*'}",
                f"- **Return Type**: `{ret_type}`",
            ])
            if params:
                lines.extend([
                    "- **Parameters**:",
                    "",
                    "| Parameter | Data Type | Optional | Default Value | Description |",
                    "| :--- | :---: | :---: | :--- | :--- |",
                ])
                for p in params:
                    p_name = f"`{p.get('name')}`"
                    p_type = f"`{p.get('data_type') or 'Variant'}`"
                    p_opt = "Yes" if p.get("is_optional") else "No"
                    p_def = f"`{p.get('default_value')}`" if p.get("default_value") is not None else "—"
                    p_desc = p.get("description") or "—"
                    lines.append(f"| {p_name} | {p_type} | {p_opt} | {p_def} | {p_desc} |")
            else:
                lines.append(f"- **Parameters**: `{sig}`")

            formatted_dax = format_dax(
                expr,
                name=fn_name,
                entity_type="function",
                parameters_signature=sig,
                known_udfs=self.known_udfs,
            ) if expr else "-- No DAX formula provided"
            lines.extend([
                "",
                "```dax",
                formatted_dax,
                "```",
            ])

        return "\n".join(lines)

    # 7. Measures
    def _section_measures(self) -> DocSection:
        content = self._build_measures_catalog(self.valid_measures)
        return DocSection(
            section_id="tab-measures",
            title="Measures",
            nav_label=f"Measures ({len(self.valid_measures)})",
            content=content,
        )

    def _build_measures_catalog(self, measures: Optional[List[Dict[str, Any]]] = None) -> str:
        lines = [
            "## DAX Measures Catalog",
            "",
            "DAX measures indexed by calculation hierarchy (Calculation Depth):",
            "",
            "| Measure | Table | DAG Depth | Dependencies |",
            "| :--- | :--- | :---: | :--- |",
        ]

        if measures is None:
            measures = self.valid_measures
        sorted_measures = sorted(measures, key=lambda m: (m.get("calculation_depth", 0), m.get("table", ""), m.get("name", "")))

        for m in sorted_measures:
            m_name = m.get("name")
            tbl = m.get("table") or "Model"
            depth = f"Depth {m.get('calculation_depth', 0)}"
            if self.config.is_measure_published(m):
                meas_url = self.link_resolver.resolve_measure_url(tbl, m_name, model_scoped=True)
                link = f"[`[{m_name}]`]({meas_url})" if meas_url else f"`[{m_name}]`"
                if m.get("is_inherited") or m.get("is_external_measure"):
                    host_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == tbl), None)
                    m_ctx = resolve_remote_measure_context(m, m_name, tbl, host_tbl, model_data=self.model, config=self.config, route_manifest=self.route_manifest)
                    if m_ctx["is_renamed"]:
                        link += f" *(Origin: `[{m_ctx['remote_measure_name']}]`)*"
            else:
                host_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == tbl), None)
                m_ctx = resolve_remote_measure_context(m, m_name, tbl, host_tbl, model_data=self.model, config=self.config, route_manifest=self.route_manifest)
                origin_suffix = f" *(Origin: `[{m_ctx['remote_measure_name']}]`)*" if m_ctx["is_renamed"] else ""
                ext_url = resolve_remote_measure_url(
                    m,
                    m_name,
                    tbl,
                    host_tbl,
                    self.model,
                    self.config,
                    WS_REL_ROOT_FROM_INDEX,
                    ".md",
                    route_manifest=self.route_manifest,
                    from_doc_path=self.link_resolver.current_doc_path,
                    remote_context=m_ctx,
                )
                if ext_url:
                    link = f"[`[{m_name}]`]({ext_url}) *(External)*{origin_suffix}"
                else:
                    link = f"`[{m_name}]` — *(External Measure)*{origin_suffix}" if m_ctx["is_renamed"] else "— *(External Measure)*"
            deps = ", ".join(f"`[{d}]`" for d in m.get("direct_measure_dependencies", [])) or "— (Base Measure)"
            lines.append(f"| {link} | `{tbl}` | {depth} | {deps} |")

        ext_count = len([m for m in sorted_measures if not self.config.is_measure_published(m)])
        if ext_count > 0:
            lines.append("")
            lines.append(
                f"> ℹ️ **External Measures**: {ext_count} measures declared via `EXTERNALMEASURE(...)` "
                "are cataloged in the model index, but their individual documentation pages are not generated."
            )

        return "\n".join(lines)

    # 8. Consuming Reports (immediately before Details)
    def _section_consuming_reports(self) -> Optional[DocSection]:
        blocks: List[str] = []
        count = 0
        entries = list(self.bound_reports_info) if self.bound_reports_info else []
        show_pages_catalog = bool(self.report_model and self.config.include_reports and not entries)

        if entries:
            count = len(entries)
            lines = [
                f"## Consuming Reports ({count})",
                "",
                "Reports bound to and consuming this semantic model:",
                "",
                "| Report Name | Format | Binding | Pages |",
                "| :--- | :---: | :---: | :---: |",
            ]
            for rep in entries:
                r_name = rep.get("name", "Report")
                r_fmt = rep.get("format", "PBIR")
                r_pages = rep.get("pages_count", 0)
                r_url = rep.get("md_url")
                is_direct = rep.get("is_direct", True)
                via = rep.get("via_model")
                binding_str = "Direct" if is_direct else (f"*via {via}*" if via else "*Indirect*")
                name_cell = f"[**{r_name}**]({r_url})" if r_url else f"**{r_name}**"
                lines.append(f"| {name_cell} | `{r_fmt}` | {binding_str} | {r_pages} |")
            blocks.append("\n".join(lines))

        if show_pages_catalog:
            rep_pages_md = self._build_report_pages_catalog()
            if rep_pages_md:
                blocks.append(rep_pages_md)
                if not count:
                    count = 1

        if not blocks:
            return None

        return DocSection(
            section_id="tab-reports",
            title="Consuming Reports",
            nav_label=f"Consuming Reports ({count})",
            content="\n\n".join(blocks),
        )

    def _build_report_pages_catalog(self) -> str:
        """Catalog of report pages with links to dedicated page documentation."""
        if not self.report_model:
            return ""

        pages = getattr(self.report_model, "pages", [])
        if not pages and isinstance(self.report_model, dict):
            pages = self.report_model.get("pages", [])

        if not pages:
            return ""

        rep_name = getattr(self.report_model, "report_name", "") or (
            self.report_model.get("report_name", "Report") if isinstance(self.report_model, dict) else "Report"
        )
        rep_format = getattr(self.report_model, "format", "") or (
            self.report_model.get("format", "PBIR") if isinstance(self.report_model, dict) else "PBIR"
        )

        lines = [
            f"## Report Presentation & Visuals: `{rep_name}`",
            "",
            f"The presentation layer `{rep_name}.Report` ({rep_format}) is organized into **{len(pages)}** pages. "
            "Each page features a dedicated documentation document detailing canvas coordinates, evaluated metrics, slicing dimensions, and filter context:",
            "",
            "| Page | Role | Canvas Size | Status | Dynamic Visuals | Key Evaluated Metrics |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]

        known_measures = {
            (meas.get("table"), meas.get("name"))
            for meas in self.model.get("measures", [])
        }

        for p in pages:
            p_name = getattr(p, "display_name", "") if hasattr(p, "display_name") else p.get("display_name", "")
            p_type = getattr(p, "page_type", "NORMAL") if hasattr(p, "page_type") else p.get("page_type", "NORMAL")
            w = getattr(p, "width", 1920) if hasattr(p, "width") else p.get("width", 1920)
            h = getattr(p, "height", 1080) if hasattr(p, "height") else p.get("height", 1080)
            is_hidden = getattr(p, "is_hidden", False) if hasattr(p, "is_hidden") else p.get("is_hidden", False)
            visuals = getattr(p, "visuals", []) if hasattr(p, "visuals") else p.get("visuals", [])

            dynamic_v = [v for v in visuals if (getattr(v, "is_dynamic", False) if hasattr(v, "is_dynamic") else True)]

            p_url = self.link_resolver.resolve_report_page_url(rep_name, p_name)
            p_link = f"[{p_name}]({p_url})" if p_url else f"**{p_name}**"
            status_str = "Hidden" if is_hidden else "Visible"

            metric_links = []
            seen_keys = set()
            for v in dynamic_v:
                calc = getattr(v, "calculation_context", None) if hasattr(v, "calculation_context") else v.get("calculation_context", {})
                v_metrics = (
                    getattr(calc, "evaluated_metrics", [])
                    if hasattr(calc, "evaluated_metrics")
                    else (calc.get("evaluated_metrics", []) if isinstance(calc, dict) else [])
                )
                for m in v_metrics:
                    m_key = getattr(m, "model_key", "") if hasattr(m, "model_key") else m.get("model_key", "")
                    tbl = getattr(m, "table", "") if hasattr(m, "table") else m.get("table", "")
                    fld = getattr(m, "field", "") if hasattr(m, "field") else m.get("field", "")
                    m_type = getattr(m, "field_type", "") if hasattr(m, "field_type") else (m.get("field_type", "") if isinstance(m, dict) else "")
                    if m_key and m_key not in seen_keys:
                        seen_keys.add(m_key)
                        if tbl and fld and tbl != "Unknown":
                            is_meas = (m_type == "MEASURE") or ((tbl, fld) in known_measures)
                            if is_meas:
                                m_url = self.link_resolver.resolve_measure_url(tbl, fld, model_scoped=True)
                                clean_meas_display = f"[{fld}]" if not fld.startswith("[") else fld
                                metric_links.append(f"[{clean_meas_display}]({m_url})" if m_url else f"`{clean_meas_display}`")
                            else:
                                m_url = self.link_resolver.resolve_table_url(tbl, model_scoped=True)
                                metric_links.append(f"[{m_key}]({m_url})" if m_url else f"`{m_key}`")
                        else:
                            is_meas = (m_type == "MEASURE") or ((tbl, fld) in known_measures)
                            if is_meas:
                                clean_meas_display = f"[{fld}]" if not fld.startswith("[") else fld
                                metric_links.append(f"`{clean_meas_display}`")
                            else:
                                metric_links.append(f"`{m_key}`")
                        if len(metric_links) >= 3:
                            break
                if len(metric_links) >= 3:
                    break

            metrics_display = ", ".join(metric_links) if metric_links else "—"
            lines.append(f"| {p_link} | `{p_type}` | `{w}x{h}` | {status_str} | {len(dynamic_v)} | {metrics_display} |")

        return "\n".join(lines)

    # 9. Details
    def _section_details(self) -> DocSection:
        source_format = self.model.get("source_format") or "TMDL"
        compat_level = self.model.get("compatibility_level") or 1600
        culture = self.model.get("culture") or "en-US"
        ds_version = self.model.get("default_power_bi_data_source_version")
        discourage_implicit = self.model.get("discourage_implicit_measures")
        sq_culture = self.model.get("source_query_culture")
        perspectives = self.model.get("perspectives") or []
        cultures = self.model.get("cultures") or []
        calc_count = len([t for t in self.valid_tables if t.get("source_type") == "CalculatedTable"])
        inherited_count = len([t for t in self.valid_tables if t.get("is_inherited") or not self.config.is_table_published(t)])
        excluded_count = self.model.get("excluded_tables_count", 0)

        lines = [
            "## Details",
            "",
            "| Property | Value |",
            "| :--- | :--- |",
            f"| **Source Format** | `{source_format}` |",
            f"| **Compatibility Level** | `{compat_level}` |",
            f"| **Culture** | `{culture}` |",
        ]
        if discourage_implicit is not None:
            disc_label = "Yes" if discourage_implicit else "No"
            lines.append(f"| **Discourage Implicit Measures** | `{disc_label}` |")
        if sq_culture:
            lines.append(f"| **Source Query Culture** | `{sq_culture}` |")
        if ds_version:
            lines.append(f"| **Data Source Version** | `{ds_version}` |")
        lines.extend([
            f"| **Calculated Tables** | `{calc_count}` |",
            f"| **Inherited Tables** | `{inherited_count}` |",
            f"| **Excluded Tables** | `{excluded_count}` |",
        ])
        if perspectives:
            persp_items = []
            for p in perspectives:
                p_name = p.get("name", "")
                t_cnt = p.get("tables_count", 0)
                m_cnt = p.get("measures_count", 0)
                c_cnt = p.get("columns_count", 0)
                h_cnt = p.get("hierarchies_count", 0)
                counts_parts = [f"{t_cnt} tables", f"{m_cnt} measures", f"{c_cnt} columns"]
                if h_cnt > 0:
                    counts_parts.append(f"{h_cnt} hierarchies")
                counts_str = ", ".join(counts_parts)
                persp_items.append(f"`{p_name}` ({counts_str})")
            lines.append(f"| **Perspectives** | {', '.join(persp_items)} |")
        if cultures:
            cult_items = []
            for c in cultures:
                c_name = c.get("name", "")
                tr_cnt = c.get("translations_count", 0)
                cult_items.append(f"`{c_name}` ({tr_cnt} translations)")
            lines.append(f"| **Cultures** | {', '.join(cult_items)} |")

        if calc_count > 0:
            lines.append("")
            lines.append(
                f"> ℹ️ **Calculated Tables**: {calc_count} tables (`source_type = CalculatedTable`) "
                "are computed dynamically in-memory using DAX table expressions (`partition = calculated`)."
            )

        if inherited_count > 0:
            lines.append("")
            lines.append(
                f"> ℹ️ **Inherited Tables**: {inherited_count} inherited tables (`partition = entity`) "
                "are cataloged in the model index, but their individual documentation pages are not generated."
            )

        if excluded_count > 0:
            lines.append("")
            lines.append(
                f"> ℹ️ **Excluded Tables**: {excluded_count} internal system tables "
                "(e.g., `LocalDateTable_*`, `DateTableTemplate_*`) have been excluded from the documentation scope as per configuration."
            )

        return DocSection(
            section_id="tab-details",
            title="Details",
            nav_label="Details",
            content="\n".join(lines),
        )
