"""
Unit and end-to-end tests for Cross-Model Identity Resolution Hierarchy
and removal of duplicated EXTERNALMEASURE / DirectQuery to AS regexes from docgen/.
100% Python Standard Library.
"""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from pbip_doc.codebase_scanner import CodebaseScanner, DiscoveredModel, WorkspaceScanResult
from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.route_manifest import RouteManifest
from pbip_doc.docgen.workspace_engine import WorkspaceDocGenerator
from pbip_doc.parser import PBIPParser


def _write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _create_tmdl_model(root: Path, model_name: str, tables_tmdl: dict, expressions_tmdl: str = "") -> Path:
    model_dir = root / f"{model_name}.SemanticModel"
    def_dir = model_dir / "definition"
    _write_file(def_dir / "model.tmdl", "model Model\n\tculture: en-US\n")
    if expressions_tmdl:
        _write_file(def_dir / "expressions.tmdl", expressions_tmdl)
    for t_file, content in tables_tmdl.items():
        _write_file(def_dir / "tables" / f"{t_file}.tmdl", content)
    return model_dir


def _create_pbir_report(root: Path, report_name: str, bound_model_rel_path: str, visual_fields: list) -> Path:
    rep_dir = root / f"{report_name}.Report"
    _write_file(
        rep_dir / "definition.pbir",
        json.dumps({
            "version": "4.0",
            "datasetReference": {
                "byPath": {"path": bound_model_rel_path}
            },
        }),
    )
    page_dir = rep_dir / "definition" / "pages" / "page1"
    _write_file(
        page_dir / "page.json",
        json.dumps({"name": "page1", "displayName": "Executive View", "width": 1280, "height": 720}),
    )
    projections = []
    for f_type, entity, prop in visual_fields:
        if f_type == "measure":
            projections.append({
                "field": {
                    "Measure": {
                        "Expression": {"SourceRef": {"Entity": entity}},
                        "Property": prop,
                    }
                }
            })
        else:
            projections.append({
                "field": {
                    "Column": {
                        "Expression": {"SourceRef": {"Entity": entity}},
                        "Property": prop,
                    }
                }
            })
    _write_file(
        page_dir / "visuals" / "vis1" / "visual.json",
        json.dumps({
            "name": "vis1",
            "position": {"x": 10, "y": 10, "width": 400, "height": 300},
            "visual": {
                "visualType": "tableEx",
                "query": {"queryState": {"Values": {"projections": projections}}},
            },
        }),
    )
    return rep_dir


class TestCrossModelIdentity(unittest.TestCase):
    """Covers 3-level cross-model identity resolution and EXTERNALMEASURE parsing centralization."""

    def test_tmdl_and_tmsl_lineage_tag_and_inherited_measure_parsing(self):
        """Parses lineageTag, sourceLineageTag (table, column, measure) and inherited_measure_name in TMDL & TMSL."""
        parser = PBIPParser()

        # 1. TMDL parsing
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_dir = _create_tmdl_model(
                root,
                "Composite_TMDL",
                {
                    "Dim_Customer (2)": (
                        "table 'Dim_Customer (2)'\n"
                        "\tlineageTag: C1111111-1111-1111-1111-111111111111\n"
                        "\tsourceLineageTag: B1111111-1111-1111-1111-111111111111\n"
                        "\n"
                        "\tmeasure 'Total Sales (2)' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DirectQuery to AS - Upstream_B\")\n"
                        "\t\tlineageTag: C2222222-2222-2222-2222-222222222222\n"
                        "\t\tsourceLineageTag: B2222222-2222-2222-2222-222222222222\n"
                        "\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\t\tlineageTag: C3333333-3333-3333-3333-333333333333\n"
                        "\t\tsourceLineageTag: B3333333-3333-3333-3333-333333333333\n"
                        "\n"
                        "\tpartition 'Dim_Customer (2)' = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Upstream_B'\n"
                    )
                },
            )
            parsed = parser.parse(str(model_dir))
            d = parsed.to_dict()

            self.assertEqual(len(d["tables"]), 1)
            tbl = d["tables"][0]
            self.assertEqual(tbl["name"], "Dim_Customer (2)")
            self.assertEqual(tbl["lineage_tag"], "C1111111-1111-1111-1111-111111111111")
            self.assertEqual(tbl["source_lineage_tag"], "B1111111-1111-1111-1111-111111111111")
            self.assertEqual(tbl["inherited_entity_name"], "Dim_Customer")

            col = tbl["columns"][0]
            self.assertEqual(col["lineage_tag"], "C3333333-3333-3333-3333-333333333333")
            self.assertEqual(col["source_lineage_tag"], "B3333333-3333-3333-3333-333333333333")

            meas = d["measures"][0]
            self.assertEqual(meas["name"], "Total Sales (2)")
            self.assertEqual(meas["lineage_tag"], "C2222222-2222-2222-2222-222222222222")
            self.assertEqual(meas["source_lineage_tag"], "B2222222-2222-2222-2222-222222222222")
            self.assertEqual(meas["inherited_measure_name"], "Total Sales")

        # 2. TMSL (model.bim) parsing
        bim_dict = {
            "compatibilityLevel": 1600,
            "model": {
                "culture": "en-US",
                "tables": [
                    {
                        "name": "Dim_Customer (2)",
                        "lineageTag": "T1111111-AAAA",
                        "sourceLineageTag": "S1111111-BBBB",
                        "columns": [
                            {
                                "name": "CustomerKey",
                                "dataType": "int64",
                                "lineageTag": "T3333333-AAAA",
                                "sourceLineageTag": "S3333333-BBBB",
                            }
                        ],
                        "measures": [
                            {
                                "name": "Total Sales (2)",
                                "expression": 'EXTERNALMEASURE("Total Sales", DOUBLE, "DirectQuery to AS - Upstream_B")',
                                "lineageTag": "T2222222-AAAA",
                                "sourceLineageTag": "S2222222-BBBB",
                            }
                        ],
                        "partitions": [
                            {
                                "name": "Dim_Customer (2)",
                                "mode": "directQuery",
                                "source": {
                                    "type": "entity",
                                    "entityName": "Dim_Customer",
                                    "expressionSource": "DirectQuery to AS - Upstream_B",
                                },
                            }
                        ],
                    }
                ],
            },
        }
        bim_parsed = parser.parse_bim_dict(bim_dict, model_name="Composite_BIM")
        bd = bim_parsed.to_dict()
        btbl = bd["tables"][0]
        self.assertEqual(btbl["lineage_tag"], "T1111111-AAAA")
        self.assertEqual(btbl["source_lineage_tag"], "S1111111-BBBB")
        self.assertEqual(btbl["columns"][0]["lineage_tag"], "T3333333-AAAA")
        self.assertEqual(btbl["columns"][0]["source_lineage_tag"], "S3333333-BBBB")
        bmeas = bd["measures"][0]
        self.assertEqual(bmeas["lineage_tag"], "T2222222-AAAA")
        self.assertEqual(bmeas["source_lineage_tag"], "S2222222-BBBB")
        self.assertEqual(bmeas["inherited_measure_name"], "Total Sales")

    def test_composite_with_homonymous_upstreams_level1_guid_zero404_and_ui(self):
        """
        Composite model connected to two upstreams (Upstream_A and Upstream_B) that both define
        Dim_Customer and [Total Sales]. Verifies Level 1 GUID resolution, Zero-404 links in both
        Markdown & HTML (including bound report visuals), and Origin reference display.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            out_dir = Path(tmpdir) / "out_docs"

            _create_tmdl_model(
                root,
                "Upstream_A",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tlineageTag: AAAA0001-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Total Sales' = SUM(Dim_Customer[SalesA])\n"
                        "\t\tlineageTag: AAAA0002-0000-0000-0000-000000000002\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tcolumn SalesA\n"
                        "\t\tdataType: double\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Upstream_B",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tlineageTag: BBBB0001-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Total Sales' = SUM(Dim_Customer[SalesB])\n"
                        "\t\tlineageTag: BBBB0002-0000-0000-0000-000000000002\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tcolumn SalesB\n"
                        "\t\tdataType: double\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Composite_Hub",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tlineageTag: CCCC0001-0000-0000-0000-000000000001\n"
                        "\tsourceLineageTag: aaaa0001-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Total Sales' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DatabaseQuery\")\n"
                        "\t\tlineageTag: CCCC0002-0000-0000-0000-000000000002\n"
                        "\t\tsourceLineageTag: aaaa0002-0000-0000-0000-000000000002\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition Dim_Customer = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: DatabaseQuery\n"
                    ),
                    "Dim_Customer (2)": (
                        "table 'Dim_Customer (2)'\n"
                        "\tlineageTag: CCCC0003-0000-0000-0000-000000000003\n"
                        "\tsourceLineageTag: bbbb0001-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Total Sales (2)' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DatabaseQuery\")\n"
                        "\t\tlineageTag: CCCC0004-0000-0000-0000-000000000004\n"
                        "\t\tsourceLineageTag: bbbb0002-0000-0000-0000-000000000002\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition 'Dim_Customer (2)' = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: DatabaseQuery\n"
                    ),
                    "LocalKPI": (
                        "table LocalKPI\n"
                        "\tmeasure 'Combined Sales' = [Total Sales] + [Total Sales (2)]\n"
                        "\tcolumn Dummy\n"
                        "\t\tdataType: string\n"
                    ),
                },
            )
            _create_pbir_report(
                root,
                "Composite_Report",
                "../Composite_Hub.SemanticModel",
                [
                    ("column", "Dim_Customer (2)", "CustomerKey"),
                    ("measure", "Dim_Customer (2)", "Total Sales (2)"),
                ],
            )

            # Test both include_inherited_entities=False and True
            for inc_inh in (False, True):
                sub_out = out_dir / ("inc_true" if inc_inh else "inc_false")
                cfg = DocGenConfig(
                    output_dir=str(sub_out),
                    output_format="both",
                    include_inherited_entities=inc_inh,
                )
                scanner = CodebaseScanner(root, config=cfg)
                scan_res = scanner.scan()

                comp_dm = scan_res.get_model("Composite_Hub")
                self.assertIsNotNone(comp_dm)

                # Level 1 GUID resolution in WorkspaceScanResult
                orig_dm_a, orig_tbl_a, _ = scan_res.resolve_inherited_table(comp_dm, "Dim_Customer")
                orig_dm_b, orig_tbl_b, _ = scan_res.resolve_inherited_table(comp_dm, "Dim_Customer (2)")
                self.assertEqual(orig_dm_a.name, "Upstream_A")
                self.assertEqual(orig_tbl_a, "Dim_Customer")
                self.assertEqual(orig_dm_b.name, "Upstream_B")
                self.assertEqual(orig_tbl_b, "Dim_Customer")

                orig_m_dm_b, orig_m_name_b, orig_m_tbl_b, _ = scan_res.resolve_inherited_measure(
                    comp_dm, "Total Sales (2)"
                )
                self.assertEqual(orig_m_dm_b.name, "Upstream_B")
                self.assertEqual(orig_m_name_b, "Total Sales")
                self.assertEqual(orig_m_tbl_b, "Dim_Customer")

                # find_table / find_measure honor Level 1 GUID match
                found_tbl_models = scan_res.find_table("Dim_Customer (2)", preferred_model="Composite_Hub")
                self.assertEqual(found_tbl_models[0].name, "Upstream_B")
                found_meas_models = scan_res.find_measure("Total Sales (2)", preferred_model="Composite_Hub")
                self.assertEqual(found_meas_models[0][0].name, "Upstream_B")

                # Generate full workspace docs (Markdown + HTML)
                engine = WorkspaceDocGenerator(config=cfg)
                engine.write_to_directory(scan_res, str(sub_out))

                html_root = sub_out / "html"
                md_root = sub_out / "markdown"

                # Verify Zero-404 and Zero-JS across ALL generated HTML files
                for html_file in html_root.rglob("*.html"):
                    txt = html_file.read_text(encoding="utf-8")
                    self.assertNotIn("<script", txt.lower(), f"Zero-JS violation in {html_file}")
                    for href in re.findall(r'href="([^"]+)"', txt):
                        if href.startswith(("http://", "https://", "#", "mailto:")):
                            continue
                        clean_href = href.split("#")[0].split("?")[0]
                        target_path = (html_file.parent / clean_href).resolve()
                        self.assertTrue(
                            target_path.exists(),
                            f"Broken HTML link '{href}' in {html_file} (resolved: {target_path})",
                        )

                # Verify Zero-404 across ALL generated Markdown files
                for md_file in md_root.rglob("*.md"):
                    txt = md_file.read_text(encoding="utf-8")
                    for target in re.findall(r'\]\(([^)]+)\)', txt):
                        if target.startswith(("http://", "https://", "#", "mailto:")):
                            continue
                        clean_t = target.split("#")[0].split("?")[0]
                        if not clean_t:
                            continue
                        target_path = (md_file.parent / clean_t).resolve()
                        self.assertTrue(
                            target_path.exists(),
                            f"Broken MD link '{target}' in {md_file} (resolved: {target_path})",
                        )

                # Check Model Overview (HTML & MD) for Origin reference
                comp_idx_html = (html_root / "models" / "Composite_Hub" / "index.html").read_text(encoding="utf-8")
                comp_idx_md = (md_root / "models" / "Composite_Hub" / "README.md").read_text(encoding="utf-8")
                self.assertIn("Origin: `Dim_Customer`", comp_idx_md)
                self.assertIn("Origin: `[Total Sales]`", comp_idx_md)

                if not inc_inh:
                    # Direct cross-model links in MD overview point to Upstream_B (not Upstream_A)
                    self.assertIn("../Upstream_B/tables/Dim_Customer.md", comp_idx_md)
                    self.assertIn("../Upstream_B/measures/Dim_Customer/Total_Sales.md", comp_idx_md)
                    # HTML overview upstream models section lists both Upstream_A and Upstream_B
                    self.assertIn("Upstream_A", comp_idx_html)
                    self.assertIn("Upstream_B", comp_idx_html)

                    # Measure Combined Sales dependencies show local alias + link to Upstream_B + Origin
                    comb_html = (
                        html_root / "models" / "Composite_Hub" / "measures" / "LocalKPI" / "Combined_Sales.html"
                    ).read_text(encoding="utf-8")
                    comb_md = (
                        md_root / "models" / "Composite_Hub" / "measures" / "LocalKPI" / "Combined_Sales.md"
                    ).read_text(encoding="utf-8")
                    self.assertIn("../../../Upstream_B/measures/Dim_Customer/Total_Sales.html", comb_html)
                    self.assertIn("Origin: [Total Sales]", comb_html)
                    self.assertIn("../../../Upstream_B/measures/Dim_Customer/Total_Sales.md", comb_md)
                    self.assertIn("Origin: `[Total Sales]`", comb_md)

                    # Bound report visual resolves Dim_Customer (2) & Total Sales (2) to Upstream_B
                    rep_vis_html = (
                        html_root / "reports" / "Composite_Report" / "visuals" / "Executive_View.html"
                    ).read_text(encoding="utf-8")
                    rep_vis_md = (
                        md_root / "reports" / "Composite_Report" / "visuals" / "Executive_View.md"
                    ).read_text(encoding="utf-8")
                    self.assertIn("../../../models/Upstream_B/tables/Dim_Customer.html", rep_vis_html)
                    self.assertIn("../../../models/Upstream_B/measures/Dim_Customer/Total_Sales.html", rep_vis_html)
                    self.assertIn("../../../models/Upstream_B/tables/Dim_Customer.md", rep_vis_md)
                    self.assertIn("../../../models/Upstream_B/measures/Dim_Customer/Total_Sales.md", rep_vis_md)
                else:
                    # With include_inherited_entities=True, HTML Model Overview & local table page show Origin badges
                    self.assertIn("Dim_Customer (2)", comp_idx_html)
                    self.assertIn("Origin: Dim_Customer", comp_idx_html)
                    self.assertIn("Origin: [Total Sales]", comp_idx_html)
                    tbl_html = (
                        html_root / "models" / "Composite_Hub" / "tables" / "Dim_Customer_2.html"
                    ).read_text(encoding="utf-8")
                    tbl_md = (
                        md_root / "models" / "Composite_Hub" / "tables" / "Dim_Customer_2.md"
                    ).read_text(encoding="utf-8")
                    self.assertIn("../../Upstream_B/tables/Dim_Customer.html", tbl_html)
                    self.assertIn("Origin: Dim_Customer", tbl_html)
                    self.assertIn("../../Upstream_B/tables/Dim_Customer.md", tbl_md)
                    self.assertIn("Origin: `Dim_Customer`", tbl_md)

    def test_multi_hop_composite_chain_case_insensitive_guid(self):
        """Multi-hop composite chain A -> B -> C resolves via case-insensitive GUID matching."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_tmdl_model(
                root,
                "Model_A",
                {
                    "Dim_Product": (
                        "table Dim_Product\n"
                        "\tlineageTag: 1111AAAA-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Net Margin' = SUM(Dim_Product[Price])\n"
                        "\t\tlineageTag: 2222AAAA-0000-0000-0000-000000000002\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_B",
                {
                    "Product_B": (
                        "table Product_B\n"
                        "\tlineageTag: 3333BBBB-0000-0000-0000-000000000003\n"
                        "\tsourceLineageTag: 1111aaaa-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Margin_B' = EXTERNALMEASURE(\"Net Margin\", DOUBLE, \"DirectQuery to AS - Model_A\")\n"
                        "\t\tlineageTag: 4444BBBB-0000-0000-0000-000000000004\n"
                        "\t\tsourceLineageTag: 2222aaaa-0000-0000-0000-000000000002\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                        "\tpartition Product_B = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Product\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_A'\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_C",
                {
                    "Product_C": (
                        "table Product_C\n"
                        "\tlineageTag: 5555CCCC-0000-0000-0000-000000000005\n"
                        "\tsourceLineageTag: 3333bbbb-0000-0000-0000-000000000003\n"
                        "\tmeasure 'Margin_C' = EXTERNALMEASURE(\"Margin_B\", DOUBLE, \"DirectQuery to AS - Model_B\")\n"
                        "\t\tlineageTag: 6666CCCC-0000-0000-0000-000000000006\n"
                        "\t\tsourceLineageTag: 4444bbbb-0000-0000-0000-000000000004\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                        "\tpartition Product_C = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Product_B\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_B'\n"
                    )
                },
            )

            cfg = DocGenConfig(include_inherited_entities=False)
            scan_res = CodebaseScanner(root, config=cfg).scan()
            dm_c = scan_res.get_model("Model_C")
            self.assertIsNotNone(dm_c)

            orig_t_dm, orig_t_name, _ = scan_res.resolve_inherited_table(dm_c, "Product_C")
            self.assertEqual(orig_t_dm.name, "Model_A")
            self.assertEqual(orig_t_name, "Dim_Product")

            orig_m_dm, orig_m_name, orig_m_tbl, _ = scan_res.resolve_inherited_measure(dm_c, "Margin_C")
            self.assertEqual(orig_m_dm.name, "Model_A")
            self.assertEqual(orig_m_name, "Net Margin")
            self.assertEqual(orig_m_tbl, "Dim_Product")

            manifest = RouteManifest.build(scan_result=scan_res, config=cfg, is_workspace=True)
            t_target = manifest.resolve_table("Product_C", preferred_model="Model_C")
            m_target = manifest.resolve_measure("Margin_C", table_name="Product_C", preferred_model="Model_C")
            self.assertIsNotNone(t_target)
            self.assertEqual(t_target.canonical_path, "models/Model_A/tables/Dim_Product")
            self.assertIsNotNone(m_target)
            self.assertEqual(m_target.canonical_path, "models/Model_A/measures/Dim_Product/Net_Margin")

    def test_external_model_out_of_workspace_level2_uses_origin_name(self):
        """
        Level 2 fallback for an external model outside the workspace (external_doc_paths):
        URL MUST use the remote origin name (Dim_Customer / Total_Sales), NOT the renamed local alias.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_tmdl_model(
                root,
                "Composite_Ext",
                {
                    "Dim_Customer (2)": (
                        "table 'Dim_Customer (2)'\n"
                        "\tlineageTag: E1111111-0000\n"
                        "\tsourceLineageTag: F1111111-0000\n"
                        "\tmeasure 'Total Sales (2)' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DirectQuery to AS - External_DW\")\n"
                        "\t\tlineageTag: E2222222-0000\n"
                        "\t\tsourceLineageTag: F2222222-0000\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition 'Dim_Customer (2)' = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - External_DW'\n"
                    )
                },
            )
            cfg = DocGenConfig(
                include_inherited_entities=False,
                external_doc_paths={"External_DW": "https://docs.corp.local/External_DW"},
            )
            scan_res = CodebaseScanner(root, config=cfg).scan()
            manifest = RouteManifest.build(scan_result=scan_res, config=cfg, is_workspace=True)

            t_target = manifest.resolve_table("Dim_Customer (2)", preferred_model="Composite_Ext")
            m_target = manifest.resolve_measure("Total Sales (2)", table_name="Dim_Customer (2)", preferred_model="Composite_Ext")

            self.assertIsNotNone(t_target)
            self.assertTrue(t_target.is_external)
            self.assertEqual(t_target.external_url, "https://docs.corp.local/External_DW")
            self.assertEqual(t_target.external_md_url, "https://docs.corp.local/External_DW")
            self.assertEqual(t_target.entity_name, "Dim_Customer")
            self.assertNotIn("Dim_Customer_2_", t_target.external_url)

            self.assertIsNotNone(m_target)
            self.assertTrue(m_target.is_external)
            self.assertEqual(m_target.external_url, "https://docs.corp.local/External_DW")
            self.assertEqual(m_target.external_md_url, "https://docs.corp.local/External_DW")
            self.assertEqual(m_target.entity_name, "Total Sales")
            self.assertNotIn("Total_Sales_2_", m_target.external_url)

    def test_populate_model_symbols_from_dict_indexes_lineage_tags(self):
        """Verifies _populate_model_symbols_from_dict populates all GUID identity indexes from canonical JSON."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            json_path = root / "ExtractedModel.json"
            payload = {
                "model_name": "ExtractedModel",
                "source_format": "TMDL",
                "tables": [
                    {
                        "name": "Dim_Customer (2)",
                        "role": "DIMENSION",
                        "is_inherited": True,
                        "inherited_model_name": "Upstream_B",
                        "inherited_entity_name": "Dim_Customer",
                        "lineage_tag": "ABCD-1111",
                        "source_lineage_tag": "EFGH-2222",
                    }
                ],
                "measures": [
                    {
                        "name": "Total Sales (2)",
                        "table": "Dim_Customer (2)",
                        "is_inherited": True,
                        "is_external_measure": True,
                        "inherited_model_name": "Upstream_B",
                        "inherited_measure_name": "Total Sales",
                        "lineage_tag": "ABCD-3333",
                        "source_lineage_tag": "EFGH-4444",
                    }
                ],
            }
            json_path.write_text(json.dumps(payload), encoding="utf-8")
            scan_res = CodebaseScanner(json_path).scan()
            dm = scan_res.get_model("ExtractedModel")
            self.assertIsNotNone(dm)
            self.assertEqual(dm.table_lineage_tags.get("abcd-1111"), "Dim_Customer (2)")
            self.assertEqual(dm.table_source_lineage_tags.get("Dim_Customer (2)"), "efgh-2222")
            self.assertEqual(dm.table_source_lineage_tags_rev.get("efgh-2222"), "Dim_Customer (2)")
            self.assertEqual(dm.inherited_table_entities.get("Dim_Customer (2)"), "Dim_Customer")
            self.assertEqual(dm.measure_lineage_tags.get("abcd-3333"), ("Total Sales (2)", "Dim_Customer (2)"))
            self.assertEqual(dm.measure_source_lineage_tags.get("Total Sales (2)"), "efgh-4444")
            self.assertEqual(dm.inherited_measure_names.get("Total Sales (2)"), "Total Sales")

    def test_no_duplicated_externalmeasure_regex_in_docgen(self):
        """Ensures docgen/utils.py, docgen/config.py and docgen/route_manifest.py have zero EXTERNALMEASURE regexes."""
        docgen_dir = Path(__file__).resolve().parent.parent / "pbip_doc" / "docgen"
        for fname in ("utils.py", "config.py", "route_manifest.py"):
            content = (docgen_dir / fname).read_text(encoding="utf-8")
            self.assertNotIn("RE_EXTERNALMEASURE", content, f"RE_EXTERNALMEASURE still present in {fname}")
            self.assertNotIn("RE_DIRECTQUERY_AS_SOURCE", content, f"RE_DIRECTQUERY_AS_SOURCE still present in {fname}")
            self.assertIsNone(
                re.search(r're\.(?:compile|search|match)\s*\([^)]*EXTERNALMEASURE', content, re.IGNORECASE),
                f"Inline EXTERNALMEASURE regex found in {fname}",
            )

    def test_unconfigured_external_inherited_does_not_leak_to_homonymous_workspace_model(self):
        """
        Workspace has Upstream_A (with Dim_Customer & [Total Sales]) and Composite_M
        (which inherits Dim_Customer & [Total Sales] from External_Unconfigured_Model NOT in workspace
        and without external_doc_paths). Neither RouteManifest nor HtmlIndexBuilder nor IndexDocBuilder
        may emit false links to Upstream_A/tables/Dim_Customer or Upstream_A/measures/.../Total_Sales.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            out_dir = root / "out_docs"

            _create_tmdl_model(
                root,
                "Upstream_A",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tlineageTag: AAAA1111-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Total Sales' = SUM(Dim_Customer[Amount])\n"
                        "\t\tlineageTag: AAAA2222-0000-0000-0000-000000000002\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tcolumn Amount\n"
                        "\t\tdataType: double\n"
                    )
                },
            )

            _create_tmdl_model(
                root,
                "Composite_M",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tlineageTag: CCCC1111-0000-0000-0000-000000000001\n"
                        "\tsourceLineageTag: EEEE1111-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Total Sales' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DirectQuery to AS - External_Unconfigured_Model\")\n"
                        "\t\tlineageTag: CCCC2222-0000-0000-0000-000000000002\n"
                        "\t\tsourceLineageTag: EEEE2222-0000-0000-0000-000000000002\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition Dim_Customer = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - External_Unconfigured_Model'\n"
                    ),
                    "Fact_Local": (
                        "table Fact_Local\n"
                        "\tmeasure 'Local KPI' = [Total Sales] + 1\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                    ),
                },
            )
            _write_file(
                root / "Composite_M.SemanticModel" / "definition" / "relationships.tmdl",
                (
                    "relationship r_cust_fact\n"
                    "\tfromColumn: Fact_Local.CustomerKey\n"
                    "\ttoColumn: Dim_Customer.CustomerKey\n"
                ),
            )

            cfg = DocGenConfig(
                output_dir=str(out_dir),
                output_format="both",
                include_inherited_entities=False,
            )
            scan_res = CodebaseScanner(root, config=cfg).scan()
            manifest = RouteManifest.build(scan_result=scan_res, config=cfg, is_workspace=True)

            # 1. Model-scoped & blocked checks in RouteManifest (no fallback to _tables_global/_measures_global)
            self.assertIsNone(manifest.resolve_table("Dim_Customer", preferred_model="Composite_M"))
            self.assertIsNone(
                manifest.resolve_measure("Total Sales", table_name="Dim_Customer", preferred_model="Composite_M")
            )
            self.assertIsNotNone(manifest.resolve_table("Dim_Customer", preferred_model="Upstream_A"))
            self.assertIsNotNone(
                manifest.resolve_measure("Total Sales", table_name="Dim_Customer", preferred_model="Upstream_A")
            )

            # 2. Generate both HTML and Markdown workspace documentation
            WorkspaceDocGenerator(config=cfg).write_to_directory(scan_res, str(out_dir))

            comp_idx_html_full = (out_dir / "html" / "models" / "Composite_M" / "index.html").read_text(encoding="utf-8")
            comp_idx_html = comp_idx_html_full.split("<main", 1)[1]
            comp_idx_md = (out_dir / "markdown" / "models" / "Composite_M" / "README.md").read_text(encoding="utf-8")
            kpi_html_full = (
                out_dir / "html" / "models" / "Composite_M" / "measures" / "Fact_Local" / "Local_KPI.html"
            ).read_text(encoding="utf-8")
            kpi_html = kpi_html_full.split("<main", 1)[1]
            kpi_md = (
                out_dir / "markdown" / "models" / "Composite_M" / "measures" / "Fact_Local" / "Local_KPI.md"
            ).read_text(encoding="utf-8")

            for doc_label, content in (
                ("Composite_M/index.html <main>", comp_idx_html),
                ("Composite_M/README.md", comp_idx_md),
                ("Local_KPI.html <main>", kpi_html),
                ("Local_KPI.md", kpi_md),
            ):
                self.assertNotIn("Upstream_A/tables/Dim_Customer", content, f"False table link in {doc_label}")
                self.assertNotIn("Upstream_A/measures/", content, f"False measure link in {doc_label}")
                self.assertNotIn("Upstream_A", content, f"Unexpected Upstream_A reference in {doc_label}")

            # Verify entities are still cataloged as plain text / unlinked remote items
            self.assertIn("Total Sales", kpi_html)
            self.assertIn("Total Sales", kpi_md)
            self.assertIn("Dim_Customer", comp_idx_md)
            self.assertIn("Total Sales", comp_idx_md)
            self.assertIn("Fact_Local", comp_idx_html)

    def test_blocked_workspace_upstream_does_not_bypass_zero404_via_external_base_url(self):
        """Excluded/blocked upstream entity in workspace must not fall back to external_docs_base_url."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()

            _create_tmdl_model(
                ws,
                "Upstream_A",
                {
                    "Dim_Secret": """table Dim_Secret
\tlineageTag: 10400000-0000-0000-0000-000000000001

\tmeasure 'Secret KPI' = 42
\t\tlineageTag: 10400000-0000-0000-0000-000000000002

\tcolumn SecretKey
\t\tdataType: int64
\t\tsourceColumn: SecretKey

\tpartition Dim_Secret = m
\t\tmode: import
\t\tsource =
\t\t\tlet Source = #table({"SecretKey"}, {{1}}) in Source
""",
                },
            )
            _create_tmdl_model(
                ws,
                "Composite_M",
                {
                    "Dim_Secret": """table Dim_Secret
\tlineageTag: 10400000-0000-0000-0000-000000000011
\tsourceLineageTag: 10400000-0000-0000-0000-000000000001

\tmeasure 'Secret KPI' = EXTERNALMEASURE("Secret KPI", INTEGER, "DirectQuery to AS - Upstream_A")
\t\tlineageTag: 10400000-0000-0000-0000-000000000012
\t\tsourceLineageTag: 10400000-0000-0000-0000-000000000002

\tcolumn SecretKey
\t\tdataType: int64
\t\tsourceColumn: SecretKey

\tpartition Dim_Secret = entity
\t\tmode: directQuery
\t\tsource
\t\t\tentityName: Dim_Secret
\t\t\texpressionSource: 'DirectQuery to AS - Upstream_A'
""",
                    "Fact_Local": """table Fact_Local
\tlineageTag: 10400000-0000-0000-0000-000000000020

\tcolumn Val
\t\tdataType: int64
\t\tsourceColumn: Val

\tpartition Fact_Local = m
\t\tmode: import
\t\tsource =
\t\t\tlet Source = #table({"Val"}, {{1}}) in Source
""",
                },
                expressions_tmdl="""expression 'DirectQuery to AS - Upstream_A' =
\tlet
\t\tSource = AnalysisServices.Database("powerbi://api.powerbi.com/v1.0/myorg/WS", "Upstream_A")
\tin
\t\tSource
""",
            )

            cfg = DocGenConfig(
                excluded_tables=["Dim_Secret"],
                external_docs_base_url="https://docs.example.com/pbi",
            )
            scan = CodebaseScanner(ws, config=cfg).scan(populate_symbols=True)
            out_dir = Path(tmp) / "out"
            WorkspaceDocGenerator(cfg).write_to_directory(scan, out_dir, output_format="both")

            comp_idx_md = (out_dir / "markdown" / "models" / "Composite_M" / "README.md").read_text(encoding="utf-8")
            comp_idx_html = (out_dir / "html" / "models" / "Composite_M" / "index.html").read_text(encoding="utf-8")

            self.assertNotIn("https://docs.example.com/pbi", comp_idx_md)
            self.assertNotIn("https://docs.example.com/pbi", comp_idx_html)

    def test_multihop_without_source_lineage_tag_converges_no_split_brain(self):
        """
        Multi-hop chain Model_C -> Model_B -> Model_A WITHOUT sourceLineageTag (Level 2/3).
        Verifies:
          - Model_C converges on deepest owner Model_A with inherited_via_model == "Model_B" (no split-brain).
          - Model_C.upstream_models contains a SINGLE row (Model_A, via_model == "Model_B").
          - Dual-Format (Markdown + HTML): direct links to Model_A + consistent via Model_B badge
            in Upstream Models and Data Model references, Zero-404 and Zero-JS.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "ws"
            out_dir = Path(tmpdir) / "out_docs"

            _create_tmdl_model(
                root,
                "Model_A",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tmeasure 'Total Sales' = SUM(Dim_Customer[SalesAmt])\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tcolumn SalesAmt\n"
                        "\t\tdataType: double\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_B",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tmeasure 'Total Sales' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DirectQuery to AS - Model_A\")\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition Dim_Customer = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_A'\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_C",
                {
                    "Dim_Customer": (
                        "table Dim_Customer\n"
                        "\tmeasure 'Total Sales' = EXTERNALMEASURE(\"Total Sales\", CURRENCY, \"DirectQuery to AS - Model_B\")\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition Dim_Customer = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_B'\n"
                    ),
                    "Local_KPI": (
                        "table Local_KPI\n"
                        "\tmeasure 'C_KPI' = [Total Sales] * 2\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                    ),
                },
            )

            cfg = DocGenConfig(
                output_dir=str(out_dir),
                output_format="both",
                include_inherited_entities=False,
            )
            scan_res = CodebaseScanner(root, config=cfg).scan()
            dm_c = scan_res.get_model("Model_C")
            self.assertIsNotNone(dm_c)

            # Domain convergence checks (no split-brain)
            c_tbl = next(t for t in dm_c.model_obj.tables if t.name == "Dim_Customer")
            self.assertEqual(c_tbl.inherited_model_name, "Model_A")
            self.assertEqual(c_tbl.target_model_slug, "Model_A")
            self.assertEqual(c_tbl.inherited_via_model, "Model_B")

            c_meas = next(m for m in dm_c.model_obj.measures if m.name == "Total Sales")
            self.assertEqual(c_meas.inherited_model_name, "Model_A")
            self.assertEqual(c_meas.target_model_slug, "Model_A")
            self.assertEqual(c_meas.inherited_via_model, "Model_B")

            # Single deepest upstream row in upstream_models
            ups = dm_c.model_obj.upstream_models
            self.assertEqual(len(ups), 1)
            self.assertEqual(ups[0].name, "Model_A")
            self.assertEqual(ups[0].via_model, "Model_B")
            self.assertTrue(ups[0].is_in_workspace)
            self.assertEqual(ups[0].target_model_slug, "Model_A")

            # Generate full workspace docs (Markdown + HTML)
            WorkspaceDocGenerator(config=cfg).write_to_directory(scan_res, str(out_dir))
            html_root = out_dir / "html"
            md_root = out_dir / "markdown"

            # Zero-404 & Zero-JS verification
            for html_file in html_root.rglob("*.html"):
                txt = html_file.read_text(encoding="utf-8")
                self.assertNotIn("<script", txt.lower(), f"Zero-JS violation in {html_file}")
                for href in re.findall(r'href="([^"]+)"', txt):
                    if href.startswith(("http://", "https://", "#", "mailto:")):
                        continue
                    clean_href = href.split("#")[0].split("?")[0]
                    target_path = (html_file.parent / clean_href).resolve()
                    self.assertTrue(target_path.exists(), f"Broken HTML link '{href}' in {html_file}")

            for md_file in md_root.rglob("*.md"):
                txt = md_file.read_text(encoding="utf-8")
                for target in re.findall(r'\]\(([^)]+)\)', txt):
                    if target.startswith(("http://", "https://", "#", "mailto:")):
                        continue
                    clean_t = target.split("#")[0].split("?")[0]
                    if not clean_t:
                        continue
                    target_path = (md_file.parent / clean_t).resolve()
                    self.assertTrue(target_path.exists(), f"Broken MD link '{target}' in {md_file}")

            # Dual-Format checks on Model_C overview
            c_idx_md = (md_root / "models" / "Model_C" / "README.md").read_text(encoding="utf-8")
            c_idx_html = (html_root / "models" / "Model_C" / "index.html").read_text(encoding="utf-8")

            self.assertIn("### Upstream Models", c_idx_md)
            up_section_md = c_idx_md.split("### Upstream Models", 1)[1].split("\n## ", 1)[0]
            self.assertIn("[**Model_A**](../Model_A/README.md) *(via `Model_B`)*", up_section_md)
            self.assertNotIn("[**Model_B**](../Model_B/README.md)", up_section_md)
            self.assertIn("../Model_A/tables/Dim_Customer.md", c_idx_md)
            self.assertIn("../Model_A/measures/Dim_Customer/Total_Sales.md", c_idx_md)

            self.assertIn("Upstream Models (1)", c_idx_html)
            up_section_html = c_idx_html.split("Upstream Models (1)", 1)[1].split("</div>", 1)[0]
            self.assertIn(
                '<a href="../Model_A/index.html"><strong>Model_A</strong></a> <span class="badge badge-dim">via Model_B</span>',
                up_section_html,
            )
            self.assertNotIn('<a href="../Model_B/index.html">', up_section_html)

            # Dual-Format checks on local measure C_KPI referencing inherited [Total Sales]
            kpi_md = (md_root / "models" / "Model_C" / "measures" / "Local_KPI" / "C_KPI.md").read_text(encoding="utf-8")
            kpi_html = (html_root / "models" / "Model_C" / "measures" / "Local_KPI" / "C_KPI.html").read_text(encoding="utf-8")

            self.assertIn("../../../Model_A/measures/Dim_Customer/Total_Sales.md", kpi_md)
            self.assertIn("*(via `Model_B`)*", kpi_md)
            self.assertIn("../../../Model_A/measures/Dim_Customer/Total_Sales.html", kpi_html)
            self.assertIn(
                '<a href="../../../Model_A/index.html"><strong>Model_A</strong></a> <span class="badge badge-dim">via Model_B</span>',
                kpi_html,
            )

    def test_multihop_with_source_lineage_tag_and_local_rename_dual_format(self):
        """
        Multi-hop chain Model_C -> Model_B -> Model_A WITH sourceLineageTag (Level 1)
        and local rename at each hop (Product_C -> Product_B -> Dim_Product; Margin_C -> Margin_B -> Net Margin).
        Verifies both Origin and via Model_B tags in Markdown and HTML, plus filter_excluded_tables preservation.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "ws"
            out_dir = Path(tmpdir) / "out_docs"

            _create_tmdl_model(
                root,
                "Model_A",
                {
                    "Dim_Product": (
                        "table Dim_Product\n"
                        "\tlineageTag: 1111AAAA-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Net Margin' = SUM(Dim_Product[Price])\n"
                        "\t\tlineageTag: 2222AAAA-0000-0000-0000-000000000002\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_B",
                {
                    "Product_B": (
                        "table Product_B\n"
                        "\tlineageTag: 3333BBBB-0000-0000-0000-000000000003\n"
                        "\tsourceLineageTag: 1111aaaa-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Margin_B' = EXTERNALMEASURE(\"Net Margin\", DOUBLE, \"DirectQuery to AS - Model_A\")\n"
                        "\t\tlineageTag: 4444BBBB-0000-0000-0000-000000000004\n"
                        "\t\tsourceLineageTag: 2222aaaa-0000-0000-0000-000000000002\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                        "\tpartition Product_B = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Product\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_A'\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_C",
                {
                    "Product_C": (
                        "table Product_C\n"
                        "\tlineageTag: 5555CCCC-0000-0000-0000-000000000005\n"
                        "\tsourceLineageTag: 3333bbbb-0000-0000-0000-000000000003\n"
                        "\tmeasure 'Margin_C' = EXTERNALMEASURE(\"Margin_B\", DOUBLE, \"DirectQuery to AS - Model_B\")\n"
                        "\t\tlineageTag: 6666CCCC-0000-0000-0000-000000000006\n"
                        "\t\tsourceLineageTag: 4444bbbb-0000-0000-0000-000000000004\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                        "\tpartition Product_C = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Product_B\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_B'\n"
                    ),
                    "Local_Exec": (
                        "table Local_Exec\n"
                        "\tmeasure 'Executive Margin' = [Margin_C] * 1.1\n"
                        "\tcolumn Dummy\n"
                        "\t\tdataType: string\n"
                    ),
                    "LocalDateTable_Temp": (
                        "table LocalDateTable_Temp\n"
                        "\tcolumn Date\n"
                        "\t\tdataType: dateTime\n"
                    ),
                },
            )

            cfg = DocGenConfig(
                output_dir=str(out_dir),
                output_format="both",
                include_inherited_entities=False,
            )
            scan_res = CodebaseScanner(root, config=cfg).scan()
            dm_c = scan_res.get_model("Model_C")
            self.assertIsNotNone(dm_c)

            self.assertEqual(len(dm_c.model_obj.upstream_models), 1)
            self.assertEqual(dm_c.model_obj.upstream_models[0].name, "Model_A")
            self.assertEqual(dm_c.model_obj.upstream_models[0].via_model, "Model_B")

            # Verify filter_excluded_tables preserves via_model
            dm_c.model_obj.filter_excluded_tables(lambda name: name == "LocalDateTable_Temp")
            self.assertEqual(len(dm_c.model_obj.upstream_models), 1)
            self.assertEqual(dm_c.model_obj.upstream_models[0].name, "Model_A")
            self.assertEqual(dm_c.model_obj.upstream_models[0].via_model, "Model_B")

            WorkspaceDocGenerator(config=cfg).write_to_directory(scan_res, str(out_dir))
            html_root = out_dir / "html"
            md_root = out_dir / "markdown"

            c_idx_md = (md_root / "models" / "Model_C" / "README.md").read_text(encoding="utf-8")
            c_idx_html = (html_root / "models" / "Model_C" / "index.html").read_text(encoding="utf-8")

            self.assertIn("[**Model_A**](../Model_A/README.md) *(via `Model_B`)*", c_idx_md)
            self.assertIn("Origin: `Dim_Product`", c_idx_md)
            self.assertIn("Origin: `[Net Margin]`", c_idx_md)
            self.assertIn(
                '<a href="../Model_A/index.html"><strong>Model_A</strong></a> <span class="badge badge-dim">via Model_B</span>',
                c_idx_html,
            )

            exec_md = (md_root / "models" / "Model_C" / "measures" / "Local_Exec" / "Executive_Margin.md").read_text(encoding="utf-8")
            exec_html = (html_root / "models" / "Model_C" / "measures" / "Local_Exec" / "Executive_Margin.html").read_text(encoding="utf-8")

            self.assertIn("../../../Model_A/measures/Dim_Product/Net_Margin.md", exec_md)
            self.assertIn("*(via `Model_B`)*", exec_md)
            self.assertIn("Origin: `[Net Margin]`", exec_md)

            self.assertIn("../../../Model_A/measures/Dim_Product/Net_Margin.html", exec_html)
            self.assertIn("Origin: [Net Margin]", exec_html)
            self.assertIn(
                '<a href="../../../Model_A/index.html"><strong>Model_A</strong></a> <span class="badge badge-dim">via Model_B</span>',
                exec_html,
            )

    def test_dual_format_overview_parity_inherited_false_and_true(self):
        """
        Dual-Format parity between Markdown README.md and HTML index.html
        in Model Overview for both include_inherited_entities=False and include_inherited_entities=True.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "ws"
            _create_tmdl_model(
                root,
                "Model_A",
                {
                    "Dim_Product": (
                        "table Dim_Product\n"
                        "\tlineageTag: a1030000-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Net Margin' = SUM(Dim_Product[Price])\n"
                        "\t\tlineageTag: a1030000-0000-0000-0000-000000000002\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                    )
                },
            )
            _create_tmdl_model(
                root,
                "Model_B",
                {
                    "Product_B": (
                        "table Product_B\n"
                        "\tlineageTag: b1030000-0000-0000-0000-000000000003\n"
                        "\tsourceLineageTag: a1030000-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Margin_B' = EXTERNALMEASURE(\"Net Margin\", DOUBLE, \"DirectQuery to AS - Model_A\")\n"
                        "\t\tlineageTag: b1030000-0000-0000-0000-000000000004\n"
                        "\t\tsourceLineageTag: a1030000-0000-0000-0000-000000000002\n"
                        "\tcolumn Price\n"
                        "\t\tdataType: double\n"
                        "\tpartition Product_B = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Product\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Model_A'\n"
                    ),
                    "Fact_Local": (
                        "table Fact_Local\n"
                        "\tmeasure 'Local_KPI' = [Margin_B] * 2\n"
                        "\tcolumn Val\n"
                        "\t\tdataType: int64\n"
                    ),
                },
            )

            # Case 1: include_inherited_entities=False
            out_false = Path(tmpdir) / "out_false"
            cfg_false = DocGenConfig(
                output_dir=str(out_false),
                output_format="both",
                include_inherited_entities=False,
            )
            scan_false = CodebaseScanner(root, config=cfg_false).scan()
            WorkspaceDocGenerator(config=cfg_false).write_to_directory(scan_false, str(out_false))

            # Inherited individual pages must NOT be generated
            self.assertFalse((out_false / "markdown" / "models" / "Model_B" / "tables" / "Product_B.md").exists())
            self.assertFalse((out_false / "html" / "models" / "Model_B" / "tables" / "Product_B.html").exists())
            self.assertFalse((out_false / "markdown" / "models" / "Model_B" / "measures" / "Product_B" / "Margin_B.md").exists())
            self.assertFalse((out_false / "html" / "models" / "Model_B" / "measures" / "Product_B" / "Margin_B.html").exists())

            b_md_false = (out_false / "markdown" / "models" / "Model_B" / "README.md").read_text(encoding="utf-8")
            b_html_false = (out_false / "html" / "models" / "Model_B" / "index.html").read_text(encoding="utf-8")

            # Both MD and HTML catalog inherited table & measure with remote links and Origin badges
            self.assertIn("../Model_A/tables/Dim_Product.md", b_md_false)
            self.assertIn("Origin: `Dim_Product`", b_md_false)
            self.assertIn("../Model_A/measures/Dim_Product/Net_Margin.md", b_md_false)
            self.assertIn("Origin: `[Net Margin]`", b_md_false)

            self.assertIn('href="../Model_A/tables/Dim_Product.html"', b_html_false)
            self.assertIn("Remote Entity", b_html_false)
            self.assertIn("Origin: Dim_Product", b_html_false)
            self.assertIn('href="../Model_A/measures/Dim_Product/Net_Margin.html"', b_html_false)
            self.assertIn("Remote Measure", b_html_false)
            self.assertIn("Origin: [Net Margin]", b_html_false)

            # Case 2: include_inherited_entities=True
            out_true = Path(tmpdir) / "out_true"
            cfg_true = DocGenConfig(
                output_dir=str(out_true),
                output_format="both",
                include_inherited_entities=True,
            )
            scan_true = CodebaseScanner(root, config=cfg_true).scan()
            WorkspaceDocGenerator(config=cfg_true).write_to_directory(scan_true, str(out_true))

            # Inherited individual pages MUST be generated
            b_tbl_md = out_true / "markdown" / "models" / "Model_B" / "tables" / "Product_B.md"
            b_tbl_html = out_true / "html" / "models" / "Model_B" / "tables" / "Product_B.html"
            b_meas_md = out_true / "markdown" / "models" / "Model_B" / "measures" / "Product_B" / "Margin_B.md"
            b_meas_html = out_true / "html" / "models" / "Model_B" / "measures" / "Product_B" / "Margin_B.html"
            self.assertTrue(b_tbl_md.exists())
            self.assertTrue(b_tbl_html.exists())
            self.assertTrue(b_meas_md.exists())
            self.assertTrue(b_meas_html.exists())

            b_md_true = (out_true / "markdown" / "models" / "Model_B" / "README.md").read_text(encoding="utf-8")
            b_html_true = (out_true / "html" / "models" / "Model_B" / "index.html").read_text(encoding="utf-8")

            # Local links + Origin badge in both MD and HTML (no Remote Measure / Remote Entity badges in HTML catalog)
            self.assertIn("tables/Product_B.md", b_md_true)
            self.assertIn("measures/Product_B/Margin_B.md", b_md_true)
            self.assertIn("Origin: `Dim_Product`", b_md_true)
            self.assertIn("Origin: `[Net Margin]`", b_md_true)

            self.assertIn('href="tables/Product_B.html"', b_html_true)
            self.assertIn('href="measures/Product_B/Margin_B.html"', b_html_true)
            self.assertIn("Origin: Dim_Product", b_html_true)
            self.assertIn("Origin: [Net Margin]", b_html_true)
            tables_section_html = b_html_true.split('id="index-tables-table"', 1)[1].split("</table>", 1)[0]
            measures_section_html = b_html_true.split('id="index-measures-table"', 1)[1].split("</table>", 1)[0]
            self.assertNotIn("Remote Entity", tables_section_html)
            self.assertNotIn("Remote Measure", measures_section_html)
            self.assertNotIn("Remote Entity", measures_section_html)

            # Measure doc description points to upstream Net_Margin with local measure name passed cleanly
            self.assertIn("../../../Model_A/measures/Dim_Product/Net_Margin.md", b_meas_md.read_text(encoding="utf-8"))
            self.assertIn("../../../Model_A/measures/Dim_Product/Net_Margin.html", b_meas_html.read_text(encoding="utf-8"))

    def test_zero404_guard_table_and_index_measures_with_external_base_url(self):
        """
        TableDocBuilder, HtmlTableBuilder, and HtmlIndexBuilder._section_measures
        must not fall back to external_docs_base_url when the upstream entity is blocked/excluded in workspace.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "ws"
            _create_tmdl_model(
                root,
                "Upstream_A",
                {
                    "Dim_Secret": (
                        "table Dim_Secret\n"
                        "\tlineageTag: 10410000-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Secret KPI' = 42\n"
                        "\t\tlineageTag: 10410000-0000-0000-0000-000000000002\n"
                        "\tcolumn SecretKey\n"
                        "\t\tdataType: int64\n"
                    ),
                    "Dim_Public": (
                        "table Dim_Public\n"
                        "\tcolumn PubKey\n"
                        "\t\tdataType: int64\n"
                    ),
                },
            )
            _create_tmdl_model(
                root,
                "Composite_M",
                {
                    "Dim_Secret_Local": (
                        "table Dim_Secret_Local\n"
                        "\tlineageTag: 10410000-0000-0000-0000-000000000011\n"
                        "\tsourceLineageTag: 10410000-0000-0000-0000-000000000001\n"
                        "\tmeasure 'Secret KPI Local' = EXTERNALMEASURE(\"Secret KPI\", INTEGER, \"DirectQuery to AS - Upstream_A\")\n"
                        "\t\tlineageTag: 10410000-0000-0000-0000-000000000012\n"
                        "\t\tsourceLineageTag: 10410000-0000-0000-0000-000000000002\n"
                        "\tcolumn SecretKey\n"
                        "\t\tdataType: int64\n"
                        "\tpartition Dim_Secret_Local = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Secret\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - Upstream_A'\n"
                    ),
                },
                expressions_tmdl=(
                    "expression 'DirectQuery to AS - Upstream_A' =\n"
                    "\tlet\n"
                    "\t\tSource = AnalysisServices.Database(\"powerbi://api.powerbi.com/v1.0/myorg/WS\", \"Upstream_A\")\n"
                    "\tin\n"
                    "\t\tSource\n"
                ),
            )

            # 1) include_inherited_entities=True -> exercises TableDocBuilder & HtmlTableBuilder _section_description
            out_true = Path(tmpdir) / "out_true"
            cfg_true = DocGenConfig(
                excluded_tables=["Dim_Secret"],
                include_inherited_entities=True,
                external_docs_base_url="https://docs.example.com/pbi",
            )
            scan_true = CodebaseScanner(root, config=cfg_true).scan(populate_symbols=True)
            WorkspaceDocGenerator(cfg_true).write_to_directory(scan_true, out_true, output_format="both")

            tbl_md = (out_true / "markdown" / "models" / "Composite_M" / "tables" / "Dim_Secret_Local.md").read_text(encoding="utf-8")
            tbl_html = (out_true / "html" / "models" / "Composite_M" / "tables" / "Dim_Secret_Local.html").read_text(encoding="utf-8")
            self.assertNotIn("https://docs.example.com/pbi", tbl_md)
            self.assertNotIn("https://docs.example.com/pbi", tbl_html)

            # 2) include_inherited_entities=False -> exercises HtmlIndexBuilder._section_measures host table fallback
            out_false = Path(tmpdir) / "out_false"
            cfg_false = DocGenConfig(
                excluded_tables=["Dim_Secret"],
                include_inherited_entities=False,
                external_docs_base_url="https://docs.example.com/pbi",
            )
            scan_false = CodebaseScanner(root, config=cfg_false).scan(populate_symbols=True)
            WorkspaceDocGenerator(cfg_false).write_to_directory(scan_false, out_false, output_format="both")

            idx_html = (out_false / "html" / "models" / "Composite_M" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Secret KPI Local", idx_html)
            self.assertNotIn("https://docs.example.com/pbi", idx_html)

    def test_get_model_upstream_summaries_supports_canonical_dict_node(self):
        """
        get_model_upstream_summaries() must accept _CanonicalDictNode items (collections.abc.Mapping)
        and preserve upstream model metadata including via_model.
        """
        from pbip_doc.codebase_scanner import _CanonicalDictNode
        from pbip_doc.docgen.utils import get_model_upstream_summaries

        canonical_model = _CanonicalDictNode({
            "model_name": "Model_C",
            "upstream_models": [
                {
                    "name": "Model_A",
                    "mode": "DirectQuery",
                    "tables": ["Dim_Customer"],
                    "measures": ["Total Sales"],
                    "tables_count": 1,
                    "measures_count": 1,
                    "is_in_workspace": True,
                    "target_model_slug": "Model_A",
                    "via_model": "Model_B",
                }
            ],
        })
        summaries = get_model_upstream_summaries(canonical_model, config=DocGenConfig())
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["name"], "Model_A")
        self.assertEqual(summaries[0]["via_model"], "Model_B")
        self.assertEqual(summaries[0]["tables_count"], 1)
        self.assertEqual(summaries[0]["measures_count"], 1)

    def test_get_model_dependencies_and_downstream_reports_via_model_without_data_sources(self):
        """
        get_model_dependencies() and get_downstream_reports('Model_B') must detect Model_C -> Model_B
        through inherited_via_model / upstream_models.via_model even when data_sources_summary is empty.
        """
        from pbip_doc.codebase_scanner import DiscoveredReport
        from pbip_doc.model_schema import (
            MeasureDefinition,
            PBIPSemanticModel,
            TableDefinition,
            TableRole,
            TableRoleClassification,
            UpstreamModelSummary,
        )

        dm_a = DiscoveredModel(
            name="Model_A",
            path=Path("Model_A.SemanticModel"),
            rel_path="Model_A.SemanticModel",
            raw_name="Model_A.SemanticModel",
            model_format="TMDL",
            model_obj=PBIPSemanticModel(model_name="Model_A", source_format="TMDL"),
        )
        dm_b = DiscoveredModel(
            name="Model_B",
            path=Path("Model_B.SemanticModel"),
            rel_path="Model_B.SemanticModel",
            raw_name="Model_B.SemanticModel",
            model_format="TMDL",
            model_obj=PBIPSemanticModel(model_name="Model_B", source_format="TMDL"),
        )
        dm_c = DiscoveredModel(
            name="Model_C",
            path=Path("Model_C.SemanticModel"),
            rel_path="Model_C.SemanticModel",
            raw_name="Model_C.SemanticModel",
            model_format="TMDL",
            model_obj=PBIPSemanticModel(
                model_name="Model_C",
                source_format="TMDL",
                data_sources_summary=[],
                tables=[
                    TableDefinition(
                        name="Dim_Customer",
                        role=TableRole.DIMENSION,
                        classification_reasoning=TableRoleClassification(
                            role=TableRole.DIMENSION,
                            confidence_score=1.0,
                        ),
                        is_inherited=True,
                        inherited_model_name="Model_A",
                        inherited_via_model="Model_B",
                    )
                ],
                measures=[
                    MeasureDefinition(
                        name="Total Sales",
                        table="Dim_Customer",
                        dax_expression='EXTERNALMEASURE("Total Sales", CURRENCY, "DirectQuery to AS - Model_B")',
                        is_external_measure=True,
                        inherited_model_name="Model_A",
                        inherited_via_model="Model_B",
                    )
                ],
                upstream_models=[
                    UpstreamModelSummary(
                        name="Model_A",
                        tables=["Dim_Customer"],
                        measures=["Total Sales"],
                        via_model="Model_B",
                    )
                ],
            ),
            bound_reports=["Report_C.Report"],
        )
        rep_c = DiscoveredReport(
            name="Report_C",
            path=Path("Report_C.Report"),
            rel_path="Report_C.Report",
            raw_name="Report_C.Report",
            report_format="PBIR",
            bound_model_id="Model_C.SemanticModel",
        )

        scan = WorkspaceScanResult(
            root_path=Path("."),
            models={
                dm_a.artifact_id: dm_a,
                dm_b.artifact_id: dm_b,
                dm_c.artifact_id: dm_c,
            },
            reports={rep_c.artifact_id: rep_c},
        )
        deps = scan.get_model_dependencies()
        self.assertIn(dm_a.artifact_id, deps[dm_c.artifact_id])
        self.assertIn(dm_b.artifact_id, deps[dm_c.artifact_id])

        downstream_b = scan.get_downstream_reports("Model_B")
        self.assertEqual(len(downstream_b), 1)
        self.assertEqual(downstream_b[0]["report"].name, "Report_C")
        self.assertFalse(downstream_b[0]["is_direct"])


if __name__ == "__main__":
    unittest.main()
