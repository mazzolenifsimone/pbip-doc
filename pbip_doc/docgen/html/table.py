"""
HTML Table Documentation Builder (tables/<table_name>.html).

Owns: HtmlTableBuilder.
Inputs: Table metadata dict, canonical semantic model dict, DocGenConfig, LinkResolver.
Outputs: Section-driven HTML body with columns, partitions, relationships, lineage, and diagrams.
Depends on: docgen.html.common, docgen.html.layout, docgen.markdown.table, docgen.relationship_diagram, docgen.layout_engine, docgen.utils.
"""

from typing import Any, Callable, Dict, List, Optional

from ..config import DocGenConfig
from ..utils import (
    WS_REL_ROOT_FROM_TABLE,
    sanitize_filename,
    resolve_upstream_model_references,
    resolve_remote_table_context,
    resolve_remote_table_url,
    resolve_remote_measure_url,
    get_directlake_metadata,
    get_partitions_summary,
)
from .layout import (
    get_table_role_badge_class,
    get_table_role_short,
    resolve_html_theme_mode,
)
from .common import escape
from ..relationship_diagram import RelationshipSvgGenerator, normalize_role_key
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_html, render_section_card
from ..markdown.table import TableDocBuilder
from ...dax_formatter import format_dax
from ...m_formatter import format_m


class HtmlTableBuilder:
    """Builds individual Table documentation page (tables/<TableName>.html)."""

    def __init__(
        self,
        table_data: Dict[str, Any],
        full_model: Dict[str, Any],
        config: DocGenConfig,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.doc_builder = TableDocBuilder(
            table_data,
            full_model,
            config,
            project_name=project_name,
            route_manifest=route_manifest,
        )
        self.table = self.doc_builder.table
        self.model = self.doc_builder.model
        self.config = self.doc_builder.config
        self.project_name = self.doc_builder.project_name
        self.name = self.doc_builder.name
        self.role = self.doc_builder.role
        self.classification = self.doc_builder.classification
        self.columns = self.doc_builder.columns
        self.measures = self.doc_builder.measures
        self.snowflake_paths = self.doc_builder.snowflake_paths
        self.direct_rels = self.doc_builder.direct_rels
        self.known_udfs = self.doc_builder.known_udfs
        self.route_manifest = self.doc_builder.route_manifest
        self.link_resolver = LinkResolver.for_entity_builder(
            self.config,
            self.route_manifest,
            "table",
            self.name,
            f"{self.config.clean_tables_subdir}/{sanitize_filename(self.name)}{self.config.html_ext_suffix}",
            is_html=True,
            model_data=self.model,
            project_name=self.project_name,
        )

    def build_content(self) -> str:
        """Assemble complete HTML content for a Table following section-driven modular layout."""
        rel_root = ".."
        role_class = get_table_role_badge_class(self.role)
        role_label = get_table_role_short(self.role)

        # Pre-compute column classifications
        calc_cols: List[Dict[str, Any]] = []
        pq_cols: List[Dict[str, Any]] = []
        col_rows: List[str] = []
        for col in self.columns:
            c_name = col.get("name", "col")
            c_type = col.get("data_type", "String")
            c_fmt = col.get("format_string") or "—"
            c_desc = col.get("description") or "—"
            origin = col.get("origin")

            is_calc = col.get("is_calculated") or bool(col.get("expression")) or origin == "dax"
            is_pq = origin == "power_query" or bool(col.get("m_expression"))

            if is_calc:
                calc_cols.append(col)
                origin_badge = '<label for="page-tab-tab-calc-cols" class="badge badge-calc" title="Click to view DAX formula in Calculated Columns tab">DAX Calc</label>'
            elif is_pq:
                pq_cols.append(col)
                op_lbl = col.get("m_operation") or "Power Query"
                etl_target = self.link_resolver.resolve_expression_url(self.name, model_scoped=True)
                if etl_target:
                    origin_badge = f'<a href="{etl_target}" class="badge badge-pq" title="Open dedicated ETL documentation for {escape(self.name)} ({escape(op_lbl)})">ETL Doc ➔</a>'
                else:
                    origin_badge = '<span class="badge badge-pq">Power Query</span>'
            elif col.get("is_key"):
                origin_badge = '<span class="badge badge-key">Key</span> <span class="badge badge-imported">Source</span>'
            else:
                origin_badge = '<span class="badge badge-imported">Source</span>'

            c_sort_by = col.get("sort_by_column")
            c_sum_by = col.get("summarize_by")
            col_meta_parts = []
            if c_desc and c_desc != "—":
                col_meta_parts.append(escape(c_desc))
            if c_sort_by:
                col_meta_parts.append(f'<span class="badge badge-dim" title="Sort by column">Sort by: {escape(c_sort_by)}</span>')
            if c_sum_by:
                col_meta_parts.append(f'<span class="badge badge-dim" title="Default summarization">Summarize: {escape(c_sum_by)}</span>')
            col_desc_cell = " ".join(col_meta_parts) if col_meta_parts else "—"

            col_rows.append(f"""          <tr>
            <td><strong>`{escape(c_name)}`</strong></td>
            <td><span class="badge badge-type">{escape(c_type)}</span></td>
            <td>{origin_badge}</td>
            <td><code>{escape(c_fmt)}</code></td>
            <td>{col_desc_cell}</td>
          </tr>""")

        direct_rels = self.direct_rels

        source_count = len(self.columns) - len(calc_cols) - len(pq_cols)
        if pq_cols:
            col_kpi_sub = f"{len(calc_cols)} DAX, {len(pq_cols)} ETL, {source_count} Source"
        else:
            col_kpi_sub = f"{len(calc_cols)} Calculated, {len(self.columns) - len(calc_cols)} Imported"

        storage_mode = self.table.get("storage_mode", "Import")
        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>Table: {escape(self.name)}</span>
          <span class="badge {role_class}">{escape(role_label)}</span>
          <span class="badge badge-dim">{escape(storage_mode)}</span>
        </h1>
        <p class="page-subtitle">Table schema definition, column data dictionary, and relational dependencies.</p>
      </div>"""

        model_url = self.link_resolver.resolve_model_overview_url(self.project_name)
        model_kpi_html = f'<a href="{model_url}">{escape(self.project_name)}</a>' if model_url else escape(self.project_name)
        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Model</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{model_kpi_html}</div>
          <div class="kpi-sub">Parent Semantic Model</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Role</div>
          <div class="kpi-value" style="font-size: 1.5rem;"><span class="badge {role_class}">{escape(role_label)}</span></div>
          <div class="kpi-sub">Star Schema Role</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Columns</div>
          <div class="kpi-value">{len(self.columns)}</div>
          <div class="kpi-sub">{col_kpi_sub}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Host Measures</div>
          <div class="kpi-value">{len(self.measures)}</div>
          <div class="kpi-sub">Formulas Hosted</div>
        </div>
      </div>"""

        # Exact Table Section Sequence:
        # 1. Description
        # 2. Data Source Summary
        # 3. Data Dictionary
        # 4. Relations
        # 5. Calculated Columns
        # 6. Measures
        # 7. Power Query Lineage
        # 8. Power Query Calculated and Transformed Columns
        # 9. Details
        # 10. Semantic Context for AI & RAG
        registry: Dict[str, Callable[[], Any]] = {
            "description": self._section_description,
            "data_source_summary": self._section_data_source_summary,
            "upstream_pipeline": self._section_upstream_pipeline_dependencies,
            "data_dictionary": lambda: self._section_data_dictionary(col_rows),
            "relationship_diagram": lambda: self._section_relationship_diagram(direct_rels),
            "relationship_table": lambda: self._section_relationship_table(direct_rels),
            "relationships": lambda: self._section_relationship_table(direct_rels),
            "calculated_columns": lambda: self._section_calculated_columns(calc_cols),
            "calculation_items": self._section_calculation_items,
            "hierarchies": self._section_hierarchies,
            "measures": lambda: self._section_measures(rel_root),
            "power_query_lineage": self._section_power_query_lineage,
            "dax_formula": self._section_dax_formula,
            "referenced_columns": self._section_referenced_columns,
            "rag": self._section_rag_context,
            "pq_columns": lambda: self._section_power_query_columns(pq_cols),
            "details": lambda: self._section_details(role_class),
            "rag_context": self._section_rag_context,
            "badge_legend": self._section_badge_legend,
        }
        return render_document_html("table", header_html, kpis_html, registry, config=self.config)

    def _section_description(self) -> Optional[DocSection]:
        desc_html = (
            f'<p class="description-text">{escape(self.table["description"])}</p>'
            if self.table.get("description")
            else '<p class="description-text description-empty"><em>No description provided in the data model.</em></p>'
        )
        extra_notes = []
        if self.table.get("is_inherited"):
            t_ctx = resolve_remote_table_context(
                self.table, self.name, self.model, route_manifest=self.route_manifest
            )
            ent_label = t_ctx["remote_table_name"] or self.name
            inh_model = t_ctx["inherited_model_name"] or self.table.get("source_schema") or "Remote Semantic Model / DirectQuery"
            ext_url = resolve_remote_table_url(
                self.table,
                self.name,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_TABLE,
                self.config.html_ext_suffix,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
            ent_html = f'<a href="{ext_url}"><strong>{escape(ent_label)}</strong></a>' if ext_url else f'<code>{escape(ent_label)}</code>'
            origin_badge = (
                f' <span class="badge badge-dim">Origin: {escape(ent_label)}</span>'
                if t_ctx["is_renamed"]
                else ""
            )
            via_badge = (
                f' <span class="badge badge-dim">via {escape(t_ctx["via_model"])}</span>'
                if t_ctx.get("via_model")
                else ""
            )
            extra_notes.append(
                f'<p style="margin-top: 0.75rem; color: var(--text-muted);">'
                f'<strong>Inherited Entity</strong>: Sourced via DirectQuery/Composite connection from entity {ent_html} '
                f'(Model: <code>{escape(inh_model)}</code>){via_badge}.{origin_badge}</p>'
            )
        dl_meta = get_directlake_metadata(self.table)
        if dl_meta:
            q_ent = dl_meta["qualified_entity"]
            exp_src = dl_meta.get("expression_source")
            if exp_src:
                exp_url = self.link_resolver.resolve_expression_url(exp_src, model_scoped=True) if self.config.include_etl else None
                exp_html = f'<a href="{exp_url}"><code>{escape(exp_src)}</code></a>' if exp_url else f'<code>{escape(exp_src)}</code>'
                extra_notes.append(
                    f'<p style="margin-top: 0.75rem; color: var(--text-muted);">'
                    f'<strong>Fabric DirectLake Table</strong>: Directly bound to OneLake Delta table '
                    f'<code>{escape(q_ent)}</code> (Expression Source: {exp_html}).</p>'
                )
            else:
                extra_notes.append(
                    f'<p style="margin-top: 0.75rem; color: var(--text-muted);">'
                    f'<strong>Fabric DirectLake Table</strong>: Directly bound to OneLake Delta table '
                    f'<code>{escape(q_ent)}</code>.</p>'
                )
        if self.table.get("is_calculated"):
            extra_notes.append('<p style="margin-top: 0.75rem; color: var(--text-muted);"><strong>DAX Calculated Table</strong>: Computed in-memory via a DAX table expression.</p>')

        notes_html = f"\n          {chr(10).join(extra_notes)}" if extra_notes else ""
        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=f"{desc_html}{notes_html}",
        )

    def _section_dax_formula(self) -> Optional[DocSection]:
        is_calc_group = (
            self.table.get("source_type") == "CalculationGroup"
            or (self.table.get("role") or "").upper() in ("CALCULATION_GROUP", "CALC_GROUP")
        )
        if is_calc_group:
            calc_items = self.table.get("calculation_items") or []
            item_rows = []
            for ci in calc_items:
                ci_name = ci.get("name", "Item") if isinstance(ci, dict) else str(ci)
                item_rows.append(f'<li><strong><code>{escape(ci_name)}</code></strong></li>')
            items_html = f'<ul class="spec-list" style="margin-top: 0.5rem;">{chr(10).join(item_rows)}</ul>' if item_rows else '<p style="color: var(--text-muted);"><em>No calculation items defined.</em></p>'
            content = f"""          <p class="description-text">This entity is a Calculation Group defined within the semantic model, applying dynamic DAX calculation items to evaluate measures across the model rather than ingesting external data via Power Query.</p>
          <div style="margin-top: 1rem;">
            <div class="spec-group-title">Calculation Items ({len(calc_items)})</div>
            {items_html}
          </div>"""
            return DocSection(
                section_id="tab-cg",
                title="Calculation Group & Lineage",
                nav_label="Calculation Group",
                title_html="Calculation Group &amp; Lineage",
                content=content,
            )

        is_calc = (
            self.table.get("source_type") == "CalculatedTable"
            or bool(self.table.get("is_calculated"))
            or normalize_role_key(self.table.get("role")) == "CALCULATED_TABLE"
        )
        if not is_calc:
            return None

        calc_expr = self.table.get("expression")
        if calc_expr:
            formatted_calc_expr = format_dax(
                calc_expr,
                name=self.name,
                entity_type="calculated_table",
                known_udfs=self.known_udfs,
            )
        else:
            formatted_calc_expr = "-- DAX calculation formula defined at partition level"

        content = f"""          <p class="description-text">This table is dynamically computed in-memory within the semantic model using DAX, rather than loaded from an external Power Query data source.</p>
          <div class="code-container" style="margin-top: 1rem;">
            <div class="code-header">
              <span>DAX Formula</span>
            </div>
            <pre><code id="table-dax-code">{escape(formatted_calc_expr)}</code></pre>
          </div>"""
        return DocSection(
            section_id="tab-dax",
            title="DAX Table Expression",
            nav_label="DAX Formula",
            content=content,
        )

    def _format_ref_table_html(self, t_name: str, t_obj: Optional[Dict[str, Any]]) -> str:
        if not t_name:
            return '<em>Current Table</em>'
        if t_obj is not None and self.config.is_table_published(t_obj):
            t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
            if t_url:
                return f'<a href="{t_url}">{escape(t_name)}</a>'
            return f'<code>{escape(t_name)}</code>'
        ext_url = (
            (self.config.resolve_external_table_url(t_obj, ext=self.config.html_ext_suffix) if t_obj else None)
            or resolve_remote_table_url(
                t_obj,
                t_name,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_TABLE,
                self.config.html_ext_suffix,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
        )
        if ext_url:
            return f'<a href="{ext_url}">{escape(t_name)}</a> <span class="badge badge-dim">External</span>'
        return escape(t_name)

    def _section_referenced_columns(self) -> Optional[DocSection]:
        is_calc = (
            self.table.get("source_type") == "CalculatedTable"
            or bool(self.table.get("is_calculated"))
            or normalize_role_key(self.table.get("role")) == "CALCULATED_TABLE"
        )
        if not is_calc:
            return None

        refs = resolve_upstream_model_references(self.table, self.model)
        standalone_tables = refs["standalone_tables"]
        ref_cols = refs["columns"]
        ref_measures = refs["measures"]

        if not (standalone_tables or ref_cols or ref_measures):
            return None

        ref_rows = []
        for t_entry in standalone_tables:
            t_cell = self._format_ref_table_html(t_entry["name"], t_entry["table_obj"])
            ref_rows.append(f"""          <tr>
            <td><span class="badge badge-type">Table</span></td>
            <td>{t_cell}</td>
            <td>—</td>
          </tr>""")

        for c_entry in ref_cols:
            t_cell = self._format_ref_table_html(c_entry["table"], c_entry["table_obj"])
            c_name = c_entry["column"]
            ref_rows.append(f"""          <tr>
            <td><span class="badge badge-type">Column</span></td>
            <td>{t_cell}</td>
            <td><code>[{escape(c_name)}]</code></td>
          </tr>""")

        model_tables = self.model.get("tables", []) or []
        for m_entry in ref_measures:
            m_name = m_entry["name"]
            m_home_tbl = m_entry["home_table"]
            m_obj = m_entry["measure_obj"]
            home_tbl_obj = m_entry["home_table_obj"]

            if m_obj is not None and m_home_tbl and self.config.is_measure_published(m_obj):
                m_url = self.link_resolver.resolve_measure_url(m_home_tbl, m_name, model_scoped=True)
                m_cell = f'<a href="{m_url}">{escape(m_name)}</a>' if m_url else escape(m_name)
                scope_cell = self._format_ref_table_html(m_home_tbl, home_tbl_obj)
            else:
                ext_m_url = (
                    (self.config.resolve_external_measure_url(m_obj, model_tables, ext=self.config.html_ext_suffix) if m_obj else None)
                    or (
                        resolve_remote_measure_url(
                            m_obj,
                            m_name,
                            m_home_tbl,
                            home_tbl_obj,
                            self.model,
                            self.config,
                            WS_REL_ROOT_FROM_TABLE,
                            self.config.html_ext_suffix,
                            route_manifest=self.route_manifest,
                            from_doc_path=self.link_resolver.current_doc_path,
                        )
                        if m_obj
                        else None
                    )
                )
                if ext_m_url:
                    m_cell = f'<a href="{ext_m_url}">{escape(m_name)}</a> <span class="badge badge-dim">External</span>'
                else:
                    m_cell = escape(m_name)
                scope_cell = self._format_ref_table_html(m_home_tbl, home_tbl_obj) if m_home_tbl else "—"

            ref_rows.append(f"""          <tr>
            <td><span class="badge badge-type">Measure</span></td>
            <td>{m_cell}</td>
            <td>{scope_cell}</td>
          </tr>""")

        content = f"""          <p class="description-text">The DAX expression defining this calculated table references the following model entities:</p>
          <div class="table-responsive" style="margin-top: 1rem;">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Entity Type</th>
                  <th>Referenced Entity / Table</th>
                  <th>Column / Scope</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(ref_rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-ref-cols",
            title="Upstream Model References",
            nav_label="Model References",
            content=content,
        )

    def _section_data_source_summary(self) -> Optional[DocSection]:
        sources_summary = self.doc_builder.get_data_sources_summary()
        source_summary_rows = []
        for s in sources_summary:
            stype = s["source_type"]
            conn = s["connection"]
            srv = s["server"]
            db = s["database"]
            sch = s.get("schema", "—")
            itm = s.get("item", "—")
            u_chain = s.get("upstream_chain", [])
            if u_chain:
                pipe_parts = []
                for q in u_chain:
                    q_url = self.link_resolver.resolve_expression_url(q, model_scoped=True)
                    if q_url:
                        pipe_parts.append(f'<a href="{q_url}"><code>{escape(q)}</code></a>')
                    else:
                        pipe_parts.append(f'<code>{escape(q)}</code>')
                pipe_parts.append(f'<strong>{escape(self.name)}</strong>')
                pipe_html = " ➔ ".join(pipe_parts)
            else:
                pipe_html = f'<span class="badge badge-dim">{escape(s["pipeline"])}</span>'

            sch_html = f'<code>{escape(sch)}</code>' if sch != "—" else '<span style="color: var(--text-muted);">—</span>'
            itm_html = f'<code>{escape(itm)}</code>' if itm != "—" else '<span style="color: var(--text-muted);">—</span>'

            source_summary_rows.append(f"""          <tr>
            <td><span class="badge badge-type">{escape(stype)}</span></td>
            <td><code>{escape(conn)}</code></td>
            <td>{escape(srv)}</td>
            <td>{escape(db)}</td>
            <td>{sch_html}</td>
            <td>{itm_html}</td>
            <td>{pipe_html}</td>
          </tr>""")

        etl_link_html = ""
        is_etl_loaded = (
            self.table.get("source_type") not in ("CalculatedTable", "CalculationGroup", "DirectLake")
            and (self.table.get("role") or "").upper() not in ("CALCULATION_GROUP", "CALC_GROUP")
            and not self.table.get("is_inherited")
            and (
                self.table.get("power_query_expression")
                or self.table.get("power_query_lineage")
                or self.table.get("m_code")
                or self.table.get("source_type") == "PowerQuery"
            )
        )
        if is_etl_loaded and self.config.include_etl:
            etl_url = self.link_resolver.resolve_expression_url(self.name, model_scoped=True)
            if etl_url:
                etl_link_html = f"""          <div style="margin-top: 1rem; padding: 0.75rem 1rem; background: var(--bg-surface); border: 1px solid var(--border-color); border-radius: 6px; display: flex; align-items: center; justify-content: space-between; gap: 1rem;">
            <span style="font-size: 0.9rem;"><strong>Dedicated ETL Documentation</strong>: view the complete Power Query (M) lineage, transformation steps, and upstream dependencies for this loaded table.</span>
            <a href="{etl_url}" class="badge badge-dim" style="text-decoration: none; padding: 0.4rem 0.8rem; font-weight: 600; white-space: nowrap;">Open ETL Documentation ➔</a>
          </div>"""

        partitions_rows = get_partitions_summary(self.table)
        partitions_html = ""
        if partitions_rows:
            p_tr_list = []
            for pr in partitions_rows:
                ref_val = pr["reference"]
                p_name_esc = escape(pr["name"])
                p_mode_esc = escape(pr["mode"])
                p_type_esc = escape(pr["source_type"])
                ref_html = f'<code>{escape(ref_val)}</code>' if ref_val != "—" else '<span style="color: var(--text-muted);">—</span>'
                p_tr_list.append(f"""          <tr>
            <td><strong><code>{p_name_esc}</code></strong></td>
            <td><span class="badge badge-dim">{p_mode_esc}</span></td>
            <td><span class="badge badge-type">{p_type_esc}</span></td>
            <td>{ref_html}</td>
          </tr>""")
            p_rows_joined = "\n".join(p_tr_list)
            partitions_html = f"""          <div style="margin-top: 1.25rem;">
            <h4 class="content-card-title">Partitions ({len(partitions_rows)})</h4>
            <div class="table-responsive">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Partition Name</th>
                    <th>Storage Mode</th>
                    <th>Source Type</th>
                    <th>Entity / Reference</th>
                  </tr>
                </thead>
                <tbody>
{p_rows_joined}
                </tbody>
              </table>
            </div>
          </div>"""

        source_summary_rows_html = (
            "\n".join(source_summary_rows)
            if source_summary_rows
            else '<tr><td colspan="7"><em>No external data sources detected.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Source Type</th>
                  <th>Connection / Details</th>
                  <th>Server</th>
                  <th>Database</th>
                  <th>Schema</th>
                  <th>Table / Object</th>
                  <th>Data Pipeline / Staging</th>
                </tr>
              </thead>
              <tbody>
{source_summary_rows_html}
              </tbody>
            </table>
          </div>
{partitions_html}
{etl_link_html}"""
        return DocSection(
            section_id="tab-sources",
            title="Data Source Summary",
            nav_label="Data Source Summary",
            content=content,
        )

    def _section_upstream_pipeline_dependencies(self) -> Optional[DocSection]:
        deps = self.doc_builder.get_upstream_pipeline_dependencies()
        if not deps:
            return None

        rows = []
        for d in deps:
            q_url = self.link_resolver.resolve_expression_url(d["name"], model_scoped=True)
            if q_url:
                q_link = f'<a href="{q_url}"><strong>{escape(d["name"])}</strong></a>'
            else:
                q_link = f'<strong>{escape(d["name"])}</strong>'
            badge = f'<span class="badge badge-dim">{escape(d["role"])}</span>'
            val_html = f"<code>{escape(d['value_details'])}</code>" if not d['value_details'].startswith("`") else escape(d['value_details'])
            consumed_html = escape(d["consumed_in"])

            rows.append(f"""          <tr>
            <td>{q_link}</td>
            <td>{badge}</td>
            <td>{val_html}</td>
            <td>{consumed_html}</td>
          </tr>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            Power Query M expressions, shared staging queries, and parameters feeding this table's transformation pipeline.
          </p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Upstream Query / Parameter</th>
                  <th>Pipeline Role</th>
                  <th>Current Value / Details</th>
                  <th>Consumed in Step(s)</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-upstream-deps",
            title=f"Upstream Pipeline Dependencies ({len(deps)})",
            nav_label=f"Upstream Pipeline ({len(deps)})",
            title_html=f"Upstream Pipeline &amp; Expression Dependencies ({len(deps)})",
            content=content,
        )

    def _section_data_dictionary(self, col_rows: List[str]) -> Optional[DocSection]:
        col_rows_html = (
            "\n".join(col_rows)
            if col_rows
            else '<tr><td colspan="5"><em>No columns defined.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table" id="table-columns-table">
              <thead>
                <tr>
                  <th>Column Name</th>
                  <th>Data Type</th>
                  <th>Type / Origin</th>
                  <th>Format</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
{col_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-cols",
            title=f"Data Dictionary ({len(self.columns)})",
            nav_label=f"Data Dictionary ({len(self.columns)})",
            title_html=f"Data Dictionary ({len(self.columns)} Columns)",
            content=content,
        )

    def _section_relationship_diagram(self, direct_rels: List[Dict[str, Any]]) -> Optional[DocSection]:
        if not (self.config.include_relationship_diagrams and direct_rels):
            return None
        try:
            theme_mode = resolve_html_theme_mode(self.config.html_theme)
            svg_gen = RelationshipSvgGenerator(self.model, config=self.config)
            svg_code = svg_gen.generate_table_svg(self.name, theme_mode=theme_mode)
            if not svg_code:
                return None
            is_fact = (normalize_role_key(self.table.get("role")) == "FACT")
            diagram_title = "Star Cluster Relationship Diagram" if is_fact else "1-Hop Relationship Diagram"
            desc_text = (
                "Isolated dimensional star cluster centered on this Fact table, displaying conformed dimensions, outriggers, and bridges."
                if is_fact
                else "Direct 1-hop relationship perimeter connecting this table to adjacent semantic model entities."
            )
            content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            {desc_text}
          </p>
          <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
            {svg_code}
          </div>"""
            return DocSection(
                section_id="tab-rel-diagram",
                title=diagram_title,
                nav_label="Diagram",
                content=content,
            )
        except Exception:
            return None

    def _section_relationship_table(self, direct_rels: List[Dict[str, Any]]) -> Optional[DocSection]:
        model_tables = self.model.get("tables", []) or []
        rel_rows = []
        for r in direct_rels:
            is_from = (r.get("from_table") == self.name)
            target_tbl = r.get("to_table") if is_from else r.get("from_table")
            target_col = r.get("to_column") if is_from else r.get("from_column")
            local_col = r.get("from_column") if is_from else r.get("to_column")

            target_tbl_obj = next((t for t in model_tables if t.get("name") == target_tbl), None)
            tbl_pub = self.config.is_table_published(target_tbl_obj) if target_tbl_obj else True
            if tbl_pub:
                target_url = self.link_resolver.resolve_table_url(target_tbl, model_scoped=True)
                if target_url:
                    target_cell = f'<strong><a href="{target_url}">{escape(target_tbl)}</a></strong>'
                else:
                    target_cell = f'<code>{escape(target_tbl)}</code>'
            else:
                ext_url = (
                    (self.config.resolve_external_table_url(target_tbl_obj, ext=self.config.html_ext_suffix) if target_tbl_obj else None)
                    or resolve_remote_table_url(
                        target_tbl_obj,
                        target_tbl,
                        self.model,
                        self.config,
                        WS_REL_ROOT_FROM_TABLE,
                        self.config.html_ext_suffix,
                        route_manifest=self.route_manifest,
                        from_doc_path=self.link_resolver.current_doc_path,
                    )
                )
                if ext_url:
                    target_cell = f'<strong><a href="{ext_url}">{escape(target_tbl)}</a></strong> <span class="badge badge-dim">Remote Entity</span>'
                else:
                    target_cell = f'<code>{escape(target_tbl)}</code> <span class="badge badge-dim">Remote Entity</span>'

            card = r.get("cardinality", "1:N")
            cross = r.get("cross_filtering_behavior", "Single")
            status = "Active" if r.get("is_active", True) else "Inactive"
            status_class = "badge-status-active" if status == "Active" else "badge-status-inactive"

            rel_rows.append(f"""          <tr>
            <td>{target_cell}</td>
            <td><code>[{escape(local_col)}]</code> ➔ <code>[{escape(target_col)}]</code></td>
            <td><span class="badge badge-dim">{escape(card)}</span></td>
            <td>{escape(cross)}</td>
            <td><span class="badge {status_class}">{status}</span></td>
          </tr>""")

        snowflake_html = []
        if self.snowflake_paths:
            for p in self.snowflake_paths:
                path_nodes = p.get("path", [])
                hops = p.get("hops", 1)
                join_keys = p.get("join_keys", [])
                path_str = " ➔ ".join(f"`{escape(n)}`" for n in path_nodes)
                keys_str = ", ".join(f"<code>{escape(jk.get('from'))}</code> ➔ <code>{escape(jk.get('to'))}</code>" for jk in join_keys)
                snowflake_html.append(f"<li><strong>Path ({hops} hops)</strong>: {path_str}<br><span style='color: var(--text-muted); font-size: 0.8rem;'>Join Keys: {keys_str}</span></li>")

        rel_rows_html = (
            "\n".join(rel_rows)
            if rel_rows
            else '<tr><td colspan="5"><em>No direct active relationships for this table.</em></td></tr>'
        )
        outriggers_html = (
            '<div style="margin-top: 1.25rem;"><h4 class="content-card-title">Transitive Snowflake Outriggers</h4><ul class="spec-list">'
            + "\n".join(snowflake_html)
            + "</ul></div>"
            if snowflake_html
            else ""
        )

        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Target Table</th>
                  <th>Key Mapping</th>
                  <th>Cardinality</th>
                  <th>Cross Filter</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
{rel_rows_html}
              </tbody>
            </table>
          </div>
          {outriggers_html}"""
        return DocSection(
            section_id="tab-rels",
            title=f"Relationships ({len(direct_rels)})",
            nav_label=f"Relationships ({len(direct_rels)})",
            content=content,
        )

    def _section_relations(self, direct_rels: List[Dict[str, Any]]) -> Optional[DocSection]:
        sec_table = self._section_relationship_table(direct_rels)
        sec_diagram = self._section_relationship_diagram(direct_rels)

        content_parts = []
        if sec_table:
            content_parts.append(render_section_card(sec_table))
        if sec_diagram:
            content_parts.append(render_section_card(sec_diagram))

        if not content_parts:
            return None

        return DocSection(
            section_id="tab-rels",
            title=f"Relationships ({len(direct_rels)})",
            nav_label=f"Relationships ({len(direct_rels)})",
            content="\n".join(content_parts),
            wrap_card=False,
        )

    def _section_calculated_columns(self, calc_cols: List[Dict[str, Any]]) -> Optional[DocSection]:
        if not calc_cols:
            return None

        calc_col_cards = []
        for cc in calc_cols:
            c_name = cc.get("name", "col")
            slug = sanitize_filename(c_name)
            c_type = cc.get("data_type", "String")
            c_fmt = cc.get("format_string") or ""
            c_desc = cc.get("description") or ""
            c_expr = cc.get("expression") or ""
            formatted_dax = format_dax(
                c_expr,
                name=c_name,
                entity_type="calculated_column",
                table_name=self.name,
                known_udfs=self.known_udfs,
            ) if c_expr else "-- No DAX expression provided"

            fmt_badge_html = f'<span class="badge badge-dim">Format: {escape(c_fmt)}</span>' if c_fmt else ""
            calc_desc_html = f'<p class="calc-col-desc">{escape(c_desc)}</p>' if c_desc else ""
            calc_col_cards.append(f"""        <div id="calc-col-{slug}" class="calc-col-card">
          <div class="calc-col-header">
            <div class="calc-col-title-group">
              <span class="calc-col-name">`{escape(c_name)}`</span>
              <span class="badge badge-type">{escape(c_type)}</span>
              {fmt_badge_html}
            </div>
          </div>
          {calc_desc_html}
          <div class="code-container">
            <pre><code id="code-calc-col-{slug}">{escape(formatted_dax)}</code></pre>
          </div>
        </div>""")

        content = f"""          <div style="margin-bottom: 1rem; color: var(--text-muted); font-size: 0.85rem;">
            Calculated columns evaluated via DAX expressions inside this table container:
          </div>
{chr(10).join(calc_col_cards)}"""
        return DocSection(
            section_id="tab-calc-cols",
            title=f"Calculated Columns ({len(calc_cols)})",
            nav_label=f"Calculated Columns ({len(calc_cols)})",
            content=content,
        )

    def _section_calculation_items(self) -> Optional[DocSection]:
        calc_items = self.table.get("calculation_items") or []
        if not calc_items:
            return None

        precedence = self.table.get("calculation_group_precedence")
        prec_html = (
            f'<p style="margin-bottom: 0.75rem;"><strong>Precedence:</strong> <code>{escape(str(precedence))}</code></p>'
            if precedence is not None
            else ""
        )

        rows_html = []
        for item in calc_items:
            ci_name = item.get("name", "Item")
            ci_ord = item.get("ordinal")
            ci_ord_str = str(ci_ord) if ci_ord is not None else "—"
            ci_expr = item.get("expression") or "—"
            ci_fmt_def = item.get("format_string_definition")
            ci_fmt_cell = f"<code>{escape(ci_fmt_def)}</code>" if ci_fmt_def else "—"
            ci_desc = item.get("description")
            desc_sub = f'<br><small class="text-muted">{escape(ci_desc)}</small>' if ci_desc else ""
            rows_html.append(
                f"""          <tr>
            <td><strong>{escape(ci_name)}</strong>{desc_sub}</td>
            <td><code>{escape(ci_ord_str)}</code></td>
            <td><code>{escape(ci_expr)}</code></td>
            <td>{ci_fmt_cell}</td>
          </tr>"""
            )

        nl = "\n"
        content = f"""          {prec_html}<div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Ordinal</th>
                  <th>Expression</th>
                  <th>Dynamic Format String</th>
                </tr>
              </thead>
              <tbody>
{nl.join(rows_html)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-calc-items",
            title=f"Calculation Items ({len(calc_items)})",
            nav_label=f"Calculation Items ({len(calc_items)})",
            content=content,
        )

    def _section_hierarchies(self) -> Optional[DocSection]:
        hierarchies = self.table.get("hierarchies") or []
        if not hierarchies:
            return None

        blocks_html = []
        for h in hierarchies:
            h_name = h.get("name", "Hierarchy")
            h_hidden = ' <span class="badge badge-dim">Hidden</span>' if h.get("is_hidden") else ""
            h_folder = h.get("display_folder")
            h_folder_badge = f' <span class="badge badge-dim">Folder: {escape(h_folder)}</span>' if h_folder else ""
            h_desc = h.get("description")
            h_desc_html = f'<p style="margin: 0.25rem 0 0.75rem; color: var(--text-muted);">{escape(h_desc)}</p>' if h_desc else ""

            levels = h.get("levels") or []
            lvl_rows = []
            for lvl in levels:
                l_ord = lvl.get("ordinal")
                l_ord_str = str(l_ord) if l_ord is not None else "—"
                l_name = lvl.get("name", "Level")
                l_col = lvl.get("column") or "—"
                l_desc = lvl.get("description") or "—"
                lvl_rows.append(
                    f"""              <tr>
                <td><code>{escape(l_ord_str)}</code></td>
                <td><strong>{escape(l_name)}</strong></td>
                <td><code>{escape(l_col)}</code></td>
                <td>{escape(l_desc)}</td>
              </tr>"""
                )
            nl = "\n"
            tbody_html = (
                nl.join(lvl_rows)
                if lvl_rows
                else '              <tr><td colspan="4"><em>No levels defined.</em></td></tr>'
            )
            blocks_html.append(
                f"""          <div style="margin-bottom: 1.25rem;">
            <h4 style="margin-bottom: 0.35rem;">{escape(h_name)}{h_hidden}{h_folder_badge}</h4>
            {h_desc_html}<div class="table-responsive">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Ordinal</th>
                    <th>Level</th>
                    <th>Source Column</th>
                    <th>Description</th>
                  </tr>
                </thead>
                <tbody>
{tbody_html}
                </tbody>
              </table>
            </div>
          </div>"""
            )

        return DocSection(
            section_id="tab-hierarchies",
            title=f"Hierarchies ({len(hierarchies)})",
            nav_label=f"Hierarchies ({len(hierarchies)})",
            content="\n".join(blocks_html),
        )

    def _section_measures(self, rel_root: str) -> Optional[DocSection]:
        meas_rows = []
        for m in sorted(self.measures, key=lambda x: x.get("name", "")):
            m_name = m.get("name", "Measure")
            m_url = self.link_resolver.resolve_measure_url(self.name, m_name, model_scoped=True)
            m_cell = f'<strong><a href="{m_url}">[{escape(m_name)}]</a></strong>' if m_url else f'<strong>[{escape(m_name)}]</strong>'
            dax = m.get("dax_expression", "")
            dax_preview = dax[:120] + ("..." if len(dax) > 120 else "")

            meas_rows.append(f"""          <tr>
            <td>{m_cell}</td>
            <td><span class="badge badge-dim">Depth {m.get('calculation_depth', 0)}</span></td>
            <td><code>{escape(dax_preview)}</code></td>
            <td>{escape(m.get('description', '') or '—')}</td>
          </tr>""")

        meas_rows_html = (
            "\n".join(meas_rows)
            if meas_rows
            else '<tr><td colspan="4"><em>No measures hosted in this table.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Measure</th>
                  <th>Calculation Depth</th>
                  <th>DAX Preview</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
{meas_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-meas",
            title=f"Measures ({len(self.measures)})",
            nav_label=f"Measures ({len(self.measures)})",
            content=content,
        )

    def _section_power_query_lineage(self) -> Optional[DocSection]:
        if self.table.get("source_type") == "CalculatedTable":
            calc_expr = self.table.get("expression") or ""
            formatted_calc = format_dax(
                calc_expr,
                name=self.name,
                entity_type="calculated_table",
                known_udfs=self.known_udfs,
            ) if calc_expr else ""
            dax_block = f"""        <div class="code-container">
          <div class="code-header"><span>DAX Table Expression</span></div>
          <pre><code id="dax-table-code">{escape(formatted_calc)}</code></pre>
        </div>""" if formatted_calc else "<p style='color: var(--text-muted);'><em>DAX calculation formula defined at partition level.</em></p>"

            ref_rows = []
            for t in self.table.get("referenced_tables", []):
                t_url = self.link_resolver.resolve_table_url(t, model_scoped=True)
                if t_url:
                    ref_rows.append(f'<li>Table: <a href="{t_url}"><strong>{escape(t)}</strong></a></li>')
                else:
                    ref_rows.append(f'<li>Table: <strong>{escape(t)}</strong></li>')
            for rc in self.table.get("referenced_columns", []):
                ref_rows.append(f'<li>Column: <code>{escape(rc.get("table", ""))}[{escape(rc.get("column", ""))}]</code></li>')
            for rm in self.table.get("referenced_measures", []):
                ref_rows.append(f'<li>Measure: <code>[{escape(rm)}]</code></li>')

            indented_ref_rows = "\n".join(f"            {r}" for r in ref_rows)
            upstream_block = f"""        <div style="margin-top: 1rem;">
          <h4 style="margin: 0 0 0.5rem 0; font-size: 0.9rem;">Upstream Model References</h4>
          <ul class="spec-list">
{indented_ref_rows}
          </ul>
        </div>""" if ref_rows else ""

            content = f"""          <p style="color: var(--text-muted); font-size: 0.875rem; margin-bottom: 1rem;">This table is dynamically computed in-memory within the semantic model using DAX, rather than loaded from an external Power Query data source.</p>
{dax_block}
{upstream_block}"""
            return DocSection(
                section_id="tab-m",
                title="DAX Lineage",
                nav_label="Lineage",
                title_html="DAX Table Calculation &amp; Lineage",
                content=content,
            )

        if self.table.get("source_type") == "CalculationGroup" or (self.table.get("role") or "").upper() in ("CALCULATION_GROUP", "CALC_GROUP"):
            calc_items = self.table.get("calculation_items") or []
            item_rows = []
            for ci in calc_items:
                ci_name = ci.get("name", "Item") if isinstance(ci, dict) else str(ci)
                item_rows.append(f'<li><code>{escape(ci_name)}</code></li>')
            indented_item_rows = "\n".join(f"            {ir}" for ir in item_rows)
            items_block = f"""        <div style="margin-top: 1rem;">
          <h4 style="margin: 0 0 0.5rem 0; font-size: 0.9rem;">Calculation Items ({len(calc_items)})</h4>
          <ul class="spec-list">
{indented_item_rows}
          </ul>
        </div>""" if item_rows else ""

            content = f"""          <p style="color: var(--text-muted); font-size: 0.875rem; margin-bottom: 1rem;">This entity is a Calculation Group defined within the semantic model, applying dynamic DAX calculation items to evaluate measures rather than ingesting external data via Power Query.</p>
{items_block}"""
            return DocSection(
                section_id="tab-m",
                title="Calculation Group Lineage",
                nav_label="Lineage",
                title_html="Calculation Group &amp; Lineage",
                content=content,
            )

        lineage_node = self.table.get("power_query_lineage") or self.table.get("lineage_node") or {}
        raw_m = (
            lineage_node.get("full_m_expression")
            or self.table.get("power_query_expression")
            or self.table.get("m_code")
            or ""
        )
        m_code = format_m(raw_m) if raw_m else ""
        m_steps = lineage_node.get("steps", []) if lineage_node else []
        known_expr_names = {e.get("query_name") for e in self.model.get("expressions", []) + self.model.get("shared_queries", []) if e.get("query_name")}

        m_steps_rows = []
        for idx, st in enumerate(m_steps, start=1):
            s_name = st.get("step_name", f"Step_{idx}") if isinstance(st, dict) else getattr(st, "step_name", f"Step_{idx}")
            op = st.get("operation", "Transform") if isinstance(st, dict) else getattr(st, "operation", "Transform")
            col_scope = st.get("transformed_column") if isinstance(st, dict) else getattr(st, "transformed_column", None)
            raw_code = st.get("raw_m_code") if isinstance(st, dict) else getattr(st, "raw_m_code", None)
            details = st.get("details") if isinstance(st, dict) else getattr(st, "details", None)
            expr_preview = details or raw_code or "—"
            if len(expr_preview) > 120:
                expr_preview = expr_preview[:117] + "..."

            refs_raw = st.get("referenced_queries", []) if isinstance(st, dict) else getattr(st, "referenced_queries", [])
            ref_links = []
            for r in refs_raw:
                r_url = self.link_resolver.resolve_expression_url(r, model_scoped=True) if r in known_expr_names else None
                if r_url:
                    ref_links.append(f'<a href="{r_url}"><code>{escape(r)}</code></a>')
                else:
                    ref_links.append(f'<code>{escape(r)}</code>')
            refs_display = ", ".join(ref_links) if ref_links else '<span style="color: var(--text-muted);">—</span>'
            col_display = f"<code>{escape(col_scope)}</code>" if col_scope else '<span style="color: var(--text-muted);">—</span>'

            m_steps_rows.append(f"""          <tr>
            <td><code>#{idx} {escape(s_name)}</code></td>
            <td><span class="badge badge-dim">{escape(op)}</span></td>
            <td>{col_display}</td>
            <td><code>{escape(expr_preview)}</code></td>
            <td>{refs_display}</td>
          </tr>""")

        m_merges = lineage_node.get("merges", []) if lineage_node else []
        m_merges_rows = []
        for m in m_merges:
            if hasattr(m, "joined_query"):
                s_name = getattr(m, "step_name", "Merge")
                j_query = getattr(m, "joined_query", "")
                j_kind = getattr(m, "join_kind", "LeftOuter")
                l_keys = getattr(m, "left_keys", [])
                r_keys = getattr(m, "right_keys", [])
                exp_cols = getattr(m, "expanded_columns", [])
            elif isinstance(m, dict):
                s_name = m.get("step_name", "Merge")
                j_query = m.get("joined_query", "")
                j_kind = m.get("join_kind", "LeftOuter")
                l_keys = m.get("left_keys", [])
                r_keys = m.get("right_keys", [])
                exp_cols = m.get("expanded_columns", [])
            else:
                continue

            l_keys_str = ", ".join(l_keys) or "—"
            r_keys_str = ", ".join(r_keys) or "—"
            if j_kind == "CrossJoin":
                keys_str = "<code>Cartesian Product (Cross Join)</code>"
            else:
                keys_str = f"<code>[{escape(l_keys_str)}]</code> ⟷ <code>[{escape(r_keys_str)}]</code>"
            exp_str = ", ".join(f"<code>{escape(c)}</code>" for c in exp_cols) or "—"

            j_query_url = self.link_resolver.resolve_expression_url(j_query, model_scoped=True) if j_query in known_expr_names else None
            if j_query_url:
                j_query_html = f'<a href="{j_query_url}"><strong>{escape(j_query)}</strong></a>'
            else:
                j_query_html = f'<strong>{escape(j_query)}</strong>'

            m_merges_rows.append(f"""          <tr>
            <td><code>{escape(s_name)}</code></td>
            <td>{j_query_html}</td>
            <td><span class="badge badge-dim">{escape(j_kind)}</span></td>
            <td>{keys_str}</td>
            <td>{exp_str}</td>
          </tr>""")

        m_merges_html = f"""        <div style="margin-top: 1.5rem; margin-bottom: 1.25rem;">
          <h4 class="content-card-title">Power Query Table Merges / Joins ({len(m_merges)})</h4>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Step</th>
                  <th>Joined Query</th>
                  <th>Join Type</th>
                  <th>Join Keys</th>
                  <th>Expanded Columns</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(m_merges_rows)}
              </tbody>
            </table>
          </div>
        </div>""" if m_merges_rows else ""

        steps_table_html = f"""        <div class="table-responsive" style="margin-bottom: 1.25rem;">
          <table class="data-table">
            <thead>
              <tr>
                <th># &amp; Step Name</th>
                <th>Operation</th>
                <th>Transformed Column / Scope</th>
                <th>Expression Preview / Details</th>
                <th>Referenced Queries</th>
              </tr>
            </thead>
            <tbody>
{chr(10).join(m_steps_rows)}
            </tbody>
          </table>
        </div>""" if m_steps_rows else ""

        code_block_html = f"""        <div class="code-container">
          <div class="code-header">
            <span>Power Query (M) Script</span>
          </div>
          <pre><code id="m-script-code">{escape(m_code)}</code></pre>
        </div>""" if m_code else "<p style='color: var(--text-muted);'><em>No Power Query M transformation detected (DirectLake, DirectQuery, or Calculated table).</em></p>"

        has_m_pipeline = (
            self.table.get("source_type") not in ("CalculatedTable", "CalculationGroup")
            and (self.table.get("role") or "").upper() not in ("CALCULATION_GROUP", "CALC_GROUP")
            and bool(raw_m or m_steps)
        )

        dataflow_banner = ""
        if has_m_pipeline and self.config.include_etl:
            etl_banner_url = self.link_resolver.resolve_expression_url(self.name, model_scoped=True)
            if etl_banner_url:
                dataflow_banner = f"""        <div class="content-card" style="display: flex; align-items: center; justify-content: space-between; gap: 1rem; border-left: 4px solid var(--accent); margin-bottom: 1.25rem;">
          <div>
            <h4 style="margin: 0 0 0.25rem 0;">ETL Pipeline Documentation</h4>
            <p style="margin: 0; color: var(--text-muted); font-size: 0.875rem;">View the dedicated ETL data transformation page, complete lineage step breakdown, and parameters.</p>
          </div>
          <a href="{etl_banner_url}" class="badge badge-dim" style="padding: 0.5rem 0.85rem; text-decoration: none; white-space: nowrap;">Open ETL Doc ➔</a>
        </div>"""

        inner_body = f"""{steps_table_html}
{m_merges_html}
{code_block_html}"""
        if dataflow_banner:
            content = f"""{dataflow_banner}
        <div class="content-card">
          <h3 class="content-card-title">Power Query Lineage &amp; Transformation Steps</h3>
{inner_body}
        </div>"""
            return DocSection(
                section_id="tab-m",
                title="Power Query Lineage",
                nav_label="Power Query Lineage",
                content=content,
                wrap_card=False,
            )
        return DocSection(
            section_id="tab-m",
            title="Power Query Lineage",
            nav_label="Power Query Lineage",
            title_html="Power Query Lineage &amp; Transformation Steps",
            content=inner_body,
        )

    def _section_power_query_columns(self, pq_cols: List[Dict[str, Any]]) -> Optional[DocSection]:
        if not pq_cols:
            return None

        pq_col_cards = []
        for pqc in pq_cols:
            c_name = pqc.get("name", "col")
            slug = sanitize_filename(c_name)
            c_type = pqc.get("data_type", "String")
            c_op = pqc.get("m_operation") or "Power Query Transformation"
            c_step = pqc.get("m_step_name") or ""
            c_expr = pqc.get("m_expression") or ""
            c_src_tbl = pqc.get("m_source_table") or ""
            c_src_col = pqc.get("source_column") or ""

            details = []
            if c_op:
                details.append(f'<span class="badge badge-pq">{escape(c_op)}</span>')
            if c_step:
                details.append(f'<span class="badge badge-dim">Step: `{escape(c_step)}`</span>')
            if c_src_tbl:
                details.append(f'<span class="badge badge-dim">From Query: <strong>{escape(c_src_tbl)}</strong></span>')
            if c_src_col and c_src_col != c_name:
                details.append(f'<span class="badge badge-dim">Source Col: <code>{escape(c_src_col)}</code></span>')

            details_html = " ".join(details)
            expr_block = f"""          <div class="code-container">
            <pre><code id="code-pq-col-{slug}">{escape(c_expr)}</code></pre>
          </div>""" if c_expr else ""

            pq_col_cards.append(f"""        <div id="pq-col-{slug}" class="calc-col-card" style="border-left: 3px solid var(--col-pq-text);">
          <div class="calc-col-header">
            <div class="calc-col-title-group">
              <span class="calc-col-name">`{escape(c_name)}`</span>
              <span class="badge badge-type">{escape(c_type)}</span>
              {details_html}
            </div>
          </div>
          {expr_block}
        </div>""")

        content = f"""          <div style="margin-bottom: 1rem; color: var(--text-muted); font-size: 0.85rem;">
            Columns derived, transformed, or merged in Power Query (M) before loading into the model:
          </div>
{chr(10).join(pq_col_cards)}"""
        return DocSection(
            section_id="tab-pq-cols",
            title=f"Power Query Calculated and Transformed Columns ({len(pq_cols)})",
            nav_label=f"Power Query Columns ({len(pq_cols)})",
            content=content,
        )

    def _section_details(self, role_class: str) -> Optional[DocSection]:
        inc = self.table.get("incremental_refresh_policy") or {}
        has_inc = bool(inc.get("is_enabled"))
        criteria_list = self.classification.get("criteria_matched", [])

        polling_expr = inc.get("polling_expression", "")
        polling_html = (
            '<div style="margin-top: 1rem;"><div class="spec-group-title">Detect Data Changes Expression</div>'
            f'<div class="code-container"><pre><code>{escape(polling_expr)}</code></pre></div></div>'
            if polling_expr
            else ""
        )
        inc_card = f"""
        <div class="content-card" style="margin-top: 1.25rem;">
          <h3 class="content-card-title">Incremental Refresh Policy</h3>
          <table class="data-table">
            <tbody>
              <tr><td><strong>Policy Status</strong></td><td><span class="badge {'badge-status-active' if has_inc else 'badge-status-inactive'}">{'Enabled' if has_inc else 'Disabled'}</span></td></tr>
              <tr><td><strong>Storage Mode</strong></td><td><code>{escape(self.table.get('storage_mode') or inc.get('mode') or 'Import')}</code></td></tr>
              <tr><td><strong>Historical Retention (Store)</strong></td><td>{escape(str(inc.get('rolling_window_periods', '—')))} {escape(str(inc.get('rolling_window_granularity', '')))}</td></tr>
              <tr><td><strong>Refresh Period (Refresh)</strong></td><td>{escape(str(inc.get('incremental_periods', '—')))} {escape(str(inc.get('incremental_granularity', '')))}</td></tr>
            </tbody>
          </table>
          {polling_html}
        </div>"""

        content = f"""        <div class="content-card">
          <h3 class="content-card-title">Star Schema Classification Analysis</h3>
          <p style="margin-bottom: 0.75rem;"><strong>Assigned Role</strong>: <span class="badge {role_class}">{escape(self.role)}</span> (Confidence: {self.classification.get('confidence_score', 1.0):.0%})</p>
          <div style="font-size: 0.825rem; color: var(--text-muted); margin-bottom: 0.5rem;">Criteria Matched:</div>
          <ul class="spec-list">
            {chr(10).join('<li>' + escape(c) + '</li>' for c in criteria_list) if criteria_list else '<li>Standard heuristic criteria applied.</li>'}
          </ul>
        </div>{inc_card}"""
        return DocSection(
            section_id="tab-tech",
            title="Details",
            nav_label="Details",
            content=content,
            wrap_card=False,
        )

    def _section_rag_context(self) -> Optional[DocSection]:
        hints = []
        if self.role in ("FACT", "FACT_TABLE"):
            hints.append(
                f"<li><strong>Aggregation Context</strong>: <code>{escape(self.name)}</code> is a Fact table. Prefer using explicit DAX measures rather than summing raw numeric columns directly.</li>"
            )
        elif self.role in ("DATE_DIMENSION", "DATE"):
            hints.append(
                f"<li><strong>Time Intelligence Context</strong>: <code>{escape(self.name)}</code> acts as a Date Dimension. Use its primary date column for DAX Time Intelligence functions (<code>TOTALYTD</code>, <code>SAMEPERIODLASTYEAR</code>, <code>DATEADD</code>).</li>"
            )
        else:
            hints.append(
                f"<li><strong>Slicing &amp; Grouping Context</strong>: <code>{escape(self.name)}</code> is a Dimension/Lookup table. Use its attributes in <code>SUMMARIZECOLUMNS</code>, <code>TREATAS</code>, or visual axis/legend bindings.</li>"
            )

        key_cols = [c.get("name") for c in self.columns if c.get("is_key")]
        if key_cols:
            hints.append(f"<li><strong>Join / Grain Keys</strong>: {', '.join(f'<code>{escape(k)}</code>' for k in key_cols)}</li>")

        content = f"""          <ul class="spec-list">
            {chr(10).join(hints)}
          </ul>"""
        return DocSection(
            section_id="tab-rag",
            title="Semantic Context for AI & RAG",
            nav_label="AI & RAG Context",
            title_html="Semantic Context for AI &amp; RAG",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining all role badges, structural attributes, and key tags utilized across table documentation.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 140px;">Tag / Badge</th>
                  <th style="width: 180px;">Category</th>
                  <th>Functional Meaning &amp; Architectural Role</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="badge badge-role-fact">Fact</span></td>
                  <td>Topological Role</td>
                  <td>Central business entity containing quantitative metrics, transactional events, or numeric performance measures.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-dim">Dim</span></td>
                  <td>Topological Role</td>
                  <td>Conformed analytical dimension providing contextual slicing, filtering attributes, and business hierarchies.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-snowflake">Snow</span></td>
                  <td>Topological Role</td>
                  <td>Snowflaked secondary dimension (outrigger) extending another dimension via normalized reference keys.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-bridge">Bridge</span></td>
                  <td>Topological Role</td>
                  <td>Intermediate junction table resolving Many-to-Many relationships or complex multi-parent hierarchies.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-date">Date</span></td>
                  <td>Topological Role</td>
                  <td>Dedicated calendar / date dimension supporting time intelligence calculations and period-over-period comparisons.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-calcgroup">CalcGroup</span></td>
                  <td>Topological Role</td>
                  <td>Calculation Group table dynamically altering measure evaluation context through DAX calculation items.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-utility">Utility</span></td>
                  <td>Topological Role</td>
                  <td>Disconnected parameter, DAX calculation helper, or configuration table with no active data model relationships.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-pk">PK</span></td>
                  <td>Key Constraint</td>
                  <td>Primary Key: unique record identifier column participating in model relationships.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-fk">FK</span></td>
                  <td>Key Constraint</td>
                  <td>Foreign Key: outgoing reference column establishing relationships to primary dimension tables.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-dim">Hidden</span></td>
                  <td>Visibility</td>
                  <td>Attribute hidden from the client report canvas to prevent confusion while remaining active for DAX and relationships.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Tags & Badges Legend",
            nav_label="Legend",
            title_html="Table Documentation Badges &amp; Tags Legend",
            content=content,
        )
