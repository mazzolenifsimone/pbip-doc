"""
Power Query Expression Markdown Document Builder.

Owns: ExpressionDocBuilder (per-expression Markdown documentation for loaded tables, staging queries, parameters, functions, and inline tables).
Inputs: Expression dict, canonical semantic model dict, DocGenConfig, optional RouteManifest.
Outputs: Modular Markdown document with YAML frontmatter, Power Query M steps, and lineage links.
Depends on: docgen.config, docgen.link_resolver, docgen.section_engine, docgen.layout_engine, docgen.utils, model_schema, m_formatter.
"""

from typing import Dict, Any, List, Optional
from ..config import DocGenConfig
from ..link_resolver import LinkResolver
from ..utils import (
    WS_REL_ROOT_FROM_TABLE,
    format_yaml_frontmatter,
    sanitize_filename,
    clean_project_name,
    normalize_unused_step,
    is_table_ref_published,
    resolve_remote_table_url,
    count_external_measures_for_model,
    extract_normalized_expression_sources,
)
from ..section_engine import DocSection
from ..layout_engine import render_document_markdown
from ...model_schema import resolve_expression_type_and_inline
from ...m_formatter import format_m


class ExpressionDocBuilder:
    """
    Builds modular markdown documentation for a single Power Query expression / shared staging query.
    """

    def __init__(
        self,
        expr_data: Dict[str, Any],
        full_model: Dict[str, Any],
        config: Optional[DocGenConfig] = None,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.expr = expr_data
        self.model = full_model
        self.config = config or DocGenConfig()
        self.project_name = clean_project_name(
            project_name or self.config.project_name or full_model.get("project_name") or full_model.get("model_name")
        )
        self.name = expr_data.get("query_name", "UnnamedExpression")
        self.route_manifest = route_manifest
        self.link_resolver = LinkResolver.for_entity_builder(
            self.config,
            self.route_manifest,
            "expression",
            self.name,
            f"{self.config.clean_expressions_subdir}/{sanitize_filename(self.name)}.md",
            is_html=False,
            model_data=self.model,
            project_name=self.project_name,
        )
        self.is_staging = expr_data.get("is_staging", True)
        self.target_table = expr_data.get("target_table")
        self.full_m = expr_data.get("full_m_expression", "")
        self.steps = expr_data.get("steps", [])
        self.direct_deps = expr_data.get("direct_dependencies", [])
        self.upstream_queries = expr_data.get("all_upstream_queries", [])
        self.downstream_queries = expr_data.get("downstream_queries", [])
        self.downstream_tables = [
            t for t in expr_data.get("downstream_tables", [])
            if not self.config.is_table_excluded(t)
        ]
        self.root_sources = expr_data.get("root_sources", [])
        self.description = expr_data.get("description")
        self.query_group = expr_data.get("query_group")
        self.lineage_tag = expr_data.get("lineage_tag")

        # Read pre-calculated expression category & inline table metadata
        resolved_meta = resolve_expression_type_and_inline(expr_data)
        self.expression_type = resolved_meta["expression_type"]
        self.is_inline_table = resolved_meta["is_inline_table"]
        self.inline_cols = resolved_meta["inline_table_columns"]
        self.inline_types = resolved_meta["inline_table_column_types"]
        self.inline_rows = resolved_meta["inline_table_rows"]
        self.inline_md = resolved_meta["inline_table_markdown"]

    def build_markdown(self) -> str:
        """Assembles all enabled modular chapters into a complete Markdown document according to document layout."""
        fm_str: Optional[str] = None
        if self.config.include_yaml_frontmatter:
            fm_str = self._build_frontmatter()

        header_block = self._build_header_block()

        registry = {
            "description": self._section_description,
            "function_parameters": self._section_function_parameters,
            "inline_definition": self._section_inline_table,
            "lineage_steps": self._section_steps,
            "power_query_m": self._section_m_code,
            "calculated_columns": self._section_calculated_columns,
            "unused_steps": self._section_unused_steps,
            "upstream_dependencies": self._section_upstream,
            "upstream": self._section_upstream,
            "downstream_dependents": self._section_downstream,
            "downstream": self._section_downstream,
            "details": self._section_technical_specs,
            "technical_specs": self._section_technical_specs,
            "rag": self._section_rag_hints,
            "rag_context": self._section_rag_hints,
        }
        return render_document_markdown(
            doc_type="expression",
            frontmatter_str=fm_str,
            header_block=header_block,
            registry=registry,
            config=self.config,

        )

    def _build_frontmatter(self) -> str:
        """Constructs YAML frontmatter for RAG vector indexing."""
        tags = ["power_query", "expression", "etl", self.expression_type.lower(), sanitize_filename(self.name)]
        if self.project_name:
            tags.append(sanitize_filename(self.project_name))
        if self.is_inline_table:
            tags.extend(["inline_table", "table_literal", "static_lookup"])
        elif self.expression_type == "PARAMETER":
            tags.extend(["parameter", "configuration"])
        elif self.expression_type == "CUSTOM_FUNCTION":
            tags.extend(["custom_function", "m_function"])
        else:
            tags.extend(["staging_query", "data_transformation"])

        root_sources_count = sum(
            1
            for s in self.root_sources
            if s.get("connection_string") or s.get("source_type")
        )

        frontmatter_data = {
            "title": f"Expression: {self.name}",
            "pbip_project": self.project_name,
            "entity_name": self.name,
            "doc_type": "power_query_expression",
            "expression_type": self.expression_type,
            "is_inline_table": self.is_inline_table,
            "is_staging": self.is_staging,
            "parameter_value": self.expr.get("parameter_value"),
            "parameter_type": self.expr.get("parameter_type"),
            "parameter_required": self.expr.get("parameter_required", False),
            "steps_count": len(self.steps),
            "direct_dependencies_count": len(self.direct_deps),
            "upstream_queries_count": len(self.upstream_queries),
            "downstream_queries_count": len(self.downstream_queries),
            "downstream_tables_count": len(self.downstream_tables),
            "root_sources_count": root_sources_count,
            "query_group": self.query_group,
            "tags": tags,
        }
        return format_yaml_frontmatter(frontmatter_data)

    def _build_header_block(self) -> str:
        model_url = self.link_resolver.resolve_model_overview_url()
        model_link = f"[{self.project_name}]({model_url})" if model_url else f"`{self.project_name}`"
        if self.expression_type == "PARAMETER":
            p_val = self.expr.get("parameter_value") or "—"
            p_type = self.expr.get("parameter_type") or "Any"
            p_req = "Yes" if self.expr.get("parameter_required") else "No"
            downstream_cnt = len(self.downstream_tables) + len(self.downstream_queries)
            lines = [
                f"# Expression: `{self.name}`",
                "",
                f"**Model**: {model_link} | **Role**: `Query Parameter M` | **Current Value**: `{p_val}` | **Type**: `{p_type}` | **Required**: `{p_req}` | **Impacted Items**: `{downstream_cnt}`",
            ]
        elif self.expression_type == "LOADED_TABLE":
            target = self.target_table or self.name
            tbl_url = self.link_resolver.resolve_table_url(target, model_scoped=True)
            tbl_link = f"[{target}]({tbl_url})" if tbl_url else f"`{target}`"
            lines = [
                f"# Expression: `{self.name}`",
                "",
                f"**Model**: {model_link} | **Pipeline Role**: `Loaded Model Table` | **Target Table**: {tbl_link} | **Dependencies**: `{len(self.direct_deps)}`",
            ]
        else:
            role_label = 'Custom Function' if self.expression_type == "CUSTOM_FUNCTION" else ('Inline Table' if self.is_inline_table else ('Staging' if self.is_staging else 'Model Table'))
            lines = [
                f"# Expression: `{self.name}`",
                "",
                f"**Model**: {model_link} | **Pipeline Role**: `{role_label}` | **Dependencies**: `{len(self.direct_deps)}` | **Downstream Tables**: `{len(self.downstream_tables)}`",
            ]
        return "\n".join(lines)

    def _section_description(self) -> Optional[DocSection]:
        lines = ["## Description", ""]
        if self.description:
            lines.append(f"> {self.description}")
        else:
            lines.append("*No description provided.*")
        lines.append("")

        if self.expression_type == "INLINE_TABLE":
            col_count = len(self.inline_cols)
            row_count = len(self.inline_rows)
            lines.append(
                f"The expression **`{self.name}`** defines an in-memory, static **Inline Table (`#table`)** "
                f"containing **{col_count} columns** and **{row_count} rows**. "
                "It serves as a hardcoded reference dataset, lookup table, or static mapping matrix within the semantic model."
            )
        elif self.expression_type == "PARAMETER":
            lines.append(
                f"The expression **`{self.name}`** is an ETL **Parameter**. "
                "It parameterizes connection endpoints, environment settings, or query filters, "
                "enabling dynamic deployment across environments (Dev, Test, Prod)."
            )
        elif self.expression_type == "CUSTOM_FUNCTION":
            lines.append(
                f"The expression **`{self.name}`** is a reusable **Power Query Custom Function**. "
                "It encapsulates transformation logic invoked across multiple queries or row-level operations."
            )
        elif self.expression_type == "LOADED_TABLE":
            target = self.target_table or self.name
            t_url = self.link_resolver.resolve_table_url(target, model_scoped=True)
            tbl_link = f"[{target}]({t_url})" if t_url else f"`{target}`"
            lines.append(
                f"The expression **`{self.name}`** defines the primary Power Query data ingestion pipeline "
                f"for the semantic model table {tbl_link}. "
                "It extracts, cleanses, transforms, and loads data from physical sources into the in-memory semantic model."
            )
        else:
            lines.append(
                f"The expression **`{self.name}`** is a Power Query **Staging / Intermediate ETL Query**. "
                "It extracts, cleanses, and reshapes data from physical sources or upstream queries before loading into destination tables."
            )

        if self.query_group:
            lines.append(f"- **Query Folder / Group**: `{self.query_group}`")

        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            content="\n".join(lines),
        )

    def _section_function_parameters(self) -> Optional[DocSection]:
        params = self.expr.get("m_function_parameters", [])
        ret_type = self.expr.get("m_function_return_type")
        if self.expression_type != "CUSTOM_FUNCTION" and not params:
            return None
        lines = ["## Function Signature & Parameters", ""]
        if ret_type:
            lines.append(f"- **Return Type**: `{ret_type}`")
            lines.append("")
        if params:
            lines.append("| Parameter | Type | Optional | Description |")
            lines.append("| :--- | :--- | :--- | :--- |")
            for p in params:
                p_name = p.name if hasattr(p, "name") else p.get("name", "")
                p_type = (p.data_type if hasattr(p, "data_type") else p.get("data_type")) or "any"
                p_opt = "Yes" if (p.is_optional if hasattr(p, "is_optional") else p.get("is_optional")) else "No"
                p_desc = (p.description if hasattr(p, "description") else p.get("description")) or "—"
                lines.append(f"| `{p_name}` | `{p_type}` | {p_opt} | {p_desc} |")
        return DocSection(
            section_id="tab-params",
            title="Function Signature & Parameters",
            nav_label="Parameters",
            content="\n".join(lines),
        )

    def _section_unused_steps(self) -> Optional[DocSection]:
        unused = self.expr.get("unused_steps") or []
        if not unused:
            return None
        lines = [
            f"## Unused / Dead Steps ({len(unused)} steps)",
            "",
            "> **Note**: These steps are defined in the `let` block but are not referenced in the `in` expression or DAG slice.",
            "",
            "| Step | Operation |",
            "| :--- | :--- |",
        ]
        for st in unused:
            s_name, op, _ = normalize_unused_step(st)
            lines.append(f"| `{s_name}` | {op} |")
        return DocSection(
            section_id="tab-unused",
            title=f"Unused / Dead Steps ({len(unused)})",
            nav_label=f"Unused Steps ({len(unused)})",
            content="\n".join(lines),
        )

    def _section_inline_table(self) -> Optional[DocSection]:
        if not (self.is_inline_table and self.inline_md):
            return None
        lines = [
            "## Inline Table Definition (`#table`)",
            "",
            f"This expression contains a static in-memory table defined via `#table` with **{len(self.inline_cols)} columns** and **{len(self.inline_rows)} rows**:",
            "",
        ]
        if self.inline_types:
            type_items = [f"`{col}`: *{t}*" for col, t in self.inline_types.items()]
            lines.append(f"- **Column Types**: {', '.join(type_items)}")
            lines.append("")
        lines.append(self.inline_md)
        return DocSection(
            section_id="tab-inline",
            title="Inline Table Definition (`#table`)",
            nav_label="Inline Table",
            content="\n".join(lines),
        )

    def _section_m_code(self) -> Optional[DocSection]:
        if not self.full_m:
            return None
        formatted_m = format_m(self.full_m) if self.full_m else ""
        lines = [
            "## Full Power Query M Expression",
            "",
            "```powerquery",
            formatted_m,
            "```",
        ]
        return DocSection(
            section_id="tab-m",
            title="Full Power Query M Expression",
            nav_label="Power Query (M) Script",
            content="\n".join(lines),
        )

    def _section_steps(self) -> Optional[DocSection]:
        if not self.steps:
            return None
        lines = [
            f"## Transformation Steps ({len(self.steps)} steps)",
            "",
            "Step-by-step transformations executed within the `let ... in` block:",
            "",
            "| # & Step Name | Operation | Transformed Column / Scope | Expression Preview / Details | Referenced Queries |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for idx, st in enumerate(self.steps, 1):
            s_name = st.get("step_name", f"Step_{idx}") if isinstance(st, dict) else getattr(st, "step_name", f"Step_{idx}")
            op = st.get("operation", "Transform") if isinstance(st, dict) else getattr(st, "operation", "Transform")
            col_scope = st.get("transformed_column") if isinstance(st, dict) else getattr(st, "transformed_column", None)
            raw_code = st.get("raw_m_code") if isinstance(st, dict) else getattr(st, "raw_m_code", None)
            details = st.get("details") if isinstance(st, dict) else getattr(st, "details", None)
            s_expr = details or raw_code or (st.get("raw_expression", "") if isinstance(st, dict) else getattr(st, "raw_expression", ""))
            if len(s_expr) > 120:
                s_expr = s_expr[:117] + "..."
            s_expr_clean = s_expr.replace("\n", " ").replace("|", "\\|")

            refs_raw = st.get("referenced_queries", []) if isinstance(st, dict) else getattr(st, "referenced_queries", [])
            ref_links = []
            for r in refs_raw:
                r_url = self.link_resolver.resolve_expression_url(r, model_scoped=True)
                if r_url:
                    ref_links.append(f"[{r}]({r_url})")
                else:
                    ref_links.append(f"`{r}`")
            refs_display = ", ".join(ref_links) if ref_links else "—"
            col_display = f"`{col_scope}`" if col_scope else "—"

            lines.append(f"| `#{idx} {s_name}` | {op} | {col_display} | `{s_expr_clean}` | {refs_display} |")

        return DocSection(
            section_id="tab-steps",
            title=f"Transformation Steps ({len(self.steps)} steps)",
            nav_label=f"Transformation Steps ({len(self.steps)})",
            content="\n".join(lines),
        )

    def _get_calculated_columns(self) -> List[Dict[str, Any]]:
        """Extracts Power Query calculated and transformed columns for this expression."""
        cols: List[Dict[str, Any]] = []
        target = self.expr.get("target_table") or self.name
        tables = self.model.get("tables", [])
        matched_table = next((t for t in tables if t.get("name") == target), None)
        if matched_table:
            for c in matched_table.get("columns", []):
                origin = c.get("origin")
                is_pq = origin == "power_query" or bool(c.get("m_expression")) or bool(c.get("m_operation"))
                if is_pq:
                    cols.append(c)
        if not cols:
            for s in self.steps:
                s_op = s.get("operation") if isinstance(s, dict) else getattr(s, "operation", "")
                t_col = s.get("transformed_column") if isinstance(s, dict) else getattr(s, "transformed_column", None)
                if t_col and (s_op in ("Calculated Column", "Add Column", "Custom Column", "Added Custom", "Added Column") or "Column" in str(s_op)):
                    cols.append({
                        "name": t_col,
                        "data_type": "Any",
                        "m_operation": s_op,
                        "m_step_name": s.get("step_name") if isinstance(s, dict) else getattr(s, "step_name", ""),
                        "m_expression": s.get("raw_m_code") or s.get("details") if isinstance(s, dict) else getattr(s, "raw_m_code", ""),
                    })
        return cols

    def _section_calculated_columns(self) -> Optional[DocSection]:
        pq_cols = self._get_calculated_columns()
        if not pq_cols:
            return None
        lines = [
            f"## Calculated & Transformed Columns ({len(pq_cols)})\n",
            "Columns derived or computed in Power Query (M) before loading into the model:\n",
            "| Column | Operation | Step Name | Source / Details |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for pqc in pq_cols:
            c_name = f"`{pqc.get('name')}`"
            c_op = pqc.get("m_operation") or "Transformation"
            c_step = f"`{pqc.get('m_step_name')}`" if pqc.get("m_step_name") else "—"
            c_details = []
            if pqc.get("m_source_table"):
                c_details.append(f"Source: `{pqc.get('m_source_table')}`")
            if pqc.get("source_column") and pqc.get("source_column") != pqc.get("name"):
                c_details.append(f"Original: `{pqc.get('source_column')}`")
            if pqc.get("m_expression"):
                c_details.append(f"Formula: `{pqc.get('m_expression')}`")
            details_str = " | ".join(c_details) if c_details else "—"
            lines.append(f"| {c_name} | {c_op} | {c_step} | {details_str} |")
        return DocSection(
            section_id="tab-calc-cols",
            title=f"Calculated Columns ({len(pq_cols)})",
            nav_label=f"Calculated Columns ({len(pq_cols)})",
            content="\n".join(lines),
        )

    def _format_table_ref_md(self, tbl: str) -> str:
        """Formats a model table link safely (published local table -> remote workspace table -> plain code)."""
        target_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == tbl), None)
        tbl_pub = is_table_ref_published(
            target_tbl,
            tbl,
            self.config,
            route_manifest=self.route_manifest,
            model_name=self.link_resolver.target_model_name,
        )
        if tbl_pub:
            tbl_url = self.link_resolver.resolve_table_url(tbl, model_scoped=True)
            return f"[{tbl}]({tbl_url})" if tbl_url else f"`{tbl}`"
        ext_url = (
            resolve_remote_table_url(
                target_tbl,
                tbl,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_TABLE,
                ".md",
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
            if target_tbl
            else None
        )
        if ext_url:
            return f"[{tbl}]({ext_url})"
        return f"`{tbl}`"

    def _section_upstream(self) -> Optional[DocSection]:
        lines = [
            "## Upstream Dependencies",
            "",
            "This section maps upstream physical data sources and referenced queries feeding this expression.",
        ]

        norm_sources, remote_sources = extract_normalized_expression_sources(
            self.root_sources, self.model, self.config, route_manifest=self.route_manifest
        )

        if remote_sources:
            for rs in remote_sources:
                target_model = rs.get("target_model_name") or rs.get("database") or "Remote Semantic Model"
                stype_raw = (rs.get("source_type") or "").upper()
                source_kind = (
                    "Power BI / Fabric Semantic Model"
                    if stype_raw == "POWERBI_SEMANTIC_MODEL"
                    else "Analysis Services Semantic Model"
                )
                model_url = (
                    self.link_resolver.resolve_model_overview_url(target_model)
                    if target_model != "Remote Semantic Model"
                    else None
                )
                model_disp = (
                    f"[**{target_model}**]({model_url})"
                    if model_url
                    else f"`{target_model}` *(External / Remote)*"
                )
                fed_links = [self._format_table_ref_md(t) for t in self.downstream_tables]
                fed_display = ", ".join(fed_links) if fed_links else "—"
                ext_m_cnt = count_external_measures_for_model(self.model, target_model, self.config)

                lines.append("")
                lines.append(f"> **Upstream Semantic Model**: {model_disp}")
                lines.append(f"> - **Source Type**: `{source_kind}`")
                lines.append(f"> - **Inherited Tables Fed ({len(self.downstream_tables)})**: {fed_display}")
                if ext_m_cnt > 0:
                    lines.append(f"> - **External Measures Linked**: `{ext_m_cnt}`")

        if norm_sources:
            lines.append("")
            lines.append("### Physical Data Sources of Origin:")
            lines.append("")
            lines.append("| Source Type | Connection / Details | Server | Database | Schema | Table / Object |")
            lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
            for s in norm_sources:
                is_rem = bool(s.get("is_remote_model"))
                stype = "`Semantic Model`" if is_rem else f"`{s.get('source_type', 'GENERIC')}`"
                raw_conn = str(s.get("connection_string", "—")).replace("\\\\", "/")
                conn = f"`{raw_conn}`" if s.get("connection_string") else "—"
                server = f"`{s.get('server')}`" if s.get("server") and s.get("server") != "—" else "—"
                if is_rem:
                    target_model = s.get("target_model_name") or s.get("database") or ""
                    m_url = (
                        self.link_resolver.resolve_model_overview_url(target_model)
                        if target_model and target_model != "—"
                        else None
                    )
                    if m_url:
                        db = f"[**{target_model}**]({m_url})"
                    elif target_model and target_model != "—":
                        db = f"`{target_model}` *(External / Remote)*"
                    else:
                        db = "—"
                else:
                    db = f"`{s.get('database')}`" if s.get("database") and s.get("database") != "—" else "—"
                sch = f"`{s.get('schema')}`" if s.get("schema") and s.get("schema") != "—" else "—"
                itm = f"`{s.get('item') or s.get('endpoint_or_path')}`" if (s.get("item") or s.get("endpoint_or_path")) and (s.get("item") or s.get("endpoint_or_path")) != "—" else "—"
                lines.append(f"| {stype} | {conn} | {server} | {db} | {sch} | {itm} |")

        if self.direct_deps:
            lines.append("")
            lines.append("### Directly Referenced Queries:")
            for dep in self.direct_deps:
                q_url = self.link_resolver.resolve_expression_url(dep, model_scoped=True)
                link = f"[{dep}]({q_url})" if q_url else f"`{dep}`"
                lines.append(f"- {link}")
        elif not norm_sources:
            lines.append("")
            lines.append("- *No upstream Power Query dependencies detected.*")

        upstream_cnt = len(self.direct_deps) + len(remote_sources)
        return DocSection(
            section_id="tab-upstream",
            title="Upstream Dependencies",
            nav_label=f"Upstream ({upstream_cnt})",
            content="\n".join(lines),
        )

    def _section_downstream(self) -> Optional[DocSection]:
        lines = [
            "## Downstream Dependencies",
            "",
        ]
        if self.downstream_queries:
            lines.append("### Downstream Queries Consuming this Expression:")
            for dq in self.downstream_queries:
                q_url = self.link_resolver.resolve_expression_url(dq, model_scoped=True)
                link = f"[{dq}]({q_url})" if q_url else f"`{dq}`"
                lines.append(f"- {link}")
            lines.append("")

        if self.downstream_tables:
            lines.append("### Final Model Tables Loaded from this Pipeline:")
            for tbl in self.downstream_tables:
                target_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == tbl), None)
                tbl_pub = is_table_ref_published(
                    target_tbl,
                    tbl,
                    self.config,
                    route_manifest=self.route_manifest,
                    model_name=self.link_resolver.target_model_name,
                )
                if tbl_pub:
                    tbl_url = self.link_resolver.resolve_table_url(tbl, model_scoped=True)
                    link = f"[{tbl}]({tbl_url})" if tbl_url else f"`{tbl}`"
                else:
                    ext_url = (
                        resolve_remote_table_url(
                            target_tbl,
                            tbl,
                            self.model,
                            self.config,
                            WS_REL_ROOT_FROM_TABLE,
                            ".md",
                            route_manifest=self.route_manifest,
                            from_doc_path=self.link_resolver.current_doc_path,
                        )
                        if target_tbl
                        else None
                    )
                    if ext_url:
                        link = f"[{tbl}]({ext_url}) *(Inherited Entity)*"
                    else:
                        link = f"`{tbl}` *(Inherited Entity)*" if (target_tbl and target_tbl.get("is_inherited")) else f"`{tbl}`"
                lines.append(f"- {link}")
        else:
            lines.append("> ℹ️ **Unloaded / Utility Query**: This expression is not loaded directly into a model table. It serves as an intermediate staging query or configuration parameter.")

        total_down = len(self.downstream_queries) + len(self.downstream_tables)
        return DocSection(
            section_id="tab-downstream",
            title="Downstream Dependencies",
            nav_label=f"Downstream ({total_down})",
            content="\n".join(lines),
        )

    def _section_technical_specs(self) -> Optional[DocSection]:
        if self.expression_type == "PARAMETER":
            role_label = "Query Parameter M"
            target_tbl = "— (Parameter)"
        elif self.expression_type == "CUSTOM_FUNCTION":
            role_label = "Custom Function M"
            target_tbl = "— (Function)"
        elif self.expression_type == "INLINE_TABLE":
            role_label = "Inline Table"
            target_tbl = self.target_table or "— (Inline Table)"
        elif self.expression_type == "LOADED_TABLE":
            role_label = "Loaded Model Table"
            target_tbl = self.target_table or self.name
        else:
            role_label = "Staging" if self.is_staging else "Model Table"
            target_tbl = self.target_table or "None (Staging Query)"

        lines = [
            "## Technical Specifications",
            "",
            "| Property | Value |",
            "| :--- | :--- |",
            f"| **Query Name** | `{self.name}` |",
            f"| **Expression Type** | `{self.expression_type}` |",
            f"| **Pipeline Role** | `{role_label}` |",
            f"| **Target Table** | `{target_tbl}` |",
            f"| **Query Group** | `{self.query_group or '—'}` |",
            f"| **Steps Count** | `{len(self.steps)}` |",
        ]
        if self.expression_type == "PARAMETER":
            p_val = self.expr.get("parameter_value") or "—"
            p_type = self.expr.get("parameter_type") or "Any"
            p_req = "Yes" if self.expr.get("parameter_required") else "No"
            lines.extend([
                f"| **Parameter Value** | `{p_val}` |",
                f"| **Parameter Type** | `{p_type}` |",
                f"| **Parameter Required** | `{p_req}` |",
            ])
        return DocSection(
            section_id="tab-tech",
            title="Technical Specifications",
            nav_label="Technical Specifications",
            content="\n".join(lines),
        )

    def _section_rag_hints(self) -> Optional[DocSection]:
        lines = [
            "## Semantic Context for AI & RAG",
            "",
            "Synthesized context for semantic vector search and AI assistants:",
            "",
            f"- **Entity Type**: Power Query expression of type `{self.expression_type}`.",
            f"- **Primary Responsibility**: {self._synthesize_ai_summary()}",
        ]

        if self.downstream_tables:
            tables_str = ", ".join(f"`{t}`" for t in self.downstream_tables)
            lines.append(f"- **Impacted Data Model Tables**: {tables_str}.")

        lines.extend([
            "- **Resolvable ETL & Business Questions**:",
            "  - How is data ingested and transformed before reaching downstream tables?",
            f"  - What data sources or parameters does `{self.name}` rely on?",
            f"  - What happens if the schema or transformations in `{self.name}` are modified?",
        ])

        return DocSection(
            section_id="tab-rag",
            title="Semantic Context for AI & RAG",
            nav_label="AI & RAG Context",
            content="\n".join(lines),
        )

    def _synthesize_ai_summary(self) -> str:
        """Generates a concise 1-sentence summary of what this expression does."""
        if self.is_inline_table:
            return f"Provides an in-memory static lookup table with columns {', '.join(f'`{c}`' for c in self.inline_cols[:5])}."
        if self.expression_type == "PARAMETER":
            return f"Configures environment or connection parameter `{self.name}`."
        if self.expression_type == "CUSTOM_FUNCTION":
            return f"Encapsulates reusable Power Query M transformation function `{self.name}`."
        if self.expression_type == "LOADED_TABLE":
            return f"Primary data ingestion pipeline for model table `{self.target_table or self.name}`."
        if self.downstream_tables:
            return f"Staging transformation pipeline feeding model table(s) {', '.join(f'`{t}`' for t in self.downstream_tables)}."
        return "Intermediate data transformation pipeline in Power Query."
