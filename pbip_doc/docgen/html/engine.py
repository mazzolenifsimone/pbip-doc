"""
HTML Documentation Generator Engine.

Owns: HtmlDocGenerator (streaming O(1) HTML portal document generator for single models and reports).
Inputs: Canonical model JSON/dict or PBIP path, DocGenConfig, optional RouteManifest and layout override.
Outputs: Iterator of (relative_path, html_or_bytes) pairs for pages, SVG diagrams, and CSS assets.
Depends on: docgen.html.{index,table,measure,visual,expression,function,dataflow,layout,assets}, docgen.markdown.visual, docgen.route_manifest, docgen.utils, report_parser.
"""

import json
from pathlib import Path
from typing import Dict, Any, Union, Optional, Iterator, Tuple, List

from ..config import DocGenConfig
from ..link_resolver import PublicationScope
from ..route_manifest import RouteManifest
from .layout import get_relative_root, WorkspaceHtmlLayoutBuilder
from .index import HtmlIndexBuilder
from .table import HtmlTableBuilder
from .measure import HtmlMeasureBuilder
from .visual import HtmlVisualBuilder
from .expression import HtmlExpressionBuilder
from .function import HtmlFunctionBuilder
from .dataflow import HtmlDataflowOverviewBuilder
from .assets import STYLE_CSS
from ..markdown.visual import PageVisualDocBuilder
from ..relationship_diagram import RelationshipSvgGenerator
from ..utils import (
    sanitize_filename,
    clean_project_name,
    build_single_report_binding_info,
    is_dataflow_table,
    resolve_manifest_rel_doc_path,
)
from ...report_parser import ReportParser
from ...report_schema import PBIPReportModel


class HtmlDocGenerator:
    """
    Main entry point for generating native, interactive HTML wiki documentation
    from PBIP semantic model metadata and report visual presentations.
    """

    def __init__(self, config: Optional[DocGenConfig] = None, route_manifest: Optional[Any] = None):
        self.config = config or DocGenConfig()
        self._explicit_route_manifest = route_manifest
        self.route_manifest = route_manifest

    @property
    def publication_scope(self) -> PublicationScope:
        return PublicationScope.from_config(self.config)

    @staticmethod
    def _resolve_breadcrumb_urls(
        manifest: RouteManifest,
        doc_path: str,
        pref_model: str,
        html_ext: str,
        rel_root: str,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        ws_target = manifest.resolve_workspace_index()
        ws_url = (
            ws_target.get_url(doc_path, is_html=True, html_extension=html_ext)
            if ws_target is not None
            else f"{rel_root}/index{html_ext}"
        )
        is_ws = manifest.is_workspace_manifest()
        model_target = manifest.resolve_model(pref_model) or (None if is_ws else manifest.resolve_model())
        if model_target is not None and model_target.is_external:
            model_target = None
        model_bc_url = (
            model_target.get_url(doc_path, is_html=True, html_extension=html_ext)
            if model_target is not None
            else None
        )
        etl_target = manifest.resolve_etl_index(pref_model) or (None if is_ws else manifest.resolve_etl_index())
        if etl_target is not None and etl_target.is_external:
            etl_target = None
        etl_bc_url = (
            etl_target.get_url(doc_path, is_html=True, html_extension=html_ext)
            if etl_target is not None
            else None
        )
        return ws_url, model_bc_url, etl_bc_url

    def generate_documents(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        layout_override: Optional[Any] = None,
        base_prefix: str = "",
        model_name: Optional[str] = None,
    ) -> Iterator[Tuple[str, Union[str, bytes]]]:
        """
        Single-source-of-truth streaming generator yielding (rel_path, content)
        tuples one page at a time to keep memory usage O(1) on massive catalogs.
        """
        data = dict(self._load_model_dict(model_data))
        report_model = self._resolve_report(model_data)
        project_name = self._resolve_project_name(model_data, data, report_model)
        data["project_name"] = project_name
        if model_name:
            data["model_name"] = model_name

        active_manifest = self._explicit_route_manifest
        if active_manifest is None:
            active_manifest = RouteManifest.build(
                model=data,
                report=report_model,
                scope=self.publication_scope,
                config=self.config,
                is_workspace=False,
            )
        self.route_manifest = active_manifest

        if hasattr(model_data, "bound_reports_info"):
            data["bound_reports_info"] = getattr(model_data, "bound_reports_info")
        if hasattr(model_data, "bound_reports_count"):
            data["bound_reports_count"] = getattr(model_data, "bound_reports_count")

        if not data.get("bound_reports_info") and report_model is not None:
            if not (self.config.include_reports and getattr(report_model, "pages", None)):
                entry = build_single_report_binding_info(report_model)
                if entry:
                    data["bound_reports_info"] = [entry]
                    data["bound_reports_count"] = 1

        source_base_path: Optional[Path] = None
        if isinstance(model_data, (str, Path)):
            p = Path(model_data)
            source_base_path = p.parent if p.is_file() else p
        elif hasattr(model_data, "source_path") and getattr(model_data, "source_path"):
            p = Path(getattr(model_data, "source_path"))
            source_base_path = p.parent if p.is_file() else p

        # Layout wrapper (WorkspaceHtmlLayoutBuilder is the sole universal HTML layout)
        layout = layout_override or self._build_synthetic_workspace_layout(
            project_name=project_name,
            data=data,
            model_data=model_data,
            report_model=report_model,
            active_manifest=active_manifest,
            source_base_path=source_base_path,
        )

        # 1. Static Assets (CSS and Logo - 100% Zero-JS) - only if standalone root
        if not layout_override:
            yield ("assets/style.css", STYLE_CSS)
            yield (layout.logo_rel_path, layout.logo_content)

        bp = f"{base_prefix.strip('/')}/" if base_prefix.strip('/') else ""
        pref_model = model_name or (data.get("model_name") if isinstance(data, dict) else None) or project_name
        html_ext = self.config.html_ext_suffix

        # 2. Master Catalog (index page)
        if self.config.include_models:
            idx_builder = HtmlIndexBuilder(
                data,
                self.config,
                report_model=report_model,
                project_name=project_name,
                route_manifest=active_manifest,
            )
            idx_content = idx_builder.build_content()
            doc_path = f"{bp}index{html_ext}"
            rel_root = get_relative_root(doc_path)
            ws_url, _, _ = self._resolve_breadcrumb_urls(active_manifest, doc_path, pref_model, html_ext, rel_root)
            breadcrumbs = [("Workspace", ws_url), (project_name, None)] if base_prefix else [("Home", None)]
            idx_html = layout.wrap_page(
                current_path=doc_path,
                page_title="Model Overview",
                breadcrumbs=breadcrumbs,
                content_html=idx_content,
            )
            yield (doc_path, idx_html)

        # 3. Dataflow Documents (Dataflow Overview + Ingested Tables + Shared Queries)
        if self.config.include_etl:
            tables_list = [t for t in data.get("tables", []) if self.config.is_table_published(t)]
            dataflow_tables = [t for t in tables_list if is_dataflow_table(t)]
            expr_list = data.get("expressions") or data.get("shared_queries") or []
            if dataflow_tables or expr_list:
                expressions_sub = self.config.clean_expressions_subdir

                # 3a. ETL Overview (etl/index page)
                df_builder = HtmlDataflowOverviewBuilder(
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                df_content = df_builder.build_content()
                df_doc_path = f"{bp}{expressions_sub}/index{html_ext}" if expressions_sub else f"{bp}index_dataflow{html_ext}"
                df_rel_root = get_relative_root(df_doc_path)
                ws_url, model_bc_url, _ = self._resolve_breadcrumb_urls(active_manifest, df_doc_path, pref_model, html_ext, df_rel_root)
                if base_prefix:
                    df_breadcrumbs = [
                        ("Workspace", ws_url),
                        (project_name, model_bc_url),
                        ("ETL", None),
                    ]
                else:
                    df_breadcrumbs = [("Home", model_bc_url), ("ETL", None)]

                df_html = layout.wrap_page(
                    current_path=df_doc_path,
                    page_title="ETL Overview",
                    breadcrumbs=df_breadcrumbs,
                    content_html=df_content,
                )
                yield (df_doc_path, df_html)

                # 3b. Loaded Model Tables (under expressions/<Table>.html)
                for tbl in dataflow_tables:
                    t_name = tbl.get("name")
                    clean_name = sanitize_filename(t_name)
                    lineage = tbl.get("power_query_lineage") or {}
                    raw_m = lineage.get("full_m_expression") or tbl.get("power_query_expression") or tbl.get("m_code") or ""
                    expr_data = {
                        "query_name": t_name,
                        "name": t_name,
                        "description": tbl.get("description"),
                        "target_table": t_name,
                        "is_staging": False,
                        "is_loaded_table": True,
                        "expression_kind": "table",
                        "source_type": tbl.get("source_type", "PowerQuery"),
                        "full_m_expression": raw_m,
                        "steps": lineage.get("steps", []),
                        "merges": lineage.get("merges", []),
                        "unused_steps": lineage.get("unused_steps", []),
                        "direct_dependencies": lineage.get("direct_dependencies", []),
                        "all_upstream_queries": lineage.get("all_upstream_queries") or tbl.get("upstream_queries_chain", []),
                        "downstream_queries": lineage.get("downstream_queries", []),
                        "downstream_tables": [t_name],
                        "root_sources": lineage.get("root_sources") or tbl.get("root_data_sources", []),
                        "is_inline_table": lineage.get("is_inline_table", False),
                        "inline_table_columns": lineage.get("inline_table_columns", []),
                        "inline_table_column_types": lineage.get("inline_table_column_types", {}),
                        "inline_table_rows": lineage.get("inline_table_rows", []),
                        "inline_table_markdown": lineage.get("inline_table_markdown"),
                        "query_group": tbl.get("query_group"),
                        "lineage_tag": tbl.get("lineage_tag"),
                    }
                    expr_builder = HtmlExpressionBuilder(
                        expr_data,
                        data,
                        self.config,
                        project_name=project_name,
                        route_manifest=active_manifest,
                    )
                    expr_filename = f"{clean_name}{html_ext}"
                    rel_doc = (
                        resolve_manifest_rel_doc_path(
                            active_manifest,
                            "expression",
                            t_name,
                            preferred_model=pref_model,
                            is_html=True,
                            html_extension=html_ext,
                        )
                        or (f"{expressions_sub}/{expr_filename}" if expressions_sub else expr_filename)
                    )
                    doc_path = f"{bp}{rel_doc}"
                    rel_root = get_relative_root(doc_path)
                    expr_content = expr_builder.build_content()

                    ws_url, model_bc_url, overview_url = self._resolve_breadcrumb_urls(
                        active_manifest, doc_path, pref_model, html_ext, rel_root
                    )
                    if base_prefix:
                        breadcrumbs = [
                            ("Workspace", ws_url),
                            (project_name, model_bc_url),
                            ("ETL", overview_url),
                            (t_name, None),
                        ]
                    else:
                        breadcrumbs = [("Home", model_bc_url), ("ETL", overview_url), (t_name, None)]

                    expr_html = layout.wrap_page(
                        current_path=doc_path,
                        page_title=f"ETL: {t_name}",
                        breadcrumbs=breadcrumbs,
                        content_html=expr_content,
                    )
                    yield (doc_path, expr_html)

                # 3c. Shared Staging Queries, Parameters, Functions
                existing_tbl_names = {t.get("name") for t in dataflow_tables}
                for expr in expr_list:
                    q_name = expr.get("query_name") or "expression"
                    if q_name in existing_tbl_names:
                        continue  # already rendered as loaded table
                    clean_name = sanitize_filename(q_name)
                    expr_builder = HtmlExpressionBuilder(
                        expr,
                        data,
                        self.config,
                        project_name=project_name,
                        route_manifest=active_manifest,
                    )
                    expr_filename = f"{clean_name}{html_ext}"
                    rel_doc = (
                        resolve_manifest_rel_doc_path(
                            active_manifest,
                            "expression",
                            q_name,
                            preferred_model=pref_model,
                            is_html=True,
                            html_extension=html_ext,
                        )
                        or (f"{expressions_sub}/{expr_filename}" if expressions_sub else expr_filename)
                    )
                    doc_path = f"{bp}{rel_doc}"
                    rel_root = get_relative_root(doc_path)

                    expr_content = expr_builder.build_content()
                    ws_url, model_bc_url, overview_url = self._resolve_breadcrumb_urls(
                        active_manifest, doc_path, pref_model, html_ext, rel_root
                    )
                    if base_prefix:
                        breadcrumbs = [
                            ("Workspace", ws_url),
                            (project_name, model_bc_url),
                            ("ETL", overview_url),
                            (q_name, None),
                        ]
                    else:
                        breadcrumbs = [("Home", model_bc_url), ("ETL", overview_url), (q_name, None)]

                    expr_html = layout.wrap_page(
                        current_path=doc_path,
                        page_title=f"ETL: {q_name}",
                        breadcrumbs=breadcrumbs,
                        content_html=expr_content,
                    )
                    yield (doc_path, expr_html)

        # 4. Table Documents (Model - tables/<Table>.<ext>)
        tables_sub = self.config.clean_tables_subdir
        if self.config.include_models:
            for table in data.get("tables", []):
                if not self.config.is_table_published(table):
                    continue
                tbl_name = table.get("name")
                clean_tbl_name = sanitize_filename(tbl_name)
                tbl_builder = HtmlTableBuilder(
                    table,
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                tbl_filename = f"{clean_tbl_name}{html_ext}"
                rel_doc = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "table",
                        tbl_name,
                        preferred_model=pref_model,
                        is_html=True,
                        html_extension=html_ext,
                    )
                    or (f"{tables_sub}/{tbl_filename}" if tables_sub else tbl_filename)
                )
                doc_path = f"{bp}{rel_doc}"
                rel_root = get_relative_root(doc_path)

                tbl_content = tbl_builder.build_content()
                ws_url, model_bc_url, _ = self._resolve_breadcrumb_urls(
                    active_manifest, doc_path, pref_model, html_ext, rel_root
                )
                if base_prefix:
                    breadcrumbs = [
                        ("Workspace", ws_url),
                        (project_name, model_bc_url),
                        ("Tables", None),
                        (tbl_name, None),
                    ]
                else:
                    breadcrumbs = [("Home", model_bc_url), ("Tables", None), (tbl_name, None)]

                tbl_html = layout.wrap_page(
                    current_path=doc_path,
                    page_title=f"Table: {tbl_name}",
                    breadcrumbs=breadcrumbs,
                    content_html=tbl_content,
                )
                yield (doc_path, tbl_html)

        # 5. Measure Documents (Model - measures/<Table>/<Measure>.<ext>)
        if self.config.include_models:
            measures_sub = self.config.clean_measures_subdir
            for measure in data.get("measures", []):
                if not self.config.is_measure_published(measure):
                    continue
                meas_tbl = measure.get("table", "Model")
                meas_name = measure.get("name", "Measure")
                clean_tbl_name = sanitize_filename(meas_tbl)
                clean_name = sanitize_filename(meas_name)
                meas_builder = HtmlMeasureBuilder(
                    measure,
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                meas_filename = f"{clean_name}{html_ext}"
                fallback_rel_doc = (
                    f"{measures_sub}/{clean_tbl_name}/{meas_filename}"
                    if measures_sub
                    else f"{clean_tbl_name}/{meas_filename}"
                )
                rel_doc = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "measure",
                        meas_name,
                        table_name=meas_tbl,
                        preferred_model=pref_model,
                        is_html=True,
                        html_extension=html_ext,
                    )
                    or fallback_rel_doc
                )
                doc_path = f"{bp}{rel_doc}"
                rel_root = get_relative_root(doc_path)

                meas_content = meas_builder.build_content()
                ws_url, model_bc_url, _ = self._resolve_breadcrumb_urls(
                    active_manifest, doc_path, pref_model, html_ext, rel_root
                )
                tbl_doc_url = active_manifest.resolve_table_url(
                    meas_tbl,
                    from_doc_path=doc_path,
                    is_html=True,
                    html_extension=html_ext,
                    preferred_model=pref_model,
                )
                if base_prefix:
                    breadcrumbs = [
                        ("Workspace", ws_url),
                        (project_name, model_bc_url),
                        ("Measures", None),
                        (meas_tbl, tbl_doc_url),
                        (meas_name, None),
                    ]
                else:
                    breadcrumbs = [
                        ("Home", model_bc_url),
                        ("Measures", None),
                        (meas_tbl, tbl_doc_url),
                        (meas_name, None),
                    ]

                meas_html = layout.wrap_page(
                    current_path=doc_path,
                    page_title=f"Measure: [{meas_name}]",
                    breadcrumbs=breadcrumbs,
                    content_html=meas_content,
                )
                yield (doc_path, meas_html)

        # 6. Functions Documents (Model - functions/<Function>.<ext>)
        if self.config.include_models:
            functions_sub = self.config.clean_functions_subdir
            for fn in data.get("functions", []):
                fn_name = fn.get("name", "function")
                clean_name = sanitize_filename(fn_name)
                fn_builder = HtmlFunctionBuilder(
                    fn,
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                fn_filename = f"{clean_name}{html_ext}"
                rel_doc = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "function",
                        fn_name,
                        preferred_model=pref_model,
                        is_html=True,
                        html_extension=html_ext,
                    )
                    or (f"{functions_sub}/{fn_filename}" if functions_sub else fn_filename)
                )
                doc_path = f"{bp}{rel_doc}"
                rel_root = get_relative_root(doc_path)

                fn_content = fn_builder.build_content()
                ws_url, model_bc_url, _ = self._resolve_breadcrumb_urls(
                    active_manifest, doc_path, pref_model, html_ext, rel_root
                )
                if base_prefix:
                    breadcrumbs = [
                        ("Workspace", ws_url),
                        (project_name, model_bc_url),
                        ("Functions", None),
                        (fn_name, None),
                    ]
                else:
                    breadcrumbs = [("Home", model_bc_url), ("Functions", None), (fn_name, None)]

                fn_html = layout.wrap_page(
                    current_path=doc_path,
                    page_title=f"Function: {fn_name}",
                    breadcrumbs=breadcrumbs,
                    content_html=fn_content,
                )
                yield (doc_path, fn_html)

        # 7. Report & Visual Pages (Report - visuals/<Page>.<ext>)
        if self.config.include_reports and report_model:
            visuals_sub = self.config.clean_visuals_subdir
            rep_name = getattr(report_model, "report_name", None) or project_name
            for page in report_model.pages:
                clean_page_name = sanitize_filename(page.display_name)
                page_filename = f"{clean_page_name}{html_ext}"
                rel_doc = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "report_page",
                        page.display_name,
                        report_name=rep_name,
                        is_html=True,
                        html_extension=html_ext,
                    )
                    or (f"{visuals_sub}/{page_filename}" if visuals_sub else page_filename)
                )
                doc_path = f"{bp}{rel_doc}"
                rel_root = get_relative_root(doc_path)

                vis_builder = HtmlVisualBuilder(
                    page=page,
                    report_model=report_model,
                    config=self.config,
                    project_name=project_name,
                    model_tables=data.get("tables", []),
                    model_measures=data.get("measures", []),
                    route_manifest=active_manifest,
                )
                vis_content = vis_builder.build_content()
                ws_url, model_bc_url, _ = self._resolve_breadcrumb_urls(
                    active_manifest, doc_path, pref_model, html_ext, rel_root
                )
                if base_prefix:
                    breadcrumbs = [
                        ("Workspace", ws_url),
                        (project_name, model_bc_url),
                        ("Report Pages", None),
                        (page.display_name, None),
                    ]
                else:
                    breadcrumbs = [("Home", model_bc_url), ("Report Pages", None), (page.display_name, None)]

                vis_html = layout.wrap_page(
                    current_path=doc_path,
                    page_title=f"Report Page: {page.display_name}",
                    breadcrumbs=breadcrumbs,
                    content_html=vis_content,
                )
                yield (doc_path, vis_html)

                # Scaled SVG canvas mini-maps (reusing PageVisualDocBuilder SVG generator)
                page_svg_builder = PageVisualDocBuilder(
                    page=page,
                    report_model=report_model,
                    config=self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                svg_assets = page_svg_builder.build_svg_assets()
                for asset_rel_path, svg_content in svg_assets.items():
                    rel_asset = f"{visuals_sub}/{asset_rel_path}" if visuals_sub else asset_rel_path
                    asset_doc_path = f"{bp}{rel_asset}"
                    yield (asset_doc_path, svg_content)

        # 8. Relationship Diagram SVG Assets
        if self.config.include_models and self.config.include_relationship_diagrams and data.get("relationships"):
            svg_gen = RelationshipSvgGenerator(data, config=self.config)
            diagram_assets = svg_gen.build_diagram_assets(
                self.config.clean_diagrams_subdir,
                route_manifest=active_manifest,
                preferred_model=pref_model,
            )
            for diag_rel_path, diag_content in diagram_assets.items():
                asset_doc_path = f"{bp}{diag_rel_path}"
                yield (asset_doc_path, diag_content)

    def generate_documents_dict(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        layout_override: Optional[Any] = None,
        base_prefix: str = "",
        model_name: Optional[str] = None,
    ) -> Dict[str, Union[str, bytes]]:
        """
        Materializes all generated HTML documents and static assets into an in-memory dictionary.
        """
        return dict(
            self.generate_documents(
                model_data,
                layout_override=layout_override,
                base_prefix=base_prefix,
                model_name=model_name,
            )
        )

    def generate_all_documents(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        layout_override: Optional[Any] = None,
        base_prefix: str = "",
        model_name: Optional[str] = None,
    ) -> Dict[str, Union[str, bytes]]:
        """
        Generates in-memory dictionary of all HTML documents and static assets:
        {
          "index.html": content,
          "assets/style.css": content,
          "tables/FactInternetSales.html": content,
          "measures/Sales/Total_Sales.html": content,
          ...
        }
        """
        return self.generate_documents_dict(
            model_data,
            layout_override=layout_override,
            base_prefix=base_prefix,
            model_name=model_name,
        )

    def write_to_directory(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        target_dir: Optional[str] = None,
    ) -> List[str]:
        """
        Streams and writes all HTML files and assets to target directory one page at a time
        (O(1) page RAM footprint). Returns the list of generated relative file paths.
        """
        out_path = Path(target_dir or self.config.output_dir)
        written_files: List[str] = []

        for rel_path, content in self.generate_documents(model_data):
            dest_file = out_path / rel_path
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                with open(dest_file, "wb") as f:
                    f.write(content)
            else:
                with open(dest_file, "w", encoding="utf-8") as f:
                    f.write(content)
            written_files.append(rel_path)

        return written_files

    def _build_synthetic_workspace_layout(
        self,
        project_name: str,
        data: Dict[str, Any],
        model_data: Any,
        report_model: Optional[PBIPReportModel],
        active_manifest: RouteManifest,
        source_base_path: Optional[Path],
    ) -> Any:
        """
        Builds a synthetic single-model WorkspaceScanResult and returns a
        WorkspaceHtmlLayoutBuilder when HtmlDocGenerator is invoked directly
        (e.g. in-memory unit tests without WorkspaceDocGenerator).
        """
        from ...codebase_scanner import WorkspaceScanResult

        synthetic_scan = WorkspaceScanResult.from_model_dict(
            data=data,
            project_name=project_name,
            report_model=report_model,
            root_path=source_base_path,
            config=self.config,
            model_obj=model_data,
        )

        ws_title = self.config.html_title or f"{project_name} Workspace"
        return WorkspaceHtmlLayoutBuilder(
            workspace_scan=synthetic_scan,
            config=self.config,
            workspace_title=ws_title,
            publication_scope=self.publication_scope,
            route_manifest=active_manifest,
        )

    def _resolve_report(self, model_input: Union[Dict[str, Any], str, Path]) -> Optional[PBIPReportModel]:
        if not self.config.read_reports:
            return None
        input_path = None
        if isinstance(model_input, (str, Path)):
            input_path = Path(model_input)
        elif hasattr(model_input, "source_path") and getattr(model_input, "source_path"):
            input_path = Path(model_input.source_path)

        if input_path:
            p = input_path
            candidates = []
            if p.suffix.lower() == ".report":
                candidates.append(p)
            elif p.suffix.lower() == ".semanticmodel":
                candidates.append(p.parent / f"{p.stem}.Report")
                candidates.extend(list(p.parent.glob("*.Report")))
            elif p.suffix.lower() == ".pbip":
                candidates.append(p.parent / f"{p.stem}.Report")
                candidates.extend(list(p.parent.glob("*.Report")))
            elif p.is_dir():
                candidates.append(p / f"{p.name}.Report")
                candidates.extend(list(p.glob("*.Report")))
                candidates.extend(list(p.parent.glob("*.Report")))
                if p.name == "definition" and p.parent.suffix.lower() == ".semanticmodel":
                    candidates.append(p.parent.parent / f"{p.parent.stem}.Report")
                    candidates.extend(list(p.parent.parent.glob("*.Report")))
            for c in candidates:
                if c.exists() and c.is_dir():
                    try:
                        parser = ReportParser()
                        return parser.parse(str(c))
                    except Exception:
                        continue
        return None

    def _resolve_project_name(
        self,
        model_input: Union[Dict[str, Any], str, Path],
        model_data: Dict[str, Any],
        report_model: Optional[PBIPReportModel] = None,
    ) -> str:
        if self.config.project_name:
            return clean_project_name(self.config.project_name)
        if isinstance(model_data, dict):
            if model_data.get("project_name"):
                return clean_project_name(model_data["project_name"])
            if model_data.get("model_name"):
                return clean_project_name(model_data["model_name"])
        if report_model and report_model.report_name:
            return clean_project_name(report_model.report_name)
        if isinstance(model_input, (str, Path)):
            p = Path(model_input)
            if p.suffix.lower() in (".pbip", ".semanticmodel", ".report"):
                return clean_project_name(p.stem)
            if p.name == "definition" and p.parent.suffix.lower() == ".semanticmodel":
                return clean_project_name(p.parent.stem)
            if p.name == "definition" and p.parent.suffix.lower() == ".report":
                return clean_project_name(p.parent.stem)
            return clean_project_name(p.stem)
        return "PBIP"

    def _load_model_dict(self, model_data: Union[Dict[str, Any], str, Path]) -> Dict[str, Any]:
        if hasattr(model_data, "to_dict"):
            return model_data.to_dict()
        if isinstance(model_data, dict):
            return model_data
        if isinstance(model_data, (str, Path)):
            path = Path(model_data)
            if path.is_file() and path.suffix.lower() == ".json":
                try:
                    with open(path, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    if isinstance(data, dict) and ("model_name" in data or "source_format" in data) and "tables" in data:
                        return data
                except Exception:
                    pass

            from ...parser import PBIPParser
            parser = PBIPParser(config=self.config)
            model_obj = parser.parse(str(path), config=self.config)
            return model_obj.to_dict()
        raise ValueError(f"Unsupported model_data type: {type(model_data)}")
