"""
Dedicated unit tests for:
- External Model Linking (root URL only for out-of-workspace models;
  exact deep links preserved for in-workspace models via RouteManifest).
- Domain pre-computation of `upstream_measure_refs` in canonical JSON,
  O(1) builder provenance reading (Constraint #9), Zero-404 on unknown upstream measures,
  and local name preservation in remote measure URL resolution.
100% Python Standard Library.
"""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from pbip_doc.codebase_scanner import CodebaseScanner
from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
from pbip_doc.docgen.link_resolver import LinkResolver
from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
from pbip_doc.docgen.route_manifest import RouteManifest, RouteTarget
from pbip_doc.docgen.utils import get_upstream_measure_ref
from pbip_doc.measure_analyzer import MeasureDependencyResolver
from pbip_doc.model_schema import (
    ColumnDefinition,
    MeasureDefinition,
    PBIPSemanticModel,
    TableDefinition,
    TableRole,
    TableRoleClassification,
)


def _write_tmdl_model(root: Path, model_name: str, tables_tmdl: dict, expressions_tmdl: str = "") -> Path:
    model_dir = root / f"{model_name}.SemanticModel"
    def_dir = model_dir / "definition"
    tables_dir = def_dir / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)
    (def_dir / "model.tmdl").write_text(f"model Model\n\tculture: en-US\n", encoding="utf-8")
    if expressions_tmdl:
        (def_dir / "expressions.tmdl").write_text(expressions_tmdl, encoding="utf-8")
    for fname, content in tables_tmdl.items():
        (tables_dir / fname).write_text(content, encoding="utf-8")
    return model_dir


class TestExternalModelRootUrls(unittest.TestCase):
    def test_external_model_urls_alias_in_from_dict_no_warning(self):
        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            cfg = DocGenConfig.from_dict(
                {
                    "external_model_urls": {
                        "External_DW": "https://confluence.corp.local/wiki/spaces/BI/pages/12345"
                    }
                }
            )
        self.assertEqual(stderr_buf.getvalue(), "")
        self.assertEqual(
            cfg.external_doc_paths.get("External_DW"),
            "https://confluence.corp.local/wiki/spaces/BI/pages/12345",
        )

    def test_external_model_root_url_vs_workspace_deep_links(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            # In-workspace upstream model: CoreDW
            _write_tmdl_model(
                root,
                "CoreDW",
                {
                    "Dim_Customer.tmdl": (
                        "table Dim_Customer\n"
                        "\tlineageTag: 11111111-1111-1111-1111-111111111111\n"
                        "\tcolumn CustomerKey\n"
                        "\t\tdataType: int64\n"
                        "\tmeasure 'Core Revenue' = SUM('Dim_Customer'[CustomerKey])\n"
                        "\t\tlineageTag: 22222222-2222-2222-2222-222222222222\n"
                        "\tpartition Dim_Customer = m\n"
                        "\t\tmode: import\n"
                        "\t\tsource =\n"
                        "\t\t\tlet Source = #table({\"CustomerKey\"}, {{1}}) in Source\n"
                    )
                },
            )

            # Composite model referencing BOTH in-workspace CoreDW and out-of-workspace External_DW & BaseUrl_DW
            _write_tmdl_model(
                root,
                "CompositeApp",
                {
                    "Dim_Customer.tmdl": (
                        "table Dim_Customer\n"
                        "\tlineageTag: 33333333-3333-3333-3333-333333333333\n"
                        "\tsourceLineageTag: 11111111-1111-1111-1111-111111111111\n"
                        "\tmeasure 'Core Revenue' = EXTERNALMEASURE(\"Core Revenue\", DOUBLE, \"DirectQuery to AS - CoreDW\")\n"
                        "\t\tsourceLineageTag: 22222222-2222-2222-2222-222222222222\n"
                        "\tpartition Dim_Customer = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_Customer\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - CoreDW'\n"
                    ),
                    "Dim_External.tmdl": (
                        "table Dim_External\n"
                        "\tmeasure 'Ext Metric' = EXTERNALMEASURE(\"Ext Metric\", DOUBLE, \"DirectQuery to AS - External_DW\")\n"
                        "\tpartition Dim_External = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_External_Origin\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - External_DW'\n"
                    ),
                    "Dim_BaseUrl.tmdl": (
                        "table Dim_BaseUrl\n"
                        "\tmeasure 'Base Metric' = EXTERNALMEASURE(\"Base Metric\", DOUBLE, \"DirectQuery to AS - BaseUrl_DW\")\n"
                        "\tpartition Dim_BaseUrl = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Dim_BaseUrl\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - BaseUrl_DW'\n"
                    ),
                },
            )

            confluence_url = "https://confluence.corp.local/wiki/External_DW"
            cfg = DocGenConfig(
                include_inherited_entities=False,
                external_doc_paths={"External_DW": confluence_url},
                external_docs_base_url="https://portal.corp.local/docs",
            )
            scan_res = CodebaseScanner(root, config=cfg).scan()
            manifest = RouteManifest.build(scan_result=scan_res, config=cfg, is_workspace=True)

            # 1. External model in external_doc_paths: table, measure, and model all point to exact root URL
            ext_tbl = manifest.resolve_table("Dim_External", preferred_model="CompositeApp")
            ext_meas = manifest.resolve_measure("Ext Metric", table_name="Dim_External", preferred_model="CompositeApp")
            ext_mod = manifest.resolve_model("External_DW")
            self.assertIsNotNone(ext_tbl)
            self.assertIsNotNone(ext_meas)
            self.assertIsNotNone(ext_mod)
            for tgt in (ext_tbl, ext_meas, ext_mod):
                self.assertTrue(tgt.is_external)
                self.assertEqual(tgt.get_url("models/CompositeApp/index.html", is_html=True), confluence_url)
                self.assertEqual(tgt.get_url("models/CompositeApp/README.md", is_html=False), confluence_url)
                self.assertNotIn("/tables/", tgt.external_url or "")
                self.assertNotIn("/measures/", tgt.external_url or "")
                self.assertNotIn("/index.html", tgt.external_url or "")

            # 2. External model via external_docs_base_url: table, measure, and model all point to <base>/<model>
            base_expected = "https://portal.corp.local/docs/BaseUrl_DW"
            base_tbl = manifest.resolve_table("Dim_BaseUrl", preferred_model="CompositeApp")
            base_meas = manifest.resolve_measure("Base Metric", table_name="Dim_BaseUrl", preferred_model="CompositeApp")
            base_mod = manifest.resolve_model("BaseUrl_DW")
            self.assertIsNotNone(base_tbl)
            self.assertIsNotNone(base_meas)
            self.assertIsNotNone(base_mod)
            for tgt in (base_tbl, base_meas, base_mod):
                self.assertTrue(tgt.is_external)
                self.assertEqual(tgt.get_url("models/CompositeApp/index.html", is_html=True), base_expected)
                self.assertEqual(tgt.get_url("models/CompositeApp/README.md", is_html=False), base_expected)

            # 3. In-workspace model (CoreDW): exact deep links preserved via RouteManifest
            ws_tbl = manifest.resolve_table("Dim_Customer", preferred_model="CompositeApp")
            ws_meas = manifest.resolve_measure("Core Revenue", table_name="Dim_Customer", preferred_model="CompositeApp")
            self.assertIsNotNone(ws_tbl)
            self.assertIsNotNone(ws_meas)
            self.assertFalse(ws_tbl.is_external)
            self.assertFalse(ws_meas.is_external)
            self.assertEqual(
                ws_tbl.get_url("models/CompositeApp/index.html", is_html=True),
                "../CoreDW/tables/Dim_Customer.html",
            )
            self.assertEqual(
                ws_meas.get_url("models/CompositeApp/index.html", is_html=True),
                "../CoreDW/measures/Dim_Customer/Core_Revenue.html",
            )

            # 4. Unconfigured external model returns None (zero 404)
            cfg_no_ext = DocGenConfig(include_inherited_entities=False)
            manifest_no_ext = RouteManifest.build(scan_result=scan_res, config=cfg_no_ext, is_workspace=True)
            self.assertIsNone(manifest_no_ext.resolve_table("Dim_External", preferred_model="CompositeApp"))
            self.assertIsNone(manifest_no_ext.resolve_measure("Ext Metric", preferred_model="CompositeApp"))
            self.assertIsNone(manifest_no_ext.resolve_model("External_DW"))


class TestUpstreamMeasureRefs(unittest.TestCase):
    def test_upstream_measure_refs_single_model_to_dict(self):
        t_local = TableDefinition(
            name="FactSales",
            role=TableRole.FACT,
            classification_reasoning=TableRoleClassification(role=TableRole.FACT, confidence_score=1.0),
            columns=[ColumnDefinition(name="Amount", data_type="decimal")],
        )
        t_remote = TableDefinition(
            name="DimRemote",
            role=TableRole.DIMENSION,
            classification_reasoning=TableRoleClassification(role=TableRole.DIMENSION, confidence_score=1.0),
            is_inherited=True,
            source_type="InheritedEntity",
            inherited_entity_name="Dim_Remote_Origin",
            inherited_model_name="CorpDW",
            inherited_via_model="MidModel",
        )
        m_ext = MeasureDefinition(
            name="Sales Remote",
            table="DimRemote",
            dax_expression='EXTERNALMEASURE("Total Sales", DOUBLE, "DirectQuery to AS - CorpDW")',
            is_inherited=True,
            is_external_measure=True,
            inherited_model_name="CorpDW",
            inherited_via_model="MidModel",
            inherited_measure_name="Total Sales",
        )
        m_mid = MeasureDefinition(
            name="Net Sales",
            table="FactSales",
            dax_expression="[Sales Remote] * 0.9",
        )
        m_top = MeasureDefinition(
            name="Net Margin",
            table="FactSales",
            dax_expression="[Net Sales] - SUM(FactSales[Amount])",
        )

        resolver = MeasureDependencyResolver([m_ext, m_mid, m_top], [t_local, t_remote])
        resolver.analyze()

        model = PBIPSemanticModel(
            model_name="SingleModel",
            source_format="TMDL",
            tables=[t_local, t_remote],
            measures=[m_ext, m_mid, m_top],
        )
        model_dict = model.to_dict()
        m_top_dict = next(m for m in model_dict["measures"] if m["name"] == "Net Margin")
        refs = m_top_dict.get("upstream_measure_refs")
        self.assertIsInstance(refs, dict)

        # Direct local dependency
        self.assertIn("Net Sales", refs)
        self.assertEqual(refs["Net Sales"]["table"], "FactSales")
        self.assertTrue(refs["Net Sales"]["is_known"])
        self.assertFalse(refs["Net Sales"]["is_remote"])
        self.assertFalse(refs["Net Sales"]["is_renamed"])

        # Transitive remote renamed dependency
        self.assertIn("Sales Remote", refs)
        rem_ref = refs["Sales Remote"]
        self.assertEqual(rem_ref["table"], "DimRemote")
        self.assertTrue(rem_ref["is_known"])
        self.assertTrue(rem_ref["is_remote"])
        self.assertEqual(rem_ref["inherited_model_name"], "CorpDW")
        self.assertEqual(rem_ref["inherited_via_model"], "MidModel")
        self.assertEqual(rem_ref["remote_measure_name"], "Total Sales")
        self.assertEqual(rem_ref["remote_table_name"], "Dim_Remote_Origin")
        self.assertTrue(rem_ref["is_renamed"])

    def test_upstream_measure_refs_composite_multihop(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_tmdl_model(
                root,
                "OriginDW",
                {
                    "Fact_Core.tmdl": (
                        "table Fact_Core\n"
                        "\tlineageTag: aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa\n"
                        "\tcolumn Val\n"
                        "\t\tdataType: int64\n"
                        "\tmeasure 'Origin Revenue' = SUM('Fact_Core'[Val])\n"
                        "\t\tlineageTag: bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb\n"
                        "\tpartition Fact_Core = m\n"
                        "\t\tmode: import\n"
                        "\t\tsource =\n"
                        "\t\t\tlet Source = #table({\"Val\"}, {{10}}) in Source\n"
                    )
                },
            )
            _write_tmdl_model(
                root,
                "MidHub",
                {
                    "Fact_Hub.tmdl": (
                        "table Fact_Hub\n"
                        "\tlineageTag: cccccccc-cccc-cccc-cccc-cccccccccccc\n"
                        "\tsourceLineageTag: aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa\n"
                        "\tmeasure 'Hub Revenue' = EXTERNALMEASURE(\"Origin Revenue\", DOUBLE, \"DirectQuery to AS - OriginDW\")\n"
                        "\t\tlineageTag: dddddddd-dddd-dddd-dddd-dddddddddddd\n"
                        "\t\tsourceLineageTag: bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb\n"
                        "\tpartition Fact_Hub = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Fact_Core\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - OriginDW'\n"
                    )
                },
            )
            _write_tmdl_model(
                root,
                "LeafReportModel",
                {
                    "Fact_Leaf.tmdl": (
                        "table Fact_Leaf\n"
                        "\tlineageTag: eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee\n"
                        "\tsourceLineageTag: cccccccc-cccc-cccc-cccc-cccccccccccc\n"
                        "\tmeasure 'Leaf Remote Rev' = EXTERNALMEASURE(\"Hub Revenue\", DOUBLE, \"DirectQuery to AS - MidHub\")\n"
                        "\t\tsourceLineageTag: dddddddd-dddd-dddd-dddd-dddddddddddd\n"
                        "\tpartition Fact_Leaf = entity\n"
                        "\t\tmode: directQuery\n"
                        "\t\tsource\n"
                        "\t\t\tentityName: Fact_Hub\n"
                        "\t\t\texpressionSource: 'DirectQuery to AS - MidHub'\n"
                    ),
                    "LocalKPIs.tmdl": (
                        "table LocalKPIs\n"
                        "\tcolumn K\n"
                        "\t\tdataType: int64\n"
                        "\tmeasure 'Local Ratio' = DIVIDE([Leaf Remote Rev], 100)\n"
                        "\tpartition LocalKPIs = m\n"
                        "\t\tmode: import\n"
                        "\t\tsource =\n"
                        "\t\t\tlet Source = #table({\"K\"}, {{1}}) in Source\n"
                    ),
                },
            )

            scan_res = CodebaseScanner(root, config=DocGenConfig()).scan()
            leaf_dm = scan_res.get_model("LeafReportModel")
            self.assertIsNotNone(leaf_dm)
            leaf_dict = leaf_dm.model_obj.to_dict()
            local_ratio = next(m for m in leaf_dict["measures"] if m["name"] == "Local Ratio")
            refs = local_ratio.get("upstream_measure_refs", {})
            self.assertIn("Leaf Remote Rev", refs)
            r = refs["Leaf Remote Rev"]
            self.assertTrue(r["is_known"])
            self.assertTrue(r["is_remote"])
            self.assertEqual(r["inherited_model_name"], "OriginDW")
            self.assertEqual(r["inherited_via_model"], "MidHub")
            self.assertEqual(r["remote_measure_name"], "Origin Revenue")
            self.assertEqual(r["remote_table_name"], "Fact_Core")
            self.assertTrue(r["is_renamed"])

    def test_unknown_upstream_measure_zero_404_html_and_markdown(self):
        local_kpi = {
            "name": "Derived KPI",
            "table": "FactSales",
            "dax_expression": "[Ghost Metric] + 1",
            "direct_measure_dependencies": ["Ghost Metric"],
            "all_upstream_measures": ["Ghost Metric"],
            "upstream_measure_refs": {
                "Ghost Metric": {
                    "table": "",
                    "is_known": False,
                    "is_remote": False,
                    "inherited_model_name": None,
                    "inherited_via_model": None,
                    "remote_measure_name": "Ghost Metric",
                    "remote_table_name": "",
                    "is_renamed": False,
                }
            },
        }
        full_model = {
            "model_name": "SalesModel",
            "tables": [{"name": "FactSales", "role": "FACT", "columns": []}],
            "measures": [local_kpi],
        }
        cfg = DocGenConfig()

        # Verify O(1) helper both with pre-computed ref and fallback without upstream_measure_refs
        ref_pre = get_upstream_measure_ref(local_kpi, "Ghost Metric", full_model)
        self.assertFalse(ref_pre["is_known"])
        local_kpi_no_pre = {k: v for k, v in local_kpi.items() if k != "upstream_measure_refs"}
        ref_fb = get_upstream_measure_ref(local_kpi_no_pre, "Ghost Metric", full_model)
        self.assertFalse(ref_fb["is_known"])

        # HTML builder: no 404 anchor, no spurious Remote Entity badge
        html_sec = HtmlMeasureBuilder(local_kpi, full_model, cfg)._section_upstream_dependency("../..")
        self.assertIn("<strong>[Ghost Metric]</strong>", html_sec.content)
        self.assertNotIn("Ghost_Metric.html", html_sec.content)
        self.assertNotIn("<a href=", html_sec.content)
        self.assertNotIn("Remote Entity", html_sec.content)

        # Markdown builder: plain code token, zero 404 link
        md_sec = MeasureDocBuilder(local_kpi, full_model, cfg)._section_upstream()
        self.assertIn("- `[Ghost Metric]`", md_sec.content)
        self.assertNotIn("Ghost_Metric.md", md_sec.content)
        self.assertNotIn("](", md_sec.content)

    def test_renamed_remote_measure_local_name_preserved(self):
        """When u_m is None or renamed locally, local measure_name is passed to resolve_remote_measure_url."""
        local_kpi = {
            "name": "Variance KPI",
            "table": "LocalKPIs",
            "dax_expression": "[Renamed Sales] - 10",
            "direct_measure_dependencies": ["Renamed Sales"],
            "all_upstream_measures": ["Renamed Sales"],
            "upstream_measure_refs": {
                "Renamed Sales": {
                    "table": "RemoteSalesTbl",
                    "is_known": True,
                    "is_remote": True,
                    "inherited_model_name": "CoreDW",
                    "inherited_via_model": None,
                    "remote_measure_name": "Total Sales",
                    "remote_table_name": "Fact_Sales",
                    "is_renamed": True,
                }
            },
        }
        full_model = {
            "model_name": "CompositeSales",
            "tables": [
                {"name": "LocalKPIs", "role": "FACT", "columns": []},
                {
                    "name": "RemoteSalesTbl",
                    "role": "FACT",
                    "is_inherited": True,
                    "inherited_model_name": "CoreDW",
                    "inherited_entity_name": "Fact_Sales",
                },
            ],
            # Deliberately omit "Renamed Sales" from full_model["measures"] so u_m is None
            "measures": [local_kpi],
        }

        manifest = RouteManifest()
        manifest.register(
            RouteTarget(
                canonical_path="models/CoreDW/index",
                md_canonical_path="models/CoreDW/README",
                entity_type="model",
                model_or_report="CoreDW",
                entity_name="CoreDW",
            )
        )
        origin_m_target = RouteTarget(
            canonical_path="models/CoreDW/measures/Fact_Sales/Total_Sales",
            entity_type="measure",
            model_or_report="CoreDW",
            entity_name="Total Sales",
            sub_entity="Fact_Sales",
        )
        manifest.register(origin_m_target)
        manifest._upstream_measure_targets[("compositesales", "renamed sales")] = origin_m_target

        cfg = DocGenConfig(include_inherited_entities=False)
        html_sec = HtmlMeasureBuilder(
            local_kpi, full_model, cfg, route_manifest=manifest
        )._section_upstream_dependency("../..")
        self.assertIn(
            'href="../../../CoreDW/measures/Fact_Sales/Total_Sales.html"',
            html_sec.content,
        )

        md_sec = MeasureDocBuilder(
            local_kpi, full_model, cfg, route_manifest=manifest
        )._section_upstream()
        self.assertIn(
            "[Renamed Sales](../../../CoreDW/measures/Fact_Sales/Total_Sales.md)",
            md_sec.content,
        )


if __name__ == "__main__":
    unittest.main()
