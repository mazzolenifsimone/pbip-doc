"""
HTML Measure Documentation Builder (measures/<table_name>/<measure_name>.html).

Owns: HtmlMeasureBuilder.
Inputs: Measure metadata dict, parent table dict, canonical model dict, DocGenConfig, LinkResolver.
Outputs: Section-driven HTML body with DAX expression, upstream/downstream lineage, and UDF dependencies.
Depends on: docgen.html.common, docgen.markdown.measure, docgen.layout_engine, docgen.link_resolver, docgen.utils, dax_formatter.
"""

from typing import Any, Callable, Dict, Optional

from ..config import DocGenConfig
from ..utils import (
    MODEL_REL_ROOT_FROM_MEASURE,
    WS_REL_ROOT_FROM_MEASURE,
    sanitize_filename,
    get_upstream_measure_ref,
    resolve_remote_table_url,
    resolve_remote_measure_url,
    resolve_remote_measure_context,
)
from .common import escape, _render_udf_dependency_table
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_html
from ..markdown.measure import MeasureDocBuilder
from ...dax_formatter import format_dax


class HtmlMeasureBuilder:
    """Builds individual Measure documentation page (measures/<Table>/<Measure>.html)."""

    def __init__(
        self,
        measure_data: Dict[str, Any],
        full_model: Dict[str, Any],
        config: DocGenConfig,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.doc_builder = MeasureDocBuilder(
            measure_data,
            full_model,
            config,
            project_name=project_name,
            route_manifest=route_manifest,
        )
        self.measure = self.doc_builder.measure
        self.model = self.doc_builder.model
        self.config = self.doc_builder.config
        self.project_name = self.doc_builder.project_name
        self.name = self.doc_builder.name
        self.table = self.doc_builder.table
        self.depth = self.doc_builder.depth
        self.dax = self.doc_builder.dax
        self.format_string = self.doc_builder.format_string
        self.format_string_definition = self.doc_builder.format_string_definition
        self.description = self.doc_builder.description
        self.direct_deps = self.doc_builder.direct_deps
        self.all_upstream = self.doc_builder.all_upstream
        self.downstream = self.doc_builder.downstream
        self.referenced_functions = self.doc_builder.referenced_functions
        self.referenced_cols = self.doc_builder.referenced_cols
        self.referenced_tables = self.doc_builder.referenced_tables
        self.measure_lookup = self.doc_builder.measure_lookup
        self.measure_table_map = self.doc_builder.measure_table_map
        self.table_lookup = self.doc_builder.table_lookup
        self.known_udfs = self.doc_builder.known_udfs
        self.route_manifest = self.doc_builder.route_manifest
        self.link_resolver = LinkResolver.for_entity_builder(
            self.config,
            self.route_manifest,
            "measure",
            self.name,
            f"{self.config.clean_measures_subdir}/{sanitize_filename(self.table)}/{sanitize_filename(self.name)}{self.config.html_ext_suffix}",
            is_html=True,
            model_data=self.model,
            project_name=self.project_name,
            table_name=self.table,
        )

    def _resolve_table_cell_html(
        self,
        table_name: str,
        rel_root: str = MODEL_REL_ROOT_FROM_MEASURE,
        bold: bool = False,
        include_remote_badge: bool = True,
    ) -> str:
        """Resolves HTML link/badge for a local or remote/workspace table from a measure page."""
        target_tbl = self.table_lookup.get(table_name)
        tbl_pub = self.config.is_table_published(target_tbl) if target_tbl else True
        label = f"<strong>{escape(table_name)}</strong>" if bold else escape(table_name)
        if tbl_pub:
            t_link = self.link_resolver.resolve_table_url(table_name, model_scoped=True)
            if t_link:
                return f'<a href="{t_link}">{label}</a>'
            return f"<code>{escape(table_name)}</code>"
        ext_url = resolve_remote_table_url(
            target_tbl,
            table_name,
            self.model,
            self.config,
            WS_REL_ROOT_FROM_MEASURE,
            self.config.html_ext_suffix,
            route_manifest=self.route_manifest,
            from_doc_path=self.link_resolver.current_doc_path,
        )
        badge = ' <span class="badge badge-dim">Remote Entity</span>' if include_remote_badge else ""
        if ext_url:
            return f'<a href="{ext_url}">{label}</a>{badge}'
        return f"<code>{escape(table_name)}</code>{badge}"

    def build_content(self) -> str:
        """Assemble complete HTML content for a Measure following section-driven modular layout."""
        rel_root = MODEL_REL_ROOT_FROM_MEASURE
        host_tbl_kpi_html = self._resolve_table_cell_html(self.table, rel_root, bold=False, include_remote_badge=False)
        host_tbl_spec_html = self._resolve_table_cell_html(self.table, rel_root, bold=True, include_remote_badge=True)

        upstream_m = self.direct_deps
        downstream_m = self.downstream

        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>Measure: [{escape(self.name)}]</span>
          <span class="badge badge-dim">Depth {self.depth}</span>
        </h1>
        <p class="page-subtitle">DAX expression logic, referenced column bindings, and calculation DAG dependencies.</p>
      </div>"""

        model_url = self.link_resolver.resolve_model_overview_url(self.project_name)
        model_kpi_html = f'<a href="{model_url}">{escape(self.project_name)}</a>' if model_url else escape(self.project_name)
        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Model</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{model_kpi_html}</div>
          <div class="kpi-sub">Semantic Model</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Host Table</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{host_tbl_kpi_html}</div>
          <div class="kpi-sub">Container Entity</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Calculation Depth</div>
          <div class="kpi-value">Depth {self.depth}</div>
          <div class="kpi-sub">{len(upstream_m)} Upstream Precedents</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Downstream Impact</div>
          <div class="kpi-value">{len(downstream_m)}</div>
          <div class="kpi-sub">Dependent Measures</div>
        </div>
      </div>"""

        # Exact Measure Section Sequence:
        # 1. Description
        # 2. DAX
        # 3. Referenced Columns
        # 4. Upstream Dependency
        # 5. Downstream Dependents
        # 6. Technical Specifications
        # 7. Semantic Context for AI & RAG
        registry: Dict[str, Callable[[], Any]] = {
            "description": self._section_description,
            "dax_formula": self._section_dax,
            "referenced_columns": lambda: self._section_referenced_columns(rel_root),
            "direct_dependencies": lambda: self._section_upstream_dependency(rel_root),
            "downstream_dependencies": lambda: self._section_downstream_dependents(rel_root),
            "details": lambda: self._section_technical_specifications(host_tbl_spec_html),
            "rag": self._section_rag_context,
            "rag_context": self._section_rag_context,
            "badge_legend": self._section_badge_legend,
        }
        return render_document_html("measure", header_html, kpis_html, registry, config=self.config)

    def _section_description(self) -> Optional[DocSection]:
        desc_html = (
            f'<p class="description-text">{escape(self.description)}</p>'
            if self.description
            else '<p class="description-text description-empty"><em>No description provided in the data model.</em></p>'
        )
        extra_notes = []
        if self.measure.get("is_inherited") or self.measure.get("is_external_measure"):
            host_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == self.table), None)
            ctx = resolve_remote_measure_context(
                self.measure,
                self.name,
                self.table,
                host_tbl,
                model_data=self.model,
                config=self.config,
                route_manifest=self.route_manifest,
            )
            ext_url = resolve_remote_measure_url(
                self.measure,
                self.name,
                self.table,
                host_tbl,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_MEASURE,
                self.config.html_ext_suffix,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
                remote_context=ctx,
            )
            origin_badge = (
                f' <span class="badge badge-dim">Origin: [{escape(ctx["remote_measure_name"])}]</span>'
                if ctx.get("is_renamed")
                else ""
            )
            via_badge = (
                f' <span class="badge badge-dim">via {escape(ctx["via_model"])}</span>'
                if ctx.get("via_model")
                else ""
            )
            if ext_url:
                extra_notes.append(
                    f'<p style="margin-top: 0.75rem; color: var(--text-muted);"><strong>External Measure</strong>: Declared via <code>EXTERNALMEASURE(...)</code> pointing to upstream measure <a href="{ext_url}"><strong>[{escape(self.name)}]</strong></a>{via_badge}{origin_badge}.</p>'
                )
            else:
                extra_notes.append(
                    f'<p style="margin-top: 0.75rem; color: var(--text-muted);"><strong>External Measure</strong>: Declared via <code>EXTERNALMEASURE(...)</code> pointing to an upstream semantic model{via_badge}{origin_badge}.</p>'
                )
        extra_html = f"\n          {chr(10).join(extra_notes)}" if extra_notes else ""
        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=f"{desc_html}{extra_html}",
        )

    def _section_dax(self) -> Optional[DocSection]:
        dax = self.dax
        formatted_dax = format_dax(
            dax,
            name=self.name,
            entity_type="measure",
            table_name=self.table,
            known_udfs=self.known_udfs,
        ) if dax else "-- No DAX expression provided"

        content = f"""          <div class="code-container">
            <div class="code-header">
              <span>DAX Formula</span>
            </div>
            <pre><code id="measure-dax-code">{escape(formatted_dax)}</code></pre>
          </div>"""
        return DocSection(
            section_id="tab-dax",
            title="DAX",
            nav_label="DAX",
            content=content,
        )

    def _section_referenced_columns(self, rel_root: str) -> Optional[DocSection]:
        ref_cols = self.referenced_cols
        col_rows = []
        for c in ref_cols:
            if isinstance(c, dict):
                t_name = c.get("table", self.table)
                c_name = c.get("column", "")
            elif isinstance(c, (list, tuple)) and len(c) > 0 and isinstance(c[0], dict):
                t_name = c[0].get("table", self.table)
                c_name = c[0].get("column", "")
            elif isinstance(c, (list, tuple)) and len(c) >= 2:
                t_name, c_name = str(c[0]), str(c[1])
            elif isinstance(c, str) and "[" in c:
                t_name, c_name = c.split("[", 1)
                c_name = c_name.rstrip("]")
            else:
                t_name, c_name = self.table, str(c)

            t_cell = self._resolve_table_cell_html(t_name, rel_root, bold=False, include_remote_badge=True)

            col_rows.append(f"""          <tr>
            <td>{t_cell}</td>
            <td><code>[{escape(c_name)}]</code></td>
          </tr>""")

        col_rows_html = (
            "\n".join(col_rows)
            if col_rows
            else '<tr><td colspan="2"><em>No physical or calculated columns directly referenced.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Table</th>
                  <th>Column Name</th>
                </tr>
              </thead>
              <tbody>
{col_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-cols",
            title=f"Referenced Columns ({len(ref_cols)})",
            nav_label=f"Referenced Columns ({len(ref_cols)})",
            content=content,
        )

    def _resolve_upstream_measure_meta(self, measure_name: str, rel_root: str) -> Dict[str, Any]:
        """Resolves local vs remote metadata and URLs for an upstream measure using pre-computed provenance (DEV-067)."""
        ref = get_upstream_measure_ref(
            self.measure,
            measure_name,
            self.model,
            measure_lookup=self.measure_lookup,
            table_lookup=self.table_lookup,
        )
        u_m = self.measure_lookup.get(measure_name)
        is_known = bool(ref.get("is_known"))
        local_target_tbl = ref.get("table") or ""
        target_tbl_obj = self.table_lookup.get(local_target_tbl) if local_target_tbl else None
        is_remote = bool(ref.get("is_remote"))
        is_remote_effective = is_known and is_remote and not self.config.include_inherited_entities

        ws_rel_root = WS_REL_ROOT_FROM_MEASURE
        ext_tbl_url = None
        model_url = None
        via_model = None
        remote_measure_name = ref.get("remote_measure_name") or measure_name
        is_renamed_measure = bool(ref.get("is_renamed"))

        if not is_known:
            model_name = self.project_name or self.model.get("model_name") or "Current Model"
            return {
                "u_m": None,
                "is_known": False,
                "target_tbl": "",
                "target_tbl_obj": None,
                "tbl_pub": True,
                "is_remote": False,
                "model_name": model_name,
                "model_url": None,
                "via_model": None,
                "m_url": None,
                "u_tbl_url": None,
                "ext_m_url": None,
                "ext_tbl_url": None,
                "remote_measure_name": measure_name,
                "is_renamed_measure": False,
            }

        if is_remote_effective:
            ctx = resolve_remote_measure_context(
                u_m,
                measure_name,
                local_target_tbl,
                target_tbl_obj,
                model_data=self.model,
                config=self.config,
                route_manifest=self.route_manifest,
            )
            target_tbl = ctx["remote_table_name"]
            inh_model = ctx["inherited_model_name"]
            model_name = ctx["display_model_name"]
            via_model = ctx.get("via_model")
            remote_measure_name = ctx["remote_measure_name"]
            is_renamed_measure = bool(ctx.get("is_renamed"))

            if inh_model:
                model_url = self.link_resolver.resolve_model_overview_url(inh_model)

            # Remote measure host table belongs to the remote model: never link as a local table
            tbl_pub = False
            u_tbl_url = None
            m_url = None

            ext_m_url = resolve_remote_measure_url(
                u_m,
                measure_name,
                local_target_tbl,
                target_tbl_obj,
                self.model,
                self.config,
                ws_rel_root,
                self.config.html_ext_suffix,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
                remote_context=ctx,
            )
            ext_tbl_url = resolve_remote_table_url(
                target_tbl_obj,
                local_target_tbl or target_tbl,
                self.model,
                self.config,
                ws_rel_root,
                self.config.html_ext_suffix,
                fallback_model_name=inh_model,
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
            )
        else:
            target_tbl = local_target_tbl
            model_name = self.project_name or self.model.get("model_name") or "Current Model"
            m_url = (
                self.link_resolver.resolve_measure_url(target_tbl, measure_name, model_scoped=True)
                if target_tbl
                else None
            )
            u_tbl_url = (
                self.link_resolver.resolve_table_url(target_tbl, model_scoped=True)
                if target_tbl
                else None
            )
            tbl_pub = self.config.is_table_published(target_tbl_obj) if target_tbl_obj else bool(u_tbl_url)
            ext_m_url = None
            if not tbl_pub and target_tbl_obj:
                ext_tbl_url = resolve_remote_table_url(
                    target_tbl_obj,
                    target_tbl,
                    self.model,
                    self.config,
                    ws_rel_root,
                    self.config.html_ext_suffix,
                    fallback_model_name=None,
                    route_manifest=self.route_manifest,
                    from_doc_path=self.link_resolver.current_doc_path,
                )

        return {
            "u_m": u_m,
            "is_known": True,
            "target_tbl": target_tbl,
            "target_tbl_obj": target_tbl_obj,
            "tbl_pub": tbl_pub,
            "is_remote": is_remote_effective,
            "model_name": model_name,
            "model_url": model_url,
            "via_model": via_model,
            "m_url": m_url,
            "u_tbl_url": u_tbl_url,
            "ext_m_url": ext_m_url,
            "ext_tbl_url": ext_tbl_url,
            "remote_measure_name": remote_measure_name,
            "is_renamed_measure": is_renamed_measure,
        }

    def _section_upstream_dependency(self, rel_root: str) -> Optional[DocSection]:
        upstream_m = self.direct_deps
        up_rows = []
        for um in upstream_m:
            meta = self._resolve_upstream_measure_meta(um, rel_root)
            target_tbl = meta["target_tbl"]

            if meta["is_remote"]:
                m_origin_badge = (
                    f' <span class="badge badge-dim">Origin: [{escape(meta["remote_measure_name"])}]</span>'
                    if meta.get("is_renamed_measure")
                    else ""
                )
                if meta["ext_m_url"]:
                    m_cell = f'<a href="{meta["ext_m_url"]}">[{escape(um)}]</a> <span class="badge badge-dim">Remote Measure</span>{m_origin_badge}'
                else:
                    m_cell = f'<code>[{escape(um)}]</code> <span class="badge badge-dim">Remote Measure</span>{m_origin_badge}'
                via_badge = (
                    f' <span class="badge badge-dim">via {escape(meta["via_model"])}</span>'
                    if meta.get("via_model")
                    else ""
                )
                if meta.get("model_url"):
                    model_cell = f'<a href="{meta["model_url"]}"><strong>{escape(meta["model_name"])}</strong></a>{via_badge}'
                else:
                    model_cell = f'<span class="badge badge-dim">{escape(meta["model_name"])}</span>{via_badge}'
            else:
                if meta["m_url"]:
                    m_cell = f'<strong><a href="{meta["m_url"]}">[{escape(um)}]</a></strong>'
                else:
                    m_cell = f'<strong>[{escape(um)}]</strong>'
                model_cell = escape(meta["model_name"])

            if not meta.get("is_known", True):
                tbl_cell = "—"
            elif meta["tbl_pub"]:
                if meta["u_tbl_url"]:
                    tbl_cell = f'<a href="{meta["u_tbl_url"]}">{escape(target_tbl)}</a>'
                else:
                    tbl_cell = f'<code>{escape(target_tbl)}</code>' if target_tbl else "—"
            else:
                ext_tbl_url = meta.get("ext_tbl_url")
                if ext_tbl_url:
                    tbl_cell = f'<a href="{ext_tbl_url}">{escape(target_tbl)}</a> <span class="badge badge-dim">Remote Entity</span>'
                else:
                    tbl_cell = f'<code>{escape(target_tbl)}</code> <span class="badge badge-dim">Remote Entity</span>'

            up_rows.append(f"""          <tr>
            <td>{m_cell}</td>
            <td>{tbl_cell}</td>
            <td>{model_cell}</td>
          </tr>""")

        indirect_html = ""
        indirect_deps = [u for u in self.all_upstream if u not in self.direct_deps]
        if indirect_deps:
            ind_items = []
            for ind in indirect_deps:
                meta = self._resolve_upstream_measure_meta(ind, rel_root)
                target_tbl = meta["target_tbl"]
                if meta["is_remote"]:
                    ind_model_url = meta.get("model_url")
                    ind_model_name = escape(meta["model_name"])
                    ind_via_badge = (
                        f' <span class="badge badge-dim">via {escape(meta["via_model"])}</span>'
                        if meta.get("via_model")
                        else ""
                    )
                    ind_model_html = (
                        f'<a href="{ind_model_url}"><strong>{ind_model_name}</strong></a>{ind_via_badge}'
                        if ind_model_url
                        else f'<span class="badge badge-dim">{ind_model_name}</span>{ind_via_badge}'
                    )
                    ind_origin_badge = (
                        f' <span class="badge badge-dim">Origin: [{escape(meta["remote_measure_name"])}]</span>'
                        if meta.get("is_renamed_measure")
                        else ""
                    )
                    if meta["ext_m_url"]:
                        ind_items.append(
                            f'<li><a href="{meta["ext_m_url"]}"><code>[{escape(ind)}]</code></a> ({escape(target_tbl)}) '
                            f'<span class="badge badge-dim">Remote Measure</span>{ind_origin_badge} '
                            f'{ind_model_html}</li>'
                        )
                    else:
                        ind_items.append(
                            f'<li><code>[{escape(ind)}]</code> ({escape(target_tbl)}) '
                            f'<span class="badge badge-dim">Remote Measure</span>{ind_origin_badge} '
                            f'{ind_model_html}</li>'
                        )
                else:
                    if meta["m_url"]:
                        ind_items.append(f'<li><a href="{meta["m_url"]}"><code>[{escape(ind)}]</code></a> ({escape(target_tbl)})</li>')
                    else:
                        ind_items.append(f'<li><code>[{escape(ind)}]</code> ({escape(target_tbl)})</li>')
            indirect_html = f"""
          <div style="margin-top: 1rem;">
            <div class="spec-group-title">Indirect (Transitive) Dependencies ({len(indirect_deps)})</div>
            <ul class="spec-list">
              {chr(10).join(ind_items)}
            </ul>
          </div>"""

        funcs_html = ""
        if self.referenced_functions:
            funcs_table = _render_udf_dependency_table(
                self.referenced_functions, self.model, self.link_resolver, self.project_name
            )
            funcs_html = f"""
          <div style="margin-top: 1rem;">
            <div class="spec-group-title">Referenced DAX UDF Functions ({len(self.referenced_functions)})</div>
            {funcs_table}
          </div>"""

        total_upstream = len(upstream_m) + len(self.referenced_functions)
        up_title_suffix = f"Preceding Measures &amp; Functions in DAG - {total_upstream}" if self.referenced_functions else f"Preceding Measures in DAG - {len(upstream_m)}"
        up_rows_html = (
            "\n".join(up_rows)
            if up_rows
            else '<tr><td colspan="3"><em>Leaf calculation: No upstream measures referenced.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Measure</th>
                  <th>Host Table</th>
                  <th>Data Model</th>
                </tr>
              </thead>
              <tbody>
{up_rows_html}
              </tbody>
            </table>
          </div>{indirect_html}{funcs_html}"""
        return DocSection(
            section_id="tab-upstream",
            title=f"Upstream Dependency ({total_upstream})",
            nav_label=f"Upstream ({total_upstream})",
            title_html=f"Upstream Dependency ({up_title_suffix})",
            content=content,
        )

    def _section_downstream_dependents(self, rel_root: str) -> Optional[DocSection]:
        downstream_m = self.downstream
        down_rows = []
        for dm in downstream_m:
            target_tbl = self.measure_table_map.get(dm, self.table)
            m_url = self.link_resolver.resolve_measure_url(target_tbl, dm, model_scoped=True)
            d_tbl_url = self.link_resolver.resolve_table_url(target_tbl, model_scoped=True)
            m_cell = f'<strong><a href="{m_url}">[{escape(dm)}]</a></strong>' if m_url else f'<strong>[{escape(dm)}]</strong>'
            t_cell = f'<a href="{d_tbl_url}">{escape(target_tbl)}</a>' if d_tbl_url else f'<code>{escape(target_tbl)}</code>'
            down_rows.append(f"""          <tr>
            <td>{m_cell}</td>
            <td>{t_cell}</td>
          </tr>""")

        down_rows_html = (
            "\n".join(down_rows)
            if down_rows
            else '<tr><td colspan="2"><em>Terminal calculation: No other measures depend on this formula.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Measure</th>
                  <th>Host Table</th>
                </tr>
              </thead>
              <tbody>
{down_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-downstream",
            title=f"Downstream Dependents ({len(downstream_m)})",
            nav_label=f"Downstream ({len(downstream_m)})",
            title_html=f"Downstream Dependents (Dependent Measures - {len(downstream_m)})",
            content=content,
        )

    def _section_technical_specifications(self, host_tbl_html: str) -> Optional[DocSection]:
        depth_label = self.doc_builder._get_depth_label()
        if host_tbl_html.startswith("<a ") or host_tbl_html.startswith("<code>"):
            host_cell = host_tbl_html
        else:
            host_cell = f'<a href="{host_tbl_html}"><strong>{escape(self.table)}</strong></a>'
        fmt_def_row = (
            f"\n              <tr><td><strong>Dynamic Format String</strong></td><td><code>{escape(self.format_string_definition)}</code></td></tr>"
            if self.format_string_definition
            else ""
        )
        content = f"""          <table class="data-table">
            <tbody>
              <tr><td><strong>Model Key</strong></td><td><code>{escape(self.measure.get('model_key', f'{self.table}[{self.name}]'))}</code></td></tr>
              <tr><td><strong>Host Table</strong></td><td>{host_cell}</td></tr>
              <tr><td><strong>Calculation Depth</strong></td><td><code>{self.depth}</code> ({escape(depth_label)})</td></tr>
              <tr><td><strong>DAG Hierarchy</strong></td><td>{len(self.direct_deps)} direct upstream / {len(self.downstream)} direct downstream</td></tr>
              <tr><td><strong>Display Folder</strong></td><td>{escape(self.measure.get('display_folder', '') or '—')}</td></tr>
              <tr><td><strong>Format String</strong></td><td><code>{escape(self.measure.get('format_string', '') or '—')}</code></td></tr>{fmt_def_row}
              <tr><td><strong>Hidden in View Mode</strong></td><td>{'Yes' if self.measure.get('is_hidden') else 'No'}</td></tr>
              <tr><td><strong>External Bound (Composite)</strong></td><td>{'Yes' if self.measure.get('is_external_measure') else 'No'}</td></tr>
            </tbody>
          </table>"""
        return DocSection(
            section_id="tab-tech",
            title="Technical Specifications",
            nav_label="Technical Specifications",
            content=content,
        )

    def _section_rag_context(self) -> Optional[DocSection]:
        filter_context_note = "Standard filter context evaluation."
        upper_dax = self.dax.upper()
        if "CALCULATE(" in upper_dax or "CALCULATETABLE(" in upper_dax:
            filter_context_note = "Modifies filter context via <code>CALCULATE</code> / <code>CALCULATETABLE</code>."
        if any(fn in upper_dax for fn in ("ALL(", "ALLEXCEPT(", "ALLSELECTED(", "REMOVEFILTERS(")):
            filter_context_note += " Overrides or clears dimensional filters."
        if any(fn in upper_dax for fn in ("TOTALYTD(", "SAMEPERIODLASTYEAR(", "DATEADD(", "DATESYTD(", "PARALLELPERIOD(")):
            filter_context_note += " Applies Time Intelligence date shifting; requires a contiguous Date Dimension in filter context."
        if "USERELATIONSHIP(" in upper_dax:
            filter_context_note += " Activates an inactive relationship via <code>USERELATIONSHIP</code>."

        content = f"""          <ul class="spec-list">
            <li><strong>Canonical Invocation</strong>: Always reference this measure in DAX queries as <code>[{escape(self.name)}]</code> (do not prefix measure names with table names in DAX).</li>
            <li><strong>Filter Context Behavior</strong>: {filter_context_note}</li>
            <li><strong>Refactoring Risk</strong>: {'High — ' + str(len(self.downstream)) + ' downstream measure(s) depend on this calculation.' if self.downstream else 'Low — Leaf/Terminal metric with 0 downstream measure dependents.'}</li>
          </ul>"""
        return DocSection(
            section_id="tab-rag",
            title="Semantic Context for AI & RAG",
            nav_label="AI & RAG Context",
            title_html="Semantic Context for AI &amp; RAG",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining calculation depth tiers, DAX function roles, and dependency indicators.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 140px;">Tag / Badge</th>
                  <th style="width: 180px;">Category</th>
                  <th>Functional Meaning &amp; Calculation Role</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="badge badge-dim">Depth 0</span></td>
                  <td>Calculation Depth</td>
                  <td>Base atomic measure: directly aggregates physical table columns (e.g. SUM, COUNTROWS) without referencing other measures.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-dim">Depth 1+</span></td>
                  <td>Calculation Depth</td>
                  <td>Composite / Derived metric: evaluates higher-order business logic, ratios, or time intelligence on top of upstream measures.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-accent">Filter Modifier</span></td>
                  <td>DAX Operation</td>
                  <td>Alters the ambient filter context using functions like CALCULATE, KEEPFILTERS, REMOVEFILTERS, or USERELATIONSHIP.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-dim">Leaf Metric</span></td>
                  <td>Impact Assessment</td>
                  <td>Terminal measure with 0 downstream measure dependents; safe for non-breaking local formula refactoring.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Tags & Badges Legend",
            nav_label="Legend",
            title_html="Measure Documentation Badges &amp; Tags Legend",
            content=content,
        )
