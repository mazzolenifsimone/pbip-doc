"""
Unit tests for Step 2: RouteManifest, Deterministic LinkResolver (Zero 404),
and P2 fixes DEV-091, DEV-092, and DEV-093.
Uses synthetic fixtures and samples/Ecommerce_Sales exclusively (never moresamples/).
100% Python Standard Library. Zero external dependencies.
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from pbip_doc.codebase_scanner import (
    CodebaseScanner,
    DiscoveredModel,
    DiscoveredReport,
    WorkspaceScanResult,
)
from pbip_doc.docgen import (
    DocGenConfig,
    HtmlDocGenerator,
    LinkResolver,
    MarkdownDocGenerator,
    PublicationScope,
    RouteManifest,
    RouteTarget,
    WorkspaceDocGenerator,
)
from pbip_doc.docgen.html.index import HtmlIndexBuilder
from pbip_doc.docgen.markdown.index import IndexDocBuilder
from pbip_doc.model_schema import (
    MeasureDefinition,
    PBIPSemanticModel,
    PowerQueryLineageNode,
    TableDefinition,
    TableRole,
    TableRoleClassification,
)
from pbip_doc.report_schema import (
    CalculationContext,
    EvaluatedMetric,
    PBIPReportModel,
    PageDefinition,
    VisualDefinition,
)


class TestRouteTarget(unittest.TestCase):
    def test_get_url_relative_depths_html_and_markdown(self):
        tbl_target = RouteTarget(
            canonical_path="models/Sales/tables/Customer",
            entity_type="table",
            model_or_report="Sales",
            entity_name="Customer",
        )
        # From root (index.html, empty, or dot)
        self.assertEqual(tbl_target.get_url("index.html", is_html=True), "models/Sales/tables/Customer.html")
        self.assertEqual(tbl_target.get_url("", is_html=True), "models/Sales/tables/Customer.html")
        self.assertEqual(tbl_target.get_url(".", is_html=True), "models/Sales/tables/Customer.html")
        self.assertEqual(tbl_target.get_url("README.md", is_html=False), "models/Sales/tables/Customer.md")

        # From same model tables/
        self.assertEqual(
            tbl_target.get_url("models/Sales/tables/Orders.html", is_html=True),
            "Customer.html",
        )
        # From same model measures/Orders/
        self.assertEqual(
            tbl_target.get_url("models/Sales/measures/Orders/Total_Sales.md", is_html=False),
            "../../tables/Customer.md",
        )
        # From report visuals page
        self.assertEqual(
            tbl_target.get_url("reports/ExecReport/visuals/Overview.html", is_html=True),
            "../../../models/Sales/tables/Customer.html",
        )
        # Custom HTML extension (.aspx / aspx)
        self.assertEqual(
            tbl_target.get_url("reports/ExecReport/visuals/Overview.aspx", is_html=True, html_extension="aspx"),
            "../../../models/Sales/tables/Customer.aspx",
        )

    def test_get_url_index_md_vs_html_and_external(self):
        model_target = RouteTarget(
            canonical_path="models/Sales/index",
            md_canonical_path="models/Sales/README",
            entity_type="model",
            model_or_report="Sales",
            entity_name="Sales",
        )
        self.assertEqual(model_target.get_url("index.html", is_html=True), "models/Sales/index.html")
        self.assertEqual(model_target.get_url("README.md", is_html=False), "models/Sales/README.md")
        self.assertEqual(
            model_target.get_url("reports/RepA/README.md", is_html=False),
            "../../models/Sales/README.md",
        )

        ext_target = RouteTarget(
            canonical_path="",
            is_external=True,
            external_url="https://docs.corp.internal/Sales/tables/Customer.html",
            external_md_url="https://docs.corp.internal/Sales/tables/Customer.md",
            entity_type="table",
            model_or_report="Sales",
            entity_name="Customer",
        )
        self.assertEqual(
            ext_target.get_url("reports/RepA/visuals/Page1.html", is_html=True),
            "https://docs.corp.internal/Sales/tables/Customer.html",
        )
        self.assertEqual(
            ext_target.get_url("reports/RepA/visuals/Page1.md", is_html=False),
            "https://docs.corp.internal/Sales/tables/Customer.md",
        )


class TestRouteManifestSingleModel(unittest.TestCase):
    def setUp(self):
        self.ecom_dir = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"

    def test_build_single_model_with_etl_and_exclusions(self):
        scan = CodebaseScanner(self.ecom_dir).scan(populate_symbols=True)
        dm = scan.get_model("Ecommerce_Sales")
        dr = scan.get_report("Ecommerce Sales")
        self.assertIsNotNone(dm)
        self.assertIsNotNone(dr)

        cfg = DocGenConfig(excluded_tables=["Customers"])
        manifest = RouteManifest.build(
            model=dm.model_obj,
            report=dr.report_obj,
            config=cfg,
            is_workspace=False,
        )

        # Model overview resolves to index.html / README.md matching MarkdownDocGenerator
        m_target = manifest.resolve_model()
        self.assertIsNotNone(m_target)
        self.assertEqual(m_target.get_url("tables/Orders.html", is_html=True), "../index.html")
        self.assertEqual(m_target.get_url("tables/Orders.md", is_html=False), "../README.md")

        cfg_proj = DocGenConfig(project_name="Ecommerce_Sales", excluded_tables=["Customers"])
        manifest_proj = RouteManifest.build(
            model=dm.model_obj,
            report=dr.report_obj,
            config=cfg_proj,
            is_workspace=False,
        )
        self.assertEqual(
            manifest_proj.resolve_model().get_url("tables/Orders.md", is_html=False),
            "../README.md",
        )

        # Published table & measure
        self.assertIsNotNone(manifest.resolve_table("Orders"))
        self.assertEqual(
            manifest.resolve_table_url("Orders", "measures/Orders/Gross_Margin.html", is_html=True),
            "../../tables/Orders.html",
        )
        self.assertIsNotNone(manifest.resolve_measure("Gross Margin %", table_name="Orders"))
        self.assertIsNotNone(manifest.resolve_function("SafeDivide"))
        self.assertIsNotNone(manifest.resolve_etl_index())
        self.assertIsNotNone(manifest.resolve_expression("Orders"))
        self.assertIsNotNone(manifest.resolve_report_page("Ecommerce Sales", "Executive Summary"))

        # Excluded table has NO route (Zero 404)
        self.assertIsNone(manifest.resolve_table("Customers"))
        self.assertIsNone(manifest.resolve_table_url("Customers", "index.html", is_html=True))

    def test_build_single_model_dax_only_has_no_etl_routes(self):
        dax_model = PBIPSemanticModel(
            model_name="DaxOnlyModel",
            source_format="TMDL",
            tables=[
                TableDefinition(
                    name="CalcSummary",
                    role=TableRole.PARAMETER_UTILITY,
                    classification_reasoning=TableRoleClassification(TableRole.PARAMETER_UTILITY, 1.0),
                    source_type="CalculatedTable",
                ),
            ],
            measures=[
                MeasureDefinition(name="TotalCalc", table="CalcSummary", dax_expression="1"),
            ],
            expressions=[],
        )
        manifest = RouteManifest.build(
            model=dax_model,
            config=DocGenConfig(include_models=True, include_etl=True),
            is_workspace=False,
        )
        self.assertIsNotNone(manifest.resolve_model("DaxOnlyModel"))
        self.assertIsNotNone(manifest.resolve_table("CalcSummary"))
        self.assertIsNotNone(manifest.resolve_measure("TotalCalc", table_name="CalcSummary"))
        self.assertIsNone(manifest.resolve_etl_index("DaxOnlyModel"))

    def test_build_single_model_external_inherited_entity_route(self):
        model_dict = {
            "model_name": "ThinModel",
            "tables": [
                {
                    "name": "DimCustomer",
                    "is_inherited": True,
                    "inherited_model_name": "CorporateDW",
                }
            ],
            "measures": [],
            "expressions": [],
        }
        cfg = DocGenConfig(
            include_inherited_entities=False,
            external_docs_base_url="https://docs.corp.internal/bi/models",
        )
        manifest = RouteManifest.build(model=model_dict, config=cfg, is_workspace=False)
        t_target = manifest.resolve_table("DimCustomer")
        self.assertIsNotNone(t_target)
        self.assertTrue(t_target.is_external)
        self.assertEqual(
            t_target.get_url("index.html", is_html=True),
            "https://docs.corp.internal/bi/models/CorporateDW",
        )
        self.assertEqual(
            t_target.get_url("README.md", is_html=False),
            "https://docs.corp.internal/bi/models/CorporateDW",
        )


class TestRouteManifestWorkspaceAndLinkResolver(unittest.TestCase):
    def _build_multi_model_workspace(self):
        root = Path("/workspace")
        m_dw = DiscoveredModel(
            name="Datamodel",
            path=root / "core" / "Datamodel.SemanticModel",
            rel_path="core/Datamodel.SemanticModel",
            raw_name="Datamodel.SemanticModel",
            model_format="TMDL",
            tables=["FactSales", "DimCustomer", "HiddenTemp"],
            measures={"Total Revenue": "FactSales", "Temp Metric": "HiddenTemp"},
            functions=["FX_SafeDiv"],
            expressions=["Staging_Sales"],
        )
        m_mid = DiscoveredModel(
            name="IntermediateModel",
            path=root / "mid" / "IntermediateModel.SemanticModel",
            rel_path="mid/IntermediateModel.SemanticModel",
            raw_name="IntermediateModel.SemanticModel",
            model_format="TMDL",
            tables=["FactSales", "DimCustomer", "LocalPlan"],
            inherited_tables={"FactSales": "Datamodel", "DimCustomer": "Datamodel"},
            measures={"Total Revenue": "FactSales", "Plan Amount": "LocalPlan"},
            inherited_measures={"Total Revenue": "Datamodel"},
            expressions=[],
        )
        m_leaf = DiscoveredModel(
            name="LeafComposite",
            path=root / "leaf" / "LeafComposite.SemanticModel",
            rel_path="leaf/LeafComposite.SemanticModel",
            raw_name="LeafComposite.SemanticModel",
            model_format="TMDL",
            tables=["FactSales", "LocalBudget"],
            inherited_tables={"FactSales": "IntermediateModel"},
            measures={"Total Revenue": "FactSales", "Budget Variance": "LocalBudget"},
            inherited_measures={"Total Revenue": "IntermediateModel"},
        )
        m_fin = DiscoveredModel(
            name="FinanceModel",
            path=root / "fin" / "FinanceModel.SemanticModel",
            rel_path="fin/FinanceModel.SemanticModel",
            raw_name="FinanceModel.SemanticModel",
            model_format="BIM",
            tables=["FactSales", "GLAccounts"],
            measures={"GL Balance": "GLAccounts"},
        )
        r_exec = DiscoveredReport(
            name="ExecDashboard",
            path=root / "reports" / "ExecDashboard.Report",
            rel_path="reports/ExecDashboard.Report",
            raw_name="ExecDashboard.Report",
            report_format="PBIR",
            bound_model_id=m_leaf.artifact_id,
            bound_model_name="LeafComposite",
            page_names=["Overview", "Finance Detail"],
        )
        r_hidden = DiscoveredReport(
            name="DraftReport",
            path=root / "reports" / "DraftReport.Report",
            rel_path="reports/DraftReport.Report",
            raw_name="DraftReport.Report",
            report_format="PBIR",
            bound_model_id=m_dw.artifact_id,
            bound_model_name="Datamodel",
            page_names=["Draft Page"],
        )
        scan = WorkspaceScanResult(
            root_path=root,
            models={
                m_dw.artifact_id: m_dw,
                m_mid.artifact_id: m_mid,
                m_leaf.artifact_id: m_leaf,
                m_fin.artifact_id: m_fin,
            },
            reports={
                r_exec.artifact_id: r_exec,
                r_hidden.artifact_id: r_hidden,
            },
        )
        return scan, m_dw, m_mid, m_leaf, m_fin, r_exec, r_hidden

    def test_workspace_transitive_inheritance_and_composite_resolution(self):
        scan, m_dw, m_mid, m_leaf, m_fin, r_exec, r_hidden = self._build_multi_model_workspace()
        cfg = DocGenConfig(
            excluded_tables=["HiddenTemp"],
            overrides={"DraftReport*": {"include_reports": False}},
        )
        manifest = RouteManifest.build(scan_result=scan, config=cfg, is_workspace=True)

        # 1. Transitive inheritance: LeafComposite -> IntermediateModel -> Datamodel
        t_url = manifest.resolve_table_url(
            "FactSales",
            from_doc_path="reports/ExecDashboard/visuals/Overview.html",
            is_html=True,
            preferred_model="LeafComposite",
        )
        self.assertEqual(t_url, "../../../models/Datamodel/tables/FactSales.html")

        m_url = manifest.resolve_measure_url(
            "Total Revenue",
            from_doc_path="reports/ExecDashboard/visuals/Overview.md",
            is_html=False,
            table_name="FactSales",
            preferred_model="LeafComposite",
        )
        self.assertEqual(m_url, "../../../models/Datamodel/measures/FactSales/Total_Revenue.md")

        # 2. Composite model cross-model resolution when table is not in LeafComposite
        gl_url = manifest.resolve_table_url(
            "GLAccounts",
            from_doc_path="reports/ExecDashboard/visuals/Finance_Detail.html",
            is_html=True,
            preferred_model="LeafComposite",
        )
        self.assertEqual(gl_url, "../../../models/FinanceModel/tables/GLAccounts.html")

        # 3. Excluded table and measure on excluded table must resolve to None
        self.assertIsNone(manifest.resolve_table("HiddenTemp", preferred_model="Datamodel"))
        self.assertIsNone(manifest.resolve_measure("Temp Metric", table_name="HiddenTemp", preferred_model="Datamodel"))

        # 4. Scoped override include_reports=False suppresses DraftReport routes
        self.assertIsNotNone(manifest.resolve_report("ExecDashboard"))
        self.assertIsNotNone(manifest.resolve_report_page("ExecDashboard", "Overview"))
        self.assertIsNone(manifest.resolve_report("DraftReport"))
        self.assertIsNone(manifest.resolve_report_page("DraftReport", "Draft Page"))

        # 5. WorkspaceDocGenerator._create_link_resolvers delegates cleanly to RouteManifest
        ws_gen = WorkspaceDocGenerator(cfg)
        res_t, res_m = ws_gen._create_link_resolvers(
            scan, r_exec, m_leaf, current_doc_dir="reports/ExecDashboard/visuals", ext="html"
        )
        self.assertEqual(res_t("FactSales"), "../../../models/Datamodel/tables/FactSales.html")
        self.assertEqual(res_m("FactSales", "Total Revenue"), "../../../models/Datamodel/measures/FactSales/Total_Revenue.html")
        self.assertIsNone(res_t("HiddenTemp"))

    def test_unpublished_upstream_blocks_inherited_link_without_leaking_to_other_model(self):
        scan, m_dw, m_mid, m_leaf, m_fin, r_exec, _ = self._build_multi_model_workspace()
        # Datamodel unpublished, while FinanceModel IS published and also has a table named FactSales!
        cfg = DocGenConfig(
            overrides={"core/Datamodel*": {"include_models": False}},
        )
        manifest = RouteManifest.build(scan_result=scan, config=cfg, is_workspace=True)

        # LeafComposite inherits FactSales from IntermediateModel -> Datamodel (unpublished).
        # Must return None (Zero 404), NOT link to FinanceModel's FactSales!
        self.assertIsNone(manifest.resolve_table("FactSales", preferred_model="LeafComposite"))
        self.assertIsNone(manifest.resolve_measure("Total Revenue", table_name="FactSales", preferred_model="LeafComposite"))

        # LeafComposite's own native table LocalBudget still resolves
        self.assertIsNotNone(manifest.resolve_table("LocalBudget", preferred_model="LeafComposite"))

    def test_link_resolver_zero_404_with_manifest(self):
        scan, m_dw, m_mid, m_leaf, m_fin, r_exec, r_hidden = self._build_multi_model_workspace()

        # Full manifest
        manifest_full = RouteManifest.build(scan_result=scan, config=DocGenConfig(), is_workspace=True)
        lr_html = LinkResolver(
            manifest=manifest_full,
            current_doc_path="reports/ExecDashboard/visuals/Overview.html",
            is_html=True,
            target_model_name="LeafComposite",
            target_report_name="ExecDashboard",
        )
        self.assertEqual(
            lr_html.link_to_table("FactSales"),
            '<a href="../../../models/Datamodel/tables/FactSales.html" class="doc-link"><strong>FactSales</strong></a>',
        )
        self.assertEqual(
            lr_html.link_to_measure("FactSales", "Total Revenue"),
            '<a href="../../../models/Datamodel/measures/FactSales/Total_Revenue.html" class="doc-link"><strong>Total Revenue</strong></a>',
        )
        self.assertIn("models/Datamodel/functions/FX_SafeDiv.html", lr_html.link_to_function("FX_SafeDiv", model_name="Datamodel"))
        self.assertIn("models/Datamodel/etl/Staging_Sales.html", lr_html.link_to_expression("Staging_Sales", model_name="Datamodel"))
        self.assertIn("models/Datamodel/etl/index.html", lr_html.link_to_etl_overview(model_name="Datamodel"))
        self.assertIn('href="Overview.html"', lr_html.link_to_report_page("ExecDashboard", "Overview"))
        self.assertIn('href="../../../models/Datamodel/index.html"', lr_html.link_to_model_overview("Datamodel"))
        self.assertIn('href="../index.html"', lr_html.link_to_report_overview("ExecDashboard"))

        # Disabled reports & ETL manifest -> graceful degradation to static text (Zero 404)
        cfg_restricted = DocGenConfig(include_reports=False, include_etl=False, excluded_tables=["HiddenTemp"])
        manifest_restricted = RouteManifest.build(
            scan_result=scan,
            scope=PublicationScope.from_config(cfg_restricted),
            config=cfg_restricted,
            is_workspace=True,
        )
        lr_md = LinkResolver(
            manifest=manifest_restricted,
            current_doc_path="models/Datamodel/README.md",
            is_html=False,
            target_model_name="Datamodel",
        )
        self.assertEqual(lr_md.link_to_table("HiddenTemp", tag=""), "HiddenTemp")
        self.assertEqual(lr_md.link_to_report_overview("ExecDashboard"), "**ExecDashboard**")
        self.assertEqual(lr_md.link_to_report_page("ExecDashboard", "Overview"), "**Overview**")
        self.assertEqual(lr_md.link_to_expression("Staging_Sales"), "**Staging_Sales**")
        self.assertEqual(lr_md.link_to_etl_overview(), "**Power Query ETL**")
        self.assertNotIn("](", lr_md.link_to_report_overview("ExecDashboard"))


class TestDev091Dev092Dev093(unittest.TestCase):
    def test_dev091_from_dict_and_file_accept_canonical_macro_scope_keys_and_warn_legacy(self):
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            cfg = DocGenConfig.from_dict({
                "include_models": False,
                "include_reports": False,
                "include_etl": False,
            })
        self.assertEqual(stderr_buf.getvalue(), "")
        self.assertFalse(cfg.include_models)
        self.assertFalse(cfg.include_reports)
        self.assertFalse(cfg.include_etl)

        # Pruned legacy keys (include_dataflow, include_model_catalog) warn and are ignored (Clean Break)
        stderr_legacy = io.StringIO()
        with contextlib.redirect_stderr(stderr_legacy):
            cfg_legacy = DocGenConfig.from_dict({"include_dataflow": False, "include_model_catalog": False})
        self.assertIn("[WARNING]", stderr_legacy.getvalue())
        self.assertIn("include_dataflow", stderr_legacy.getvalue())
        self.assertIn("include_model_catalog", stderr_legacy.getvalue())
        self.assertTrue(cfg_legacy.include_etl)
        self.assertTrue(cfg_legacy.include_models)

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "pbip_doc.config.json"
            cfg_path.write_text(
                json.dumps({"include_models": True, "include_reports": False, "include_etl": True}),
                encoding="utf-8",
            )
            stderr_file = io.StringIO()
            with contextlib.redirect_stderr(stderr_file):
                cfg_file = DocGenConfig.from_file(str(cfg_path))
            self.assertEqual(stderr_file.getvalue(), "")
            self.assertTrue(cfg_file.include_models)
            self.assertFalse(cfg_file.include_reports)
            self.assertTrue(cfg_file.include_etl)

    def test_dev092_index_builders_pure_rendering_and_frontmatter_read_reports(self):
        ecom_dir = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        cfg = DocGenConfig(read_reports=True, include_reports=False)
        md_docs = MarkdownDocGenerator(cfg).generate_all_documents(str(ecom_dir))
        idx_md = md_docs["README.md"]

        # Frontmatter aligns report_name and report_pages_count with read_reports=True
        self.assertIn("report_name: Ecommerce Sales", idx_md)
        self.assertIn("report_pages_count: 2", idx_md)
        # Consuming reports renders static bold text without broken links
        self.assertIn("## Consuming Reports (1)", idx_md)
        self.assertIn("**Ecommerce Sales**", idx_md)
        self.assertNotIn("../../reports/", idx_md)

        # Direct builder invocation with bound_reports_info lacking URLs renders static text (no fallback URL)
        raw_model = {
            "model_name": "TestModel",
            "tables": [],
            "measures": [],
            "bound_reports_info": [
                {"name": "ExecReport", "format": "PBIR", "pages_count": 3, "md_url": None, "html_url": None, "is_direct": True}
            ],
        }
        md_out = IndexDocBuilder(raw_model, DocGenConfig()).build_markdown()
        self.assertIn("| **ExecReport** | `PBIR` | Direct | 3 |", md_out)
        self.assertNotIn("../../reports/", md_out)

        html_out = HtmlIndexBuilder(raw_model, DocGenConfig()).build_content()
        self.assertIn("<td><strong>ExecReport</strong></td>", html_out)
        self.assertNotIn("../../reports/", html_out)

    def test_dev093_no_orphan_etl_dir_or_links_for_dax_only_models(self):
        root = Path("/workspace")
        m_etl_obj = PBIPSemanticModel(
            model_name="ModelWithEtl",
            source_format="TMDL",
            tables=[
                TableDefinition(
                    name="Orders",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0),
                    source_type="PowerQuery",
                ),
            ],
            expressions=[
                PowerQueryLineageNode(
                    query_name="Staging_Orders",
                    target_table=None,
                    full_m_expression="let Source = 1 in Source",
                    is_staging=True,
                ),
            ],
        )
        m_etl = DiscoveredModel(
            name="ModelWithEtl",
            path=root / "etl_domain" / "ModelWithEtl.SemanticModel",
            rel_path="etl_domain/ModelWithEtl.SemanticModel",
            raw_name="ModelWithEtl.SemanticModel",
            model_format="TMDL",
            tables=["Orders"],
            table_roles={"Orders": "FACT"},
            expressions=["Staging_Orders"],
            model_obj=m_etl_obj,
        )

        m_dax_obj = PBIPSemanticModel(
            model_name="ModelDaxOnly",
            source_format="TMDL",
            tables=[
                TableDefinition(
                    name="CalcSummary",
                    role=TableRole.PARAMETER_UTILITY,
                    classification_reasoning=TableRoleClassification(TableRole.PARAMETER_UTILITY, 1.0),
                    source_type="CalculatedTable",
                ),
            ],
            measures=[
                MeasureDefinition(name="TotalCalc", table="CalcSummary", dax_expression="1"),
            ],
            expressions=[],
        )
        m_dax = DiscoveredModel(
            name="ModelDaxOnly",
            path=root / "dax_only_domain" / "ModelDaxOnly.SemanticModel",
            rel_path="dax_only_domain/ModelDaxOnly.SemanticModel",
            raw_name="ModelDaxOnly.SemanticModel",
            model_format="TMDL",
            tables=["CalcSummary"],
            table_roles={"CalcSummary": "PARAMETER_UTILITY"},
            measures={"TotalCalc": "CalcSummary"},
            expressions=[],
            model_obj=m_dax_obj,
        )

        scan = WorkspaceScanResult(
            root_path=root,
            models={m_etl.artifact_id: m_etl, m_dax.artifact_id: m_dax},
            reports={},
        )

        cfg = DocGenConfig(include_models=False, include_etl=True)
        ws_gen = WorkspaceDocGenerator(cfg)

        # 1. Markdown: no etl/ files and no links for ModelDaxOnly; etl_domain count = 1
        md_docs = ws_gen.generate_all_markdown_documents(scan)
        self.assertFalse(any("ModelDaxOnly" in path for path in md_docs), f"Unexpected ModelDaxOnly files: {list(md_docs.keys())}")
        self.assertIn("models/ModelWithEtl/etl/README.md", md_docs)
        self.assertIn("models/ModelWithEtl/etl/Staging_Orders.md", md_docs)
        root_md = md_docs["README.md"]
        self.assertIn("| **Repository Projects** | `1` |", root_md)
        self.assertNotIn("ModelDaxOnly", root_md)
        self.assertNotIn("dax_only_domain", root_md)
        self.assertIn("[ModelWithEtl](models/ModelWithEtl/etl/README.md)", root_md)

        # 2. HTML: no etl/ pages and no links for ModelDaxOnly; etl_domain count = 1
        html_docs = ws_gen.generate_all_html_documents(scan)
        self.assertFalse(any("ModelDaxOnly" in path for path in html_docs), f"Unexpected ModelDaxOnly HTML files: {list(html_docs.keys())}")
        self.assertIn("models/ModelWithEtl/etl/index.html", html_docs)
        self.assertIn("models/ModelWithEtl/etl/Staging_Orders.html", html_docs)
        root_html = html_docs["index.html"]
        self.assertRegex(root_html, r'Repository Projects</div>\s*<div class="kpi-value">1</div>')
        self.assertNotIn("ModelDaxOnly", root_html)
        self.assertNotIn("dax_only_domain", root_html)
        self.assertIn('href="models/ModelWithEtl/etl/index.html"', root_html)

        # 3. Single-model Markdown/HTML on DAX-only model emits no etl/ files and no broken etl/README.md link
        single_md = MarkdownDocGenerator(DocGenConfig(include_models=True, include_etl=True)).generate_all_documents(m_dax_obj)
        self.assertFalse(any(p.startswith("etl/") for p in single_md))
        self.assertNotIn("etl/README.md", single_md["README.md"])
        single_html = HtmlDocGenerator(DocGenConfig(include_models=True, include_etl=True)).generate_all_documents(m_dax_obj)
        self.assertFalse(any(p.startswith("etl/") for p in single_html))


class TestStep3RouteManifestAndLinkResolverStreamlining(unittest.TestCase):
    def test_dev095_udf_and_expression_isolation_when_preferred_model_disabled(self):
        """DEV-095: resolve_function and resolve_expression do not leak to other models when preferred_model is unpublished."""
        root = Path("/workspace")
        m_a = DiscoveredModel(
            name="ModelA",
            path=root / "domain_a" / "ModelA.SemanticModel",
            rel_path="domain_a/ModelA.SemanticModel",
            raw_name="ModelA.SemanticModel",
            model_format="TMDL",
            tables=["FactA"],
            functions=["SharedFX"],
            expressions=["SharedStg"],
        )
        m_b = DiscoveredModel(
            name="ModelB",
            path=root / "domain_b" / "ModelB.SemanticModel",
            rel_path="domain_b/ModelB.SemanticModel",
            raw_name="ModelB.SemanticModel",
            model_format="TMDL",
            tables=["FactB"],
            functions=["SharedFX"],
            expressions=["SharedStg"],
        )
        scan = WorkspaceScanResult(
            root_path=root,
            models={m_a.artifact_id: m_a, m_b.artifact_id: m_b},
            reports={},
        )
        cfg = DocGenConfig(
            overrides={
                "domain_a/ModelA*": {"include_models": False, "include_etl": False},
            }
        )
        manifest = RouteManifest.build(scan_result=scan, config=cfg, is_workspace=True)

        self.assertFalse(manifest.is_model_published("ModelA"))
        self.assertFalse(manifest.is_etl_published("ModelA"))
        self.assertTrue(manifest.is_model_published("ModelB"))
        self.assertTrue(manifest.is_etl_published("ModelB"))

        # Preferred ModelA disabled -> MUST return None (never ModelB's SharedFX or SharedStg)
        self.assertIsNone(manifest.resolve_function("SharedFX", preferred_model="ModelA"))
        self.assertIsNone(manifest.resolve_expression("SharedStg", preferred_model="ModelA"))

        # Published ModelB resolves its own routes
        fn_b = manifest.resolve_function("SharedFX", preferred_model="ModelB")
        expr_b = manifest.resolve_expression("SharedStg", preferred_model="ModelB")
        self.assertIsNotNone(fn_b)
        self.assertEqual(fn_b.model_or_report, "ModelB")
        self.assertIsNotNone(expr_b)
        self.assertEqual(expr_b.model_or_report, "ModelB")

    def test_dev096_link_resolver_delegates_directly_to_manifest_and_dead_code_removed(self):
        """DEV-096: LinkResolver delegates directly to manifest without double-filtering scope; dead code is absent."""
        import pbip_doc.docgen.route_manifest as rm_mod

        self.assertFalse(hasattr(rm_mod, "_extract_inherited_model_name"))
        self.assertFalse(hasattr(PublicationScope, "is_dataflow_published"))
        self.assertFalse(hasattr(PublicationScope(), "include_dataflow"))

        model_dict = {
            "model_name": "ThinModel",
            "tables": [
                {
                    "name": "DimCustomer",
                    "is_inherited": True,
                    "inherited_model_name": "CorporateDW",
                },
                {
                    "name": "LocalFact",
                    "source_type": "PowerQuery",
                },
            ],
            "measures": [],
            "expressions": [],
        }
        cfg = DocGenConfig(
            include_models=False,
            include_inherited_entities=False,
            external_docs_base_url="https://docs.corp.internal/bi/models",
        )
        manifest = RouteManifest.build(model=model_dict, config=cfg, is_workspace=False)

        # Even though scope has include_models=False, LinkResolver delegates to manifest directly
        # so external inherited routes resolve while blocked local routes degrade cleanly.
        lr = LinkResolver(
            scope=PublicationScope(include_models=False),
            manifest=manifest,
            current_doc_path="index.html",
            is_html=True,
            target_model_name="ThinModel",
        )
        ext_link = lr.link_to_table("DimCustomer")
        self.assertIn('href="https://docs.corp.internal/bi/models/CorporateDW"', ext_link)
        local_plain = lr.link_to_table("LocalFact")
        self.assertNotIn("<a ", local_plain)
        self.assertEqual(local_plain, "<strong>LocalFact</strong>")

    def test_dev102_remote_measure_verified_against_route_manifest_and_public_api(self):
        """DEV-102: resolve_remote_measure_url verifies upstream measure & host table against RouteManifest; utils uses public API."""
        from pbip_doc.docgen.utils import (
            resolve_remote_table_url,
            resolve_remote_measure_url,
            WS_REL_ROOT_FROM_MEASURE,
        )

        root = Path("C:/mock_ws_dev102")
        m_up = DiscoveredModel(
            name="Corporate_DW",
            path=root / "Corporate_DW.SemanticModel",
            rel_path="Corporate_DW.SemanticModel",
            raw_name="Corporate_DW.SemanticModel",
            model_format="TMDL",
            tables=["DimCustomer", "SecretTable"],
            measures={
                "RemoteSales": "DimCustomer",
                "SecretKPI": "SecretTable",
            },
        )
        m_down = DiscoveredModel(
            name="ThinSales",
            path=root / "ThinSales.SemanticModel",
            rel_path="ThinSales.SemanticModel",
            raw_name="ThinSales.SemanticModel",
            model_format="TMDL",
            tables=["LocalMetrics"],
            measures={},
        )
        scan = WorkspaceScanResult(
            root_path=root,
            models={m_up.artifact_id: m_up, m_down.artifact_id: m_down},
            reports={},
        )
        cfg = DocGenConfig(excluded_tables=["SecretTable"])
        manifest = RouteManifest.build(scan_result=scan, config=cfg, is_workspace=True)

        thin_model = {
            "model_name": "ThinSales",
            "tables": [
                {"name": "DimCustomer", "is_inherited": True, "inherited_model_name": "Corporate_DW"},
                {"name": "SecretTable", "is_inherited": True, "inherited_model_name": "Corporate_DW"},
            ],
        }

        # 1. Published upstream measure & table -> valid cross-model URL
        pub_tbl_url = resolve_remote_table_url(
            thin_model["tables"][0], "DimCustomer", thin_model, cfg, WS_REL_ROOT_FROM_MEASURE, ".html", route_manifest=manifest
        )
        self.assertEqual(pub_tbl_url, "../../../../models/Corporate_DW/tables/DimCustomer.html")
        pub_meas_url = resolve_remote_measure_url(
            {"name": "RemoteSales", "table": "DimCustomer", "is_external_measure": True, "inherited_model_name": "Corporate_DW"},
            "RemoteSales", "DimCustomer", thin_model["tables"][0], thin_model, cfg, WS_REL_ROOT_FROM_MEASURE, ".html", route_manifest=manifest
        )
        self.assertEqual(pub_meas_url, "../../../../models/Corporate_DW/measures/DimCustomer/RemoteSales.html")

        # 2. Measure on excluded upstream table -> blocked (None, Zero 404)
        blk_meas_url = resolve_remote_measure_url(
            {"name": "SecretKPI", "table": "SecretTable", "is_external_measure": True, "inherited_model_name": "Corporate_DW"},
            "SecretKPI", "SecretTable", thin_model["tables"][1], thin_model, cfg, WS_REL_ROOT_FROM_MEASURE, ".html", route_manifest=manifest
        )
        self.assertIsNone(blk_meas_url)

        # 3. Non-existent measure in upstream model -> blocked (None, Zero 404)
        missing_meas_url = resolve_remote_measure_url(
            {"name": "NonExistentKPI", "table": "DimCustomer", "is_external_measure": True, "inherited_model_name": "Corporate_DW"},
            "NonExistentKPI", "DimCustomer", thin_model["tables"][0], thin_model, cfg, WS_REL_ROOT_FROM_MEASURE, ".html", route_manifest=manifest
        )
        self.assertIsNone(missing_meas_url)

        # 4. Upstream model with include_models=False -> blocked (None)
        cfg_no_up = DocGenConfig(overrides={"*Corporate_DW*": {"include_models": False}})
        manifest_no_up = RouteManifest.build(scan_result=scan, config=cfg_no_up, is_workspace=True)
        self.assertIsNone(
            resolve_remote_measure_url(
                {"name": "RemoteSales", "table": "DimCustomer", "is_external_measure": True, "inherited_model_name": "Corporate_DW"},
                "RemoteSales", "DimCustomer", thin_model["tables"][0], thin_model, cfg_no_up, WS_REL_ROOT_FROM_MEASURE, ".html", route_manifest=manifest_no_up
            )
        )

    def test_dev100_single_model_route_manifest_and_zero_404_builders(self):
        """DEV-100: Single-model MarkdownDocGenerator and HtmlDocGenerator build RouteManifest and emit Zero-404 links."""
        samples_dir = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"

        # Case A: include_models=False, include_etl=True -> ETL docs must NOT link to index or tables
        cfg_etl_only = DocGenConfig(include_models=False, include_etl=True, include_reports=False)
        md_gen = MarkdownDocGenerator(cfg_etl_only)
        md_docs = md_gen.generate_all_documents(samples_dir)
        self.assertIsNotNone(md_gen.route_manifest)
        self.assertTrue(md_gen.route_manifest.is_built())
        self.assertFalse(md_gen.route_manifest.is_workspace_manifest())
        self.assertIn("etl/README.md", md_docs)
        for path, content in md_docs.items():
            if path.endswith(".md"):
                self.assertNotIn("../README.md", content, msg=f"Broken model index link in {path}")
                self.assertNotIn("](../tables/", content, msg=f"Broken table link in {path}")

        html_gen = HtmlDocGenerator(cfg_etl_only)
        html_docs = html_gen.generate_all_documents(samples_dir)
        self.assertIsNotNone(html_gen.route_manifest)
        self.assertTrue(html_gen.route_manifest.is_built())
        self.assertIn("etl/index.html", html_docs)
        for path, content in html_docs.items():
            if path.endswith(".html"):
                self.assertNotIn('href="../index.html"', content, msg=f"Broken HTML model index link in {path}")
                self.assertNotIn('href="../tables/', content, msg=f"Broken HTML table link in {path}")
                self.assertNotIn("Model Overview", content, msg=f"Sidebar leaked Model Overview in {path}")

        # Case B: excluded_tables=["Customers"] and include_etl=False -> no links to Customers or etl/
        cfg_excl = DocGenConfig(include_models=True, include_etl=False, include_reports=True, excluded_tables=["Customers"])
        md_excl = MarkdownDocGenerator(cfg_excl).generate_all_documents(samples_dir)
        html_excl = HtmlDocGenerator(cfg_excl).generate_all_documents(samples_dir)
        self.assertNotIn("tables/Customers.md", md_excl)
        self.assertNotIn("tables/Customers.html", html_excl)
        for path, content in md_excl.items():
            if path.endswith(".md"):
                self.assertNotIn("Customers.md)", content, msg=f"404 MD link to excluded Customers in {path}")
                self.assertNotIn("etl/", content, msg=f"404 MD link to disabled ETL in {path}")
        for path, content in html_excl.items():
            if path.endswith(".html"):
                self.assertNotIn("Customers.html", content, msg=f"404 HTML link to excluded Customers in {path}")
                self.assertNotIn('href="../etl/', content, msg=f"404 HTML link to disabled ETL in {path}")

    def test_dev104_dev110_utils_index_filename_removed_and_index_url(self):
        """DEV-110: resolve_model_index_filename stub removed; resolve_model_index_url emits README.md."""
        import pbip_doc.docgen.utils as docgen_utils
        from pbip_doc.docgen.utils import resolve_model_index_url

        self.assertFalse(hasattr(docgen_utils, "resolve_model_index_filename"))
        self.assertEqual(resolve_model_index_url(None, "AnyModel"), "README.md")
        self.assertEqual(resolve_model_index_url(DocGenConfig(), "Custom", "tables"), "../README.md")
        self.assertEqual(
            resolve_model_index_url(DocGenConfig(base_doc_url="https://docs.corp/bi"), "Custom", "tables"),
            "https://docs.corp/bi/README.md",
        )

    def test_dev105_dev107_canonical_json_boundary_no_route_manifest_injection(self):
        """DEV-105/107: model_data stays 100% JSON-serializable before and after MD/HTML generators."""
        model_data = {
            "model_name": "PureModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "FactOrders",
                    "role": "FACT",
                    "source_type": "PowerQuery",
                    "columns": [{"name": "OrderId", "data_type": "int64"}],
                }
            ],
            "measures": [
                {
                    "name": "Order Count",
                    "table": "FactOrders",
                    "dax_expression": "COUNTROWS(FactOrders)",
                    "calculation_depth": 0,
                    "direct_measure_dependencies": [],
                }
            ],
            "expressions": [],
            "functions": [],
            "relationships": [],
        }

        before_json = json.dumps(model_data)
        self.assertTrue(before_json)

        md_gen = MarkdownDocGenerator(DocGenConfig())
        md_docs = md_gen.generate_all_documents(model_data)
        self.assertIn("README.md", md_docs)
        self.assertNotIn("route_manifest", model_data)
        self.assertNotIn("workspace_models", model_data)
        self.assertNotIn("workspace_model_measures", model_data)
        self.assertEqual(json.dumps(model_data), before_json)

        html_gen = HtmlDocGenerator(DocGenConfig())
        html_docs = html_gen.generate_all_documents(model_data)
        self.assertIn("index.html", html_docs)
        self.assertNotIn("route_manifest", model_data)
        self.assertNotIn("workspace_models", model_data)
        self.assertNotIn("workspace_model_measures", model_data)
        self.assertEqual(json.dumps(model_data), before_json)

    def test_dev106_single_model_html_layout_breadcrumbs_and_svg_manifest(self):
        """DEV-106 / ARC-025: HtmlDocGenerator universal WorkspaceHtmlLayoutBuilder & breadcrumbs/SVG use RouteManifest."""
        from unittest.mock import patch
        from pbip_doc.docgen.markdown.visual import PageVisualDocBuilder

        samples_dir = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"

        # 1. HtmlDocGenerator direct call with include_models=False, include_etl=True uses universal WorkspaceHtmlLayoutBuilder
        cfg_etl_only = DocGenConfig(include_models=False, include_etl=True, include_reports=False)
        sample_data = {
            "model_name": "SalesModel",
            "tables": [{"name": "FactSales", "role": "FACT", "source_type": "PowerQuery", "columns": []}],
            "measures": [{"name": "Total Sales", "table": "FactSales"}],
            "expressions": [{"query_name": "Stg_Sales", "is_staging": True, "full_m_expression": "let x = 1 in x"}],
            "functions": [{"name": "fxTax"}],
        }
        etl_docs = HtmlDocGenerator(cfg_etl_only).generate_documents_dict(sample_data)
        self.assertIn("etl/Stg_Sales.html", etl_docs)
        wrapped = etl_docs["etl/Stg_Sales.html"]
        self.assertNotIn("Model Overview", wrapped)
        self.assertNotIn("tables/FactSales.html", wrapped)
        self.assertIn('href="index.html"', wrapped)
        self.assertIn('href="FactSales.html"', wrapped)
        self.assertIn('class="nav-link active"', wrapped)

        # 2. HtmlDocGenerator passes route_manifest to PageVisualDocBuilder for SVG generation
        captured_manifests = []
        orig_init = PageVisualDocBuilder.__init__

        def spy_init(self_b, *args, **kwargs):
            captured_manifests.append(kwargs.get("route_manifest"))
            return orig_init(self_b, *args, **kwargs)

        with patch.object(PageVisualDocBuilder, "__init__", spy_init):
            html_docs = HtmlDocGenerator(DocGenConfig(include_models=True, include_reports=True)).generate_all_documents(
                samples_dir
            )

        self.assertGreater(len(captured_manifests), 0)
        self.assertTrue(all(m is not None for m in captured_manifests))
        etl_page = next(v for k, v in html_docs.items() if k.startswith("etl/") and k != "etl/index.html")
        self.assertIn('<a href="index.html">ETL</a>', etl_page)

    def test_dev107_index_doc_sources_degrades_when_upstream_unpublished(self):
        """DEV-107: IndexDocBuilder._section_sources() degrades to plain text when upstream model has include_models=False."""
        root = Path("C:/mock_ws_dev107")
        m_up = DiscoveredModel(
            name="Corporate_DW",
            path=root / "Corporate_DW.SemanticModel",
            rel_path="Corporate_DW.SemanticModel",
            raw_name="Corporate_DW.SemanticModel",
            model_format="TMDL",
            tables=["DimCustomer"],
            measures={},
        )
        m_down = DiscoveredModel(
            name="ThinSales",
            path=root / "ThinSales.SemanticModel",
            rel_path="ThinSales.SemanticModel",
            raw_name="ThinSales.SemanticModel",
            model_format="TMDL",
            tables=["LocalFact"],
            measures={},
        )
        scan = WorkspaceScanResult(
            root_path=root,
            models={m_up.artifact_id: m_up, m_down.artifact_id: m_down},
            reports={},
        )
        model_dict = {
            "model_name": "ThinSales",
            "project_name": "ThinSales",
            "data_sources_summary": [
                {
                    "source_type": "AnalysisServices",
                    "connection_string": "powerbi://api.powerbi.com/v1.0/myorg/WS",
                    "server": "powerbi://api.powerbi.com/v1.0/myorg/WS",
                    "database": "Corporate_DW",
                    "target_model_slug": "Corporate_DW",
                    "is_remote_model": True,
                    "is_in_workspace": True,
                }
            ],
            "tables": [],
            "measures": [],
        }

        # Case A: Upstream model published -> clickable canonical POSIX relative link
        cfg_pub = DocGenConfig()
        manifest_pub = RouteManifest.build(scan_result=scan, config=cfg_pub, is_workspace=True)
        sec_pub = IndexDocBuilder(model_dict, cfg_pub, route_manifest=manifest_pub)._section_sources()
        self.assertIn("[**Corporate_DW**](../Corporate_DW/README.md)", sec_pub.content)

        # Case B: Upstream model include_models=False -> plain text (Zero 404, no link)
        cfg_unpub = DocGenConfig(overrides={"*Corporate_DW*": {"include_models": False}})
        manifest_unpub = RouteManifest.build(scan_result=scan, config=cfg_unpub, is_workspace=True)
        sec_unpub = IndexDocBuilder(model_dict, cfg_unpub, route_manifest=manifest_unpub)._section_sources()
        self.assertNotIn("models/Corporate_DW/README.md", sec_unpub.content)
        self.assertNotIn("[**Corporate_DW**]", sec_unpub.content)
        self.assertIn("Corporate_DW", sec_unpub.content)

    def test_dev108_link_resolver_fallback_readme_effective_model_and_unified_fallback(self):
        """DEV-108: LinkResolver fallback emits README.md in MD, filters expressions by model_name, and unifies fallback."""
        scope = PublicationScope(include_models=True, include_reports=True, include_etl=True, published_models={"ModelA"})
        self.assertTrue(scope.is_expression_published("Stg_Orders", model_name="ModelA"))
        self.assertFalse(scope.is_expression_published("Stg_Orders", model_name="ModelB"))

        lr_md = LinkResolver(scope=scope, is_html=False, target_model_name="ModelB")
        self.assertEqual(lr_md.link_to_etl_overview(), "[**Power Query ETL**](etl/README.md)")
        self.assertEqual(lr_md.link_to_report_overview("ExecDashboard"), "[**ExecDashboard**](reports/ExecDashboard/README.md)")
        self.assertEqual(lr_md.link_to_report_overview(), "[**Report Overview**](reports/README.md)")
        self.assertEqual(lr_md.resolve_report_overview_url("ExecDashboard"), "reports/ExecDashboard/README.md")
        # effective_model ModelB not in published_models -> expression degrades cleanly
        self.assertIsNone(lr_md.resolve_expression_url("Stg_Orders"))
        self.assertEqual(lr_md.resolve_expression_url("Stg_Orders", model_name="ModelA"), "etl/Stg_Orders.md")

        # Unified _build_fallback_url parity between LinkResolver() and LinkResolver.for_builder()
        lr_direct = LinkResolver(current_doc_path="tables/Sales.md", is_html=False)
        lr_builder = LinkResolver.for_builder(DocGenConfig(), None, rel_doc_path="tables/Sales.md", is_html=False)
        self.assertEqual(lr_direct.resolve_table_url("Customer"), lr_builder.resolve_table_url("Customer"))
        self.assertEqual(lr_direct.resolve_etl_overview_url(), lr_builder.resolve_etl_overview_url())
        self.assertEqual(lr_direct.resolve_etl_overview_url(), "../etl/README.md")

    def test_dev109_manual_manifest_register_model_inventory_and_no_workspace_dict_fallback(self):
        """DEV-109: RouteManifest.register('model') populates inventory; utils has no legacy workspace_models fallback."""
        from pbip_doc.docgen.utils import resolve_workspace_model_slug, resolve_remote_table_url, WS_REL_ROOT_FROM_TABLE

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
        manifest.register(
            RouteTarget(
                canonical_path="models/CoreDW/tables/DimDate",
                entity_type="table",
                model_or_report="CoreDW",
                entity_name="DimDate",
            )
        )
        self.assertTrue(manifest.has_model_inventory("CoreDW"))
        self.assertTrue(manifest.is_workspace_manifest())
        self.assertEqual(resolve_workspace_model_slug("CoreDW", route_manifest=manifest), "CoreDW")

        # Legacy workspace_models dict is ignored when manifest is absent
        legacy_dict = {"workspace_models": {"CoreDW": "CoreDW"}}
        self.assertIsNone(resolve_workspace_model_slug("CoreDW", model_data=legacy_dict))

        # from_doc_path from models/ThinModel/functions/fxTest.md resolves ../../CoreDW/tables/DimDate.md
        tbl_obj = {"name": "DimDate", "is_inherited": True, "inherited_model_name": "CoreDW"}
        fn_url = resolve_remote_table_url(
            tbl_obj,
            "DimDate",
            {},
            DocGenConfig(),
            WS_REL_ROOT_FROM_TABLE,
            ".md",
            route_manifest=manifest,
            from_doc_path="models/ThinModel/functions/fxTest.md",
        )
        self.assertEqual(fn_url, "../../CoreDW/tables/DimDate.md")
        # Unregistered table on CoreDW (inventory now known via register('model')) -> None (Zero 404)
        missing_url = resolve_remote_table_url(
            {"name": "GhostTbl", "is_inherited": True, "inherited_model_name": "CoreDW"},
            "GhostTbl",
            {},
            DocGenConfig(),
            WS_REL_ROOT_FROM_TABLE,
            ".md",
            route_manifest=manifest,
            from_doc_path="models/ThinModel/functions/fxTest.md",
        )
        self.assertIsNone(missing_url)

    def test_dev111_index_doc_upstream_composite_links_and_utils_cleanup(self):
        """DEV-111: IndexDocBuilder resolves upstream links via LinkResolver; utils validates pre-populated slugs & drops dead helpers."""
        import pbip_doc.docgen.utils as docgen_utils
        from pbip_doc.docgen.markdown.index import IndexDocBuilder
        from pbip_doc.docgen.utils import get_model_upstream_summaries, normalize_data_source_entry

        self.assertFalse(hasattr(docgen_utils, "build_workspace_cross_model_measure_url"))
        self.assertFalse(hasattr(docgen_utils, "build_workspace_cross_model_table_url"))

        root = Path("C:/mock_ws_dev111")
        m_up = DiscoveredModel(
            name="Corporate_DW",
            path=root / "Corporate_DW.SemanticModel",
            rel_path="Corporate_DW.SemanticModel",
            raw_name="Corporate_DW.SemanticModel",
            model_format="TMDL",
            tables=["DimCustomer"],
            measures={},
        )
        m_down = DiscoveredModel(
            name="ThinSales",
            path=root / "ThinSales.SemanticModel",
            rel_path="ThinSales.SemanticModel",
            raw_name="ThinSales.SemanticModel",
            model_format="TMDL",
            tables=["DimCustomer", "FactLocal"],
            measures={},
        )
        scan = WorkspaceScanResult(
            root_path=root,
            models={m_up.artifact_id: m_up, m_down.artifact_id: m_down},
            reports={},
        )

        model_dict = {
            "model_name": "ThinSales",
            "project_name": "ThinSales",
            "upstream_models": [
                {
                    "name": "Corporate_DW",
                    "tables_count": 1,
                    "measures_count": 2,
                    "mode": "DirectQuery",
                    "target_model_slug": "Corporate_DW",
                    "is_in_workspace": True,
                }
            ],
            "data_sources_summary": [
                {
                    "source_type": "AnalysisServices",
                    "connection_string": "powerbi://api.powerbi.com/v1.0/myorg/WS",
                    "server": "powerbi://api.powerbi.com/v1.0/myorg/WS",
                    "database": "Corporate_DW",
                    "target_model_slug": "Corporate_DW",
                    "is_in_workspace": True,
                }
            ],
            "tables": [
                {"name": "DimCustomer", "is_inherited": True, "inherited_model_name": "Corporate_DW"},
                {"name": "FactLocal", "role": "FACT"},
            ],
            "measures": [],
            "relationships": [
                {
                    "from_table": "FactLocal",
                    "from_column": "CustKey",
                    "to_table": "DimCustomer",
                    "to_column": "CustKey",
                    "cardinality": "N:1",
                    "cross_filtering_behavior": "Single",
                    "is_active": True,
                }
            ],
        }

        # Case A: Corporate_DW published -> canonical relative link ../Corporate_DW/README.md (never ../../models/)
        cfg_pub = DocGenConfig()
        manifest_pub = RouteManifest.build(scan_result=scan, config=cfg_pub, is_workspace=True)
        idx_pub = IndexDocBuilder(model_dict, cfg_pub, route_manifest=manifest_pub)
        sec_rel_pub = idx_pub._section_relationship_table()
        arch_pub = idx_pub._build_architecture_and_relationships_section()
        self.assertIn("[**Corporate_DW**](../Corporate_DW/README.md)", sec_rel_pub.content)
        self.assertIn("[**Corporate_DW**](../Corporate_DW/README.md)", arch_pub)
        self.assertNotIn("../../models/Corporate_DW/README.md", sec_rel_pub.content)
        self.assertNotIn("../../models/Corporate_DW/README.md", arch_pub)

        # Case B: Corporate_DW unpublished -> pre-populated slug cleared to None, Zero-404 degradation
        cfg_unpub = DocGenConfig(overrides={"*Corporate_DW*": {"include_models": False}})
        manifest_unpub = RouteManifest.build(scan_result=scan, config=cfg_unpub, is_workspace=True)

        ups = get_model_upstream_summaries(model_dict, cfg_unpub, route_manifest=manifest_unpub)
        self.assertIsNone(ups[0]["target_model_slug"])
        self.assertFalse(ups[0]["is_in_workspace"])

        ds_norm = normalize_data_source_entry(
            model_dict["data_sources_summary"][0], model_dict, cfg_unpub, route_manifest=manifest_unpub
        )
        self.assertIsNone(ds_norm["target_model_slug"])
        self.assertFalse(ds_norm["is_in_workspace"])
        self.assertTrue(ds_norm["is_remote_model"])

        idx_unpub = IndexDocBuilder(model_dict, cfg_unpub, route_manifest=manifest_unpub)
        sec_rel_unpub = idx_unpub._section_relationship_table()
        arch_unpub = idx_unpub._build_architecture_and_relationships_section()
        self.assertNotIn("[**Corporate_DW**]", sec_rel_unpub.content)
        self.assertNotIn("[**Corporate_DW**]", arch_unpub)
        self.assertNotIn("models/Corporate_DW/README.md", sec_rel_unpub.content)
        self.assertNotIn("models/Corporate_DW/README.md", arch_unpub)

    def test_dev112_no_implicit_route_manifest_lookup_and_no_underscore_segments(self):
        """DEV-112: Builders, LinkResolver.for_builder, and utils ignore model_data['route_manifest'] and avoid '_' segments."""
        from pbip_doc.docgen.markdown.index import IndexDocBuilder
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.markdown.function import FunctionDocBuilder
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.markdown.dataflow import DataflowDocBuilder
        from pbip_doc.docgen.html.index import HtmlIndexBuilder
        from pbip_doc.docgen.utils import _resolve_remote_from_doc_path, resolve_workspace_model_slug

        sentinel_manifest = RouteManifest()
        sentinel_manifest.register(
            RouteTarget(
                canonical_path="models/GhostModel/index",
                md_canonical_path="models/GhostModel/README",
                entity_type="model",
                model_or_report="GhostModel",
                entity_name="GhostModel",
            )
        )
        model_with_injected = {
            "model_name": "PureModel",
            "project_name": "PureModel",
            "route_manifest": sentinel_manifest,
            "tables": [{"name": "FactOrders", "role": "FACT", "columns": []}],
            "measures": [{"name": "Orders Count", "table": "FactOrders", "dax_expression": "COUNTROWS(FactOrders)"}],
            "functions": [{"name": "fxHelper", "expression": "() => 1"}],
            "expressions": [{"query_name": "Stg_Orders", "full_m_expression": "let x = 1 in x"}],
        }
        cfg = DocGenConfig()

        # Explicit None must NOT fall back to model_with_injected["route_manifest"]
        self.assertIsNone(resolve_workspace_model_slug("GhostModel", model_data=model_with_injected))
        self.assertIsNone(
            LinkResolver.for_builder(cfg, None, "README.md", False, model_data=model_with_injected).manifest
        )

        builders = [
            IndexDocBuilder(model_with_injected, cfg),
            TableDocBuilder(model_with_injected["tables"][0], model_with_injected, cfg),
            MeasureDocBuilder(model_with_injected["measures"][0], model_with_injected, cfg),
            FunctionDocBuilder(model_with_injected["functions"][0], model_with_injected, cfg),
            ExpressionDocBuilder(model_with_injected["expressions"][0], model_with_injected, cfg),
            DataflowDocBuilder(model_with_injected, cfg),
            HtmlIndexBuilder(model_with_injected, cfg),
        ]
        for b in builders:
            self.assertIsNot(b.route_manifest, sentinel_manifest, msg=f"{type(b).__name__} leaked injected manifest")
            self.assertIsNot(b.link_resolver.manifest, sentinel_manifest)

        # No synthetic '_' segments in _resolve_remote_from_doc_path or LinkResolver
        ws_manifest = RouteManifest()
        ws_manifest.register(
            RouteTarget(
                canonical_path="models/ThinModel/index",
                md_canonical_path="models/ThinModel/README",
                entity_type="model",
                model_or_report="ThinModel",
                entity_name="ThinModel",
            )
        )
        ws_manifest.register(
            RouteTarget(
                canonical_path="models/CoreDW/tables/DimDate",
                entity_type="table",
                model_or_report="CoreDW",
                entity_name="DimDate",
            )
        )
        ws_manifest.register(
            RouteTarget(
                canonical_path="reports/ExecRep/index",
                md_canonical_path="reports/ExecRep/README",
                entity_type="report",
                model_or_report="ExecRep",
                entity_name="ExecRep",
            )
        )
        tbl_tgt = ws_manifest.resolve_model_table("CoreDW", "DimDate")
        eff_model_from = _resolve_remote_from_doc_path(
            "tables/FactSales.md", "../../..", tbl_tgt, manifest=ws_manifest, model_name="ThinModel"
        )
        self.assertEqual(eff_model_from, "models/ThinModel/tables/FactSales.md")
        self.assertNotIn("/_/", eff_model_from)

        eff_rep_from = _resolve_remote_from_doc_path(
            "visuals/Page1.html", "../../..", tbl_tgt, manifest=ws_manifest, report_name="ExecRep"
        )
        self.assertEqual(eff_rep_from, "reports/ExecRep/visuals/Page1.html")

        lr_ws = LinkResolver(manifest=ws_manifest, rel_root="../..", target_model_name="ThinModel", is_html=True)
        self.assertEqual(lr_ws.current_doc_path, "models/ThinModel/index.html")
        self.assertNotIn("_", lr_ws.current_doc_path)

        lr_plain = LinkResolver(rel_root="..", is_html=False)
        self.assertNotIn("_", lr_plain.current_doc_path)
        self.assertEqual(lr_plain.resolve_table_url("FactOrders"), "../tables/FactOrders.md")

    def test_dev113_html_svg_base_prefix_and_workspace_report_breadcrumbs(self):
        """DEV-113 / ARC-025: HtmlDocGenerator prefixes visual SVGs with base_prefix; universal sidebar uses aligned ETL labels."""
        from unittest.mock import patch
        from pbip_doc.docgen.markdown.visual import PageVisualDocBuilder

        samples_dir = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"

        # 1. HtmlDocGenerator with base_prefix yields visual SVG assets under base_prefix
        html_docs = HtmlDocGenerator(DocGenConfig(include_models=True, include_reports=True)).generate_documents_dict(
            samples_dir, base_prefix="models/Ecommerce_Sales"
        )
        svg_keys = [k for k in html_docs if k.endswith(".svg") and "/visuals/" in k]
        self.assertGreater(len(svg_keys), 0)
        self.assertTrue(all(k.startswith("models/Ecommerce_Sales/visuals/") for k in svg_keys), msg=f"Bad SVG keys: {svg_keys}")

        # 2. Universal WorkspaceHtmlLayoutBuilder sidebar via HtmlDocGenerator uses aligned ETL Overview label
        etl_docs = HtmlDocGenerator(DocGenConfig(include_models=False, include_etl=True, include_reports=False)).generate_documents_dict(
            {
                "model_name": "Ecom",
                "tables": [],
                "measures": [],
                "expressions": [{"query_name": "Stg_Orders", "full_m_expression": "let x = 1 in x"}],
            }
        )
        etl_idx_html = etl_docs["etl/index.html"]
        self.assertIn("<span>ETL Overview</span>", etl_idx_html)
        self.assertNotIn("<span>Dataflow</span>", etl_idx_html)
        self.assertNotIn("<span>Dataflow Overview</span>", etl_idx_html)

        # 3. WorkspaceDocGenerator passes route_manifest to PageVisualDocBuilder in MD & HTML and builds custom ext breadcrumbs
        scan = CodebaseScanner(samples_dir).scan(populate_symbols=True)
        cfg_aspx = DocGenConfig(html_extension=".aspx", include_models=True, include_reports=True)
        ws_gen = WorkspaceDocGenerator(cfg_aspx)

        captured_md_manifests = []
        captured_html_manifests = []
        orig_init = PageVisualDocBuilder.__init__

        def spy_md(self_b, *args, **kwargs):
            captured_md_manifests.append(kwargs.get("route_manifest"))
            return orig_init(self_b, *args, **kwargs)

        def spy_html(self_b, *args, **kwargs):
            captured_html_manifests.append(kwargs.get("route_manifest"))
            return orig_init(self_b, *args, **kwargs)

        with patch.object(PageVisualDocBuilder, "__init__", spy_md):
            ws_md = ws_gen.generate_all_markdown_documents(scan)
        self.assertGreater(len(captured_md_manifests), 0)
        self.assertTrue(all(m is not None for m in captured_md_manifests))
        self.assertTrue(any(k.startswith("reports/") and k.endswith(".svg") for k in ws_md))

        with patch.object(PageVisualDocBuilder, "__init__", spy_html):
            ws_html = ws_gen.generate_all_html_documents(scan)
        self.assertGreater(len(captured_html_manifests), 0)
        self.assertTrue(all(m is not None for m in captured_html_manifests))

        rep_overview = next(v for k, v in ws_html.items() if k.startswith("reports/") and k.endswith("/index.aspx"))
        self.assertIn('<a href="../../index.aspx">Workspace</a>', rep_overview)

        rep_vis = next(v for k, v in ws_html.items() if k.startswith("reports/") and "/visuals/" in k and k.endswith(".aspx"))
        self.assertIn('<a href="../../../index.aspx">Workspace</a>', rep_vis)
        self.assertIn('<a href="../index.aspx">', rep_vis)

    def test_dev114_remote_measure_upstream_host_table_clickable_model_and_table_filter(self):
        """DEV-114: Resolves upstream host table for container-hosted EXTERNALMEASURE, renders clickable Data Model link, and filters external measures in TableDocBuilder/HtmlTableBuilder."""
        from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
        from pbip_doc.docgen.html.table import HtmlTableBuilder
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        from pbip_doc.docgen.utils import WS_REL_ROOT_FROM_MEASURE, resolve_remote_table_url

        manifest = RouteManifest()
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/index",
                md_canonical_path="models/Corporate_DW/README",
                entity_type="model",
                model_or_report="Corporate_DW",
                entity_name="Corporate_DW",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/tables/Fact_Sales",
                entity_type="table",
                model_or_report="Corporate_DW",
                entity_name="Fact_Sales",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/measures/Fact_Sales/Total_Sales",
                entity_type="measure",
                model_or_report="Corporate_DW",
                entity_name="Total Sales",
                sub_entity="Fact_Sales",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/measures/Fact_Sales/Gross_Revenue",
                entity_type="measure",
                model_or_report="Corporate_DW",
                entity_name="Gross Revenue",
                sub_entity="Fact_Sales",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Composite_Hybrid_Sales/index",
                md_canonical_path="models/Composite_Hybrid_Sales/README",
                entity_type="model",
                model_or_report="Composite_Hybrid_Sales",
                entity_name="Composite_Hybrid_Sales",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Composite_Hybrid_Sales/tables/_PlanningMeasures",
                entity_type="table",
                model_or_report="Composite_Hybrid_Sales",
                entity_name="_PlanningMeasures",
            )
        )

        # Local utility measure container vs. inherited DirectQuery proxy table hosting EXTERNALMEASURE stubs
        local_container_tbl = {
            "name": "_PlanningMeasures",
            "role": "PARAMETER_UTILITY",
            "is_inherited": False,
            "columns": [{"name": "MeasurePlaceholder", "data_type": "string"}],
        }
        remote_fact_sales_tbl = {
            "name": "Fact_Sales",
            "role": "FACT",
            "is_inherited": True,
            "source_type": "InheritedEntity",
            "inherited_entity_name": "Fact_Sales",
            "inherited_model_name": "Corporate_DW",
            "inherited_expression_source": "DirectQuery to AS - Corporate_DW",
            "columns": [{"name": "SalesAmount", "data_type": "double"}],
        }
        ext_sales = {
            "name": "Total Sales",
            "table": "Fact_Sales",
            "dax_expression": 'EXTERNALMEASURE("Total Sales", INTEGER, "DirectQuery to AS - Corporate_DW")',
            "is_inherited": True,
            "is_external_measure": True,
            "inherited_model_name": "Corporate_DW",
            "calculation_depth": 0,
        }
        ext_gross = {
            "name": "Gross Revenue",
            "table": "Fact_Sales",
            "dax_expression": 'EXTERNALMEASURE("Gross Revenue", DOUBLE, "DirectQuery to AS - Corporate_DW")',
            "is_inherited": True,
            "is_external_measure": True,
            "inherited_model_name": "Corporate_DW",
            "calculation_depth": 0,
        }
        local_budget = {
            "name": "Total Budget",
            "table": "_PlanningMeasures",
            "dax_expression": "SUM(Fact_Budget_2026[BudgetAmount])",
            "is_inherited": False,
            "is_external_measure": False,
            "calculation_depth": 0,
        }
        local_kpi = {
            "name": "Budget Realization %",
            "table": "_PlanningMeasures",
            "dax_expression": "DIVIDE([Total Sales], [Total Budget], 0)",
            "calculation_depth": 1,
            "direct_measure_dependencies": ["Total Sales", "Total Budget"],
            "all_upstream_measures": ["Total Sales", "Total Budget", "Gross Revenue"],
            "downstream_measures": [],
            "referenced_columns": [],
            "referenced_functions": [],
        }
        full_model = {
            "model_name": "Composite_Hybrid_Sales",
            "project_name": "Composite_Hybrid_Sales",
            "tables": [local_container_tbl, remote_fact_sales_tbl],
            "measures": [ext_sales, ext_gross, local_budget, local_kpi],
        }

        cfg = DocGenConfig(include_inherited_entities=False)
        up_html = HtmlMeasureBuilder(local_kpi, full_model, cfg, route_manifest=manifest)._section_upstream_dependency("../..").content

        # Upstream host table resolved to Corporate_DW.Fact_Sales (not local _PlanningMeasures)
        self.assertIn(
            '<a href="../../../Corporate_DW/tables/Fact_Sales.html">Fact_Sales</a> <span class="badge badge-dim">Remote Entity</span>',
            up_html,
        )
        self.assertIn(
            '<a href="../../../Corporate_DW/index.html"><strong>Corporate_DW</strong></a>',
            up_html,
        )
        self.assertIn(
            '<a href="../../../Corporate_DW/measures/Fact_Sales/Total_Sales.html">[Total Sales]</a> <span class="badge badge-dim">Remote Measure</span>',
            up_html,
        )
        # Indirect dependency also uses resolved upstream table Fact_Sales and clickable Corporate_DW link
        self.assertIn(
            '<li><a href="../../../Corporate_DW/measures/Fact_Sales/Gross_Revenue.html"><code>[Gross Revenue]</code></a> (Fact_Sales) '
            '<span class="badge badge-dim">Remote Measure</span> '
            '<a href="../../../Corporate_DW/index.html"><strong>Corporate_DW</strong></a></li>',
            up_html,
        )
        # Local table _PlanningMeasures must NOT appear as host table of Remote Measure Total Sales
        self.assertNotIn(
            '<a href="../../../Corporate_DW/measures/Fact_Sales/Total_Sales.html">[Total Sales]</a> <span class="badge badge-dim">Remote Measure</span></td>\n            <td><a href="../../tables/_PlanningMeasures.html">',
            up_html,
        )

        # Custom .aspx extension parity
        cfg_aspx = DocGenConfig(include_inherited_entities=False, html_extension="aspx")
        up_aspx = HtmlMeasureBuilder(local_kpi, full_model, cfg_aspx, route_manifest=manifest)._section_upstream_dependency("../..").content
        self.assertIn('href="../../../Corporate_DW/tables/Fact_Sales.aspx"', up_aspx)
        self.assertIn('href="../../../Corporate_DW/index.aspx"', up_aspx)

        # Markdown clickable upstream model
        up_md = MeasureDocBuilder(local_kpi, full_model, cfg, route_manifest=manifest)._section_upstream().content
        self.assertIn(
            "[Total Sales](../../../Corporate_DW/measures/Fact_Sales/Total_Sales.md) *(External Measure - Model: [**Corporate_DW**](../../../Corporate_DW/README.md))*",
            up_md,
        )

        # Graceful degradation when upstream model is NOT published in manifest
        manifest_unpublished = RouteManifest()
        manifest_unpublished.register(
            RouteTarget(
                canonical_path="models/Composite_Hybrid_Sales/index",
                md_canonical_path="models/Composite_Hybrid_Sales/README",
                entity_type="model",
                model_or_report="Composite_Hybrid_Sales",
                entity_name="Composite_Hybrid_Sales",
            )
        )
        up_unpub_html = HtmlMeasureBuilder(
            local_kpi, full_model, cfg, route_manifest=manifest_unpublished
        )._section_upstream_dependency("../..").content
        self.assertIn('<span class="badge badge-dim">Corporate_DW</span>', up_unpub_html)
        self.assertNotIn("Corporate_DW/index.html", up_unpub_html)
        self.assertNotIn("Corporate_DW/tables/", up_unpub_html)

        # resolve_remote_table_url handles table_obj=None or inherited table with fallback_model_name (ARC-028: root URL)
        cfg_ext = DocGenConfig(external_docs_base_url="https://docs.company.internal/models")
        self.assertEqual(
            resolve_remote_table_url(
                None,
                "Fact_Sales",
                full_model,
                cfg_ext,
                WS_REL_ROOT_FROM_MEASURE,
                ".html",
                fallback_model_name="Corporate_DW",
            ),
            "https://docs.company.internal/models/Corporate_DW",
        )
        self.assertEqual(
            resolve_remote_table_url(
                remote_fact_sales_tbl,
                "Fact_Sales",
                full_model,
                cfg_ext,
                WS_REL_ROOT_FROM_MEASURE,
                ".html",
                fallback_model_name="Corporate_DW",
            ),
            "https://docs.company.internal/models/Corporate_DW",
        )

        # TableDocBuilder & HtmlTableBuilder exclude external/inherited measures when include_inherited_entities=False
        local_tbl_md = TableDocBuilder(local_container_tbl, full_model, cfg, route_manifest=manifest)
        self.assertEqual([m["name"] for m in local_tbl_md.measures], ["Total Budget", "Budget Realization %"])
        local_tbl_html = HtmlTableBuilder(local_container_tbl, full_model, cfg, route_manifest=manifest).build_content()
        self.assertIn('<div class="kpi-label">Host Measures</div>\n          <div class="kpi-value">2</div>', local_tbl_html)

        tbl_md_builder = TableDocBuilder(remote_fact_sales_tbl, full_model, cfg, route_manifest=manifest)
        self.assertEqual(tbl_md_builder.measures, [])
        tbl_html_content = HtmlTableBuilder(remote_fact_sales_tbl, full_model, cfg, route_manifest=manifest).build_content()
        self.assertIn('<div class="kpi-label">Host Measures</div>\n          <div class="kpi-value">0</div>', tbl_html_content)
        self.assertNotIn(">[Total Sales]<", tbl_html_content)
        self.assertNotIn(">[Gross Revenue]<", tbl_html_content)
        self.assertNotIn("EXTERNALMEASURE", tbl_html_content)

        # When include_inherited_entities=True, all hosted measures appear normally on Fact_Sales
        cfg_inc = DocGenConfig(include_inherited_entities=True)
        tbl_md_inc = TableDocBuilder(remote_fact_sales_tbl, full_model, cfg_inc, route_manifest=manifest)
        self.assertEqual(len(tbl_md_inc.measures), 2)
        tbl_html_inc = HtmlTableBuilder(remote_fact_sales_tbl, full_model, cfg_inc, route_manifest=manifest).build_content()
        self.assertIn('<div class="kpi-label">Host Measures</div>\n          <div class="kpi-value">2</div>', tbl_html_inc)
        self.assertIn(">[Total Sales]<", tbl_html_inc)
        self.assertIn(">[Gross Revenue]<", tbl_html_inc)

    def test_dev115_dev118_remote_measure_symmetry_and_sot_extraction(self):
        """DEV-115 & DEV-118: Dual-engine symmetry without pre-populated inherited_model_name, SoT EXTERNALMEASURE helpers, remote_context reuse, and parser pre-resolution."""
        from unittest.mock import patch
        from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.utils import (
            WS_REL_ROOT_FROM_MEASURE,
            resolve_remote_measure_context,
            resolve_remote_measure_url,
        )
        from pbip_doc.model_schema import (
            extract_external_measure_metadata,
            extract_inherited_model_from_source,
        )
        from pbip_doc.parser import PBIPParser

        # 0. Single Source of Truth helpers in model_schema
        self.assertEqual(
            extract_external_measure_metadata("EXTERNALMEASURE('Total Sales', DOUBLE, 'DirectQuery to AS - Corp')", "Fallback"),
            ("Total Sales", "DirectQuery to AS - Corp"),
        )
        self.assertEqual(
            extract_external_measure_metadata('EXTERNALMEASURE("Customer\'s Sales", CURRENCY, "DirectQuery to AS - Corporate_DW")', "Fallback"),
            ("Customer's Sales", "DirectQuery to AS - Corporate_DW"),
        )
        self.assertEqual(extract_external_measure_metadata("SUM(Sales[Amount])", "Fallback"), ("Fallback", None))
        self.assertEqual(extract_inherited_model_from_source("DirectQuery to AS - Corporate_DW"), "Corporate_DW")
        self.assertIsNone(extract_inherited_model_from_source("DatabaseQuery"))

        manifest = RouteManifest()
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/index",
                md_canonical_path="models/Corporate_DW/README",
                entity_type="model",
                model_or_report="Corporate_DW",
                entity_name="Corporate_DW",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/tables/Fact_Sales",
                entity_type="table",
                model_or_report="Corporate_DW",
                entity_name="Fact_Sales",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Corporate_DW/measures/Fact_Sales/Total_Sales",
                entity_type="measure",
                model_or_report="Corporate_DW",
                entity_name="Total Sales",
                sub_entity="Fact_Sales",
            )
        )
        manifest.register(
            RouteTarget(
                canonical_path="models/Composite_Hybrid_Sales/index",
                md_canonical_path="models/Composite_Hybrid_Sales/README",
                entity_type="model",
                model_or_report="Composite_Hybrid_Sales",
                entity_name="Composite_Hybrid_Sales",
            )
        )

        local_container_tbl = {
            "name": "_PlanningMeasures",
            "role": "PARAMETER_UTILITY",
            "is_inherited": False,
            "columns": [{"name": "MeasurePlaceholder", "data_type": "string"}],
        }
        # Inherited proxy table WITHOUT inherited_model_name / inherited_expression_source pre-populated
        remote_fact_sales_tbl = {
            "name": "Fact_Sales",
            "role": "FACT",
            "is_inherited": True,
            "source_type": "InheritedEntity",
            "inherited_entity_name": "Fact_Sales",
            "columns": [{"name": "SalesAmount", "data_type": "double"}],
        }
        # Note: NO inherited_model_name and NO inherited_measure_name pre-populated in JSON dict
        ext_sales_no_model_prop = {
            "name": "Total Sales",
            "table": "Fact_Sales",
            "dax_expression": 'EXTERNALMEASURE("Total Sales", INTEGER, "DirectQuery to AS - Corporate_DW")',
            "is_inherited": True,
            "is_external_measure": True,
            "calculation_depth": 0,
        }
        local_kpi = {
            "name": "Budget Realization %",
            "table": "_PlanningMeasures",
            "dax_expression": "DIVIDE([Total Sales], 100, 0)",
            "calculation_depth": 1,
            "direct_measure_dependencies": ["Total Sales"],
            "all_upstream_measures": ["Total Sales"],
            "downstream_measures": [],
            "referenced_columns": [],
            "referenced_functions": [],
        }
        full_model = {
            "model_name": "Composite_Hybrid_Sales",
            "project_name": "Composite_Hybrid_Sales",
            "tables": [local_container_tbl, remote_fact_sales_tbl],
            "measures": [ext_sales_no_model_prop, local_kpi],
        }

        cfg = DocGenConfig(include_inherited_entities=False)

        # 1. Dual-engine symmetry: both HtmlMeasureBuilder and MeasureDocBuilder extract Corporate_DW from 3rd arg
        up_html = HtmlMeasureBuilder(local_kpi, full_model, cfg, route_manifest=manifest)._section_upstream_dependency("../..").content
        up_md = MeasureDocBuilder(local_kpi, full_model, cfg, route_manifest=manifest)._section_upstream().content
        self.assertIn('<a href="../../../Corporate_DW/index.html"><strong>Corporate_DW</strong></a>', up_html)
        self.assertIn('<a href="../../../Corporate_DW/tables/Fact_Sales.html">Fact_Sales</a> <span class="badge badge-dim">Remote Entity</span>', up_html)
        self.assertIn(
            "[Total Sales](../../../Corporate_DW/measures/Fact_Sales/Total_Sales.md) *(External Measure - Model: [**Corporate_DW**](../../../Corporate_DW/README.md))*",
            up_md,
        )

        # Also verify MeasureDocBuilder._section_description uses resolved physical table Fact_Sales
        ext_desc_md = MeasureDocBuilder(ext_sales_no_model_prop, full_model, cfg, route_manifest=manifest)._section_description().content
        self.assertIn("from the physical table `Fact_Sales`", ext_desc_md)
        self.assertIn("[Total Sales](../../../Corporate_DW/measures/Fact_Sales/Total_Sales.md)", ext_desc_md)

        # 2. resolve_remote_measure_context returns clean SoT dict and resolve_remote_measure_url reuses remote_context without recomputing
        ctx = resolve_remote_measure_context(
            ext_sales_no_model_prop,
            "Total Sales",
            "Fact_Sales",
            remote_fact_sales_tbl,
            model_data=full_model,
            config=cfg,
            route_manifest=manifest,
        )
        self.assertEqual(ctx["remote_measure_name"], "Total Sales")
        self.assertEqual(ctx["inherited_model_name"], "Corporate_DW")
        self.assertEqual(ctx["remote_table_name"], "Fact_Sales")
        self.assertIs(ctx["remote_table_obj"], remote_fact_sales_tbl)
        with patch("pbip_doc.docgen.utils.resolve_remote_measure_context", side_effect=AssertionError("Must reuse remote_context")):
            reused_url = resolve_remote_measure_url(
                ext_sales_no_model_prop,
                ctx["remote_measure_name"],
                ctx["remote_table_name"],
                ctx["remote_table_obj"],
                full_model,
                cfg,
                WS_REL_ROOT_FROM_MEASURE,
                ".md",
                route_manifest=manifest,
                remote_context=ctx,
            )
        self.assertEqual(reused_url, "../../../../models/Corporate_DW/measures/Fact_Sales/Total_Sales.md")

        # 3. Parser pre-resolution populates inherited_measure_name & inherited_model_name in inherited proxy table Fact_Sales.tmdl
        with tempfile.TemporaryDirectory() as tmpdir:
            tmdl_root = Path(tmpdir) / "Composite.SemanticModel" / "definition"
            tables_dir = tmdl_root / "tables"
            tables_dir.mkdir(parents=True)
            (tmdl_root / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")
            (tables_dir / "Fact_Sales.tmdl").write_text(
                "table Fact_Sales\n"
                "\tmeasure 'Local Sales Alias' = EXTERNALMEASURE(\"Customer's Sales\", CURRENCY, \"DirectQuery to AS - Corporate_DW\")\n"
                "\tpartition Fact_Sales = entity\n"
                "\t\tmode: directQuery\n"
                "\t\tentityName: Fact_Sales\n"
                "\t\texpressionSource: DatabaseQuery\n",
                encoding="utf-8",
            )
            parsed = PBIPParser().parse(str(Path(tmpdir) / "Composite.SemanticModel"))
            parsed_m = next(m for m in parsed.measures if m.name == "Local Sales Alias")
            self.assertEqual(parsed_m.inherited_measure_name, "Customer's Sales")
            self.assertEqual(parsed_m.inherited_model_name, "Corporate_DW")

    def test_dev117_link_resolver_standalone_cross_model_guard_and_table_measures(self):
        """DEV-117: Standalone LinkResolver blocks cross-model overview links when target_model_name is None; TableDocBuilder._section_measures omits dead branch."""
        from pbip_doc.docgen.markdown.table import TableDocBuilder

        lr_md = LinkResolver(manifest=None, target_model_name=None, is_html=False)
        self.assertIsNone(lr_md.resolve_model_overview_url("OtherModel"))
        self.assertEqual(lr_md.resolve_model_overview_url(), "README.md")

        lr_html = LinkResolver(manifest=None, target_model_name=None, is_html=True)
        self.assertIsNone(lr_html.resolve_model_overview_url("OtherModel"))
        self.assertEqual(lr_html.resolve_model_overview_url(), "index.html")

        tbl = {
            "name": "_PlanningMeasures",
            "role": "PARAMETER_UTILITY",
            "is_inherited": False,
            "columns": [{"name": "Dummy", "data_type": "string"}],
        }
        model = {
            "model_name": "CompositeModel",
            "tables": [tbl],
            "measures": [
                {
                    "name": "LocalKPI",
                    "table": "_PlanningMeasures",
                    "dax_expression": "SUM(Sales[Amount])",
                    "is_inherited": False,
                    "is_external_measure": False,
                    "calculation_depth": 0,
                },
                {
                    "name": "RemoteKPI",
                    "table": "_PlanningMeasures",
                    "dax_expression": 'EXTERNALMEASURE("RemoteKPI", INTEGER, "DirectQuery to AS - DW")',
                    "is_inherited": True,
                    "is_external_measure": True,
                    "calculation_depth": 0,
                },
            ],
        }
        sec = TableDocBuilder(tbl, model, DocGenConfig(include_inherited_entities=False))._section_measures()
        self.assertIsNotNone(sec)
        self.assertIn("[LocalKPI](../measures/_PlanningMeasures/LocalKPI.md)", sec.content)
        self.assertNotIn("RemoteKPI", sec.content)

    def test_dev123_entity_builder_helper_measure_slugs_and_engine_model_name_forwarding(self):
        """DEV-123: LinkResolver.for_entity_builder, _allocate_measure_slugs, and engine model_name forwarding."""
        from pbip_doc.docgen.route_manifest import _allocate_measure_slugs

        # 1. _allocate_measure_slugs two-level disambiguation
        host_map, meas_maps = _allocate_measure_slugs([
            ("Total Sales", "Sales"),
            ("total sales", "Sales"),
            ("Avg Price", "sales"),
        ])
        self.assertNotEqual(host_map["Sales"], host_map["sales"])
        self.assertNotEqual(meas_maps["Sales"]["Total Sales"], meas_maps["Sales"]["total sales"])
        self.assertEqual(meas_maps["sales"]["Avg Price"], "Avg_Price")

        # 2. LinkResolver.for_entity_builder resolves manifest path & falls back cleanly
        model = {
            "model_name": "AlphaModel",
            "tables": [{"name": "FactSales", "columns": []}],
            "measures": [{"name": "Revenue", "table": "FactSales", "dax_expression": "1"}],
            "functions": [{"name": "fxRate", "expression": "() => 1"}],
            "expressions": [{"query_name": "StgSales", "is_staging": True, "full_m_expression": "let x = 1 in x"}],
        }
        cfg = DocGenConfig()
        manifest = RouteManifest.build(model=model, scope=PublicationScope(), config=cfg, is_workspace=False)

        lr_meas_html = LinkResolver.for_entity_builder(
            cfg,
            manifest,
            "measure",
            "Revenue",
            "measures/FactSales/Revenue_fallback.html",
            is_html=True,
            model_data=model,
            project_name="FallbackProj",
            table_name="FactSales",
        )
        self.assertEqual(lr_meas_html.current_doc_path, "measures/FactSales/Revenue.html")
        self.assertEqual(lr_meas_html.target_model_name, "AlphaModel")

        lr_missing_md = LinkResolver.for_entity_builder(
            cfg,
            manifest,
            "table",
            "NonExistentTable",
            "tables/NonExistentTable.md",
            is_html=False,
            model_data={},
            project_name="ProjFallback",
        )
        self.assertEqual(lr_missing_md.current_doc_path, "tables/NonExistentTable.md")
        self.assertEqual(lr_missing_md.target_model_name, "ProjFallback")

        # 3. model_name forwarding in HtmlDocGenerator and MarkdownDocGenerator dict/all wrappers
        ws_manifest = RouteManifest.build(
            scan_result=WorkspaceScanResult(
                root_path=Path("C:/mock_ws_dev123"),
                models={
                    "m1": DiscoveredModel(
                        name="CanonicalModelName",
                        path=Path("C:/mock_ws_dev123/CanonicalModelName.SemanticModel"),
                        rel_path="CanonicalModelName.SemanticModel",
                        raw_name="CanonicalModelName.SemanticModel",
                        model_format="TMDL",
                        tables=["FactSales"],
                        measures={"Revenue": "FactSales"},
                    )
                },
                reports={},
            ),
            config=cfg,
            is_workspace=True,
        )
        raw_dict = {
            "tables": [{"name": "FactSales", "role": "FACT", "columns": []}],
            "measures": [{"name": "Revenue", "table": "FactSales", "dax_expression": "1", "calculation_depth": 0}],
            "expressions": [],
            "functions": [],
            "relationships": [],
        }
        html_docs = HtmlDocGenerator(cfg, route_manifest=ws_manifest).generate_all_documents(
            raw_dict,
            model_name="CanonicalModelName",
        )
        self.assertIn("tables/FactSales.html", html_docs)
        self.assertIn("measures/FactSales/Revenue.html", html_docs)

        md_docs = MarkdownDocGenerator(cfg, route_manifest=ws_manifest).generate_all_documents(
            raw_dict,
            model_name="CanonicalModelName",
        )
        self.assertIn("tables/FactSales.md", md_docs)
        self.assertIn("measures/FactSales/Revenue.md", md_docs)


if __name__ == "__main__":
    unittest.main()
