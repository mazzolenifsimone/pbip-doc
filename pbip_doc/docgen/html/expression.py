"""
HTML Power Query Expression / ETL Query Builder (etl/<expression_name>.html).

Owns: HtmlExpressionBuilder.
Inputs: Expression metadata dict, canonical semantic model dict, DocGenConfig, LinkResolver.
Outputs: Section-driven HTML body with formatted M code, data sources, unused steps, and lineage.
Depends on: docgen.html.common, docgen.html.layout, docgen.markdown.expression, docgen.layout_engine, docgen.utils, m_formatter.
"""

from typing import Any, Callable, Dict, List, Optional

from ..config import DocGenConfig
from ..utils import (
    WS_REL_ROOT_FROM_TABLE,
    sanitize_filename,
    get_model_upstream_summaries,
    normalize_data_source_entry,
    normalize_unused_step,
    resolve_remote_table_url,
    is_table_ref_published,
    count_external_measures_for_model,
    extract_normalized_expression_sources,
)
from .layout import (
    get_table_role_badge_class,
    get_table_role_short,
    get_expression_badge_info,
)
from .common import escape
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_html
from ..markdown.expression import ExpressionDocBuilder
from ...m_formatter import format_m


class HtmlExpressionBuilder:
    """Builds individual Shared Expression page (expressions/<Expression>.html)."""

    def __init__(
        self,
        expression_data: Dict[str, Any],
        full_model: Dict[str, Any],
        config: DocGenConfig,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.doc_builder = ExpressionDocBuilder(
            expression_data,
            full_model,
            config,
            project_name=project_name,
            route_manifest=route_manifest,
        )
        self.expression = self.doc_builder.expr
        self.model = self.doc_builder.model
        self.config = self.doc_builder.config
        self.project_name = self.doc_builder.project_name
        self.name = self.doc_builder.name
        self.is_staging = self.doc_builder.is_staging
        self.full_m = self.doc_builder.full_m
        self.direct_deps = self.doc_builder.direct_deps
        self.route_manifest = self.doc_builder.route_manifest
        self.link_resolver = LinkResolver.for_entity_builder(
            self.config,
            self.route_manifest,
            "expression",
            self.name,
            f"{self.config.clean_expressions_subdir}/{sanitize_filename(self.name)}{self.config.html_ext_suffix}",
            is_html=True,
            model_data=self.model,
            project_name=self.project_name,
        )

    def build_content(self) -> str:
        rel_root = ".."
        q_name = self.expression.get("query_name", self.name)
        target_table = self.expression.get("target_table") or "None (Staging Query)"
        direct_deps = self.expression.get("direct_dependencies", [])

        exp_type = self.doc_builder.expression_type
        badge_cls, badge_text, _ = get_expression_badge_info(exp_type or self.expression)

        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>ETL: {escape(q_name)}</span>
          <span class="badge {badge_cls}">{badge_text}</span>
        </h1>
        <p class="page-subtitle">Power Query M transformation pipeline, staging dependencies, and loaded model impact.</p>
      </div>"""

        model_url = self.link_resolver.resolve_model_overview_url(self.project_name)
        model_link = f'<a href="{model_url}">{escape(self.project_name)}</a>' if model_url else escape(self.project_name)
        if exp_type == "PARAMETER":
            p_val = self.expression.get("parameter_value") or "—"
            p_type = self.expression.get("parameter_type") or "Any"
            p_req = "Yes" if self.expression.get("parameter_required") else "No"
            downstream_cnt = len(self.expression.get("downstream_tables", [])) + len(self.expression.get("downstream_queries", []))
            kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Model</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{model_link}</div>
          <div class="kpi-sub">Semantic Model</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Pipeline Role</div>
          <div class="kpi-value" style="font-size: 1.25rem;"><span class="badge {badge_cls}">{badge_text}</span></div>
          <div class="kpi-sub">Environment Config</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Current Value</div>
          <div class="kpi-value" style="font-size: 1.15rem; word-break: break-all;"><code>{escape(p_val[:30] + ('...' if len(p_val) > 30 else ''))}</code></div>
          <div class="kpi-sub">Type: {escape(p_type)} | Req: {p_req}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Consuming Items</div>
          <div class="kpi-value">{downstream_cnt}</div>
          <div class="kpi-sub">Downstream Impact</div>
        </div>
      </div>"""
        else:
            target_tbl_url = self.link_resolver.resolve_table_url(target_table, model_scoped=True) if target_table != 'None (Staging Query)' else None
            target_cell = f'<a href="{target_tbl_url}"><strong>{escape(target_table)}</strong></a>' if target_tbl_url else escape(target_table)
            kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Model</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{model_link}</div>
          <div class="kpi-sub">Semantic Model</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Pipeline Role</div>
          <div class="kpi-value" style="font-size: 1.5rem;"><span class="badge {badge_cls}">{badge_text}</span></div>
          <div class="kpi-sub">Data Load Mode</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Target Table</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{target_cell}</div>
          <div class="kpi-sub">Loaded Entity</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Dependencies</div>
          <div class="kpi-value">{len(direct_deps)}</div>
          <div class="kpi-sub">Direct Upstream Queries</div>
        </div>
      </div>"""

        registry: Dict[str, Callable[[], Any]] = {
            "description": self._section_description,
            "data_source_summary": self._section_data_source_summary,
            "function_parameters": self._section_function_parameters,
            "inline_definition": self._section_inline_table,
            "inline_table": self._section_inline_table,
            "m_formula": self._section_m_script,
            "power_query_m": self._section_m_script,
            "lineage_steps": self._section_transformation_steps,
            "calculated_columns": self._section_calculated_columns,
            "pq_columns": self._section_calculated_columns,
            "unused_steps": self._section_unused_steps,
            "upstream_dependencies": self._section_upstream_dependencies,
            "downstream_dependencies": lambda: self._section_downstream_dependents(rel_root),
            "downstream_dependents": lambda: self._section_downstream_dependents(rel_root),
            "details": self._section_technical_specifications,
            "rag": self._section_rag_context,
            "rag_context": self._section_rag_context,
            "badge_legend": self._section_badge_legend,
        }
        return render_document_html("expression", header_html, kpis_html, registry, config=self.config)

    def _section_description(self) -> Optional[DocSection]:
        desc_html = (
            f'<p class="description-text">{escape(self.expression["description"])}</p>'
            if self.expression.get("description")
            else '<p class="description-text description-empty"><em>No description provided in the data model.</em></p>'
        )
        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=desc_html,
        )

    def _section_function_parameters(self) -> Optional[DocSection]:
        params = self.expression.get("m_function_parameters", [])
        ret_type = self.expression.get("m_function_return_type")
        if self.doc_builder.expression_type != "CUSTOM_FUNCTION" and not params:
            return None

        param_rows = []
        for p in params:
            p_name = p.name if hasattr(p, "name") else p.get("name", "")
            p_type = (p.data_type if hasattr(p, "data_type") else p.get("data_type")) or "any"
            p_opt = "Yes" if (p.is_optional if hasattr(p, "is_optional") else p.get("is_optional")) else "No"
            p_desc = (p.description if hasattr(p, "description") else p.get("description")) or "—"
            param_rows.append(f"""            <tr>
              <td><code>{escape(p_name)}</code></td>
              <td><code>{escape(p_type)}</code></td>
              <td><span class="badge badge-dim">{escape(p_opt)}</span></td>
              <td>{escape(p_desc)}</td>
            </tr>""")

        ret_info = f'<p style="margin-bottom: 0.75rem;"><strong>Return Type:</strong> <code>{escape(ret_type)}</code></p>' if ret_type else ""

        content = f"""          {ret_info}
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Parameter</th>
                  <th>Type</th>
                  <th>Optional</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(param_rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-params",
            title="Function Signature & Parameters",
            nav_label="Parameters",
            title_html="Function Signature &amp; Parameters",
            content=content,
        )

    def _section_inline_table(self) -> Optional[DocSection]:
        if not self.doc_builder.is_inline_table:
            return None

        cols = self.doc_builder.inline_cols
        rows = self.doc_builder.inline_rows
        types = self.doc_builder.inline_types

        col_headers = "".join(f"<th>{escape(c)}</th>" for c in cols)
        row_trs = []
        for r in rows[:15]:
            tds = "".join(f"<td>{escape(str(v) if v is not None else 'null')}</td>" for v in r)
            row_trs.append(f"            <tr>{tds}</tr>")

        types_info = ""
        if types:
            items = [f"<code>{escape(c)}</code>: <em>{escape(t)}</em>" for c, t in types.items()]
            types_info = f'<p style="margin-bottom: 0.75rem;"><strong>Column Types:</strong> {", ".join(items)}</p>'

        more_note = f'<p class="table-note" style="margin-top: 0.5rem; font-size: 0.85rem; color: var(--text-muted);"><em>Showing top {min(len(rows), 15)} of {len(rows)} rows</em></p>' if len(rows) > 15 else ""

        content = f"""          <p style="margin-bottom: 0.5rem; color: var(--text-muted);">Static in-memory lookup table containing <strong>{len(cols)} columns</strong> and <strong>{len(rows)} rows</strong>.</p>
          {types_info}
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>{col_headers}</tr>
              </thead>
              <tbody>
{chr(10).join(row_trs)}
              </tbody>
            </table>
          </div>
          {more_note}"""
        return DocSection(
            section_id="tab-inline",
            title="Inline Table Definition",
            nav_label="Inline Table",
            title_html="Inline Table Definition (<code>#table</code>)",
            content=content,
        )

    def _section_unused_steps(self) -> Optional[DocSection]:
        unused = self.expression.get("unused_steps") or []
        if not unused:
            return None

        rows = []
        for st in unused:
            s_name, op, code_snip = normalize_unused_step(st)
            rows.append(f"""            <tr>
              <td><code>{escape(s_name)}</code></td>
              <td><span class="badge badge-dim">{escape(op)}</span></td>
              <td><code>{escape(code_snip[:120])}</code></td>
            </tr>""")

        content = f"""          <p style="margin-bottom: 0.75rem; color: var(--text-muted);">These steps are defined in the Power Query script but are not referenced by the terminal <code>in</code> expression or active DAG slice.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Step Name</th>
                  <th>Operation</th>
                  <th>Code Snippet</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-unused",
            title=f"Unused Steps ({len(unused)})",
            nav_label=f"Unused Steps ({len(unused)})",
            title_html=f"Unused / Dead Steps ({len(unused)})",
            content=content,
        )

    def _section_m_script(self) -> Optional[DocSection]:
        raw_m = self.expression.get("full_m_expression") or self.expression.get("raw_m_code") or ""
        m_code = format_m(raw_m) if raw_m else ""
        content = f"""          <div class="code-container">
            <div class="code-header">
              <span>Power Query Script</span>
            </div>
            <pre><code id="expression-m-code">{escape(m_code)}</code></pre>
          </div>"""
        return DocSection(
            section_id="tab-m",
            title="Power Query (M) Script",
            nav_label="Power Query (M) Script",
            content=content,
        )

    def _section_transformation_steps(self) -> Optional[DocSection]:
        steps = self.doc_builder.steps
        if not steps:
            return None
        step_rows = []
        for idx, s in enumerate(steps, start=1):
            s_name = s.get("step_name", f"Step_{idx}") if isinstance(s, dict) else getattr(s, "step_name", f"Step_{idx}")
            s_op = s.get("operation", "Transform") if isinstance(s, dict) else getattr(s, "operation", "Transform")
            col_scope = s.get("transformed_column") if isinstance(s, dict) else getattr(s, "transformed_column", None)
            raw_code = s.get("raw_m_code") if isinstance(s, dict) else getattr(s, "raw_m_code", None)
            details = s.get("details") if isinstance(s, dict) else getattr(s, "details", None)
            s_expr = details or raw_code or (s.get("raw_expression", "") if isinstance(s, dict) else getattr(s, "raw_expression", ""))
            if len(s_expr) > 120:
                s_expr = s_expr[:117] + "..."

            refs_raw = s.get("referenced_queries", []) if isinstance(s, dict) else getattr(s, "referenced_queries", [])
            ref_links = []
            for r in refs_raw:
                r_url = self.link_resolver.resolve_expression_url(r, model_scoped=True)
                if r_url:
                    ref_links.append(f'<a href="{r_url}"><code>{escape(r)}</code></a>')
                else:
                    ref_links.append(f'<code>{escape(r)}</code>')
            refs_display = ", ".join(ref_links) if ref_links else '<span style="color: var(--text-muted);">—</span>'
            col_display = f"<code>{escape(col_scope)}</code>" if col_scope else '<span style="color: var(--text-muted);">—</span>'

            step_rows.append(f"""          <tr>
            <td><code>#{idx} {escape(s_name)}</code></td>
            <td><span class="badge badge-dim">{escape(s_op)}</span></td>
            <td>{col_display}</td>
            <td><code>{escape(s_expr)}</code></td>
            <td>{refs_display}</td>
          </tr>""")

        content = f"""          <div class="table-responsive">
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
{chr(10).join(step_rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-steps",
            title=f"Transformation Steps ({len(steps)})",
            nav_label=f"Transformation Steps ({len(steps)})",
            content=content,
        )

    def _format_table_ref_html(self, tbl: str) -> str:
        """Formats a model table reference safely for HTML (Zero-404)."""
        target_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == tbl), None)
        tbl_pub = is_table_ref_published(
            target_tbl,
            tbl,
            self.config,
            route_manifest=self.route_manifest,
            model_name=self.link_resolver.target_model_name,
        )
        if tbl_pub:
            t_url = self.link_resolver.resolve_table_url(tbl, model_scoped=True)
            return f'<a href="{escape(t_url, quote=True)}"><code>{escape(tbl)}</code></a>' if t_url else f'<code>{escape(tbl)}</code>'
        ext_url = (
            resolve_remote_table_url(
                target_tbl,
                tbl,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_TABLE,
                self.config.html_ext_suffix,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
            if target_tbl
            else None
        )
        if ext_url:
            return f'<a href="{escape(ext_url, quote=True)}"><code>{escape(tbl)}</code></a>'
        return f'<code>{escape(tbl)}</code>'

    def _section_data_source_summary(self) -> Optional[DocSection]:
        root_sources = getattr(self.doc_builder, "root_sources", [])
        if not root_sources:
            return None
        up_models = get_model_upstream_summaries(self.model, self.config, route_manifest=self.route_manifest)
        up_names = {m.get("name", "") for m in up_models}
        rows = []
        for s in root_sources:
            s_dict = normalize_data_source_entry(
                s, self.model, self.config, up_names=up_names, route_manifest=self.route_manifest
            )
            is_rem = bool(s_dict.get("is_remote_model"))
            stype = "Semantic Model" if is_rem else (s_dict.get("source_type") or "GENERIC")
            conn = str(s_dict.get("connection_string", "—")).replace("\\", "/")
            srv = s_dict.get("server") or "—"
            db = s_dict.get("database") or "—"
            if is_rem:
                target_model = s_dict.get("target_model_name") or (db if db != "—" else "")
                m_url = (
                    self.link_resolver.resolve_model_overview_url(target_model)
                    if target_model
                    else None
                )
                if m_url:
                    db_html = f'<a href="{escape(m_url, quote=True)}"><strong>{escape(target_model)}</strong></a>'
                elif target_model:
                    db_html = f'<code>{escape(target_model)}</code> <span class="badge badge-dim">External / Remote</span>'
                else:
                    db_html = '<span style="color: var(--text-muted);">—</span>'
            else:
                db_html = escape(db)
            sch = s_dict.get("schema") or "—"
            itm = s_dict.get("item") or s_dict.get("endpoint_or_path") or "—"
            sch_html = f'<code>{escape(sch)}</code>' if sch != "—" else '<span style="color: var(--text-muted);">—</span>'
            itm_html = f'<code>{escape(itm)}</code>' if itm != "—" else '<span style="color: var(--text-muted);">—</span>'
            rows.append(f"""          <tr>
            <td><span class="badge badge-type">{escape(stype)}</span></td>
            <td><code>{escape(conn)}</code></td>
            <td>{escape(srv)}</td>
            <td>{db_html}</td>
            <td>{sch_html}</td>
            <td>{itm_html}</td>
          </tr>""")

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
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-sources",
            title=f"Data Sources ({len(root_sources)})",
            nav_label=f"Data Sources ({len(root_sources)})",
            title_html=f"Physical Data Sources of Origin ({len(root_sources)})",
            content=content,
        )

    def _section_upstream_dependencies(self) -> Optional[DocSection]:
        direct_deps = self.expression.get("direct_dependencies", [])
        steps = self.doc_builder.steps

        # Map each dependency to consuming step(s)
        dep_steps_map: Dict[str, List[str]] = {}
        for idx, s in enumerate(steps, start=1):
            s_name = s.get("step_name", f"Step_{idx}") if isinstance(s, dict) else getattr(s, "step_name", f"Step_{idx}")
            refs = s.get("referenced_queries", []) if isinstance(s, dict) else getattr(s, "referenced_queries", [])
            for r in refs:
                dep_steps_map.setdefault(r, []).append(f"#{idx} {s_name}")

        # Check for Upstream Semantic Model sources (ARC-019)
        _, remote_sources = extract_normalized_expression_sources(
            self.doc_builder.root_sources, self.model, self.config, route_manifest=self.route_manifest
        )

        callout_blocks: List[str] = []
        down_tables = self.doc_builder.downstream_tables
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
            if model_url:
                model_disp = f'<a href="{escape(model_url, quote=True)}"><strong>{escape(target_model)}</strong></a>'
            else:
                model_disp = f'<code>{escape(target_model)}</code> <span class="badge badge-dim">External / Remote</span>'

            fed_html = ", ".join(self._format_table_ref_html(t) for t in down_tables) if down_tables else '<span style="color: var(--text-muted);">—</span>'
            ext_m_cnt = count_external_measures_for_model(self.model, target_model, self.config)
            ext_m_line = (
                f'            <div style="margin-top: 0.25rem;"><strong>External Measures Linked:</strong> <code>{ext_m_cnt}</code></div>'
                if ext_m_cnt > 0
                else ""
            )
            callout_blocks.append(f"""          <div class="upstream-model-callout" style="padding: 1rem 1.25rem; margin-bottom: 1.25rem; border-radius: var(--radius-md); border: 1px solid var(--border-color); border-left: 4px solid var(--accent); background: var(--bg-surface-hover);">
            <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.5rem;">
              <span class="badge badge-type">Upstream Semantic Model</span>
              {model_disp}
              <span class="badge badge-dim">{escape(source_kind)}</span>
            </div>
            <div style="font-size: 0.9rem; color: var(--text-muted);">
              <div><strong>Inherited Tables Fed ({len(down_tables)}):</strong> {fed_html}</div>
{ext_m_line}
            </div>
          </div>""")

        model_expressions = self.model.get("expressions", [])
        model_tables = self.model.get("tables", [])

        rows = []
        for d in direct_deps:
            target_expr = next((e for e in model_expressions if e.get("query_name") == d), None)
            target_tbl = next((t for t in model_tables if t.get("name") == d), None)

            if target_expr:
                b_cls, b_lbl, _ = get_expression_badge_info(target_expr)
                nature_badge = f'<span class="badge {b_cls}">{b_lbl}</span>'
                if b_lbl == "Param":
                    role_text = "Environment Config / Endpoint"
                elif b_lbl == "Func":
                    role_text = "Custom Transformation Function"
                elif b_lbl == "Inline":
                    role_text = "Static Reference Table"
                else:
                    role_text = "Intermediate Cleansed Ingestion"
                ent_url = self.link_resolver.resolve_expression_url(d, model_scoped=True)
                entity_link = f'<a href="{escape(ent_url, quote=True)}"><strong>{escape(d)}</strong></a>' if ent_url else f'<strong>{escape(d)}</strong>'
            elif target_tbl:
                b_cls, b_lbl, _ = get_expression_badge_info("LOADED_TABLE")
                nature_badge = f'<span class="badge {b_cls}">{b_lbl}</span>'
                role_text = "Tabular Model Entity"
                ent_url = self.link_resolver.resolve_expression_url(d, model_scoped=True) or self.link_resolver.resolve_table_url(d, model_scoped=True)
                entity_link = f'<a href="{escape(ent_url, quote=True)}"><strong>{escape(d)}</strong></a>' if ent_url else f'<strong>{escape(d)}</strong>'
            else:
                nature_badge = '<span class="badge badge-dim">Source</span>'
                role_text = "Physical Ingestion / Service"
                entity_link = f'<strong>{escape(d)}</strong>'

            c_steps = dep_steps_map.get(d, [])
            if c_steps:
                steps_display = ", ".join(f"<code>{escape(s)}</code>" for s in c_steps)
            else:
                steps_display = '<code>#Source</code>'

            rows.append(f"""          <tr>
            <td>{entity_link}</td>
            <td>{nature_badge}</td>
            <td>{steps_display}</td>
            <td>{role_text}</td>
          </tr>""")

        upstream_count = len(direct_deps) + len(remote_sources)
        callout_html = "\n".join(callout_blocks)
        if rows or not remote_sources:
            table_rows_html = chr(10).join(rows) if rows else '<tr><td colspan="4" style="text-align: center; color: var(--text-muted); padding: 1.25rem;"><em>Root query: No direct upstream queries or parameters referenced.</em></td></tr>'
            table_block = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Entity Name</th>
                  <th>Dependency Nature</th>
                  <th>Consuming Step(s)</th>
                  <th>Data Pipeline Role</th>
                </tr>
              </thead>
              <tbody>
{table_rows_html}
              </tbody>
            </table>
          </div>"""
        else:
            table_block = ""

        content = f"""{callout_html}
{table_block}"""
        return DocSection(
            section_id="tab-upstream",
            title=f"Upstream Dependencies ({upstream_count})",
            nav_label=f"Upstream ({upstream_count})",
            content=content,
        )

    def _section_downstream_dependents(self, rel_root: str) -> Optional[DocSection]:
        down_tables = self.doc_builder.downstream_tables
        down_queries = self.doc_builder.downstream_queries
        total_down = len(down_tables) + len(down_queries)

        model_tables = {t.get("name"): t for t in self.model.get("tables", [])}
        model_expressions = {e.get("query_name"): e for e in self.model.get("expressions", [])}

        rows = []
        for t in down_tables:
            tbl_meta = model_tables.get(t, {})
            t_role = tbl_meta.get("role", "Dimension")
            role_badge = f'<span class="badge {get_table_role_badge_class(t_role)}">{get_table_role_short(t_role)}</span>'
            cols_cnt = len(tbl_meta.get("columns", []))

            is_tbl_inh = tbl_meta.get("is_inherited") or not self.config.is_table_published(tbl_meta)
            if is_tbl_inh:
                ext_url = (
                    (self.config.resolve_external_table_url(tbl_meta, ext=self.config.html_ext_suffix) if tbl_meta else None)
                    or resolve_remote_table_url(
                        tbl_meta,
                        t,
                        self.model,
                        self.config,
                        WS_REL_ROOT_FROM_TABLE,
                        self.config.html_ext_suffix,
                        route_manifest=self.route_manifest,
                        from_doc_path=self.link_resolver.current_doc_path,
                    )
                )
                if ext_url:
                    t_cell = f'<a href="{ext_url}"><strong>{escape(t)}</strong></a>'
                else:
                    t_cell = f'<strong><code>{escape(t)}</code></strong>'
                status_badge = '<span class="badge badge-dim">DirectQuery Remote Entity</span>'
                details = f"Remote Tabular Entity ({cols_cnt} cols)"
            else:
                t_url = self.link_resolver.resolve_table_url(t, model_scoped=True)
                t_cell = f'<a href="{t_url}"><strong>{escape(t)}</strong></a>' if t_url else f'<strong><code>{escape(t)}</code></strong>'
                status_badge = '<span class="badge badge-etl-loaded">Loaded</span>'
                details = f"Loaded Tabular Model Table ({cols_cnt} cols)"

            rows.append(f"""          <tr>
            <td>{t_cell}</td>
            <td>{status_badge}</td>
            <td>{role_badge}</td>
            <td>{details}</td>
          </tr>""")

        for q in down_queries:
            q_url = self.link_resolver.resolve_expression_url(q, model_scoped=True)
            q_meta = model_expressions.get(q, {})
            b_cls, b_lbl, _ = get_expression_badge_info(q_meta or q)
            nature_badge = f'<span class="badge {b_cls}">{b_lbl}</span>'
            role_badge = '<span class="badge badge-dim">ETL Query</span>'
            details = "Intermediate Pipeline Transformation"
            q_cell = f'<a href="{q_url}"><strong>{escape(q)}</strong></a>' if q_url else f'<strong><code>{escape(q)}</code></strong>'
            rows.append(f"""          <tr>
            <td>{q_cell}</td>
            <td>{nature_badge}</td>
            <td>{role_badge}</td>
            <td>{details}</td>
          </tr>""")

        table_rows_html = chr(10).join(rows) if rows else '<tr><td colspan="4" style="text-align: center; color: var(--text-muted); padding: 1.25rem;"><em>Leaf query: No downstream queries or published tables reference this expression.</em></td></tr>'

        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Consumer Entity</th>
                  <th>Consumer Nature</th>
                  <th>Architectural Role</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
{table_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-downstream",
            title=f"Downstream Dependents ({total_down})",
            nav_label=f"Downstream ({total_down})",
            title_html=f"Downstream Dependents &amp; Model Impact ({total_down})",
            content=content,
        )

    def _get_calculated_columns(self) -> List[Dict[str, Any]]:
        """Extracts Power Query calculated and transformed columns for this expression."""
        cols: List[Dict[str, Any]] = []
        target = self.expression.get("target_table") or self.name
        tables = self.model.get("tables", [])
        matched_table = next((t for t in tables if t.get("name") == target), None)
        if matched_table:
            for c in matched_table.get("columns", []):
                origin = c.get("origin")
                is_pq = origin == "power_query" or bool(c.get("m_expression")) or bool(c.get("m_operation"))
                if is_pq:
                    cols.append(c)
        if not cols:
            for s in self.doc_builder.steps:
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

        pq_col_cards = []
        for pqc in pq_cols:
            c_name = pqc.get("name", "col")
            slug = sanitize_filename(c_name)
            c_type = pqc.get("data_type", "String")
            c_op = pqc.get("m_operation") or "Calculated Column"
            c_step = pqc.get("m_step_name") or ""
            c_expr = pqc.get("m_expression") or ""
            c_src_tbl = pqc.get("m_source_table") or ""
            c_src_col = pqc.get("source_column") or ""

            details = []
            if c_op and c_op.lower().strip() not in ("calculated column", "calculated_column", "calculatedcolumns"):
                details.append(f'<span class="badge badge-dim">{escape(c_op)}</span>')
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

            pq_col_cards.append(f"""        <div id="pq-col-{slug}" class="calc-col-card" style="border-left: 3px solid var(--border-color);">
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
            section_id="tab-calc-cols",
            title=f"Calculated Columns ({len(pq_cols)})",
            nav_label=f"Calculated Columns ({len(pq_cols)})",
            title_html=f"Calculated &amp; Transformed Columns ({len(pq_cols)})",
            content=content,
        )

    def _section_technical_specifications(self) -> Optional[DocSection]:
        role_badge = "Staging / Shared ETL Query" if self.is_staging else f"Table Query ({self.doc_builder.target_table})"
        content = f"""          <table class="data-table">
            <tbody>
              <tr><td><strong>Query Name</strong></td><td><code>{escape(self.name)}</code></td></tr>
              <tr><td><strong>Expression Type</strong></td><td><code>{escape(self.expression.get('expression_type', 'SharedQuery'))}</code></td></tr>
              <tr><td><strong>Pipeline Role</strong></td><td><code>{escape(role_badge)}</code></td></tr>
              <tr><td><strong>Target Table</strong></td><td><code>{escape(self.doc_builder.target_table or 'None (Staging / Shared)')}</code></td></tr>
              <tr><td><strong>Query Group</strong></td><td><code>{escape(self.doc_builder.query_group or 'Root')}</code></td></tr>
              <tr><td><strong>Steps Count</strong></td><td>{len(self.doc_builder.steps)}</td></tr>
            </tbody>
          </table>"""
        return DocSection(
            section_id="tab-tech",
            title="Technical Specifications",
            nav_label="Technical Specifications",
            content=content,
        )

    def _section_rag_context(self) -> Optional[DocSection]:
        down_tables = self.doc_builder.downstream_tables
        content = f"""          <ul class="spec-list">
            <li><strong>ETL Lineage Hint</strong>: When tracing how data enters {', '.join(f'<code>{escape(t)}</code>' for t in down_tables) if down_tables else 'downstream tables'}, inspect <code>{escape(self.name)}</code> for source filtering, parameter bindings, or intermediate joins.</li>
            <li><strong>VertiPaq Availability</strong>: {'This query is NOT loaded as a DAX-queryable table; do not reference <code>' + escape(self.name) + '</code> in DAX queries.' if self.is_staging else 'Loaded into table <code>' + escape(str(self.doc_builder.target_table)) + '</code>.'}</li>
          </ul>"""
        return DocSection(
            section_id="tab-rag",
            title="Semantic Context for AI & RAG",
            nav_label="AI & RAG Context",
            title_html="Semantic Context for AI &amp; RAG",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining ETL pipeline roles, shared query archetypes, and data ingestion tags.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 160px;">Tag / Badge</th>
                  <th style="width: 180px;">Category</th>
                  <th>Functional Meaning &amp; Data Pipeline Role</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="badge badge-etl-loaded">Loaded</span></td>
                  <td>Pipeline Role</td>
                  <td>Production table pipeline: final transformed dataset persisted directly into the in-memory tabular model engine.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-staging">Staging</span></td>
                  <td>Pipeline Role</td>
                  <td>Intermediate shared query: extracts or shapes data used as an upstream building block for multiple destination tables.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-param">Param</span></td>
                  <td>Pipeline Role</td>
                  <td>Configurable environmental parameter (e.g. ServerName, DatabaseName, Environment) controlling data source routing.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-func">Func</span></td>
                  <td>Pipeline Role</td>
                  <td>Reusable custom Power Query function parameterized to execute repetitive transformations across diverse streams.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-inline">Inline</span></td>
                  <td>Pipeline Role</td>
                  <td>Static inline dataset created via <code>#table(...)</code> or manual data entry without external physical source calls.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Tags & Badges Legend",
            nav_label="Legend",
            title_html="Power Query ETL Badges &amp; Tags Legend",
            content=content,
        )
