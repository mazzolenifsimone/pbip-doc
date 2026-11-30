"""
Unit tests for ARC-029: Fabric DirectLake partitions, 3-level resilient classification
(DirectLake vs InheritedEntity), Hybrid tables, and multi-partition storage modes.
"""

import os
import tempfile
import unittest
from pathlib import Path

from pbip_doc.parser import PBIPParser
from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.markdown.table import TableDocBuilder
from pbip_doc.docgen.html.table import HtmlTableBuilder
from pbip_doc.docgen.utils import is_dataflow_table


class TestDirectLakeAndHybridPartitions(unittest.TestCase):
    """Tests DirectLake, Composite InheritedEntity, Hybrid, DirectQuery, and Dual partitions."""

    def _build_tmdl_dir(self, tmpdir: str, expressions_tmdl: str, tables_map: dict) -> str:
        def_dir = Path(tmpdir) / "definition"
        tables_dir = def_dir / "tables"
        tables_dir.mkdir(parents=True, exist_ok=True)
        if expressions_tmdl is not None:
            (def_dir / "expressions.tmdl").write_text(expressions_tmdl, encoding="utf-8")
        for t_name, t_content in tables_map.items():
            (tables_dir / f"{t_name}.tmdl").write_text(t_content, encoding="utf-8")
        return str(def_dir)

    # ------------------------------------------------------------------
    # 1. DirectLake TMDL & TMSL (Level 1 explicit mode: directLake)
    # ------------------------------------------------------------------
    def test_directlake_tmdl_explicit_mode(self):
        expressions_tmdl = """expression DatabaseQuery =
\tlet
\t\tdatabase = Sql.Database("xyz.datawarehouse.fabric.microsoft.com", "SalesLakehouse")
\tin
\t\tdatabase
"""
        fact_tmdl = """table FactSales
\tcolumn SalesKey
\t\tdataType: int64
\t\tsourceColumn: SalesKey
\tcolumn Amount
\t\tdataType: decimal
\t\tsourceColumn: Amount

\tpartition FactSales = entity
\t\tmode: directLake
\t\tsource
\t\t\tentityName: FactSales
\t\t\tschemaName: dbo
\t\t\texpressionSource: 'DatabaseQuery'
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = self._build_tmdl_dir(tmpdir, expressions_tmdl, {"FactSales": fact_tmdl})
            parser = PBIPParser()
            model = parser.parse_tmdl_dir(def_dir, model_name="FabricSalesModel")

        self.assertEqual(len(model.tables), 1)
        tbl = model.tables[0]
        self.assertEqual(tbl.source_type, "DirectLake")
        self.assertEqual(tbl.storage_mode, "DirectLake")
        self.assertFalse(tbl.is_inherited)
        self.assertFalse(tbl.out_of_scope)
        self.assertIsNone(tbl.inherited_model_name)
        self.assertEqual(len(tbl.partitions), 1)
        self.assertEqual(tbl.partitions[0].mode, "directLake")
        self.assertEqual(tbl.partitions[0].source_type, "entity")
        self.assertEqual(tbl.partitions[0].schema_name, "dbo")
        self.assertEqual(tbl.partitions[0].entity_name, "FactSales")
        self.assertEqual(tbl.partitions[0].expression_source, "DatabaseQuery")
        self.assertEqual(tbl.upstream_queries_chain, ["DatabaseQuery"])

        # DatabaseQuery must NOT be orphaned
        db_expr = next((e for e in model.expressions if e.query_name == "DatabaseQuery"), None)
        self.assertIsNotNone(db_expr)
        self.assertIn("FactSales", db_expr.downstream_tables)

        # Must be published even when include_inherited_entities=False
        cfg = DocGenConfig(include_inherited_entities=False)
        model_dict = model.to_dict()
        tbl_dict = model_dict["tables"][0]
        self.assertTrue(cfg.is_table_published(tbl_dict))

        # Markdown & HTML rendering checks
        md = TableDocBuilder(tbl_dict, model_dict, cfg).build_markdown()
        self.assertIn("DirectLake", md)
        self.assertIn("dbo.FactSales", md)
        self.assertIn("DatabaseQuery", md)
        self.assertIn("### Partitions (1)", md)
        self.assertNotIn("Inherited Entity", md)

        html = HtmlTableBuilder(tbl_dict, model_dict, cfg).build_content()
        self.assertIn("DirectLake", html)
        self.assertIn("dbo.FactSales", html)
        self.assertIn("DatabaseQuery", html)
        self.assertIn("Partitions (1)", html)
        self.assertNotIn("Inherited Entity", html)
        self.assertNotIn("<script", html.lower())

    def test_directlake_tmsl_explicit_mode(self):
        bim = {
            "compatibilityLevel": 1604,
            "model": {
                "expressions": [
                    {
                        "name": "DatabaseQuery",
                        "kind": "m",
                        "expression": [
                            "let",
                            '    Source = AzureStorage.DataLake("https://onelake.dfs.fabric.microsoft.com/ws/lh")',
                            "in",
                            "    Source",
                        ],
                    }
                ],
                "tables": [
                    {
                        "name": "FactOrders",
                        "columns": [{"name": "OrderId", "dataType": "int64"}],
                        "partitions": [
                            {
                                "name": "FactOrders",
                                "mode": "directLake",
                                "source": {
                                    "type": "entity",
                                    "entityName": "fact_orders",
                                    "schemaName": "gold",
                                    "expressionSource": "DatabaseQuery",
                                },
                            }
                        ],
                    }
                ],
            },
        }
        model = PBIPParser().parse_bim_dict(bim, model_name="FabricBim")
        tbl = model.tables[0]
        self.assertEqual(tbl.source_type, "DirectLake")
        self.assertEqual(tbl.storage_mode, "DirectLake")
        self.assertFalse(tbl.is_inherited)
        self.assertFalse(tbl.out_of_scope)
        self.assertEqual(tbl.partitions[0].schema_name, "gold")
        self.assertEqual(tbl.partitions[0].entity_name, "fact_orders")
        self.assertTrue(len(tbl.root_data_sources) >= 1)
        self.assertEqual(tbl.root_data_sources[0].schema, "gold")
        self.assertEqual(tbl.root_data_sources[0].item, "fact_orders")

    # ------------------------------------------------------------------
    # 2. Level 2 Resilience: omitted/directQuery mode with OneLake expressionSource
    # ------------------------------------------------------------------
    def test_directlake_level2_resilience_omitted_and_dq_mode_with_onelake(self):
        expressions_tmdl = """expression OneLakeConn =
\tlet
\t\tSource = AzureStorage.DataLake("https://onelake.dfs.fabric.microsoft.com/myws/mylh")
\tin
\t\tSource
"""
        tbl_omitted_mode = """table FactTelemetry
\tcolumn EventId
\t\tdataType: int64

\tpartition FactTelemetry = entity
\t\tsource
\t\t\tentityName: fact_telemetry
\t\t\texpressionSource: 'OneLakeConn'
"""
        tbl_dq_mode = """table DimDevice
\tcolumn DeviceId
\t\tdataType: int64

\tpartition DimDevice = entity
\t\tmode: directQuery
\t\tsource
\t\t\tentityName: dim_device
\t\t\texpressionSource: 'OneLakeConn'
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = self._build_tmdl_dir(
                tmpdir,
                expressions_tmdl,
                {"FactTelemetry": tbl_omitted_mode, "DimDevice": tbl_dq_mode},
            )
            model = PBIPParser().parse_tmdl_dir(def_dir, model_name="OneLakeModel")

        by_name = {t.name: t for t in model.tables}
        for name in ("FactTelemetry", "DimDevice"):
            tbl = by_name[name]
            self.assertEqual(tbl.source_type, "DirectLake", msg=f"{name} should be DirectLake")
            self.assertEqual(tbl.storage_mode, "DirectLake", msg=f"{name} storage_mode should be DirectLake")
            self.assertFalse(tbl.is_inherited)
            self.assertFalse(tbl.out_of_scope)

    # ------------------------------------------------------------------
    # 3. Composite Model (entity + directQuery + AS / Power BI) -> InheritedEntity
    # ------------------------------------------------------------------
    def test_composite_model_entity_remains_inherited(self):
        expressions_tmdl = """expression 'DirectQuery to AS - CoreSales' =
\tlet
\t\tSource = AnalysisServices.Database("powerbi://api.powerbi.com/v1.0/myorg/Workspace", "CoreSales")
\tin
\t\tSource
"""
        dim_tmdl = """table DimCustomer
\tcolumn CustomerKey
\t\tdataType: int64

\tpartition DimCustomer = entity
\t\tmode: directQuery
\t\tsource
\t\t\tentityName: DimCustomer
\t\t\texpressionSource: 'DirectQuery to AS - CoreSales'
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = self._build_tmdl_dir(tmpdir, expressions_tmdl, {"DimCustomer": dim_tmdl})
            model = PBIPParser().parse_tmdl_dir(def_dir, model_name="CompositeSales")

        tbl = model.tables[0]
        self.assertEqual(tbl.source_type, "InheritedEntity")
        self.assertEqual(tbl.storage_mode, "DirectQuery")
        self.assertTrue(tbl.is_inherited)
        self.assertTrue(tbl.out_of_scope)
        self.assertEqual(tbl.inherited_model_name, "CoreSales")

    # ------------------------------------------------------------------
    # 4. Hybrid Table (multi-partition import + directQuery) in TMDL & TMSL
    # ------------------------------------------------------------------
    def test_hybrid_table_tmdl_and_rendering(self):
        hybrid_tmdl = """table FactTransactions
\tcolumn TxId
\t\tdataType: int64
\tcolumn Amount
\t\tdataType: decimal

\tpartition FactTransactions-Historical = m
\t\tmode: import
\t\tsource =
\t\t\tlet
\t\t\t\tSource = Sql.Database("sqlsrv", "SalesDB"),
\t\t\t\tData = Source{[Schema="dbo", Item="FactTransactions"]}[Data]
\t\t\tin
\t\t\t\tData

\tpartition FactTransactions-RealTime = m
\t\tmode: directQuery
\t\tsource =
\t\t\tlet
\t\t\t\tSource = Sql.Database("sqlsrv", "SalesDB"),
\t\t\t\tData = Source{[Schema="dbo", Item="FactTransactions_Live"]}[Data]
\t\t\tin
\t\t\t\tData
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = self._build_tmdl_dir(tmpdir, "", {"FactTransactions": hybrid_tmdl})
            model = PBIPParser().parse_tmdl_dir(def_dir, model_name="HybridModel")

        tbl = model.tables[0]
        self.assertEqual(tbl.source_type, "PowerQuery")
        self.assertEqual(tbl.storage_mode, "Hybrid (Import + DirectQuery)")
        self.assertFalse(tbl.is_inherited)
        self.assertEqual(len(tbl.partitions), 2)
        self.assertEqual([p.name for p in tbl.partitions], ["FactTransactions-Historical", "FactTransactions-RealTime"])
        self.assertEqual([p.mode for p in tbl.partitions], ["import", "directQuery"])
        self.assertIsNotNone(tbl.partitions[0].m_expression)
        self.assertIsNotNone(tbl.partitions[1].m_expression)

        cfg = DocGenConfig()
        model_dict = model.to_dict()
        tbl_dict = model_dict["tables"][0]

        md = TableDocBuilder(tbl_dict, model_dict, cfg).build_markdown()
        self.assertIn("Hybrid (Import + DirectQuery)", md)
        self.assertIn("### Partitions (2)", md)
        self.assertIn("FactTransactions-Historical", md)
        self.assertIn("FactTransactions-RealTime", md)

        html = HtmlTableBuilder(tbl_dict, model_dict, cfg).build_content()
        self.assertIn("Hybrid (Import + DirectQuery)", html)
        self.assertIn("Partitions (2)", html)
        self.assertIn("FactTransactions-Historical", html)
        self.assertIn("FactTransactions-RealTime", html)
        self.assertNotIn("<script", html.lower())

    def test_hybrid_table_tmsl(self):
        bim = {
            "compatibilityLevel": 1600,
            "model": {
                "tables": [
                    {
                        "name": "FactEvents",
                        "columns": [{"name": "EventKey", "dataType": "int64"}],
                        "partitions": [
                            {
                                "name": "FactEvents_2024",
                                "mode": "import",
                                "source": {
                                    "type": "m",
                                    "expression": [
                                        "let",
                                        '    Source = Sql.Database("srv", "db")',
                                        "in",
                                        "    Source",
                                    ],
                                },
                            },
                            {
                                "name": "FactEvents_Live",
                                "mode": "directQuery",
                                "source": {
                                    "type": "m",
                                    "expression": [
                                        "let",
                                        '    Source = Sql.Database("srv", "db")',
                                        "in",
                                        "    Source",
                                    ],
                                },
                            },
                        ],
                    }
                ]
            },
        }
        model = PBIPParser().parse_bim_dict(bim, model_name="HybridBim")
        tbl = model.tables[0]
        self.assertEqual(tbl.storage_mode, "Hybrid (Import + DirectQuery)")
        self.assertEqual(len(tbl.partitions), 2)
        self.assertEqual(tbl.partitions[0].mode, "import")
        self.assertEqual(tbl.partitions[1].mode, "directQuery")
        self.assertFalse(tbl.is_inherited)

    # ------------------------------------------------------------------
    # 5. M partitions with mode: directQuery and mode: dual
    # ------------------------------------------------------------------
    def test_m_partitions_directquery_and_dual(self):
        dq_tmdl = """table FactLiveOrders
\tcolumn OrderId
\t\tdataType: int64

\tpartition FactLiveOrders = m
\t\tmode: directQuery
\t\tsource =
\t\t\tlet
\t\t\t\tSource = Sql.Database("srv", "db")
\t\t\tin
\t\t\t\tSource
"""
        dual_tmdl = """table DimDate
\tcolumn DateKey
\t\tdataType: int64

\tpartition DimDate = m
\t\tmode: dual
\t\tsource =
\t\t\tlet
\t\t\t\tSource = Sql.Database("srv", "db")
\t\t\tin
\t\t\t\tSource
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = self._build_tmdl_dir(tmpdir, "", {"FactLiveOrders": dq_tmdl, "DimDate": dual_tmdl})
            model = PBIPParser().parse_tmdl_dir(def_dir, model_name="DualModel")

        by_name = {t.name: t for t in model.tables}
        self.assertEqual(by_name["FactLiveOrders"].storage_mode, "DirectQuery")
        self.assertFalse(by_name["FactLiveOrders"].is_inherited)
        self.assertEqual(by_name["DimDate"].storage_mode, "Dual")
        self.assertFalse(by_name["DimDate"].is_inherited)

    # ------------------------------------------------------------------
    # 6. Mixed m + entity partitions + is_dataflow_table exclusion for DirectLake
    # ------------------------------------------------------------------
    def test_mixed_m_and_entity_partitions_preserve_powerquery_and_link_expression(self):
        expressions_tmdl = """expression DatabaseQuery =
\tlet
\t\tSource = AzureStorage.DataLake("https://onelake.dfs.fabric.microsoft.com/ws/lh")
\tin
\t\tSource
"""
        mixed_tmdl = """table FactMixed
\tcolumn Id
\t\tdataType: int64

\tpartition 'FactMixed|2024' = m
\t\tmode: import
\t\tsource =
\t\t\tlet
\t\t\t\tSource = Sql.Database("srv", "db")
\t\t\tin
\t\t\t\tSource

\tpartition FactMixed_Lake = entity
\t\tmode: directLake
\t\tsource
\t\t\tentityName: fact_mixed
\t\t\tschemaName: dbo
\t\t\texpressionSource: 'DatabaseQuery'
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = self._build_tmdl_dir(tmpdir, expressions_tmdl, {"FactMixed": mixed_tmdl})
            model = PBIPParser().parse_tmdl_dir(def_dir, model_name="MixedModel")

        tbl = model.tables[0]
        self.assertEqual(tbl.source_type, "PowerQuery")
        self.assertFalse(tbl.is_inherited)
        self.assertFalse(tbl.out_of_scope)
        self.assertEqual(tbl.storage_mode, "Hybrid (Import + DirectLake)")
        self.assertEqual(len(tbl.partitions), 2)
        self.assertIn("DatabaseQuery", tbl.upstream_queries_chain)

        db_expr = next((e for e in model.expressions if e.query_name == "DatabaseQuery"), None)
        self.assertIsNotNone(db_expr)
        self.assertIn("FactMixed", db_expr.downstream_tables)

        # Markdown pipe escaping in Partitions table
        md = TableDocBuilder(model.to_dict()["tables"][0], model.to_dict(), DocGenConfig()).build_markdown()
        self.assertIn("FactMixed\\|2024", md)

        # is_dataflow_table must exclude DirectLake tables
        self.assertFalse(is_dataflow_table({"source_type": "DirectLake", "is_inherited": False}))


if __name__ == "__main__":
    unittest.main()
