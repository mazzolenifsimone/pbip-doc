"""
Unit and end-to-end tests for YAML frontmatter generation on workspace and report
Markdown catalog index pages (README.md and reports/<Report>/README.md).
"""

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

from pbip_doc.cli import main as cli_main
from pbip_doc.codebase_scanner import (
    CodebaseScanner,
    DiscoveredModel,
    DiscoveredReport,
    WorkspaceScanResult,
)
from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.markdown.report import ReportDocBuilder, WorkspaceIndexDocBuilder
from pbip_doc.docgen.workspace_engine import WorkspaceDocGenerator
from pbip_doc.report_schema import (
    CalculationContext,
    EvaluatedMetric,
    PBIPReportModel,
    PageDefinition,
    VisualDefinition,
)


def _parse_frontmatter(md_text: str) -> Tuple[Dict[str, Any], List[str]]:
    """Parses the top YAML frontmatter block emitted by format_yaml_frontmatter."""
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
            items: List[str] = []
            j = i + 1
            is_list = False
            while j < len(fm_lines) and (fm_lines[j].startswith("  ") or fm_lines[j] == ""):
                stripped = fm_lines[j].strip()
                if stripped.startswith("- "):
                    is_list = True
                    item_val = stripped[2:].strip()
                    items.append(json.loads(item_val) if item_val.startswith('"') else item_val)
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
            fields[key] = json.loads(val)
        elif val.lower() in ("true", "false"):
            fields[key] = val.lower() == "true"
        elif val.startswith('"') and val.endswith('"'):
            fields[key] = json.loads(val)
        else:
            try:
                fields[key] = int(val)
            except ValueError:
                try:
                    fields[key] = float(val)
                except ValueError:
                    fields[key] = val
        i += 1

    return fields, list_keys


def _build_synthetic_workspace(root_name: str = "Enterprise_BI") -> Tuple[WorkspaceScanResult, DiscoveredModel, DiscoveredModel, DiscoveredReport]:
    m_core = DiscoveredModel(
        name="CoreSales",
        path=Path(f"/{root_name}/CoreSales.SemanticModel"),
        rel_path="CoreSales.SemanticModel",
        raw_name="CoreSales.SemanticModel",
        model_format="TMDL",
        tables=["Orders", "Date"],
        measures={"Total Revenue": "Orders", "Order Count": "Orders"},
    )
    m_budget = DiscoveredModel(
        name="FinanceBudget",
        path=Path(f"/{root_name}/FinanceBudget.SemanticModel"),
        rel_path="FinanceBudget.SemanticModel",
        raw_name="FinanceBudget.SemanticModel",
        model_format="BIM",
        tables=["Budget"],
        measures={"Target Amount": "Budget"},
    )

    v1 = VisualDefinition(
        visual_id="vis1",
        visual_type="card",
        title="Revenue",
        calculation_context=CalculationContext(
            evaluated_metrics=[
                EvaluatedMetric(
                    table="Orders",
                    field="Total Revenue",
                    field_type="MEASURE",
                    role="Values",
                    model_key="Orders[Total Revenue]",
                )
            ]
        ),
    )
    v2 = VisualDefinition(
        visual_id="vis2",
        visual_type="barChart",
        title="Budget Variance",
        calculation_context=CalculationContext(
            evaluated_metrics=[
                EvaluatedMetric(
                    table="Budget",
                    field="Target Amount",
                    field_type="MEASURE",
                    role="Y",
                    model_key="Budget[Target Amount]",
                )
            ]
        ),
    )
    v_static = VisualDefinition(
        visual_id="vis3",
        visual_type="textbox",
        title="Header Note",
        calculation_context=CalculationContext(),
    )
    page_1 = PageDefinition(
        page_id="p1",
        display_name="Executive Summary",
        page_number=1,
        visuals=[v1, v2, v_static],
    )
    page_2 = PageDefinition(
        page_id="p2",
        display_name="Detail View",
        page_number=2,
        visuals=[],
    )
    rep_obj = PBIPReportModel(
        report_name="Exec: Sales & Budget%",
        format="PBIR",
        source_path=f"/{root_name}/Exec_Sales.Report",
        pages=[page_1, page_2],
    )
    report = DiscoveredReport(
        name="Exec: Sales & Budget%",
        path=Path(f"/{root_name}/Exec_Sales.Report"),
        rel_path="Exec_Sales.Report",
        raw_name="Exec_Sales.Report",
        report_format="PBIR",
        bound_model_id=m_core.artifact_id,
        bound_model_name="CoreSales",
        page_names=["Executive Summary", "Detail View"],
        report_obj=rep_obj,
    )
    scan = WorkspaceScanResult(
        root_path=Path(f"/{root_name}"),
        models={m_core.artifact_id: m_core, m_budget.artifact_id: m_budget},
        reports={report.artifact_id: report},
    )
    return scan, m_core, m_budget, report


class TestMarkdownCatalogFrontmatter(unittest.TestCase):
    """Tests YAML frontmatter emission and suppression on workspace and report catalog READMEs."""

    def test_workspace_catalog_frontmatter_fields_and_tags(self) -> None:
        scan, _, _, _ = _build_synthetic_workspace("Retail: EMEA%")
        cfg = DocGenConfig(output_format="markdown", include_yaml_frontmatter=True)

        md = WorkspaceIndexDocBuilder(scan, config=cfg).build_markdown()
        self.assertTrue(md.startswith("---\n"))

        fields, list_keys = _parse_frontmatter(md)
        self.assertEqual(list_keys, ["tags"])
        self.assertEqual(fields["doc_type"], "workspace_catalog")
        self.assertEqual(fields["workspace_name"], "Retail: EMEA%")
        self.assertEqual(fields["models_count"], 2)
        self.assertEqual(fields["reports_count"], 1)
        self.assertEqual(fields["tables_count"], 3)
        self.assertEqual(fields["measures_count"], 3)

        tags = fields["tags"]
        self.assertIn("workspace", tags)
        self.assertIn("catalog", tags)
        self.assertIn("pbip", tags)
        self.assertIn("Retail_EMEA", tags)
        for tag in tags:
            self.assertFalse(tag.endswith("_"), f"Tag must not have trailing underscore: {tag!r}")

    def test_workspace_catalog_omits_frontmatter_when_disabled(self) -> None:
        scan, _, _, _ = _build_synthetic_workspace("Enterprise_BI")
        cfg = DocGenConfig(output_format="markdown", include_yaml_frontmatter=False)

        md = WorkspaceIndexDocBuilder(scan, config=cfg).build_markdown()
        self.assertFalse(md.startswith("---"))
        self.assertTrue(md.startswith("# Enterprise_BI - Workspace Documentation Catalog"))

    def test_report_catalog_frontmatter_fields_and_escaping(self) -> None:
        scan, m_core, _, report = _build_synthetic_workspace("Retail: EMEA%")
        cfg = DocGenConfig(
            output_format="markdown",
            include_yaml_frontmatter=True,
            project_name="Finance Suite",
        )

        md = ReportDocBuilder(report, scan, bound_model=m_core, config=cfg).build_markdown()
        self.assertTrue(md.startswith("---\n"))

        fields, list_keys = _parse_frontmatter(md)
        self.assertEqual(list_keys, ["tags"])
        self.assertEqual(fields["doc_type"], "report_catalog")
        self.assertEqual(fields["workspace_name"], "Retail: EMEA%")
        self.assertEqual(fields["pbip_project"], "Finance Suite")
        self.assertEqual(fields["format"], "PBIR")
        self.assertEqual(fields["pages_count"], 2)
        self.assertEqual(fields["visuals_count"], 2)
        self.assertEqual(fields["referenced_models_count"], 2)

        tags = fields["tags"]
        self.assertIn("report", tags)
        self.assertIn("catalog", tags)
        self.assertIn("pbip", tags)
        self.assertIn("Retail_EMEA", tags)
        self.assertIn("Finance_Suite", tags)
        self.assertIn("Exec_Sales_Budget", tags)
        self.assertIn("PBIR", tags)
        for tag in tags:
            self.assertFalse(tag.endswith("_"), f"Tag must not have trailing underscore: {tag!r}")

    def test_report_catalog_omits_frontmatter_when_disabled(self) -> None:
        scan, m_core, _, report = _build_synthetic_workspace("Enterprise_BI")
        cfg = DocGenConfig(output_format="markdown", include_yaml_frontmatter=False)

        md = ReportDocBuilder(report, scan, bound_model=m_core, config=cfg).build_markdown()
        self.assertFalse(md.startswith("---"))
        self.assertTrue(md.startswith("# Report: Exec: Sales & Budget%"))

    def test_end_to_end_samples_and_cli_no_frontmatter_toggle(self) -> None:
        samples_dir = Path(__file__).resolve().parent.parent / "samples"
        self.assertTrue(samples_dir.is_dir())

        scan = CodebaseScanner(samples_dir).scan(populate_symbols=True)

        # 1. Default (include_yaml_frontmatter=True)
        docs_with_fm = WorkspaceDocGenerator(
            DocGenConfig(output_format="markdown", include_yaml_frontmatter=True)
        ).generate_all_markdown_documents(scan)

        ws_fields, ws_lists = _parse_frontmatter(docs_with_fm["README.md"])
        self.assertEqual(ws_lists, ["tags"])
        self.assertEqual(ws_fields["doc_type"], "workspace_catalog")
        self.assertEqual(ws_fields["workspace_name"], "samples")
        self.assertGreaterEqual(ws_fields["models_count"], 1)
        self.assertGreaterEqual(ws_fields["reports_count"], 1)
        self.assertGreater(ws_fields["tables_count"], 0)
        self.assertGreater(ws_fields["measures_count"], 0)

        rep_readme_keys = [k for k in docs_with_fm if k.startswith("reports/") and k.endswith("/README.md")]
        self.assertGreaterEqual(len(rep_readme_keys), 1)
        for rep_key in rep_readme_keys:
            rep_fields, rep_lists = _parse_frontmatter(docs_with_fm[rep_key])
            self.assertEqual(rep_lists, ["tags"])
            self.assertEqual(rep_fields["doc_type"], "report_catalog")
            self.assertEqual(rep_fields["workspace_name"], "samples")
            self.assertIn("pbip_project", rep_fields)
            self.assertIn("format", rep_fields)
            self.assertIn("pages_count", rep_fields)
            self.assertIn("visuals_count", rep_fields)
            self.assertIn("referenced_models_count", rep_fields)

        # 2. CLI --no-frontmatter end-to-end check
        with tempfile.TemporaryDirectory() as tmpdir:
            rc = cli_main([
                "docgen",
                str(samples_dir),
                "-o",
                tmpdir,
                "-f",
                "markdown",
                "--no-frontmatter",
            ])
            self.assertEqual(rc, 0)
            out_root = Path(tmpdir)
            ws_no_fm = (out_root / "README.md").read_text(encoding="utf-8")
            self.assertFalse(ws_no_fm.startswith("---"))

            for rep_key in rep_readme_keys:
                rep_no_fm = (out_root / rep_key).read_text(encoding="utf-8")
                self.assertFalse(rep_no_fm.startswith("---"))


if __name__ == "__main__":
    unittest.main()
