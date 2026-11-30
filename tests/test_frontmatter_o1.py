"""
Unit Tests: YAML Frontmatter O(1) Invariant (Aggregated Metadata Only).

Verifies that all Markdown documentation builders emit O(1) YAML frontmatter:
- No O(N) list fields (only ``tags`` is allowed to be a YAML list).
- Scalar/identifying metadata and aggregated ``*_count`` fields are emitted accurately.
- End-to-end verification across all generated Markdown documents on ``samples/``.
"""

import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

from pbip_doc.codebase_scanner import CodebaseScanner
from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
from pbip_doc.docgen.markdown.dataflow import DataflowDocBuilder
from pbip_doc.docgen.markdown.function import FunctionDocBuilder
from pbip_doc.docgen.markdown.index import IndexDocBuilder
from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
from pbip_doc.docgen.markdown.table import TableDocBuilder
from pbip_doc.docgen.markdown.visual import PageVisualDocBuilder
from pbip_doc.docgen.workspace_engine import WorkspaceDocGenerator
from pbip_doc.report_schema import (
    CalculationContext,
    EvaluatedMetric,
    PBIPReportModel,
    PageDefinition,
    VisualDefinition,
)


def _extract_frontmatter_entries(md_text: str) -> Tuple[Dict[str, Any], List[str]]:
    """
    Parses the top YAML frontmatter block emitted by ``format_yaml_frontmatter``.

    Returns:
        (fields_dict, list_keys) where ``list_keys`` lists every top-level YAML key
        whose value is serialized as an inline array (``[...]``) or block sequence
        (``key:\\n  - ...``).
    """
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, []

    fm_lines: List[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        fm_lines.append(line)

    fields: Dict[str, Any] = {}
    list_keys: List[str] = []
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line or line.startswith(" ") or ":" not in line:
            i += 1
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if val == "":
            # Block sequence or nested mapping on subsequent indented lines
            items: List[str] = []
            j = i + 1
            is_list = False
            while j < len(fm_lines) and (fm_lines[j].startswith("  ") or fm_lines[j] == ""):
                stripped = fm_lines[j].strip()
                if stripped.startswith("- "):
                    is_list = True
                    items.append(stripped[2:].strip())
                j += 1
            if is_list:
                list_keys.append(key)
                fields[key] = items
            else:
                fields[key] = ""
            i = j
            continue

        if val.startswith("[") and val.endswith("]"):
            list_keys.append(key)
            fields[key] = val
        elif val.lower() in ("true", "false"):
            fields[key] = val.lower() == "true"
        else:
            try:
                fields[key] = int(val)
            except ValueError:
                try:
                    fields[key] = float(val)
                except ValueError:
                    fields[key] = val.strip('"')
        i += 1

    return fields, list_keys


class TestFrontmatterO1Builders(unittest.TestCase):
    """Unit tests for the O(1) frontmatter contract on every Markdown DocBuilder."""

    def _assert_only_tags_is_list(self, list_keys: List[str], context: str) -> None:
        disallowed = [k for k in list_keys if k != "tags"]
        self.assertEqual(
            disallowed,
            [],
            f"[{context}] Found O(N) list fields in YAML frontmatter: {disallowed}",
        )

    def test_measure_doc_frontmatter_o1(self) -> None:
        measure_data = {
            "name": "Net Profit Margin",
            "table": "Orders",
            "dax_expression": "DIVIDE([Total Revenue] - [Total Cost], [Total Revenue])",
            "calculation_depth": 2,
            "description": "Profit margin ratio",
            "format_string": "0.0%",
            "direct_measure_dependencies": ["Total Revenue", "Total Cost"],
            "all_upstream_measures": ["Total Revenue", "Total Cost", "Base Sales"],
            "referenced_functions": ["fnSafeDivide"],
            "downstream_measures": ["Regional Performance Index", "Executive KPI"],
            "referenced_tables": ["Orders", "Products"],
            "referenced_columns": [
                {"table": "Orders", "column": "GrossAmount"},
                {"table": "Orders", "column": "TaxRate"},
                {"table": "Products", "column": "UnitCost"},
            ],
        }
        full_model = {"model_name": "SalesModel", "tables": [], "measures": [measure_data]}
        builder = MeasureDocBuilder(measure_data, full_model, config=DocGenConfig())
        md = builder.build_markdown()

        fields, list_keys = _extract_frontmatter_entries(md)
        self._assert_only_tags_is_list(list_keys, "MeasureDocBuilder")

        # New aggregated counts
        self.assertEqual(fields["direct_dependencies_count"], 2)
        self.assertEqual(fields["upstream_dependencies_count"], 3)
        self.assertEqual(fields["referenced_functions_count"], 1)
        self.assertEqual(fields["downstream_measures_count"], 2)
        self.assertEqual(fields["referenced_tables_count"], 2)
        self.assertEqual(fields["referenced_columns_count"], 3)

        # Old O(N) list keys removed
        for removed in (
            "direct_dependencies",
            "all_upstream_dependencies",
            "referenced_functions",
            "downstream_measures",
            "referenced_tables",
            "referenced_columns",
        ):
            self.assertNotIn(removed, fields)

    def test_table_doc_frontmatter_o1(self) -> None:
        table_data = {
            "name": "Orders",
            "role": "FACT",
            "description": "Fact table",
            "columns": [{"name": "OrderId"}, {"name": "Amount"}],
            "root_data_sources": [
                {"source_type": "SqlDatabase", "connection_string": "srv/db"},
                {"source_type": "CsvFile", "connection_string": "data/orders.csv"},
                {},  # Invalid/empty entry must not be counted
            ],
            "upstream_queries_chain": ["stg_Orders", "raw_Orders", "fnClean"],
            "connected_dimensions": ["Customers", "Date", "HiddenDim"],
            "connected_facts": ["Returns"],
            "reachable_lookup_tables": ["Geography", "Currency"],
        }
        full_model = {"model_name": "SalesModel", "tables": [table_data], "measures": []}
        cfg = DocGenConfig(excluded_tables=["HiddenDim"])
        builder = TableDocBuilder(table_data, full_model, config=cfg)
        md = builder.build_markdown()

        fields, list_keys = _extract_frontmatter_entries(md)
        self._assert_only_tags_is_list(list_keys, "TableDocBuilder")

        # New aggregated counts (respecting excluded_tables)
        self.assertEqual(fields["root_sources_count"], 2)
        self.assertEqual(fields["upstream_queries_count"], 3)
        self.assertEqual(fields["connected_dimensions_count"], 2)
        self.assertEqual(fields["connected_facts_count"], 1)
        self.assertEqual(fields["reachable_lookups_count"], 2)

        # Old O(N) list keys removed
        for removed in (
            "root_sources",
            "upstream_queries",
            "connected_dimensions",
            "connected_facts",
            "reachable_lookups",
        ):
            self.assertNotIn(removed, fields)

    def test_expression_doc_frontmatter_o1(self) -> None:
        expr_data = {
            "query_name": "stg_Orders",
            "is_staging": True,
            "expression_type": "STAGING_QUERY",
            "full_m_expression": "let Source = raw_Orders in Source",
            "steps": [{"name": "Source"}, {"name": "Filtered"}],
            "direct_dependencies": ["raw_Orders", "pEnvironment"],
            "all_upstream_queries": ["raw_Orders", "pEnvironment", "fnLoad"],
            "downstream_queries": ["stg_Orders_Enriched"],
            "downstream_tables": ["Orders", "OrdersArchive"],
            "root_sources": [
                {"source_type": "SqlDatabase", "connection_string": "srv/db"},
                {"source_type": "", "connection_string": ""},
            ],
            "query_group": "Staging",
        }
        full_model = {"model_name": "SalesModel", "tables": [], "measures": [], "expressions": [expr_data]}
        builder = ExpressionDocBuilder(expr_data, full_model, config=DocGenConfig())
        md = builder.build_markdown()

        fields, list_keys = _extract_frontmatter_entries(md)
        self._assert_only_tags_is_list(list_keys, "ExpressionDocBuilder")

        # New aggregated counts
        self.assertEqual(fields["steps_count"], 2)
        self.assertEqual(fields["direct_dependencies_count"], 2)
        self.assertEqual(fields["upstream_queries_count"], 3)
        self.assertEqual(fields["downstream_queries_count"], 1)
        self.assertEqual(fields["downstream_tables_count"], 2)
        self.assertEqual(fields["root_sources_count"], 1)

        # Old O(N) list keys removed
        for removed in (
            "direct_dependencies",
            "upstream_queries",
            "downstream_queries",
            "downstream_tables",
            "root_sources",
        ):
            self.assertNotIn(removed, fields)

    def test_function_doc_frontmatter_o1(self) -> None:
        fn_data = {
            "name": "fnSafeDivide",
            "expression": "(a, b) => DIVIDE(a, b, 0)",
            "return_type": "Decimal",
            "parameters": [{"name": "a"}, {"name": "b"}],
            "parameters_signature": "(a, b)",
            "downstream_measures": ["Margin", "Ratio", "Growth"],
            "downstream_functions": ["fnWeightedMargin"],
            "referenced_functions": ["fnHelperA", "fnHelperB"],
        }
        full_model = {"model_name": "SalesModel", "tables": [], "measures": [], "functions": [fn_data]}
        builder = FunctionDocBuilder(fn_data, full_model, config=DocGenConfig())
        md = builder.build_markdown()

        fields, list_keys = _extract_frontmatter_entries(md)
        self._assert_only_tags_is_list(list_keys, "FunctionDocBuilder")

        # Counts preserved and added
        self.assertEqual(fields["parameters_count"], 2)
        self.assertEqual(fields["downstream_measures_count"], 3)
        self.assertEqual(fields["downstream_functions_count"], 1)
        self.assertEqual(fields["referenced_functions_count"], 2)

        # Old O(N) list keys removed
        for removed in (
            "parameter_names",
            "downstream_measures",
            "downstream_functions",
            "referenced_functions",
        ):
            self.assertNotIn(removed, fields)

    def test_visual_doc_frontmatter_o1_no_truncation(self) -> None:
        # 25 distinct metrics (> old [:20] cap) to verify exact untruncated count
        metrics = [
            EvaluatedMetric(
                table="Orders",
                field=f"Metric_{idx}",
                field_type="MEASURE",
                role="Values",
                model_key=f"Orders[Metric_{idx}]",
            )
            for idx in range(25)
        ]
        vis = VisualDefinition(
            visual_id="vis01",
            visual_type="tableEx",
            title="KPI Table",
            calculation_context=CalculationContext(evaluated_metrics=metrics),
        )
        page = PageDefinition(
            page_id="page01",
            display_name="Executive Overview",
            page_number=1,
            width=1280,
            height=720,
            visuals=[vis],
        )
        report = PBIPReportModel(
            report_name="SalesReport",
            source_path="SalesReport.Report",
            format="PBIR",
            pages=[page],
        )
        builder = PageVisualDocBuilder(page, report, config=DocGenConfig(), project_name="SalesProject")
        md = builder.build_markdown()

        fields, list_keys = _extract_frontmatter_entries(md)
        self._assert_only_tags_is_list(list_keys, "PageVisualDocBuilder")

        self.assertEqual(fields["evaluated_measures_count"], 25)
        self.assertNotIn("evaluated_measures", fields)

    def test_overview_builders_frontmatter_o1(self) -> None:
        full_model = {
            "model_name": "SalesModel",
            "source_format": "TMDL",
            "tables": [{"name": "Orders", "role": "FACT", "columns": []}],
            "measures": [{"name": "Rev", "table": "Orders"}],
            "functions": [],
            "expressions": [],
            "data_sources": [],
        }
        idx_md = IndexDocBuilder(full_model, config=DocGenConfig()).build_markdown()
        _, idx_lists = _extract_frontmatter_entries(idx_md)
        self._assert_only_tags_is_list(idx_lists, "IndexDocBuilder")

        df_md = DataflowDocBuilder(full_model, config=DocGenConfig()).build_markdown()
        _, df_lists = _extract_frontmatter_entries(df_md)
        self._assert_only_tags_is_list(df_lists, "DataflowDocBuilder")

    def test_end_to_end_samples_all_markdown_frontmatters_o1(self) -> None:
        samples_dir = Path(__file__).resolve().parent.parent / "samples"
        self.assertTrue(samples_dir.is_dir(), "Expected pbip-doc-gen/samples directory")

        scan_result = CodebaseScanner(samples_dir).scan(populate_symbols=True)
        cfg = DocGenConfig(output_format="markdown", include_yaml_frontmatter=True)
        docs = WorkspaceDocGenerator(cfg).generate_all_markdown_documents(scan_result)

        md_docs = {p: c for p, c in docs.items() if p.endswith(".md") and isinstance(c, str)}
        self.assertGreater(len(md_docs), 10, "Expected generated Markdown files from samples/")

        checked_frontmatters = 0
        for rel_path, content in md_docs.items():
            if not content.startswith("---"):
                continue
            checked_frontmatters += 1
            _, list_keys = _extract_frontmatter_entries(content)
            self._assert_only_tags_is_list(list_keys, rel_path)

        self.assertGreater(checked_frontmatters, 10, "Expected frontmatter blocks in generated Markdown docs")

    @staticmethod
    def _parse_tags_list(raw_tags: Any) -> List[str]:
        import json as _json
        if isinstance(raw_tags, list):
            return [_json.loads(x) if x.startswith('"') else x for x in raw_tags]
        if isinstance(raw_tags, str) and raw_tags.startswith("["):
            return _json.loads(raw_tags)
        return []

    def test_frontmatter_tags_deduplication_preserves_order(self) -> None:
        from pbip_doc.docgen.utils import format_yaml_frontmatter

        # 1. IndexDocBuilder with identical project_name, model_name, and report_name
        model = {
            "model_name": "Ecommerce_Sales",
            "source_format": "TMDL",
            "tables": [{"name": "Orders", "role": "FACT", "columns": []}],
            "measures": [],
            "functions": [],
            "expressions": [],
            "data_sources": [],
        }
        report = PBIPReportModel(
            report_name="Ecommerce_Sales",
            source_path="Ecommerce_Sales.Report",
            format="PBIR",
            pages=[],
        )
        idx_md = IndexDocBuilder(
            model,
            config=DocGenConfig(read_reports=True),
            report_model=report,
            project_name="Ecommerce_Sales",
        ).build_markdown()
        idx_fields, _ = _extract_frontmatter_entries(idx_md)
        idx_tags = self._parse_tags_list(idx_fields.get("tags"))
        self.assertEqual(
            idx_tags,
            ["semantic_model", "catalog", "pbip", "Ecommerce_Sales", "report"],
        )

        # 2. TableDocBuilder (DATE_DIMENSION) and ExpressionDocBuilder (PARAMETER)
        date_tbl_md = TableDocBuilder(
            table_data={"name": "DimDate", "role": "DATE_DIMENSION", "columns": []},
            full_model={"tables": []},
            config=DocGenConfig(),
        ).build_markdown()
        tbl_fields, _ = _extract_frontmatter_entries(date_tbl_md)
        tbl_tags = self._parse_tags_list(tbl_fields.get("tags"))
        self.assertEqual(len(tbl_tags), len({t.casefold() for t in tbl_tags}))
        self.assertEqual(tbl_tags.count("date_dimension"), 1)

        param_md = ExpressionDocBuilder(
            expr_data={
                "query_name": "EnvParam",
                "expression_type": "PARAMETER",
                "full_m_expression": '"Prod" meta [IsParameterQuery=true]',
                "steps": [],
            },
            full_model={"tables": [], "expressions": []},
            config=DocGenConfig(),
        ).build_markdown()
        param_fields, _ = _extract_frontmatter_entries(param_md)
        param_tags = self._parse_tags_list(param_fields.get("tags"))
        self.assertEqual(len(param_tags), len({t.casefold() for t in param_tags}))
        self.assertEqual(param_tags.count("parameter"), 1)

        # 3. Direct format_yaml_frontmatter deduplication (case-insensitive, non-mutating)
        raw_tags = ["alpha", "Beta", "alpha", "BETA", "gamma", " ", None]
        payload = {"title": "Test", "tags": raw_tags}
        fm = format_yaml_frontmatter(payload)
        parsed_fields, _ = _extract_frontmatter_entries(fm)
        self.assertEqual(self._parse_tags_list(parsed_fields.get("tags")), ["alpha", "Beta", "gamma"])
        self.assertEqual(len(raw_tags), 7)

    def test_end_to_end_samples_no_duplicate_tags_in_frontmatter(self) -> None:
        samples_dir = Path(__file__).resolve().parent.parent / "samples"
        scan_result = CodebaseScanner(samples_dir).scan(populate_symbols=True)
        cfg = DocGenConfig(output_format="markdown", include_yaml_frontmatter=True)
        docs = WorkspaceDocGenerator(cfg).generate_all_markdown_documents(scan_result)

        for rel_path, content in docs.items():
            if not (rel_path.endswith(".md") and isinstance(content, str) and content.startswith("---")):
                continue
            fields, _ = _extract_frontmatter_entries(content)
            if "tags" not in fields:
                continue
            tags = self._parse_tags_list(fields["tags"])
            lowered = [t.casefold() for t in tags]
            self.assertEqual(
                len(lowered),
                len(set(lowered)),
                f"[{rel_path}] Duplicate tags found in frontmatter: {tags}",
            )


if __name__ == "__main__":
    unittest.main()
