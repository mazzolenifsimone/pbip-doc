"""
HTML Master Catalog & Model Architecture Dashboard Builder (index.html).

Owns: HtmlIndexBuilder.
Inputs: Canonical semantic model dict, DocGenConfig, optional PBIPReportModel, RouteManifest.
Outputs: Section-driven HTML body for the model overview dashboard and interactive schema diagrams.
Depends on: docgen.html.common, docgen.html.layout, docgen.utils, docgen.relationship_diagram, docgen.layout_engine, docgen.link_resolver, docgen.route_manifest.
"""

from typing import Any, Callable, Dict, List, Optional

from ..config import DocGenConfig
from ..utils import (
    WS_REL_ROOT_FROM_INDEX,
    sanitize_filename,
    clean_project_name,
    get_model_upstream_summaries,
    normalize_data_source_entry,
    filter_local_scope_relationships,
    resolve_bound_reports_count,
    resolve_remote_table_context,
    resolve_remote_table_url,
    resolve_remote_measure_url,
    resolve_remote_measure_context,
    build_disambiguated_slug_map,
    resolve_manifest_entity_slug,
    get_known_udf_names,
)
from .layout import (
    get_table_role_badge_class,
    get_table_role_short,
    get_expression_badge_info,
    resolve_html_theme_mode,
)
from .common import (
    escape,
    get_svg_galaxy,
    get_svg_star,
    get_svg_utility,
    get_svg_datamodel,
)
from ..relationship_diagram import RelationshipSvgGenerator
from ..link_resolver import LinkResolver, PublicationScope
from ..route_manifest import RouteManifest
from ..section_engine import DocSection
from ..layout_engine import render_document_html
from ...report_schema import PBIPReportModel
from ...dax_formatter import format_dax


class HtmlIndexBuilder:
    """Builds the Master Catalog & Model Architecture dashboard (index.html)."""

    def __init__(
        self,
        data: Dict[str, Any],
        config: DocGenConfig,
        report_model: Optional[PBIPReportModel] = None,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.data = data
        self.config = config
        self.report = report_model
        self.project_name = clean_project_name(
            project_name or config.project_name or data.get("project_name") or data.get("model_name") or "PBIP"
        )
        resolved_manifest = route_manifest
        if resolved_manifest is None:
            manifest_model = data
            if isinstance(data, dict) and not data.get("model_name") and not data.get("project_name"):
                manifest_model = {**data, "project_name": self.project_name}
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
            rel_doc_path=f"index{self.config.html_ext_suffix}",
            is_html=True,
            model_data=self.data,
            target_model_name=(self.data.get("model_name") if isinstance(self.data, dict) else None) or self.project_name,
        )

    def build_content(self) -> str:
        """Assemble complete HTML content for Model Overview following section-driven modular layout."""
        tables = [
            t for t in self.data.get("tables", [])
            if not self.config.is_table_excluded(t.get("name"))
        ]

        # Robust measure collection: from top-level measures or gathered from tables
        measures = [
            m for m in self.data.get("measures", [])
            if not self.config.is_table_excluded(m.get("table"))
        ]
        if not measures:
            for t in tables:
                for m in t.get("measures", []):
                    if not m.get("table"):
                        m["table"] = t.get("name")
                    if not self.config.is_table_excluded(m.get("table")):
                        measures.append(m)

        total_cols = sum(len(t.get("columns", [])) for t in tables)

        expr_list = self.data.get("expressions") or self.data.get("shared_queries") or []
        funcs = self.data.get("functions", [])
        data_sources = self.data.get("data_sources_summary", [])
        relationships = filter_local_scope_relationships(
            self.data.get("relationships", []),
            self.data.get("tables", []),
            self.config,
        )

        fact_count = len([t for t in tables if (t.get("role") or "").upper() in ("FACT", "FACT_TABLE")])
        dim_count = len([t for t in tables if (t.get("role") or "").upper() in ("DIMENSION", "DIM", "DATE_DIMENSION", "DATE")])

        bound_reports_info = self.data.get("bound_reports_info") or []
        bound_reports_cnt = resolve_bound_reports_count(
            self.data,
            bound_reports_info=bound_reports_info,
            report_model=self.report,
        )

        datamodel_icon = get_svg_datamodel(width=22, height=22, css_class="header-icon-datamodel")
        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>{escape(self.project_name)}</span>
          <span class="page-title-icon" title="Semantic Model">{datamodel_icon}</span>
        </h1>
        <p class="page-subtitle">Centralized technical documentation, data dictionary, and metric dependency catalog.</p>
      </div>"""

        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Tables</div>
          <div class="kpi-value">{len(tables)}</div>
          <div class="kpi-sub">{fact_count} Fact, {dim_count} Dimension</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Measures</div>
          <div class="kpi-value">{len(measures)}</div>
          <div class="kpi-sub">DAX Business Calculations</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Physical Columns</div>
          <div class="kpi-value">{total_cols}</div>
          <div class="kpi-sub">Data Model Attributes</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Bound Reports</div>
          <div class="kpi-value">{bound_reports_cnt}</div>
          <div class="kpi-sub">{'Consuming Reports' if bound_reports_cnt != 1 else 'Consuming Report'}</div>
        </div>
      </div>"""

        # Exact Section Sequence (ETL -> Model -> Report -> Details):
        # 1. Description
        # 2. Physical Data Sources (ETL)
        # 3. Power Query (ETL)
        # 4. Published Data Model Tables (Model)
        # 5. Star Schema and Diagram (Model)
        # 6. UDF Functions (Model)
        # 7. Measures (Model)
        # 8. Consuming Reports (Report)
        # 9. Details
        registry: Dict[str, Callable[[], Any]] = {
            "description": self._section_description,
            "physical_data_sources": lambda: self._section_physical_data_sources(data_sources),
            "power_query": lambda: self._section_power_query(expr_list),
            "published_tables": lambda: self._section_published_tables(tables, measures),
            "tables": lambda: self._section_published_tables(tables, measures),
            "star_schema_diagram": lambda: self._section_star_schema_diagram(tables, relationships),
            "relationship_table": lambda: self._section_relationship_table(tables, relationships),
            "relationships": lambda: self._section_relationship_table(tables, relationships),
            "udf_functions": lambda: self._section_udf_functions(funcs),
            "measures": lambda: self._section_measures(measures),
            "reports": self._section_consuming_reports,
            "details": lambda: self._section_details(tables),
            "badge_legend": self._section_badge_legend,
        }
        return render_document_html("model", header_html, kpis_html, registry, config=self.config)

    def _get_upstream_models(self) -> List[Dict[str, Any]]:
        return get_model_upstream_summaries(self.data, self.config, route_manifest=self.route_manifest)

    def _section_description(self) -> Optional[DocSection]:
        desc_html = (
            f'<p class="description-text">{escape(self.data["description"])}</p>'
            if self.data.get("description")
            else f'<p class="description-text">Master catalog and architectural reference for semantic model <strong>{escape(self.project_name)}</strong>, documenting tables, measures, relationships, and lineage.</p>'
        )

        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=desc_html,
        )

    def _section_physical_data_sources(self, data_sources: List[Dict[str, Any]]) -> Optional[DocSection]:
        source_rows = []
        up_models = self._get_upstream_models()
        up_names = {m.get("name", "") for m in up_models}
        expr_list = self.data.get("expressions") or self.data.get("shared_queries") or []
        known_expr_names = {
            (e.get("query_name") or e.get("name"))
            for e in expr_list
            if (e.get("query_name") or e.get("name"))
        }

        for raw_src in data_sources:
            src = normalize_data_source_entry(
                raw_src, self.data, self.config, up_names, route_manifest=self.route_manifest
            )
            stype = src.get("source_type") or "Connector"
            conn = src.get("connection_string") or "—"
            server = src.get("server") or "—"
            db = src.get("database") or "—"
            conn_display = f"<code>{escape(conn)}</code>"
            param_q = src.get("parameter_query_name")
            if param_q:
                p_val = src.get("parameter_value") or ""
                p_url = self.link_resolver.resolve_expression_url(param_q, model_scoped=True)
                val_note = f' <span style="font-size: 0.85rem; color: var(--text-muted);">(<code>{escape(p_val)}</code>)</span>' if p_val else ""
                if p_url:
                    conn_display = f'<a href="{p_url}"><strong>{escape(conn)}</strong></a>{val_note}'
                else:
                    conn_display = f'<code>{escape(conn)}</code>{val_note}'
            elif conn in known_expr_names:
                p_url = self.link_resolver.resolve_expression_url(conn, model_scoped=True)
                if p_url:
                    conn_display = f'<a href="{p_url}"><strong>{escape(conn)}</strong></a>'

            db_display = escape(db)
            if db and db != "—":
                is_remote_model = src.get("is_remote_model", False)
                resolved_db_url = self.link_resolver.resolve_model_overview_url(db)
                if resolved_db_url:
                    db_display = f'<a href="{resolved_db_url}"><strong>{escape(db)}</strong></a>'
                elif is_remote_model:
                    db_display = f'<code>{escape(db)}</code> <span class="badge badge-dim">External Remote Model</span>'

            source_rows.append(f"""          <tr>
            <td><span class="badge badge-type">{escape(stype)}</span></td>
            <td>{conn_display}</td>
            <td>{escape(server)}</td>
            <td>{db_display}</td>
          </tr>""")

        source_rows_html = (
            "\n".join(source_rows)
            if source_rows
            else '<tr><td colspan="4"><em>No external physical data sources detected.</em></td></tr>'
        )
        upstream_card_html = ""
        if up_models:
            up_rows = []
            for up in up_models:
                up_name = up.get("name") or "Remote Semantic Model"
                up_mode = up.get("mode", "DirectQuery")
                up_t_cnt = up.get("tables_count", 0)
                up_m_cnt = up.get("measures_count", 0)
                via_model = up.get("via_model")
                via_badge = f' <span class="badge badge-dim">via {escape(via_model)}</span>' if via_model else ""
                up_url = self.link_resolver.resolve_model_overview_url(up_name)
                if up_url:
                    up_cell = f'<a href="{up_url}"><strong>{escape(up_name)}</strong></a>{via_badge}'
                elif up.get("target_model_slug"):
                    up_cell = f'<strong>{escape(up_name)}</strong>{via_badge}'
                else:
                    up_cell = f'<code>{escape(up_name)}</code> <span class="badge badge-dim">External Remote Model</span>{via_badge}'
                up_rows.append(f"""          <tr>
            <td>{up_cell}</td>
            <td><span class="badge badge-type">{escape(up_mode)}</span></td>
            <td>{up_t_cnt}</td>
            <td>{up_m_cnt}</td>
          </tr>""")
            up_rows_html = "\n".join(up_rows)
            upstream_card_html = f"""
        <div class="content-card" style="margin-top: 1.5rem;">
          <h3 class="content-card-title">Upstream Models ({len(up_models)})</h3>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Upstream Semantic Model</th>
                  <th>Connection Mode</th>
                  <th>Inherited Tables</th>
                  <th>External Measures</th>
                </tr>
              </thead>
              <tbody>
{up_rows_html}
              </tbody>
            </table>
          </div>
        </div>"""

        primary_body = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Connector Type</th>
                  <th>Connection / Endpoint</th>
                  <th>Server</th>
                  <th>Database</th>
                </tr>
              </thead>
              <tbody>
{source_rows_html}
              </tbody>
            </table>
          </div>"""
        if upstream_card_html:
            content = f"""        <div class="content-card">
          <h3 class="content-card-title">Physical Data Sources ({len(data_sources)})</h3>
{primary_body}
        </div>{upstream_card_html}"""
            return DocSection(
                section_id="tab-sources",
                title=f"Physical Data Sources ({len(data_sources)})",
                nav_label=f"Data Sources ({len(data_sources)})",
                content=content,
                wrap_card=False,
            )
        return DocSection(
            section_id="tab-sources",
            title=f"Physical Data Sources ({len(data_sources)})",
            nav_label=f"Data Sources ({len(data_sources)})",
            content=primary_body,
        )

    def _section_published_tables(
        self, tables: List[Dict[str, Any]], measures: List[Dict[str, Any]]
    ) -> Optional[DocSection]:
        tables_rows = []
        for t in sorted(tables, key=lambda x: x.get("name", "")):
            t_name = t.get("name", "Table")
            role = t.get("role", "DIM")
            role_class = get_table_role_badge_class(role)
            role_label = get_table_role_short(role)

            cols_cnt = len(t.get("columns", []))
            meas_cnt = len([m for m in measures if m.get("table") == t_name])
            storage = t.get("storage_mode", "Import")

            inc = t.get("incremental_refresh_policy")
            has_inc_enabled = bool(inc and inc.get("is_enabled"))
            refresh_badge = "Incremental" if has_inc_enabled else "Full Refresh"
            refresh_badge_class = "badge-status-active" if has_inc_enabled else "badge-dim"

            is_pub = self.config.is_table_published(t)
            is_inh_t = bool(t.get("is_inherited") or t.get("source_type") == "InheritedEntity")
            t_ctx = resolve_remote_table_context(t, t_name, self.data, route_manifest=self.route_manifest) if is_inh_t else None
            origin_badge = (
                f' <span class="badge badge-dim">Origin: {escape(t_ctx["remote_table_name"])}</span>'
                if (t_ctx and t_ctx["is_renamed"])
                else ""
            )
            if is_pub:
                resolved_t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
                if resolved_t_url:
                    t_cell = f'<strong><a href="{resolved_t_url}">{escape(t_name)}</a></strong>{origin_badge}'
                else:
                    t_cell = f'<strong><code>{escape(t_name)}</code></strong>{origin_badge}'
            else:
                ext_url = resolve_remote_table_url(
                    t,
                    t_name,
                    self.data,
                    self.config,
                    WS_REL_ROOT_FROM_INDEX,
                    self.config.html_ext_suffix,
                    route_manifest=self.route_manifest,
                    from_doc_path=self.link_resolver.current_doc_path,
                )
                if ext_url:
                    t_cell = f'<strong><a href="{ext_url}">{escape(t_name)}</a></strong> <span class="badge badge-dim">Remote Entity</span>{origin_badge}'
                else:
                    t_cell = f'<strong><code>{escape(t_name)}</code></strong> <span class="badge badge-dim">Remote Entity</span>{origin_badge}'

            tables_rows.append(f"""          <tr>
            <td>{t_cell}</td>
            <td><span class="badge {role_class}">{escape(role_label)}</span></td>
            <td><code>{escape(storage)}</code></td>
            <td>{cols_cnt}</td>
            <td>{meas_cnt}</td>
            <td><span class="badge {refresh_badge_class}">{refresh_badge}</span></td>
            <td>{escape(t.get('description', '') or '—')}</td>
          </tr>""")

        tables_rows_html = (
            "\n".join(tables_rows)
            if tables_rows
            else '<tr><td colspan="7"><em>No tables cataloged.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table" id="index-tables-table">
              <thead>
                <tr>
                  <th>Table Name</th>
                  <th>Star Schema Role</th>
                  <th>Storage Mode</th>
                  <th>Columns</th>
                  <th>Measures</th>
                  <th>Refresh Policy</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
{tables_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-tables",
            title=f"Published Data Model Tables ({len(tables)})",
            nav_label=f"Tables ({len(tables)})",
            content=content,
        )

    @staticmethod
    def _build_starcluster_tab_rules(tab_id: str, panel_class: str) -> List[str]:
        """Generates theme-aware pure CSS radio tab rules for starcluster topology panels."""
        return [
            f'#{tab_id}:checked ~ .starcluster-nav-bar label[for="{tab_id}"] {{ background-color: var(--accent); color: #ffffff; }}',
            f'@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) #{tab_id}:checked ~ .starcluster-nav-bar label[for="{tab_id}"] {{ color: #0f172a; font-weight: 700; }} }}',
            f':root[data-theme="dark"] #{tab_id}:checked ~ .starcluster-nav-bar label[for="{tab_id}"], .theme-force-dark #{tab_id}:checked ~ .starcluster-nav-bar label[for="{tab_id}"] {{ color: #0f172a !important; font-weight: 700 !important; }}',
            f'#{tab_id}:checked ~ .starcluster-nav-bar label[for="{tab_id}"] .cluster-badge {{ background-color: rgba(0,0,0,0.15); color: inherit; border-color: transparent; }}',
            f'#{tab_id}:checked ~ .{panel_class} {{ display: block; }}',
        ]

    def _build_diagram_html(
        self, tables: List[Dict[str, Any]], relationships: List[Dict[str, Any]]
    ) -> str:
        diagram_html = ""
        if not self.config.include_relationship_diagrams:
            return ""

        try:
            theme_mode = resolve_html_theme_mode(self.config.html_theme)
            svg_gen = RelationshipSvgGenerator(self.data, config=self.config)
            fact_tables = svg_gen.get_fact_tables()
            util_tables = svg_gen.get_utility_tables()
            util_svg = svg_gen.generate_utility_svg(theme_mode=theme_mode, svg_id_prefix="util") if util_tables else ""
            omit_global = svg_gen.should_omit_global_diagram()
            pref_model = (self.data.get("model_name") if isinstance(self.data, dict) else None) or self.project_name
            fact_slug_map = build_disambiguated_slug_map(fact_tables)

            def _fact_tab_slug(fact_name: str) -> str:
                raw_slug = (
                    resolve_manifest_entity_slug(
                        self.route_manifest,
                        "table",
                        fact_name,
                        preferred_model=pref_model,
                    )
                    or fact_slug_map.get(fact_name)
                    or sanitize_filename(fact_name)
                )
                return raw_slug.lower().replace("_", "-")

            if omit_global:
                global_cnt = svg_gen.get_global_diagram_table_count()
                threshold = self.config.max_global_diagram_tables
                if fact_tables or util_svg:
                    notice_html = (
                        '<div class="global-diagram-omitted-notice" style="padding: 0.85rem 1.1rem; margin-bottom: 1rem; '
                        'border-radius: var(--radius-md); border: 1px solid var(--border-color); '
                        'border-left: 4px solid var(--accent); background: var(--bg-surface-hover); color: var(--text-primary);">'
                        f'<strong>Global Model Overview diagram omitted</strong> ({global_cnt} tables exceed configured threshold of '
                        f'<code>{threshold}</code>; configurable via <code>--max-global-diagram-tables</code>). '
                        'Showing focused <strong>Star Cluster</strong> views below.'
                        '</div>'
                    )
                    tab_rules: List[str] = []
                    radio_inputs: List[str] = []
                    nav_buttons: List[str] = []
                    panels: List[str] = []

                    for f_name in fact_tables:
                        f_slug = _fact_tab_slug(f_name)
                        cluster = svg_gen.extract_star_cluster(f_name)
                        c_dims = len(cluster.get("dimensions", []))
                        c_bridges = len(cluster.get("bridges", []))
                        c_outriggers = len(cluster.get("outriggers", []))
                        c_total = len(cluster.get("tables", set()))
                        checked_attr = " checked" if not radio_inputs else ""

                        tab_rules.extend(
                            self._build_starcluster_tab_rules(f"sc-tab-{f_slug}", f"panel-{f_slug}")
                        )
                        radio_inputs.append(
                            f'<input type="radio" name="starcluster-view" id="sc-tab-{f_slug}" class="starcluster-radio"{checked_attr}>'
                        )
                        nav_buttons.append(
                            f'<label for="sc-tab-{f_slug}" class="starcluster-nav-btn">'
                            f'<span class="icon">{get_svg_star()}</span> {escape(f_name)}'
                            f'<span class="cluster-badge">{c_total} tables</span>'
                            '</label>'
                        )

                        cluster_svg = svg_gen.generate_star_cluster_svg(
                            f_name, theme_mode=theme_mode, svg_id_prefix=f"sc-{f_slug}"
                        )
                        panels.append(
                            f"""          <div class="starcluster-panel panel-{f_slug}">
            <div class="starcluster-meta-bar">
              <span class="starcluster-chip">{get_svg_star(16, 16)} <span class="badge badge-role-fact">FACT</span> <strong>{escape(f_name)}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-dim">DIM</span> <strong>{c_dims}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-bridge">BRIDGE</span> <strong>{c_bridges}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-snowflake">SNOWFLAKE</span> <strong>{c_outriggers}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-outline">TOTAL</span> <strong>{c_total}</strong></span>
            </div>
            <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
              {cluster_svg}
            </div>
          </div>"""
                        )

                    if util_svg:
                        checked_attr = " checked" if not radio_inputs else ""
                        tab_rules.extend(
                            self._build_starcluster_tab_rules("sc-tab-utility", "panel-utility")
                        )
                        radio_inputs.append(
                            f'<input type="radio" name="starcluster-view" id="sc-tab-utility" class="starcluster-radio"{checked_attr}>'
                        )
                        nav_buttons.append(
                            '<label for="sc-tab-utility" class="starcluster-nav-btn">'
                            f'<span class="icon">{get_svg_utility()}</span> Utility &amp; Parameters'
                            f'<span class="cluster-badge">{len(util_tables)} tables</span>'
                            '</label>'
                        )
                        panels.append(
                            f"""          <div class="starcluster-panel panel-utility">
            <div class="starcluster-meta-bar">
              <span class="starcluster-chip">{get_svg_utility(16, 16)} Utility Tables &amp; Parameters: <strong>{len(util_tables)} tables</strong></span>
            </div>
            <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
              {util_svg}
            </div>
          </div>"""
                        )

                    style_block = "<style>\n" + "\n".join(tab_rules) + "\n</style>"
                    radios_block = "\n".join(radio_inputs)
                    nav_block = '          <div class="starcluster-nav-bar">\n' + "\n".join(f"            {btn}" for btn in nav_buttons) + "\n          </div>"
                    panels_block = "\n".join(panels)

                    diagram_html = f"""
          <div style="margin-top: 0.5rem;">
            <h4 class="content-card-title">Star Schema Relationship Diagram</h4>
            {notice_html}
            {style_block}
            <div class="starcluster-container">
{radios_block}
{nav_block}
{panels_block}
            </div>
          </div>"""
                else:
                    diagram_html = f"""
          <div style="margin-top: 0.5rem;">
            <h4 class="content-card-title">Star Schema Relationship Diagram</h4>
            <div class="global-diagram-omitted-notice" style="padding: 0.85rem 1.1rem; margin-bottom: 1rem; border-radius: var(--radius-md); border: 1px solid var(--border-color); border-left: 4px solid var(--accent); background: var(--bg-surface-hover); color: var(--text-primary);">
              <strong>Global Model Overview diagram omitted</strong> ({global_cnt} tables exceed configured threshold of <code>{threshold}</code>; configurable via <code>--max-global-diagram-tables</code>). No Fact tables were identified for Star Cluster views; focused 1-hop relationship diagrams are available on each individual table page.
            </div>
          </div>"""
            elif len(fact_tables) >= 2 or util_svg:
                # Multi-Tab Topology (Galaxy / Star / Utility) with pure CSS radio selectors (Zero-JS)
                tab_rules = self._build_starcluster_tab_rules("sc-tab-galaxy", "panel-galaxy")
                radio_inputs = [
                    '<input type="radio" name="starcluster-view" id="sc-tab-galaxy" class="starcluster-radio" checked>'
                ]
                primary_label = "Full Galaxy Schema" if len(fact_tables) >= 2 else "Star Schema Topology"
                active_star_tables_cnt = max(1, len(tables) - len(util_tables))
                nav_buttons = [
                    '<label for="sc-tab-galaxy" class="starcluster-nav-btn">'
                    f'<span class="icon">{get_svg_galaxy()}</span> {primary_label}'
                    f'<span class="cluster-badge">{active_star_tables_cnt} tables</span>'
                    '</label>'
                ]

                galaxy_svg = svg_gen.generate_model_svg(theme_mode=theme_mode, svg_id_prefix="galaxy")
                panels = [
                    f"""          <div class="starcluster-panel panel-galaxy">
            <div class="starcluster-meta-bar">
              <span class="starcluster-chip">{get_svg_galaxy(16, 16)} {primary_label}: <strong>{active_star_tables_cnt} tables</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-fact">FACT</span> <strong>{len(fact_tables)}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-outline">RELATIONSHIPS</span> <strong>{len(relationships)}</strong></span>
            </div>
            <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
              {galaxy_svg}
            </div>
          </div>"""
                ]

                if len(fact_tables) >= 2:
                    for f_name in fact_tables:
                        f_slug = _fact_tab_slug(f_name)
                        cluster = svg_gen.extract_star_cluster(f_name)
                        c_dims = len(cluster.get("dimensions", []))
                        c_bridges = len(cluster.get("bridges", []))
                        c_outriggers = len(cluster.get("outriggers", []))
                        c_total = len(cluster.get("tables", set()))

                        tab_rules.extend(
                            self._build_starcluster_tab_rules(f"sc-tab-{f_slug}", f"panel-{f_slug}")
                        )
                        radio_inputs.append(
                            f'<input type="radio" name="starcluster-view" id="sc-tab-{f_slug}" class="starcluster-radio">'
                        )
                        nav_buttons.append(
                            f'<label for="sc-tab-{f_slug}" class="starcluster-nav-btn">'
                            f'<span class="icon">{get_svg_star()}</span> {escape(f_name)}'
                            f'<span class="cluster-badge">{c_total} tables</span>'
                            '</label>'
                        )

                        cluster_svg = svg_gen.generate_star_cluster_svg(
                            f_name, theme_mode=theme_mode, svg_id_prefix=f"sc-{f_slug}"
                        )
                        panels.append(
                            f"""          <div class="starcluster-panel panel-{f_slug}">
            <div class="starcluster-meta-bar">
              <span class="starcluster-chip">{get_svg_star(16, 16)} <span class="badge badge-role-fact">FACT</span> <strong>{escape(f_name)}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-dim">DIM</span> <strong>{c_dims}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-bridge">BRIDGE</span> <strong>{c_bridges}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-role-snowflake">SNOWFLAKE</span> <strong>{c_outriggers}</strong></span>
              <span class="starcluster-chip"><span class="badge badge-outline">TOTAL</span> <strong>{c_total}</strong></span>
            </div>
            <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
              {cluster_svg}
            </div>
          </div>"""
                        )

                if util_svg:
                    tab_rules.extend(
                        self._build_starcluster_tab_rules("sc-tab-utility", "panel-utility")
                    )
                    radio_inputs.append(
                        '<input type="radio" name="starcluster-view" id="sc-tab-utility" class="starcluster-radio">'
                    )
                    nav_buttons.append(
                        '<label for="sc-tab-utility" class="starcluster-nav-btn">'
                        f'<span class="icon">{get_svg_utility()}</span> Utility &amp; Parameters'
                        f'<span class="cluster-badge">{len(util_tables)} tables</span>'
                        '</label>'
                    )
                    panels.append(
                        f"""          <div class="starcluster-panel panel-utility">
            <div class="starcluster-meta-bar">
              <span class="starcluster-chip">{get_svg_utility(16, 16)} Utility Tables &amp; Parameters: <strong>{len(util_tables)} tables</strong></span>
            </div>
            <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
              {util_svg}
            </div>
          </div>"""
                    )

                style_block = "<style>\n" + "\n".join(tab_rules) + "\n</style>"
                radios_block = "\n".join(radio_inputs)
                nav_block = '          <div class="starcluster-nav-bar">\n' + "\n".join(f"            {btn}" for btn in nav_buttons) + "\n          </div>"
                panels_block = "\n".join(panels)

                diagram_html = f"""
          <div style="margin-top: 0.5rem;">
            <h4 class="content-card-title">Star Schema Relationship Diagram</h4>
            <p style="color: var(--text-muted); margin-bottom: 1rem;">
              Select a view tab below to inspect dimensional topologies or isolated utility and parameter entities.
            </p>
            {style_block}
            <div class="starcluster-container">
{radios_block}
{nav_block}
{panels_block}
            </div>
          </div>"""
            else:
                svg_code = svg_gen.generate_model_svg(theme_mode=theme_mode)
                if svg_code:
                    diagram_html = f"""
          <div style="margin-top: 0.5rem;">
            <h4 class="content-card-title">Star Schema Relationship Diagram</h4>
            <p style="color: var(--text-muted); margin-bottom: 1rem;">
              Visual entity relationship topology and role partitions across the semantic model.
            </p>
            <div class="diagram-wrapper" style="overflow-x: auto; padding: 0.5rem 0;">
              {svg_code}
            </div>
          </div>"""
        except Exception:
            pass
        return diagram_html

    def _section_star_schema_diagram(
        self, tables: List[Dict[str, Any]], relationships: List[Dict[str, Any]]
    ) -> Optional[DocSection]:
        if not self.config.include_relationship_diagrams:
            return None
        diagram_html = self._build_diagram_html(tables, relationships)
        if not diagram_html:
            return None
        return DocSection(
            section_id="tab-architecture-diagram",
            title="Star Schema Diagram",
            nav_label="Diagram",
            title_html="",
            content=diagram_html.strip(),
        )

    def _section_relationship_table(
        self, tables: List[Dict[str, Any]], relationships: List[Dict[str, Any]]
    ) -> Optional[DocSection]:
        relationships = filter_local_scope_relationships(
            relationships,
            self.data.get("tables", []) or tables,
            self.config,
        )
        rel_rows = []
        for r in relationships:
            from_str = f"{r.get('from_table')}[{r.get('from_column')}]"
            to_str = f"{r.get('to_table')}[{r.get('to_column')}]"
            card = r.get("cardinality") or "1:N"
            cross_dir = r.get("cross_filtering_behavior") or "Single"
            status = "Active" if r.get("is_active", True) else "Inactive"
            status_class = "badge-status-active" if status == "Active" else "badge-status-inactive"
            rel_rows.append(f"""          <tr>
            <td><code>{escape(from_str)}</code></td>
            <td><code>{escape(to_str)}</code></td>
            <td><span class="badge badge-dim">{escape(card)}</span></td>
            <td>{escape(cross_dir)}</td>
            <td><span class="badge {status_class}">{status}</span></td>
          </tr>""")

        rel_rows_html = (
            "\n".join(rel_rows)
            if rel_rows
            else '<tr><td colspan="5"><em>No active relationships defined in model.</em></td></tr>'
        )
        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            The semantic model contains <strong>{len(tables)}</strong> tables interconnected via 
            <strong>{len(relationships)}</strong> logical relationships.
          </p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>From (Many Side)</th>
                  <th>To (One Side)</th>
                  <th>Cardinality</th>
                  <th>Cross-Filtering</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
{rel_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-relationships",
            title=f"Relationships ({len(relationships)})",
            nav_label=f"Relationships ({len(relationships)})",
            title_html=f"Model Relationships ({len(relationships)})",
            content=content,
        )

    def _section_star_schema_and_diagram(
        self, tables: List[Dict[str, Any]], relationships: List[Dict[str, Any]]
    ) -> Optional[DocSection]:
        rel_rows = []
        for r in relationships:
            from_str = f"{r.get('from_table')}[{r.get('from_column')}]"
            to_str = f"{r.get('to_table')}[{r.get('to_column')}]"
            card = r.get("cardinality") or "1:N"
            cross_dir = r.get("cross_filtering_behavior") or "Single"
            status = "Active" if r.get("is_active", True) else "Inactive"
            status_class = "badge-status-active" if status == "Active" else "badge-status-inactive"
            rel_rows.append(f"""          <tr>
            <td><code>{escape(from_str)}</code></td>
            <td><code>{escape(to_str)}</code></td>
            <td><span class="badge badge-dim">{escape(card)}</span></td>
            <td>{escape(cross_dir)}</td>
            <td><span class="badge {status_class}">{status}</span></td>
          </tr>""")

        diagram_html = self._build_diagram_html(tables, relationships)
        star_rel_rows_html = (
            "\n".join(rel_rows)
            if rel_rows
            else '<tr><td colspan="5"><em>No active relationships defined in model.</em></td></tr>'
        )

        content = f"""        <div class="content-card">
          <h3 class="content-card-title">Star Schema &amp; Topological Summary</h3>
          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            The semantic model contains <strong>{len(tables)}</strong> tables interconnected via 
            <strong>{len(relationships)}</strong> logical relationships.
          </p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>From (Many Side)</th>
                  <th>To (One Side)</th>
                  <th>Cardinality</th>
                  <th>Cross-Filtering</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
{star_rel_rows_html}
              </tbody>
            </table>
          </div>{diagram_html}
        </div>"""
        return DocSection(
            section_id="tab-architecture",
            title="Star Schema and Diagram",
            nav_label="Star Schema & Diagram",
            content=content,
        )

    def _section_power_query(self, expr_list: List[Dict[str, Any]]) -> Optional[DocSection]:
        if not (self.config.include_etl and expr_list):
            return None

        param_list = [
            e for e in expr_list
            if e.get("expression_kind") == "parameter"
            or "IsParameterQuery" in e.get("full_m_expression", "")
            or "IsParameterQueryRequired" in e.get("full_m_expression", "")
        ]
        etl_list = [e for e in expr_list if e not in param_list]

        content_cards = []

        # 1. Dedicated Block: Power Query Parameters
        if param_list:
            param_rows = []
            for p in sorted(param_list, key=lambda x: x.get("query_name", "")):
                p_name = p.get("query_name") or "Parameter"
                p_url = self.link_resolver.resolve_expression_url(p_name, model_scoped=True)
                p_val = p.get("parameter_value") or ""
                p_type = p.get("parameter_type") or "Any"
                p_req = "Yes" if p.get("parameter_required") else "No"
                req_badge = f'<span class="badge badge-accent">{p_req}</span>' if p_req == "Yes" else f'<span class="badge badge-dim">{p_req}</span>'

                # Downstream impact
                impacted = []
                for dt in p.get("downstream_tables", []):
                    dt_url = self.link_resolver.resolve_table_url(dt, model_scoped=True)
                    if dt_url:
                        impacted.append(f'<a href="{dt_url}"><code>{escape(dt)}</code></a>')
                    else:
                        impacted.append(f'<code>{escape(dt)}</code>')
                for dq in p.get("downstream_queries", []):
                    dq_url = self.link_resolver.resolve_expression_url(dq, model_scoped=True)
                    if dq_url:
                        impacted.append(f'<a href="{dq_url}"><code>{escape(dq)}</code></a>')
                    else:
                        impacted.append(f'<code>{escape(dq)}</code>')
                impact_str = ", ".join(impacted) or "<em>None (Unused)</em>"

                val_display = f"<code>{escape(p_val)}</code>" if p_val else "<em>(Dynamic / Secret)</em>"
                p_cell = f'<strong><a href="{p_url}">{escape(p_name)}</a></strong>' if p_url else f'<strong><code>{escape(p_name)}</code></strong>'

                param_rows.append(f"""          <tr>
            <td>{p_cell}</td>
            <td>{val_display}</td>
            <td><span class="badge badge-dim">{escape(p_type)}</span></td>
            <td>{req_badge}</td>
            <td>{impact_str}</td>
          </tr>""")

            content_cards.append(f"""        <div class="content-card" style="margin-bottom: 1.5rem;">
          <h3 class="content-card-title">Query Parameters M ({len(param_list)})</h3>
          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            Configurable environment and deployment parameters governing connections, endpoints, and query filters.
          </p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Parameter Name</th>
                  <th>Current Value</th>
                  <th>Data Type</th>
                  <th>Required</th>
                  <th>Consuming Queries &amp; Tables</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(param_rows)}
              </tbody>
            </table>
          </div>
        </div>""")

        # 2. Block: Shared ETL & Staging Queries
        if etl_list:
            etl_rows = []
            for e in sorted(etl_list, key=lambda x: x.get("query_name", "")):
                q_name = e.get("query_name") or "Expression"
                e_url = self.link_resolver.resolve_expression_url(q_name, model_scoped=True)
                target_t = e.get("target_table") or "—"
                steps_cnt = len(e.get("steps", []))

                b_cls, b_lbl, _ = get_expression_badge_info(e)
                role_badge = f'<span class="badge {b_cls}">{escape(b_lbl)}</span>'

                deps_links = []
                for dep in e.get("direct_dependencies", []):
                    d_url = self.link_resolver.resolve_expression_url(dep, model_scoped=True)
                    if d_url:
                        deps_links.append(f'<a href="{d_url}"><code>{escape(dep)}</code></a>')
                    else:
                        deps_links.append(f'<code>{escape(dep)}</code>')
                deps_str = ", ".join(deps_links) or "—"
                q_cell = f'<strong><a href="{e_url}">{escape(q_name)}</a></strong>' if e_url else f'<strong><code>{escape(q_name)}</code></strong>'

                etl_rows.append(f"""          <tr>
            <td>{q_cell}</td>
            <td>{role_badge}</td>
            <td>{escape(target_t)}</td>
            <td>{deps_str}</td>
            <td>{steps_cnt}</td>
          </tr>""")

            content_cards.append(f"""        <div class="content-card">
          <h3 class="content-card-title">Dataflow Queries ({len(etl_list)})</h3>
          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            Power Query M data transformations, custom functions, and staging pipelines.
          </p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Query Name</th>
                  <th>Pipeline Role</th>
                  <th>Target Table</th>
                  <th>Direct Dependencies</th>
                  <th>Steps</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(etl_rows)}
              </tbody>
            </table>
          </div>
        </div>""")

        total_cnt = len(expr_list)
        if not content_cards:
            return None
        return DocSection(
            section_id="tab-expressions",
            title=f"Dataflow ({total_cnt})",
            nav_label=f"Dataflow ({total_cnt})",
            content="\n".join(content_cards),
            wrap_card=False,
        )

    def _section_udf_functions(self, funcs: List[Dict[str, Any]]) -> Optional[DocSection]:
        if not funcs:
            return None

        udf_cards = []
        known_udfs = get_known_udf_names(self.data)
        for fn in sorted(funcs, key=lambda x: x.get("name", "")):
            f_name = fn.get("name") or "Function"
            f_url = self.link_resolver.resolve_function_url(f_name, model_scoped=True)
            ret_type = fn.get("return_type") or "Variant"
            params = fn.get("parameters", [])
            desc = (fn.get("description") or "").strip()

            sig_parts = []
            param_rows = []
            for p in params:
                p_name = p.get("name", "param")
                p_type = p.get("data_type", "Variant")
                p_opt = p.get("is_optional", False)
                p_desc = p.get("description", "") or "—"
                opt_str = "Optional" if p_opt else "Required"
                sig_parts.append(f"{p_name}: {p_type}" + ("?" if p_opt else ""))
                param_rows.append(f"""                <tr>
                  <td><code>{escape(p_name)}</code></td>
                  <td><code>{escape(p_type)}</code></td>
                  <td><span class="badge badge-dim">{opt_str}</span></td>
                  <td>{escape(p_desc)}</td>
                </tr>""")

            sig_str = f"({', '.join(sig_parts)})"
            body = fn.get("expression") or fn.get("body") or ""
            formatted_dax = format_dax(
                body,
                name=f_name,
                entity_type="function",
                parameters_signature=sig_str,
                known_udfs=known_udfs,
            ) if body else "-- No DAX body provided"

            params_html = f"""            <div style="margin-top: 0.75rem; margin-bottom: 0.75rem;">
              <div class="spec-group-title">Parameters ({len(params)})</div>
              <div class="table-responsive">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>Parameter Name</th>
                      <th>Data Type</th>
                      <th>Requirement</th>
                      <th>Description</th>
                    </tr>
                  </thead>
                  <tbody>
{chr(10).join(param_rows)}
                  </tbody>
                </table>
              </div>
            </div>""" if param_rows else '<p style="color: var(--text-muted); font-size: 0.85rem; margin: 0.5rem 0;"><em>Parameters: No input parameters required.</em></p>'

            fn_title_html = (
                f'<a href="{f_url}"><strong><code>{escape(f_name)}{escape(sig_str)}</code></strong></a>'
                if f_url
                else f'<strong><code>{escape(f_name)}{escape(sig_str)}</code></strong>'
            )
            fn_desc_html = (
                f'<p class="calc-col-desc">{escape(desc)}</p>'
                if desc
                else '<p class="calc-col-desc" style="color: var(--text-muted);"><em>No description provided.</em></p>'
            )
            udf_cards.append(f"""          <div class="calc-col-card" style="margin-bottom: 1.25rem;">
            <div class="calc-col-header">
              <div class="calc-col-title-group">
                <span class="calc-col-name">{fn_title_html}</span>
                <span class="badge badge-type">Returns: {escape(ret_type)}</span>
              </div>
            </div>
            {fn_desc_html}
{params_html}
            <div class="code-container">
              <div class="code-header">
                <span>DAX Function Definition</span>
              </div>
              <pre><code>{escape(formatted_dax)}</code></pre>
            </div>
          </div>""")

        content = f"""          <p style="color: var(--text-muted); margin-bottom: 1rem;">
            User-Defined DAX Functions (UDFs) encapsulating reusable business logic across the semantic model.
          </p>
{chr(10).join(udf_cards)}"""
        return DocSection(
            section_id="tab-functions",
            title=f"UDF Functions ({len(funcs)})",
            nav_label=f"UDF Functions ({len(funcs)})",
            content=content,
        )

    def _section_measures(self, measures: List[Dict[str, Any]]) -> Optional[DocSection]:
        measures_rows = []
        for m in sorted(measures, key=lambda x: (x.get("table", ""), x.get("name", ""))):
            m_name = m.get("name", "Measure")
            m_tbl = m.get("table", "Model")
            depth = m.get("calculation_depth", 0)

            is_inh_m = bool(m.get("is_inherited") or m.get("is_external_measure"))
            target_tbl = next((t for t in self.data.get("tables", []) if t.get("name") == m_tbl), None)
            is_pub_m = self.config.is_measure_published(m)
            m_ctx = (
                resolve_remote_measure_context(
                    m,
                    m_name,
                    m_tbl,
                    target_tbl,
                    model_data=self.data,
                    config=self.config,
                    route_manifest=self.route_manifest,
                )
                if (is_inh_m or not is_pub_m)
                else None
            )
            m_origin_badge = (
                f' <span class="badge badge-dim">Origin: [{escape(m_ctx["remote_measure_name"])}]</span>'
                if (m_ctx and m_ctx.get("is_renamed"))
                else ""
            )
            if not is_pub_m:
                ext_m_url = resolve_remote_measure_url(
                    m,
                    m_name,
                    m_tbl,
                    target_tbl,
                    self.data,
                    self.config,
                    WS_REL_ROOT_FROM_INDEX,
                    self.config.html_ext_suffix,
                    route_manifest=self.route_manifest,
                    from_doc_path=self.link_resolver.current_doc_path,
                    remote_context=m_ctx,
                )
                if ext_m_url:
                    m_cell = f'<strong><a href="{ext_m_url}">[{escape(m_name)}]</a></strong> <span class="badge badge-dim">Remote Measure</span>{m_origin_badge}'
                else:
                    m_cell = f'<strong>[{escape(m_name)}]</strong> <span class="badge badge-dim">Remote Measure</span>{m_origin_badge}'
            else:
                m_url = self.link_resolver.resolve_measure_url(m_tbl, m_name, model_scoped=True)
                if m_url:
                    m_cell = f'<strong><a href="{m_url}">[{escape(m_name)}]</a></strong>{m_origin_badge}'
                else:
                    m_cell = f'<strong>[{escape(m_name)}]</strong>{m_origin_badge}'

            tbl_pub = self.config.is_table_published(target_tbl) if target_tbl else True
            t_inh_ctx = (
                resolve_remote_table_context(target_tbl, m_tbl, self.data, route_manifest=self.route_manifest)
                if (target_tbl and (target_tbl.get("is_inherited") or target_tbl.get("source_type") == "InheritedEntity"))
                else None
            )
            t_origin_badge = (
                f' <span class="badge badge-dim">Origin: {escape(t_inh_ctx["remote_table_name"])}</span>'
                if (t_inh_ctx and t_inh_ctx["is_renamed"])
                else ""
            )
            if tbl_pub:
                tbl_url = self.link_resolver.resolve_table_url(m_tbl, model_scoped=True)
                if tbl_url:
                    tbl_cell = f'<a href="{tbl_url}">{escape(m_tbl)}</a>{t_origin_badge}'
                else:
                    tbl_cell = f'<code>{escape(m_tbl)}</code>{t_origin_badge}'
            else:
                ext_tbl_url = resolve_remote_table_url(
                    target_tbl,
                    m_tbl,
                    self.data,
                    self.config,
                    WS_REL_ROOT_FROM_INDEX,
                    self.config.html_ext_suffix,
                    route_manifest=self.route_manifest,
                    from_doc_path=self.link_resolver.current_doc_path,
                )
                if ext_tbl_url:
                    tbl_cell = f'<a href="{ext_tbl_url}">{escape(m_tbl)}</a> <span class="badge badge-dim">Remote Entity</span>{t_origin_badge}'
                else:
                    tbl_cell = f'<code>{escape(m_tbl)}</code> <span class="badge badge-dim">Remote Entity</span>{t_origin_badge}'

            measures_rows.append(f"""          <tr>
            <td>{m_cell}</td>
            <td>{tbl_cell}</td>
            <td><span class="badge badge-dim">Depth {depth}</span></td>
            <td>{escape(m.get('display_folder', '') or '—')}</td>
            <td><code>{escape(m.get('format_string', '') or '—')}</code></td>
            <td>{escape(m.get('description', '') or '—')}</td>
          </tr>""")

        measures_rows_html = (
            "\n".join(measures_rows)
            if measures_rows
            else '<tr><td colspan="6"><em>No measures cataloged.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table" id="index-measures-table">
              <thead>
                <tr>
                  <th>Measure Name</th>
                  <th>Host Table</th>
                  <th>Calculation Depth</th>
                  <th>Display Folder</th>
                  <th>Format String</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
{measures_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-measures",
            title=f"Measures ({len(measures)})",
            nav_label=f"Measures ({len(measures)})",
            content=content,
        )

    def _section_consuming_reports(self) -> Optional[DocSection]:
        bound_reports_info = list(self.data.get("bound_reports_info") or [])

        if bound_reports_info:
            rep_rows = []
            for rep in bound_reports_info:
                r_name = rep.get("name", "Report")
                r_fmt = rep.get("format", "PBIR")
                r_pages = rep.get("pages_count", 0)
                r_url = rep.get("html_url")
                is_direct = rep.get("is_direct", True)
                via = rep.get("via_model")
                if is_direct:
                    binding_badge = '<span class="badge badge-status-active">Direct</span>'
                else:
                    binding_badge = f'<span class="badge badge-dim" title="Connected via {escape(via)}">via {escape(via)}</span>' if via else '<span class="badge badge-dim">Indirect</span>'
                name_cell = (
                    f'<strong><a href="{r_url}">{escape(r_name)}</a></strong>'
                    if r_url
                    else f'<strong>{escape(r_name)}</strong>'
                )
                rep_rows.append(f"""          <tr>
            <td>{name_cell}</td>
            <td><span class="badge badge-type">{escape(r_fmt)}</span></td>
            <td>{binding_badge}</td>
            <td>{r_pages} pages</td>
          </tr>""")

            content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Report Name</th>
                  <th>Format</th>
                  <th>Binding</th>
                  <th>Pages</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(rep_rows)}
              </tbody>
            </table>
          </div>"""
            return DocSection(
                section_id="tab-reports",
                title=f"Consuming Reports ({len(bound_reports_info)})",
                nav_label=f"Consuming Reports ({len(bound_reports_info)})",
                content=content,
            )

        if self.report and self.report.pages and self.config.include_reports:
            rep_name = getattr(self.report, "report_name", None) or getattr(self.report, "name", None) or self.project_name
            pages_rows = []
            for p in self.report.pages:
                p_url = self.link_resolver.resolve_report_page_url(rep_name, p.display_name)
                p_cell = f'<strong><a href="{p_url}">{escape(p.display_name)}</a></strong>' if p_url else f'<strong>{escape(p.display_name)}</strong>'
                v_cnt = len([v for v in p.visuals if v.is_dynamic])
                pages_rows.append(f"""          <tr>
            <td>{p_cell}</td>
            <td>#{p.page_number}</td>
            <td><code>{p.width}x{p.height}</code></td>
            <td>{v_cnt} dynamic visuals</td>
            <td><span class="badge badge-dim">{'Hidden' if p.is_hidden else 'Visible'}</span></td>
          </tr>""")

            content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Report Page</th>
                  <th>Order</th>
                  <th>Dimensions</th>
                  <th>Visuals</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(pages_rows)}
              </tbody>
            </table>
          </div>"""
            return DocSection(
                section_id="tab-reports",
                title=f"Consuming Reports ({len(pages_rows)})",
                nav_label=f"Consuming Reports ({len(pages_rows)})",
                title_html=f"Consuming Reports &amp; Interactive Pages ({len(pages_rows)})",
                content=content,
            )

        content = '<p style="color: var(--text-muted);"><em>No consuming reports bound to this semantic model in the scanned workspace.</em></p>'
        return DocSection(
            section_id="tab-reports",
            title="Consuming Reports (0)",
            nav_label="Consuming Reports (0)",
            content=content,
        )

    def _section_details(self, tables: List[Dict[str, Any]]) -> Optional[DocSection]:
        source_format = self.data.get("source_format", "TMDL")
        compat_level = self.data.get("compatibility_level") or 1600
        culture = self.data.get("culture") or "en-US"
        ds_version = self.data.get("default_power_bi_data_source_version")
        discourage_implicit = self.data.get("discourage_implicit_measures")
        sq_culture = self.data.get("source_query_culture")
        perspectives = self.data.get("perspectives") or []
        cultures = self.data.get("cultures") or []
        calc_tables = [t for t in tables if t.get("is_calculated")]
        inherited_tables = [t for t in tables if t.get("is_inherited")]
        excluded_cnt = self.data.get("excluded_tables_count", 0)

        rows = [
            f'              <tr><td><strong>Source Format</strong></td><td><code>{escape(source_format)}</code></td></tr>',
            f'              <tr><td><strong>Compatibility Level</strong></td><td><code>{escape(compat_level)}</code></td></tr>',
            f'              <tr><td><strong>Culture</strong></td><td><code>{escape(culture)}</code></td></tr>',
        ]
        if discourage_implicit is not None:
            disc_label = "Yes" if discourage_implicit else "No"
            rows.append(
                f'              <tr><td><strong>Discourage Implicit Measures</strong></td><td><code>{disc_label}</code></td></tr>'
            )
        if sq_culture:
            rows.append(
                f'              <tr><td><strong>Source Query Culture</strong></td><td><code>{escape(sq_culture)}</code></td></tr>'
            )
        if ds_version:
            rows.append(
                f'              <tr><td><strong>Data Source Version</strong></td><td><code>{escape(ds_version)}</code></td></tr>'
            )
        rows.extend([
            f'              <tr><td><strong>Calculated Tables (DAX)</strong></td><td>{len(calc_tables)}</td></tr>',
            f'              <tr><td><strong>Inherited Tables (Composite/DirectQuery)</strong></td><td>{len(inherited_tables)}</td></tr>',
            f'              <tr><td><strong>Excluded Technical/AutoDate Tables</strong></td><td>{excluded_cnt}</td></tr>',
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
                persp_items.append(f"<code>{escape(p_name)}</code> ({counts_str})")
            persp_html = ", ".join(persp_items)
            rows.append(
                f'              <tr><td><strong>Perspectives</strong></td><td>{persp_html}</td></tr>'
            )
        if cultures:
            cult_items = []
            for c in cultures:
                c_name = c.get("name", "")
                tr_cnt = c.get("translations_count", 0)
                cult_items.append(f"<code>{escape(c_name)}</code> ({tr_cnt} translations)")
            cult_html = ", ".join(cult_items)
            rows.append(
                f'              <tr><td><strong>Cultures</strong></td><td>{cult_html}</td></tr>'
            )

        rows_html = "\n".join(rows)
        content = f"""          <table class="data-table">
            <tbody>
{rows_html}
            </tbody>
          </table>"""
        return DocSection(
            section_id="tab-details",
            title="Details",
            nav_label="Details",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining model architecture tiers, relationship states, and dataset indicators.</p>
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
                  <td>Star Schema Tier</td>
                  <td>Central business entity containing quantitative metrics, transactional events, or numeric performance measures.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-dim">Dim</span></td>
                  <td>Star Schema Tier</td>
                  <td>Conformed analytical dimension providing contextual slicing, filtering attributes, and business hierarchies.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-snowflake">Snow</span></td>
                  <td>Star Schema Tier</td>
                  <td>Snowflaked secondary dimension (outrigger) extending another dimension via normalized reference keys.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-bridge">Bridge</span></td>
                  <td>Star Schema Tier</td>
                  <td>Intermediate junction table resolving Many-to-Many relationships or complex multi-parent hierarchies.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-date">Date</span></td>
                  <td>Star Schema Tier</td>
                  <td>Dedicated calendar / date dimension supporting time intelligence calculations and period-over-period comparisons.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-calcgroup">CalcGroup</span></td>
                  <td>Star Schema Tier</td>
                  <td>Calculation Group table dynamically altering measure evaluation context through DAX calculation items.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-role-utility">Utility</span></td>
                  <td>Star Schema Tier</td>
                  <td>Disconnected parameter, DAX calculation helper, or configuration table with no active data model relationships.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Tags & Badges Legend",
            nav_label="Legend",
            title_html="Semantic Model Badges &amp; Tags Legend",
            content=content,
        )
