"""
Unit tests for Deterministic Filename Disambiguation (Anti-Collision).
Covers `build_disambiguated_slug_map`, `RouteManifest` SSOT slug allocation,
Markdown/HTML single-model and workspace disk writes, SVG page/diagram assets,
and Zero-404 link integrity across colliding and non-colliding entities.
100% Python Standard Library. Zero external dependencies.
"""

import hashlib
import posixpath
import re
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Iterable, Set

from pbip_doc.codebase_scanner import (
    DiscoveredModel,
    DiscoveredReport,
    WorkspaceScanResult,
)
from pbip_doc.docgen import (
    DocGenConfig,
    HtmlDocGenerator,
    MarkdownDocGenerator,
    RouteManifest,
    WorkspaceDocGenerator,
)
from pbip_doc.docgen.utils import build_disambiguated_slug_map, sanitize_filename
from pbip_doc.model_schema import (
    FunctionDefinition,
    MeasureDefinition,
    PBIPSemanticModel,
    PowerQueryLineageNode,
    RelationshipDefinition,
    TableDefinition,
    TableRole,
    TableRoleClassification,
)
from pbip_doc.report_schema import (
    BoundingBox,
    CalculationContext,
    EvaluatedMetric,
    PBIPReportModel,
    PageDefinition,
    SpatialPosition,
    VisualDefinition,
)


def _h6(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]


def _assert_zero_404_markdown(
    test_case: unittest.TestCase,
    base_dir: Path,
    written_rel_paths: Iterable[str],
) -> None:
    base_dir = base_dir.resolve()
    existing_norm: Set[str] = {
        p.resolve().relative_to(base_dir).as_posix().lower()
        for p in base_dir.rglob("*")
        if p.is_file()
    }
    link_re = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
    for rel_path in written_rel_paths:
        norm_rel = rel_path.replace("\\", "/")
        if not norm_rel.endswith(".md"):
            continue
        text = (base_dir / norm_rel).read_text(encoding="utf-8")
        cur_dir = posixpath.dirname(norm_rel)
        for match in link_re.finditer(text):
            target = match.group(1).strip().split("#", 1)[0]
            if not target or "://" in target or target.startswith("mailto:"):
                continue
            resolved = posixpath.normpath(
                posixpath.join(cur_dir, target) if cur_dir else target
            )
            test_case.assertIn(
                resolved.lower(),
                existing_norm,
                f"Broken Markdown link in {norm_rel}: '{target}' -> '{resolved}'",
            )


def _assert_zero_404_html(
    test_case: unittest.TestCase,
    base_dir: Path,
    written_rel_paths: Iterable[str],
) -> None:
    base_dir = base_dir.resolve()
    existing_norm: Set[str] = {
        p.resolve().relative_to(base_dir).as_posix().lower()
        for p in base_dir.rglob("*")
        if p.is_file()
    }
    attr_re = re.compile(r'(?:href|src)="([^"]+)"')
    for rel_path in written_rel_paths:
        norm_rel = rel_path.replace("\\", "/")
        if not norm_rel.endswith((".html", ".aspx")):
            continue
        text = (base_dir / norm_rel).read_text(encoding="utf-8")
        cur_dir = posixpath.dirname(norm_rel)
        for match in attr_re.finditer(text):
            target = match.group(1).strip().split("#", 1)[0]
            if not target or "://" in target or target.startswith(("mailto:", "data:")):
                continue
            resolved = posixpath.normpath(
                posixpath.join(cur_dir, target) if cur_dir else target
            )
            test_case.assertIn(
                resolved.lower(),
                existing_norm,
                f"Broken HTML link in {norm_rel}: '{target}' -> '{resolved}'",
            )


def _make_visual(visual_id: str, table: str, measure: str) -> VisualDefinition:
    return VisualDefinition(
        visual_id=visual_id,
        visual_type="card",
        title=f"Card {measure}",
        spatial_position=SpatialPosition(
            bounding_box=BoundingBox(x=10, y=10, width=200, height=120),
            zone="Top-Left",
            center_x=110.0,
            center_y=70.0,
        ),
        calculation_context=CalculationContext(
            evaluated_metrics=[
                EvaluatedMetric(
                    model_key=f"{table}[{measure}]",
                    table=table,
                    field=measure,
                    field_type="MEASURE",
                    role="Values",
                )
            ]
        ),
    )


class TestBuildDisambiguatedSlugMap(unittest.TestCase):
    def test_non_colliding_and_duplicate_raw_names_have_no_suffix(self):
        slugs = build_disambiguated_slug_map(["Orders", "Customers", "Orders"])
        self.assertEqual(slugs, {"Orders": "Orders", "Customers": "Customers"})

    def test_sanitized_collision_disambiguates_all_colliding_entries(self):
        slugs = build_disambiguated_slug_map(["Margin %", "Margin #", "Revenue"])
        self.assertEqual(slugs["Revenue"], "Revenue")
        self.assertEqual(slugs["Margin %"], f"Margin_{_h6('Margin %')}")
        self.assertEqual(slugs["Margin #"], f"Margin_{_h6('Margin #')}")
        self.assertNotEqual(slugs["Margin %"], slugs["Margin #"])

    def test_case_insensitive_collision_disambiguates_both_entries(self):
        slugs = build_disambiguated_slug_map(["Sales", "sales", "Calendar"])
        self.assertEqual(slugs["Calendar"], "Calendar")
        self.assertEqual(slugs["Sales"], f"Sales_{_h6('Sales')}")
        self.assertEqual(slugs["sales"], f"sales_{_h6('sales')}")
        self.assertNotEqual(slugs["Sales"].lower(), slugs["sales"].lower())

    def test_empty_string_edge_case(self):
        alone = build_disambiguated_slug_map(["", "Orders"])
        self.assertEqual(alone[""], "unnamed")
        self.assertEqual(alone["Orders"], "Orders")

        colliding = build_disambiguated_slug_map(["", "unnamed"])
        self.assertEqual(colliding[""], f"unnamed_{_h6('')}")
        self.assertEqual(colliding["unnamed"], f"unnamed_{_h6('unnamed')}")
        self.assertNotEqual(colliding[""], colliding["unnamed"])


class TestSingleModelFilenameCollisions(unittest.TestCase):
    def _build_colliding_model_and_report(self):
        t_upper = TableDefinition(
            name="Sales",
            role=TableRole.FACT,
            classification_reasoning=TableRoleClassification(
                role=TableRole.FACT, confidence_score=1.0
            ),
            source_type="PowerQuery",
            power_query_lineage=PowerQueryLineageNode(
                query_name="Sales",
                target_table="Sales",
                is_staging=False,
                full_m_expression='let Source = #table({"Id"}, {{1}}) in Source',
            ),
        )
        t_lower = TableDefinition(
            name="sales",
            role=TableRole.DIMENSION,
            classification_reasoning=TableRoleClassification(
                role=TableRole.DIMENSION, confidence_score=1.0
            ),
            source_type="PowerQuery",
            power_query_lineage=PowerQueryLineageNode(
                query_name="sales",
                target_table="sales",
                is_staging=False,
                full_m_expression='let Source = #table({"Id"}, {{1}}) in Source',
            ),
        )
        t_plain = TableDefinition(
            name="DimDate",
            role=TableRole.DATE_DIMENSION,
            classification_reasoning=TableRoleClassification(
                role=TableRole.DATE_DIMENSION, confidence_score=1.0
            ),
            source_type="CalculatedTable",
        )

        m_pct = MeasureDefinition(
            name="Margin %",
            table="Sales",
            dax_expression="0.25",
            calculation_depth=0,
        )
        m_hash = MeasureDefinition(
            name="Margin #",
            table="Sales",
            dax_expression="100",
            calculation_depth=0,
        )
        m_plain = MeasureDefinition(
            name="Total Orders",
            table="DimDate",
            dax_expression="COUNTROWS(Sales)",
            calculation_depth=0,
            referenced_tables=["Sales"],
        )

        fn_upper = FunctionDefinition(
            name="CalcTax",
            expression="(x) => x * 0.22",
            parameters_signature="(x)",
            downstream_measures=["Margin %"],
        )
        fn_lower = FunctionDefinition(
            name="calctax",
            expression="(x) => x * 0.10",
            parameters_signature="(x)",
            downstream_measures=["Margin #"],
        )
        fn_plain = FunctionDefinition(
            name="FormatQty",
            expression="(q) => q",
            parameters_signature="(q)",
        )

        expr_upper = PowerQueryLineageNode(
            query_name="StagingData",
            target_table=None,
            full_m_expression='let S = 1 in S',
            is_staging=True,
        )
        expr_lower = PowerQueryLineageNode(
            query_name="stagingdata",
            target_table=None,
            full_m_expression='let S = 2 in S',
            is_staging=True,
        )

        rels = [
            RelationshipDefinition(
                id="rel1",
                from_table="Sales",
                from_column="DateKey",
                to_table="DimDate",
                to_column="DateKey",
                cardinality="ManyToOne",
                cross_filtering_behavior="OneDirection",
            ),
            RelationshipDefinition(
                id="rel2",
                from_table="sales",
                from_column="DateKey",
                to_table="DimDate",
                to_column="DateKey",
                cardinality="ManyToOne",
                cross_filtering_behavior="OneDirection",
            ),
        ]

        model = PBIPSemanticModel(
            model_name="CollisionModel",
            source_format="TMDL",
            tables=[t_upper, t_lower, t_plain],
            measures=[m_pct, m_hash, m_plain],
            functions=[fn_upper, fn_lower, fn_plain],
            expressions=[expr_upper, expr_lower],
            relationships=rels,
        )

        report = PBIPReportModel(
            report_name="CollisionReport",
            source_path="CollisionReport.Report",
            format="PBIR",
            pages=[
                PageDefinition(
                    page_id="p1",
                    display_name="Overview",
                    page_number=1,
                    visuals=[_make_visual("vis1", "Sales", "Margin %")],
                ),
                PageDefinition(
                    page_id="p2",
                    display_name="overview",
                    page_number=2,
                    visuals=[_make_visual("vis2", "Sales", "Margin #")],
                ),
                PageDefinition(
                    page_id="p3",
                    display_name="Summary",
                    page_number=3,
                    visuals=[_make_visual("vis3", "DimDate", "Total Orders")],
                ),
            ],
        )
        return model, report

    def test_single_model_markdown_and_html_collisions_zero_404(self):
        model, report = self._build_colliding_model_and_report()
        cfg = DocGenConfig(include_relationship_diagrams=True)
        manifest = RouteManifest.build(
            model=model,
            report=report,
            config=cfg,
            is_workspace=False,
        )

        # Verify RouteManifest SSOT slugs
        self.assertEqual(
            manifest.resolve_measure("Margin %", table_name="Sales").canonical_path,
            f"measures/Sales/Margin_{_h6('Margin %')}",
        )
        self.assertEqual(
            manifest.resolve_measure("Margin #", table_name="Sales").canonical_path,
            f"measures/Sales/Margin_{_h6('Margin #')}",
        )
        self.assertEqual(
            manifest.resolve_measure("Total Orders", table_name="DimDate").canonical_path,
            "measures/DimDate/Total_Orders",
        )
        self.assertEqual(
            manifest.resolve_table("Sales").canonical_path,
            f"tables/Sales_{_h6('Sales')}",
        )
        self.assertEqual(
            manifest.resolve_table("sales").canonical_path,
            f"tables/sales_{_h6('sales')}",
        )
        self.assertEqual(
            manifest.resolve_table("DimDate").canonical_path,
            "tables/DimDate",
        )
        self.assertEqual(
            manifest.resolve_function("CalcTax").canonical_path,
            f"functions/CalcTax_{_h6('CalcTax')}",
        )
        self.assertEqual(
            manifest.resolve_function("calctax").canonical_path,
            f"functions/calctax_{_h6('calctax')}",
        )
        self.assertEqual(
            manifest.resolve_function("FormatQty").canonical_path,
            "functions/FormatQty",
        )
        self.assertEqual(
            manifest.resolve_expression("StagingData").canonical_path,
            f"etl/StagingData_{_h6('StagingData')}",
        )
        self.assertEqual(
            manifest.resolve_expression("stagingdata").canonical_path,
            f"etl/stagingdata_{_h6('stagingdata')}",
        )
        self.assertEqual(
            manifest.resolve_report_page("CollisionReport", "Overview").canonical_path,
            f"visuals/Overview_{_h6('Overview')}",
        )
        self.assertEqual(
            manifest.resolve_report_page("CollisionReport", "overview").canonical_path,
            f"visuals/overview_{_h6('overview')}",
        )
        self.assertEqual(
            manifest.resolve_report_page("CollisionReport", "Summary").canonical_path,
            "visuals/Summary",
        )

        # Write Markdown & HTML to disk (ensuring no NTFS case-insensitive overwrite)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            md_dir = tmp_path / "md"
            html_dir = tmp_path / "html"

            md_gen = MarkdownDocGenerator(cfg, route_manifest=manifest)
            # Attach report via _resolve_report patch or generate report pages via WorkspaceDocGenerator;
            # here we test MarkdownDocGenerator with patched _resolve_report so Single-Model report pages are also covered.
            md_gen._resolve_report = lambda _inp: report  # type: ignore[method-assign]
            md_written = md_gen.write_to_directory(model, str(md_dir))
            md_set = set(md_written)

            expected_md = {
                f"measures/Sales/Margin_{_h6('Margin %')}.md",
                f"measures/Sales/Margin_{_h6('Margin #')}.md",
                "measures/DimDate/Total_Orders.md",
                f"tables/Sales_{_h6('Sales')}.md",
                f"tables/sales_{_h6('sales')}.md",
                "tables/DimDate.md",
                f"functions/CalcTax_{_h6('CalcTax')}.md",
                f"functions/calctax_{_h6('calctax')}.md",
                "functions/FormatQty.md",
                f"etl/Sales_{_h6('Sales')}.md",
                f"etl/sales_{_h6('sales')}.md",
                f"etl/StagingData_{_h6('StagingData')}.md",
                f"etl/stagingdata_{_h6('stagingdata')}.md",
                f"visuals/Overview_{_h6('Overview')}.md",
                f"visuals/overview_{_h6('overview')}.md",
                "visuals/Summary.md",
                f"visuals/assets/Overview_{_h6('Overview')}/vis1.svg",
                f"visuals/assets/overview_{_h6('overview')}/vis2.svg",
                "visuals/assets/Summary/vis3.svg",
                f"diagrams/Sales_{_h6('Sales')}_relationships.svg",
                f"diagrams/sales_{_h6('sales')}_relationships.svg",
                "diagrams/DimDate_relationships.svg",
            }
            for exp in expected_md:
                self.assertIn(exp, md_set, f"Missing expected Markdown file: {exp}")
                self.assertTrue((md_dir / exp).is_file(), f"Missing on disk: {exp}")
            _assert_zero_404_markdown(self, md_dir, md_written)

            html_gen = HtmlDocGenerator(cfg, route_manifest=manifest)
            html_gen._resolve_report = lambda _inp: report  # type: ignore[method-assign]
            html_written = html_gen.write_to_directory(model, str(html_dir))
            html_set = set(html_written)

            expected_html = {
                f"measures/Sales/Margin_{_h6('Margin %')}.html",
                f"measures/Sales/Margin_{_h6('Margin #')}.html",
                "measures/DimDate/Total_Orders.html",
                f"tables/Sales_{_h6('Sales')}.html",
                f"tables/sales_{_h6('sales')}.html",
                "tables/DimDate.html",
                f"functions/CalcTax_{_h6('CalcTax')}.html",
                f"functions/calctax_{_h6('calctax')}.html",
                "functions/FormatQty.html",
                f"etl/Sales_{_h6('Sales')}.html",
                f"etl/sales_{_h6('sales')}.html",
                f"etl/StagingData_{_h6('StagingData')}.html",
                f"etl/stagingdata_{_h6('stagingdata')}.html",
                f"visuals/Overview_{_h6('Overview')}.html",
                f"visuals/overview_{_h6('overview')}.html",
                "visuals/Summary.html",
                f"visuals/assets/Overview_{_h6('Overview')}/vis1.svg",
                f"visuals/assets/overview_{_h6('overview')}/vis2.svg",
                "visuals/assets/Summary/vis3.svg",
            }
            for exp in expected_html:
                self.assertIn(exp, html_set, f"Missing expected HTML file: {exp}")
                self.assertTrue((html_dir / exp).is_file(), f"Missing on disk: {exp}")
            _assert_zero_404_html(self, html_dir, html_written)


class TestWorkspaceFilenameCollisions(unittest.TestCase):
    def test_workspace_model_report_measure_and_page_collisions_zero_404(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            root.mkdir()

            m_upper_obj = PBIPSemanticModel(
                model_name="Sales",
                source_format="TMDL",
                tables=[
                    TableDefinition(
                        name="Revenue",
                        role=TableRole.FACT,
                        classification_reasoning=TableRoleClassification(
                            role=TableRole.FACT, confidence_score=1.0
                        ),
                    )
                ],
                measures=[
                    MeasureDefinition(
                        name="Margin %",
                        table="Revenue",
                        dax_expression="0.2",
                        calculation_depth=0,
                    ),
                    MeasureDefinition(
                        name="Margin #",
                        table="Revenue",
                        dax_expression="20",
                        calculation_depth=0,
                    ),
                ],
            )
            m_lower_obj = PBIPSemanticModel(
                model_name="sales",
                source_format="TMDL",
                tables=[
                    TableDefinition(
                        name="Orders",
                        role=TableRole.FACT,
                        classification_reasoning=TableRoleClassification(
                            role=TableRole.FACT, confidence_score=1.0
                        ),
                    )
                ],
                measures=[
                    MeasureDefinition(
                        name="Order Count",
                        table="Orders",
                        dax_expression="COUNTROWS(Orders)",
                        calculation_depth=0,
                    )
                ],
            )

            dm_upper = DiscoveredModel(
                name="Sales",
                path=root / "Sales.SemanticModel",
                rel_path="models/Sales.SemanticModel",
                raw_name="Sales.SemanticModel",
                model_format="TMDL",
                tables=["Revenue"],
                measures={"Margin %": "Revenue", "Margin #": "Revenue"},
                table_roles={"Revenue": "FACT"},
                model_obj=m_upper_obj,
            )
            dm_lower = DiscoveredModel(
                name="sales",
                path=root / "sales.SemanticModel",
                rel_path="models/sales.SemanticModel",
                raw_name="sales.SemanticModel",
                model_format="TMDL",
                tables=["Orders"],
                measures={"Order Count": "Orders"},
                table_roles={"Orders": "FACT"},
                model_obj=m_lower_obj,
            )

            rep_upper_obj = PBIPReportModel(
                report_name="ExecView",
                source_path=str(root / "ExecView.Report"),
                format="PBIR",
                pages=[
                    PageDefinition(
                        page_id="p1",
                        display_name="Overview",
                        page_number=1,
                        visuals=[_make_visual("v1", "Revenue", "Margin %")],
                    ),
                    PageDefinition(
                        page_id="p2",
                        display_name="overview",
                        page_number=2,
                        visuals=[_make_visual("v2", "Revenue", "Margin #")],
                    ),
                ],
            )
            rep_lower_obj = PBIPReportModel(
                report_name="execview",
                source_path=str(root / "execview.Report"),
                format="PBIR",
                pages=[
                    PageDefinition(
                        page_id="p1",
                        display_name="Detail",
                        page_number=1,
                        visuals=[_make_visual("v1", "Orders", "Order Count")],
                    )
                ],
            )

            dr_upper = DiscoveredReport(
                name="ExecView",
                path=root / "ExecView.Report",
                rel_path="reports/ExecView.Report",
                raw_name="ExecView.Report",
                report_format="PBIR",
                bound_model_id=dm_upper.artifact_id,
                bound_model_name="Sales",
                page_names=["Overview", "overview"],
                report_obj=rep_upper_obj,
            )
            dr_lower = DiscoveredReport(
                name="execview",
                path=root / "execview.Report",
                rel_path="reports/execview.Report",
                raw_name="execview.Report",
                report_format="PBIR",
                bound_model_id=dm_lower.artifact_id,
                bound_model_name="sales",
                page_names=["Detail"],
                report_obj=rep_lower_obj,
            )

            scan = WorkspaceScanResult(
                root_path=root,
                models={
                    dm_upper.artifact_id: dm_upper,
                    dm_lower.artifact_id: dm_lower,
                },
                reports={
                    dr_upper.artifact_id: dr_upper,
                    dr_lower.artifact_id: dr_lower,
                },
            )

            out_dir = Path(tmp) / "out"
            cfg = DocGenConfig(output_format="both")
            ws_gen = WorkspaceDocGenerator(cfg)
            results = ws_gen.write_to_directory(scan, out_dir, output_format="both")

            md_root = (out_dir / "markdown").resolve()
            html_root = (out_dir / "html").resolve()
            md_rels = [Path(p).resolve().relative_to(md_root).as_posix() for p in results["markdown"]]
            html_rels = [Path(p).resolve().relative_to(html_root).as_posix() for p in results["html"]]

            m_u_slug = f"Sales_{_h6('Sales')}"
            m_l_slug = f"sales_{_h6('sales')}"
            r_u_slug = f"ExecView_{_h6('ExecView')}"
            r_l_slug = f"execview_{_h6('execview')}"

            expected_md = {
                f"models/{m_u_slug}/README.md",
                f"models/{m_u_slug}/tables/Revenue.md",
                f"models/{m_u_slug}/measures/Revenue/Margin_{_h6('Margin %')}.md",
                f"models/{m_u_slug}/measures/Revenue/Margin_{_h6('Margin #')}.md",
                f"models/{m_l_slug}/README.md",
                f"models/{m_l_slug}/tables/Orders.md",
                f"models/{m_l_slug}/measures/Orders/Order_Count.md",
                f"reports/{r_u_slug}/README.md",
                f"reports/{r_u_slug}/visuals/Overview_{_h6('Overview')}.md",
                f"reports/{r_u_slug}/visuals/overview_{_h6('overview')}.md",
                f"reports/{r_u_slug}/visuals/assets/Overview_{_h6('Overview')}/v1.svg",
                f"reports/{r_u_slug}/visuals/assets/overview_{_h6('overview')}/v2.svg",
                f"reports/{r_l_slug}/README.md",
                f"reports/{r_l_slug}/visuals/Detail.md",
                f"reports/{r_l_slug}/visuals/assets/Detail/v1.svg",
            }
            for exp in expected_md:
                self.assertIn(exp, set(md_rels), f"Missing workspace MD: {exp}")
                self.assertTrue((md_root / exp).is_file(), f"Missing MD on disk: {exp}")
            _assert_zero_404_markdown(self, md_root, md_rels)

            expected_html = {
                f"models/{m_u_slug}/index.html",
                f"models/{m_u_slug}/tables/Revenue.html",
                f"models/{m_u_slug}/measures/Revenue/Margin_{_h6('Margin %')}.html",
                f"models/{m_u_slug}/measures/Revenue/Margin_{_h6('Margin #')}.html",
                f"models/{m_l_slug}/index.html",
                f"models/{m_l_slug}/tables/Orders.html",
                f"models/{m_l_slug}/measures/Orders/Order_Count.html",
                f"reports/{r_u_slug}/index.html",
                f"reports/{r_u_slug}/visuals/Overview_{_h6('Overview')}.html",
                f"reports/{r_u_slug}/visuals/overview_{_h6('overview')}.html",
                f"reports/{r_u_slug}/visuals/assets/Overview_{_h6('Overview')}/v1.svg",
                f"reports/{r_u_slug}/visuals/assets/overview_{_h6('overview')}/v2.svg",
                f"reports/{r_l_slug}/index.html",
                f"reports/{r_l_slug}/visuals/Detail.html",
                f"reports/{r_l_slug}/visuals/assets/Detail/v1.svg",
            }
            for exp in expected_html:
                self.assertIn(exp, set(html_rels), f"Missing workspace HTML: {exp}")
                self.assertTrue((html_root / exp).is_file(), f"Missing HTML on disk: {exp}")
            _assert_zero_404_html(self, html_root, html_rels)


class TestCollidingMeasureHostTablesAndBuilderRelDocPath(unittest.TestCase):
    def test_colliding_host_tables_in_measures_and_builder_current_doc_path(self):
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.markdown.function import FunctionDocBuilder
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        from pbip_doc.docgen.markdown.visual import PageVisualDocBuilder

        model = PBIPSemanticModel(
            model_name="HostCollision",
            source_format="TMDL",
            tables=[
                TableDefinition(
                    name="Sales",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.FACT, confidence_score=1.0
                    ),
                ),
                TableDefinition(
                    name="sales",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.FACT, confidence_score=1.0
                    ),
                ),
            ],
            measures=[
                MeasureDefinition(name="Net %", table="Sales", dax_expression="1", calculation_depth=0),
                MeasureDefinition(name="Net #", table="Sales", dax_expression="2", calculation_depth=0),
                MeasureDefinition(name="Count", table="sales", dax_expression="3", calculation_depth=0),
            ],
            functions=[
                FunctionDefinition(name="FnA", expression="() => 1", parameters_signature="()"),
                FunctionDefinition(name="fna", expression="() => 2", parameters_signature="()"),
            ],
            expressions=[
                PowerQueryLineageNode(query_name="Q1", target_table=None, is_staging=True, full_m_expression="let X=1 in X"),
                PowerQueryLineageNode(query_name="q1", target_table=None, is_staging=True, full_m_expression="let X=2 in X"),
            ],
        )
        report = PBIPReportModel(
            report_name="HostRep",
            source_path="HostRep.Report",
            format="PBIR",
            pages=[
                PageDefinition(page_id="p1", display_name="Main", page_number=1, visuals=[_make_visual("v1", "Sales", "Net %")]),
                PageDefinition(page_id="p2", display_name="main", page_number=2, visuals=[_make_visual("v2", "sales", "Count")]),
            ],
        )
        cfg = DocGenConfig()
        manifest = RouteManifest.build(model=model, report=report, config=cfg, is_workspace=False)
        model_dict = model.to_dict()

        t_builder = TableDocBuilder(model_dict["tables"][0], model_dict, cfg, route_manifest=manifest)
        self.assertEqual(t_builder.link_resolver.current_doc_path, f"tables/Sales_{_h6('Sales')}.md")

        m_builder = MeasureDocBuilder(model_dict["measures"][0], model_dict, cfg, route_manifest=manifest)
        self.assertEqual(
            m_builder.link_resolver.current_doc_path,
            f"measures/Sales_{_h6('Sales')}/Net_{_h6('Net %')}.md",
        )

        m_lower_builder = MeasureDocBuilder(model_dict["measures"][2], model_dict, cfg, route_manifest=manifest)
        self.assertEqual(
            m_lower_builder.link_resolver.current_doc_path,
            f"measures/sales_{_h6('sales')}/Count.md",
        )

        f_builder = FunctionDocBuilder(model_dict["functions"][0], model_dict, cfg, route_manifest=manifest)
        self.assertEqual(f_builder.link_resolver.current_doc_path, f"functions/FnA_{_h6('FnA')}.md")

        e_builder = ExpressionDocBuilder(model_dict["expressions"][0], model_dict, cfg, route_manifest=manifest)
        self.assertEqual(e_builder.link_resolver.current_doc_path, f"etl/Q1_{_h6('Q1')}.md")

        v_builder = PageVisualDocBuilder(report.pages[0], report, cfg, route_manifest=manifest)
        self.assertEqual(v_builder.page_slug, f"Main_{_h6('Main')}")
        self.assertIn(f"assets/Main_{_h6('Main')}/v1.svg", v_builder.build_svg_assets())
        self.assertEqual(v_builder.table_url_resolver("Sales"), f"../tables/Sales_{_h6('Sales')}.md")

        with tempfile.TemporaryDirectory() as tmp:
            md_dir = Path(tmp) / "md"
            md_gen = MarkdownDocGenerator(cfg, route_manifest=manifest)
            md_written = md_gen.write_to_directory(model, str(md_dir))
            self.assertIn(f"measures/Sales_{_h6('Sales')}/Net_{_h6('Net %')}.md", set(md_written))
            self.assertIn(f"measures/Sales_{_h6('Sales')}/Net_{_h6('Net #')}.md", set(md_written))
            self.assertIn(f"measures/sales_{_h6('sales')}/Count.md", set(md_written))
            _assert_zero_404_markdown(self, md_dir, md_written)


class TestStarClusterAndPublishedModelCollisions(unittest.TestCase):
    def test_html_index_starcluster_tabs_disambiguate_colliding_fact_tables(self):
        from pbip_doc.docgen.html.index import HtmlIndexBuilder

        model = PBIPSemanticModel(
            model_name="StarClusterCollision",
            source_format="TMDL",
            tables=[
                TableDefinition(
                    name="Sales",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.FACT, confidence_score=1.0
                    ),
                ),
                TableDefinition(
                    name="sales",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.FACT, confidence_score=1.0
                    ),
                ),
                TableDefinition(
                    name="Fact %",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.FACT, confidence_score=1.0
                    ),
                ),
                TableDefinition(
                    name="Fact #",
                    role=TableRole.FACT,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.FACT, confidence_score=1.0
                    ),
                ),
                TableDefinition(
                    name="DimCustomer",
                    role=TableRole.DIMENSION,
                    classification_reasoning=TableRoleClassification(
                        role=TableRole.DIMENSION, confidence_score=1.0
                    ),
                ),
            ],
            relationships=[
                RelationshipDefinition(
                    id="r1",
                    from_table="Sales",
                    from_column="CustId",
                    to_table="DimCustomer",
                    to_column="CustId",
                    cardinality="ManyToOne",
                    cross_filtering_behavior="OneDirection",
                ),
                RelationshipDefinition(
                    id="r2",
                    from_table="sales",
                    from_column="CustId",
                    to_table="DimCustomer",
                    to_column="CustId",
                    cardinality="ManyToOne",
                    cross_filtering_behavior="OneDirection",
                ),
                RelationshipDefinition(
                    id="r3",
                    from_table="Fact %",
                    from_column="CustId",
                    to_table="DimCustomer",
                    to_column="CustId",
                    cardinality="ManyToOne",
                    cross_filtering_behavior="OneDirection",
                ),
                RelationshipDefinition(
                    id="r4",
                    from_table="Fact #",
                    from_column="CustId",
                    to_table="DimCustomer",
                    to_column="CustId",
                    cardinality="ManyToOne",
                    cross_filtering_behavior="OneDirection",
                ),
            ],
        )

        for max_tbls in (40, 2):  # normal Galaxy+StarCluster tabs AND omit_global=True branch
            cfg = DocGenConfig(include_relationship_diagrams=True, max_global_diagram_tables=max_tbls)
            manifest = RouteManifest.build(model=model, config=cfg, is_workspace=False)
            html_body = HtmlIndexBuilder(model.to_dict(), cfg, route_manifest=manifest).build_content()

            expected_slugs = [
                f"sales-{_h6('Sales')}",
                f"sales-{_h6('sales')}",
                f"fact-{_h6('Fact %')}",
                f"fact-{_h6('Fact #')}",
            ]
            radio_ids = re.findall(r'<input[^>]+id="(sc-tab-[^"]+)"[^>]+class="starcluster-radio"', html_body)
            for slug in expected_slugs:
                tab_id = f"sc-tab-{slug}"
                self.assertEqual(radio_ids.count(tab_id), 1, f"Expected unique radio id {tab_id} (max_tbls={max_tbls})")
                self.assertIn(f'for="{tab_id}"', html_body)
                self.assertIn(f'class="starcluster-panel panel-{slug}"', html_body)
                self.assertIn(f'id="canvas-sc-{slug}"', html_body)

    def test_workspace_case_variant_published_vs_unpublished_models_isolated(self):
        from pbip_doc.docgen.link_resolver import PublicationScope
        from pbip_doc.docgen.utils import resolve_manifest_entity_target

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            root.mkdir()

            m_pub_obj = PBIPSemanticModel(
                model_name="Sales",
                source_format="TMDL",
                tables=[
                    TableDefinition(
                        name="Orders",
                        role=TableRole.FACT,
                        classification_reasoning=TableRoleClassification(
                            role=TableRole.FACT, confidence_score=1.0
                        ),
                        source_type="PowerQuery",
                        power_query_lineage=PowerQueryLineageNode(
                            query_name="Orders",
                            target_table="Orders",
                            is_staging=False,
                            full_m_expression="let X=1 in X",
                        ),
                    )
                ],
                measures=[
                    MeasureDefinition(name="Rev", table="Orders", dax_expression="1", calculation_depth=0)
                ],
                functions=[
                    FunctionDefinition(name="FnA", expression="() => 1", parameters_signature="()")
                ],
                expressions=[
                    PowerQueryLineageNode(query_name="Q1", target_table=None, is_staging=True, full_m_expression="let Q=1 in Q")
                ],
            )
            m_unpub_obj = PBIPSemanticModel(
                model_name="sales",
                source_format="TMDL",
                tables=[
                    TableDefinition(
                        name="Orders",
                        role=TableRole.FACT,
                        classification_reasoning=TableRoleClassification(
                            role=TableRole.FACT, confidence_score=1.0
                        ),
                        source_type="PowerQuery",
                        power_query_lineage=PowerQueryLineageNode(
                            query_name="Orders",
                            target_table="Orders",
                            is_staging=False,
                            full_m_expression="let X=2 in X",
                        ),
                    ),
                    TableDefinition(
                        name="SecretOnly",
                        role=TableRole.DIMENSION,
                        classification_reasoning=TableRoleClassification(
                            role=TableRole.DIMENSION, confidence_score=1.0
                        ),
                    ),
                ],
                measures=[
                    MeasureDefinition(name="Rev", table="Orders", dax_expression="2", calculation_depth=0)
                ],
                functions=[
                    FunctionDefinition(name="FnA", expression="() => 2", parameters_signature="()")
                ],
                expressions=[
                    PowerQueryLineageNode(query_name="Q1", target_table=None, is_staging=True, full_m_expression="let Q=2 in Q")
                ],
            )

            dm_pub = DiscoveredModel(
                name="Sales",
                path=root / "domain_a" / "Sales.SemanticModel",
                rel_path="domain_a/Sales.SemanticModel",
                raw_name="Sales.SemanticModel",
                model_format="TMDL",
                tables=["Orders"],
                measures={"Rev": "Orders"},
                functions=["FnA"],
                expressions=["Q1"],
                table_roles={"Orders": "FACT"},
                model_obj=m_pub_obj,
            )
            dm_unpub = DiscoveredModel(
                name="sales",
                path=root / "domain_b" / "sales.SemanticModel",
                rel_path="domain_b/sales.SemanticModel",
                raw_name="sales.SemanticModel",
                model_format="TMDL",
                tables=["Orders", "SecretOnly"],
                measures={"Rev": "Orders"},
                functions=["FnA"],
                expressions=["Q1"],
                table_roles={"Orders": "FACT", "SecretOnly": "DIMENSION"},
                model_obj=m_unpub_obj,
            )

            scan = WorkspaceScanResult(
                root_path=root,
                models={
                    dm_pub.artifact_id: dm_pub,
                    dm_unpub.artifact_id: dm_unpub,
                },
            )

            cfg = DocGenConfig(
                overrides={
                    "domain_b/*": {"include_models": False, "include_etl": False}
                }
            )
            scope = PublicationScope(published_models={"Sales"})
            manifest = RouteManifest.build(scan_result=scan, scope=scope, config=cfg, is_workspace=True)

            # Published "Sales" must NOT be shadowed by unpublished "sales"
            self.assertTrue(manifest.is_model_published("Sales"))
            self.assertFalse(manifest.is_model_published("sales"))
            self.assertTrue(manifest.is_etl_published("Sales"))
            self.assertFalse(manifest.is_etl_published("sales"))

            self.assertIsNotNone(manifest.resolve_model("Sales"))
            self.assertIsNone(manifest.resolve_model("sales"))
            self.assertIsNotNone(manifest.resolve_etl_index("Sales"))
            self.assertIsNone(manifest.resolve_etl_index("sales"))

            self.assertFalse(manifest.is_table_blocked("Sales", "Orders"))
            self.assertTrue(manifest.is_table_blocked("sales", "Orders"))
            self.assertFalse(manifest.is_measure_blocked("Sales", "Rev", table_name="Orders"))
            self.assertTrue(manifest.is_measure_blocked("sales", "Rev", table_name="Orders"))

            self.assertIsNotNone(manifest.resolve_model_table("Sales", "Orders"))
            self.assertIsNone(manifest.resolve_model_table("sales", "Orders"))
            self.assertIsNotNone(manifest.resolve_model_measure("Sales", "Rev", table_name="Orders"))
            self.assertIsNone(manifest.resolve_model_measure("sales", "Rev", table_name="Orders"))
            self.assertIsNotNone(manifest.get_model_function_target("Sales", "FnA"))
            self.assertIsNone(manifest.get_model_function_target("sales", "FnA"))
            self.assertIsNotNone(manifest.get_model_expression_target("Sales", "Q1"))
            self.assertIsNone(manifest.get_model_expression_target("sales", "Q1"))

            # Cross-case fallback prevention in resolve_* and resolve_manifest_entity_target
            self.assertIsNotNone(manifest.resolve_table("Orders", preferred_model="Sales"))
            self.assertIsNone(manifest.resolve_table("Orders", preferred_model="sales"))
            self.assertIsNone(manifest.resolve_measure("Rev", table_name="Orders", preferred_model="sales"))
            self.assertIsNone(manifest.resolve_function("FnA", preferred_model="sales"))
            self.assertIsNone(manifest.resolve_expression("Q1", preferred_model="sales"))

            self.assertIsNotNone(
                resolve_manifest_entity_target(manifest, "table", "Orders", preferred_model="Sales")
            )
            self.assertIsNone(
                resolve_manifest_entity_target(manifest, "table", "Orders", preferred_model="sales")
            )

            # End-to-end workspace generation writes only "Sales" with Zero-404
            out_dir = Path(tmp) / "out"
            ws_gen = WorkspaceDocGenerator(cfg)
            ws_gen.publication_scope = scope
            results = ws_gen.write_to_directory(scan, out_dir, output_format="both")

            md_root = (out_dir / "markdown").resolve()
            html_root = (out_dir / "html").resolve()
            md_rels = [Path(p).resolve().relative_to(md_root).as_posix() for p in results["markdown"]]
            html_rels = [Path(p).resolve().relative_to(html_root).as_posix() for p in results["html"]]
            self.assertIn("models/Sales/tables/Orders.md", set(md_rels))
            self.assertIn("models/Sales/tables/Orders.html", set(html_rels))
            self.assertFalse(any("SecretOnly" in r for r in md_rels + html_rels))
            _assert_zero_404_markdown(self, md_root, md_rels)
            _assert_zero_404_html(self, html_root, html_rels)


if __name__ == "__main__":
    unittest.main()
