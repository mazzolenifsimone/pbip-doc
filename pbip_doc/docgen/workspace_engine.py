"""
Multi-Artifact Workspace & Codebase Documentation Engine.

Owns: WorkspaceDocGenerator (streaming O(1) multi-artifact Markdown and HTML workspace orchestrator).
Inputs: WorkspaceScanResult, DocGenConfig, optional PublicationScope.
Outputs: Streaming iterators and materialized dicts/directories of workspace Markdown and HTML documentation.
Depends on: docgen.config, docgen.link_resolver, docgen.route_manifest, docgen.utils, docgen.markdown.{engine,report,visual}, docgen.html.{engine,layout,report,visual,assets}, codebase_scanner.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple, Union, Callable, Iterator

from .config import DocGenConfig
from .link_resolver import PublicationScope
from .route_manifest import RouteManifest
from .utils import sanitize_filename, resolve_manifest_rel_doc_path
from .markdown.engine import MarkdownDocGenerator
from .markdown.report import ReportDocBuilder, WorkspaceIndexDocBuilder
from .markdown.visual import PageVisualDocBuilder
from .html.layout import WorkspaceHtmlLayoutBuilder
from .html.assets import STYLE_CSS
from .html.report import HtmlReportBuilder, HtmlWorkspaceIndexBuilder
from .html.visual import HtmlVisualBuilder
from .html.engine import HtmlDocGenerator
from ..codebase_scanner import WorkspaceScanResult, DiscoveredModel, DiscoveredReport


class WorkspaceDocGenerator:
    """
    Main entry point for generating complete multi-artifact workspace documentation
    for both Markdown and HTML portals.
    """

    def __init__(self, config: Optional[DocGenConfig] = None):
        self.config = config or DocGenConfig()
        self._explicit_publication_scope: Optional[PublicationScope] = None
        self.route_manifest: Optional[RouteManifest] = None
        self._manifest_scan_ref: Optional[WorkspaceScanResult] = None
        self._manifest_cache_key: Optional[Tuple[Any, ...]] = None

    def _compute_manifest_cache_key(self, scan_result: WorkspaceScanResult) -> Tuple[Any, ...]:
        scope = self.publication_scope
        scope_sig = (
            scope.include_models,
            scope.include_reports,
            scope.include_etl,
            tuple(sorted(scope.published_models)),
            tuple(sorted(scope.published_reports)),
            tuple(sorted(scope.published_tables)),
            tuple(sorted(scope.published_measures)),
            tuple(sorted(scope.published_functions)),
            tuple(sorted(scope.published_expressions)),
            tuple(sorted(scope.published_report_pages)),
        )
        config_sig = json.dumps(self.config.to_dict(), sort_keys=True, default=str)
        return (id(scan_result), id(self._explicit_publication_scope), scope_sig, id(self.config), config_sig)

    def _build_route_manifest(self, scan_result: WorkspaceScanResult) -> RouteManifest:
        """Builds and caches the deterministic RouteManifest for the current workspace scan, scope, and config."""
        cache_key = self._compute_manifest_cache_key(scan_result)
        manifest = RouteManifest.build(
            scan_result=scan_result,
            scope=self.publication_scope,
            config=self.config,
            is_workspace=True,
        )
        self.route_manifest = manifest
        self._manifest_scan_ref = scan_result
        self._manifest_cache_key = cache_key
        return manifest

    def _get_route_manifest(self, scan_result: WorkspaceScanResult) -> RouteManifest:
        current_key = self._compute_manifest_cache_key(scan_result)
        if (
            self.route_manifest is not None
            and self._manifest_scan_ref is scan_result
            and self._manifest_cache_key == current_key
        ):
            return self.route_manifest
        return self._build_route_manifest(scan_result)

    @property
    def publication_scope(self) -> PublicationScope:
        if self._explicit_publication_scope is not None:
            return self._explicit_publication_scope
        return PublicationScope.from_config(self.config)

    @publication_scope.setter
    def publication_scope(self, scope: Optional[PublicationScope]) -> None:
        self._explicit_publication_scope = scope

    def generate_markdown_documents(self, scan_result: WorkspaceScanResult) -> Iterator[Tuple[str, str]]:
        """
        Single-source-of-truth streaming generator yielding (rel_path, markdown_content)
        tuples across the workspace one document at a time (O(1) RAM).
        """
        manifest = self._build_route_manifest(scan_result)

        # 1. Root Workspace Catalog (README.md)
        ws_index_builder = WorkspaceIndexDocBuilder(
            scan_result,
            config=self.config,
            route_manifest=manifest,
            publication_scope=self.publication_scope,
        )
        yield ("README.md", ws_index_builder.build_markdown())

        # 2. Generate Documentation for each Semantic Model
        if self.publication_scope.is_model_published() or self.publication_scope.is_etl_published():
            for m_id, model in scan_result.models.items():
                scoped_cfg = self.config.get_scoped_config(model.artifact_id)
                is_model_pub = bool(self.publication_scope.is_model_published(model.name) and scoped_cfg.include_models)
                has_etl = manifest.resolve_etl_index(model.name) is not None
                if not is_model_pub and not has_etl:
                    continue
                if not is_model_pub and scoped_cfg.include_models:
                    scoped_cfg.include_models = False
                if not has_etl and scoped_cfg.include_etl:
                    scoped_cfg.include_etl = False
                model_prefix = manifest.get_model_base_prefix(model.name) or f"models/{sanitize_filename(model.name)}"
                pub_t_cnt = len(model.get_published_tables(scoped_cfg))
                pub_m_cnt = len(model.get_published_measures(scoped_cfg))
                print(f"  -> [Markdown] Documenting Semantic Model: '{model.name}' ({pub_t_cnt} tables, {pub_m_cnt} measures)...")
                md_gen = MarkdownDocGenerator(scoped_cfg, route_manifest=manifest)

                # Generate model docs (include downstream reports from knowledge graph; link only when published in manifest)
                from_model_md = f"{model_prefix}/README.md"
                from_model_html = f"{model_prefix}/index{self.config.html_ext_suffix}"
                bound_reports_info = []
                downstream = scan_result.get_downstream_reports(model.artifact_id)
                for item in downstream:
                    rep = item["report"]
                    rep_target = manifest.resolve_report(rep.name)
                    bound_reports_info.append({
                        "name": rep.name,
                        "format": rep.report_format,
                        "pages_count": len(rep.page_names),
                        "md_url": rep_target.get_url(from_model_md, is_html=False) if rep_target else None,
                        "html_url": rep_target.get_url(from_model_html, is_html=True, html_extension=self.config.html_ext_suffix) if rep_target else None,
                        "is_direct": item["is_direct"],
                        "via_model": item["via_model"],
                    })
                model_input = model.model_obj if model.model_obj else model.path
                if model.model_obj:
                    model.model_obj.bound_reports_count = len(bound_reports_info)
                    model.model_obj.bound_reports_info = bound_reports_info

                for rel_file, content in md_gen.generate_documents(model_input, model_name=model.name):
                    # Normalize index to README.md
                    if "/" not in rel_file and "\\" not in rel_file and rel_file.endswith(".md"):
                        yield (f"{model_prefix}/README.md", content)
                    else:
                        yield (f"{model_prefix}/{rel_file}", content)

        # 3. Generate Documentation for each Report
        if self.publication_scope.is_report_published():
            for r_id, report in scan_result.reports.items():
                if manifest.resolve_report(report.name) is None:
                    continue
                report_prefix = manifest.get_report_base_prefix(report.name) or f"reports/{sanitize_filename(report.name)}"
                print(f"  -> [Markdown] Documenting Report: '{report.name}' ({len(report.page_names)} pages)...")
                scoped_cfg = self.config.get_scoped_config(report.artifact_id)
                bound_m = scan_result.get_bound_model_for_report(r_id)
                bound_m_name = bound_m.name if bound_m else report.bound_model_name

                # Report Overview README.md
                rep_doc_builder = ReportDocBuilder(
                    report,
                    scan_result,
                    bound_model=bound_m,
                    config=self.config,
                    route_manifest=manifest,
                    publication_scope=self.publication_scope,
                )
                yield (f"{report_prefix}/README.md", rep_doc_builder.build_markdown())

                # Visual Pages
                if report.report_obj:
                    m_dict = bound_m.model_obj.to_dict() if bound_m and bound_m.model_obj else {}
                    tables_list = m_dict.get("tables", [])
                    measures_list = m_dict.get("measures", [])

                    current_vis_dir = f"{report_prefix}/visuals"
                    t_resolver, m_resolver = self._create_link_resolvers(
                        scan_result=scan_result,
                        report=report,
                        bound_model=bound_m,
                        current_doc_dir=current_vis_dir,
                        ext="md",
                    )

                    for page in report.report_obj.pages:
                        clean_page = sanitize_filename(page.display_name)
                        vis_builder = PageVisualDocBuilder(
                            page=page,
                            report_model=report.report_obj,
                            model_tables=tables_list,
                            model_measures=measures_list,
                            config=scoped_cfg,
                            project_name=report.name,
                            table_url_resolver=t_resolver,
                            measure_url_resolver=m_resolver,
                            route_manifest=manifest,
                        )
                        # Override target dataset name to bound model
                        if bound_m_name:
                            vis_builder.target_dataset_name = bound_m_name

                        p_md = vis_builder.build_markdown()
                        page_md_path = (
                            resolve_manifest_rel_doc_path(
                                manifest,
                                "report_page",
                                page.display_name,
                                report_name=report.name,
                                is_html=False,
                                strip_workspace=False,
                            )
                            or f"{report_prefix}/visuals/{clean_page}.md"
                        )
                        yield (page_md_path, p_md)

                        # SVG maps
                        svg_assets = vis_builder.build_svg_assets()
                        for svg_rel, svg_content in svg_assets.items():
                            yield (f"{report_prefix}/visuals/{svg_rel}", svg_content)

    def generate_markdown_documents_dict(self, scan_result: WorkspaceScanResult) -> Dict[str, str]:
        """Materializes all workspace Markdown documents into an in-memory dictionary."""
        return dict(self.generate_markdown_documents(scan_result))

    def generate_all_markdown_documents(self, scan_result: WorkspaceScanResult) -> Dict[str, str]:
        """
        Generates dictionary of all Markdown documents across the workspace:
        {
          "README.md": workspace_catalog,
          "models/<ModelName>/README.md": model_catalog,
          "models/<ModelName>/tables/<Table>.md": table_doc,
          ...
          "reports/<ReportName>/README.md": report_overview,
          "reports/<ReportName>/visuals/<Page>.md": page_doc,
        }
        """
        return self.generate_markdown_documents_dict(scan_result)

    def generate_html_documents(self, scan_result: WorkspaceScanResult) -> Iterator[Tuple[str, Union[str, bytes]]]:
        """
        Single-source-of-truth streaming generator yielding (rel_path, html_or_asset_content)
        tuples across the workspace one page at a time (O(1) RAM).
        """
        manifest = self._build_route_manifest(scan_result)
        layout = WorkspaceHtmlLayoutBuilder(
            scan_result,
            self.config,
            publication_scope=self.publication_scope,
            route_manifest=manifest,
        )

        # 1. Static Assets (CSS and Logo - 100% Zero-JS)
        yield ("assets/style.css", STYLE_CSS)
        yield (layout.logo_rel_path, layout.logo_content)

        # 2. Master Workspace Catalog
        ws_index_html_builder = HtmlWorkspaceIndexBuilder(
            scan_result,
            config=self.config,
            route_manifest=manifest,
            publication_scope=self.publication_scope,
        )
        index_content = ws_index_html_builder.build_html()
        index_filename = f"index{self.config.html_ext_suffix}"
        yield (
            index_filename,
            layout.wrap_page(
                current_path=index_filename,
                page_title="Workspace Catalog",
                breadcrumbs=[("Workspace", None)],
                content_html=index_content,
            ),
        )

        # 3. Generate HTML for each Semantic Model
        if self.publication_scope.is_model_published() or self.publication_scope.is_etl_published():
            for m_id, model in scan_result.models.items():
                scoped_cfg = self.config.get_scoped_config(model.artifact_id)
                is_model_pub = bool(self.publication_scope.is_model_published(model.name) and scoped_cfg.include_models)
                has_etl = manifest.resolve_etl_index(model.name) is not None
                if not is_model_pub and not has_etl:
                    continue
                if not is_model_pub and scoped_cfg.include_models:
                    scoped_cfg.include_models = False
                if not has_etl and scoped_cfg.include_etl:
                    scoped_cfg.include_etl = False
                model_prefix = manifest.get_model_base_prefix(model.name) or f"models/{sanitize_filename(model.name)}"
                print(f"  -> [HTML] Documenting Semantic Model: '{model.name}'...")
                html_gen = HtmlDocGenerator(scoped_cfg, route_manifest=manifest)

                from_model_md = f"{model_prefix}/README.md"
                from_model_html = f"{model_prefix}/index{self.config.html_ext_suffix}"
                bound_reports_info = []
                downstream = scan_result.get_downstream_reports(model.artifact_id)
                for item in downstream:
                    rep = item["report"]
                    rep_target = manifest.resolve_report(rep.name)
                    bound_reports_info.append({
                        "name": rep.name,
                        "format": rep.report_format,
                        "pages_count": len(rep.page_names),
                        "md_url": rep_target.get_url(from_model_md, is_html=False) if rep_target else None,
                        "html_url": rep_target.get_url(from_model_html, is_html=True, html_extension=self.config.html_ext_suffix) if rep_target else None,
                        "is_direct": item["is_direct"],
                        "via_model": item["via_model"],
                    })
                model_input = model.model_obj if model.model_obj else model.path
                if model.model_obj:
                    model.model_obj.bound_reports_count = len(bound_reports_info)
                    model.model_obj.bound_reports_info = bound_reports_info

                yield from html_gen.generate_documents(
                    model_input,
                    layout_override=layout,
                    base_prefix=model_prefix,
                    model_name=model.name,
                )

        # 4. Generate HTML for each Report
        if self.publication_scope.is_report_published():
            ext_sfx = self.config.html_ext_suffix
            ws_target = manifest.resolve_workspace_index()
            for r_id, report in scan_result.reports.items():
                rep_target = manifest.resolve_report(report.name)
                if rep_target is None:
                    continue
                report_prefix = manifest.get_report_base_prefix(report.name) or f"reports/{sanitize_filename(report.name)}"
                print(f"  -> [HTML] Documenting Report: '{report.name}' ({len(report.page_names)} pages)...")
                scoped_cfg = self.config.get_scoped_config(report.artifact_id)
                bound_m = scan_result.get_bound_model_for_report(r_id)

                # Report Overview
                rep_html_builder = HtmlReportBuilder(
                    report,
                    scan_result,
                    bound_model=bound_m,
                    config=self.config,
                    route_manifest=manifest,
                    publication_scope=self.publication_scope,
                )
                rep_overview_content = rep_html_builder.build_html()
                rep_overview_path = f"{report_prefix}/index{ext_sfx}"
                ws_overview_url = (
                    ws_target.get_url(rep_overview_path, is_html=True, html_extension=ext_sfx)
                    if ws_target is not None
                    else None
                )
                yield (
                    rep_overview_path,
                    layout.wrap_page(
                        current_path=rep_overview_path,
                        page_title=f"{report.name} - Report Overview",
                        breadcrumbs=[("Workspace", ws_overview_url), ("Reports", None), (report.name, None)],
                        content_html=rep_overview_content,
                    ),
                )

                # Visual Pages
                if report.report_obj:
                    m_dict = bound_m.model_obj.to_dict() if bound_m and bound_m.model_obj else {}
                    tables_list = m_dict.get("tables", [])
                    measures_list = m_dict.get("measures", [])

                    current_vis_dir = f"{report_prefix}/visuals"
                    t_resolver, m_resolver = self._create_link_resolvers(
                        scan_result=scan_result,
                        report=report,
                        bound_model=bound_m,
                        current_doc_dir=current_vis_dir,
                        ext=self.config.clean_html_extension,
                    )

                    for page in report.report_obj.pages:
                        clean_page = sanitize_filename(page.display_name)
                        vis_builder = HtmlVisualBuilder(
                            page=page,
                            report_model=report.report_obj,
                            config=scoped_cfg,
                            project_name=report.name,
                            model_tables=tables_list,
                            model_measures=measures_list,
                            table_url_resolver=t_resolver,
                            measure_url_resolver=m_resolver,
                            route_manifest=manifest,
                        )
                        page_content = vis_builder.build_content()
                        page_path = (
                            resolve_manifest_rel_doc_path(
                                manifest,
                                "report_page",
                                page.display_name,
                                report_name=report.name,
                                is_html=True,
                                html_extension=ext_sfx,
                                strip_workspace=False,
                            )
                            or f"{report_prefix}/visuals/{clean_page}{ext_sfx}"
                        )
                        ws_page_url = (
                            ws_target.get_url(page_path, is_html=True, html_extension=ext_sfx)
                            if ws_target is not None
                            else None
                        )
                        rep_page_url = (
                            rep_target.get_url(page_path, is_html=True, html_extension=ext_sfx)
                            if not rep_target.is_external
                            else None
                        )

                        yield (
                            page_path,
                            layout.wrap_page(
                                current_path=page_path,
                                page_title=f"{page.display_name} - Visuals",
                                breadcrumbs=[
                                    ("Workspace", ws_page_url),
                                    ("Reports", None),
                                    (report.name, rep_page_url),
                                    (page.display_name, None),
                                ],
                                content_html=page_content,
                            ),
                        )

                        # SVG Maps
                        p_doc_builder = PageVisualDocBuilder(
                            page=page,
                            report_model=report.report_obj,
                            config=scoped_cfg,
                            project_name=report.name,
                            route_manifest=manifest,
                        )
                        svg_assets = p_doc_builder.build_svg_assets()
                        for svg_rel, svg_content in svg_assets.items():
                            yield (f"{report_prefix}/visuals/{svg_rel}", svg_content)

    def generate_html_documents_dict(self, scan_result: WorkspaceScanResult) -> Dict[str, Union[str, bytes]]:
        """Materializes all workspace HTML documents into an in-memory dictionary."""
        return dict(self.generate_html_documents(scan_result))

    def generate_all_html_documents(self, scan_result: WorkspaceScanResult) -> Dict[str, Union[str, bytes]]:
        """
        Generates dictionary of all HTML documents and static assets across the workspace:
        {
          "index.html": workspace_catalog,
          "assets/style.css": css,
          "models/<ModelName>/index.html": model_catalog,
          ...
          "reports/<ReportName>/index.html": report_catalog,
          "reports/<ReportName>/visuals/<Page>.html": page_doc,
        }
        """
        return self.generate_html_documents_dict(scan_result)

    def write_to_directory(
        self,
        scan_result: WorkspaceScanResult,
        output_dir: Union[str, Path],
        output_format: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        """
        Streams and writes multi-project workspace documentation to output_dir
        one file at a time (O(1) page RAM footprint) according to output_format.
        """
        out_path = Path(output_dir).resolve()
        fmt = (output_format or self.config.output_format or "html").lower()
        results: Dict[str, List[str]] = {"markdown": [], "html": []}

        # 1. Markdown Generation (Streaming)
        if fmt in ("markdown", "both"):
            md_dir = out_path / "markdown" if fmt == "both" else out_path
            print(f"[INFO] Streaming Markdown documentation to '{md_dir}'...")
            for rel_file, content in self.generate_markdown_documents(scan_result):
                f_path = md_dir / rel_file
                f_path.parent.mkdir(parents=True, exist_ok=True)
                with open(f_path, "w", encoding="utf-8") as f:
                    f.write(content)
                results["markdown"].append(str(f_path))
            print(f"[INFO] Wrote {len(results['markdown'])} Markdown documents to '{md_dir}'.")

        # 2. HTML Generation (Streaming)
        if fmt in ("html", "both"):
            html_dir = out_path / "html" if fmt == "both" else out_path
            print(f"[INFO] Streaming HTML portal pages to '{html_dir}'...")
            for rel_file, content in self.generate_html_documents(scan_result):
                f_path = html_dir / rel_file
                f_path.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(content, bytes):
                    with open(f_path, "wb") as f:
                        f.write(content)
                else:
                    with open(f_path, "w", encoding="utf-8") as f:
                        f.write(content)
                results["html"].append(str(f_path))
            print(f"[INFO] Wrote {len(results['html'])} HTML & asset files to '{html_dir}'.")

        return results

    def _create_link_resolvers(
        self,
        scan_result: WorkspaceScanResult,
        report: DiscoveredReport,
        bound_model: Optional[DiscoveredModel],
        current_doc_dir: str,
        ext: str,
    ) -> Tuple[Callable[[str], Optional[str]], Callable[[str, str], Optional[str]]]:
        """
        Creates table and measure relative URL resolvers backed by the deterministic RouteManifest.
        All composite/transitive inheritance and scope rules are resolved in O(1) with Zero-404 guarantees.
        """
        manifest = self._get_route_manifest(scan_result)
        preferred_model_name = bound_model.name if bound_model else None
        is_html_fmt = ext.lower() != "md"
        html_ext = f".{ext.lstrip('.')}" if is_html_fmt else self.config.html_ext_suffix
        clean_dir = (current_doc_dir or "").replace("\\", "/").strip("/")
        from_doc_path = f"{clean_dir}/_page.{ext.lstrip('.')}" if clean_dir else f"_page.{ext.lstrip('.')}"

        def resolve_table_url(table_name: str) -> Optional[str]:
            if not table_name or table_name == "Unknown":
                return None
            return manifest.resolve_table_url(
                table_name,
                from_doc_path=from_doc_path,
                is_html=is_html_fmt,
                html_extension=html_ext,
                preferred_model=preferred_model_name,
            )

        def resolve_measure_url(table_name: str, measure_name: str) -> Optional[str]:
            if not measure_name:
                return None
            return manifest.resolve_measure_url(
                measure_name,
                from_doc_path=from_doc_path,
                is_html=is_html_fmt,
                html_extension=html_ext,
                table_name=table_name,
                preferred_model=preferred_model_name,
            )

        return resolve_table_url, resolve_measure_url
