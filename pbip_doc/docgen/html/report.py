"""
HTML Report Overview & Workspace Index Builders.

Owns: HtmlWorkspaceIndexBuilder, HtmlReportBuilder.
Inputs: WorkspaceScanResult, DiscoveredReport, optional DiscoveredModel, DocGenConfig, RouteManifest, PublicationScope.
Outputs: Section-driven HTML body fragments for workspace catalog (index.html) and report overviews (reports/<Report>/index.html).
Depends on: docgen.config, docgen.link_resolver, docgen.route_manifest, docgen.report_summary, docgen.section_engine, docgen.layout_engine, docgen.utils, docgen.html.common, codebase_scanner.
"""

from pathlib import Path
from typing import Optional

from ..config import DocGenConfig
from ..link_resolver import PublicationScope
from ..route_manifest import RouteManifest
from ..section_engine import DocSection, assemble_html_document
from ..layout_engine import render_document_html
from ..utils import sanitize_filename, clean_project_name
from ..report_summary import get_published_workspace_summary, resolve_report_models_and_pages
from .common import (
    escape,
    get_svg_dataflow,
    get_svg_datamodel,
    get_svg_report,
)
from ...codebase_scanner import WorkspaceScanResult, DiscoveredModel, DiscoveredReport


class HtmlWorkspaceIndexBuilder:
    """Builds HTML master workspace dashboard content (index.html)."""

    def __init__(
        self,
        scan_result: WorkspaceScanResult,
        config: Optional[DocGenConfig] = None,
        route_manifest: Optional[RouteManifest] = None,
        publication_scope: Optional[PublicationScope] = None,
    ):
        self.scan_result = scan_result
        self.config = config or DocGenConfig()
        self.publication_scope = publication_scope or PublicationScope.from_config(self.config)
        self.route_manifest = route_manifest or RouteManifest.build(
            scan_result=self.scan_result,
            scope=self.publication_scope,
            config=self.config,
            is_workspace=True,
        )

    def build_html(self) -> str:
        """Builds HTML master workspace dashboard content (index.html)."""
        scan_result = self.scan_result
        workspace_name = clean_project_name(scan_result.root_path.name)
        summary = get_published_workspace_summary(
            scan_result,
            config=self.config,
            scope=self.publication_scope,
            route_manifest=self.route_manifest,
        )
        manifest: RouteManifest = summary["manifest"]
        folders = summary["folders"]
        pub_model_items = summary["pub_model_items"]
        pub_report_items = summary["pub_report_items"]
        total_tables = summary["total_tables"]
        total_measures = summary["total_measures"]

        # Header Hero
        header_html = f"""      <div class="wiki-header">
        <div class="wiki-title-group">
          <div class="wiki-title-row">
            <h1 class="wiki-title">{escape(workspace_name)}</h1>
          </div>
          <p class="wiki-subtitle">Unified inventory and cross-artifact lineage for workspace semantic models and reports.</p>
        </div>
      </div>"""

        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Repository Projects</div>
          <div class="kpi-value">{len(folders)}</div>
          <div class="kpi-sub">Codebase Folders</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Semantic Models</div>
          <div class="kpi-value">{len(pub_model_items)}</div>
          <div class="kpi-sub">Tabular Data Models</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Reports & Dashboards</div>
          <div class="kpi-value">{len(pub_report_items)}</div>
          <div class="kpi-sub">Presentation Items</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Physical Tables</div>
          <div class="kpi-value">{total_tables}</div>
          <div class="kpi-sub">Across All Datasets</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Business Measures</div>
          <div class="kpi-value">{total_measures}</div>
          <div class="kpi-sub">DAX Calculations</div>
        </div>
      </div>"""

        ext_sfx = self.config.html_ext_suffix
        root_html_path = f"index{ext_sfx}"

        # 1. Projects Section
        proj_rows = []
        for f_key, f_data in folders.items():
            f_dir = f_data["folder_path"] or "(Root)"
            m_links = []
            for m in f_data["models"]:
                m_target = manifest.resolve_model(m.name)
                if m_target and not m_target.is_external:
                    m_url = m_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                    m_links.append(f'<a href="{m_url}"><strong>{escape(m.name)}</strong></a>')
                else:
                    m_links.append(f'<strong>{escape(m.name)}</strong>')
            r_links = []
            for r in f_data["reports"]:
                r_target = manifest.resolve_report(r.name)
                if r_target:
                    r_url = r_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                    r_links.append(f'<a href="{r_url}"><strong>{escape(r.name)}</strong></a>')
                else:
                    r_links.append(f'<strong>{escape(r.name)}</strong>')
            m_html_str = ", ".join(m_links) if m_links else '<span style="color: var(--text-muted);">—</span>'
            r_html_str = ", ".join(r_links) if r_links else '<span style="color: var(--text-muted);">—</span>'

            # Calculate Data Sources & ETL for this project directory via RouteManifest
            etl_links = []
            for m in f_data["models"]:
                etl_target = manifest.resolve_etl_index(m.name)
                if etl_target:
                    df_url = etl_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                    etl_links.append(f'<a href="{df_url}"><strong>{escape(m.name)}</strong></a>')

            etl_html_str = ", ".join(etl_links) if etl_links else '<span style="color: var(--text-muted);">—</span>'

            proj_rows.append(f"""              <tr>
                <td><strong><code>{escape(f_dir)}</code></strong></td>
                <td>{etl_html_str}</td>
                <td>{m_html_str}</td>
                <td>{r_html_str}</td>
              </tr>""")

        proj_hdr_etl_icon = get_svg_dataflow(width=16, height=16, css_class="table-header-icon")
        proj_hdr_model_icon = get_svg_datamodel(width=16, height=16, css_class="table-header-icon")
        proj_hdr_report_icon = get_svg_report(width=16, height=16, css_class="table-header-icon")
        proj_rows_html = "\n".join(proj_rows)
        proj_content = f"""        <div class="content-card">
          <h3 class="content-card-title">Repository Projects & Directory Structure</h3>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>
                    <svg class="project-folder-icon table-header-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align: -2px; margin-right: 5px;"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>
                    Project Directory
                  </th>
                  <th>
                    {proj_hdr_etl_icon}
                    ETL &amp; Data Pipeline
                  </th>
                  <th>
                    {proj_hdr_model_icon}
                    Semantic Models
                  </th>
                  <th>
                    {proj_hdr_report_icon}
                    Reports &amp; Dashboards
                  </th>
                </tr>
              </thead>
              <tbody>
{proj_rows_html}
              </tbody>
            </table>
          </div>
        </div>"""
        projects_sec = DocSection(
            section_id="tab-projects",
            title="Repository Projects & Directory Structure",
            nav_label="Projects",
            content=proj_content,
        )

        # 2. Semantic Models Inventory
        models_sec = None
        if pub_model_items:
            models_rows = []
            for m_id, model in pub_model_items:
                scoped_cfg = self.config.get_scoped_config(model.artifact_id)
                m_parent = Path(model.rel_path).parent
                m_dir = str(m_parent).replace("\\", "/")
                if m_dir in (".", ""):
                    m_dir = "(Root)"
                t_cnt = len(model.get_published_tables(scoped_cfg))
                m_cnt = len(model.get_published_measures(scoped_cfg))
                rep_links = []
                downstream = scan_result.get_downstream_reports(model.artifact_id)
                for item in downstream:
                    rep = item["report"]
                    r_target = manifest.resolve_report(rep.name)
                    if r_target:
                        r_url = r_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                        if item["is_direct"]:
                            rep_links.append(f'<a href="{r_url}">{escape(rep.name)}</a>')
                        else:
                            rep_links.append(f'<a href="{r_url}">{escape(rep.name)}</a> <span class="badge badge-dim" style="font-size:0.7rem;" title="Connected via {escape(item["via_model"])}">via {escape(item["via_model"])}</span>')
                    else:
                        if item["is_direct"]:
                            rep_links.append(f'<strong>{escape(rep.name)}</strong>')
                        else:
                            rep_links.append(f'<strong>{escape(rep.name)}</strong> <span class="badge badge-dim" style="font-size:0.7rem;" title="Connected via {escape(item["via_model"])}">via {escape(item["via_model"])}</span>')
                rep_str = ", ".join(rep_links) if rep_links else '<span style="color: var(--text-muted);">—</span>'

                m_target = manifest.resolve_model(model.name)
                if m_target and not m_target.is_external:
                    m_url = m_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                    m_cell = f'<strong><a href="{m_url}">{escape(model.name)}</a></strong>'
                else:
                    m_cell = f'<strong>{escape(model.name)}</strong>'
                models_rows.append(f"""              <tr>
                <td>{m_cell}</td>
                <td><code>{escape(model.model_format)}</code></td>
                <td><code>{escape(m_dir)}</code></td>
                <td>{t_cnt}</td>
                <td>{m_cnt}</td>
                <td>{rep_str}</td>
              </tr>""")

            models_content = f"""        <div class="content-card">
          <h3 class="content-card-title">Semantic Models Inventory</h3>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Model Name</th>
                  <th>Format</th>
                  <th>Project Directory</th>
                  <th>Tables</th>
                  <th>Measures</th>
                  <th>Dependent Reports</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(models_rows)}
              </tbody>
            </table>
          </div>
        </div>"""
            models_sec = DocSection(
                section_id="tab-models",
                title="Semantic Models Inventory",
                nav_label="Semantic Models",
                content=models_content,
            )

        # 3. Reports & Dashboards Inventory
        reports_sec = None
        if pub_report_items:
            reports_rows = []
            for r_id, report in pub_report_items:
                bound_m = scan_result.get_bound_model_for_report(r_id)
                r_parent = Path(report.rel_path).parent
                r_dir = str(r_parent).replace("\\", "/")
                if r_dir in (".", ""):
                    r_dir = "(Root)"

                bm_target = manifest.resolve_model(bound_m.name) if bound_m else None
                if bound_m and bm_target and not bm_target.is_external:
                    bm_url = bm_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                    m_cell = f'<a href="{bm_url}"><strong>{escape(bound_m.name)}</strong></a>'
                elif bound_m:
                    m_cell = f'<strong>{escape(bound_m.name)}</strong>'
                elif report.bound_model_name:
                    m_cell = f'<code>{escape(report.bound_model_name)}</code> <span class="badge badge-dim">Remote</span>'
                else:
                    m_cell = '<span style="color: var(--text-muted);">None</span>'

                r_target = manifest.resolve_report(report.name)
                if r_target:
                    r_url = r_target.get_url(root_html_path, is_html=True, html_extension=ext_sfx)
                    r_cell = f'<strong><a href="{r_url}">{escape(report.name)}</a></strong>'
                else:
                    r_cell = f'<strong>{escape(report.name)}</strong>'
                reports_rows.append(f"""              <tr>
                <td>{r_cell}</td>
                <td><code>{escape(report.report_format)}</code></td>
                <td><code>{escape(r_dir)}</code></td>
                <td>{len(report.page_names)}</td>
                <td>{m_cell}</td>
              </tr>""")

            reports_content = f"""        <div class="content-card">
          <h3 class="content-card-title">Reports & Dashboards Inventory</h3>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Report Name</th>
                  <th>Format</th>
                  <th>Project Directory</th>
                  <th>Pages</th>
                  <th>Bound Semantic Model</th>
                </tr>
              </thead>
              <tbody>
{chr(10).join(reports_rows)}
              </tbody>
            </table>
          </div>
        </div>"""
            reports_sec = DocSection(
                section_id="tab-reports",
                title="Reports & Dashboards Inventory",
                nav_label="Reports",
                content=reports_content,
            )

        sections = [projects_sec]
        if models_sec:
            sections.append(models_sec)
        if reports_sec:
            sections.append(reports_sec)

        return assemble_html_document(header_html, kpis_html, sections)


class HtmlReportBuilder:
    """Builds HTML overview content for an individual report (reports/<ReportName>/index.html)."""

    def __init__(
        self,
        report: DiscoveredReport,
        scan_result: WorkspaceScanResult,
        bound_model: Optional[DiscoveredModel] = None,
        config: Optional[DocGenConfig] = None,
        route_manifest: Optional[RouteManifest] = None,
        publication_scope: Optional[PublicationScope] = None,
    ):
        self.report = report
        self.scan_result = scan_result
        self.bound_model = bound_model
        self.config = config or DocGenConfig()
        self.publication_scope = publication_scope or PublicationScope.from_config(self.config)
        self.route_manifest = route_manifest or RouteManifest.build(
            scan_result=self.scan_result,
            scope=self.publication_scope,
            config=self.config,
            is_workspace=True,
        )

    def build_html(self) -> str:
        """Builds HTML overview content for an individual report (reports/<ReportName>/index.html)."""
        report = self.report
        manifest = self.route_manifest
        scoped_cfg = self.config.get_scoped_config(report.artifact_id)
        page_models_map, all_report_models, page_visual_counts, page_visibility_map = resolve_report_models_and_pages(
            report,
            self.scan_result,
            self.bound_model,
            manifest,
            config=self.config,
        )
        total_dyn_visuals = sum(page_visual_counts.values())

        report_icon = get_svg_report(width=22, height=22, css_class="header-icon-report")
        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>{escape(report.name)}</span>
          <span class="page-title-icon" title="Report">{report_icon}</span>
        </h1>
        <p class="page-subtitle">Power BI Presentation &amp; Visual Analytics Catalog</p>
      </div>"""

        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Report Pages</div>
          <div class="kpi-value">{len(report.page_names)}</div>
          <div class="kpi-sub">Interactive Canvas Views</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Dynamic Visuals</div>
          <div class="kpi-value">{total_dyn_visuals}</div>
          <div class="kpi-sub">Data-Bound Containers</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Semantic Models</div>
          <div class="kpi-value">{len(all_report_models)}</div>
          <div class="kpi-sub">Referenced Tabular Datasets</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Source Format</div>
          <div class="kpi-value" style="font-size: 1.5rem;"><code>{escape(report.report_format)}</code></div>
          <div class="kpi-sub">Report Definition Format</div>
        </div>
      </div>"""

        # 1. Description
        desc_sec = DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=f'<p class="description-text">Power BI presentation and visual analytics catalog for report <strong>{escape(report.name)}</strong>. Documents canvas pages, layout structure, and underlying semantic model bindings (including composite model references).</p>',
        )

        # 2. Pages (with referenced models per page)
        r_prefix = manifest.get_report_base_prefix(report.name) or f"reports/{sanitize_filename(report.name)}"
        from_rep_html = f"{r_prefix}/index{scoped_cfg.html_ext_suffix}"
        page_rows = []
        for idx, p_name in enumerate(report.page_names, start=1):
            p_mods = page_models_map.get(p_name, [])
            mod_links = []
            for pm in p_mods:
                if pm.get("html_url"):
                    mod_links.append(f'<strong><a href="{pm["html_url"]}">{escape(pm["name"])}</a></strong>')
                else:
                    mod_links.append(f'<strong>{escape(pm["name"])}</strong>')
            mods_html = ", ".join(mod_links) if mod_links else '<span style="color: var(--text-muted);">—</span>'
            v_cnt = page_visual_counts.get(p_name, 0)
            is_hidden = page_visibility_map.get(p_name, False)
            vis_badge = '<span class="badge badge-dim">Hidden</span>' if is_hidden else '<span class="badge badge-status-active">Visible</span>'
            p_target = manifest.resolve_report_page(report.name, p_name)
            if p_target:
                p_url = p_target.get_url(from_rep_html, is_html=True, html_extension=scoped_cfg.html_ext_suffix)
                page_name_cell = f'<strong><a href="{p_url}">{escape(p_name)}</a></strong>'
            else:
                page_name_cell = f'<strong>{escape(p_name)}</strong>'
            page_rows.append(f"""                <tr>
                  <td>#{idx}</td>
                  <td>{page_name_cell}</td>
                  <td>{mods_html}</td>
                  <td>{vis_badge}</td>
                  <td>{v_cnt}</td>
                </tr>""")

        page_rows_html = (
            "\n".join(page_rows)
            if page_rows
            else '<tr><td colspan="5"><em>No report pages detected.</em></td></tr>'
        )
        pages_content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Page Display Name</th>
                  <th>Referenced Models</th>
                  <th>Visibility</th>
                  <th>Dynamic Visuals</th>
                </tr>
              </thead>
              <tbody>
{page_rows_html}
              </tbody>
            </table>
          </div>"""

        pages_sec = DocSection(
            section_id="tab-pages",
            title=f"Pages ({len(report.page_names)})",
            nav_label=f"Pages ({len(report.page_names)})",
            title_html=f"Pages &amp; Dashboards Catalog ({len(report.page_names)})",
            content=pages_content,
        )

        # 3. Models List
        model_rows = []
        for rm in all_report_models:
            if rm.get("html_url"):
                m_link = f'<strong><a href="{rm["html_url"]}">{escape(rm["name"])}</a></strong>'
            else:
                m_link = f'<code>{escape(rm["name"])}</code>'
            scope_badge = f'<span class="badge badge-dim">{escape(rm["scope"])}</span>'
            rm_format = escape(rm["format"])
            rm_tables_count = rm["tables_count"]
            rm_measures_count = rm["measures_count"]
            model_rows.append(f"""                <tr>
                  <td>{m_link}</td>
                  <td><code>{rm_format}</code></td>
                  <td>{scope_badge}</td>
                  <td>{rm_tables_count}</td>
                  <td>{rm_measures_count}</td>
                </tr>""")

        model_rows_html = (
            "\n".join(model_rows)
            if model_rows
            else '<tr><td colspan="5"><em>No bound or referenced semantic models detected.</em></td></tr>'
        )
        models_content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Semantic Model</th>
                  <th>Format</th>
                  <th>Binding Role &amp; Scope</th>
                  <th>Tables</th>
                  <th>Measures</th>
                </tr>
              </thead>
              <tbody>
{model_rows_html}
              </tbody>
            </table>
          </div>"""

        models_sec = DocSection(
            section_id="tab-models",
            title=f"Models List ({len(all_report_models)})",
            nav_label=f"Models List ({len(all_report_models)})",
            content=models_content,
        )

        registry = {
            "description": lambda: desc_sec,
            "models": lambda: models_sec,
            "pages": lambda: pages_sec,
            "details": lambda: None,
        }
        return render_document_html("report_overview", header_html, kpis_html, registry, config=scoped_cfg)
