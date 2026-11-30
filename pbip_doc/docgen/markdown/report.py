"""
Markdown Report Overview & Workspace Index Builders.

Owns: WorkspaceIndexDocBuilder, ReportDocBuilder.
Inputs: WorkspaceScanResult, DiscoveredReport, optional DiscoveredModel, DocGenConfig, RouteManifest, PublicationScope.
Outputs: Dual-purpose Markdown documents with YAML frontmatter for workspace catalog (README.md) and report overviews (reports/<Report>/README.md).
Depends on: docgen.config, docgen.link_resolver, docgen.route_manifest, docgen.report_summary, docgen.section_engine, docgen.utils, codebase_scanner.
"""

from pathlib import Path
from typing import Optional

from ..config import DocGenConfig
from ..link_resolver import PublicationScope
from ..route_manifest import RouteManifest
from ..report_summary import get_published_workspace_summary, resolve_report_models_and_pages
from ..section_engine import DocSection, assemble_markdown_document
from ..utils import sanitize_filename, clean_project_name, format_yaml_frontmatter
from ...codebase_scanner import WorkspaceScanResult, DiscoveredModel, DiscoveredReport


class WorkspaceIndexDocBuilder:
    """Builds Markdown master workspace catalog (README.md)."""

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

    def build_markdown(self) -> str:
        """Builds Markdown master workspace catalog (README.md)."""
        scan_result = self.scan_result
        lines = []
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
        total_pages = summary["total_pages"]

        lines.append(f"# {workspace_name} - Workspace Documentation Catalog\n")
        lines.append(f"> Unified inventory and cross-artifact lineage for workspace `{workspace_name}`.\n")

        # KPI Summary Table (aligned with active RouteManifest)
        lines.append("## Workspace Overview\n")
        lines.append("| Metric | Count | Details |")
        lines.append("| --- | --- | --- |")
        lines.append(f"| **Repository Projects** | `{len(folders)}` | Logical directories / subfolders in codebase |")
        lines.append(f"| **Semantic Models** | `{len(pub_model_items)}` | Tabular datasets |")
        lines.append(f"| **Reports & Dashboards** | `{len(pub_report_items)}` | PBIR / Legacy presentation items |")
        lines.append(f"| **Physical Tables** | `{total_tables}` | Tables across all local models |")
        lines.append(f"| **Business Measures** | `{total_measures}` | DAX calculations |")
        lines.append(f"| **Report Pages** | `{total_pages}` | Visual canvas dashboards |\n")

        # Directory Structure & Projects Table
        lines.append("## Repository Directory Structure & Projects\n")
        lines.append("| Project Directory | ETL & Data Pipeline | Semantic Models | Reports & Dashboards |")
        lines.append("| --- | --- | --- | --- |")
        for f_key, f_data in folders.items():
            dir_display = f"**`{f_data['folder_path'] or '(Root)'}`**"
            m_links = []
            for m in f_data["models"]:
                m_target = manifest.resolve_model(m.name)
                if m_target and not m_target.is_external:
                    m_links.append(f"[{m.name}]({m_target.get_url('README.md', is_html=False)})")
                else:
                    m_links.append(f"**{m.name}**")
            r_links = []
            for r in f_data["reports"]:
                r_target = manifest.resolve_report(r.name)
                if r_target:
                    r_links.append(f"[{r.name}]({r_target.get_url('README.md', is_html=False)})")
                else:
                    r_links.append(f"**{r.name}**")
            m_str = ", ".join(m_links) if m_links else "—"
            r_str = ", ".join(r_links) if r_links else "—"

            etl_links = []
            for m in f_data["models"]:
                etl_target = manifest.resolve_etl_index(m.name)
                if etl_target:
                    etl_links.append(f"[{m.name}]({etl_target.get_url('README.md', is_html=False)})")
            etl_str = ", ".join(etl_links) if etl_links else "—"

            lines.append(f"| {dir_display} | {etl_str} | {m_str} | {r_str} |")
        lines.append("")

        # Semantic Models Dependency & Upstream Lineage (Dual-Engine Parity)
        if pub_model_items:
            model_deps = scan_result.get_model_dependencies()
            lines.append("## Semantic Models Dependency & Upstream Lineage\n")
            lines.append("| Semantic Model | Upstream Source Models | Published Tables | Business Measures | Downstream Reports |")
            lines.append("| --- | --- | :---: | :---: | --- |")
            for m_id, model in pub_model_items:
                scoped_cfg = self.config.get_scoped_config(model.artifact_id)
                t_cnt = len(model.get_published_tables(scoped_cfg))
                m_cnt = len(model.get_published_measures(scoped_cfg))
                up_deps = model_deps.get(m_id, set())
                up_links = []
                for up in sorted(up_deps):
                    up_model = scan_result.get_model(up)
                    if up_model:
                        up_target = manifest.resolve_model(up_model.name)
                        if up_target and not up_target.is_external:
                            up_links.append(f"[{up_model.name}]({up_target.get_url('README.md', is_html=False)}) *(Local Model)*")
                        else:
                            up_links.append(f"**{up_model.name}** *(Local Model)*")
                    else:
                        up_links.append(f"`{up}` *(External Source)*")
                up_str = ", ".join(up_links) if up_links else "Root / Local Store"

                down_reps = scan_result.get_downstream_reports(m_id)
                rep_links = []
                for r_info in down_reps:
                    rep = r_info.get("report")
                    if rep:
                        rep_badge = "" if r_info.get("is_direct", True) else " *(Transitive)*"
                        r_target = manifest.resolve_report(rep.name)
                        if r_target:
                            rep_links.append(f"[{rep.name}]({r_target.get_url('README.md', is_html=False)}){rep_badge}")
                        else:
                            rep_links.append(f"**{rep.name}**{rep_badge}")
                rep_str = ", ".join(rep_links) if rep_links else "—"
                m_target = manifest.resolve_model(model.name)
                m_link = f"[{model.name}]({m_target.get_url('README.md', is_html=False)})" if (m_target and not m_target.is_external) else f"**{model.name}**"
                lines.append(f"| **{m_link}** | {up_str} | {t_cnt} | {m_cnt} | {rep_str} |")
            lines.append("")

        # Semantic Models Inventory (Model - rendered second)
        if pub_model_items:
            lines.append("## Semantic Models Inventory\n")
            lines.append("| Model Name | Format | Project Directory | Tables | Measures | Dependent Reports |")
            lines.append("| --- | --- | --- | :---: | :---: | --- |")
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
                        r_url = r_target.get_url("README.md", is_html=False)
                        if item["is_direct"]:
                            rep_links.append(f"[{rep.name}]({r_url})")
                        else:
                            rep_links.append(f"[{rep.name}]({r_url}) *(via {item['via_model']})*")
                    else:
                        if item["is_direct"]:
                            rep_links.append(f"**{rep.name}**")
                        else:
                            rep_links.append(f"**{rep.name}** *(via {item['via_model']})*")
                reps_str = ", ".join(rep_links) if rep_links else "—"
                m_target = manifest.resolve_model(model.name)
                m_link = f"[{model.name}]({m_target.get_url('README.md', is_html=False)})" if (m_target and not m_target.is_external) else f"**{model.name}**"
                lines.append(f"| **{m_link}** | `{model.model_format}` | `{m_dir}` | {t_cnt} | {m_cnt} | {reps_str} |")
            lines.append("")

        # Reports & Dashboards Inventory (Report - rendered third)
        if pub_report_items:
            lines.append("## Reports & Dashboards Inventory\n")
            lines.append("| Report Name | Format | Project Directory | Pages | Bound Semantic Model |")
            lines.append("| --- | --- | --- | :---: | --- |")
            for r_id, report in pub_report_items:
                bound_m = scan_result.get_bound_model_for_report(r_id)
                r_parent = Path(report.rel_path).parent
                r_dir = str(r_parent).replace("\\", "/")
                if r_dir in (".", ""):
                    r_dir = "(Root)"

                bm_target = manifest.resolve_model(bound_m.name) if bound_m else None
                if bound_m and bm_target and not bm_target.is_external:
                    m_cell = f"[{bound_m.name}]({bm_target.get_url('README.md', is_html=False)})"
                elif bound_m:
                    m_cell = f"**{bound_m.name}**"
                elif report.bound_model_name:
                    m_cell = f"`{report.bound_model_name}` *(Remote)*"
                else:
                    m_cell = "None"

                r_target = manifest.resolve_report(report.name)
                r_link = f"[{report.name}]({r_target.get_url('README.md', is_html=False)})" if r_target else f"**{report.name}**"
                lines.append(f"| **{r_link}** | `{report.report_format}` | `{r_dir}` | {len(report.page_names)} | {m_cell} |")
            lines.append("")

        body = "\n".join(lines) + "\n"
        if self.config.include_yaml_frontmatter:
            frontmatter_str = self._build_frontmatter(
                workspace_name=workspace_name,
                models_count=len(pub_model_items),
                reports_count=len(pub_report_items),
                tables_count=total_tables,
                measures_count=total_measures,
                pages_count=total_pages,
            )
            return f"{frontmatter_str.strip()}\n\n{body}"
        return body

    def _build_frontmatter(
        self,
        workspace_name: str,
        models_count: int,
        reports_count: int,
        tables_count: int,
        measures_count: int,
        pages_count: int,
    ) -> str:
        """Constructs YAML frontmatter for workspace-level RAG indexing and cataloging."""
        frontmatter = {
            "title": f"{workspace_name} - Workspace Documentation Catalog",
            "doc_type": "workspace_catalog",
            "workspace_name": workspace_name,
            "models_count": models_count,
            "reports_count": reports_count,
            "tables_count": tables_count,
            "measures_count": measures_count,
            "pages_count": pages_count,
            "tags": [
                "workspace",
                "catalog",
                "pbip",
                sanitize_filename(workspace_name),
            ],
        }
        return format_yaml_frontmatter(frontmatter)


class ReportDocBuilder:
    """Builds Markdown overview for an individual report (reports/<ReportName>/README.md)."""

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

    def build_markdown(self) -> str:
        """Builds Markdown overview for an individual report (reports/<ReportName>/README.md)."""
        report = self.report
        manifest = self.route_manifest
        page_models_map, all_report_models, page_visual_counts, page_visibility_map = resolve_report_models_and_pages(
            report,
            self.scan_result,
            self.bound_model,
            manifest,
            config=self.config,
        )
        total_dyn_visuals = sum(page_visual_counts.values())

        header_block = "\n".join([
            f"# Report: {report.name}",
            "",
            f"**Artifact Type**: `Report` | **Format**: `{report.report_format}` | "
            f"**Total Pages**: `{len(report.page_names)}` | **Dynamic Visuals**: `{total_dyn_visuals}` | "
            f"**Referenced Models**: `{len(all_report_models)}`",
        ])

        # 1. Description
        desc_sec = DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            content="\n".join([
                "## Description",
                "",
                f"> Power BI presentation and visual analytics catalog for report `{report.name}`. "
                "Documents canvas pages, layout structure, and underlying semantic model bindings (including composite model references).",
            ]),
        )

        # 2. Pages (with referenced models per page)
        pages_lines = ["## Report Canvas Pages", ""]
        r_prefix = manifest.get_report_base_prefix(report.name) or f"reports/{sanitize_filename(report.name)}"
        from_rep_md = f"{r_prefix}/README.md"
        pages_lines.extend([
            "| # | Page Name | Referenced Models | Visibility | Dynamic Visuals | Visuals Catalog |",
            "| --- | --- | --- | :---: | :---: | --- |",
        ])
        for idx, p_name in enumerate(report.page_names, start=1):
            p_mods = page_models_map.get(p_name, [])
            mod_links = []
            for pm in p_mods:
                if pm.get("md_url"):
                    mod_links.append(f"[{pm['name']}]({pm['md_url']})")
                else:
                    mod_links.append(f"`{pm['name']}`")
            mods_str = ", ".join(mod_links) if mod_links else "—"
            v_cnt = page_visual_counts.get(p_name, 0)
            is_hidden = page_visibility_map.get(p_name, False)
            vis_str = "Hidden" if is_hidden else "Visible"
            p_target = manifest.resolve_report_page(report.name, p_name)
            if p_target:
                p_url = p_target.get_url(from_rep_md, is_html=False)
                vis_cat_cell = f"[View Page Visuals & Metrics]({p_url})"
            else:
                vis_cat_cell = "—"
            pages_lines.append(
                f"| {idx} | **{p_name}** | {mods_str} | {vis_str} | `{v_cnt}` | {vis_cat_cell} |"
            )

        pages_sec = DocSection(
            section_id="tab-pages",
            title=f"Pages ({len(report.page_names)})",
            nav_label=f"Pages ({len(report.page_names)})",
            content="\n".join(pages_lines),
        )

        # 3. Models List (Report Identity & Dataset Binding)
        models_lines = [
            "## Models List (Report Identity & Dataset Binding)",
            "",
            "| Semantic Model | Format | Binding Role & Scope | Tables | Measures | Documentation |",
            "| --- | --- | --- | :---: | :---: | --- |",
        ]
        if all_report_models:
            for rm in all_report_models:
                if rm.get("md_url"):
                    m_name_cell = f"**[{rm['name']}]({rm['md_url']})**"
                    doc_cell = f"[Open Model Catalog]({rm['md_url']})"
                elif rm.get("is_local"):
                    m_name_cell = f"**`{rm['name']}`**"
                    doc_cell = "*Catalog not published*"
                else:
                    m_name_cell = f"**`{rm['name']}`**"
                    doc_cell = "*Remote / External*"
                models_lines.append(
                    f"| {m_name_cell} | `{rm['format']}` | {rm['scope']} | `{rm['tables_count']}` | `{rm['measures_count']}` | {doc_cell} |"
                )
        else:
            models_lines.append("| *Standalone / Unknown* | — | Standalone Report | — | — | — |")

        models_sec = DocSection(
            section_id="tab-models",
            title=f"Models List ({len(all_report_models)})",
            nav_label=f"Models List ({len(all_report_models)})",
            content="\n".join(models_lines),
        )

        workspace_name = (
            clean_project_name(self.scan_result.root_path.name)
            if self.scan_result and getattr(self.scan_result, "root_path", None)
            else "PBIP"
        )
        pbip_project = clean_project_name(self.config.project_name or report.name)
        frontmatter_str = (
            self._build_frontmatter(
                workspace_name=workspace_name,
                pbip_project=pbip_project,
                pages_count=len(report.page_names),
                visuals_count=total_dyn_visuals,
                referenced_models_count=len(all_report_models),
            )
            if self.config.include_yaml_frontmatter
            else None
        )

        return assemble_markdown_document(frontmatter_str, header_block, [desc_sec, pages_sec, models_sec])

    def _build_frontmatter(
        self,
        workspace_name: str,
        pbip_project: str,
        pages_count: int,
        visuals_count: int,
        referenced_models_count: int,
    ) -> str:
        """Constructs YAML frontmatter for report-level RAG indexing and cataloging."""
        report = self.report
        tags = [
            "report",
            "catalog",
            "pbip",
            sanitize_filename(workspace_name),
            sanitize_filename(pbip_project),
            sanitize_filename(report.name),
        ]
        if report.report_format:
            tags.append(sanitize_filename(report.report_format))

        frontmatter = {
            "title": f"Report: {report.name}",
            "doc_type": "report_catalog",
            "workspace_name": workspace_name,
            "pbip_project": pbip_project,
            "format": report.report_format,
            "pages_count": pages_count,
            "visuals_count": visuals_count,
            "referenced_models_count": referenced_models_count,
            "tags": tags,
        }
        return format_yaml_frontmatter(frontmatter)
