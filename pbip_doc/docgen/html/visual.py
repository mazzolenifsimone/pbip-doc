"""
HTML Report Page & Visual Documentation Builder (visuals/<page_name>.html).

Owns: HtmlVisualBuilder.
Inputs: PBIPReportModel, report page metadata, canonical semantic model dict, DocGenConfig, LinkResolver.
Outputs: Section-driven HTML body detailing report pages, visual bindings, filters, and field usage.
Depends on: docgen.html.common, docgen.layout_engine, docgen.link_resolver, docgen.utils, report_schema.
"""

from typing import Any, Callable, Dict, List, Optional

from ..config import DocGenConfig
from ..utils import (
    sanitize_filename,
    get_measure_lookup_map,
    resolve_manifest_rel_doc_path,
    resolve_report_page_slug,
)
from .common import escape
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_html
from ...report_schema import PBIPReportModel


class HtmlVisualBuilder:
    """Builds individual Report Page documentation (visuals/<PageName>.html)."""

    def __init__(
        self,
        page,
        report_model: PBIPReportModel,
        config: DocGenConfig,
        project_name: Optional[str] = None,
        model_tables: Optional[List[Dict[str, Any]]] = None,
        model_measures: Optional[List[Dict[str, Any]]] = None,
        table_url_resolver: Optional[Callable[[str], Optional[str]]] = None,
        measure_url_resolver: Optional[Callable[[str, str], Optional[str]]] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.page = page
        self.report = report_model
        self.config = config
        self.project_name = project_name or "PBIP"
        self.route_manifest = route_manifest
        page_display_name = getattr(page, "display_name", "Page")
        eff_rep_name = getattr(report_model, "report_name", None) or self.project_name
        self.page_slug = resolve_report_page_slug(
            route_manifest,
            page_display_name,
            project_name,
            getattr(report_model, "report_name", None),
            self.project_name,
        )
        if route_manifest is not None and (table_url_resolver is None or measure_url_resolver is None):
            rel_doc_path = (
                resolve_manifest_rel_doc_path(
                    route_manifest,
                    "report_page",
                    page_display_name,
                    report_name=eff_rep_name,
                    is_html=True,
                    html_extension=self.config.html_ext_suffix,
                )
                or f"{self.config.clean_visuals_subdir}/{self.page_slug}{self.config.html_ext_suffix}"
            )
            lr = LinkResolver.for_builder(
                self.config,
                route_manifest,
                rel_doc_path=rel_doc_path,
                is_html=True,
                target_report_name=eff_rep_name,
            )
            if table_url_resolver is None:
                table_url_resolver = lr.resolve_table_url
            if measure_url_resolver is None:
                measure_url_resolver = lambda t, m: lr.resolve_measure_url(t, m)
        self.table_url_resolver = table_url_resolver
        self.measure_url_resolver = measure_url_resolver
        self.model_tables = model_tables or []
        self.model_measures = model_measures or []
        self.table_map = {t.get("name"): t for t in self.model_tables if t.get("name")}
        self.measure_map = get_measure_lookup_map({"measures": self.model_measures})

    def build_content(self) -> str:
        rel_root = ".."
        dynamic_visuals = [v for v in self.page.visuals if v.is_dynamic]

        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>Report Page: {escape(self.page.display_name)}</span>
          <span class="badge badge-dim">#{self.page.page_number}</span>
        </h1>
        <p class="page-subtitle">Interactive visual layout, spatial coordinates, metric evaluations, and canvas filter context.</p>
      </div>"""

        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Page Number</div>
          <div class="kpi-value">#{self.page.page_number}</div>
          <div class="kpi-sub">Sequence in Report</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Visibility</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{'Hidden' if self.page.is_hidden else 'Visible'}</div>
          <div class="kpi-sub">View Mode State</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Dynamic Visuals</div>
          <div class="kpi-value">{len(dynamic_visuals)}</div>
          <div class="kpi-sub">Data-Bound Containers</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Canvas Dimensions</div>
          <div class="kpi-value" style="font-size: 1.5rem;"><code>{self.page.width}x{self.page.height}</code></div>
          <div class="kpi-sub">Pixels (Width x Height)</div>
        </div>
      </div>"""

        registry: Dict[str, Callable[[], Any]] = {
            "description": lambda: self._section_description(dynamic_visuals),
            "filters": lambda: self._section_filters(dynamic_visuals),
            "filter_context": lambda: self._section_filters(dynamic_visuals),
            "visuals": lambda: self._section_visuals(dynamic_visuals, rel_root),
            "spatial_layout": lambda: self._section_spatial_layout(dynamic_visuals),
            "badge_legend": self._section_badge_legend,
        }
        return render_document_html("visual_page", header_html, kpis_html, registry, config=self.config)

    def _section_description(self, dynamic_visuals: List[Any]) -> Optional[DocSection]:
        content = f'<p class="description-text">Presentation and evaluation context specification for report page <strong>{escape(self.page.display_name)}</strong>. It details the complete filter perimeter (report-level and page-level filter pane constraints, interactive canvas slicers, and visual-level filters) and provides spatial-to-metric mappings for <strong>{len(dynamic_visuals)}</strong> dynamic visual elements.</p>'
        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=content,
        )

    def _section_filters(self, dynamic_visuals: List[Any]) -> Optional[DocSection]:
        all_pages_filters_rows = []
        page_filters_rows = []
        slicers_rows = []

        all_pages_filters = (
            dynamic_visuals[0].calculation_context.all_pages_filters
            if dynamic_visuals and dynamic_visuals[0].calculation_context.all_pages_filters
            else getattr(self.report, "report_filters", [])
        )
        for af in all_pages_filters:
            vals = ", ".join(af.applied_values) if af.applied_values else (af.default_value or "All (No filter applied)")
            vals_html = escape(vals)
            if (af.operator == "TopN") and getattr(af, "order_by_measure", None):
                meas_name = af.order_by_measure
                meas_tbl = getattr(af, "order_by_table", None) or "Model"
                m_url = self.measure_url_resolver(meas_tbl, meas_name) if (self.measure_url_resolver and self.config.include_models) else None
                m_link = f'<a href="{m_url}">[{escape(meas_name)}]</a>' if m_url else f'[{escape(meas_name)}]'
                needle = f" by [{meas_name}]"
                if needle in vals:
                    prefix = vals.split(needle)[0]
                    vals_html = f"{escape(prefix)} by {m_link}"
                else:
                    vals_html = f"{escape(vals)} by {m_link}"
            t_url = self.table_url_resolver(af.table) if (self.table_url_resolver and self.config.include_models) else None
            t_cell = f'<a href="{t_url}"><strong>{escape(af.table)}</strong></a>' if t_url else f'<strong>{escape(af.table)}</strong>'
            lock_badge = '<span class="badge badge-filter-locked">Locked</span>' if af.is_locked else '<span class="badge badge-filter-unlocked">Unlocked</span>'
            all_pages_filters_rows.append(f"""          <tr>
            <td>{t_cell}</td>
            <td><code>[{escape(af.field)}]</code></td>
            <td><code>{escape(af.operator or 'Custom')}</code></td>
            <td>{vals_html}</td>
            <td>{lock_badge}</td>
          </tr>""")

        if dynamic_visuals:
            first_v = dynamic_visuals[0]
            first_cc = first_v.calculation_context
            p_filters = first_cc.page_filters or (first_cc.locked_active_filters + first_cc.unlocked_available_filters)
            for pf in p_filters:
                vals = ", ".join(pf.applied_values) if pf.applied_values else (pf.default_value or "All (No filter applied)")
                vals_html = escape(vals)
                if (pf.operator == "TopN") and getattr(pf, "order_by_measure", None):
                    meas_name = pf.order_by_measure
                    meas_tbl = getattr(pf, "order_by_table", None) or "Model"
                    m_url = self.measure_url_resolver(meas_tbl, meas_name) if (self.measure_url_resolver and self.config.include_models) else None
                    m_link = f'<a href="{m_url}">[{escape(meas_name)}]</a>' if m_url else f'[{escape(meas_name)}]'
                    needle = f" by [{meas_name}]"
                    if needle in vals:
                        prefix = vals.split(needle)[0]
                        vals_html = f"{escape(prefix)} by {m_link}"
                    else:
                        vals_html = f"{escape(vals)} by {m_link}"
                op_str = pf.operator or ("In" if pf.applied_values else "—")
                t_url = self.table_url_resolver(pf.table) if (self.table_url_resolver and self.config.include_models) else None
                t_cell = f'<a href="{t_url}"><strong>{escape(pf.table)}</strong></a>' if t_url else f'<strong>{escape(pf.table)}</strong>'
                lock_badge = '<span class="badge badge-filter-locked">Locked</span>' if pf.is_locked else '<span class="badge badge-filter-unlocked">Unlocked</span>'
                page_filters_rows.append(f"""          <tr>
            <td>{t_cell}</td>
            <td><code>[{escape(pf.field)}]</code></td>
            <td><code>{escape(op_str)}</code></td>
            <td>{vals_html}</td>
            <td>{lock_badge}</td>
          </tr>""")

            for sl in first_cc.page_slicers:
                synced_label = '<span class="badge badge-status-active">Yes (Synchronized)</span>' if sl.is_synced_across_pages else '<span class="badge badge-dim">No (Local)</span>'
                t_url = self.table_url_resolver(sl.table) if (self.table_url_resolver and self.config.include_models) else None
                t_lbl = f'<a href="{t_url}">{escape(sl.table)}</a>' if t_url else f'<strong>{escape(sl.table)}</strong>'
                slicers_rows.append(f"""          <tr>
            <td><code>{escape(sl.model_key)}</code></td>
            <td>{t_lbl} ➔ <code>[{escape(sl.field)}]</code></td>
            <td>{escape(sl.default_selection)}</td>
            <td>{synced_label}</td>
          </tr>""")

        all_pages_filters_html = (
            "\n".join(all_pages_filters_rows)
            if all_pages_filters_rows
            else '<tr><td colspan="5"><em>No report-level filters configured in the filter pane.</em></td></tr>'
        )
        page_filters_html = (
            "\n".join(page_filters_rows)
            if page_filters_rows
            else '<tr><td colspan="5"><em>No page-level filters configured in the filter pane.</em></td></tr>'
        )
        slicers_html = (
            "\n".join(slicers_rows)
            if slicers_rows
            else '<tr><td colspan="4"><em>No interactive on-canvas slicers detected.</em></td></tr>'
        )
        content = f"""          <div style="margin-bottom: 1.5rem;">
            <div class="spec-group-title">1. Filter Pane (Report Level)</div>
            <p class="description-text" style="color: var(--text-muted); margin-bottom: 0.75rem; font-size: 0.88rem;">Filters configured in the filter pane applied globally across all report pages. These restrict every visual on this canvas.</p>
            <div class="table-responsive">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Target Table</th>
                    <th>Target Field</th>
                    <th>Operator</th>
                    <th>Applied Values</th>
                    <th>Lock Status</th>
                  </tr>
                </thead>
                <tbody>
{all_pages_filters_html}
                </tbody>
              </table>
            </div>
          </div>

          <div style="margin-bottom: 1.5rem;">
            <div class="spec-group-title">2. Filter Pane (Page Level)</div>
            <p class="description-text" style="color: var(--text-muted); margin-bottom: 0.75rem; font-size: 0.88rem;">Filters configured in the filter pane for this page. These govern the calculation perimeter across all visuals on this canvas.</p>
            <div class="table-responsive">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Target Table</th>
                    <th>Target Field</th>
                    <th>Operator</th>
                    <th>Applied Values / Default</th>
                    <th>Lock Status</th>
                  </tr>
                </thead>
                <tbody>
{page_filters_html}
                </tbody>
              </table>
            </div>
          </div>

          <div>
            <div class="spec-group-title">3. Interactive Filters</div>
            <p class="description-text" style="color: var(--text-muted); margin-bottom: 0.75rem; font-size: 0.88rem;">Interactive on-canvas slicers and synchronized controls available for end-user exploratory filtering on this page.</p>
            <div class="table-responsive">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Slicer Control</th>
                    <th>Target Field</th>
                    <th>Default Selection</th>
                    <th>Synced Across Pages</th>
                  </tr>
                </thead>
                <tbody>
{slicers_html}
                </tbody>
              </table>
            </div>
          </div>"""
        return DocSection(
            section_id="tab-filters",
            title="Report Page Filter Context",
            nav_label="Report Page Filter Context",
            content=content,
        )

    def _section_visuals(self, dynamic_visuals: List[Any], rel_root: str) -> Optional[DocSection]:
        visual_cards = []
        for idx, v in enumerate(dynamic_visuals, start=1):
            title = v.title or f"Visual {idx}"
            cond_badge = ' <span class="badge badge-dim" style="margin-left: 0.5rem;">Conditional Title</span>' if v.is_conditional_title else ""
            s_pos = v.spatial_position
            zone = s_pos.zone if s_pos else "Center"
            indicative_pos = zone.replace("Middle-", "Center-")
            if indicative_pos in ("Center-Center", "Canvas"):
                indicative_pos = "Center"

            calc = v.calculation_context
            metrics_html = []
            metrics_to_render = v.get_effective_evaluated_metrics()

            for m in metrics_to_render:
                m_name = m.field
                clean_m = sanitize_filename(m_name)
                clean_tbl = sanitize_filename(m.table or "Model")
                is_implicit = bool(m.aggregation) or m.field_type in ("IMPLICIT_MEASURE", "COLUMN")

                if not is_implicit and m.field_type == "MEASURE":
                    if self.measure_url_resolver and self.config.include_models:
                        m_url = self.measure_url_resolver(m.table or "Model", m_name)
                    elif self.config.include_models:
                        m_url = f"{rel_root}/{self.config.clean_measures_subdir}/{clean_tbl}/{clean_m}{self.config.html_ext_suffix}"
                    else:
                        m_url = None
                    if m_url:
                        link_html = f'<a href="{m_url}"><strong>[{escape(m_name)}]</strong></a>'
                    else:
                        link_html = f'<strong>[{escape(m_name)}]</strong>'
                    type_badge = ""
                else:
                    if self.table_url_resolver and self.config.include_models:
                        t_url = self.table_url_resolver(m.table or clean_tbl)
                    elif self.config.include_models:
                        t_url = f"{rel_root}/{self.config.clean_tables_subdir}/{clean_tbl}{self.config.html_ext_suffix}"
                    else:
                        t_url = None
                    if t_url:
                        link_html = f'<a href="{t_url}">{escape(m.table or clean_tbl)}</a><code>[{escape(m_name)}]</code>'
                    else:
                        link_html = f'<code>{escape(m.table or clean_tbl)}[{escape(m_name)}]</code>'
                    type_badge = ' <span class="badge badge-type" style="font-size: 0.72rem;">Implicit Measure</span>'
                agg_str = f" ({escape(m.aggregation)})" if m.aggregation else ""
                screen_str = f' <span class="badge badge-dim" style="font-size: 0.72rem;">Screen: "{escape(m.display_name)}"</span>' if m.display_name else ""
                metrics_html.append(f'<li>{link_html}{agg_str}{type_badge} <span style="color: var(--text-muted);">(Role: {escape(m.role)})</span>{screen_str}</li>')

            slicing_html = []
            for s in calc.slicing_coordinates:
                clean_tbl = sanitize_filename(s.table)
                if self.table_url_resolver and self.config.include_models:
                    t_url = self.table_url_resolver(s.table)
                elif self.config.include_models:
                    t_url = f"{rel_root}/{self.config.clean_tables_subdir}/{clean_tbl}{self.config.html_ext_suffix}"
                else:
                    t_url = None
                if t_url:
                    t_link = f'<a href="{t_url}">{escape(s.table)}</a>'
                else:
                    t_link = f'<strong>{escape(s.table)}</strong>'
                screen_str = f' <span class="badge badge-dim" style="font-size: 0.72rem;">Screen: "{escape(s.display_name)}"</span>' if s.display_name else ""
                slicing_html.append(f'<li>{t_link}<code>[{escape(s.field)}]</code> <span style="color: var(--text-muted);">(Role: {escape(s.role)})</span>{screen_str}</li>')

            visual_filters_html = []
            for vf in calc.visual_active_filters:
                clean_tbl = sanitize_filename(vf.table)
                if self.table_url_resolver and self.config.include_models:
                    t_url = self.table_url_resolver(vf.table)
                elif self.config.include_models:
                    t_url = f"{rel_root}/{self.config.clean_tables_subdir}/{clean_tbl}{self.config.html_ext_suffix}"
                else:
                    t_url = None
                t_link = f'<a href="{t_url}"><strong>{escape(vf.table)}</strong></a>' if t_url else f'<strong>{escape(vf.table)}</strong>'
                lock_badge = '<span class="badge badge-filter-locked" style="font-size: 0.72rem;">Locked</span>' if vf.is_locked else '<span class="badge badge-filter-unlocked" style="font-size: 0.72rem;">Unlocked</span>'

                cond_html = escape(vf.condition)
                if (vf.operator == "TopN" or vf.filter_type == "TopN") and getattr(vf, "order_by_measure", None):
                    meas_name = vf.order_by_measure
                    meas_tbl = getattr(vf, "order_by_table", None) or "Model"
                    if self.measure_url_resolver and self.config.include_models:
                        m_url = self.measure_url_resolver(meas_tbl, meas_name)
                    elif self.config.include_models:
                        clean_m_tbl = sanitize_filename(meas_tbl)
                        clean_m = sanitize_filename(meas_name)
                        m_url = f"{rel_root}/{self.config.clean_measures_subdir}/{clean_m_tbl}/{clean_m}{self.config.html_ext_suffix}"
                    else:
                        m_url = None
                    m_link = f'<a href="{m_url}">[{escape(meas_name)}]</a>' if m_url else f'[{escape(meas_name)}]'
                    needle = f" by [{meas_name}]"
                    if needle in vf.condition:
                        prefix = vf.condition.split(needle)[0]
                        cond_html = f"{escape(prefix)} by {m_link}"
                    else:
                        cond_html = f"{escape(vf.condition)} by {m_link}"

                visual_filters_html.append(
                    f'<li>{t_link}<code>[{escape(vf.field)}]</code>: '
                    f'<code class="filter-condition-badge">{cond_html}</code> '
                    f'{lock_badge}</li>'
                )

            svg_url = self.config.resolve_visual_svg_url(self.page.display_name, v.visual_id, page_slug=self.page_slug)
            metrics_list_html = (
                '<ul class="spec-list">' + "\n".join(metrics_html) + "</ul>"
                if metrics_html
                else '<p style="color: var(--text-muted);"><em>No metrics evaluated (slicer or structural visual).</em></p>'
            )
            slicing_list_html = (
                '<ul class="spec-list">' + "\n".join(slicing_html) + "</ul>"
                if slicing_html
                else '<p style="color: var(--text-muted);"><em>No slicing coordinates.</em></p>'
            )
            visual_filters_list_html = (
                '<ul class="spec-list">' + "\n".join(visual_filters_html) + "</ul>"
                if visual_filters_html
                else '<p style="color: var(--text-muted);"><em>No visual-level filters configured.</em></p>'
            )

            visual_cards.append(f"""      <div class="visual-card">
        <div class="visual-card-header">
          <div>
            <strong>#{idx}. {escape(title)}</strong>
            <span class="badge badge-dim" style="margin-left: 0.5rem;">{escape(v.visual_type)}</span>{cond_badge}
          </div>
          <span class="badge badge-type">Position: {escape(indicative_pos)}</span>
        </div>
        <div class="visual-card-body">
          <div class="visual-minimap-col">
            <img src="{svg_url}" class="visual-minimap-img" alt="{escape(title)} Canvas Location">
          </div>
          <div class="visual-specs-col">
            <div>
              <div class="spec-group-title">Evaluated Metrics</div>
              {metrics_list_html}
            </div>
            <div>
              <div class="spec-group-title">Slicing Coordinates</div>
              {slicing_list_html}
            </div>
            <div>
              <div class="spec-group-title">Visual-Level Filters</div>
              {visual_filters_list_html}
            </div>
          </div>
        </div>
      </div>""")

        visual_cards_html = (
            "\n".join(visual_cards)
            if visual_cards
            else '<p style="color: var(--text-muted);"><em>No dynamic data-bound visual containers on this page.</em></p>'
        )
        return DocSection(
            section_id="tab-visuals",
            title=f"Visuals ({len(dynamic_visuals)})",
            nav_label=f"Visuals ({len(dynamic_visuals)})",
            title_html=f"Dynamic Visual Containers ({len(dynamic_visuals)})",
            content=visual_cards_html,
        )

    def _section_spatial_layout(self, dynamic_visuals: List[Any]) -> Optional[DocSection]:
        coords_rows = []
        for idx, v in enumerate(dynamic_visuals, start=1):
            sp = v.spatial_position
            bbox = sp.bounding_box if sp else None
            bx = f"{bbox.x:.0f}" if bbox else "—"
            by = f"{bbox.y:.0f}" if bbox else "—"
            bw = f"{bbox.width:.0f}" if bbox else "—"
            bh = f"{bbox.height:.0f}" if bbox else "—"
            bz = f"{bbox.z}" if bbox else "0"

            coords_rows.append(f"""          <tr>
            <td>#{idx}</td>
            <td><strong>{escape(v.title or f'Visual {idx}')}</strong></td>
            <td><code>{escape(v.visual_id)}</code></td>
            <td><span class="badge badge-type">{escape(v.visual_type)}</span></td>
            <td><code>({bx}, {by})</code></td>
            <td><code>{bw}x{bh}</code></td>
            <td>{bz}</td>
          </tr>""")

        coords_rows_html = (
            "\n".join(coords_rows)
            if coords_rows
            else '<tr><td colspan="7"><em>No visual containers detected.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Visual Title</th>
                  <th>Visual ID</th>
                  <th>Type</th>
                  <th>Position (X, Y)</th>
                  <th>Size (W x H)</th>
                  <th>Z-Index</th>
                </tr>
              </thead>
              <tbody>
{coords_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-tech",
            title="Spatial Layout & Geometry",
            nav_label="Spatial Layout & Geometry",
            title_html="Exact Spatial Coordinates &amp; Container Specifications",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining canvas visual types, panel filter behaviors, and coordinate classifications.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 140px;">Tag / Badge</th>
                  <th style="width: 180px;">Category</th>
                  <th>Functional Meaning &amp; Presentation Behavior</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="badge badge-filter-locked">Locked</span></td>
                  <td>Filter Pane Behavior</td>
                  <td>Enforced business constraint: active filter permanently locked in view mode; cannot be altered or cleared by report consumers.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-filter-unlocked">Unlocked</span></td>
                  <td>Filter Pane Behavior</td>
                  <td>Interactive default filter: pre-filtered on initial load but available for consumer interaction, modification, or clearing.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-accent">TopN</span></td>
                  <td>Filter Pane Behavior</td>
                  <td>Dynamic ranking filter restricting visual data to top or bottom N records based on a specified DAX metric or column.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-dim">Explicit Measure</span></td>
                  <td>Metric Type</td>
                  <td>Centralized DAX formula defined within the semantic model, evaluated dynamically within the visual filter context.</td>
                </tr>
                <tr>
                  <td><span class="badge badge-type">Implicit Measure</span></td>
                  <td>Metric Type</td>
                  <td>Client-side aggregation applied on an unmodeled raw column (e.g. Sum of Amount) directly inside the visual container.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Tags & Badges Legend",
            nav_label="Legend",
            title_html="Report Page Badges &amp; Tags Legend",
            content=content,
        )
