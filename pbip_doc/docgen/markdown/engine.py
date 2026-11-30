"""
Markdown Documentation Generator Engine.

Owns: MarkdownDocGenerator (streaming O(1) Markdown documentation generator for single models and reports).
Inputs: Canonical model JSON/dict or PBIP path, DocGenConfig, optional RouteManifest.
Outputs: Iterator of (relative_path, markdown_or_svg_content) pairs for pages and SVG diagrams.
Depends on: docgen.markdown.{index,table,measure,visual,expression,function,dataflow}, docgen.route_manifest, docgen.utils, report_parser.
"""

import json
from pathlib import Path
from typing import Dict, Any, Union, Optional, Iterator, Tuple, List

from ..config import DocGenConfig
from ..link_resolver import PublicationScope
from ..route_manifest import RouteManifest
from .table import TableDocBuilder
from .measure import MeasureDocBuilder
from .function import FunctionDocBuilder
from .expression import ExpressionDocBuilder
from .dataflow import DataflowDocBuilder
from .index import IndexDocBuilder
from .visual import PageVisualDocBuilder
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


class MarkdownDocGenerator:
    """
    Main entry point for generating modular documentation from semantic model JSON
    and associated Power BI report presentation metadata.
    """

    def __init__(self, config: Optional[DocGenConfig] = None, route_manifest: Optional[Any] = None):
        self.config = config or DocGenConfig()
        self._explicit_route_manifest = route_manifest
        self.route_manifest = route_manifest

    @property
    def publication_scope(self) -> PublicationScope:
        return PublicationScope.from_config(self.config)

    def generate_documents(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        model_name: Optional[str] = None,
    ) -> Iterator[Tuple[str, str]]:
        """
        Single-source-of-truth streaming generator yielding (rel_path, markdown_content)
        tuples one document at a time to keep memory usage O(1) on massive catalogs.
        """
        data = dict(self._load_model_dict(model_data))
        report_model = self._resolve_report(model_data)
        project_name = self._resolve_project_name(model_data, data, report_model)
        data["project_name"] = project_name
        if model_name:
            data["model_name"] = model_name
        pref_model = model_name or (data.get("model_name") if isinstance(data, dict) else None) or project_name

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

        # 1. Master Catalog (README.md)
        if self.config.include_models:
            index_builder = IndexDocBuilder(
                data,
                self.config,
                report_model=report_model,
                project_name=project_name,
                route_manifest=active_manifest,
            )
            yield ("README.md", index_builder.build_markdown())

        # 2. Dataflow Documents (Dataflow Overview + Ingested Tables + Shared Queries)
        if self.config.include_etl:
            tables_list = [t for t in data.get("tables", []) if self.config.is_table_published(t)]
            dataflow_tables = [t for t in tables_list if is_dataflow_table(t)]
            expr_list = data.get("expressions") or data.get("shared_queries") or []
            if dataflow_tables or expr_list:
                expressions_sub = self.config.clean_expressions_subdir

                # 2a. Dataflow Overview (expressions/README.md)
                df_doc_builder = DataflowDocBuilder(
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                df_doc_path = f"{expressions_sub}/README.md" if expressions_sub else "README_dataflow.md"
                yield (df_doc_path, df_doc_builder.build_markdown())

                # 2b. Loaded Model Tables (under expressions/<Table>.md)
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
                    expr_builder = ExpressionDocBuilder(
                        expr_data,
                        data,
                        self.config,
                        project_name=project_name,
                        route_manifest=active_manifest,
                    )
                    expr_filename = f"{clean_name}.md"
                    doc_path = (
                        resolve_manifest_rel_doc_path(
                            active_manifest,
                            "expression",
                            t_name,
                            preferred_model=pref_model,
                            is_html=False,
                        )
                        or (f"{expressions_sub}/{expr_filename}" if expressions_sub else expr_filename)
                    )
                    yield (doc_path, expr_builder.build_markdown())

                # 2c. Shared Staging Queries, Parameters, Functions
                existing_tbl_names = {t.get("name") for t in dataflow_tables}
                for expr in expr_list:
                    q_name = expr.get("query_name") or "expression"
                    if q_name in existing_tbl_names:
                        continue
                    expr_builder = ExpressionDocBuilder(
                        expr,
                        data,
                        self.config,
                        project_name=project_name,
                        route_manifest=active_manifest,
                    )
                    clean_name = sanitize_filename(q_name)
                    expr_filename = f"{clean_name}.md"
                    doc_path = (
                        resolve_manifest_rel_doc_path(
                            active_manifest,
                            "expression",
                            q_name,
                            preferred_model=pref_model,
                            is_html=False,
                        )
                        or (f"{expressions_sub}/{expr_filename}" if expressions_sub else expr_filename)
                    )
                    yield (doc_path, expr_builder.build_markdown())

        # 3. Table Documents (Model - one markdown per table)
        if self.config.include_models:
            tables_sub = self.config.clean_tables_subdir
            for table in data.get("tables", []):
                if not self.config.is_table_published(table):
                    continue
                tbl_name = table.get("name")
                tbl_builder = TableDocBuilder(
                    table,
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                clean_tbl_name = sanitize_filename(tbl_name)
                tbl_filename = f"{clean_tbl_name}.md"
                doc_path = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "table",
                        tbl_name,
                        preferred_model=pref_model,
                        is_html=False,
                    )
                    or (f"{tables_sub}/{tbl_filename}" if tables_sub else tbl_filename)
                )
                yield (doc_path, tbl_builder.build_markdown())

        # 4. Measure Documents (Model - one markdown per measure grouped by clean host table folder)
        if self.config.include_models:
            measures_sub = self.config.clean_measures_subdir
            for measure in data.get("measures", []):
                if not self.config.is_measure_published(measure):
                    continue
                meas_tbl = measure.get("table", "Model")
                meas_name = measure.get("name", "measure")
                meas_builder = MeasureDocBuilder(
                    measure,
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                clean_tbl_name = sanitize_filename(meas_tbl)
                clean_name = sanitize_filename(meas_name)
                meas_filename = f"{clean_name}.md"
                fallback_meas_path = (
                    f"{measures_sub}/{clean_tbl_name}/{meas_filename}"
                    if measures_sub
                    else f"{clean_tbl_name}/{meas_filename}"
                )
                doc_path = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "measure",
                        meas_name,
                        table_name=meas_tbl,
                        preferred_model=pref_model,
                        is_html=False,
                    )
                    or fallback_meas_path
                )
                yield (doc_path, meas_builder.build_markdown())

        # 5. Function Documents (Model - one markdown per UDF function)
        if self.config.include_models:
            functions_sub = self.config.clean_functions_subdir
            for fn in data.get("functions", []):
                fn_name = fn.get("name", "function")
                fn_builder = FunctionDocBuilder(
                    fn,
                    data,
                    self.config,
                    project_name=project_name,
                    route_manifest=active_manifest,
                )
                clean_name = sanitize_filename(fn_name)
                fn_filename = f"{clean_name}.md"
                doc_path = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "function",
                        fn_name,
                        preferred_model=pref_model,
                        is_html=False,
                    )
                    or (f"{functions_sub}/{fn_filename}" if functions_sub else fn_filename)
                )
                yield (doc_path, fn_builder.build_markdown())

        # 6. Report & Visual Documents (Report - one markdown per page)
        if self.config.include_reports and report_model:
            visuals_sub = self.config.clean_visuals_subdir
            rep_name = getattr(report_model, "report_name", None) or project_name
            known_measure_keys = {
                (m.get("table"), m.get("name")) for m in data.get("measures", [])
            } | {
                f"{m.get('table')}[{m.get('name')}]" for m in data.get("measures", [])
            }
            known_table_names = {t.get("name") for t in data.get("tables", [])}

            for page in report_model.pages:
                page_builder = PageVisualDocBuilder(
                    page=page,
                    report_model=report_model,
                    config=self.config,
                    known_measure_keys=known_measure_keys,
                    known_table_names=known_table_names,
                    project_name=project_name,
                    model_tables=data.get("tables", []),
                    model_measures=data.get("measures", []),
                    route_manifest=active_manifest,
                )
                clean_page_name = sanitize_filename(page.display_name)
                page_filename = f"{clean_page_name}.md"
                doc_path = (
                    resolve_manifest_rel_doc_path(
                        active_manifest,
                        "report_page",
                        page.display_name,
                        report_name=rep_name,
                        is_html=False,
                    )
                    or (f"{visuals_sub}/{page_filename}" if visuals_sub else page_filename)
                )
                yield (doc_path, page_builder.build_markdown())

                # Generate and yield scaled SVG canvas mini-maps
                svg_assets = page_builder.build_svg_assets()
                for asset_rel_path, svg_content in svg_assets.items():
                    asset_doc_path = f"{visuals_sub}/{asset_rel_path}" if visuals_sub else asset_rel_path
                    yield (asset_doc_path, svg_content)

        # 7. Relationship Diagram SVG Assets
        if self.config.include_models and self.config.include_relationship_diagrams and (data.get("relationships") or data.get("tables") or data.get("upstream_models")):
            svg_gen = RelationshipSvgGenerator(data, config=self.config)
            diagram_assets = svg_gen.build_diagram_assets(
                self.config.clean_diagrams_subdir,
                route_manifest=active_manifest,
                preferred_model=pref_model,
            )
            for diag_rel_path, diag_content in diagram_assets.items():
                yield (diag_rel_path, diag_content)

    def generate_documents_dict(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        model_name: Optional[str] = None,
    ) -> Dict[str, str]:
        """Materializes all generated Markdown documents into an in-memory dictionary."""
        return dict(self.generate_documents(model_data, model_name=model_name))

    def generate_all_documents(
        self,
        model_data: Union[Dict[str, Any], str, Path],
        model_name: Optional[str] = None,
    ) -> Dict[str, str]:
        """
        Generates in-memory dictionary of all markdown documents:
        {
          "<project_name>.md": content,
          "tables/FactInternetSales.md": content,
          "measures/Sales/Total_Sales.md": content,
          "expressions/Staging_Orders.md": content,
          "visuals/Executive_Overview.md": content,
          ...
        }
        """
        return self.generate_documents_dict(model_data, model_name=model_name)

    def write_to_directory(self, model_data: Union[Dict[str, Any], str, Path], target_dir: Optional[str] = None) -> List[str]:
        """
        Streams and writes all markdown files to target directory one document at a time
        (O(1) document RAM footprint). Returns the list of generated relative file paths.
        """
        out_path = Path(target_dir or self.config.output_dir)
        written_files: List[str] = []

        for rel_path, content in self.generate_documents(model_data):
            dest_file = out_path / rel_path
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            with open(dest_file, "w", encoding="utf-8") as f:
                f.write(content)
            written_files.append(rel_path)

        return written_files

    def _resolve_report(self, model_input: Union[Dict[str, Any], str, Path]) -> Optional[PBIPReportModel]:
        """Attempts to locate and parse the associated PBIP *.Report component."""
        if not self.config.read_reports:
            return None

        # Auto-discovery from model_input
        if isinstance(model_input, (str, Path)):
            p = Path(model_input)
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
            elif p.is_file():
                if p.name == "report_documentation.json" or "report" in p.name.lower():
                    candidates.append(p)
                candidates.append(p.parent / "report_documentation.json")
                candidates.extend(list(p.parent.glob("*.Report")))
                candidates.extend(list(p.parent.parent.glob("*.Report")))

            for cand in candidates:
                if cand.exists():
                    try:
                        parser = ReportParser()
                        return parser.parse(str(cand))
                    except Exception:
                        continue

        return None

    def _load_model_dict(self, model_input: Union[Dict[str, Any], str, Path]) -> Dict[str, Any]:
        """Ensures input is converted to standard dictionary."""
        if hasattr(model_input, "to_dict"):
            return model_input.to_dict()
        if isinstance(model_input, dict):
            return model_input
        
        path = Path(model_input)
        if path.is_file():
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, dict) and ("model_name" in data or "source_format" in data) and "tables" in data:
                    return data
            except Exception:
                pass
        
        # If passed a PBIP directory, definition folder, or model.bim, parse it directly via PBIPParser
        from ...parser import PBIPParser
        parser = PBIPParser(config=self.config)
        model_obj = parser.parse(str(path), config=self.config)
        return model_obj.to_dict()

    def _resolve_project_name(
        self,
        model_input: Union[Dict[str, Any], str, Path],
        data: Dict[str, Any],
        report_model: Optional[PBIPReportModel],
    ) -> str:
        """
        Resolves the PBIP project name from explicit config, input path,
        report metadata, or semantic model data.
        """
        if self.config.project_name:
            return clean_project_name(self.config.project_name)

        # 1. From model_input path if provided as string or Path
        if isinstance(model_input, (str, Path)):
            p = Path(model_input)
            stem = p.stem
            cleaned = clean_project_name(stem)
            if cleaned and cleaned not in ("model", "definition", "PBIP"):
                return cleaned

            parent_cleaned = clean_project_name(p.parent.name)
            if parent_cleaned and parent_cleaned not in ("definition", ".", "PBIP"):
                return parent_cleaned

        # 2. From report_model
        if report_model and getattr(report_model, "report_name", None):
            cleaned = clean_project_name(report_model.report_name)
            if cleaned and cleaned != "PBIP":
                return cleaned

        # 3. From semantic model data
        m_name = data.get("model_name")
        if m_name:
            cleaned = clean_project_name(m_name)
            if cleaned and cleaned != "PBIP":
                return cleaned

        return "PBIP"
