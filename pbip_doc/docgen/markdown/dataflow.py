"""
Dataflow & Power Query Overview Markdown Document Builder.

Owns: DataflowDocBuilder (expressions/README.md inventory of ingested tables, staging queries, parameters, and upstream flows).
Inputs: Canonical semantic model dict, DocGenConfig, optional RouteManifest.
Outputs: Modular Markdown dataflow overview document with YAML frontmatter and ETL source catalog.
Depends on: docgen.config, docgen.link_resolver, docgen.section_engine, docgen.layout_engine, docgen.utils, model_schema.
"""

from typing import Dict, Any, List, Optional
from ..config import DocGenConfig
from ..link_resolver import LinkResolver
from ..utils import (
    WS_REL_ROOT_FROM_TABLE,
    format_yaml_frontmatter,
    sanitize_filename,
    clean_project_name,
    normalize_data_source_entry,
    get_model_upstream_summaries,
    is_inherited_dataflow_table,
    resolve_remote_table_url,
    collect_etl_data_sources,
    collect_upstream_model_flows,
)
from ..section_engine import DocSection
from ..layout_engine import render_document_markdown
from ...model_schema import resolve_expression_type_and_inline


class DataflowDocBuilder:
    """
    Builds the Dataflow & Power Query Overview document (expressions/README.md).
    Provides central inventory of ingested tables, staging queries, parameters, and functions.
    Follows unified Section-Driven modular architecture.
    """

    def __init__(
        self,
        model_data: Dict[str, Any],
        config: Optional[DocGenConfig] = None,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.model = model_data
        self.config = config or DocGenConfig()
        self.project_name = clean_project_name(
            project_name or self.config.project_name or model_data.get("project_name") or model_data.get("model_name") or "PBIP"
        )
        self.route_manifest = route_manifest
        self.link_resolver = LinkResolver.for_builder(
            self.config,
            self.route_manifest,
            rel_doc_path=f"{self.config.clean_expressions_subdir}/README.md",
            is_html=False,
            model_data=self.model,
            target_model_name=(self.model.get("model_name") if isinstance(self.model, dict) else None) or self.project_name,
        )
        self.tables = [t for t in self.model.get("tables", []) if not self.config.is_table_excluded(t.get("name"))]
        self.exprs = self.model.get("expressions") or self.model.get("shared_queries") or []

        self.inherited_dataflow_tables = [
            t for t in self.tables
            if is_inherited_dataflow_table(t)
        ]
        self.local_dataflow_tables = [
            t for t in self.tables
            if (
                t.get("source_type", "PowerQuery") == "PowerQuery"
                or bool(t.get("power_query_lineage") and t.get("power_query_lineage", {}).get("full_m_expression"))
            )
            and t.get("source_type") not in ("CalculatedTable", "CalculationGroup", "InheritedEntity")
            and not t.get("is_inherited")
            and (t.get("role") or "").upper() not in ("CALCULATION_GROUP", "CALC_GROUP")
        ]
        self.dataflow_tables = list(self.local_dataflow_tables) + [
            t for t in self.inherited_dataflow_tables if t not in self.local_dataflow_tables
        ]

        self.params = [
            e for e in self.exprs
            if resolve_expression_type_and_inline(e)["expression_type"] == "PARAMETER"
        ]
        self.functions = [
            e for e in self.exprs
            if resolve_expression_type_and_inline(e)["expression_type"] == "CUSTOM_FUNCTION"
        ]
        self.staging = [
            e for e in self.exprs
            if e not in self.params and e not in self.functions
        ]

    def build_markdown(self) -> str:
        """Assembles dataflow overview markdown using declarative layout."""
        fm_str = self._build_frontmatter() if self.config.include_yaml_frontmatter else None
        header_block = self._build_header_block()

        registry = {
            "description": self._section_overview,
            "data_source_summary": self._section_data_source_summary,
            "sources": self._section_data_source_summary,
            "loaded_tables": self._section_loaded_tables,
            "staging_queries": self._section_staging_queries,
            "parameters_and_functions": self._section_parameters_and_functions,
            "parameters": self._section_parameters_and_functions,
            "topology": self._section_lineage,
            "lineage": self._section_lineage,
        }
        return render_document_markdown(
            doc_type="dataflow_overview",
            frontmatter_str=fm_str,
            header_block=header_block,
            registry=registry,
            config=self.config,
        )

    def _format_target_ref_md(self, tgt: str) -> str:
        """Formats a feeding pipeline target (table or expression) safely with Zero-404 guarantee."""
        target_tbl = next((t for t in self.tables if t.get("name") == tgt), None)
        if target_tbl is not None:
            if self.config.is_table_published(target_tbl):
                t_url = self.link_resolver.resolve_table_url(tgt, model_scoped=True) or self.link_resolver.resolve_expression_url(tgt, model_scoped=True)
                return f"[`{tgt}`]({t_url})" if t_url else f"`{tgt}`"
            ext_url = resolve_remote_table_url(
                target_tbl,
                tgt,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_TABLE,
                ".md",
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
            return f"[`{tgt}`]({ext_url})" if ext_url else f"`{tgt}`"
        e_url = self.link_resolver.resolve_expression_url(tgt, model_scoped=True)
        return f"[`{tgt}`]({e_url})" if e_url else f"`{tgt}`"

    def _section_data_source_summary(self) -> Optional[DocSection]:
        sources_map = collect_etl_data_sources(
            self.model, self.tables, self.exprs, self.config, route_manifest=self.route_manifest
        )

        if not sources_map:
            return None

        lines = [
            "## Data Source Summary",
            "",
            "Consolidated physical data sources feeding the Power Query ETL pipelines:",
            "",
            "| Source Type | Connection / Details | Server | Database | Schema | Table / Object | Feeding Pipelines |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for key, info in sorted(sources_map.items(), key=lambda x: (str(x[0][0]), str(x[0][1]), str(x[0][2]))):
            s = info["source"]
            is_rem = bool(s.get("is_remote_model"))
            stype = "`Semantic Model`" if is_rem else f"`{s.get('source_type', 'GENERIC')}`"
            conn = f"`{s.get('connection_string', '—')}`" if s.get("connection_string") and s.get("connection_string") != "—" else "—"
            srv = f"`{s.get('server', '—')}`" if s.get("server") and s.get("server") != "—" else "—"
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
                db = f"`{s.get('database', '—')}`" if s.get("database") and s.get("database") != "—" else "—"
            sch = f"`{s.get('schema', '—')}`" if s.get("schema") and s.get("schema") != "—" else "—"
            itm = f"`{s.get('item', '—')}`" if s.get("item") and s.get("item") != "—" else "—"
            targets = ", ".join(self._format_target_ref_md(tgt) for tgt in info["targets"] if tgt) or "—"
            lines.append(f"| {stype} | {conn} | {srv} | {db} | {sch} | {itm} | {targets} |")

        return DocSection(
            section_id="tab-sources",
            title="Data Source Summary",
            nav_label="Data Sources",
            content="\n".join(lines),
        )

    def _build_frontmatter(self) -> str:
        data = {
            "title": f"Dataflow Overview - {self.project_name}",
            "pbip_project": self.project_name,
            "doc_type": "dataflow_overview",
            "loaded_tables_count": len(self.dataflow_tables),
            "staging_queries_count": len(self.staging),
            "parameters_count": len(self.params),
            "functions_count": len(self.functions),
            "tags": ["dataflow", "power_query", "overview", sanitize_filename(self.project_name)],
        }
        return format_yaml_frontmatter(data)

    def _build_header_block(self) -> str:
        model_url = self.link_resolver.resolve_model_overview_url()
        model_link = f"[{self.project_name}]({model_url})" if model_url else f"`{self.project_name}`"
        lines = [
            f"# Dataflow & Power Query Overview: `{self.project_name}`",
            "",
            f"**Semantic Model**: {model_link} | **Ingested Tables**: `{len(self.dataflow_tables)}` | **Staging Queries**: `{len(self.staging)}` | **Parameters**: `{len(self.params)}` | **Functions**: `{len(self.functions)}`",
        ]
        return "\n".join(lines)

    def _section_overview(self) -> Optional[DocSection]:
        lines = [
            "## Architecture Overview",
            "",
            f"This chapter documents the end-to-end Power Query Dataflow pipelines for **`{self.project_name}`**. "
            "It captures physical source connectivity, intermediate data preparation and cleansing, query parameters, "
            "reusable functions, and table ingestion definitions.",
        ]
        return DocSection(
            section_id="tab-overview",
            title="Architecture Overview",
            nav_label="Overview",
            content="\n".join(lines),
        )

    def _section_loaded_tables(self) -> Optional[DocSection]:
        if not self.dataflow_tables:
            return None
        up_models = get_model_upstream_summaries(self.model, self.config, route_manifest=self.route_manifest)
        up_names = {m.get("name", "") for m in up_models}
        lines = [
            f"## Loaded ({len(self.dataflow_tables)})",
            "",
            "Power Query pipelines feeding tables directly into the in-memory semantic model:",
            "",
            "| Ingested Table | Star Schema Role | Steps | Direct Upstream Queries | Physical Data Sources | Destination Table |",
            "| :--- | :--- | :---: | :--- | :--- | :--- |",
        ]
        for t in sorted(self.dataflow_tables, key=lambda x: x.get("name", "")):
            t_name = t.get("name", "Table")
            raw_role = t.get("role", "DIM")
            role = getattr(raw_role, "value", raw_role)
            is_inh = is_inherited_dataflow_table(t)
            lineage = t.get("power_query_lineage") or {}
            steps_cnt = len(lineage.get("steps", []))

            if is_inh:
                src_expr = t.get("inherited_expression_source")
                deps = [src_expr] if src_expr else list(t.get("upstream_queries_chain") or [])
            else:
                deps = lineage.get("direct_dependencies", [])

            dep_links = []
            for d in deps:
                if not d:
                    continue
                d_url = self.link_resolver.resolve_expression_url(d, model_scoped=True)
                dep_links.append(f"[`{d}`]({d_url})" if d_url else f"`{d}`")
            deps_str = ", ".join(dep_links) or "— *(Direct Source)*"

            sources = t.get("root_data_sources", [])
            src_labels: List[str] = []
            for raw_s in sources:
                s_norm = normalize_data_source_entry(
                    raw_s, self.model, self.config, up_names=up_names, route_manifest=self.route_manifest
                )
                lbl = "Semantic Model" if s_norm.get("is_remote_model") else (s_norm.get("source_type") or "Source")
                if lbl not in src_labels:
                    src_labels.append(lbl)
            src_str = ", ".join(f"`{st}`" for st in src_labels) or "—"

            if is_inh:
                ingested_link = f"**{t_name}** *(Inherited Entity (DirectQuery))*"
                if self.config.is_table_published(t):
                    t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
                    dest_link = f"[{t_name}]({t_url}) *(Inherited Entity (DirectQuery))*" if t_url else f"`{t_name}` *(Inherited Entity (DirectQuery))*"
                else:
                    ext_url = resolve_remote_table_url(
                        t,
                        t_name,
                        self.model,
                        self.config,
                        WS_REL_ROOT_FROM_TABLE,
                        ".md",
                        route_manifest=self.route_manifest,
                        from_doc_path=self.link_resolver.current_doc_path,
                    )
                    dest_link = f"[{t_name}]({ext_url}) *(Inherited Entity (DirectQuery))*" if ext_url else f"`{t_name}` *(Inherited Entity (DirectQuery))*"
            else:
                e_url = self.link_resolver.resolve_expression_url(t_name, model_scoped=True)
                t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
                ingested_link = f"[**{t_name}**]({e_url})" if e_url else f"**{t_name}**"
                dest_link = f"[{t_name}]({t_url})" if t_url else f"`{t_name}`"

            lines.append(f"| {ingested_link} | `{role}` | {steps_cnt} | {deps_str} | {src_str} | {dest_link} |")

        return DocSection(
            section_id="tab-loaded",
            title=f"Loaded ({len(self.dataflow_tables)})",
            nav_label=f"Loaded ({len(self.dataflow_tables)})",
            content="\n".join(lines),
        )

    def _section_staging_queries(self) -> Optional[DocSection]:
        if not self.staging:
            return None
        lines = [
            f"## Staging & Intermediate Queries ({len(self.staging)})",
            "",
            "Intermediate transformations, base staging queries, and static inline reference tables:",
            "",
            "| Query Name | Category | Steps | Direct Dependencies | Downstream Dependents |",
            "| :--- | :--- | :---: | :--- | :--- |",
        ]
        for s in sorted(self.staging, key=lambda x: x.get("query_name", "")):
            q_name = s.get("query_name", "Query")
            is_inline = resolve_expression_type_and_inline(s)["is_inline_table"]
            kind = "Inline Table" if is_inline else "Staging Query"
            steps_cnt = len(s.get("steps", []))
            deps = s.get("direct_dependencies", [])
            dep_links = []
            for d in deps:
                d_url = self.link_resolver.resolve_expression_url(d, model_scoped=True)
                dep_links.append(f"[`{d}`]({d_url})" if d_url else f"`{d}`")
            deps_str = ", ".join(dep_links) or "—"

            down_links = []
            for dt in s.get("downstream_tables", []):
                if self.config.is_table_excluded(dt):
                    continue
                down_links.append(self._format_target_ref_md(dt))
            for dq in s.get("downstream_queries", []):
                dq_url = self.link_resolver.resolve_expression_url(dq, model_scoped=True)
                down_links.append(f"[`{dq}`]({dq_url})" if dq_url else f"`{dq}`")
            downs_str = ", ".join(down_links) or "—"

            q_url = self.link_resolver.resolve_expression_url(q_name, model_scoped=True)
            q_link = f"[**{q_name}**]({q_url})" if q_url else f"**{q_name}**"
            lines.append(f"| {q_link} | `{kind}` | {steps_cnt} | {deps_str} | {downs_str} |")

        return DocSection(
            section_id="tab-staging",
            title=f"Staging Queries ({len(self.staging)})",
            nav_label=f"Staging Queries ({len(self.staging)})",
            content="\n".join(lines),
        )

    def _section_parameters_and_functions(self) -> Optional[DocSection]:
        items = self.params + self.functions
        if not items:
            return None
        lines = [
            f"## Parameters & Custom Functions ({len(items)})",
            "",
            "Configurable environment parameters and reusable M functions:",
            "",
            "| Item Name | Category | Current Value / Signature | Required | Consuming Items |",
            "| :--- | :--- | :--- | :---: | :--- |",
        ]
        for it in sorted(items, key=lambda x: x.get("query_name", "")):
            name = it.get("query_name", "Item")
            is_param = it in self.params
            cat = "Parameter" if is_param else "Custom Function"
            val = it.get("parameter_value", "—") if is_param else (it.get("m_function_return_type") or "λ function")
            req = ("Yes" if it.get("parameter_required") else "No") if is_param else "—"

            downs = it.get("downstream_tables", []) + it.get("downstream_queries", [])
            down_str = f"{len(downs)} items" if downs else "—"

            it_url = self.link_resolver.resolve_expression_url(name, model_scoped=True)
            it_link = f"[**{name}**]({it_url})" if it_url else f"**{name}**"
            lines.append(f"| {it_link} | `{cat}` | `{val}` | {req} | {down_str} |")

        return DocSection(
            section_id="tab-params",
            title=f"Parameters & Functions ({len(items)})",
            nav_label=f"Parameters & Functions ({len(items)})",
            content="\n".join(lines),
        )

    def _section_lineage(self) -> Optional[DocSection]:
        remote_flows = collect_upstream_model_flows(
            self.model,
            self.exprs,
            self.inherited_dataflow_tables,
            self.config,
            route_manifest=self.route_manifest,
        )

        if not remote_flows:
            return None

        lines = [
            "## Dataflow Pipeline Topology",
            "",
            "Upstream semantic model lineage across DirectQuery / composite connections:",
            "",
        ]
        for flow in remote_flows:
            m_name = flow["model_name"]
            q_name = flow["expression"]
            t_list = flow["tables"]

            m_url = self.link_resolver.resolve_model_overview_url(m_name) if m_name != "Remote Semantic Model" else None
            m_node = f"**[Semantic Model: {m_name}]({m_url})**" if m_url else f"`[Semantic Model: {m_name}]`"
            q_url = self.link_resolver.resolve_expression_url(q_name, model_scoped=True) if q_name != "DirectQuery" else None
            q_node = f"[{q_name}]({q_url})" if q_url else f"`[{q_name}]`"
            if t_list:
                t_nodes = ", ".join(self._format_target_ref_md(tn) for tn in t_list)
            else:
                t_nodes = "`[—]`"
            lines.append(f"- {m_node} ➔ {q_node} ➔ {t_nodes}")

        return DocSection(
            section_id="tab-topology",
            title="Dataflow Pipeline Topology",
            nav_label="Topology",
            content="\n".join(lines),
        )
