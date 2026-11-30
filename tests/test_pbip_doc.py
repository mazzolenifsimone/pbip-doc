"""
Unit tests for pbip_doc package.
Vanilla Python unittest suite.
"""

import contextlib
import io
import unittest
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Dict, Any

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pbip_doc.parser import PBIPParser
from pbip_doc.m_lineage import MLineageResolver
from pbip_doc.star_schema import StarSchemaResolver
from pbip_doc.measure_analyzer import MeasureDependencyResolver
from pbip_doc.model_schema import PBIPSemanticModel, TableDefinition, ColumnDefinition, RelationshipDefinition, MeasureDefinition, FunctionDefinition, TableRole, TableRoleClassification
from pbip_doc.report_schema import PBIPReportModel, PageDefinition, VisualDefinition, CalculationContext, EvaluatedMetric
from pbip_doc.docgen import MarkdownDocGenerator, DocGenConfig
from pbip_doc.docgen.markdown.function import FunctionDocBuilder


class TestMarkdownDocGenerator(unittest.TestCase):
    def test_generate_table_and_measure_docs(self):
        sample_model = {
            "model_name": "TestModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "FactOrders",
                    "role": "FACT",
                    "classification_reasoning": {"criteria_matched": ["Many-side endpoint"], "confidence_score": 0.95},
                    "columns": [
                        {"name": "OrderID", "data_type": "int64", "is_key": True},
                        {"name": "Amount", "data_type": "decimal"},
                    ],
                    "connected_dimensions": ["DimCustomer"],
                    "reachable_lookup_tables": [],
                    "root_data_sources": [{"source_type": "SQL_SERVER", "connection_string": "sql.server.net"}],
                    "upstream_queries_chain": [],
                }
            ],
            "measures": [
                {
                    "name": "Total Sales",
                    "table": "FactOrders",
                    "dax_expression": "SUM(FactOrders[Amount])",
                    "format_string": "$#,0.00",
                    "calculation_depth": 0,
                    "direct_measure_dependencies": [],
                    "all_upstream_measures": [],
                    "downstream_measures": ["Margin"],
                    "referenced_columns": [{"table": "FactOrders", "column": "Amount"}],
                }
            ],
            "relationships": [],
            "data_sources_summary": [{"source_type": "SQL_SERVER", "connection_string": "sql.server.net"}],
        }

        generator = MarkdownDocGenerator()
        docs = generator.generate_all_documents(sample_model)

        self.assertIn("README.md", docs)
        self.assertIn("tables/FactOrders.md", docs)
        self.assertIn("measures/FactOrders/Total_Sales.md", docs)

        self.assertIn("pbip_project: TestModel", docs["README.md"])

        fact_doc = docs["tables/FactOrders.md"]
        self.assertTrue(fact_doc.startswith("---"))
        self.assertIn("pbip_project: TestModel", fact_doc)
        self.assertIn("doc_type: data_model_table", fact_doc)
        self.assertIn("role: FACT", fact_doc)
        self.assertIn("# Table: `FactOrders`", fact_doc)
        self.assertIn("Columns Data Dictionary", fact_doc)
        # Verify the measures chapter in fact_doc contains the cross-link without error
        self.assertIn("[Total Sales](../measures/FactOrders/Total_Sales.md)", fact_doc)

        measure_doc = docs["measures/FactOrders/Total_Sales.md"]
        self.assertTrue(measure_doc.startswith("---"))
        self.assertIn("pbip_project: TestModel", measure_doc)
        self.assertIn("doc_type: dax_measure", measure_doc)
        self.assertIn("calculation_depth: 0", measure_doc)
        self.assertIn("```dax", measure_doc)
        self.assertIn("[Total Sales] =", measure_doc)
        self.assertIn("SUM ( FactOrders[Amount] )", measure_doc)
        self.assertNotIn("## Semantic Context for AI & RAG", measure_doc)

        # Opt-in RAG hints validation via layout_config
        cfg_rag = DocGenConfig(
            layout_config={
                "measure": {
                    "tabs": [
                        {
                            "id": "tab-rag",
                            "label": "AI & RAG",
                            "blocks": [{"id": "rag_block", "functions": ["rag"]}],
                        }
                    ]
                }
            }
        )
        generator_rag = MarkdownDocGenerator(cfg_rag)
        docs_rag = generator_rag.generate_all_documents(sample_model)
        self.assertIn("## Semantic Context for AI & RAG", docs_rag["measures/FactOrders/Total_Sales.md"])


class TestMLineage(unittest.TestCase):
    def test_multi_hop_m_lineage(self):
        raw_queries = {
            "Raw_Source": {
                "m_code": 'let Source = Sql.Database("prod-sql.server.net", "FinanceDB") in Source',
                "target_table": None,
                "is_staging": True,
            },
            "Staging_Invoices": {
                "m_code": 'let Source = #"Raw_Source", Cleaned = Table.SelectRows(Source, each [Amount] > 0) in Cleaned',
                "target_table": None,
                "is_staging": True,
            },
            "FactInvoices": {
                "m_code": 'let Source = #"Staging_Invoices" in Source',
                "target_table": "FactInvoices",
                "is_staging": False,
            },
        }

        resolver = MLineageResolver(raw_queries)
        fact_node = resolver.get_lineage_for_table("FactInvoices")

        self.assertIsNotNone(fact_node)
        self.assertIn("Staging_Invoices", fact_node.direct_dependencies)
        self.assertIn("Raw_Source", fact_node.all_upstream_queries)
        self.assertIn("Staging_Invoices", fact_node.all_upstream_queries)
        self.assertEqual(len(fact_node.root_sources), 1)
        self.assertEqual(fact_node.root_sources[0].source_type, "SQL_SERVER")
        self.assertEqual(fact_node.root_sources[0].database, "FinanceDB")

    def test_postgresql_not_duplicated_as_sql_server(self):
        raw_queries = {
            "Staging_Postgres": {
                "m_code": 'let Source = PostgreSQL.Database("pg-server:5432", "production_db") in Source',
                "target_table": None,
                "is_staging": True,
            },
            "FactOrders": {
                "m_code": 'let Source = #"Staging_Postgres" in Source',
                "target_table": "FactOrders",
                "is_staging": False,
            },
        }

        resolver = MLineageResolver(raw_queries)
        fact_node = resolver.get_lineage_for_table("FactOrders")

        self.assertIsNotNone(fact_node)
        # Verify it has exactly 1 root source, which is POSTGRESQL and NOT SQL_SERVER
        self.assertEqual(len(fact_node.root_sources), 1)
        self.assertEqual(fact_node.root_sources[0].source_type, "POSTGRESQL")
        self.assertEqual(fact_node.root_sources[0].server, "pg-server:5432")
        self.assertEqual(fact_node.root_sources[0].database, "production_db")

        # Verify model-wide root sources also only has 1 POSTGRESQL entry
        all_sources = resolver.get_all_root_sources()
        self.assertEqual(len(all_sources), 1)
        self.assertEqual(all_sources[0].source_type, "POSTGRESQL")
        self.assertEqual(all_sources[0].connection_string, "pg-server:5432 / production_db")

    def test_mysql_not_duplicated_as_sql_server(self):
        raw_queries = {
            "DimUsers": {
                "m_code": 'let Source = MySQL.Database("mysql.server.net", "users_db") in Source',
                "target_table": "DimUsers",
                "is_staging": False,
            },
        }
        resolver = MLineageResolver(raw_queries)
        dim_node = resolver.get_lineage_for_table("DimUsers")
        self.assertIsNotNone(dim_node)
        self.assertEqual(len(dim_node.root_sources), 1)
        self.assertEqual(dim_node.root_sources[0].source_type, "MYSQL")
        self.assertEqual(dim_node.root_sources[0].server, "mysql.server.net")
        self.assertEqual(dim_node.root_sources[0].database, "users_db")

    def test_excel_not_duplicated_as_local_file(self):
        m_code = 'let Source = Excel.Workbook(File.Contents("C:\\Data\\Contoso.xlsx"), null, true) in Source'
        raw_queries = {
            "Cases": {
                "m_code": m_code,
                "target_table": "Cases",
                "is_staging": False,
            }
        }
        resolver = MLineageResolver(raw_queries)
        node = resolver.get_lineage_for_table("Cases")
        self.assertIsNotNone(node)
        self.assertEqual(len(node.root_sources), 1)
        self.assertEqual(node.root_sources[0].source_type, "EXCEL_FILE")
        self.assertEqual(node.root_sources[0].endpoint_or_path, "C:\\Data\\Contoso.xlsx")

        all_sources = resolver.get_all_root_sources()
        self.assertEqual(len(all_sources), 1)
        self.assertEqual(all_sources[0].source_type, "EXCEL_FILE")

    def test_multi_source_distinct_files_both_preserved(self):
        m_code = (
            'let\n'
            '    Source1 = Excel.Workbook(File.Contents("C:\\Data\\Sales.xlsx"), null, true),\n'
            '    Source2 = File.Contents("C:\\Data\\GenericData.bin")\n'
            'in\n'
            '    Source1'
        )
        raw_queries = {
            "CombinedTable": {
                "m_code": m_code,
                "target_table": "CombinedTable",
                "is_staging": False,
            }
        }
        resolver = MLineageResolver(raw_queries)
        node = resolver.get_lineage_for_table("CombinedTable")
        self.assertIsNotNone(node)
        self.assertEqual(len(node.root_sources), 2)
        source_types = {s.source_type for s in node.root_sources}
        self.assertEqual(source_types, {"EXCEL_FILE", "LOCAL_FILE"})


class TestStarSchemaAndOutriggers(unittest.TestCase):
    def test_fact_dim_lookup_snowflake_resolution(self):
        # Setup: FactSales -> DimCustomer -> DimGeography
        tables = [
            TableDefinition(
                name="FactSales",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="SalesKey", data_type="int64"),
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="DimCustomer",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="GeographyKey", data_type="int64"),
                    ColumnDefinition(name="Name", data_type="string"),
                ],
            ),
            TableDefinition(
                name="DimGeography",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="GeographyKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="City", data_type="string"),
                    ColumnDefinition(name="Country", data_type="string"),
                ],
            ),
        ]

        relationships = [
            RelationshipDefinition(
                id="rel1",
                from_table="FactSales",
                from_column="CustomerKey",
                to_table="DimCustomer",
                to_column="CustomerKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
            RelationshipDefinition(
                id="rel2",
                from_table="DimCustomer",
                from_column="GeographyKey",
                to_table="DimGeography",
                to_column="GeographyKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
        ]

        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        fact_table = next(t for t in tables if t.name == "FactSales")
        dim_table = next(t for t in tables if t.name == "DimCustomer")
        geo_table = next(t for t in tables if t.name == "DimGeography")

        self.assertEqual(fact_table.role, TableRole.FACT)
        self.assertEqual(dim_table.role, TableRole.DIMENSION)
        self.assertEqual(geo_table.role, TableRole.LOOKUP_OUTRIGGER)

        self.assertIn("DimCustomer", fact_table.connected_dimensions)
        self.assertIn("DimGeography", fact_table.reachable_lookup_tables)
        self.assertEqual(len(fact_table.snowflake_paths), 1)
        self.assertEqual(fact_table.snowflake_paths[0].path, ["FactSales", "DimCustomer", "DimGeography"])

    def test_snowflake_with_multiple_lookups_and_no_dim_prefix(self):
        # Customers has 2 lookups (Geography and Status) and high numeric key density
        # In previous heuristic, Customers would be misclassified as FACT.
        tables = [
            TableDefinition(
                name="Transactions",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="TxKey", data_type="int64"),
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="Customers",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="GeographyKey", data_type="int64"),
                    ColumnDefinition(name="StatusKey", data_type="int64"),
                    ColumnDefinition(name="Age", data_type="int64"),
                    ColumnDefinition(name="YearlyIncome", data_type="decimal"),
                    ColumnDefinition(name="FullName", data_type="string"),
                ],
            ),
            TableDefinition(
                name="Geography",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="GeographyKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="City", data_type="string"),
                    ColumnDefinition(name="Country", data_type="string"),
                ],
            ),
            TableDefinition(
                name="CustomerStatus",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="StatusKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="StatusDescription", data_type="string"),
                ],
            ),
        ]

        relationships = [
            RelationshipDefinition(
                id="rel1",
                from_table="Transactions",
                from_column="CustomerKey",
                to_table="Customers",
                to_column="CustomerKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
            RelationshipDefinition(
                id="rel2",
                from_table="Customers",
                from_column="GeographyKey",
                to_table="Geography",
                to_column="GeographyKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
            RelationshipDefinition(
                id="rel3",
                from_table="Customers",
                from_column="StatusKey",
                to_table="CustomerStatus",
                to_column="StatusKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
        ]

        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        tx_table = next(t for t in tables if t.name == "Transactions")
        cust_table = next(t for t in tables if t.name == "Customers")
        geo_table = next(t for t in tables if t.name == "Geography")
        status_table = next(t for t in tables if t.name == "CustomerStatus")

        self.assertEqual(tx_table.role, TableRole.FACT)
        self.assertEqual(cust_table.role, TableRole.DIMENSION)
        self.assertEqual(geo_table.role, TableRole.LOOKUP_OUTRIGGER)
        self.assertEqual(status_table.role, TableRole.LOOKUP_OUTRIGGER)

        self.assertIn("Customers", tx_table.connected_dimensions)
        self.assertIn("Geography", tx_table.reachable_lookup_tables)
        self.assertIn("CustomerStatus", tx_table.reachable_lookup_tables)

    def test_scd_mapping_bridge_table(self):
        # SCD / Key-Mapping Bridge: FactPrimary[sk] --N:1 (Single)-> DimA[sk] --N:1 (Both)-> BridgeAB[id] <-N:1 (Single)-- FactB[id]
        tables = [
            TableDefinition(
                name="FactPrimary",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="sk", data_type="int64"),
                    ColumnDefinition(name="Revenue", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="DimA",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="sk", data_type="int64", is_key=True),
                    ColumnDefinition(name="id", data_type="int64"),
                    ColumnDefinition(name="Name", data_type="string"),
                    ColumnDefinition(name="VersionLabel", data_type="string"),
                ],
            ),
            TableDefinition(
                name="BridgeAB",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="id", data_type="int64", is_key=True),
                    ColumnDefinition(name="BridgeAttr", data_type="string"),
                ],
            ),
            TableDefinition(
                name="FactB",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="id", data_type="int64"),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                ],
            ),
        ]

        # FactPrimary[sk] is Many, DimA[sk] is One (Single)
        # DimA[id] is Many, BridgeAB[id] is One (Both)
        # FactB[id] is Many, BridgeAB[id] is One (Single)
        relationships = [
            RelationshipDefinition(
                id="rel_factprimary_dima",
                from_table="FactPrimary",
                from_column="sk",
                to_table="DimA",
                to_column="sk",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
            RelationshipDefinition(
                id="rel_dima_bridge",
                from_table="DimA",
                from_column="id",
                to_table="BridgeAB",
                to_column="id",
                cardinality="1:N",
                cross_filtering_behavior="Both",
            ),
            RelationshipDefinition(
                id="rel_factb_bridge",
                from_table="FactB",
                from_column="id",
                to_table="BridgeAB",
                to_column="id",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
        ]

        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        dima = next(t for t in tables if t.name == "DimA")
        bridge = next(t for t in tables if t.name == "BridgeAB")
        factb = next(t for t in tables if t.name == "FactB")
        fact_prim = next(t for t in tables if t.name == "FactPrimary")

        self.assertEqual(bridge.role, TableRole.BRIDGE)
        self.assertEqual(factb.role, TableRole.FACT)
        self.assertEqual(fact_prim.role, TableRole.FACT)
        self.assertEqual(dima.role, TableRole.DIMENSION)

        self.assertIn("BridgeAB", topology.bridge_tables)
        self.assertIn("FactB", topology.fact_tables)
        self.assertIn("FactPrimary", topology.fact_tables)
        self.assertIn("DimA", topology.dimension_tables)
        self.assertIn("DimA", factb.connected_dimensions)

    def test_m2m_junction_bridge_table(self):
        tables = [
            TableDefinition(
                name="DimStudent",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="StudentID", data_type="int64", is_key=True),
                    ColumnDefinition(name="StudentName", data_type="string"),
                ],
            ),
            TableDefinition(
                name="StudentCourseBridge",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="StudentID", data_type="int64", is_key=True),
                    ColumnDefinition(name="CourseID", data_type="int64", is_key=True),
                ],
            ),
            TableDefinition(
                name="DimCourse",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CourseID", data_type="int64", is_key=True),
                    ColumnDefinition(name="CourseName", data_type="string"),
                ],
            ),
        ]

        relationships = [
            RelationshipDefinition(
                id="rel_student",
                from_table="StudentCourseBridge",
                from_column="StudentID",
                to_table="DimStudent",
                to_column="StudentID",
                cardinality="1:N",
                cross_filtering_behavior="Both",
            ),
            RelationshipDefinition(
                id="rel_course",
                from_table="StudentCourseBridge",
                from_column="CourseID",
                to_table="DimCourse",
                to_column="CourseID",
                cardinality="1:N",
                cross_filtering_behavior="Both",
            ),
        ]

        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        bridge = next(t for t in tables if t.name == "StudentCourseBridge")
        student = next(t for t in tables if t.name == "DimStudent")
        course = next(t for t in tables if t.name == "DimCourse")

        self.assertEqual(bridge.role, TableRole.BRIDGE)
        self.assertEqual(student.role, TableRole.DIMENSION)
        self.assertEqual(course.role, TableRole.DIMENSION)
        self.assertIn("StudentCourseBridge", topology.bridge_tables)

    def test_unmarked_date_table_classified_as_regular_dimension(self):
        # A calendar dimension without dataCategory="Time" is a regular DIMENSION (not DATE_DIMENSION)
        tables = [
            TableDefinition(
                name="DimDateUnmarked",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                data_category=None,
                columns=[
                    ColumnDefinition(name="DateKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="Date", data_type="dateTime"),
                    ColumnDefinition(name="Year", data_type="int64"),
                    ColumnDefinition(name="Month", data_type="string"),
                ],
            ),
            TableDefinition(
                name="DimDateMarked",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                data_category="Time",
                columns=[
                    ColumnDefinition(name="Date", data_type="dateTime", is_key=True),
                    ColumnDefinition(name="Year", data_type="int64"),
                ],
            ),
            TableDefinition(
                name="FactSales",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="DateKey", data_type="int64"),
                    ColumnDefinition(name="Date", data_type="dateTime"),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(
                id="r1", from_table="FactSales", from_column="DateKey",
                to_table="DimDateUnmarked", to_column="DateKey",
                cardinality="1:N", cross_filtering_behavior="Single"
            ),
            RelationshipDefinition(
                id="r2", from_table="FactSales", from_column="Date",
                to_table="DimDateMarked", to_column="Date",
                cardinality="1:N", cross_filtering_behavior="Single"
            ),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        unmarked = next(t for t in tables if t.name == "DimDateUnmarked")
        marked = next(t for t in tables if t.name == "DimDateMarked")
        fact = next(t for t in tables if t.name == "FactSales")

        self.assertEqual(unmarked.role, TableRole.DIMENSION)
        self.assertEqual(marked.role, TableRole.DATE_DIMENSION)
        self.assertEqual(fact.role, TableRole.FACT)
        self.assertIn("DimDateUnmarked", topology.dimension_tables)
        self.assertIn("DimDateMarked", topology.date_tables)

    def test_junction_table_without_bidi_classified_as_fact(self):
        # A junction table with only Single relationships cannot cross-filter; it's a Factless Fact sink
        tables = [
            TableDefinition(
                name="DimStudent",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="StudentID", data_type="int64", is_key=True),
                    ColumnDefinition(name="StudentName", data_type="string"),
                ],
            ),
            TableDefinition(
                name="StudentCourseEnrollment",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="StudentID", data_type="int64", is_key=True),
                    ColumnDefinition(name="CourseID", data_type="int64", is_key=True),
                ],
            ),
            TableDefinition(
                name="DimCourse",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CourseID", data_type="int64", is_key=True),
                    ColumnDefinition(name="CourseName", data_type="string"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(
                id="rel_student",
                from_table="StudentCourseEnrollment",
                from_column="StudentID",
                to_table="DimStudent",
                to_column="StudentID",
                cardinality="1:N",
                cross_filtering_behavior="Single",  # Single direction -> Fact sink!
            ),
            RelationshipDefinition(
                id="rel_course",
                from_table="StudentCourseEnrollment",
                from_column="CourseID",
                to_table="DimCourse",
                to_column="CourseID",
                cardinality="1:N",
                cross_filtering_behavior="Single",  # Single direction -> Fact sink!
            ),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        enrollment = next(t for t in tables if t.name == "StudentCourseEnrollment")
        self.assertEqual(enrollment.role, TableRole.FACT)
        self.assertIn("StudentCourseEnrollment", topology.fact_tables)
        self.assertNotIn("StudentCourseEnrollment", topology.bridge_tables)

    def test_fact_with_incoming_bridge_classified_as_fact(self):
        # Fact table with an incoming relationship from a Bridge table on One-side
        tables = [
            TableDefinition(
                name="DimCostCenter",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CostCenterKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="CenterName", data_type="string"),
                ],
            ),
            TableDefinition(
                name="BridgeSalesCostCenter",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="SalesKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="CostCenterKey", data_type="int64", is_key=True),
                ],
            ),
            TableDefinition(
                name="FactSales",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="SalesKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="DimCustomer",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="CustomerName", data_type="string"),
                ],
            ),
        ]
        relationships = [
            # Bridge has M:M bidirectional cross-filter to DimCostCenter
            RelationshipDefinition(
                id="r_b_dim", from_table="BridgeSalesCostCenter", from_column="CostCenterKey",
                to_table="DimCostCenter", to_column="CostCenterKey",
                cardinality="1:N", cross_filtering_behavior="Both"
            ),
            # Bridge points to FactSales on One-side: FactSales is on One side!
            RelationshipDefinition(
                id="r_b_fact", from_table="BridgeSalesCostCenter", from_column="SalesKey",
                to_table="FactSales", to_column="SalesKey",
                cardinality="1:N", cross_filtering_behavior="Both"
            ),
            # FactSales points to DimCustomer
            RelationshipDefinition(
                id="r_fact_cust", from_table="FactSales", from_column="CustomerKey",
                to_table="DimCustomer", to_column="CustomerKey",
                cardinality="1:N", cross_filtering_behavior="Single"
            ),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        bridge = next(t for t in tables if t.name == "BridgeSalesCostCenter")
        fact = next(t for t in tables if t.name == "FactSales")
        cust = next(t for t in tables if t.name == "DimCustomer")

        self.assertEqual(bridge.role, TableRole.BRIDGE)
        self.assertEqual(fact.role, TableRole.FACT)
        self.assertEqual(cust.role, TableRole.DIMENSION)
        self.assertIn("FactSales", topology.fact_tables)

    def test_compact_conformed_dimensions_classified_as_dimension(self):
        # Compact dimensions with <= 4 columns connected to multiple Facts
        tables = [
            TableDefinition(
                name="DimStatus",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="StatusKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="StatusCode", data_type="string"),
                ],
            ),
            TableDefinition(
                name="DimCustomerCompact",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="GeoKey", data_type="int64"),
                    ColumnDefinition(name="CustomerName", data_type="string"),
                ],
            ),
            TableDefinition(
                name="FactOrders",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="StatusKey", data_type="int64"),
                    ColumnDefinition(name="OrderAmount", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="FactInvoices",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="StatusKey", data_type="int64"),
                    ColumnDefinition(name="InvoiceAmount", data_type="decimal"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(id="r1", from_table="FactOrders", from_column="StatusKey", to_table="DimStatus", to_column="StatusKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r2", from_table="FactInvoices", from_column="StatusKey", to_table="DimStatus", to_column="StatusKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r3", from_table="FactOrders", from_column="CustomerKey", to_table="DimCustomerCompact", to_column="CustomerKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r4", from_table="FactInvoices", from_column="CustomerKey", to_table="DimCustomerCompact", to_column="CustomerKey", cardinality="1:N", cross_filtering_behavior="Single"),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        status = next(t for t in tables if t.name == "DimStatus")
        cust = next(t for t in tables if t.name == "DimCustomerCompact")

        self.assertEqual(status.role, TableRole.DIMENSION)
        self.assertEqual(cust.role, TableRole.DIMENSION)
        self.assertNotIn("DimStatus", topology.bridge_tables)
        self.assertNotIn("DimCustomerCompact", topology.bridge_tables)

    def test_dim_to_dim_bridge_table_step35(self):
        """DEV-062: DimA *<->1 Bridge 1->* DimB (via bothDirections) is classified as BRIDGE."""
        tables = [
            TableDefinition(
                name="FactSales",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimAKey", data_type="int64"), ColumnDefinition(name="Sales", data_type="decimal")],
            ),
            TableDefinition(
                name="FactOrders",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimBKey", data_type="int64"), ColumnDefinition(name="Qty", data_type="int64")],
            ),
            TableDefinition(
                name="DimA",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimAKey", data_type="int64", is_key=True), ColumnDefinition(name="LinkKey", data_type="int64")],
            ),
            TableDefinition(
                name="DimB",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimBKey", data_type="int64", is_key=True), ColumnDefinition(name="LinkKey", data_type="int64")],
            ),
            TableDefinition(
                name="BridgeAB",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="LinkKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="ExtraAttr1", data_type="string"),
                    ColumnDefinition(name="ExtraAttr2", data_type="string"),
                    ColumnDefinition(name="ExtraAttr3", data_type="string"),
                    ColumnDefinition(name="ExtraAttr4", data_type="decimal"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(id="r1", from_table="FactSales", from_column="DimAKey", to_table="DimA", to_column="DimAKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r2", from_table="FactOrders", from_column="DimBKey", to_table="DimB", to_column="DimBKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r3", from_table="DimA", from_column="LinkKey", to_table="BridgeAB", to_column="LinkKey", cardinality="1:N", cross_filtering_behavior="bothDirections"),
            RelationshipDefinition(id="r4", from_table="DimB", from_column="LinkKey", to_table="BridgeAB", to_column="LinkKey", cardinality="1:N", cross_filtering_behavior="Single"),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        bridge = next(t for t in tables if t.name == "BridgeAB")
        dima = next(t for t in tables if t.name == "DimA")
        dimb = next(t for t in tables if t.name == "DimB")
        self.assertEqual(bridge.role, TableRole.BRIDGE)
        self.assertEqual(bridge.classification_reasoning.confidence_score, 0.95)
        self.assertIn("Bridge Table (Secondary Key / Dim-to-Dim)", bridge.classification_reasoning.criteria_matched[0])
        self.assertEqual(dima.role, TableRole.DIMENSION)
        self.assertEqual(dimb.role, TableRole.DIMENSION)
        self.assertIn("BridgeAB", topology.bridge_tables)

    def test_scd_bridge_with_both_directions_tmdl(self):
        """DEV-062: Dim *-bidir> 1 Bridge 1->* Fact using TMDL bothDirections with rich payload."""
        tables = [
            TableDefinition(
                name="FactPrimary",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimSK", data_type="int64"), ColumnDefinition(name="Revenue", data_type="decimal")],
            ),
            TableDefinition(
                name="DimCustomerSCD",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimSK", data_type="int64", is_key=True), ColumnDefinition(name="CustomerBK", data_type="int64")],
            ),
            TableDefinition(
                name="BridgeCustomerKey",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerBK", data_type="int64", is_key=True),
                    ColumnDefinition(name="Segment", data_type="string"),
                    ColumnDefinition(name="Tier", data_type="string"),
                    ColumnDefinition(name="Region", data_type="string"),
                    ColumnDefinition(name="Weight", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="FactSecondary",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="CustomerBK", data_type="int64"), ColumnDefinition(name="Budget", data_type="decimal")],
            ),
        ]
        relationships = [
            RelationshipDefinition(id="r_p", from_table="FactPrimary", from_column="DimSK", to_table="DimCustomerSCD", to_column="DimSK", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r_d_b", from_table="DimCustomerSCD", from_column="CustomerBK", to_table="BridgeCustomerKey", to_column="CustomerBK", cardinality="1:N", cross_filtering_behavior="bothDirections"),
            RelationshipDefinition(id="r_f_b", from_table="FactSecondary", from_column="CustomerBK", to_table="BridgeCustomerKey", to_column="CustomerBK", cardinality="1:N", cross_filtering_behavior="Single"),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()

        self.assertEqual(next(t for t in tables if t.name == "BridgeCustomerKey").role, TableRole.BRIDGE)
        self.assertEqual(next(t for t in tables if t.name == "DimCustomerSCD").role, TableRole.DIMENSION)
        self.assertEqual(next(t for t in tables if t.name == "FactPrimary").role, TableRole.FACT)
        self.assertEqual(next(t for t in tables if t.name == "FactSecondary").role, TableRole.FACT)

    def test_galaxy_conformed_dimension_not_classified_as_bridge(self):
        """DEV-062: Galaxy architecture FactA *<->1 Dim 1->* FactB must classify Dim as DIMENSION, not BRIDGE."""
        tables = [
            TableDefinition(
                name="FactA",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimKey", data_type="int64"), ColumnDefinition(name="AmountA", data_type="decimal")],
            ),
            TableDefinition(
                name="FactB",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimKey", data_type="int64"), ColumnDefinition(name="AmountB", data_type="decimal")],
            ),
            TableDefinition(
                name="DimConformed",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="DimKey", data_type="int64", is_key=True), ColumnDefinition(name="DimName", data_type="string")],
            ),
        ]
        relationships = [
            RelationshipDefinition(id="r_a", from_table="FactA", from_column="DimKey", to_table="DimConformed", to_column="DimKey", cardinality="1:N", cross_filtering_behavior="bothDirections"),
            RelationshipDefinition(id="r_b", from_table="FactB", from_column="DimKey", to_table="DimConformed", to_column="DimKey", cardinality="1:N", cross_filtering_behavior="Single"),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        self.assertEqual(next(t for t in tables if t.name == "FactA").role, TableRole.FACT)
        self.assertEqual(next(t for t in tables if t.name == "FactB").role, TableRole.FACT)
        self.assertEqual(next(t for t in tables if t.name == "DimConformed").role, TableRole.DIMENSION)
        self.assertNotIn("DimConformed", topology.bridge_tables)
        self.assertIn("DimConformed", topology.dimension_tables)

    def test_galaxy_factless_pure_topology(self):
        """DEV-079: Galaxy architecture with Factless FactA (0 numeric measure cols) *-Both-> DimConformed <-Single-* FactB."""
        tables = [
            TableDefinition(
                name="FactA",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="DimKey", data_type="int64"),
                    ColumnDefinition(name="EventName", data_type="string"),
                    ColumnDefinition(name="StatusDescription", data_type="string"),
                ],
            ),
            TableDefinition(
                name="FactB",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="DimKey", data_type="int64"),
                    ColumnDefinition(name="AmountB", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="DimConformed",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="DimKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="DimName", data_type="string"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(
                id="r_a",
                from_table="FactA",
                from_column="DimKey",
                to_table="DimConformed",
                to_column="DimKey",
                cardinality="1:N",
                cross_filtering_behavior="bothDirections",
            ),
            RelationshipDefinition(
                id="r_b",
                from_table="FactB",
                from_column="DimKey",
                to_table="DimConformed",
                to_column="DimKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
            ),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        fact_a = next(t for t in tables if t.name == "FactA")
        fact_b = next(t for t in tables if t.name == "FactB")
        dim = next(t for t in tables if t.name == "DimConformed")

        self.assertEqual(fact_a.role, TableRole.FACT)
        self.assertIsNotNone(fact_a.classification_reasoning)
        self.assertGreaterEqual(fact_a.classification_reasoning.confidence_score, 0.9)

        self.assertEqual(fact_b.role, TableRole.FACT)
        self.assertIsNotNone(fact_b.classification_reasoning)
        self.assertGreaterEqual(fact_b.classification_reasoning.confidence_score, 0.9)

        self.assertEqual(dim.role, TableRole.DIMENSION)
        self.assertNotIn("DimConformed", topology.bridge_tables)
        self.assertIn("DimConformed", topology.dimension_tables)

    def test_unmarked_calendar_dax_table_not_classified_as_date_dimension(self):
        """DEV-062: CalculatedTable with CALENDARAUTO() but without Time Intelligence metadata is PARAMETER_UTILITY."""
        tbl = TableDefinition(
            name="UnmarkedCalcDates",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            source_type="CalculatedTable",
            expression="CALENDARAUTO()",
            data_category=None,
            columns=[ColumnDefinition(name="Date", data_type="dateTime")],
        )
        resolver = StarSchemaResolver([tbl], [])
        resolver.classify_tables()
        self.assertEqual(tbl.role, TableRole.PARAMETER_UTILITY)

    def test_fact_with_bidirectional_one_to_one_not_classified_as_bridge(self):
        """DEV-062: A Fact table with Single 1:N FKs to dimensions and a 1:1 bothDirections rel remains FACT."""
        tables = [
            TableDefinition(
                name="Sales",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="ProductKey", data_type="int64"),
                    ColumnDefinition(name="SalesOrderLineKey", data_type="int64"),
                    ColumnDefinition(name="SalesAmount", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="Customer",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True)],
            ),
            TableDefinition(
                name="Product",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="ProductKey", data_type="int64", is_key=True)],
            ),
            TableDefinition(
                name="Sales Order",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="SalesOrderLineKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="OrderNumber", data_type="string"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(id="r1", from_table="Sales", from_column="CustomerKey", to_table="Customer", to_column="CustomerKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r2", from_table="Sales", from_column="ProductKey", to_table="Product", to_column="ProductKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r3", from_table="Sales Order", from_column="SalesOrderLineKey", to_table="Sales", to_column="SalesOrderLineKey", cardinality="1:1", cross_filtering_behavior="bothDirections"),
        ]
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()

        self.assertEqual(next(t for t in tables if t.name == "Sales").role, TableRole.FACT)
        self.assertEqual(next(t for t in tables if t.name == "Customer").role, TableRole.DIMENSION)
        self.assertEqual(next(t for t in tables if t.name == "Product").role, TableRole.DIMENSION)


class TestMeasureDAG(unittest.TestCase):
    def test_measure_dependency_dag(self):
        tables = [
            TableDefinition(
                name="FactSales",
                role=TableRole.FACT,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="Amount", data_type="decimal")],
            )
        ]
        measures = [
            MeasureDefinition(
                name="Total Sales",
                table="FactSales",
                dax_expression="SUM(FactSales[Amount])",
            ),
            MeasureDefinition(
                name="Total Margin",
                table="FactSales",
                dax_expression="[Total Sales] * 0.2",
            ),
            MeasureDefinition(
                name="Margin Ratio",
                table="FactSales",
                dax_expression="DIVIDE([Total Margin], [Total Sales])",
            ),
        ]

        analyzer = MeasureDependencyResolver(measures, tables)
        dag = analyzer.analyze()

        m_sales = next(m for m in measures if m.name == "Total Sales")
        m_margin = next(m for m in measures if m.name == "Total Margin")
        m_ratio = next(m for m in measures if m.name == "Margin Ratio")

        self.assertEqual(m_sales.calculation_depth, 0)
        self.assertEqual(m_margin.calculation_depth, 1)
        self.assertEqual(m_ratio.calculation_depth, 2)

        self.assertEqual(m_margin.direct_measure_dependencies, ["Total Sales"])
        self.assertEqual(sorted(m_ratio.all_upstream_measures), ["Total Margin", "Total Sales"])
        self.assertIn("Total Margin", m_sales.downstream_measures)
        self.assertIn("Margin Ratio", m_sales.downstream_measures)


class TestCalculatedColumns(unittest.TestCase):
    def test_tmdl_calculated_column_parsing(self):
        tmdl_content = """
table DimProduct
\tlineageTag: 12345

\tcolumn ProductKey
\t\tdataType: int64
\t\tisKey

\tcolumn StandardCost
\t\tdataType: decimal

\tcolumn ListPrice
\t\tdataType: decimal

\tcolumn Margin = DimProduct[ListPrice] - DimProduct[StandardCost]
\t\tdataType: decimal
\t\tformatString: $#,0.00

\tcolumn MarginRate =
\t\tDIVIDE(
\t\t\tDimProduct[ListPrice] - DimProduct[StandardCost],
\t\t\tDimProduct[ListPrice],
\t\t\t0
\t\t)
\t\tdataType: double
\t\tformatString: 0.0%

\tcolumn 'Price Class' = IF(DimProduct[ListPrice] > 1000 || DimProduct[ListPrice] = 0, "Special", "Regular")
\t\tdataType: string
\t\tdescription: "Fascia prezzo calcolata"
"""
        parser = PBIPParser()
        table, _, _ = parser._parse_single_table_tmdl(tmdl_content, "DimProduct")

        cols_by_name = {c.name: c for c in table.columns}
        self.assertIn("Margin", cols_by_name)
        self.assertIn("MarginRate", cols_by_name)
        self.assertIn("Price Class", cols_by_name)

        # Margin: single line DAX
        c_margin = cols_by_name["Margin"]
        self.assertTrue(c_margin.is_calculated)
        self.assertIn("DimProduct[ListPrice] - DimProduct[StandardCost]", c_margin.expression)

        # MarginRate: multiline DAX
        c_rate = cols_by_name["MarginRate"]
        self.assertTrue(c_rate.is_calculated)
        self.assertIn("DIVIDE(", c_rate.expression)

        # Price Class: DAX with pipe operator ||
        c_class = cols_by_name["Price Class"]
        self.assertTrue(c_class.is_calculated)
        self.assertIn("||", c_class.expression)

    def test_calculated_column_markdown_rendering_safety(self):
        sample_model = {
            "model_name": "CalcModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "DimProduct",
                    "role": "DIMENSION",
                    "classification_reasoning": {"criteria_matched": [], "confidence_score": 1.0},
                    "columns": [
                        {"name": "ProductID", "data_type": "int64", "is_key": True},
                        {
                            "name": "Category_Group",
                            "data_type": "string",
                            "is_calculated": True,
                            "expression": "IF([Cat] = 'A' || [Cat] = 'B', 'Group 1', 'Group 2')",
                            "description": "Calculated with | pipe character",
                        },
                        {
                            "name": "Multiline_Calc",
                            "data_type": "double",
                            "is_calculated": True,
                            "expression": "DIVIDE(\n  [Sales],\n  [Cost]\n)",
                        },
                    ],
                    "connected_dimensions": [],
                    "connected_facts": [],
                    "reachable_lookup_tables": [],
                    "root_data_sources": [],
                    "upstream_queries_chain": [],
                }
            ],
            "measures": [],
            "relationships": [],
            "data_sources_summary": [],
        }

        generator = MarkdownDocGenerator()
        docs = generator.generate_all_documents(sample_model)
        prod_doc = docs["tables/DimProduct.md"]

        # 1. The main table row must NOT have unescaped pipes or unescaped newlines in table cells
        in_table = False
        for line in prod_doc.splitlines():
            if line.startswith("| Nome Colonna |"):
                in_table = True
                continue
            if in_table and line.startswith("| :---"):
                continue
            if in_table:
                if not line.startswith("|"):
                    in_table = False
                    continue
                # Split table row by unescaped pipe
                import re
                parts = [p.strip() for p in re.split(r'(?<!\\)\|', line) if p.strip()]
                self.assertEqual(len(parts), 5, f"Broken markdown table row: {line}")

        # 2. Must contain dedicated Section for calculated columns
        self.assertIn("## Calculated Columns (2)", prod_doc)
        self.assertIn("### Calculated Column: `Category_Group`", prod_doc)
        self.assertIn("### Calculated Column: `Multiline_Calc`", prod_doc)
        self.assertIn("```dax", prod_doc)


class TestTableExclusion(unittest.TestCase):
    def test_auto_date_tables_excluded_by_default(self):
        config = DocGenConfig(exclude_auto_date_tables=True)
        self.assertTrue(config.is_table_excluded("LocalDateTable_5f73d6e5-4eb8-4ca7"))
        self.assertTrue(config.is_table_excluded("DateTableTemplate_42e47e30-b3b3"))
        self.assertFalse(config.is_table_excluded("FactInternetSales"))
        self.assertFalse(config.is_table_excluded("DimCustomer"))
        self.assertFalse(config.is_table_excluded("DimDate"))

    def test_model_filter_purges_excluded_tables_and_dependencies(self):
        from pbip_doc.model_schema import PBIPSemanticModel, TableDefinition, RelationshipDefinition, MeasureDefinition, TableRole, TableRoleClassification

        tables = [
            TableDefinition(name="FactSales", role=TableRole.FACT, classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0)),
            TableDefinition(name="DimCustomer", role=TableRole.DIMENSION, classification_reasoning=TableRoleClassification(TableRole.DIMENSION, 1.0)),
            TableDefinition(name="LocalDateTable_xyz123", role=TableRole.DATE_DIMENSION, classification_reasoning=TableRoleClassification(TableRole.DATE_DIMENSION, 1.0)),
        ]
        relationships = [
            RelationshipDefinition(id="r1", from_table="FactSales", from_column="CustKey", to_table="DimCustomer", to_column="CustKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r2", from_table="FactSales", from_column="DateKey", to_table="LocalDateTable_xyz123", to_column="Date", cardinality="1:N", cross_filtering_behavior="Single"),
        ]
        measures = [
            MeasureDefinition(
                name="Total Sales",
                table="FactSales",
                dax_expression="SUM(FactSales[Amount])",
                referenced_tables=["FactSales", "LocalDateTable_xyz123"],
                referenced_columns=[{"table": "FactSales", "column": "Amount"}, {"table": "LocalDateTable_xyz123", "column": "Date"}],
            ),
            MeasureDefinition(
                name="Auto Measure",
                table="LocalDateTable_xyz123",
                dax_expression="COUNTROWS(LocalDateTable_xyz123)",
            ),
        ]

        model = PBIPSemanticModel(
            model_name="TestExclude",
            source_format="TMDL",
            tables=tables,
            relationships=relationships,
            measures=measures,
        )

        config = DocGenConfig(exclude_auto_date_tables=True)
        model.filter_excluded_tables(config.is_table_excluded)

        # Excluded table purged
        remaining_names = [t.name for t in model.tables]
        self.assertIn("FactSales", remaining_names)
        self.assertIn("DimCustomer", remaining_names)
        self.assertNotIn("LocalDateTable_xyz123", remaining_names)
        self.assertEqual(model.excluded_tables_count, 1)

        # Relationship pointing to excluded table purged
        self.assertEqual(len(model.relationships), 1)
        self.assertEqual(model.relationships[0].to_table, "DimCustomer")

        # Measure in excluded table purged
        remaining_measures = [m.name for m in model.measures]
        self.assertIn("Total Sales", remaining_measures)
        self.assertNotIn("Auto Measure", remaining_measures)

        # References to excluded table inside surviving measure purged
        m_sales = model.measures[0]
        self.assertNotIn("LocalDateTable_xyz123", m_sales.referenced_tables)
        self.assertEqual(len(m_sales.referenced_columns), 1)
        self.assertEqual(m_sales.referenced_columns[0]["table"], "FactSales")

    def test_parameter_table_connected_only_to_localdatetable_classified_as_utility(self):
        """
        Verify that when excluded tables are filtered according to configuration before
        estimating topology, a date parameter table (e.g. LastRefreshDate) has 0 active
        relationships and is correctly classified as PARAMETER_UTILITY (not FACT).
        """
        tables = [
            TableDefinition(
                name="LastRefreshDate",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[ColumnDefinition(name="LastRefresh", data_type="dateTime")],
            ),
            TableDefinition(
                name="LocalDateTable_a1b2c3-4d5e-6f7a",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="Date", data_type="dateTime", is_key=True),
                    ColumnDefinition(name="Year", data_type="int64"),
                    ColumnDefinition(name="Month", data_type="string"),
                    ColumnDefinition(name="Day", data_type="int64"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(
                id="r_auto_date",
                from_table="LastRefreshDate",
                from_column="LastRefresh",
                to_table="LocalDateTable_a1b2c3-4d5e-6f7a",
                to_column="Date",
                cardinality="1:N",
                cross_filtering_behavior="Single",
                is_active=True,
            ),
        ]

        config = DocGenConfig(exclude_auto_date_tables=True)

        # 1. Filter excluded tables according to configuration first
        filtered_tables = [t for t in tables if not config.is_table_excluded(t.name)]
        filtered_relationships = [
            r for r in relationships
            if not config.is_table_excluded(r.from_table) and not config.is_table_excluded(r.to_table)
        ]

        # 2. Then estimate topology on filtered in-scope tables & relationships
        resolver = StarSchemaResolver(filtered_tables, filtered_relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        refresh_tbl = next(t for t in filtered_tables if t.name == "LastRefreshDate")
        self.assertEqual(refresh_tbl.role, TableRole.PARAMETER_UTILITY)
        self.assertEqual(refresh_tbl.classification_reasoning.confidence_score, 0.95)
        self.assertIn("Disconnected table with 0 active relationships", refresh_tbl.classification_reasoning.criteria_matched[0])
        self.assertEqual(refresh_tbl.connected_dimensions, [])
        self.assertEqual(refresh_tbl.direct_related_tables, [])
        self.assertNotIn("LastRefreshDate", topology.fact_tables)
        self.assertIn("LastRefreshDate", topology.utility_tables)

        # 3. Test model filter_excluded_tables recalculation
        model = PBIPSemanticModel(
            model_name="TestParamModel",
            source_format="TMDL",
            tables=tables,
            relationships=relationships,
        )
        model.filter_excluded_tables(config.is_table_excluded)

        self.assertEqual(len(model.tables), 1)
        self.assertEqual(model.tables[0].name, "LastRefreshDate")
        self.assertEqual(model.tables[0].role, TableRole.PARAMETER_UTILITY)
        self.assertEqual(model.star_schema.fact_tables, [])
        self.assertEqual(model.star_schema.utility_tables, ["LastRefreshDate"])

    def test_full_model_parse_with_parameter_table_and_localdatetable(self):
        """
        Verify end-to-end model parsing with PBIPParser filters excluded tables
        before estimating topology, accurately classifying the date parameter table as PARAMETER_UTILITY.
        """
        bim_data = {
            "model": {
                "tables": [
                    {
                        "name": "RefreshTimestamp",
                        "columns": [{"name": "LastRefreshed", "dataType": "dateTime"}],
                    },
                    {
                        "name": "LocalDateTable_77777777",
                        "columns": [{"name": "Date", "dataType": "dateTime"}],
                    },
                ],
                "relationships": [
                    {
                        "name": "rel_refresh_auto",
                        "fromTable": "RefreshTimestamp",
                        "fromColumn": "LastRefreshed",
                        "toTable": "LocalDateTable_77777777",
                        "toColumn": "Date",
                        "cardinality": "1:N",
                    }
                ],
            }
        }

        parser = PBIPParser(config=DocGenConfig(exclude_auto_date_tables=True))
        model = parser.parse_bim_dict(bim_data, model_name="TestBimModel")

        table_names = [t.name for t in model.tables]
        self.assertEqual(table_names, ["RefreshTimestamp"])
        self.assertNotIn("LocalDateTable_77777777", table_names)
        self.assertEqual(model.excluded_tables_count, 1)
        self.assertIn("LocalDateTable_77777777", model.excluded_tables_list)

        refresh_table = model.tables[0]
        self.assertEqual(refresh_table.role, TableRole.PARAMETER_UTILITY)
        self.assertEqual(refresh_table.classification_reasoning.confidence_score, 0.95)
        self.assertEqual(model.star_schema.fact_tables, [])
        self.assertEqual(model.star_schema.utility_tables, ["RefreshTimestamp"])

    def test_out_of_scope_inherited_tables_remain_in_topology_and_references(self):
        """
        Verify that out_of_scope tables (e.g. inherited composite model entities) are NOT excluded
        from model topology or relational references. They must participate fully in StarSchemaResolver.
        """
        tables = [
            TableDefinition(
                name="FactSales",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                columns=[
                    ColumnDefinition(name="SalesKey", data_type="int64"),
                    ColumnDefinition(name="CustomerKey", data_type="int64"),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                ],
            ),
            TableDefinition(
                name="DimCustomer",
                role=TableRole.UNKNOWN,
                classification_reasoning=None,
                is_inherited=True,
                out_of_scope=True,  # out_of_scope is True, but NOT in excluded_tables
                columns=[
                    ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True),
                    ColumnDefinition(name="Name", data_type="string"),
                ],
            ),
        ]
        relationships = [
            RelationshipDefinition(
                id="r_fact_dim",
                from_table="FactSales",
                from_column="CustomerKey",
                to_table="DimCustomer",
                to_column="CustomerKey",
                cardinality="1:N",
                cross_filtering_behavior="Single",
                is_active=True,
            ),
        ]

        # Topology resolver executes with both tables present
        resolver = StarSchemaResolver(tables, relationships)
        resolver.classify_tables()
        topology = resolver.resolve_topology_and_snowflakes()

        fact = next(t for t in tables if t.name == "FactSales")
        dim = next(t for t in tables if t.name == "DimCustomer")

        # Topology roles are resolved accurately
        self.assertEqual(fact.role, TableRole.FACT)
        self.assertEqual(dim.role, TableRole.DIMENSION)

        # Relational references are preserved
        self.assertIn("DimCustomer", fact.connected_dimensions)
        self.assertIn("FactSales", dim.connected_facts)
        self.assertIn("FactSales", topology.fact_tables)
        self.assertIn("DimCustomer", topology.dimension_tables)
        self.assertTrue(dim.out_of_scope)


class TestTMDLRelationshipNormalization(unittest.TestCase):
    def test_tmdl_from_cardinality_one_normalization(self):
        tmdl_content = """
relationship rel1
\tfromColumn: DimCustomer.CustomerKey
\ttoColumn: FactSales.CustomerKey
\tfromCardinality: one
\ttoCardinality: many
\tcrossFilteringBehavior: both
"""
        parser = PBIPParser()
        rels = parser._parse_tmdl_relationships(tmdl_content)
        self.assertEqual(len(rels), 1)
        r = rels[0]
        # Verified that it normalized: FactSales is from_table (Many) and DimCustomer is to_table (One)
        self.assertEqual(r.from_table, "FactSales")
        self.assertEqual(r.to_table, "DimCustomer")
        self.assertEqual(r.cardinality, "1:N")
        self.assertEqual(r.cross_filtering_behavior, "both")

    def test_tmdl_from_cardinality_one_omitted_to_cardinality_defaults_to_1_1(self):
        """DEV-065: In TMDL, fromCardinality: one with omitted toCardinality defaults to 1:1."""
        tmdl_content = """
relationship 29b21f6a-77ef-4b3b-a0c0-e4111f87627b
\tcrossFilteringBehavior: bothDirections
\tfromCardinality: one
\tfromColumn: 'Sales Order'.SalesOrderLineKey
\ttoColumn: Sales.SalesOrderLineKey
"""
        parser = PBIPParser()
        rels = parser._parse_tmdl_relationships(tmdl_content)
        self.assertEqual(len(rels), 1)
        r = rels[0]
        self.assertEqual(r.cardinality, "1:1")
        self.assertEqual(r.from_table, "Sales Order")
        self.assertEqual(r.to_table, "Sales")
        self.assertEqual(r.cross_filtering_behavior, "bothDirections")

    def test_tmdl_to_cardinality_many_omitted_from_cardinality_defaults_to_n_n(self):
        """DEV-078: In TMDL, toCardinality: many with omitted fromCardinality defaults to many:many (N:N) without swapping."""
        tmdl_content = """
relationship rel_m2m_default_from
\ttoCardinality: many
\tfromColumn: BridgeTable.Key
\ttoColumn: TargetDim.Key
\tcrossFilteringBehavior: bothDirections
"""
        parser = PBIPParser()
        rels = parser._parse_tmdl_relationships(tmdl_content)
        self.assertEqual(len(rels), 1)
        r = rels[0]
        self.assertEqual(r.cardinality, "N:N")
        self.assertEqual(r.from_table, "BridgeTable")
        self.assertEqual(r.to_table, "TargetDim")
        self.assertEqual(r.cross_filtering_behavior, "bothDirections")

    def test_bim_relationship_cardinality_defaults_aligned_with_tmdl(self):
        """DEV-078: BIM TMSL relationship parsing aligns with TMDL defaults (fromCardinality->many, toCardinality->one)."""
        bim_data = {
            "model": {
                "tables": [
                    {"name": "A", "columns": [{"name": "Id", "dataType": "int64"}]},
                    {"name": "B", "columns": [{"name": "Id", "dataType": "int64"}]},
                    {"name": "C", "columns": [{"name": "Id", "dataType": "int64"}]},
                    {"name": "D", "columns": [{"name": "Id", "dataType": "int64"}]},
                ],
                "relationships": [
                    {
                        "name": "r_one_default_to",
                        "fromTable": "A",
                        "fromColumn": "Id",
                        "toTable": "B",
                        "toColumn": "Id",
                        "fromCardinality": "one",
                    },
                    {
                        "name": "r_default_from_many",
                        "fromTable": "B",
                        "fromColumn": "Id",
                        "toTable": "C",
                        "toColumn": "Id",
                        "toCardinality": "many",
                    },
                    {
                        "name": "r_one_to_many_swap",
                        "fromTable": "C",
                        "fromColumn": "Id",
                        "toTable": "D",
                        "toColumn": "Id",
                        "fromCardinality": "one",
                        "toCardinality": "many",
                    },
                ],
            }
        }
        model = PBIPParser().parse_bim_dict(bim_data)
        rels = {r.id: r for r in model.relationships}

        self.assertEqual(rels["r_one_default_to"].cardinality, "1:1")
        self.assertEqual(rels["r_one_default_to"].from_table, "A")
        self.assertEqual(rels["r_one_default_to"].to_table, "B")

        self.assertEqual(rels["r_default_from_many"].cardinality, "N:N")
        self.assertEqual(rels["r_default_from_many"].from_table, "B")
        self.assertEqual(rels["r_default_from_many"].to_table, "C")

        self.assertEqual(rels["r_one_to_many_swap"].cardinality, "1:N")
        self.assertEqual(rels["r_one_to_many_swap"].from_table, "D")
        self.assertEqual(rels["r_one_to_many_swap"].to_table, "C")

    def test_adventureworks_sales_fact_and_1_1_classification(self):
        """DEV-065: Fact with multiple 1:N FKs and a 1:1 (or single bidi) remains FACT, and real AdventureWorks_Sales classifies Sales as FACT."""
        # 1. Synthetic test: Fact with 2 Single FKs + 1 single bidirectional FK -> still FACT (not Pattern A BRIDGE)
        tables = [
            TableDefinition(name="Sales", role=TableRole.UNKNOWN, classification_reasoning=None, columns=[ColumnDefinition(name="SalesAmount", data_type="decimal")]),
            TableDefinition(name="Customer", role=TableRole.UNKNOWN, classification_reasoning=None, columns=[ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True)]),
            TableDefinition(name="Product", role=TableRole.UNKNOWN, classification_reasoning=None, columns=[ColumnDefinition(name="ProductKey", data_type="int64", is_key=True)]),
            TableDefinition(name="Sales Order", role=TableRole.UNKNOWN, classification_reasoning=None, columns=[ColumnDefinition(name="SalesOrderLineKey", data_type="int64", is_key=True)]),
        ]
        rels = [
            RelationshipDefinition(id="r1", from_table="Sales", from_column="CustomerKey", to_table="Customer", to_column="CustomerKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r2", from_table="Sales", from_column="ProductKey", to_table="Product", to_column="ProductKey", cardinality="1:N", cross_filtering_behavior="Single"),
            RelationshipDefinition(id="r3", from_table="Sales", from_column="SalesOrderLineKey", to_table="Sales Order", to_column="SalesOrderLineKey", cardinality="1:N", cross_filtering_behavior="bothDirections"),
        ]
        resolver = StarSchemaResolver(tables, rels)
        resolver.classify_tables()
        self.assertEqual(next(t for t in tables if t.name == "Sales").role, TableRole.FACT)

        # 2. Real AdventureWorks_Sales corpus check (if present in workspace)
        aw_path = Path(__file__).resolve().parent.parent.parent / "moresamples" / "AdventureWorks_Sales" / "AdventureWorks Sales.SemanticModel"
        if aw_path.exists():
            model = PBIPParser(DocGenConfig()).parse(str(aw_path))
            role_by_name = {t.name: t.role for t in model.tables}
            self.assertEqual(role_by_name.get("Sales"), TableRole.FACT)
            self.assertEqual(role_by_name.get("Product"), TableRole.DIMENSION)
            self.assertEqual(role_by_name.get("Category"), TableRole.LOOKUP_OUTRIGGER)
            rel_1_1 = [r for r in model.relationships if {r.from_table, r.to_table} == {"Sales", "Sales Order"}]
            self.assertEqual(len(rel_1_1), 1)
            self.assertEqual(rel_1_1[0].cardinality, "1:1")


class TestIncrementalRefreshPolicy(unittest.TestCase):
    def test_parse_tmdl_incremental_refresh_block(self):
        tmdl_content = """
table FactSales
\tlineageTag: 12345

\trefreshPolicy
\t\tpolicyType: basic
\t\tmode: hybrid
\t\trollingWindowPeriods: 3
\t\trollingWindowGranularity: year
\t\tincrementalPeriods: 14
\t\tincrementalGranularity: day
\t\tpollingExpression: let MaxDate = ... in MaxDate
\t\tsourceExpression: let Source = ... in Source

\tcolumn OrderDate
\t\tdataType: dateTime
"""
        parser = PBIPParser()
        policy = parser._parse_tmdl_refresh_policy(tmdl_content)
        self.assertIsNotNone(policy)
        self.assertTrue(policy.is_enabled)
        self.assertEqual(policy.policy_type, "basic")
        self.assertEqual(policy.mode, "hybrid")
        self.assertEqual(policy.rolling_window_periods, 3)
        self.assertEqual(policy.rolling_window_granularity, "year")
        self.assertEqual(policy.incremental_periods, 14)
        self.assertEqual(policy.incremental_granularity, "day")
        self.assertEqual(policy.polling_expression, "let MaxDate = ... in MaxDate")
        self.assertEqual(policy.source_expression, "let Source = ... in Source")

    def test_parse_tmdl_incremental_refresh_json(self):
        tmdl_content = """
table FactSales
\trefreshPolicy = {"policyType":"basic","mode":"import","rollingWindowPeriods":5,"rollingWindowGranularity":"year","incrementalPeriods":7,"incrementalGranularity":"day"}
"""
        parser = PBIPParser()
        policy = parser._parse_tmdl_refresh_policy(tmdl_content)
        self.assertIsNotNone(policy)
        self.assertTrue(policy.is_enabled)
        self.assertEqual(policy.rolling_window_periods, 5)
        self.assertEqual(policy.incremental_periods, 7)
        self.assertEqual(policy.mode, "import")

    def test_table_doc_with_incremental_refresh(self):
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        table_data = {
            "name": "FactOrders",
            "role": "FACT",
            "classification_reasoning": {"confidence_score": 1.0, "criteria_matched": ["Pure Fact Sink"]},
            "columns": [{"name": "ID", "data_type": "int64"}],
            "incremental_refresh_policy": {
                "is_enabled": True,
                "policy_type": "basic",
                "mode": "hybrid",
                "rolling_window_periods": 3,
                "rolling_window_granularity": "year",
                "incremental_periods": 7,
                "incremental_granularity": "day",
                "polling_expression": "let Check = ... in Check",
                "source_expression": "let Range = ... in Range",
            },
        }
        full_model = {"tables": [table_data], "measures": [], "relationships": []}
        builder = TableDocBuilder(table_data, full_model)
        md = builder.build_markdown()

        self.assertIn("has_incremental_refresh: true", md)
        self.assertIn("hybrid_table", md)
        self.assertIn("## Incremental Refresh Policy", md)
        self.assertIn("⚡ Hybrid (Import + DirectQuery)", md)
        self.assertIn("3 Years", md)
        self.assertIn("7 Days", md)
        self.assertIn("let Check = ... in Check", md)
        self.assertIn("## Columns Data Dictionary", md)

    def test_table_doc_without_incremental_refresh(self):
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        table_data = {
            "name": "DimCustomer",
            "role": "DIMENSION",
            "classification_reasoning": {"confidence_score": 1.0},
            "columns": [{"name": "CustID", "data_type": "int64"}],
            "incremental_refresh_policy": None,
        }
        full_model = {"tables": [table_data], "measures": [], "relationships": []}
        builder = TableDocBuilder(table_data, full_model)
        md = builder.build_markdown()

        self.assertIn("has_incremental_refresh: false", md)
        self.assertIn("## Incremental Refresh Policy", md)
        self.assertIn("No Incremental Refresh Configured", md)

    def test_table_doc_data_sources_summary_under_description(self):
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        table_data = {
            "name": "Sales",
            "role": "FACT",
            "description": "Fact table for sales transactions.",
            "source_type": "PowerQuery",
            "root_data_sources": [
                {
                    "source_type": "SQL_SERVER",
                    "connection_string": "az-synapse-dw.windows.net / RetailMart",
                    "server": "az-synapse-dw.windows.net",
                    "database": "RetailMart",
                }
            ],
            "upstream_queries_chain": ["Staging_Orders"],
            "columns": [{"name": "OrderID", "data_type": "int64"}],
        }
        full_model = {"tables": [table_data], "measures": [], "relationships": []}
        builder = TableDocBuilder(table_data, full_model)
        md = builder.build_markdown()

        self.assertIn("## Description", md)
        self.assertIn("> Fact table for sales transactions.", md)
        self.assertIn("## Data Source Summary", md)
        self.assertIn("| `SQL_SERVER` | `az-synapse-dw.windows.net / RetailMart` | `az-synapse-dw.windows.net` | `RetailMart` | — | — | [Staging_Orders](../etl/Staging_Orders.md) ➔ [`Sales`](../etl/Sales.md) |", md)


class TestMInlineTableParser(unittest.TestCase):
    def test_parse_typed_inline_table(self):
        from pbip_doc.m_table_parser import parse_m_inline_table
        m_code = """
let
    Source = #table(
        type table [ID = Int64.Type, #"Status Name" = text, IsActive = logical],
        {
            {1, "Active", true},
            {2, "Pending", true},
            {3, "Archived", false}
        }
    )
in
    Source
"""
        tbl = parse_m_inline_table(m_code)
        self.assertIsNotNone(tbl)
        self.assertEqual(tbl.column_count, 3)
        self.assertEqual(tbl.row_count, 3)
        self.assertEqual(tbl.columns, ["ID", "Status Name", "IsActive"])
        self.assertEqual(tbl.column_types["ID"], "Int64.Type")
        self.assertEqual(tbl.column_types["Status Name"], "text")
        self.assertEqual(tbl.rows[0], ["1", "Active", "true"])
        self.assertEqual(tbl.rows[2], ["3", "Archived", "false"])

        md = tbl.to_markdown_table()
        self.assertIn("`ID`", md)
        self.assertIn("*Int64.Type*", md)
        self.assertIn("| 1 | Active | true |", md)

    def test_parse_untyped_inline_table_with_commas_in_strings(self):
        from pbip_doc.m_table_parser import parse_m_inline_table
        m_code = '#table({"City", "Country"}, {{"Milan, Lombardy", "Italy"}, {"Paris", "France"}})'
        tbl = parse_m_inline_table(m_code)
        self.assertIsNotNone(tbl)
        self.assertEqual(tbl.columns, ["City", "Country"])
        self.assertEqual(tbl.rows[0], ["Milan, Lombardy", "Italy"])
        self.assertEqual(tbl.rows[1], ["Paris", "France"])

    def test_parse_inline_table_with_dates_nullable_types_and_comments(self):
        from pbip_doc.m_table_parser import parse_m_inline_table
        m_code = """
        let
            Source = #table(
                type table [ID = nullable Int64.Type, EventDate = date, CreatedAt = datetime],
                {
                    {1, #date(2025, 3, 9), #datetime(2025, 3, 9, 14, 5, 0)},
                    {-2, null, /* inline comment */ #datetime(2025, 12, 31, 23, 59, 59)}
                }
            )
        in
            Source
        """
        tbl = parse_m_inline_table(m_code)
        self.assertIsNotNone(tbl)
        self.assertEqual(tbl.columns, ["ID", "EventDate", "CreatedAt"])
        self.assertEqual(tbl.column_types["ID"], "nullable Int64.Type")
        self.assertEqual(tbl.column_types["EventDate"], "date")
        self.assertEqual(tbl.rows[0], ["1", "2025-03-09", "2025-03-09 14:05:00"])
        self.assertEqual(tbl.rows[1], ["-2", None, "2025-12-31 23:59:59"])
        self.assertIsNone(parse_m_inline_table("#table(...)"))


class TestExpressionDocGen(unittest.TestCase):
    def test_generate_expression_doc(self):
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        expr_data = {
            "query_name": "StatusLookup",
            "is_staging": True,
            "full_m_expression": '#table(type table [Code = text, Label = text], {{"A", "Alpha"}, {"B", "Beta"}})',
            "steps": [],
            "direct_dependencies": [],
            "all_upstream_queries": [],
            "downstream_queries": [],
            "downstream_tables": ["FactOrders"],
            "root_sources": [],
            "is_inline_table": True,
            "inline_table_columns": ["Code", "Label"],
            "inline_table_column_types": {"Code": "text", "Label": "text"},
            "inline_table_rows": [["A", "Alpha"], ["B", "Beta"]],
            "inline_table_markdown": "| `Code` | `Label` |\n| :--- | :--- |\n| A | Alpha |\n| B | Beta |",
        }
        full_model = {"tables": [{"name": "FactOrders"}], "measures": [], "expressions": [expr_data]}
        builder = ExpressionDocBuilder(expr_data, full_model)
        md = builder.build_markdown()

        self.assertIn("doc_type: power_query_expression", md)
        self.assertIn("expression_type: INLINE_TABLE", md)
        self.assertIn("## Inline Table Definition (`#table`)", md)
        self.assertIn("| `Code` | `Label` |", md)
        self.assertIn("| A | Alpha |", md)
        self.assertIn("FactOrders", md)

    def test_markdown_doc_generator_with_expressions(self):
        sample_model = {
            "model_name": "TestModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "FactOrders",
                    "role": "FACT",
                    "classification_reasoning": {"confidence_score": 1.0},
                    "columns": [{"name": "ID", "data_type": "int64"}],
                }
            ],
            "measures": [],
            "expressions": [
                {
                    "query_name": "Staging_Orders",
                    "is_staging": True,
                    "full_m_expression": 'let Source = Sql.Database("srv", "db") in Source',
                    "steps": [{"step_name": "Source", "operation": "Source Connection", "referenced_queries": []}],
                    "direct_dependencies": [],
                    "all_upstream_queries": [],
                    "downstream_queries": [],
                    "downstream_tables": ["FactOrders"],
                    "root_sources": [{"source_type": "SQL_SERVER", "connection_string": "srv/db"}],
                }
            ],
            "data_sources_summary": [
                {
                    "source_type": "POWER_QUERY",
                    "connection_string": "Staging_Orders",
                    "server": None,
                    "database": None,
                }
            ],
        }
        # 1. Default config: decoupled layout (power_query tab excluded by default)
        generator_default = MarkdownDocGenerator()
        docs_default = generator_default.generate_all_documents(sample_model)

        self.assertIn("README.md", docs_default)
        self.assertIn("tables/FactOrders.md", docs_default)
        self.assertIn("etl/Staging_Orders.md", docs_default)
        self.assertNotIn("## Power Query Dataflow & Expressions", docs_default["README.md"])
        self.assertIn("[`Staging_Orders`](etl/Staging_Orders.md)", docs_default["README.md"])

        # 2. Disabled config: include_etl=False (no etl/ files generated)
        generator_disabled = MarkdownDocGenerator(config=DocGenConfig(include_etl=False))
        docs_disabled = generator_disabled.generate_all_documents(sample_model)

        self.assertIn("README.md", docs_disabled)
        self.assertIn("tables/FactOrders.md", docs_disabled)
        self.assertNotIn("etl/Staging_Orders.md", docs_disabled)
        self.assertNotIn("## Power Query Dataflow & Expressions", docs_disabled["README.md"])

        # 3. Custom layout config including power_query tab
        cfg_custom = DocGenConfig(
            layout_config={
                "model": {
                    "tabs": [
                        {
                            "id": "tab-pq",
                            "label": "Power Query",
                            "blocks": [{"id": "pq_block", "functions": ["power_query"]}],
                        }
                    ]
                }
            }
        )
        generator_custom = MarkdownDocGenerator(config=cfg_custom)
        docs_custom = generator_custom.generate_all_documents(sample_model)
        self.assertIn("## Power Query Dataflow & Expressions", docs_custom["README.md"])
        self.assertIn("Staging_Orders", docs_custom["README.md"])

    def test_parameter_catalog_and_expression_doc_generation(self):
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.markdown.index import IndexDocBuilder
        from pbip_doc.docgen.html.index import HtmlIndexBuilder
        from pbip_doc.docgen.html.expression import HtmlExpressionBuilder

        param_expr = {
            "query_name": "ApiServiceUrl",
            "is_staging": False,
            "expression_kind": "parameter",
            "full_m_expression": '"https://api.contoso.com" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]',
            "steps": [],
            "direct_dependencies": [],
            "all_upstream_queries": [],
            "downstream_queries": [],
            "downstream_tables": ["FactOrders"],
            "root_sources": [],
            "parameter_value": "https://api.contoso.com",
            "parameter_type": "Text",
            "parameter_required": True,
        }

        full_model = {
            "model_name": "ParamModel",
            "source_format": "TMDL",
            "tables": [{"name": "FactOrders", "columns": [], "measures": []}],
            "measures": [],
            "expressions": [param_expr],
            "data_sources_summary": [
                {
                    "source_type": "ODATA",
                    "connection_string": "ApiServiceUrl",
                    "server": None,
                    "database": None,
                }
            ],
        }

        # 1. Expression Markdown
        exp_builder = ExpressionDocBuilder(param_expr, full_model, project_name="ParamModel")
        exp_md = exp_builder.build_markdown()
        self.assertIn("expression_type: PARAMETER", exp_md)
        self.assertIn('parameter_value: "https://api.contoso.com"', exp_md)
        self.assertIn("**Role**: `Query Parameter M`", exp_md)
        self.assertIn("**Current Value**: `https://api.contoso.com`", exp_md)

        # 2. Index Markdown (Decoupled by default: no parameter chapter in overview; parameter linked in sources table)
        from pbip_doc.docgen.config import DocGenConfig
        cfg_chapter = DocGenConfig()
        idx_builder = IndexDocBuilder(full_model, cfg_chapter, project_name="ParamModel")
        idx_md = idx_builder.build_markdown()
        self.assertNotIn("### Query Parameters M (1)", idx_md)
        self.assertIn("[`ApiServiceUrl`](etl/ApiServiceUrl.md)", idx_md)

        # Verify markdown engine still supports power_query / parameters when configured in layout
        cfg_custom_md = DocGenConfig(
            layout_config={
                "model": {
                    "tabs": [
                        {
                            "id": "tab-params",
                            "label": "Parameters & Config",
                            "blocks": [{"id": "p_block", "functions": ["power_query"]}],
                        }
                    ]
                }
            },
        )
        idx_md_custom = IndexDocBuilder(full_model, cfg_custom_md, project_name="ParamModel").build_markdown()
        self.assertIn("### Query Parameters M (1)", idx_md_custom)
        self.assertIn("`ApiServiceUrl`", idx_md_custom)
        self.assertIn("`https://api.contoso.com`", idx_md_custom)
        self.assertIn("[`ApiServiceUrl`](etl/ApiServiceUrl.md)", idx_md_custom)

        # 3. HTML Index (Decoupled by default; supported via layout_config)
        html_idx_builder = HtmlIndexBuilder(full_model, cfg_chapter, project_name="ParamModel")
        html_idx = html_idx_builder.build_content()
        self.assertNotIn("Query Parameters M (1)", html_idx)

        # Verify engine still supports power_query when configured in layout
        cfg_custom = DocGenConfig(
            layout_config={
                "model": {
                    "tabs": [
                        {
                            "id": "tab-params",
                            "label": "Parameters & Config",
                            "blocks": [{"id": "p_block", "functions": ["power_query"]}],
                        }
                    ]
                }
            },
        )
        html_idx_custom = HtmlIndexBuilder(full_model, cfg_custom, project_name="ParamModel").build_content()
        self.assertIn("Query Parameters M (1)", html_idx_custom)
        self.assertIn("ApiServiceUrl", html_idx_custom)
        self.assertIn("https://api.contoso.com", html_idx_custom)

        # 4. HTML Expression Detail
        html_exp_builder = HtmlExpressionBuilder(param_expr, full_model, cfg_chapter, project_name="ParamModel")
        html_exp = html_exp_builder.build_content()
        self.assertIn("Parameter", html_exp)
        self.assertIn("https://api.contoso.com", html_exp)


class TestInheritedEntitiesAndExternalMeasures(unittest.TestCase):
    def test_parse_entity_partition_and_external_measure_tmdl(self):
        parser = PBIPParser()
        tmdl_content = """table Customer
    lineageTag: cust-lineage-123

    partition Customer = entity
        mode: directQuery
        source
            entityName: DimCustomer
            expressionSource: DatabaseQuery

    column CustomerID
        dataType: int64

    column CustomerName
        dataType: string

    measure 'Total Sales' = EXTERNALMEASURE("Total Sales", DOUBLE, "DatabaseQuery")
        formatString: $#,0.00
        lineageTag: meas-ext-1

    measure 'Local KPI' = [Total Sales] * 1.1
        formatString: $#,0.00
        lineageTag: meas-local-2
"""
        table_def, measures, m_code = parser._parse_single_table_tmdl(tmdl_content, "Customer")

        # Table assertions
        self.assertTrue(table_def.is_inherited)
        self.assertTrue(table_def.out_of_scope)
        self.assertEqual(table_def.source_type, "InheritedEntity")
        self.assertEqual(table_def.inherited_entity_name, "DimCustomer")
        self.assertEqual(table_def.inherited_expression_source, "DatabaseQuery")
        self.assertEqual(len(table_def.columns), 2)

        # Measures assertions
        self.assertEqual(len(measures), 2)
        ext_m = next(m for m in measures if m.name == "Total Sales")
        self.assertTrue(ext_m.is_inherited)
        self.assertTrue(ext_m.is_external_measure)
        self.assertTrue(ext_m.out_of_scope)

        local_m = next(m for m in measures if m.name == "Local KPI")
        self.assertFalse(local_m.is_inherited)
        self.assertFalse(local_m.is_external_measure)
        self.assertFalse(local_m.out_of_scope)

    def test_docgen_skips_inherited_entities_when_flag_false(self):
        sample_model = {
            "model_name": "CompositeReportModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "Customer",
                    "role": "DIMENSION",
                    "is_inherited": True,
                    "out_of_scope": True,
                    "inherited_entity_name": "DimCustomer",
                    "inherited_expression_source": "DatabaseQuery",
                    "source_type": "InheritedEntity",
                    "columns": [{"name": "CustomerID", "data_type": "int64"}],
                    "classification_reasoning": {"confidence_score": 1.0},
                },
                {
                    "name": "LocalTargets",
                    "role": "FACT",
                    "is_inherited": False,
                    "out_of_scope": False,
                    "columns": [{"name": "TargetID", "data_type": "int64"}],
                    "connected_dimensions": ["Customer"],
                    "classification_reasoning": {"confidence_score": 1.0},
                }
            ],
            "measures": [
                {
                    "name": "Total Sales",
                    "table": "Customer",
                    "dax_expression": 'EXTERNALMEASURE("Total Sales", DOUBLE, "DatabaseQuery")',
                    "is_inherited": True,
                    "is_external_measure": True,
                    "out_of_scope": True,
                    "calculation_depth": 0,
                },
                {
                    "name": "Local Stretch KPI",
                    "table": "Customer",
                    "dax_expression": "[Total Sales] * 1.2",
                    "is_inherited": False,
                    "is_external_measure": False,
                    "out_of_scope": False,
                    "calculation_depth": 1,
                    "direct_measure_dependencies": ["Total Sales"],
                    "all_upstream_measures": ["Total Sales"],
                }
            ],
            "relationships": [],
        }

        # Test default configuration: include_inherited_entities = False
        config = DocGenConfig(include_inherited_entities=False)
        generator = MarkdownDocGenerator(config=config)
        docs = generator.generate_all_documents(sample_model)

        # 1. Local files generated, inherited standalone files skipped
        self.assertIn("README.md", docs)
        self.assertIn("tables/LocalTargets.md", docs)
        self.assertNotIn("tables/Customer.md", docs)
        self.assertNotIn("measures/Customer/Total_Sales.md", docs)
        self.assertIn("measures/Customer/Local_Stretch_KPI.md", docs)

        # 2. In index, inherited table and external measure are indexed without dead links
        index_md = docs["README.md"]
        self.assertIn("`Customer`", index_md)
        self.assertIn("— *(Inherited Entity)*", index_md)
        self.assertIn("📦 Inherited", index_md)
        self.assertIn("[`LocalTargets`](tables/LocalTargets.md)", index_md)
        self.assertIn("`[Total Sales]`", index_md)
        self.assertIn("— *(External Measure)*", index_md)
        self.assertIn("measures/Customer/Local_Stretch_KPI.md", index_md)

        # 3. In local measure doc, reference to external measure is formatted without dead link
        kpi_md = docs["measures/Customer/Local_Stretch_KPI.md"]
        self.assertIn("`[Total Sales]` *(External Measure)*", kpi_md)
        self.assertIn("`Customer` *(Inherited Entity)*", kpi_md)

        # 4. In local table doc, reference to inherited dimension is formatted without dead link
        target_md = docs["tables/LocalTargets.md"]
        self.assertIn("`Customer` *(Inherited Entity)*", target_md)

    def test_docgen_publishes_inherited_entities_when_flag_true(self):
        sample_model = {
            "model_name": "CompositeReportModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "Customer",
                    "role": "DIMENSION",
                    "is_inherited": True,
                    "out_of_scope": True,
                    "inherited_entity_name": "DimCustomer",
                    "source_type": "InheritedEntity",
                    "columns": [{"name": "CustomerID", "data_type": "int64"}],
                    "classification_reasoning": {"confidence_score": 1.0},
                }
            ],
            "measures": [
                {
                    "name": "Total Sales",
                    "table": "Customer",
                    "dax_expression": 'EXTERNALMEASURE("Total Sales", DOUBLE, "DatabaseQuery")',
                    "is_inherited": True,
                    "is_external_measure": True,
                    "out_of_scope": True,
                    "calculation_depth": 0,
                }
            ],
            "relationships": [],
        }

        # Test with include_inherited_entities = True
        config = DocGenConfig(include_inherited_entities=True)
        generator = MarkdownDocGenerator(config=config)
        docs = generator.generate_all_documents(sample_model)

        self.assertIn("tables/Customer.md", docs)
        self.assertIn("measures/Customer/Total_Sales.md", docs)

    def test_cli_config_and_parser_out_of_scope_flag(self):
        from pbip_doc.cli import _load_cli_config
        import argparse

        # Default args without --include-inherited-entities
        parser = argparse.ArgumentParser()
        parser.add_argument("--include-inherited-entities", action="store_true")
        args_default = parser.parse_args([])
        cfg_default = _load_cli_config(args_default, "dummy_path")
        self.assertFalse(cfg_default.include_inherited_entities)

        # Args with --include-inherited-entities
        args_with_flag = parser.parse_args(["--include-inherited-entities"])
        cfg_enabled = _load_cli_config(args_with_flag, "dummy_path")
        self.assertTrue(cfg_enabled.include_inherited_entities)

        # Verify parser sets out_of_scope on model based on config
        bim_sample = {
            "model": {
                "tables": [
                    {
                        "name": "ExtTable",
                        "partitions": [{"name": "p1", "source": {"type": "entity", "entityName": "RemoteTable"}}],
                        "measures": [
                            {"name": "ExtM", "expression": "EXTERNALMEASURE(\"ExtM\", DOUBLE, \"src\")"}
                        ]
                    }
                ]
            }
        }
        # Default parser (include_inherited_entities=False)
        p_def = PBIPParser(config=cfg_default)
        m_def = p_def.parse_bim_dict(bim_sample)
        self.assertTrue(m_def.tables[0].is_inherited)
        self.assertTrue(m_def.tables[0].out_of_scope)
        self.assertTrue(m_def.measures[0].is_inherited)
        self.assertTrue(m_def.measures[0].out_of_scope)

        # Parser with include_inherited_entities=True
        p_inc = PBIPParser(config=cfg_enabled)
        m_inc = p_inc.parse_bim_dict(bim_sample)
        self.assertTrue(m_inc.tables[0].is_inherited)
        self.assertFalse(m_inc.tables[0].out_of_scope)
        self.assertTrue(m_inc.measures[0].is_inherited)
        self.assertFalse(m_inc.measures[0].out_of_scope)

    def test_config_overrides_coercion_and_set(self):
        cfg = DocGenConfig()
        # Test apply_overrides with string boolean, int, and list coercion
        cfg.apply_overrides({
            "include_yaml_frontmatter": "false",
            "exclude_auto_date_tables": "0",
            "include_inherited_entities": "true",
            "excluded_tables": "TableA, TableB",
            "output_dir": "custom_docs",
        })
        self.assertFalse(cfg.include_yaml_frontmatter)
        self.assertFalse(cfg.exclude_auto_date_tables)
        self.assertTrue(cfg.include_inherited_entities)
        self.assertEqual(cfg.excluded_tables, ["TableA", "TableB"])
        self.assertEqual(cfg.output_dir, "custom_docs")

        # Test parse_set_arg
        k, v = DocGenConfig.parse_set_arg("include_etl=false")
        self.assertEqual(k, "include_etl")
        self.assertEqual(v, "false")

        # Test template dict and descriptions
        tmpl = DocGenConfig.get_template_dict()
        self.assertIn("include_yaml_frontmatter", tmpl)
        self.assertIn("$schema", tmpl)
        descs = DocGenConfig.get_descriptions()
        self.assertIn("include_yaml_frontmatter", descs)

    def test_cli_load_config_with_json_and_set(self):
        from pbip_doc.cli import _load_cli_config
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument("-c", "--config")
        parser.add_argument("--set", action="append")
        parser.add_argument("--include-auto-tables", action="store_true")
        parser.add_argument("--include-inherited-entities", action="store_true")
        parser.add_argument("--exclude-tables")

        # Test --set
        args1 = parser.parse_args(["--set", "include_yaml_frontmatter=false", "--set", "output_dir=ci_docs"])
        cfg1 = _load_cli_config(args1)
        self.assertFalse(cfg1.include_yaml_frontmatter)
        self.assertEqual(cfg1.output_dir, "ci_docs")

    def test_parse_tmdl_function_with_triple_backticks(self):
        from pbip_doc.parser import PBIPParser

        tmdl_content = """
function 'Safe Divide' = ```
	(Numerator: double, Denominator: double, Alt: double = 0) =>
		DIVIDE(Numerator, Denominator, Alt)
	```
	dataType: double
	lineageTag: 489c7d05-b072-4dcf-8bb5-38fc76781234
	description: "Safely divide two numbers"
"""
        parser = PBIPParser()
        fns = parser._parse_tmdl_functions(tmdl_content)
        self.assertEqual(len(fns), 1)
        fn = fns[0]
        self.assertEqual(fn.name, "Safe Divide")
        self.assertEqual(fn.return_type, "double")
        self.assertEqual(fn.description, "Safely divide two numbers")
        self.assertEqual(fn.lineage_tag, "489c7d05-b072-4dcf-8bb5-38fc76781234")
        self.assertEqual(fn.expression, "DIVIDE(Numerator, Denominator, Alt)")
        self.assertNotIn("```", fn.expression)

        # Check parameters
        self.assertEqual(len(fn.parameters), 3)
        self.assertEqual(fn.parameters[0].name, "Numerator")
        self.assertEqual(fn.parameters[0].data_type, "double")
        self.assertFalse(fn.parameters[0].is_optional)
        self.assertIsNone(fn.parameters[0].default_value)

        self.assertEqual(fn.parameters[1].name, "Denominator")
        self.assertEqual(fn.parameters[1].data_type, "double")
        self.assertFalse(fn.parameters[1].is_optional)

        self.assertEqual(fn.parameters[2].name, "Alt")
        self.assertEqual(fn.parameters[2].data_type, "double")
        self.assertTrue(fn.parameters[2].is_optional)
        self.assertEqual(fn.parameters[2].default_value, "0")

        self.assertEqual(fn.parameters_signature, "(Numerator: double, Denominator: double, Alt: double = 0)")

    def test_parse_tmdl_function_multiline_params_dax_tag(self):
        from pbip_doc.parser import PBIPParser

        tmdl_content = """
function ComplexCalc = ```dax
	(
		ParamA: double,
		ParamB: string = "default",
		ParamC: int64 = 100
	): double =>
		ParamA * ParamC
	```
	lineageTag: tag-123
"""
        parser = PBIPParser()
        fns = parser._parse_tmdl_functions(tmdl_content)
        self.assertEqual(len(fns), 1)
        fn = fns[0]
        self.assertEqual(fn.name, "ComplexCalc")
        self.assertEqual(fn.return_type, "double")
        self.assertEqual(fn.expression, "ParamA * ParamC")
        self.assertNotIn("```", fn.expression)

        self.assertEqual(len(fn.parameters), 3)
        self.assertEqual(fn.parameters[0].name, "ParamA")
        self.assertEqual(fn.parameters[0].data_type, "double")

        self.assertEqual(fn.parameters[1].name, "ParamB")
        self.assertEqual(fn.parameters[1].data_type, "string")
        self.assertTrue(fn.parameters[1].is_optional)
        self.assertEqual(fn.parameters[1].default_value, '"default"')

        self.assertEqual(fn.parameters[2].name, "ParamC")
        self.assertEqual(fn.parameters[2].data_type, "int64")
        self.assertTrue(fn.parameters[2].is_optional)
        self.assertEqual(fn.parameters[2].default_value, "100")

        self.assertEqual(
            fn.parameters_signature,
            '(ParamA: double, ParamB: string = "default", ParamC: int64 = 100)'
        )

    def test_parse_tmdl_function_without_backticks(self):
        from pbip_doc.parser import PBIPParser

        tmdl_content = """
function SimpleAdd = (x: int64, y: int64) => x + y
	dataType: int64
"""
        parser = PBIPParser()
        fns = parser._parse_tmdl_functions(tmdl_content)
        self.assertEqual(len(fns), 1)
        fn = fns[0]
        self.assertEqual(fn.name, "SimpleAdd")
        self.assertEqual(fn.return_type, "int64")
        self.assertEqual(fn.expression, "x + y")
        self.assertEqual(len(fn.parameters), 2)
        self.assertEqual(fn.parameters[0].name, "x")
        self.assertEqual(fn.parameters[1].name, "y")
        self.assertEqual(fn.parameters_signature, "(x: int64, y: int64)")

    def test_parse_tmdl_function_with_comments_and_arrow_in_default(self):
        from pbip_doc.parser import PBIPParser

        tmdl_content = """
function LexerUdf = ```dax
\t(
\t\ta: double,
\t\t/* note with ) and => inside comment */
\t\tb: int64 = 0,
\t\tc: string = "x => y", // line comment with )
\t\td: int64 = COALESCE(1, 2)
\t): double =>
\t\t// keep body comment
\t\ta + b + d
\t```
"""
        parser = PBIPParser()
        fns = parser._parse_tmdl_functions(tmdl_content)
        self.assertEqual(len(fns), 1)
        fn = fns[0]
        self.assertEqual(fn.name, "LexerUdf")
        self.assertEqual(fn.return_type, "double")
        self.assertIn("// keep body comment", fn.expression)
        self.assertIn("a + b + d", fn.expression)

        self.assertEqual(len(fn.parameters), 4)
        self.assertEqual(fn.parameters[0].name, "a")
        self.assertEqual(fn.parameters[0].data_type, "double")
        self.assertFalse(fn.parameters[0].is_optional)

        self.assertEqual(fn.parameters[1].name, "b")
        self.assertEqual(fn.parameters[1].data_type, "int64")
        self.assertTrue(fn.parameters[1].is_optional)
        self.assertEqual(fn.parameters[1].default_value, "0")

        self.assertEqual(fn.parameters[2].name, "c")
        self.assertEqual(fn.parameters[2].data_type, "string")
        self.assertTrue(fn.parameters[2].is_optional)
        self.assertEqual(fn.parameters[2].default_value, '"x => y"')

        self.assertEqual(fn.parameters[3].name, "d")
        self.assertEqual(fn.parameters[3].data_type, "int64")
        self.assertTrue(fn.parameters[3].is_optional)
        self.assertEqual(fn.parameters[3].default_value, "COALESCE(1, 2)")


class TestCalculatedTables(unittest.TestCase):
    def test_parse_tmdl_calculated_partition_date(self):
        tmdl_content = """table LocalDateTable_28491a2e-49b9-4a92-9a09-1a051d93b0a1
\tisHidden
\tshowAsVariationsOnly
\tlineageTag: e8f9a0b1-c2d3-e4f5-a6b7-c8d9e0f1a2b3

\tcolumn Date
\t\tdataType: dateTime
\t\tisHidden
\t\tlineageTag: 11111111-2222-3333-4444-555555555555
\t\tdataCategory: PaddedDateTableDates
\t\tsummarizeBy: none
\t\tsourceColumn: [Date]

\tpartition LocalDateTable_28491a2e = calculated
\t\tmode: import
\t\tsource = Calendar(Date(2020,1,1), Date(2025,12,31))

\tannotation __PBI_LocalDateTable = true
"""
        parser = PBIPParser()
        table_def, measures, m_code = parser._parse_single_table_tmdl(
            tmdl_content, "LocalDateTable_28491a2e-49b9-4a92-9a09-1a051d93b0a1"
        )
        self.assertEqual(table_def.source_type, "CalculatedTable")
        self.assertEqual(table_def.expression, "Calendar(Date(2020,1,1), Date(2025,12,31))")
        self.assertEqual(m_code, "")

        # Test Star Schema classification recognizes formal Date Table metadata (no DAX regex heuristic)
        resolver = StarSchemaResolver([table_def], [])
        resolver.classify_tables()
        self.assertEqual(table_def.role, TableRole.DATE_DIMENSION)
        self.assertIn("Marked as Date Table in PBIP metadata (Time Intelligence enabled) - Disconnected", table_def.classification_reasoning.criteria_matched)

    def test_parse_tmdl_calculated_partition_multiline_dax(self):
        tmdl_content = """table 'Customer Summary'

\tcolumn CustomerKey
\t\tdataType: int64

\tpartition 'Customer Summary' = calculated
\t\tmode: import
\t\tsource =
\t\t\tSUMMARIZECOLUMNS(
\t\t\t\t'DimCustomer'[CustomerKey],
\t\t\t\t"TotalSales", [Total Sales],
\t\t\t\t"TotalQty", SUM('FactOrders'[Quantity])
\t\t\t)
"""
        parser = PBIPParser()
        table_def, _, _ = parser._parse_single_table_tmdl(tmdl_content, "Customer Summary")
        self.assertEqual(table_def.source_type, "CalculatedTable")
        self.assertIn("SUMMARIZECOLUMNS", table_def.expression)
        self.assertIn("'DimCustomer'[CustomerKey]", table_def.expression)

        # Test measure analyzer dependency extraction on calculated table
        dim_cust = TableDefinition(name="DimCustomer", role=TableRole.DIMENSION, classification_reasoning=TableRoleClassification(TableRole.DIMENSION, 1.0))
        dim_cust.columns = [ColumnDefinition(name="CustomerKey", data_type="int64", is_key=True)]
        fact_ord = TableDefinition(name="FactOrders", role=TableRole.FACT, classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0))
        fact_ord.columns = [ColumnDefinition(name="Quantity", data_type="int64")]

        m_sales = MeasureDefinition(name="Total Sales", table="FactOrders", dax_expression="SUM(FactOrders[Quantity])")

        analyzer = MeasureDependencyResolver(
            measures=[m_sales],
            tables=[dim_cust, fact_ord, table_def],
        )
        analyzer.analyze()

        self.assertIn("DimCustomer", table_def.referenced_tables)
        self.assertIn("FactOrders", table_def.referenced_tables)
        self.assertIn("Total Sales", table_def.referenced_measures)
        col_names = [(rc["table"], rc["column"]) for rc in table_def.referenced_columns]
        self.assertIn(("DimCustomer", "CustomerKey"), col_names)
        self.assertIn(("FactOrders", "Quantity"), col_names)

    def test_parse_bim_calculated_table_partition(self):
        bim_data = {
            "name": "TestBimModel",
            "compatibilityLevel": 1550,
            "model": {
                "culture": "en-US",
                "tables": [
                    {
                        "name": "DimDatesCalc",
                        "dataCategory": "Time",
                        "columns": [{"name": "Date", "dataType": "dateTime", "isKey": True}],
                        "partitions": [
                            {
                                "name": "DimDatesCalc-Partition",
                                "mode": "import",
                                "source": {
                                    "type": "calculated",
                                    "expression": [
                                        "CALENDARAUTO()"
                                    ]
                                }
                            }
                        ]
                    }
                ],
                "relationships": []
            }
        }
        parser = PBIPParser()
        model = parser.parse_bim_dict(bim_data)
        self.assertEqual(len(model.tables), 1)
        tbl = model.tables[0]
        self.assertEqual(tbl.name, "DimDatesCalc")
        self.assertEqual(tbl.source_type, "CalculatedTable")
        self.assertEqual(tbl.expression, "CALENDARAUTO()")
        self.assertEqual(tbl.role, TableRole.DATE_DIMENSION)

    def test_calculated_table_markdown_documentation(self):
        sample_model = {
            "model_name": "TestCalcModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "DimDate",
                    "role": "DATE_DIMENSION",
                    "source_type": "CalculatedTable",
                    "expression": "CALENDAR(DATE(2020, 1, 1), DATE(2025, 12, 31))",
                    "referenced_tables": [],
                    "referenced_columns": [],
                    "referenced_measures": [],
                    "columns": [
                        {"name": "Date", "data_type": "dateTime", "is_key": True},
                    ],
                    "connected_dimensions": [],
                    "connected_facts": [],
                    "reachable_lookup_tables": [],
                    "root_data_sources": [],
                    "upstream_queries_chain": [],
                    "classification_reasoning": {
                        "confidence_score": 0.95,
                        "criteria_matched": ["DAX Date table generator: CALENDAR / CALENDARAUTO"]
                    }
                }
            ],
            "measures": [],
            "relationships": [],
            "data_sources_summary": [],
        }

        generator = MarkdownDocGenerator()
        docs = generator.generate_all_documents(sample_model)

        # 1. Index contains DAX Calc badge and notice
        self.assertIn("README.md", docs)
        index_doc = docs["README.md"]
        self.assertIn("🧮 DAX Calc", index_doc)
        self.assertIn("Calculated Tables", index_doc)

        # 2. Table doc contains DAX Table Expression chapter & banner
        self.assertIn("tables/DimDate.md", docs)
        tbl_doc = docs["tables/DimDate.md"]
        self.assertIn("source_type: CalculatedTable", tbl_doc)
        self.assertIn("🧮 **DAX Calculated Table**", tbl_doc)
        self.assertIn("## DAX Table Expression", tbl_doc)
        self.assertIn("```dax", tbl_doc)
        self.assertIn("'DimDate' =", tbl_doc)
        self.assertIn("CALENDAR ( DATE ( 2020, 1, 1 ), DATE ( 2025, 12, 31 ) )", tbl_doc)
        self.assertIn("In-Memory Calculated Table", tbl_doc)

    def test_parse_tmdl_calculated_partition_with_triple_backticks(self):
        """Verifies that triple backticks enclosing TMDL calculated table expressions are stripped cleanly."""
        tmdl_content = """table 'Date Table'
\tdescription: ```
\tCalendar table generated dynamically
\t```

\tcolumn Date
\t\tdataType: dateTime
\t\tdescription: "Calendar date"

\tpartition 'Date Table' = calculated
\t\tmode: import
\t\tsource = ```
\t\t\t\tVAR StartDate = DATE(2020, 1, 1)
\t\t\t\tVAR EndDate = DATE(2025, 12, 31)
\t\t\t\tRETURN
\t\t\t\t    CALENDAR(StartDate, EndDate)
\t\t\t\t```

\t\tannotation SummarizationSetBy = Automatic
"""
        parser = PBIPParser()
        table_def, _, _ = parser._parse_single_table_tmdl(tmdl_content, "Date Table")
        self.assertEqual(table_def.source_type, "CalculatedTable")
        self.assertNotIn("```", table_def.expression)
        self.assertTrue(table_def.expression.startswith("VAR StartDate ="))
        self.assertIn("CALENDAR(StartDate, EndDate)", table_def.expression)
        self.assertEqual(table_def.description, "Calendar table generated dynamically")
        self.assertEqual(table_def.columns[0].description, "Calendar date")

        # Test TableDocBuilder output does not contain broken code blocks
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        from pbip_doc.docgen.config import DocGenConfig

        tbl_data = {
            "name": table_def.name,
            "role": "DATE_DIMENSION",
            "source_type": table_def.source_type,
            "expression": table_def.expression,
            "columns": [{"name": "Date", "data_type": "dateTime", "description": "Calendar date"}],
            "measures": [],
            "connected_facts": [],
            "connected_dimensions": [],
            "active_relationships": [],
        }
        cfg_rag_tbl = DocGenConfig(
            layout_config={
                "table": {
                    "tabs": [
                        {
                            "id": "tab-rag",
                            "label": "RAG",
                            "blocks": [{"id": "rag_block", "functions": ["rag"]}],
                        }
                    ]
                }
            }
        )
        md = TableDocBuilder(tbl_data, {"tables": [tbl_data], "measures": []}, cfg_rag_tbl).build_markdown()
        self.assertNotIn("- **DAX Table Definition**:", md)
        self.assertIn("- **Computation Type**: In-memory DAX Calculated Table", md)



class TestTopologicalKeyResolution(unittest.TestCase):
    def test_topological_key_resolution_italian_and_erp_naming(self):
        """
        Verify that non-standard column names (e.g. Italian or ERP codes) participating
        in relationships are correctly identified as keys topologically and not as metrics.
        """
        col_codice_fact = ColumnDefinition(name="CodiceCliente", data_type="int64")
        col_importo = ColumnDefinition(name="ImportoVendita", data_type="decimal")
        fact_sales = TableDefinition(
            name="FactVendite",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_codice_fact, col_importo],
        )

        col_codice_dim = ColumnDefinition(name="CodiceCliente", data_type="int64")
        col_nome = ColumnDefinition(name="RagioneSociale", data_type="string")
        dim_clienti = TableDefinition(
            name="DimClienti",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_codice_dim, col_nome],
        )

        rel = RelationshipDefinition(
            id="rel_clienti",
            from_table="FactVendite",
            from_column="CodiceCliente",
            to_table="DimClienti",
            to_column="CodiceCliente",
            cardinality="1:N",
            cross_filtering_behavior="Single",
            is_active=True,
        )

        resolver = StarSchemaResolver([fact_sales, dim_clienti], [rel])
        self.assertTrue(resolver._is_key_column(col_codice_fact, "FactVendite"))
        self.assertFalse(resolver._is_metric_column(col_codice_fact, "FactVendite"))
        self.assertTrue(resolver._is_metric_column(col_importo, "FactVendite"))

    def test_inactive_relationship_role_playing_dimension(self):
        """
        Verify that columns involved in inactive relationships (e.g. role-playing dimensions)
        are also recognized as keys and not erroneously classified as metric columns.
        """
        col_ship_date = ColumnDefinition(name="DataSpedizione", data_type="int64")
        fact_sales = TableDefinition(
            name="FactVendite",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_ship_date],
        )
        col_date = ColumnDefinition(name="Data", data_type="int64")
        dim_date = TableDefinition(
            name="DimTempo",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_date],
        )

        rel_inactive = RelationshipDefinition(
            id="rel_ship",
            from_table="FactVendite",
            from_column="DataSpedizione",
            to_table="DimTempo",
            to_column="Data",
            cardinality="1:N",
            cross_filtering_behavior="Single",
            is_active=False,
        )

        resolver = StarSchemaResolver([fact_sales, dim_date], [rel_inactive])
        self.assertTrue(resolver._is_key_column(col_ship_date, "FactVendite"))
        self.assertFalse(resolver._is_metric_column(col_ship_date, "FactVendite"))

    def test_no_tier3_suffix_guessing_on_key_columns(self):
        """
        DEV-062: Verify Tier 3 suffix/name heuristic is removed from _is_key_column.
        Columns named customer_id / TransactionID without a relationship and without is_key=True
        must NOT be classified as keys; only topological participation or explicit is_key=True counts.
        """
        col_tx = ColumnDefinition(name="TransactionID", data_type="int64")
        col_cust_id = ColumnDefinition(name="customer_id", data_type="int64")
        col_explicit_pk = ColumnDefinition(name="SurrogatePK", data_type="int64", is_key=True)
        fact_sales = TableDefinition(
            name="FactSales",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_tx, col_cust_id, col_explicit_pk],
        )

        resolver = StarSchemaResolver([fact_sales], [])
        self.assertFalse(resolver._is_key_column(col_tx, "FactSales"))
        self.assertFalse(resolver._is_key_column(col_cust_id, "FactSales"))
        self.assertTrue(resolver._is_key_column(col_explicit_pk, "FactSales"))

    def test_relationships_with_excluded_tables_kept_out_of_perimeter(self):
        """
        Verify that relationships with excluded tables (e.g. auto date tables LocalDateTable_*)
        are kept out of perimeter and do not cause datetime columns to be flagged as keys.
        """
        col_date = ColumnDefinition(name="OrderDate", data_type="dateTime")
        fact_sales = TableDefinition(
            name="FactSales",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_date],
        )
        col_auto_date = ColumnDefinition(name="Date", data_type="dateTime")
        auto_date_tbl = TableDefinition(
            name="LocalDateTable_9c1d3e5f",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_auto_date],
        )

        rel_auto = RelationshipDefinition(
            id="rel_auto",
            from_table="FactSales",
            from_column="OrderDate",
            to_table="LocalDateTable_9c1d3e5f",
            to_column="Date",
            cardinality="1:N",
            cross_filtering_behavior="Single",
            is_active=True,
        )

        resolver = StarSchemaResolver([fact_sales], [rel_auto])
        self.assertEqual(len(resolver.relationships), 0)
        self.assertEqual(len(resolver.all_relationships), 0)
        self.assertFalse(resolver._is_key_column(col_date, "FactSales"))

    def test_tables_with_out_of_scope_true_remain_in_perimeter(self):
        """
        Verify that tables with out_of_scope == True (e.g. inherited partition entities)
        are NOT excluded from the relationship perimeter and participate in topology.
        """
        col_ent_fact = ColumnDefinition(name="EntityKey", data_type="int64")
        fact = TableDefinition(
            name="FactSales",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_ent_fact],
        )
        col_ent_dim = ColumnDefinition(name="EntityKey", data_type="int64")
        dim_inherited = TableDefinition(
            name="DimInheritedEntity",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            out_of_scope=True,
            is_inherited=True,
            columns=[col_ent_dim],
        )

        rel = RelationshipDefinition(
            id="rel_entity",
            from_table="FactSales",
            from_column="EntityKey",
            to_table="DimInheritedEntity",
            to_column="EntityKey",
            cardinality="1:N",
            cross_filtering_behavior="Single",
            is_active=True,
        )

        resolver = StarSchemaResolver([fact, dim_inherited], [rel])
        self.assertEqual(len(resolver.relationships), 1)
        self.assertEqual(len(resolver.all_relationships), 1)
        self.assertTrue(resolver._is_key_column(col_ent_fact, "FactSales"))
        self.assertTrue(resolver._is_key_column(col_ent_dim, "DimInheritedEntity"))

    def test_custom_excluded_table_patterns_from_config(self):
        """
        Verify that custom patterns configured in DocGenConfig.excluded_table_patterns
        take direct effect on StarSchemaResolver relationship filtering.
        """
        col_staging = ColumnDefinition(name="CustomKey", data_type="int64")
        fact_sales = TableDefinition(
            name="FactSales",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[col_staging],
        )
        staging_tbl = TableDefinition(
            name="Staging_Orders",
            role=TableRole.UNKNOWN,
            classification_reasoning=None,
            columns=[ColumnDefinition(name="CustomKey", data_type="int64")],
        )
        rel = RelationshipDefinition(
            id="rel_staging",
            from_table="FactSales",
            from_column="CustomKey",
            to_table="Staging_Orders",
            to_column="CustomKey",
            cardinality="1:N",
            cross_filtering_behavior="Single",
            is_active=True,
        )

        cfg = DocGenConfig(excluded_table_patterns=[r"^Staging_.*"])
        resolver = StarSchemaResolver(
            [fact_sales, staging_tbl],
            [rel],
            is_table_excluded_fn=cfg.is_table_excluded,
        )
        self.assertEqual(len(resolver.relationships), 0)
        self.assertEqual(len(resolver.all_relationships), 0)
        self.assertNotIn("factsales", resolver.relationship_columns)


class TestExternalDocUrlsAndCli(unittest.TestCase):
    def test_join_doc_path(self):
        from pbip_doc.docgen.utils import join_doc_path

        # Standard web URL
        url = join_doc_path("https://sp.company.com/sites/bi", "tables", "FactOrders.md")
        self.assertEqual(url, "https://sp.company.com/sites/bi/tables/FactOrders.md")

        # Trailing / leading slashes normalized
        url = join_doc_path("https://sp.company.com/sites/bi/", "/tables/", "FactOrders.md")
        self.assertEqual(url, "https://sp.company.com/sites/bi/tables/FactOrders.md")

        # Windows path converted to forward slashes for markdown link compatibility
        win_path = join_doc_path("C:\\Docs\\BI", "tables\\FactOrders.md")
        self.assertEqual(win_path, "C:/Docs/BI/tables/FactOrders.md")

        # UNC network path
        unc_path = join_doc_path("\\\\server\\share\\docs", "tables", "FactOrders.md")
        self.assertEqual(unc_path, "//server/share/docs/tables/FactOrders.md")

        # Empty base returns clean relative path
        rel_path = join_doc_path("", "tables", "FactOrders.md")
        self.assertEqual(rel_path, "tables/FactOrders.md")

    def test_config_external_url_resolution(self):
        cfg = DocGenConfig(
            external_docs_base_url="https://sp.company.com/sites/docs",
            external_doc_paths={
                "CentralModel": "https://sp.company.com/sites/central_model",
            },
        )

        # 1. Base URL resolution
        self.assertEqual(
            cfg.resolve_external_base_url("CentralModel"),
            "https://sp.company.com/sites/central_model",
        )
        self.assertEqual(
            cfg.resolve_external_base_url("SecondaryModel"),
            "https://sp.company.com/sites/docs/SecondaryModel",
        )

        # Empty config resolves to None
        empty_cfg = DocGenConfig()
        self.assertIsNone(empty_cfg.resolve_external_base_url("CentralModel"))

        # 2. Table URL resolution (ARC-028: external models link to root URL only)
        table_inherited = {
            "name": "DimCustomer",
            "is_inherited": True,
            "inherited_expression_source": "CentralModel",
        }
        self.assertEqual(
            cfg.resolve_external_table_url(table_inherited),
            "https://sp.company.com/sites/central_model",
        )

        table_secondary = {
            "name": "DimProduct",
            "is_inherited": True,
            "inherited_expression_source": "SecondaryModel",
        }
        self.assertEqual(
            cfg.resolve_external_table_url(table_secondary),
            "https://sp.company.com/sites/docs/SecondaryModel",
        )

        # Local non-inherited table returns None
        table_local = {"name": "FactSales", "is_inherited": False}
        self.assertIsNone(cfg.resolve_external_table_url(table_local))

        # 3. Measure URL resolution (ARC-028: external models link to root URL only)
        measure_ext = {
            "name": "RemoteSales",
            "table": "DimCustomer",
            "is_external_measure": True,
            "dax_expression": 'EXTERNALMEASURE("RemoteSales", DOUBLE, "CentralModel")',
        }
        self.assertEqual(
            cfg.resolve_external_measure_url(measure_ext, [table_inherited]),
            "https://sp.company.com/sites/central_model",
        )

        # Measure where table has the expression source
        measure_ext2 = {
            "name": "ProdCount",
            "table": "DimProduct",
            "is_external_measure": True,
            "dax_expression": "",
        }
        self.assertEqual(
            cfg.resolve_external_measure_url(measure_ext2, [table_secondary]),
            "https://sp.company.com/sites/docs/SecondaryModel",
        )

        # 4. Extension parameter accepted for backward compatibility; root URL returned unchanged (ARC-028)
        self.assertEqual(
            cfg.resolve_external_table_url(table_inherited, ext=".html"),
            "https://sp.company.com/sites/central_model",
        )
        self.assertEqual(
            cfg.resolve_external_table_url(table_inherited, ext=".aspx"),
            "https://sp.company.com/sites/central_model",
        )
        self.assertEqual(
            cfg.resolve_external_measure_url(measure_ext, [table_inherited], ext=".html"),
            "https://sp.company.com/sites/central_model",
        )
        self.assertEqual(
            cfg.resolve_external_table_url_by_name("DimCustomer", "CentralModel", ext=".aspx"),
            "https://sp.company.com/sites/central_model",
        )
        self.assertEqual(
            cfg.resolve_external_measure_url_by_name("RemoteSales", "DimCustomer", "CentralModel", ext=".html"),
            "https://sp.company.com/sites/central_model",
        )

    def test_markdown_generation_with_base_doc_url(self):
        sample_model = {
            "model_name": "TestModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "FactOrders",
                    "role": "FACT",
                    "columns": [
                        {"name": "OrderID", "data_type": "int64", "is_key": True},
                        {"name": "Amount", "data_type": "decimal"},
                    ],
                    "connected_dimensions": [],
                    "reachable_lookup_tables": [],
                    "root_data_sources": [],
                    "upstream_queries_chain": [],
                }
            ],
            "measures": [
                {
                    "name": "Total Sales",
                    "table": "FactOrders",
                    "dax_expression": "SUM(FactOrders[Amount])",
                    "format_string": "$#,0.00",
                    "calculation_depth": 0,
                    "direct_measure_dependencies": [],
                    "all_upstream_measures": [],
                    "downstream_measures": [],
                    "referenced_columns": [{"table": "FactOrders", "column": "Amount"}],
                }
            ],
            "relationships": [],
            "data_sources_summary": [],
        }

        base_url = "https://docs.company.internal/teams/bi/docs"
        cfg = DocGenConfig(base_doc_url=base_url)
        generator = MarkdownDocGenerator(config=cfg)
        docs = generator.generate_all_documents(sample_model)

        index_doc = docs["README.md"]
        self.assertIn(f"[`FactOrders`]({base_url}/tables/FactOrders.md)", index_doc)
        self.assertIn(f"[`[Total Sales]`]({base_url}/measures/FactOrders/Total_Sales.md)", index_doc)

        table_doc = docs["tables/FactOrders.md"]
        self.assertIn(f"[Total Sales]({base_url}/measures/FactOrders/Total_Sales.md)", table_doc)

        measure_doc = docs["measures/FactOrders/Total_Sales.md"]
        self.assertIn(f"[FactOrders]({base_url}/tables/FactOrders.md)", measure_doc)

    def test_markdown_generation_external_table_and_measure(self):
        sample_model = {
            "model_name": "CompositeModel",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "FactSales",
                    "role": "FACT",
                    "columns": [{"name": "SalesID", "data_type": "int64"}],
                    "connected_dimensions": ["DimCustomer"],
                    "reachable_lookup_tables": [],
                    "root_data_sources": [],
                    "upstream_queries_chain": [],
                },
                {
                    "name": "DimCustomer",
                    "role": "DIMENSION",
                    "is_inherited": True,
                    "inherited_expression_source": "CentralDataModel",
                    "columns": [{"name": "CustID", "data_type": "int64"}],
                    "connected_dimensions": [],
                    "reachable_lookup_tables": [],
                    "root_data_sources": [],
                    "upstream_queries_chain": [],
                },
            ],
            "measures": [
                {
                    "name": "Margin",
                    "table": "FactSales",
                    "dax_expression": "[LocalSales] - [RemoteCost]",
                    "calculation_depth": 1,
                    "direct_measure_dependencies": ["RemoteCost"],
                    "all_upstream_measures": ["RemoteCost"],
                    "downstream_measures": [],
                    "referenced_columns": [],
                },
                {
                    "name": "RemoteCost",
                    "table": "DimCustomer",
                    "is_external_measure": True,
                    "is_inherited": True,
                    "dax_expression": 'EXTERNALMEASURE("RemoteCost", CURRENCY, "CentralDataModel")',
                    "calculation_depth": 0,
                    "direct_measure_dependencies": [],
                    "all_upstream_measures": [],
                    "downstream_measures": ["Margin"],
                    "referenced_columns": [],
                },
            ],
            "relationships": [],
            "data_sources_summary": [],
        }

        # Case 1: External doc URL configured
        cfg_with_ext = DocGenConfig(
            external_docs_base_url="https://docs.company.internal/models",
        )
        gen1 = MarkdownDocGenerator(config=cfg_with_ext)
        docs1 = gen1.generate_all_documents(sample_model)

        fact_doc1 = docs1["tables/FactSales.md"]
        # Connected dimension should now have a link to external model root URL (ARC-028)
        self.assertIn("[DimCustomer](https://docs.company.internal/models/CentralDataModel)", fact_doc1)

        margin_doc1 = docs1["measures/FactSales/Margin.md"]
        # Direct dependency RemoteCost should now have link to external model root URL (ARC-028)
        self.assertIn("[RemoteCost](https://docs.company.internal/models/CentralDataModel)", margin_doc1)

        index_doc1 = docs1["README.md"]
        self.assertIn("[`[RemoteCost]`](https://docs.company.internal/models/CentralDataModel) *(External)*", index_doc1)

        # Case 2: NO external doc URL configured -> retains current fallback message without link
        cfg_no_ext = DocGenConfig()
        gen2 = MarkdownDocGenerator(config=cfg_no_ext)
        docs2 = gen2.generate_all_documents(sample_model)

        fact_doc2 = docs2["tables/FactSales.md"]
        self.assertNotIn("https://", fact_doc2)
        self.assertIn("`DimCustomer` *(Inherited Entity)*", fact_doc2)

        margin_doc2 = docs2["measures/FactSales/Margin.md"]
        self.assertNotIn("https://", margin_doc2)
        self.assertIn("`[RemoteCost]` *(External Measure - Model: `CentralDataModel`)*", margin_doc2)

        index_doc2 = docs2["README.md"]
        self.assertIn("*(External Measure)*", index_doc2)

    def test_cli_flags_doc_urls(self):
        import argparse
        from pbip_doc.cli import _load_cli_config, _add_config_arguments

        parser = argparse.ArgumentParser()
        _add_config_arguments(parser)

        # Test CLI flags parsing
        cli_args = parser.parse_args([
            "--base-doc-url", "https://docs.company.internal/sites/bi/current_model",
            "--external-docs-base-url", "https://docs.company.internal/sites/bi/external_models",
            "--external-doc-path", "CentralDataModel=https://docs.company.internal/sites/bi/central",
            "--external-doc-path", "SalesCube=https://docs.company.internal/sites/bi/sales_cube",
        ])

        cfg = _load_cli_config(cli_args, None)
        self.assertEqual(cfg.base_doc_url, "https://docs.company.internal/sites/bi/current_model")
        self.assertEqual(cfg.external_docs_base_url, "https://docs.company.internal/sites/bi/external_models")
        self.assertEqual(cfg.external_doc_paths.get("CentralDataModel"), "https://docs.company.internal/sites/bi/central")
        self.assertEqual(cfg.external_doc_paths.get("SalesCube"), "https://docs.company.internal/sites/bi/sales_cube")

        # Test --set with base_doc_path alias
        cli_args_set = parser.parse_args([
            "--set", "base_doc_path=https://portal.company.internal/docs",
            "--set", "external_docs_base_path=https://portal.company.internal/all",
        ])
        cfg_set = _load_cli_config(cli_args_set, None)
        self.assertEqual(cfg_set.base_doc_url, "https://portal.company.internal/docs")
        self.assertEqual(cfg_set.external_docs_base_url, "https://portal.company.internal/all")

    def test_directquery_to_analysis_services_model_parsing(self):
        """Verifies that DirectQuery to AS expressions resolve true remote semantic model name and physical data source."""
        import tempfile
        import shutil

        temp_dir = tempfile.mkdtemp()
        try:
            def_dir = os.path.join(temp_dir, "definition")
            os.makedirs(os.path.join(def_dir, "tables"))

            # 1. expressions.tmdl
            with open(os.path.join(def_dir, "expressions.tmdl"), "w", encoding="utf-8") as f:
                f.write(
                    "expression 'DirectQuery to AS - AdventureWorks' = AnalysisServices.Database(\"powerbi://api.powerbi.com/v1.0/myorg/Workgroup\", \"AdventureWorks\") meta [IsParameterQuery=true]\n"
                    "\tlineageTag: 1111-2222\n"
                )

            # 2. tables/Customer.tmdl
            with open(os.path.join(def_dir, "tables", "Customer.tmdl"), "w", encoding="utf-8") as f:
                f.write(
                    "table Customer\n"
                    "\tlineageTag: 3333-4444\n\n"
                    "\tpartition Customer = entity\n"
                    "\t\tmode: directQuery\n"
                    "\t\tsource\n"
                    "\t\t\tentityName: DimCustomer\n"
                    "\t\t\texpressionSource: 'DirectQuery to AS - AdventureWorks'\n\n"
                    "\tcolumn CustomerKey\n"
                    "\t\tdataType: int64\n\n"
                    "\tmeasure 'Total Sales' = EXTERNALMEASURE(\"Total Sales\", DOUBLE, \"DirectQuery to AS - AdventureWorks\")\n"
                )

            parser = PBIPParser()
            model = parser.parse(temp_dir)

            # Verify table resolution
            self.assertEqual(len(model.tables), 1)
            tbl = model.tables[0]
            self.assertTrue(tbl.is_inherited)
            self.assertEqual(tbl.inherited_expression_source, "DirectQuery to AS - AdventureWorks")
            self.assertEqual(tbl.inherited_entity_name, "DimCustomer")
            self.assertEqual(tbl.inherited_model_name, "AdventureWorks")

            # Verify root physical data sources on table
            self.assertEqual(len(tbl.root_data_sources), 1)
            src = tbl.root_data_sources[0]
            self.assertEqual(src.source_type, "POWERBI_SEMANTIC_MODEL")
            self.assertEqual(src.server, "powerbi://api.powerbi.com/v1.0/myorg/Workgroup")
            self.assertEqual(src.database, "AdventureWorks")

            # Verify measure resolution
            self.assertEqual(len(model.measures), 1)
            meas = model.measures[0]
            self.assertTrue(meas.is_inherited)
            self.assertTrue(meas.is_external_measure)
            self.assertEqual(meas.inherited_model_name, "AdventureWorks")

            # Verify physical data sources summary at model scope
            self.assertTrue(len(model.data_sources_summary) >= 1)
            sum_src = next(s for s in model.data_sources_summary if s.database == "AdventureWorks")
            self.assertEqual(sum_src.source_type, "POWERBI_SEMANTIC_MODEL")
            self.assertEqual(sum_src.server, "powerbi://api.powerbi.com/v1.0/myorg/Workgroup")

            # Verify Markdown Generation & Absolute Links
            cfg = DocGenConfig(
                external_docs_base_url="https://docs.company.internal/bi/models",
            )
            gen = MarkdownDocGenerator(config=cfg)
            docs = gen.generate_all_documents(model.to_dict())

            index_md = next(v for k, v in docs.items() if "/" not in k and "\\" not in k and k.endswith(".md"))
            # 1. Physical data sources section in master index (upstream external model links to root URL)
            self.assertIn("## Detected Physical Data Sources", index_md)
            self.assertIn("`POWERBI_SEMANTIC_MODEL`", index_md)
            self.assertIn("`powerbi://api.powerbi.com/v1.0/myorg/Workgroup`", index_md)
            self.assertIn("[**AdventureWorks**](https://docs.company.internal/bi/models/AdventureWorks)", index_md)

            # 2. External link to table points to AdventureWorks root URL (ARC-028), NOT DirectQuery to AS - AdventureWorks
            self.assertIn(
                "[`Customer`](https://docs.company.internal/bi/models/AdventureWorks) *(External)*",
                index_md,
            )
            self.assertNotIn("DirectQuery to AS - AdventureWorks", index_md)
            self.assertNotIn("/tables/DimCustomer.md", index_md)

            # 3. External link to measure points to AdventureWorks root URL (ARC-028)
            self.assertIn(
                "[`[Total Sales]`](https://docs.company.internal/bi/models/AdventureWorks) *(External)*",
                index_md,
            )
            self.assertNotIn("/measures/DimCustomer/", index_md)

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_directquery_to_as_ssas_and_databases_navigation(self):
        """Verifies SSAS localhost connections and AnalysisServices.Databases navigation parsing."""
        m_ssas = 'Source = AnalysisServices.Database("localhost:50000", "LocalCube")'
        resolver = MLineageResolver({"SSASQuery": {"m_code": m_ssas, "is_staging": True}})
        sources = resolver.get_all_root_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0].source_type, "ANALYSIS_SERVICES")
        self.assertEqual(sources[0].server, "localhost:50000")
        self.assertEqual(sources[0].database, "LocalCube")

        m_nav = 'Source = AnalysisServices.Databases("powerbi://api.powerbi.com/v1.0/myorg/Workspace"){[Name="FinanceModel"]}[Data]'
        resolver2 = MLineageResolver({"NavQuery": {"m_code": m_nav, "is_staging": True}})
        sources2 = resolver2.get_all_root_sources()
        self.assertEqual(len(sources2), 1)
        self.assertEqual(sources2[0].source_type, "POWERBI_SEMANTIC_MODEL")
        self.assertEqual(sources2[0].server, "powerbi://api.powerbi.com/v1.0/myorg/Workspace")
        self.assertEqual(sources2[0].database, "FinanceModel")

    def test_directquery_to_as_fallback_without_expression_code(self):
        """Verifies that when M code is omitted, DirectQuery to AS - ModelName still extracts ModelName cleanly."""
        sample_model = {
            "model_name": "ThinReport",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "DimStore",
                    "role": "DIMENSION",
                    "is_inherited": True,
                    "inherited_expression_source": "DirectQuery to AS - RetailAnalytics",
                    "inherited_entity_name": "Store",
                    "columns": [{"name": "StoreID", "data_type": "int64"}],
                }
            ],
            "measures": [
                {
                    "name": "StoreCount",
                    "table": "DimStore",
                    "is_external_measure": True,
                    "is_inherited": True,
                    "dax_expression": 'EXTERNALMEASURE("StoreCount", INTEGER, "DirectQuery to AS - RetailAnalytics")',
                }
            ],
            "relationships": [],
            "data_sources_summary": [],
        }

        cfg = DocGenConfig(external_docs_base_url="https://docs.company.internal/bi/models")
        tbl_url = cfg.resolve_external_table_url(sample_model["tables"][0])
        self.assertEqual(
            tbl_url,
            "https://docs.company.internal/bi/models/RetailAnalytics",
        )

        meas_url = cfg.resolve_external_measure_url(sample_model["measures"][0], sample_model["tables"])
        self.assertEqual(
            meas_url,
            "https://docs.company.internal/bi/models/RetailAnalytics",
        )


class TestPBIPProjectFrontmatter(unittest.TestCase):
    def test_clean_project_name_utility(self):
        from pbip_doc.docgen.utils import clean_project_name
        self.assertEqual(clean_project_name("RetailAnalytics.SemanticModel"), "RetailAnalytics")
        self.assertEqual(clean_project_name("SalesDashboard.Report"), "SalesDashboard")
        self.assertEqual(clean_project_name("FinancialReport.pbip"), "FinancialReport")
        self.assertEqual(clean_project_name("CoreModel"), "CoreModel")
        self.assertEqual(clean_project_name(""), "PBIP")
        self.assertEqual(clean_project_name(None), "PBIP")

    def test_explicit_project_name_in_frontmatters(self):
        sample_model = {
            "model_name": "FallbackModelName",
            "source_format": "TMDL",
            "tables": [
                {
                    "name": "DimStore",
                    "role": "DIMENSION",
                    "columns": [{"name": "StoreID", "data_type": "int64"}],
                }
            ],
            "measures": [
                {
                    "name": "StoreCount",
                    "table": "DimStore",
                    "dax_expression": "COUNTROWS(DimStore)",
                    "calculation_depth": 0,
                }
            ],
            "functions": [
                {
                    "name": "fx_FormatCurrency",
                    "expression": "FORMAT(val, '$#,##0')",
                    "parameters": [{"name": "val", "data_type": "DOUBLE"}],
                }
            ],
            "expressions": [
                {
                    "query_name": "Staging_Store",
                    "is_staging": True,
                    "full_m_expression": "let Source = 1 in Source",
                    "steps": [],
                }
            ],
        }

        cfg = DocGenConfig(project_name="Enterprise_ERP_BI")
        generator = MarkdownDocGenerator(cfg)
        docs = generator.generate_all_documents(sample_model)

        self.assertIn("README.md", docs)
        self.assertIn("tables/DimStore.md", docs)
        self.assertIn("measures/DimStore/StoreCount.md", docs)
        self.assertIn("functions/fx_FormatCurrency.md", docs)
        self.assertIn("etl/Staging_Store.md", docs)

        self.assertIn("pbip_project: Enterprise_ERP_BI", docs["README.md"])
        self.assertIn("pbip_project: Enterprise_ERP_BI", docs["tables/DimStore.md"])
        self.assertIn("pbip_project: Enterprise_ERP_BI", docs["measures/DimStore/StoreCount.md"])
        self.assertIn("pbip_project: Enterprise_ERP_BI", docs["functions/fx_FormatCurrency.md"])
        self.assertIn("pbip_project: Enterprise_ERP_BI", docs["etl/Staging_Store.md"])


class TestIndexDocumentationReachability(unittest.TestCase):
    """
    Verifies that from the master INDEX.md, every generated lower-level markdown document
    (tables, measures, functions, expressions, report visuals/pages) is directly reachable via Markdown link.
    """

    def _build_full_synthetic_model(self):
        model_data = {
            "model_name": "ReachabilityModel",
            "source_format": "TMDL",
            "compatibility_level": 1600,
            "culture": "en-US",
            "tables": [
                {
                    "name": "FactInternetSales",
                    "role": "FACT",
                    "columns": [{"name": "SalesOrderNumber", "data_type": "string", "is_key": True}],
                    "source_type": "M_Partition",
                },
                {
                    "name": "DimCustomer",
                    "role": "DIMENSION",
                    "columns": [{"name": "CustomerKey", "data_type": "int64", "is_key": True}],
                    "source_type": "M_Partition",
                },
                {
                    "name": "DimDate",
                    "role": "DATE_DIMENSION",
                    "columns": [{"name": "DateKey", "data_type": "int64"}],
                    "source_type": "CalculatedTable",
                },
                {
                    "name": "LocalDateTable_excluded",
                    "role": "DATE_DIMENSION",
                    "columns": [{"name": "Date", "data_type": "datetime"}],
                    "source_type": "CalculatedTable",
                },
                {
                    "name": "InheritedExternalTable",
                    "role": "DIMENSION",
                    "is_inherited": True,
                    "columns": [],
                },
            ],
            "measures": [
                {
                    "name": "Total Sales",
                    "table": "FactInternetSales",
                    "dax_expression": "SUM(FactInternetSales[SalesAmount])",
                    "calculation_depth": 0,
                    "direct_measure_dependencies": [],
                },
                {
                    "name": "Total Margin",
                    "table": "FactInternetSales",
                    "dax_expression": "[Total Sales] - [Total Product Cost]",
                    "calculation_depth": 1,
                    "direct_measure_dependencies": ["Total Sales"],
                },
                {
                    "name": "Customer Count",
                    "table": "DimCustomer",
                    "dax_expression": "DISTINCTCOUNT(DimCustomer[CustomerKey])",
                    "calculation_depth": 0,
                },
                {
                    "name": "External Measure Example",
                    "table": "FactInternetSales",
                    "is_external_measure": True,
                },
            ],
            "functions": [
                {
                    "name": "fx_FormatCurrency",
                    "return_type": "String",
                    "parameters_signature": "(val: Currency)",
                    "downstream_measures": ["Total Sales"],
                }
            ],
            "expressions": [
                {
                    "query_name": "Staging_Sales_Raw",
                    "full_m_expression": "let Source = Csv.Document(...) in Source",
                    "downstream_tables": ["FactInternetSales"],
                    "root_sources": [{"source_type": "FILE"}],
                },
                {
                    "query_name": "Inline_TaxRates",
                    "is_inline_table": True,
                    "full_m_expression": "#table(...)",
                    "inline_table_columns": ["State", "Rate"],
                    "inline_table_rows": [["CA", "0.08"]],
                },
            ],
            "data_sources_summary": [{"source_type": "SQL_SERVER", "connection_string": "sql.corp.internal"}],
        }

        report_model = PBIPReportModel(
            report_name="SalesOverviewReport",
            format="PBIR",
            source_path="mock/path",
            pages=[
                PageDefinition(
                    page_id="page_1",
                    display_name="Executive Summary",
                    page_number=1,
                    width=1920,
                    height=1080,
                    visuals=[
                        VisualDefinition(
                            visual_id="v1",
                            title="Sales Trend",
                            visual_type="lineChart",
                            calculation_context=CalculationContext(
                                evaluated_metrics=[
                                    EvaluatedMetric(
                                        table="FactInternetSales",
                                        field="Total Sales",
                                        field_type="MEASURE",
                                        role="Y",
                                        model_key="FactInternetSales[Total Sales]",
                                    )
                                ]
                            ),
                        )
                    ],
                ),
                PageDefinition(
                    page_id="page_2",
                    display_name="Customer Analytics",
                    page_number=2,
                    is_hidden=True,
                    visuals=[],
                ),
            ],
        )

        return model_data, report_model

    def _assert_transitive_reachability(self, docs: Dict[str, str], index_name: str, msg_prefix: str = ""):
        """
        Performs Graph Traversal (BFS) starting from index_name to verify that EVERY generated
        Markdown document in docs is transitively reachable via Markdown links.
        """
        import posixpath
        self.assertIn(index_name, docs)

        visited = {index_name}
        queue = [index_name]

        while queue:
            curr_doc = queue.pop(0)
            content = docs.get(curr_doc, "")
            raw_links = re.findall(r'\[.*?\]\(([^)]+)\)', content)
            curr_dir = posixpath.dirname(curr_doc)

            for raw_link in raw_links:
                link_clean = raw_link.strip()
                if link_clean.startswith(("http://", "https://", "mailto:", "ftp:")):
                    continue
                target = link_clean.split("#")[0].split("?")[0].strip()
                if not target:
                    continue
                resolved = posixpath.normpath(posixpath.join(curr_dir, target)).replace("\\", "/")
                if resolved.startswith("./"):
                    resolved = resolved[2:]
                if resolved in docs and resolved.endswith(".md"):
                    if resolved not in visited:
                        visited.add(resolved)
                        queue.append(resolved)

        all_md_docs = {k for k in docs.keys() if k.endswith(".md")}
        unreachable = sorted(all_md_docs - visited)
        prefix = f"{msg_prefix}: " if msg_prefix else ""
        self.assertEqual(
            unreachable,
            [],
            f"{prefix}The following generated markdown documents are not reachable transitively from {index_name}: {unreachable}",
        )

    def test_all_generated_markdown_reachable_from_index_default_config(self):
        """Verify that every single generated markdown file is transitively linked from <project_name>.md with default config."""
        model_data, report = self._build_full_synthetic_model()
        cfg_reach = DocGenConfig()
        gen = MarkdownDocGenerator(cfg_reach)
        gen._resolve_report = lambda m: report

        docs = gen.generate_all_documents(model_data)

        index_name = "README.md"
        self._assert_transitive_reachability(
            docs,
            index_name,
            msg_prefix=f"Default config reachability from {index_name}",
        )

        # Also verify reachability with layout configured to include power_query
        cfg_etl = DocGenConfig(
            layout_config={
                "model": {
                    "tabs": [
                        {
                            "id": "tab-all",
                            "label": "Model",
                            "blocks": [
                                {
                                    "id": "b_all",
                                    "functions": [
                                        "description",
                                        "physical_data_sources",
                                        "published_tables",
                                        "star_schema_diagram",
                                        "udf_functions",
                                        "measures",
                                        "power_query",
                                        "reports",
                                        "details",
                                    ],
                                }
                            ],
                        }
                    ]
                }
            },
        )
        gen_etl = MarkdownDocGenerator(cfg_etl)
        gen_etl._resolve_report = lambda m: report
        docs_etl = gen_etl.generate_all_documents(model_data)
        self._assert_transitive_reachability(
            docs_etl,
            index_name,
            msg_prefix=f"Custom layout with power_query reachability from {index_name}",
        )

    def test_canonical_subdirectories_immutable_and_legacy_cli_flags_removed(self):
        """Canonical subdirectories are exposed via read-only clean_* properties and legacy CLI/config overrides are removed."""
        from pbip_doc.docgen.config import (
            CANONICAL_TABLES_SUBDIR,
            CANONICAL_MEASURES_SUBDIR,
            CANONICAL_FUNCTIONS_SUBDIR,
            CANONICAL_EXPRESSIONS_SUBDIR,
            CANONICAL_VISUALS_SUBDIR,
            CANONICAL_DIAGRAMS_SUBDIR,
            CANONICAL_ASSETS_SUBDIR,
        )
        from pbip_doc.cli import build_parser

        self.assertEqual(CANONICAL_TABLES_SUBDIR, "tables")
        self.assertEqual(CANONICAL_MEASURES_SUBDIR, "measures")
        self.assertEqual(CANONICAL_FUNCTIONS_SUBDIR, "functions")
        self.assertEqual(CANONICAL_EXPRESSIONS_SUBDIR, "etl")
        self.assertEqual(CANONICAL_VISUALS_SUBDIR, "visuals")
        self.assertEqual(CANONICAL_DIAGRAMS_SUBDIR, "diagrams")
        self.assertEqual(CANONICAL_ASSETS_SUBDIR, "assets")

        cfg = DocGenConfig()
        self.assertEqual(cfg.clean_tables_subdir, "tables")
        self.assertEqual(cfg.clean_measures_subdir, "measures")
        self.assertEqual(cfg.clean_functions_subdir, "functions")
        self.assertEqual(cfg.clean_expressions_subdir, "etl")
        self.assertEqual(cfg.clean_visuals_subdir, "visuals")
        self.assertEqual(cfg.clean_diagrams_subdir, "diagrams")
        self.assertEqual(cfg.clean_assets_subdir, "assets")

        removed_fields = (
            "tables_subdir",
            "measures_subdir",
            "functions_subdir",
            "expressions_subdir",
            "visuals_subdir",
            "diagrams_subdir",
            "visual_assets_subdir",
        )
        tmpl = DocGenConfig.get_template_dict()
        descs = DocGenConfig.get_descriptions()
        for field_name in removed_fields:
            self.assertFalse(hasattr(cfg, field_name), f"Removed field still present on DocGenConfig: {field_name}")
            self.assertNotIn(field_name, tmpl)
            self.assertNotIn(field_name, descs)
            with self.assertRaises(TypeError):
                DocGenConfig(**{field_name: "custom"})

        parser = build_parser()
        help_text = parser.format_help()
        removed_flags = (
            "--tables-dir", "--tables-subdir",
            "--measures-dir", "--measures-subdir",
            "--functions-dir", "--functions-subdir",
            "--expressions-dir", "--expressions-subdir",
            "--visuals-dir", "--visuals-subdir",
            "--diagrams-dir", "--diagrams-subdir",
        )
        for flag in removed_flags:
            self.assertNotIn(flag, help_text)
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    parser.parse_args(["docgen", "dummy_path", flag, "custom_dir"])

    def test_reachability_sample_ecommerce_sales(self):
        """Verify reachability on real PBIP sample: Ecommerce_Sales."""
        ecom_dir = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        if not ecom_dir.exists():
            self.skipTest("Sample Ecommerce_Sales directory not found")

        gen = MarkdownDocGenerator()
        docs = gen.generate_all_documents(ecom_dir)

        index_name = "README.md"
        self._assert_transitive_reachability(
            docs,
            index_name,
            msg_prefix=f"In Ecommerce_Sales sample reachability from {index_name}",
        )

    def test_no_phantom_links_when_expressions_or_visuals_disabled(self):
        """Verify that when ETL or report docs are disabled, no links to missing files are present."""
        model_data, report = self._build_full_synthetic_model()
        cfg = DocGenConfig(include_reports=False, include_etl=False)
        gen = MarkdownDocGenerator(cfg)
        gen._resolve_report = lambda m: report

        docs = gen.generate_all_documents(model_data)
        index_name = "README.md"
        self.assertIn(index_name, docs)
        index_content = docs[index_name]
        links = set(re.findall(r'\[.*?\]\(([^)]+)\)', index_content))

        # Check no links start with etl/ or visuals/
        expr_links = [l for l in links if l.startswith("etl/") or l.startswith("expressions/")]
        vis_links = [l for l in links if l.startswith("visuals/")]

        self.assertEqual(expr_links, [], f"Found phantom expression links in {index_name}: {expr_links}")
        self.assertEqual(vis_links, [], f"Found phantom visual links in {index_name}: {vis_links}")

    def test_custom_index_filename_override(self):
        """Verify Markdown index is standardized to README.md and pruned index_filename param is rejected."""
        model_data, report = self._build_full_synthetic_model()
        with self.assertRaises(TypeError):
            DocGenConfig(index_filename="CUSTOM_INDEX.md")

        gen = MarkdownDocGenerator(DocGenConfig())
        gen._resolve_report = lambda m: report

        docs = gen.generate_all_documents(model_data)
        self.assertIn("README.md", docs)
        self.assertNotIn("ReachabilityModel.md", docs)
        self.assertNotIn("SalesOverviewReport.md", docs)



class TestTmdlDocComments(unittest.TestCase):
    def test_tmdl_doc_comments_table_columns_and_measures(self):
        tmdl_content = """/// Geographic sales territories.
table 'Sales Territory'
\tlineageTag: a1b2c3d4

\t/// Territory region.
\tcolumn Region
\t\tdataType: string
\t\tsourceColumn: Region

\t/// Territory country.
\tcolumn Country
\t\tdataType: string
\t\tsourceColumn: Country

\t/// Territory group (e.g. North America).
\tcolumn Group
\t\tdataType: string
\t\tsourceColumn: Group

\t/// Multi-line comment for column
\t/// with details on second line.
\tcolumn Details
\t\tdataType: string
\t\tsourceColumn: Details

\t/// Column where explicit description overrides doc comment
\tcolumn Overridden
\t\tdataType: string
\t\tdescription: "Explicit description override"
\t\tsourceColumn: Overridden

\t/// Sales minus Cost.
\tmeasure Profit = [Sales] - [Cost]
\t\tformatString: "$#,0.00"

\t/// Measure with explicit description override
\tmeasure OverriddenMeasure = 100
\t\tdescription: "Explicit measure description"

\tpartition 'Sales Territory' = m
\t\tmode: import
\t\tsource = Source
"""
        parser = PBIPParser()
        tbl, measures, _ = parser._parse_single_table_tmdl(tmdl_content, "Sales Territory")

        # Table description
        self.assertEqual(tbl.description, "Geographic sales territories.")

        # Column descriptions
        col_map = {c.name: c.description for c in tbl.columns}
        self.assertEqual(col_map.get("Region"), "Territory region.")
        self.assertEqual(col_map.get("Country"), "Territory country.")
        self.assertEqual(col_map.get("Group"), "Territory group (e.g. North America).")
        self.assertEqual(col_map.get("Details"), "Multi-line comment for column\nwith details on second line.")
        self.assertEqual(col_map.get("Overridden"), "Explicit description override")

        # Measure descriptions
        meas_map = {m.name: m.description for m in measures}
        self.assertEqual(meas_map.get("Profit"), "Sales minus Cost.")
        self.assertEqual(meas_map.get("OverriddenMeasure"), "Explicit measure description")

    def test_tmdl_doc_comments_expressions_and_functions(self):
        expr_content = """/// Shared customer dimension data source.
expression DimCustomerSource = let
    Source = Sql.Database("server", "db")
in
    Source
    lineageTag: 1234-5678
"""
        fn_content = """/// Safely computes percentage division.
function SafePercent = (num: double, den: double) => if den == 0 then 0 else num / den
\tdataType: double
"""
        parser = PBIPParser()
        raw_queries: Dict[str, Dict[str, Any]] = {}
        parser._parse_tmdl_expressions(expr_content, raw_queries)
        self.assertIn("DimCustomerSource", raw_queries)
        self.assertEqual(raw_queries["DimCustomerSource"]["description"], "Shared customer dimension data source.")

        functions = parser._parse_tmdl_functions(fn_content)
        self.assertEqual(len(functions), 1)
        self.assertEqual(functions[0].description, "Safely computes percentage division.")


class TestPowerQueryColumnLineageAndMerges(unittest.TestCase):
    def test_extract_column_transformations_and_merges(self):
        m_code = '''let
    Source = Sql.Database("server", "db"),
    AddCol = Table.AddColumn(Source, "TotalAmount", each [Quantity] * [UnitPrice], type number),
    MergeCust = Table.NestedJoin(AddCol, {"CustomerID"}, DimCustomer, {"CustID"}, "CustData", JoinKind.LeftOuter),
    ExpandCust = Table.ExpandTableColumn(MergeCust, "CustData", {"CustomerName", "Email"}, {"Customer Name", "Customer Email"}),
    CombineName = Table.CombineColumns(ExpandCust, {"FirstName", "LastName"}, Combiner.CombineTextByDelimiter(" ", QuoteStyle.None), "FullName"),
    DupCol = Table.DuplicateColumn(CombineName, "OrderID", "OrderID_Copy"),
    AddIdx = Table.AddIndexColumn(DupCol, "RowNumber", 1, 1, Int64.Type),
    SplitAddr = Table.SplitColumn(AddIdx, "Address", Splitter.SplitTextByDelimiter(",", QuoteStyle.None), {"Street", "City"}),
    RenameCol = Table.RenameColumns(SplitAddr, {{"OldStatus", "Status"}})
in
    RenameCol'''

        resolver = MLineageResolver({})
        col_transforms, merges = resolver._extract_column_transformations_and_merges(m_code)

        # 1. Table.AddColumn
        self.assertIn("TotalAmount", col_transforms)
        self.assertEqual(col_transforms["TotalAmount"]["operation"], "Calculated Column")
        self.assertIn("[Quantity] * [UnitPrice]", col_transforms["TotalAmount"]["expression"])
        self.assertEqual(col_transforms["TotalAmount"]["step_name"], "AddCol")

        # 2. Table.NestedJoin + ExpandTableColumn
        self.assertEqual(len(merges), 1)
        mg = merges[0]
        self.assertEqual(mg.step_name, "MergeCust")
        self.assertEqual(mg.joined_query, "DimCustomer")
        self.assertEqual(mg.left_keys, ["CustomerID"])
        self.assertEqual(mg.right_keys, ["CustID"])
        self.assertEqual(mg.join_kind, "LeftOuter")
        self.assertEqual(mg.expanded_columns, ["Customer Name", "Customer Email"])

        self.assertIn("Customer Name", col_transforms)
        self.assertEqual(col_transforms["Customer Name"]["operation"], "Merged from DimCustomer")
        self.assertEqual(col_transforms["Customer Name"]["source_table"], "DimCustomer")

        self.assertIn("Customer Email", col_transforms)
        self.assertEqual(col_transforms["Customer Email"]["operation"], "Merged from DimCustomer")

        # 3. Table.CombineColumns
        self.assertIn("FullName", col_transforms)
        self.assertEqual(col_transforms["FullName"]["operation"], "Combine Columns")

        # 4. Table.DuplicateColumn
        self.assertIn("OrderID_Copy", col_transforms)
        self.assertEqual(col_transforms["OrderID_Copy"]["operation"], "Duplicate Column")

        # 5. Table.AddIndexColumn
        self.assertIn("RowNumber", col_transforms)
        self.assertEqual(col_transforms["RowNumber"]["operation"], "Index Column")

        # 6. Table.SplitColumn
        self.assertIn("Street", col_transforms)
        self.assertIn("Split Column", col_transforms["Street"]["operation"])

        # 7. Table.RenameColumns
        self.assertIn("Status", col_transforms)
        self.assertEqual(col_transforms["Status"]["operation"], "Renamed Column")
        self.assertEqual(col_transforms["Status"]["source_column"], "OldStatus")

    def test_semantic_model_resolution_transitive_pq_lineage(self):
        staging_m = '''let
    Source = Sql.Database("db_srv", "warehouse"),
    AddTax = Table.AddColumn(Source, "TaxAmount", each [Amount] * 0.2, type number),
    MergeSupp = Table.NestedJoin(AddTax, {"SupplierID"}, DimSupplier, {"ID"}, "SuppTable", JoinKind.LeftOuter),
    ExpandSupp = Table.ExpandTableColumn(MergeSupp, "SuppTable", {"SupplierName"}, {"Supplier Name"})
in
    ExpandSupp'''

        orders_m = '''let
    Source = Staging_Orders,
    AddNet = Table.AddColumn(Source, "NetTotal", each [Amount] + [TaxAmount], type number)
in
    AddNet'''

        tables = [
            TableDefinition(
                name="Orders",
                role=TableRole.FACT,
                classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0, []),
                columns=[
                    ColumnDefinition(name="OrderID", data_type="int64", is_key=True),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                    ColumnDefinition(name="TaxAmount", data_type="decimal"),
                    ColumnDefinition(name="Supplier Name", data_type="string"),
                    ColumnDefinition(name="NetTotal", data_type="decimal"),
                    ColumnDefinition(name="GrossMargin", data_type="decimal", is_calculated=True, expression="[Amount] * 0.15"),
                ],
            )
        ]

        raw_queries = {
            "Staging_Orders": {"expression": staging_m, "is_staging": True},
            "Orders": {"expression": orders_m, "target_table": "Orders", "is_staging": False},
        }

        parser = PBIPParser()
        model = parser.resolve_semantic_model(
            model_name="TestMModel",
            tables=tables,
            relationships=[],
            measures=[],
            raw_power_query_expressions=raw_queries,
        )

        order_tbl = next(t for t in model.tables if t.name == "Orders")
        cols_by_name = {c.name: c for c in order_tbl.columns}

        # 1. Source column
        self.assertEqual(cols_by_name["OrderID"].origin, "source")
        self.assertEqual(cols_by_name["Amount"].origin, "source")

        # 2. DAX calculated column
        self.assertEqual(cols_by_name["GrossMargin"].origin, "dax")
        self.assertTrue(cols_by_name["GrossMargin"].is_calculated)

        # 3. Direct Power Query column
        self.assertEqual(cols_by_name["NetTotal"].origin, "power_query")
        self.assertEqual(cols_by_name["NetTotal"].m_operation, "Calculated Column")
        self.assertEqual(cols_by_name["NetTotal"].m_step_name, "AddNet")
        self.assertEqual(cols_by_name["NetTotal"].m_source_table, "Orders")
        self.assertIn("[Amount] + [TaxAmount]", cols_by_name["NetTotal"].m_expression)

        # 4. Transitive Power Query column from Staging_Orders
        self.assertEqual(cols_by_name["TaxAmount"].origin, "power_query")
        self.assertEqual(cols_by_name["TaxAmount"].m_operation, "Calculated Column")
        self.assertEqual(cols_by_name["TaxAmount"].m_source_table, "Staging_Orders")

        # 5. Transitive Merged column from DimSupplier
        self.assertEqual(cols_by_name["Supplier Name"].origin, "power_query")
        self.assertEqual(cols_by_name["Supplier Name"].m_operation, "Merged from DimSupplier")
        self.assertEqual(cols_by_name["Supplier Name"].m_source_table, "DimSupplier")

        # 6. Lineage node merges
        self.assertIsNotNone(order_tbl.power_query_lineage)
        self.assertEqual(len(order_tbl.power_query_lineage.merges), 1)
        self.assertEqual(order_tbl.power_query_lineage.merges[0].joined_query, "DimSupplier")

    def test_docgen_power_query_columns_and_merges(self):
        from pbip_doc.docgen import HtmlDocGenerator

        staging_m = '''let
    Source = Sql.Database("db_srv", "warehouse"),
    AddTax = Table.AddColumn(Source, "TaxAmount", each [Amount] * 0.2, type number),
    MergeSupp = Table.NestedJoin(AddTax, {"SupplierID"}, DimSupplier, {"ID"}, "SuppTable", JoinKind.LeftOuter),
    ExpandSupp = Table.ExpandTableColumn(MergeSupp, "SuppTable", {"SupplierName"}, {"Supplier Name"})
in
    ExpandSupp'''

        orders_m = '''let
    Source = Staging_Orders,
    AddNet = Table.AddColumn(Source, "NetTotal", each [Amount] + [TaxAmount], type number)
in
    AddNet'''

        tables = [
            TableDefinition(
                name="Orders",
                role=TableRole.FACT,
                classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0, []),
                columns=[
                    ColumnDefinition(name="OrderID", data_type="int64", is_key=True),
                    ColumnDefinition(name="Amount", data_type="decimal"),
                    ColumnDefinition(name="TaxAmount", data_type="decimal"),
                    ColumnDefinition(name="Supplier Name", data_type="string"),
                    ColumnDefinition(name="NetTotal", data_type="decimal"),
                    ColumnDefinition(name="GrossMargin", data_type="decimal", is_calculated=True, expression="[Amount] * 0.15"),
                ],
            )
        ]

        raw_queries = {
            "Staging_Orders": {"expression": staging_m, "is_staging": True},
            "Orders": {"expression": orders_m, "target_table": "Orders", "is_staging": False},
        }

        parser = PBIPParser()
        model = parser.resolve_semantic_model(
            model_name="TestMDocModel",
            tables=tables,
            relationships=[],
            measures=[],
            raw_power_query_expressions=raw_queries,
        )

        # 1. Test Markdown Generator
        md_gen = MarkdownDocGenerator(DocGenConfig())
        md_docs = md_gen.generate_all_documents(model.to_dict())
        order_md = md_docs.get("tables/Orders.md", "")

        self.assertNotIn("## Power Query Calculated & Transformed Columns", order_md)
        self.assertNotIn("Power Query Table Merges / Joins", order_md)
        self.assertIn("⚡ PQ Calc", order_md)
        self.assertIn("⚡ PQ Merge", order_md)
        # Default table layout decouples M joins; DimSupplier join assertion verified below in layout_config test
        self.assertIn("`NetTotal`", order_md)
        self.assertIn("`TaxAmount`", order_md)

        # 2. Test HTML Generator (Decoupled by default; supported via layout_config)
        html_gen = HtmlDocGenerator(DocGenConfig())
        html_docs = html_gen.generate_all_documents(model.to_dict())
        order_html = html_docs.get("tables/Orders.html", "")

        self.assertNotIn('id="tab-pq-cols"', order_html)

        # Verify engine still supports power_query_lineage and pq_columns via layout_config
        cfg_custom = DocGenConfig(
            layout_config={
                "table": {
                    "tabs": [
                        {
                            "id": "tab-pq-cols",
                            "label": "Power Query",
                            "blocks": [
                                {
                                    "id": "pq_block",
                                    "functions": ["power_query_lineage", "pq_columns"],
                                }
                            ],
                        }
                    ]
                }
            }
        )
        md_gen_custom = MarkdownDocGenerator(cfg_custom)
        md_docs_custom = md_gen_custom.generate_all_documents(model.to_dict())
        order_md_custom = md_docs_custom.get("tables/Orders.md", "")
        self.assertIn("## Power Query Calculated & Transformed Columns (3)", order_md_custom)
        self.assertIn("Power Query Table Merges / Joins", order_md_custom)
        self.assertIn("DimSupplier", order_md_custom)

        html_gen_custom = HtmlDocGenerator(cfg_custom)
        html_docs_custom = html_gen_custom.generate_all_documents(model.to_dict())
        order_html_custom = html_docs_custom.get("tables/Orders.html", "")

        self.assertIn("badge badge-pq", order_html_custom)
        self.assertIn('id="tab-pq-cols"', order_html_custom)
        self.assertIn("Power Query Calculated and Transformed Columns", order_html_custom)
        self.assertIn("Power Query Table Merges / Joins", order_html_custom)
        self.assertIn("DimSupplier", order_html_custom)


class TestSingleModelBacklinksAndUdfIntegrity(unittest.TestCase):
    def test_single_model_backlinks_and_bound_reports_count_on_ecommerce_sample(self):
        """Verifies Single-Model Mode links back to standardized README.md and counts bound report."""
        sample_path = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        gen = MarkdownDocGenerator(DocGenConfig())
        docs = gen.generate_all_documents(str(sample_path))

        self.assertIn("README.md", docs)
        self.assertNotIn("Ecommerce_Sales.md", docs)
        self.assertIn("**Bound Reports**: `1`", docs["README.md"])

        import hashlib
        gm_pct_hash = hashlib.sha256("Gross Margin %".encode("utf-8")).hexdigest()[:6]
        for rel_path, expected_link in [
            ("tables/Orders.md", "](../README.md)"),
            (f"measures/Orders/Gross_Margin_{gm_pct_hash}.md", "](../../README.md)"),
            ("measures/Orders/Revenue_YoY_Growth.md", "](../../README.md)"),
            ("functions/SafeDivide.md", "](../README.md)"),
            ("etl/README.md", "](../README.md)"),
        ]:
            self.assertIn(rel_path, docs, f"Missing expected doc {rel_path}")
            self.assertIn(expected_link, docs[rel_path], f"{rel_path} should link to {expected_link}")
            self.assertNotIn("](../Ecommerce_Sales.md)", docs[rel_path])
            self.assertNotIn("](../../Ecommerce_Sales.md)", docs[rel_path])

    def test_function_doc_builder_no_duplicate_sections_and_respects_flags(self):
        """Verifies FunctionDocBuilder renders Description, Parameters, and Formula once each and respects layout_config."""
        fn_data = {
            "name": "SafeDivide",
            "expression": "DIVIDE(Numerator, Denominator, 0)",
            "parameters": [
                {"name": "Numerator", "data_type": "Double", "is_optional": False, "description": "Dividend"},
                {"name": "Denominator", "data_type": "Double", "is_optional": False, "description": "Divisor"},
            ],
            "parameters_signature": "(Numerator: Double, Denominator: Double)",
            "return_type": None,
            "description": "Safe division helper.",
            "downstream_measures": ["Gross Margin %"],
        }
        model_data = {"model_name": "Ecommerce Sales", "tables": [], "measures": []}

        md_full = FunctionDocBuilder(fn_data, model_data, DocGenConfig(), project_name="Ecommerce_Sales").build_markdown()
        self.assertEqual(md_full.count("## Description"), 1)
        self.assertEqual(md_full.count("## Parameters & Arguments"), 1)
        self.assertEqual(md_full.count("## Implementation Formula"), 1)
        self.assertIn("**Return Type**: `Variant`", md_full)
        self.assertIn("](../README.md)", md_full)

        cfg_no_params = DocGenConfig(
            layout_config={
                "function": {
                    "tabs": [
                        {
                            "id": "tab-definition",
                            "label": "Definition",
                            "blocks": [{"id": "b1", "functions": ["description", "dax_formula"]}],
                        }
                    ]
                }
            }
        )
        md_no_params = FunctionDocBuilder(fn_data, model_data, cfg_no_params, project_name="Ecommerce_Sales").build_markdown()
        self.assertEqual(md_no_params.count("## Description"), 1)
        self.assertNotIn("## Parameters & Arguments", md_no_params)
        self.assertEqual(md_no_params.count("## Implementation Formula"), 1)

        cfg_no_formula = DocGenConfig(
            layout_config={
                "function": {
                    "tabs": [
                        {
                            "id": "tab-definition",
                            "label": "Definition",
                            "blocks": [{"id": "b1", "functions": ["description", "parameters"]}],
                        }
                    ]
                }
            }
        )
        md_no_formula = FunctionDocBuilder(fn_data, model_data, cfg_no_formula, project_name="Ecommerce_Sales").build_markdown()
        self.assertEqual(md_no_formula.count("## Description"), 1)
        self.assertEqual(md_no_formula.count("## Parameters & Arguments"), 1)
        self.assertNotIn("## Implementation Formula", md_no_formula)

    def test_function_definition_canonical_return_type_variant(self):
        """Verifies FunctionDefinition normalizes omitted, None, or whitespace return_type to canonical 'Variant'."""
        self.assertEqual(FunctionDefinition(name="SafeDivide", expression="DIVIDE(a, b)").return_type, "Variant")
        self.assertEqual(FunctionDefinition(name="SafeDivide", expression="DIVIDE(a, b)", return_type=None).return_type, "Variant")
        self.assertEqual(FunctionDefinition(name="SafeDivide", expression="DIVIDE(a, b)", return_type="   ").return_type, "Variant")
        self.assertEqual(FunctionDefinition(name="CalcTax", expression="a * 0.2", return_type="Double").return_type, "Double")

        sample_path = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        model = PBIPParser().parse(str(sample_path))
        model_dict = model.to_dict()
        safe_divide = next((f for f in model_dict.get("functions", []) if f.get("name") == "SafeDivide"), None)
        self.assertIsNotNone(safe_divide, "Expected SafeDivide UDF in Ecommerce_Sales sample")
        self.assertEqual(safe_divide["return_type"], "Variant")

    def test_measure_doc_builder_udf_tabular_layout(self):
        """ARC-024: Verifies structured table layout for referenced DAX UDFs in Measure Markdown documentation."""
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.config import DocGenConfig

        model_data = {
            "model_name": "Corporate_DW",
            "tables": [{"name": "Sales", "columns": []}],
            "functions": [
                {
                    "name": "fx_CalcMargin",
                    "parameters_signature": "(cost: decimal, price: decimal)",
                    "return_type": "SCALAR",
                    "model_name": "Corporate_DW",
                }
            ],
            "measures": [],
        }
        measure_data = {
            "name": "MarginRate",
            "table": "Sales",
            "expression": "fx_CalcMargin([Cost], [Price])",
            "referenced_functions": ["fx_CalcMargin"],
            "direct_dependencies": [],
            "all_upstream": [],
            "downstream": [],
        }

        builder = MeasureDocBuilder(
            measure_data=measure_data,
            full_model=model_data,
            config=DocGenConfig(),
            project_name="Corporate_DW",
        )
        md = builder.build_markdown()
        self.assertIn("### Referenced User-Defined Functions (UDFs):", md)
        self.assertIn("| Function | Parameters | Return Type | Data Model |", md)
        self.assertIn("| :--- | :--- | :--- | :--- |", md)
        self.assertIn("| [fx_CalcMargin](../../functions/fx_CalcMargin.md) | (cost: decimal, price: decimal) | SCALAR | Corporate_DW |", md)

    def test_measure_analyzer_column_preindex_and_deterministic_resolution(self):
        """Verifies O(1) column pre-indexing and 4-tier deterministic resolution of naked [Column] references."""
        tbl_dim = TableDefinition(
            name="DimProduct",
            role=TableRole.DIMENSION,
            classification_reasoning=TableRoleClassification(TableRole.DIMENSION, 1.0),
            columns=[
                ColumnDefinition(name="ProductKey", data_type="int64", is_key=True),
                ColumnDefinition(name="UnitPrice", data_type="decimal"),
                ColumnDefinition(name="ListPrice", data_type="decimal"),
            ],
        )
        tbl_fact = TableDefinition(
            name="FactSales",
            role=TableRole.FACT,
            classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0),
            columns=[
                ColumnDefinition(name="ProductKey", data_type="int64"),
                ColumnDefinition(name="UnitPrice", data_type="decimal"),
                ColumnDefinition(name="Quantity", data_type="int64"),
            ],
        )
        tbl_kpi = TableDefinition(
            name="KPI_Measures",
            role=TableRole.PARAMETER_UTILITY,
            classification_reasoning=TableRoleClassification(TableRole.PARAMETER_UTILITY, 1.0),
            columns=[ColumnDefinition(name="Dummy", data_type="int64")],
        )

        # 1. Iterator table takes precedence over measure host table (DimProduct)
        m_iter = MeasureDefinition(
            name="IterSales",
            table="DimProduct",
            dax_expression="SUMX(FactSales, [UnitPrice] * [Quantity])",
        )
        # 2. Measure host table resolves ambiguity when no table is referenced in DAX
        m_host = MeasureDefinition(
            name="HostPriceSum",
            table="FactSales",
            dax_expression="SUM([UnitPrice])",
        )
        # 3. Unique column in model resolves even from unrelated host table
        m_unique = MeasureDefinition(
            name="UniqueListSum",
            table="KPI_Measures",
            dax_expression="SUM([ListPrice])",
        )
        # 4. Unresolved ambiguity falls back deterministically to lexicographically first table ("DimProduct" < "FactSales")
        m_ambig = MeasureDefinition(
            name="AmbigPriceSum",
            table="KPI_Measures",
            dax_expression='IF(1=1, SUM([UnitPrice]), 0) & "FactSales [Quantity]"',
        )

        resolver = MeasureDependencyResolver(
            [m_iter, m_host, m_unique, m_ambig],
            [tbl_fact, tbl_dim, tbl_kpi],
        )
        resolver.analyze()

        # Verify pre-indexed O(1) hash map
        self.assertEqual(resolver.column_to_tables["unitprice"], ["DimProduct", "FactSales"])
        self.assertEqual(resolver.column_to_tables["listprice"], ["DimProduct"])

        # 1. Iterator resolution
        self.assertIn("FactSales", m_iter.referenced_tables)
        self.assertEqual(
            m_iter.referenced_columns,
            [
                {"table": "FactSales", "column": "Quantity"},
                {"table": "FactSales", "column": "UnitPrice"},
            ],
        )
        # 2. Host table resolution
        self.assertEqual(m_host.referenced_columns, [{"table": "FactSales", "column": "UnitPrice"}])
        self.assertEqual(m_host.referenced_tables, ["FactSales"])
        # 3. Unique table resolution
        self.assertEqual(m_unique.referenced_columns, [{"table": "DimProduct", "column": "ListPrice"}])
        # 4. Lexicographic deterministic resolution + string literal masking
        self.assertEqual(m_ambig.referenced_columns, [{"table": "DimProduct", "column": "UnitPrice"}])
        self.assertEqual(m_ambig.referenced_tables, ["DimProduct"])

    def test_measure_analyzer_unquoted_iterator_tables_in_referenced_tables(self):
        """Verifies standalone unquoted tables in DAX iterators (FILTER, CALCULATETABLE, TOPN) are tracked."""
        tbl_cust = TableDefinition(
            name="DimCustomer",
            role=TableRole.DIMENSION,
            classification_reasoning=TableRoleClassification(TableRole.DIMENSION, 1.0),
            columns=[ColumnDefinition(name="Region", data_type="string")],
        )
        tbl_fact = TableDefinition(
            name="FactSales",
            role=TableRole.FACT,
            classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0),
            columns=[ColumnDefinition(name="SalesAmount", data_type="decimal")],
        )
        m = MeasureDefinition(
            name="EU Sales",
            table="FactSales",
            dax_expression="CALCULATE(COUNTROWS(CALCULATETABLE(FactSales)), FILTER(DimCustomer, [Region] = \"EU\"))",
        )
        resolver = MeasureDependencyResolver([m], [tbl_cust, tbl_fact])
        resolver.analyze()

        self.assertEqual(m.referenced_tables, ["DimCustomer", "FactSales"])
        self.assertEqual(m.referenced_columns, [{"table": "DimCustomer", "column": "Region"}])

    def test_measure_analyzer_cyclic_measures_loop_safety_and_memoized_depth(self):
        """Verifies 3-state DFS memoized depth calculation and deque BFS handle cycles and deep DAGs safely."""
        tbl = TableDefinition(
            name="Fact",
            role=TableRole.FACT,
            classification_reasoning=TableRoleClassification(TableRole.FACT, 1.0),
            columns=[ColumnDefinition(name="Val", data_type="int64")],
        )
        # Diamond DAG + cycle
        m_base = MeasureDefinition(name="Base", table="Fact", dax_expression="SUM(Fact[Val])")
        m_left = MeasureDefinition(name="Left", table="Fact", dax_expression="[Base] + 1")
        m_right = MeasureDefinition(name="Right", table="Fact", dax_expression="[Left] + [Base]")
        m_top = MeasureDefinition(name="Top", table="Fact", dax_expression="[Right] + [Left]")

        # Mutual cycle: CycA <-> CycB
        m_cyca = MeasureDefinition(name="CycA", table="Fact", dax_expression="[CycB] + 1")
        m_cycb = MeasureDefinition(name="CycB", table="Fact", dax_expression="[CycA] + 1")

        resolver = MeasureDependencyResolver(
            [m_base, m_left, m_right, m_top, m_cyca, m_cycb],
            [tbl],
        )
        resolver.analyze()

        self.assertEqual(m_base.calculation_depth, 0)
        self.assertEqual(m_left.calculation_depth, 1)
        self.assertEqual(m_right.calculation_depth, 2)
        self.assertEqual(m_top.calculation_depth, 3)

        # Cycle completes safely with finite depth and without self in upstream
        self.assertIsInstance(m_cyca.calculation_depth, int)
        self.assertIsInstance(m_cycb.calculation_depth, int)
        self.assertEqual(m_cyca.all_upstream_measures, ["CycB"])
        self.assertEqual(m_cycb.all_upstream_measures, ["CycA"])

        # Transitive upstream & downstream BFS using deque
        self.assertEqual(resolver._get_transitive_upstream("Top"), {"Base", "Left", "Right"})
        self.assertEqual(resolver._get_transitive_downstream("Base"), {"Left", "Right", "Top"})
        self.assertEqual(resolver._get_transitive_downstream("CycA"), {"CycB"})


class TestIngestionAndPublicationScope(unittest.TestCase):
    """Validates separation between Ingestion Scope (read_*) and Publication Scope (include_*)."""

    def setUp(self):
        self.samples_dir = Path(__file__).resolve().parent.parent / "samples"
        self.ecom_root = self.samples_dir / "Ecommerce_Sales"

    def test_read_reports_false_skips_report_ingestion(self):
        from pbip_doc.codebase_scanner import CodebaseScanner
        from pbip_doc.docgen import HtmlDocGenerator

        # 1. Sample workspace with read_reports=False -> no reports ingested in graph
        cfg = DocGenConfig(read_reports=False)
        scanner = CodebaseScanner(self.ecom_root, config=cfg)
        scan_result = scanner.scan(populate_symbols=True)

        self.assertEqual(len(scan_result.reports), 0)
        self.assertEqual(len(scan_result.models), 1)
        ecom_model = scan_result.get_model("Ecommerce_Sales")
        self.assertIsNotNone(ecom_model)
        self.assertEqual(ecom_model.bound_reports, [])
        self.assertEqual(scan_result.get_downstream_reports(ecom_model.artifact_id), [])
        self.assertEqual(ecom_model.model_obj.bound_reports_count, 0)

        # Single-artifact generators must also respect read_reports=False
        md_docs = MarkdownDocGenerator(cfg).generate_all_documents(str(self.ecom_root))
        self.assertFalse(any(p.startswith("visuals/") for p in md_docs))
        self.assertIn("**Bound Reports**: `0`", md_docs["README.md"])

        html_docs = HtmlDocGenerator(cfg).generate_all_documents(str(self.ecom_root))
        self.assertFalse(any(p.startswith("visuals/") for p in html_docs))

        # 2. Direct .Report target with read_reports=False -> skipped without ingestion
        rep_dir = self.ecom_root / "Ecommerce Sales.Report"
        direct_rep_scan = CodebaseScanner(rep_dir, config=DocGenConfig(read_reports=False)).scan(populate_symbols=True)
        self.assertEqual(len(direct_rep_scan.reports), 0)

        # 3. Direct .SemanticModel target and synthetic workspace with read_models=False -> models skipped
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            m_dir = tmp_path / "Sales.SemanticModel" / "definition"
            m_dir.mkdir(parents=True)
            (m_dir / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")
            (m_dir / "tables").mkdir()
            (m_dir / "tables" / "Orders.tmdl").write_text(
                "table Orders\n\tcolumn OrderID\n\t\tdataType: int64\n",
                encoding="utf-8",
            )

            r_dir = tmp_path / "Sales.Report" / "definition"
            r_dir.mkdir(parents=True)
            (r_dir / "definition.pbir").write_text(
                json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../Sales.SemanticModel"}}}),
                encoding="utf-8",
            )
            (r_dir / "pages").mkdir()

            scan_no_reports = CodebaseScanner(tmp_path, config=DocGenConfig(read_reports=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_no_reports.models), 1)
            self.assertEqual(len(scan_no_reports.reports), 0)

            scan_no_models = CodebaseScanner(tmp_path, config=DocGenConfig(read_models=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_no_models.models), 0)
            self.assertEqual(len(scan_no_models.reports), 1)

    def test_read_reports_true_include_reports_false_preserves_graph_omits_report_catalog(self):
        from pbip_doc.codebase_scanner import CodebaseScanner
        from pbip_doc.docgen import WorkspaceDocGenerator

        cfg = DocGenConfig(read_reports=True, include_reports=False)
        self.assertTrue(cfg.read_reports)
        self.assertFalse(cfg.include_reports)
        self.assertTrue(cfg.include_models)
        self.assertTrue(cfg.include_etl)
        self.assertFalse(hasattr(cfg, "include_report_catalog"))
        self.assertFalse(hasattr(cfg, "include_model_catalog"))
        self.assertFalse(hasattr(cfg, "include_dataflow"))
        self.assertFalse(hasattr(cfg, "include_etl_catalog"))

        scan_result = CodebaseScanner(self.ecom_root, config=cfg).scan(populate_symbols=True)
        self.assertEqual(len(scan_result.reports), 1)
        ecom_model = scan_result.get_model("Ecommerce_Sales")
        self.assertIsNotNone(ecom_model)
        downstream = scan_result.get_downstream_reports(ecom_model.artifact_id)
        self.assertEqual(len(downstream), 1)
        self.assertEqual(downstream[0]["report"].name, "Ecommerce Sales")

        ws_gen = WorkspaceDocGenerator(cfg)
        self.assertFalse(ws_gen.publication_scope.is_report_published())
        self.assertFalse(ws_gen.publication_scope.is_report_published("Ecommerce Sales"))
        self.assertFalse(ws_gen.publication_scope.report_catalog)
        self.assertTrue(ws_gen.publication_scope.model_catalog)

        # Markdown: reports/ files omitted, Reports & Dashboards Inventory omitted, downstream name kept without 404 link
        md_docs = ws_gen.generate_all_markdown_documents(scan_result)
        self.assertFalse(any(p.startswith("reports/") for p in md_docs))
        root_md = md_docs["README.md"]
        self.assertNotIn("## Reports & Dashboards Inventory", root_md)
        self.assertIn("**Ecommerce Sales**", root_md)
        self.assertNotIn("](reports/Ecommerce_Sales/README.md)", root_md)

        model_md = md_docs["models/Ecommerce_Sales/README.md"]
        self.assertIn("**Bound Reports**: `1`", model_md)
        self.assertIn("**Ecommerce Sales**", model_md)
        self.assertNotIn("](../../reports/Ecommerce_Sales/README.md)", model_md)

        # HTML: reports/ pages omitted, tab-reports omitted, zero broken <a> links to reports/
        html_docs = ws_gen.generate_all_html_documents(scan_result)
        self.assertFalse(any(p.startswith("reports/") for p in html_docs))
        root_html = html_docs["index.html"]
        self.assertNotIn('id="tab-reports"', root_html)
        self.assertNotIn("Reports & Dashboards Inventory", root_html)
        self.assertNotIn('href="reports/', root_html)

        model_html = html_docs["models/Ecommerce_Sales/index.html"]
        self.assertIn("Ecommerce Sales", model_html)
        self.assertNotIn('href="../../reports/', model_html)

    def test_cli_ingestion_and_publication_scope_flags_and_metadata(self):
        from pbip_doc.cli import build_parser, _load_cli_config
        from pbip_doc.docgen import PublicationScope

        parser = build_parser()

        args_rep = parser.parse_args(["docgen", "dummy_path", "--no-read-reports", "--no-reports"])
        self.assertTrue(args_rep.no_read_reports)
        self.assertTrue(args_rep.no_reports)
        cfg_rep = _load_cli_config(args_rep)
        self.assertFalse(cfg_rep.read_reports)
        self.assertTrue(cfg_rep.read_models)
        self.assertFalse(cfg_rep.include_reports)

        scope_rep = PublicationScope.from_config(cfg_rep)
        self.assertTrue(scope_rep.model_catalog)
        self.assertFalse(scope_rep.report_catalog)
        self.assertTrue(scope_rep.etl_catalog)
        self.assertFalse(scope_rep.is_report_published("AnyReport"))

        args_mod = parser.parse_args([
            "docgen", "dummy_path", "--no-read-models", "--no-models", "--no-etl",
        ])
        cfg_mod = _load_cli_config(args_mod)
        self.assertFalse(cfg_mod.read_models)
        self.assertTrue(cfg_mod.read_reports)
        self.assertFalse(cfg_mod.include_models)
        self.assertFalse(cfg_mod.include_etl)

        # Removed legacy flags are rejected cleanly
        for removed_flag in (
            "--no-visuals",
            "--no-dataflow",
            "--no-model-catalog",
            "--no-report-catalog",
            "--no-etl-catalog",
        ):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    parser.parse_args(["docgen", "dummy_path", removed_flag])

        scope_mod = PublicationScope.from_config(cfg_mod)
        self.assertFalse(scope_mod.model_catalog)
        self.assertTrue(scope_mod.report_catalog)
        self.assertFalse(scope_mod.etl_catalog)

        tmpl = DocGenConfig.get_template_dict()
        descs = DocGenConfig.get_descriptions()
        self.assertIn("read_models", tmpl)
        self.assertIn("read_reports", tmpl)
        self.assertTrue(tmpl["read_models"])
        self.assertTrue(tmpl["read_reports"])
        self.assertIn("read_models", descs)
        self.assertIn("read_reports", descs)


class TestIngestionAndPublicationScopeRefinements(unittest.TestCase):
    """Covers DEV-085, DEV-086, DEV-087, and DEV-088 scope refinements."""

    def setUp(self):
        self.samples_dir = Path(__file__).resolve().parent.parent / "samples"
        self.ecom_root = self.samples_dir / "Ecommerce_Sales"

    def test_catalog_property_setters_apply_overrides_and_scoped_config(self):
        from pbip_doc.cli import build_parser, main as cli_main

        # 1. Direct orthogonal scope flags and rejection of pruned legacy aliases
        cfg = DocGenConfig()
        self.assertFalse(hasattr(cfg, "include_model_catalog"))
        self.assertFalse(hasattr(cfg, "include_report_catalog"))
        self.assertFalse(hasattr(cfg, "include_function_docs"))
        self.assertFalse(hasattr(cfg, "include_visual_docs"))
        self.assertFalse(hasattr(cfg, "include_expression_docs"))

        cfg.apply_overrides({"include_models": False, "include_reports": False, "include_etl": False})
        self.assertFalse(cfg.include_models)
        self.assertFalse(cfg.include_reports)
        self.assertFalse(cfg.include_etl)

        # 2. apply_overrides handles canonical boolean strings & restores on True
        cfg2 = DocGenConfig()
        cfg2.apply_overrides({
            "include_models": False,
            "include_reports": "false",
            "include_etl": "0",
        })
        self.assertFalse(cfg2.include_models)
        self.assertFalse(cfg2.include_reports)
        self.assertFalse(cfg2.include_etl)
        cfg2.apply_overrides({"include_etl": True, "include_reports": True})
        self.assertTrue(cfg2.include_etl)
        self.assertTrue(cfg2.include_reports)

        # 3. get_scoped_config handles overrides and local .pbip_doc.json cleanly
        cfg3 = DocGenConfig(overrides={
            "models/Sales*": {
                "include_models": False,
                "include_reports": False,
            }
        })
        scoped = cfg3.get_scoped_config("models/SalesModel")
        self.assertFalse(scoped.include_models)
        self.assertFalse(scoped.include_reports)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            (tmp_path / ".pbip_doc.json").write_text(
                json.dumps({"include_etl": False}),
                encoding="utf-8",
            )
            scoped_dir = DocGenConfig().get_scoped_config(tmp_path)
            self.assertFalse(scoped_dir.include_etl)

        # 4. CLI parser: --no-read-models / --no-read-reports only on docgen, removed from extract/inspect
        parser = build_parser()
        docgen_args = parser.parse_args(["docgen", "dummy", "--no-read-models", "--no-read-reports"])
        self.assertTrue(docgen_args.no_read_models)
        self.assertTrue(docgen_args.no_read_reports)

        for subcmd in ("extract", "inspect"):
            for flag in ("--no-read-models", "--no-read-reports"):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args([subcmd, "dummy", flag])

        # 5. cli.main always generates unified Workspace layout under --no-read-reports and skips empty scope
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            out_1_1 = tmp_path / "out_1_1"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_1_1 = cli_main([
                    "docgen", str(self.ecom_root), "-o", str(out_1_1), "-f", "both", "--no-read-reports",
                ])
            self.assertEqual(rc_1_1, 0)
            self.assertTrue((out_1_1 / "markdown" / "README.md").is_file())
            self.assertTrue((out_1_1 / "markdown" / "models").is_dir())
            self.assertFalse((out_1_1 / "markdown" / "reports").exists())

            # Workspace 1:2 (1 model + 2 reports) stays Workspace under --no-read-reports
            ws_dir = tmp_path / "ws_1_2"
            m_def = ws_dir / "Core.SemanticModel" / "definition"
            m_def.mkdir(parents=True)
            (m_def / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")
            (m_def / "tables").mkdir()
            (m_def / "tables" / "Orders.tmdl").write_text("table Orders\n\tcolumn ID\n\t\tdataType: int64\n", encoding="utf-8")
            for r_name in ("RepA", "RepB"):
                r_def = ws_dir / f"{r_name}.Report" / "definition"
                r_def.mkdir(parents=True)
                (r_def / "definition.pbir").write_text(
                    json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../Core.SemanticModel"}}}),
                    encoding="utf-8",
                )
                (r_def / "pages").mkdir()

            out_ws = tmp_path / "out_ws"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_ws = cli_main([
                    "docgen", str(ws_dir), "-o", str(out_ws), "-f", "both", "--no-read-reports",
                ])
            self.assertEqual(rc_ws, 0)
            self.assertTrue((out_ws / "markdown" / "README.md").is_file())
            self.assertTrue((out_ws / "markdown" / "models" / "Core" / "README.md").is_file())
            self.assertFalse((out_ws / "markdown" / "reports").exists())

            # Direct .SemanticModel with --no-read-models exits cleanly without forcing WorkspaceDocGenerator
            out_empty = tmp_path / "out_empty"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_empty = cli_main([
                    "docgen", str(ws_dir / "Core.SemanticModel"), "-o", str(out_empty), "--no-read-models",
                ])
            self.assertEqual(rc_empty, 0)
            self.assertFalse(out_empty.exists())

    def test_single_model_consuming_reports_parity_when_include_reports_false(self):
        from pbip_doc.docgen import HtmlDocGenerator
        from pbip_doc.docgen.html.index import HtmlIndexBuilder
        from pbip_doc.docgen.markdown.index import IndexDocBuilder
        from pbip_doc.docgen.utils import resolve_bound_reports_count

        fake_report = type("FakeReport", (), {"report_name": "SalesReport", "format": "PBIR", "pages": []})()
        self.assertEqual(
            resolve_bound_reports_count({"bound_reports_count": 0}, report_model=fake_report),
            1,
        )

        cfg = DocGenConfig(read_reports=True, include_reports=False)

        md_docs = MarkdownDocGenerator(cfg).generate_all_documents(str(self.ecom_root))
        self.assertFalse(any(p.startswith("visuals/") for p in md_docs))
        idx_md = md_docs["README.md"]
        self.assertIn("**Bound Reports**: `1`", idx_md)
        self.assertIn("## Consuming Reports (1)", idx_md)
        self.assertIn("**Ecommerce Sales**", idx_md)
        self.assertNotIn("](../../reports/", idx_md)
        self.assertNotIn("](visuals/", idx_md)

        html_docs = HtmlDocGenerator(cfg).generate_all_documents(str(self.ecom_root))
        self.assertFalse(any(p.startswith("visuals/") for p in html_docs))
        idx_html = html_docs["index.html"]
        self.assertRegex(idx_html, r'Bound Reports</div>\s*<div class="kpi-value">1</div>')
        self.assertIn("Consuming Reports (1)", idx_html)
        self.assertIn("<strong>Ecommerce Sales</strong>", idx_html)
        self.assertNotIn('href="../../reports/', idx_html)
        self.assertNotIn('href="visuals/', idx_html)

        # Builders do not synthesize fallback ../../reports/... links when md_url/html_url is omitted
        raw_model = {
            "model_name": "DummyModel",
            "tables": [],
            "measures": [],
            "bound_reports_info": [{"name": "ExecRep", "format": "PBIR", "pages_count": 2, "is_direct": True}],
        }
        md_built = IndexDocBuilder(raw_model, DocGenConfig()).build_markdown()
        self.assertIn("**ExecRep**", md_built)
        self.assertNotIn("../../reports/", md_built)
        html_built = HtmlIndexBuilder(raw_model, DocGenConfig()).build_content()
        self.assertIn("<strong>ExecRep</strong>", html_built)
        self.assertNotIn("../../reports/", html_built)

    def test_direct_pbir_enhanced_and_pbip_ingestion_scope(self):
        from pbip_doc.codebase_scanner import CodebaseScanner

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)

            # 1. PBIR-Enhanced report folder WITHOUT .report suffix
            custom_rep_dir = tmp_path / "CustomReportDir"
            custom_def = custom_rep_dir / "definition"
            (custom_def / "pages" / "page1").mkdir(parents=True)
            (custom_def / "definition.pbir").write_text(
                json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../SalesModel.SemanticModel"}}}),
                encoding="utf-8",
            )
            (custom_def / "report.json").write_text(json.dumps({}), encoding="utf-8")
            (custom_def / "pages" / "page1" / "page.json").write_text(
                json.dumps({"name": "page1", "displayName": "Page 1"}),
                encoding="utf-8",
            )

            # 2. Semantic Model sibling
            model_dir = tmp_path / "SalesModel.SemanticModel"
            m_def = model_dir / "definition"
            (m_def / "tables").mkdir(parents=True)
            (m_def / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")
            (m_def / "tables" / "Orders.tmdl").write_text(
                "table Orders\n\tcolumn OrderID\n\t\tdataType: int64\n",
                encoding="utf-8",
            )

            # 3. Direct .pbip project file and standalone .bim
            pbip_file = tmp_path / "Sales.pbip"
            pbip_file.write_text(
                json.dumps({"version": "1.0", "artifacts": [{"report": {"path": "CustomReportDir"}}]}),
                encoding="utf-8",
            )
            bim_file = tmp_path / "Standalone.bim"
            bim_file.write_text(
                json.dumps({"name": "StandaloneModel", "model": {"tables": [{"name": "T1", "columns": [{"name": "C1", "dataType": "int64"}]}]}}),
                encoding="utf-8",
            )

            # Direct PBIR-Enhanced folder without .report suffix
            scan_rep_on = CodebaseScanner(custom_rep_dir, config=DocGenConfig(read_reports=True)).scan(populate_symbols=True)
            self.assertEqual(len(scan_rep_on.reports), 1)
            self.assertEqual(len(scan_rep_on.models), 0)

            scan_rep_off = CodebaseScanner(custom_rep_dir, config=DocGenConfig(read_reports=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_rep_off.reports), 0)
            self.assertEqual(len(scan_rep_off.models), 0)

            # Direct .SemanticModel and .bim with read_models=False
            scan_mod_off = CodebaseScanner(model_dir, config=DocGenConfig(read_models=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_mod_off.models), 0)
            self.assertEqual(len(scan_mod_off.reports), 0)

            scan_bim_off = CodebaseScanner(bim_file, config=DocGenConfig(read_models=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_bim_off.models), 0)

            # Direct .pbip with read_reports=False -> ingests model sibling only, skips report
            scan_pbip_no_rep = CodebaseScanner(pbip_file, config=DocGenConfig(read_models=True, read_reports=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_pbip_no_rep.models), 1)
            self.assertEqual(len(scan_pbip_no_rep.reports), 0)

            # Direct .pbip with read_models=False -> ingests report only, skips model sibling
            scan_pbip_no_mod = CodebaseScanner(pbip_file, config=DocGenConfig(read_models=False, read_reports=True)).scan(populate_symbols=True)
            self.assertEqual(len(scan_pbip_no_mod.models), 0)
            self.assertEqual(len(scan_pbip_no_mod.reports), 1)

            # Direct .pbip with both False -> clean empty scan
            scan_pbip_none = CodebaseScanner(pbip_file, config=DocGenConfig(read_models=False, read_reports=False)).scan(populate_symbols=True)
            self.assertEqual(len(scan_pbip_none.models), 0)
            self.assertEqual(len(scan_pbip_none.reports), 0)
            self.assertEqual(len(scan_pbip_none.pbips), 0)

    def test_workspace_sidebar_and_kpis_respect_publication_scope(self):
        from pbip_doc.codebase_scanner import DiscoveredModel, WorkspaceScanResult
        from pbip_doc.docgen import WorkspaceDocGenerator
        from pbip_doc.model_schema import PowerQueryLineageNode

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

        # 1. Folder grouping with include_models=False, include_etl=True
        cfg_folder = DocGenConfig(include_models=False, include_etl=True, workspace_grouping="folder")
        ws_folder = WorkspaceDocGenerator(cfg_folder)

        md_docs = ws_folder.generate_all_markdown_documents(scan)
        root_md = md_docs["README.md"]
        self.assertIn("| **Semantic Models** | `0` |", root_md)
        self.assertIn("| **Physical Tables** | `0` |", root_md)
        self.assertIn("| **Business Measures** | `0` |", root_md)
        self.assertNotIn("## Semantic Models Inventory", root_md)

        html_docs = ws_folder.generate_all_html_documents(scan)
        root_html = html_docs["index.html"]
        self.assertRegex(root_html, r'Semantic Models</div>\s*<div class="kpi-value">0</div>')
        self.assertRegex(root_html, r'Physical Tables</div>\s*<div class="kpi-value">0</div>')
        self.assertRegex(root_html, r'Business Measures</div>\s*<div class="kpi-value">0</div>')
        self.assertNotIn('id="tab-models"', root_html)
        self.assertNotIn("Model Overview", root_html)

        # Sidebar contains etl_domain (with ETL items), omits empty dax_only_domain folder
        sidebar_part = root_html.split('<nav class="sidebar-nav">', 1)[1].split("</nav>", 1)[0]
        self.assertIn("etl_domain", sidebar_part)
        self.assertIn("Staging_Orders", sidebar_part)
        self.assertNotIn("dax_only_domain", sidebar_part)
        self.assertNotIn("ModelDaxOnly", sidebar_part)

        # 2. Flat grouping with include_models=False, include_etl=True -> Semantic Models badge is 0
        cfg_flat = DocGenConfig(include_models=False, include_etl=True, workspace_grouping="flat")
        ws_flat = WorkspaceDocGenerator(cfg_flat)
        html_flat = ws_flat.generate_all_html_documents(scan)["index.html"]
        sidebar_flat = html_flat.split('<nav class="sidebar-nav">', 1)[1].split("</nav>", 1)[0]
        self.assertRegex(sidebar_flat, r'<span>Semantic Models</span>\s*<span class="sidebar-badge">0</span>')
        self.assertIn("Staging_Orders", sidebar_flat)
        self.assertNotIn("ModelDaxOnly", sidebar_flat)
        self.assertNotIn("Model Overview", sidebar_flat)

    def test_no_nested_same_quote_inside_fstrings(self):
        """Guard test: forbids PEP 701 quote reuse inside f-string {...} for Python 3.8-3.11 & highlighter compat."""
        import ast
        import tokenize

        pkg_root = Path(__file__).resolve().parent.parent
        scan_roots = [pkg_root / "pbip_doc", pkg_root / "tests"]
        scanned_files = 0
        violations = []

        for s_root in scan_roots:
            if not s_root.exists():
                continue
            for py_file in sorted(s_root.rglob("*.py")):
                if any(part in ("__pycache__", ".venv", "build") for part in py_file.parts):
                    continue
                scanned_files += 1
                src_text = py_file.read_text(encoding="utf-8")
                ast.parse(src_text, filename=str(py_file))

                if hasattr(tokenize, "FSTRING_START"):
                    with py_file.open("rb") as fh:
                        tokens = list(tokenize.tokenize(fh.readline))
                    stack = []
                    for tok in tokens:
                        if tok.type == tokenize.FSTRING_START:
                            quote = tok.string.lstrip("fFrRuUbB")
                            for outer_q, depth, f_line in stack:
                                if depth > 0 and outer_q[0] in quote:
                                    rel = py_file.relative_to(pkg_root).as_posix()
                                    violations.append(
                                        f"{rel}:{tok.start[0]} (f-start line {f_line}, outer={outer_q!r}): {tok.string}"
                                    )
                            stack.append((quote, 0, tok.start[0]))
                        elif tok.type == tokenize.FSTRING_END:
                            if stack:
                                stack.pop()
                        elif stack:
                            cur_q, cur_depth, cur_line = stack[-1]
                            if tok.type == tokenize.OP and tok.string == "{":
                                stack[-1] = (cur_q, cur_depth + 1, cur_line)
                            elif tok.type == tokenize.OP and tok.string == "}":
                                stack[-1] = (cur_q, max(0, cur_depth - 1), cur_line)
                            elif tok.type in (tokenize.STRING, tokenize.FSTRING_MIDDLE):
                                for outer_q, depth, f_line in stack:
                                    if depth > 0 and outer_q[0] in tok.string:
                                        rel = py_file.relative_to(pkg_root).as_posix()
                                        violations.append(
                                            f"{rel}:{tok.start[0]} (f-start line {f_line}, outer={outer_q!r}): {tok.string}"
                                        )

        self.assertGreater(scanned_files, 0, msg="Expected Python files under pbip_doc/ and tests/")
        self.assertEqual(violations, [], msg="PEP 701 nested f-string quotes found:\n" + "\n".join(violations))

    def test_arc019_upstream_semantic_model_etl_lineage_and_markdown(self):
        """ARC-019: Canonical remote model metadata, cross-linking, Dataflow Overview, and ETL Expression Markdown."""
        from pbip_doc.codebase_scanner import CodebaseScanner
        from pbip_doc.docgen.config import DocGenConfig
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.markdown.dataflow import DataflowDocBuilder
        from pbip_doc.docgen.link_resolver import PublicationScope
        from pbip_doc.docgen.route_manifest import RouteManifest
        from pbip_doc.model_schema import (
            MeasureDefinition,
            TableDefinition,
            TableRole,
            TableRoleClassification,
        )

        # 1. Domain parsing: Power BI Semantic Model + DirectQuery to AS + InheritedEntity reconciliation
        parser = PBIPParser()
        t_inherited = TableDefinition(
            name="Fact_Sales",
            role=TableRole.UNKNOWN,
            classification_reasoning=TableRoleClassification(TableRole.UNKNOWN, 0.0),
            source_type="InheritedEntity",
            is_inherited=True,
            inherited_entity_name="Fact_Sales",
            inherited_expression_source="DirectQuery to AS - Corporate_DW",
        )
        m_ext = MeasureDefinition(
            name="Total Sales",
            table="Fact_Sales",
            dax_expression='EXTERNALMEASURE("Total Sales", INTEGER, "DirectQuery to AS - Corporate_DW")',
            is_inherited=True,
            is_external_measure=True,
        )
        raw_exprs = {
            "DirectQuery to AS - Corporate_DW": {
                "m_code": 'let Source = AnalysisServices.Database("powerbi://api.powerbi.com/v1.0/myorg/Corp", "Corporate_DW") in Source',
                "target_table": None,
                "is_staging": True,
            }
        }
        model = parser.resolve_semantic_model(
            model_name="Composite_Sales",
            tables=[t_inherited],
            relationships=[],
            measures=[m_ext],
            raw_power_query_expressions=raw_exprs,
        )
        model_dict = model.to_dict()

        # Verify canonical PowerQuerySource fields & downstream_tables link
        self.assertEqual(len(model.expressions), 1)
        dq_expr = model.expressions[0]
        self.assertIn("Fact_Sales", dq_expr.downstream_tables)
        self.assertEqual(len(dq_expr.root_sources), 1)
        src = dq_expr.root_sources[0]
        self.assertEqual(src.source_type, "POWERBI_SEMANTIC_MODEL")
        self.assertTrue(src.is_remote_model)
        self.assertEqual(src.target_model_name, "Corporate_DW")
        self.assertIn("target_model_name", model_dict["expressions"][0]["root_sources"][0])
        self.assertEqual(model_dict["expressions"][0]["root_sources"][0]["target_model_name"], "Corporate_DW")

        # 2. Standalone Markdown (upstream NOT in workspace -> External / Remote, zero broken links)
        cfg = DocGenConfig()
        df_md_ext = DataflowDocBuilder(model_dict, cfg, project_name="Composite_Sales").build_markdown()
        self.assertIn("Inherited Entity (DirectQuery)", df_md_ext)
        self.assertIn("`Semantic Model`", df_md_ext)
        self.assertIn("External / Remote", df_md_ext)
        self.assertIn("Fact_Sales", df_md_ext)
        self.assertIn("[Semantic Model: Corporate_DW]", df_md_ext)
        self.assertIn("➔", df_md_ext)

        expr_md_ext = ExpressionDocBuilder(
            model_dict["expressions"][0], model_dict, cfg, project_name="Composite_Sales"
        ).build_markdown()
        self.assertIn("**Upstream Semantic Model**", expr_md_ext)
        self.assertIn("External / Remote", expr_md_ext)
        self.assertIn("Power BI / Fabric Semantic Model", expr_md_ext)
        self.assertIn("Inherited Tables Fed (1)", expr_md_ext)
        self.assertIn("External Measures Linked", expr_md_ext)

        # 3. Workspace cross-linking via CodebaseScanner + RouteManifest -> deterministic relative link
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            up_dir = root / "Corporate_DW.SemanticModel" / "definition" / "tables"
            up_dir.mkdir(parents=True)
            (root / "Corporate_DW.SemanticModel" / "definition" / "model.tmdl").write_text("model Model\n", encoding="utf-8")
            (up_dir / "Fact_Sales.tmdl").write_text(
                "table Fact_Sales\n\tcolumn Amount\n\t\tdataType: decimal\n\tpartition Fact_Sales = m\n\t\tsource =\n\t\t\tlet Source = Sql.Database(\"srv\", \"dw\") in Source\n",
                encoding="utf-8",
            )
            comp_dir = root / "Composite_Sales.SemanticModel" / "definition"
            (comp_dir / "tables").mkdir(parents=True)
            (comp_dir / "model.tmdl").write_text("model Model\n", encoding="utf-8")
            (comp_dir / "expressions.tmdl").write_text(
                "expression 'DirectQuery to AS - Corporate_DW' =\n\tlet\n\t\tSource = AnalysisServices.Database(\"powerbi://api.powerbi.com/v1.0/myorg/Corp\", \"Corporate_DW\")\n\tin\n\t\tSource\n",
                encoding="utf-8",
            )
            (comp_dir / "tables" / "Fact_Sales.tmdl").write_text(
                "table Fact_Sales\n\tmeasure 'Total Sales' = EXTERNALMEASURE(\"Total Sales\", INTEGER, \"DirectQuery to AS - Corporate_DW\")\n\tcolumn Amount\n\t\tdataType: decimal\n\tpartition Fact_Sales = entity\n\t\tmode: directQuery\n\t\texpressionSource: 'DirectQuery to AS - Corporate_DW'\n",
                encoding="utf-8",
            )

            scan = CodebaseScanner(root, cfg).scan(populate_symbols=True)
            comp_dm = scan.get_model("Composite_Sales")
            self.assertIsNotNone(comp_dm)
            self.assertIsNotNone(comp_dm.model_obj)
            # Check target_model_slug resolved on expr.root_sources AND table.root_data_sources
            self.assertEqual(comp_dm.model_obj.expressions[0].root_sources[0].target_model_slug, "Corporate_DW")
            self.assertEqual(comp_dm.model_obj.tables[0].root_data_sources[0].target_model_slug, "Corporate_DW")

            manifest = RouteManifest.build(
                scan_result=scan,
                scope=PublicationScope.from_config(cfg),
                config=cfg,
                is_workspace=True,
            )
            comp_dict = comp_dm.model_obj.to_dict()
            df_md_ws = DataflowDocBuilder(comp_dict, cfg, project_name="Composite_Sales", route_manifest=manifest).build_markdown()
            self.assertIn("[**Corporate_DW**](../../Corporate_DW/README.md)", df_md_ws)
            self.assertIn("[Semantic Model: Corporate_DW](../../Corporate_DW/README.md)", df_md_ws)

            expr_md_ws = ExpressionDocBuilder(
                comp_dict["expressions"][0], comp_dict, cfg, project_name="Composite_Sales", route_manifest=manifest
            ).build_markdown()
            self.assertIn("**Upstream Semantic Model**: [**Corporate_DW**](../../Corporate_DW/README.md)", expr_md_ws)
            self.assertIn("../../Corporate_DW/tables/Fact_Sales.md", expr_md_ws)

    def test_dev086_dev087_function_canonical_metadata_and_markdown_table_sanitization(self):
        """DEV-086 & DEV-087: FunctionDefinition canonical fields, case-insensitive lookup, Variant default, and MD cell escaping."""
        from pbip_doc.docgen.config import DocGenConfig
        from pbip_doc.docgen.markdown.function import FunctionDocBuilder
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.utils import escape_markdown_table_cell, resolve_function_metadata
        from pbip_doc.model_schema import FunctionDefinition, FunctionParameter

        # 1. FunctionDefinition __post_init__ computes parameters_signature and normalizes return_type to Variant
        fn_auto = FunctionDefinition(
            name="fx_AutoSig",
            expression="x + y",
            parameters=[
                FunctionParameter(name="x", data_type="double"),
                FunctionParameter(name="y", data_type="double", is_optional=True, default_value="0"),
            ],
            return_type="",
            model_name="Finance_Model",
        )
        self.assertEqual(fn_auto.parameters_signature, "(x: double, y: double = 0)")
        self.assertEqual(fn_auto.return_type, "Variant")
        self.assertEqual(fn_auto.model_name, "Finance_Model")

        fn_empty = FunctionDefinition(name="fx_NoParams", expression="1", return_type=None)
        self.assertEqual(fn_empty.parameters_signature, "()")
        self.assertEqual(fn_empty.return_type, "Variant")

        # 2. resolve_function_metadata: Dumb Renderer (no parameters reconstruction), Variant default, case-insensitive lookup
        model_dict = {
            "model_name": "Corp_Model",
            "tables": [{"name": "Sales", "columns": []}],
            "functions": [
                {
                    "name": "fx_CaseTest",
                    "parameters_signature": "(a: int,\nb: text | null)",
                    "return_type": "",
                    "model_name": "Corp | Model\nProd",
                },
                {
                    "name": "fx_NoSigFixture",
                    "parameters": [{"name": "legacy_param", "data_type": "int"}],
                    "return_type": "INT",
                },
                {
                    "name": "fx_Caller",
                    "parameters_signature": "(v: double)",
                    "return_type": "DOUBLE",
                    "model_name": "Corp_Model",
                    "referenced_functions": ["FX_CASETEST"],
                    "downstream_functions": ["fx_CaseTest"],
                },
            ],
            "measures": [],
        }

        # Case-insensitive lookup + empty return_type -> "Variant"
        meta_ci = resolve_function_metadata(model_dict, "FX_CASETEST")
        self.assertEqual(meta_ci["return_type"], "Variant")
        self.assertEqual(meta_ci["parameters_signature"], "(a: int,\nb: text | null)")
        self.assertEqual(meta_ci["model_name"], "Corp | Model\nProd")

        # Dumb renderer does not reconstruct signature from parameters in docgen
        meta_nosig = resolve_function_metadata(model_dict, "fx_NoSigFixture")
        self.assertEqual(meta_nosig["parameters_signature"], "()")
        self.assertEqual(meta_nosig["return_type"], "INT")

        # Absent function -> "—"
        meta_missing = resolve_function_metadata(model_dict, "fx_DoesNotExist")
        self.assertEqual(meta_missing["return_type"], "—")
        self.assertEqual(meta_missing["parameters_signature"], "()")

        # 3. Markdown cell escaping in FunctionDocBuilder & MeasureDocBuilder (no broken newlines or unescaped pipes)
        self.assertEqual(escape_markdown_table_cell("a | b\r\nc\nd"), "a \\| b c d")

        fn_md = FunctionDocBuilder(model_dict["functions"][2], model_dict, DocGenConfig(), project_name="Corp_Model").build_markdown()
        self.assertIn("| Function | Parameters | Return Type | Data Model |", fn_md)
        expected_row_part = "| (a: int, b: text \\| null) | Variant | Corp \\| Model Prod |"
        self.assertIn(expected_row_part, fn_md)

        meas_data = {
            "name": "SafeKPI",
            "table": "Sales",
            "dax_expression": "fx_CaseTest(1, \"ok\")",
            "referenced_functions": ["FX_CASETEST"],
            "direct_measure_dependencies": [],
            "all_upstream_measures": [],
            "downstream_measures": [],
        }
        meas_md = MeasureDocBuilder(meas_data, model_dict, DocGenConfig(), project_name="Corp_Model").build_markdown()
        self.assertIn(expected_row_part, meas_md)

    def test_dev092_str_enum_leak_and_table_ref_zero404_guard(self):
        """DEV-092: (str, Enum).__str__ prevents TableRole.<VAL> leaks on Python >= 3.11 and guards _format_table_ref_* when target_tbl is None."""
        from pbip_doc.docgen.config import DocGenConfig
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.markdown.dataflow import DataflowDocBuilder
        from pbip_doc.docgen.html.expression import HtmlExpressionBuilder
        from pbip_doc.docgen.link_resolver import PublicationScope
        from pbip_doc.docgen.route_manifest import RouteManifest
        from pbip_doc.model_schema import Cardinality, CrossFilterDirection, TableRole

        # 1. All (str, Enum) classes in model_schema.py format to their string value (never ClassName.MEMBER)
        for enum_cls in (TableRole, Cardinality, CrossFilterDirection):
            for member in enum_cls:
                self.assertEqual(str(member), member.value)
                self.assertEqual(f"{member}", member.value)
                self.assertNotIn(enum_cls.__name__, f"{member}")

        # 2. DataflowDocBuilder & ExpressionDocBuilder Markdown never leak 'TableRole.'
        cfg = DocGenConfig()
        model_dict = {
            "model_name": "EnumTestModel",
            "tables": [
                {
                    "name": "DimCustomer",
                    "role": TableRole.DIMENSION,
                    "is_inherited": False,
                    "power_query_lineage": {
                        "query_name": "DimCustomer",
                        "steps": [{"step_name": "Source", "expression_preview": "Sql.Database(...)"}],
                        "direct_dependencies": [],
                    },
                    "root_data_sources": [],
                },
                {
                    "name": "FactSales",
                    "role": TableRole.FACT,
                    "is_inherited": False,
                    "power_query_lineage": {
                        "query_name": "FactSales",
                        "steps": [{"step_name": "Source", "expression_preview": "Sql.Database(...)"}],
                        "direct_dependencies": [],
                    },
                    "root_data_sources": [],
                },
            ],
            "expressions": [
                {
                    "query_name": "DimCustomer",
                    "target_table": "DimCustomer",
                    "is_staging": False,
                    "full_m_expression": "let Source = 1 in Source",
                    "steps": [],
                    "direct_dependencies": [],
                    "all_upstream_queries": [],
                    "downstream_queries": [],
                    "downstream_tables": ["DimCustomer"],
                    "root_sources": [],
                }
            ],
            "relationships": [],
            "measures": [],
            "functions": [],
        }

        df_md = DataflowDocBuilder(model_dict, cfg, project_name="EnumTestModel").build_markdown()
        self.assertNotIn("TableRole.", df_md)
        self.assertIn("`DIMENSION`", df_md)
        self.assertIn("`FACT`", df_md)

        expr_md = ExpressionDocBuilder(
            model_dict["expressions"][0], model_dict, cfg, project_name="EnumTestModel"
        ).build_markdown()
        self.assertNotIn("TableRole.", expr_md)

        # 3. _format_table_ref_md & _format_table_ref_html Zero-404 guard when target_tbl is None
        expr_with_missing = {
            "query_name": "q_Orphan",
            "target_table": None,
            "is_staging": True,
            "full_m_expression": "let Source = 1 in Source",
            "steps": [],
            "direct_dependencies": [],
            "all_upstream_queries": [],
            "downstream_queries": [],
            "downstream_tables": ["AbsentTable"],
            "root_sources": [],
        }
        md_builder_no_manifest = ExpressionDocBuilder(
            expr_with_missing, model_dict, cfg, project_name="EnumTestModel"
        )
        html_builder_no_manifest = HtmlExpressionBuilder(
            expr_with_missing, model_dict, cfg, project_name="EnumTestModel"
        )

        # Without route_manifest, absent table must degrade to plain code (Zero-404)
        self.assertEqual(md_builder_no_manifest._format_table_ref_md("AbsentTable"), "`AbsentTable`")
        self.assertEqual(html_builder_no_manifest._format_table_ref_html("AbsentTable"), "<code>AbsentTable</code>")
        downstream_md = md_builder_no_manifest.build_markdown()
        self.assertNotIn("AbsentTable.md", downstream_md)

        # With route_manifest that does NOT contain AbsentTable, still no link
        manifest = RouteManifest.build(
            model=model_dict,
            scope=PublicationScope.from_config(cfg),
            config=cfg,
            is_workspace=False,
        )
        md_builder_with_manifest = ExpressionDocBuilder(
            expr_with_missing, model_dict, cfg, project_name="EnumTestModel", route_manifest=manifest
        )
        html_builder_with_manifest = HtmlExpressionBuilder(
            expr_with_missing, model_dict, cfg, project_name="EnumTestModel", route_manifest=manifest
        )
        self.assertEqual(md_builder_with_manifest._format_table_ref_md("AbsentTable"), "`AbsentTable`")
        self.assertEqual(html_builder_with_manifest._format_table_ref_html("AbsentTable"), "<code>AbsentTable</code>")

        # When route_manifest explicitly confirms a route for a table absent from model['tables'], link IS emitted
        minimal_model = {"model_name": "EnumTestModel", "tables": [], "expressions": [], "measures": []}
        md_builder_route_ok = ExpressionDocBuilder(
            expr_with_missing, minimal_model, cfg, project_name="EnumTestModel", route_manifest=manifest
        )
        html_builder_route_ok = HtmlExpressionBuilder(
            expr_with_missing, minimal_model, cfg, project_name="EnumTestModel", route_manifest=manifest
        )
        self.assertEqual(md_builder_route_ok._format_table_ref_md("DimCustomer"), "[DimCustomer](../tables/DimCustomer.md)")
        self.assertEqual(
            html_builder_route_ok._format_table_ref_html("DimCustomer"),
            '<a href="../tables/DimCustomer.html"><code>DimCustomer</code></a>',
        )


if __name__ == "__main__":
    unittest.main()



