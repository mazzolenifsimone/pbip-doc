"""
HTML Dataflow / Power Query ETL Overview Builder (etl/index.html).

Owns: HtmlDataflowOverviewBuilder.
Inputs: Canonical semantic model dict, DocGenConfig, LinkResolver.
Outputs: Section-driven HTML body summarizing ETL queries, external data sources, and upstream flows.
Depends on: docgen.html.common, docgen.html.layout, docgen.layout_engine, docgen.link_resolver, docgen.utils, model_schema.
"""

from typing import Any, Callable, Dict, List, Optional

from ..config import DocGenConfig
from ..utils import (
    WS_REL_ROOT_FROM_TABLE,
    clean_project_name,
    get_model_upstream_summaries,
    normalize_data_source_entry,
    resolve_remote_table_url,
    is_inherited_dataflow_table,
    collect_etl_data_sources,
    collect_upstream_model_flows,
)
from .layout import (
    get_table_role_badge_class,
    get_table_role_short,
    get_expression_badge_info,
)
from .common import escape, get_svg_dataflow
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_html
from ...model_schema import resolve_expression_type_and_inline


class HtmlDataflowOverviewBuilder:
    """Builds the Dataflow & Power Query Overview dashboard (models/<ModelName>/expressions/index.html)."""

    def __init__(
        self,
        data: Dict[str, Any],
        config: DocGenConfig,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.data = data
        self.config = config
        self.project_name = clean_project_name(
            project_name or config.project_name or data.get("project_name") or data.get("model_name") or "PBIP"
        )
        self.route_manifest = route_manifest
        self.link_resolver = LinkResolver.for_builder(
            self.config,
            self.route_manifest,
            rel_doc_path=f"{self.config.clean_expressions_subdir}/index{self.config.html_ext_suffix}",
            is_html=True,
            model_data=self.data,
            target_model_name=(self.data.get("model_name") if isinstance(self.data, dict) else None) or self.project_name,
        )
        self.all_tables = [t for t in self.data.get("tables", []) if not self.config.is_table_excluded(t.get("name"))]
        self.tables = [t for t in self.all_tables if self.config.is_table_published(t)]
        self.exprs = self.data.get("expressions") or self.data.get("shared_queries") or []

        self.inherited_dataflow_tables = [
            t for t in self.all_tables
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

    def build_content(self) -> str:
        dataflow_icon = get_svg_dataflow(width=22, height=22, css_class="header-icon-dataflow")
        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>ETL Overview: {escape(self.project_name)}</span>
          <span class="page-title-icon" title="ETL">{dataflow_icon}</span>
        </h1>
        <p class="page-subtitle">Centralized ETL pipelines, source ingestion, parameters, and shared queries.</p>
      </div>"""

        model_url = self.link_resolver.resolve_model_overview_url(self.project_name)
        model_link = f'<a href="{model_url}">{escape(self.project_name)}</a>' if model_url else escape(self.project_name)
        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Semantic Model</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{model_link}</div>
          <div class="kpi-sub">Target Model Architecture</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Ingested Tables</div>
          <div class="kpi-value">{len(self.dataflow_tables)}</div>
          <div class="kpi-sub">ETL Ingestion Pipelines</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Staging Queries</div>
          <div class="kpi-value">{len(self.staging)}</div>
          <div class="kpi-sub">Intermediate &amp; Lookup Transformations</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Parameters &amp; Functions</div>
          <div class="kpi-value">{len(self.params) + len(self.functions)}</div>
          <div class="kpi-sub">{len(self.params)} Params | {len(self.functions)} Functions</div>
        </div>
      </div>"""

        registry: Dict[str, Callable[[], Any]] = {
            "loaded_tables": self._section_loaded_tables,
            "loaded_queries": self._section_loaded_tables,
            "data_source_summary": self._section_data_source_summary,
            "staging_queries": self._section_staging_queries,
            "parameters_and_functions": self._section_parameters_and_functions,
            "topology": self._section_lineage,
            "lineage": self._section_lineage,
            "badge_legend": self._section_badge_legend,
        }
        return render_document_html("dataflow_overview", header_html, kpis_html, registry, config=self.config)

    def _format_target_ref_html(self, tgt: str) -> str:
        """Formats a feeding pipeline target (table or expression) safely with Zero-404 guarantee."""
        target_tbl = next((t for t in self.all_tables if t.get("name") == tgt), None)
        if target_tbl is not None:
            if self.config.is_table_published(target_tbl):
                url = self.link_resolver.resolve_table_url(tgt, model_scoped=True) or self.link_resolver.resolve_expression_url(tgt, model_scoped=True)
                return f'<a href="{escape(url, quote=True)}"><code>{escape(tgt)}</code></a>' if url else f'<code>{escape(tgt)}</code>'
            ext_url = resolve_remote_table_url(
                target_tbl,
                tgt,
                self.data,
                self.config,
                WS_REL_ROOT_FROM_TABLE,
                self.config.html_ext_suffix,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
            return f'<a href="{escape(ext_url, quote=True)}"><code>{escape(tgt)}</code></a>' if ext_url else f'<code>{escape(tgt)}</code>'
        url = self.link_resolver.resolve_expression_url(tgt, model_scoped=True)
        return f'<a href="{escape(url, quote=True)}"><code>{escape(tgt)}</code></a>' if url else f'<code>{escape(tgt)}</code>'

    def _section_loaded_tables(self) -> Optional[DocSection]:
        if not self.dataflow_tables:
            return None
        up_models = get_model_upstream_summaries(self.data, self.config, route_manifest=self.route_manifest)
        up_names = {m.get("name", "") for m in up_models}
        rows = []
        for t in sorted(self.dataflow_tables, key=lambda x: x.get("name", "")):
            t_name = t.get("name", "Table")
            role = t.get("role", "DIM")
            role_class = get_table_role_badge_class(role)
            role_short = get_table_role_short(role)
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
                if d_url:
                    dep_links.append(f'<a href="{escape(d_url, quote=True)}">{escape(d)}</a>')
                else:
                    dep_links.append(f'<code>{escape(d)}</code>')
            deps_str = ", ".join(dep_links) or '<span style="color: var(--text-muted);">— (Direct Source)</span>'

            sources = t.get("root_data_sources", [])
            src_labels: List[str] = []
            for raw_s in sources:
                s_norm = normalize_data_source_entry(
                    raw_s, self.data, self.config, up_names=up_names, route_manifest=self.route_manifest
                )
                lbl = "Semantic Model" if s_norm.get("is_remote_model") else (s_norm.get("source_type") or "Source")
                if lbl not in src_labels:
                    src_labels.append(lbl)
            src_str = ", ".join(f"<code>{escape(st)}</code>" for st in src_labels) or '<span style="color: var(--text-muted);">—</span>'

            if is_inh:
                e_cell = f'<strong>{escape(t_name)}</strong> <span class="badge badge-dim">Inherited Entity (DirectQuery)</span>'
                if self.config.is_table_published(t):
                    t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
                    t_cell = f'<strong><a href="{escape(t_url, quote=True)}">{escape(t_name)}</a></strong>' if t_url else f'<strong><code>{escape(t_name)}</code></strong>'
                else:
                    ext_url = resolve_remote_table_url(
                        t,
                        t_name,
                        self.data,
                        self.config,
                        WS_REL_ROOT_FROM_TABLE,
                        self.config.html_ext_suffix,
                        route_manifest=self.route_manifest,
                        from_doc_path=self.link_resolver.current_doc_path,
                    )
                    if ext_url:
                        t_cell = f'<strong><a href="{escape(ext_url, quote=True)}">{escape(t_name)}</a></strong> <span class="badge badge-dim">Inherited Entity (DirectQuery)</span>'
                    else:
                        t_cell = f'<strong><code>{escape(t_name)}</code></strong> <span class="badge badge-dim">Inherited Entity (DirectQuery)</span>'
            else:
                e_url = self.link_resolver.resolve_expression_url(t_name, model_scoped=True)
                t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
                e_cell = f'<strong><a href="{escape(e_url, quote=True)}">{escape(t_name)}</a></strong>' if e_url else f'<strong>{escape(t_name)}</strong>'
                t_cell = f'<strong><a href="{escape(t_url, quote=True)}">{escape(t_name)}</a></strong>' if t_url else f'<strong><code>{escape(t_name)}</code></strong>'

            rows.append(f"""          <tr>
            <td>{e_cell}</td>
            <td><span class="badge {role_class}">{escape(role_short)}</span></td>
            <td><code>{steps_cnt}</code></td>
            <td>{deps_str}</td>
            <td>{src_str}</td>
            <td>{t_cell}</td>
          </tr>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">Power Query pipelines feeding tables directly into the in-memory semantic model.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Ingested Table</th>
                  <th>Role</th>
                  <th>Steps</th>
                  <th>Direct Dependencies</th>
                  <th>Physical Sources</th>
                  <th>Model Destination</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-loaded",
            title=f"Loaded ({len(self.dataflow_tables)})",
            nav_label=f"Loaded ({len(self.dataflow_tables)})",
            content=content,
        )

    def _section_data_source_summary(self) -> Optional[DocSection]:
        sources_map = collect_etl_data_sources(
            self.data, self.all_tables, self.exprs, self.config, route_manifest=self.route_manifest
        )

        if not sources_map:
            return None

        rows = []
        for item in sources_map.values():
            s = item["source"]
            is_rem = bool(s.get("is_remote_model"))
            st = "Semantic Model" if is_rem else (s.get("source_type") or "Source")
            st_badge_cls = "badge-type" if is_rem else "badge-dim"
            srv = s.get("server") or "—"
            db = s.get("database") or "—"
            sch = s.get("schema") or "—"
            obj = s.get("item") or s.get("endpoint_or_path") or "—"
            details = s.get("connection_string") or s.get("endpoint_or_path") or s.get("server") or s.get("database") or "—"

            if is_rem:
                target_model = s.get("target_model_name") or (db if db != "—" else "")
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
                    db_html = '<code>—</code>'
            else:
                db_html = f'<code>{escape(db)}</code>'

            targets_links = [self._format_target_ref_html(tgt) for tgt in item["targets"] if tgt]
            targets_str = ", ".join(targets_links) if targets_links else "—"

            rows.append(f"""          <tr>
            <td><span class="badge {st_badge_cls}">{escape(st)}</span></td>
            <td><code>{escape(details)}</code></td>
            <td><code>{escape(srv)}</code></td>
            <td>{db_html}</td>
            <td><code>{escape(sch)}</code></td>
            <td><code>{escape(obj)}</code></td>
            <td>{targets_str}</td>
          </tr>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">Physical storage systems, external databases, and connection endpoints consumed by the ETL pipelines.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Source Type</th>
                  <th>Connection / Details</th>
                  <th>Server</th>
                  <th>Database</th>
                  <th>Schema</th>
                  <th>Table / Object</th>
                  <th>Feeding Pipelines</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-sources",
            title=f"Data Sources ({len(sources_map)})",
            nav_label=f"Data Sources ({len(sources_map)})",
            title_html=f"Data Source Summary ({len(sources_map)})",
            content=content,
        )

    def _section_staging_queries(self) -> Optional[DocSection]:
        if not self.staging:
            return None
        rows = []
        for s in sorted(self.staging, key=lambda x: x.get("query_name", "")):
            q_name = s.get("query_name", "Query")
            q_url = self.link_resolver.resolve_expression_url(q_name, model_scoped=True)
            b_class, b_label, _ = get_expression_badge_info(s)
            steps_cnt = len(s.get("steps", []))
            deps = s.get("direct_dependencies", [])
            dep_links = []
            for d in deps:
                d_url = self.link_resolver.resolve_expression_url(d, model_scoped=True)
                if d_url:
                    dep_links.append(f'<a href="{escape(d_url, quote=True)}"><code>{escape(d)}</code></a>')
                else:
                    dep_links.append(f'<code>{escape(d)}</code>')
            deps_str = ", ".join(dep_links) or '<span style="color: var(--text-muted);">—</span>'

            down_links = []
            for dt in s.get("downstream_tables", []):
                if self.config.is_table_excluded(dt):
                    continue
                down_links.append(self._format_target_ref_html(dt))
            for dq in s.get("downstream_queries", []):
                dq_url = self.link_resolver.resolve_expression_url(dq, model_scoped=True)
                if dq_url:
                    down_links.append(f'<a href="{escape(dq_url, quote=True)}"><code>{escape(dq)}</code></a>')
                else:
                    down_links.append(f'<code>{escape(dq)}</code>')
            downs_str = ", ".join(down_links) or '<span style="color: var(--text-muted);">—</span>'
            q_cell = f'<strong><a href="{escape(q_url, quote=True)}">{escape(q_name)}</a></strong>' if q_url else f'<strong><code>{escape(q_name)}</code></strong>'

            rows.append(f"""          <tr>
            <td>{q_cell}</td>
            <td><span class="badge {b_class}">{escape(b_label)}</span></td>
            <td><code>{steps_cnt}</code></td>
            <td>{deps_str}</td>
            <td>{downs_str}</td>
          </tr>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">Intermediate data transformations, base staging queries, and static inline reference tables.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Query Name</th>
                  <th>Kind</th>
                  <th>Steps</th>
                  <th>Direct Dependencies</th>
                  <th>Downstream Impact</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-staging",
            title=f"Staging Queries ({len(self.staging)})",
            nav_label=f"Staging Queries ({len(self.staging)})",
            title_html=f"Staging &amp; Intermediate Queries ({len(self.staging)})",
            content=content,
        )

    def _section_lineage(self) -> Optional[DocSection]:
        remote_flows = collect_upstream_model_flows(
            self.data,
            self.exprs,
            self.inherited_dataflow_tables,
            self.config,
            route_manifest=self.route_manifest,
        )

        if not remote_flows:
            return None

        flow_items = []
        for flow in remote_flows:
            m_name = flow["model_name"]
            q_name = flow["expression"]
            t_list = flow["tables"]

            m_url = self.link_resolver.resolve_model_overview_url(m_name) if m_name != "Remote Semantic Model" else None
            if m_url:
                m_node = f'<span class="badge badge-type">[Semantic Model: <a href="{escape(m_url, quote=True)}" style="color: inherit; text-decoration: underline;">{escape(m_name)}</a>]</span>'
            else:
                m_node = f'<span class="badge badge-type">[Semantic Model: {escape(m_name)}]</span> <span class="badge badge-dim">External / Remote</span>'

            q_url = self.link_resolver.resolve_expression_url(q_name, model_scoped=True) if q_name != "DirectQuery" else None
            if q_url:
                q_node = f'<a href="{escape(q_url, quote=True)}" class="badge badge-etl-staging">[{escape(q_name)}]</a>'
            else:
                q_node = f'<span class="badge badge-etl-staging">[{escape(q_name)}]</span>'

            if t_list:
                t_nodes = ", ".join(self._format_target_ref_html(tn) for tn in t_list)
            else:
                t_nodes = '<span style="color: var(--text-muted);">—</span>'

            flow_items.append(f"""          <div class="lineage-flow-item" style="display: flex; align-items: center; flex-wrap: wrap; gap: 0.5rem; padding: 0.75rem 1rem; margin-bottom: 0.5rem; border: 1px solid var(--border-color); border-radius: var(--radius-md); background: var(--bg-surface-hover);">
            {m_node}
            <span style="color: var(--text-muted); font-weight: 600;">➔</span>
            {q_node}
            <span style="color: var(--text-muted); font-weight: 600;">➔</span>
            <span>[{t_nodes}]</span>
          </div>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">Upstream semantic model lineage across DirectQuery / composite connections.</p>
{chr(10).join(flow_items)}"""
        return DocSection(
            section_id="tab-topology",
            title="Dataflow Pipeline Topology",
            nav_label="Topology",
            title_html=f"Dataflow Pipeline Topology ({len(remote_flows)})",
            content=content,
        )

    def _section_parameters_and_functions(self) -> Optional[DocSection]:
        items = self.params + self.functions
        if not items:
            return None
        rows = []
        for it in sorted(items, key=lambda x: x.get("query_name", "")):
            name = it.get("query_name", "Item")
            n_url = self.link_resolver.resolve_expression_url(name, model_scoped=True)
            n_cell = f'<strong><a href="{n_url}">{escape(name)}</a></strong>' if n_url else f'<strong><code>{escape(name)}</code></strong>'
            is_param = it in self.params
            b_class, b_label, _ = get_expression_badge_info(it)
            val = it.get("parameter_value", "—") if is_param else (it.get("m_function_return_type") or "λ function")
            req = ("Yes" if it.get("parameter_required") else "No") if is_param else "—"

            downs = it.get("downstream_tables", []) + it.get("downstream_queries", [])
            down_str = f"{len(downs)} items" if downs else '<span style="color: var(--text-muted);">—</span>'

            rows.append(f"""          <tr>
            <td>{n_cell}</td>
            <td><span class="badge {b_class}">{escape(b_label)}</span></td>
            <td><code>{escape(val)}</code></td>
            <td>{escape(req)}</td>
            <td>{down_str}</td>
          </tr>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">Configurable environment parameters and reusable Power Query M functions.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Item Name</th>
                  <th>Category</th>
                  <th>Value / Return Type</th>
                  <th>Required</th>
                  <th>Downstream Items</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rows)}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-params",
            title=f"Parameters & Functions ({len(items)})",
            nav_label=f"Parameters & Functions ({len(items)})",
            title_html=f"Parameters &amp; Custom Functions ({len(items)})",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining model target classifications, ETL query archetypes, and expression pipeline categories.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 140px;">Tag / Badge</th>
                  <th style="width: 180px;">Category</th>
                  <th>Functional Meaning &amp; Pipeline Role</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="badge badge-etl-loaded">Loaded</span></td>
                  <td>Ingestion State</td>
                  <td>Target table actively loaded and ingested into the Tabular / VertiPaq semantic model.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-fact">Fact</span></td>
                  <td>Target Model Role</td>
                  <td>Central business entity containing quantitative metrics, transactional events, or numeric performance measures.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-dim">Dim</span></td>
                  <td>Target Model Role</td>
                  <td>Conformed analytical dimension providing contextual slicing, filtering attributes, and business hierarchies.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-snowflake">Snow</span></td>
                  <td>Target Model Role</td>
                  <td>Snowflaked secondary dimension (outrigger) extending another dimension via normalized reference keys.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-bridge">Bridge</span></td>
                  <td>Target Model Role</td>
                  <td>Intermediate junction table resolving Many-to-Many relationships or complex multi-parent hierarchies.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-date">Date</span></td>
                  <td>Target Model Role</td>
                  <td>Dedicated calendar / date dimension supporting time intelligence calculations and period-over-period comparisons.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-utility">Utility</span></td>
                  <td>Target Model Role</td>
                  <td>Disconnected parameter, DAX calculation helper, or configuration table with no active data model relationships.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-staging">Staging</span></td>
                  <td>Expression Class</td>
                  <td>Intermediate transformation query providing cleansed data to downstream tables without being loaded directly into the model.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-param">Param</span></td>
                  <td>Expression Class</td>
                  <td>Configurable scalar value used across M queries (e.g., environment URL, file path, threshold).</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-func">Func</span></td>
                  <td>Expression Class</td>
                  <td>Reusable custom Power Query M function dynamically invoked by transformation pipelines.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-etl-inline">Inline</span></td>
                  <td>Expression Class</td>
                  <td>Static inline reference data or configuration table hardcoded via Power Query M literals.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Tags & Badges Legend",
            nav_label="Legend",
            title_html="Dataflow &amp; ETL Badges &amp; Tags Legend",
            content=content,
        )
