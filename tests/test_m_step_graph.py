"""
Unit tests for the Power Query M Step Graph and Intra-Query Analyzer (m_step_graph.py).
100% Python Standard Library implementation.
"""

import unittest
from pbip_doc.m_parser import parse_m
from pbip_doc.m_step_graph import MStepGraph
from pbip_doc.m_lineage import MLineageResolver


class TestMStepGraph(unittest.TestCase):
    def test_backward_slicing_isolates_dead_steps(self):
        code = """let
    Source = Sql.Database("myserver", "mydb"),
    DeadStep1 = Table.SelectRows(Source, each [Amount] < 0),
    DeadStep2 = Table.AddColumn(DeadStep1, "Negative", each true),
    ActiveStep = Table.SelectRows(Source, each [Amount] >= 0),
    Final = Table.TransformColumnTypes(ActiveStep, {{"Amount", type number}})
in
    Final"""
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code)

        active_names = [s.name for s in graph.active_steps]
        unused_names = [s.name for s in graph.unused_steps]

        self.assertEqual(active_names, ["Source", "ActiveStep", "Final"])
        self.assertEqual(unused_names, ["DeadStep1", "DeadStep2"])

        unused_lineage = graph.get_unused_steps()
        self.assertEqual(len(unused_lineage), 2)
        self.assertIn("Unused", unused_lineage[0].operation)

    def test_cross_join_via_add_column(self):
        code = """let
    Source = Customers,
    #"Cross Joined Products" = Table.AddColumn(Source, "ProductsData", each Products),
    #"Expanded Products" = Table.ExpandTableColumn(#"Cross Joined Products", "ProductsData", {"ProductID", "Price"}, {"Product ID", "Unit Price"})
in
    #"Expanded Products" """
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code, known_query_names={"Customers", "Products"})

        # Check merge detection
        self.assertEqual(len(graph.merges), 1)
        merge = graph.merges[0]
        self.assertEqual(merge.joined_query, "Products")
        self.assertEqual(merge.join_kind, "CrossJoin")
        self.assertTrue(merge.is_cross_join)
        self.assertEqual(merge.expanded_columns, ["Product ID", "Unit Price"])

        # Check column transformations
        self.assertIn("Product ID", graph.column_transformations)
        self.assertIn("Cross Joined from Products", graph.column_transformations["Product ID"].operation)
        self.assertEqual(graph.column_transformations["Product ID"].source_table, "Products")

    def test_add_column_with_parameter_is_not_cross_join(self):
        code = """let
    Source = Customers,
    #"Added Flag" = Table.AddColumn(Source, "ErrorFlag", each ForceError)
in
    #"Added Flag" """
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code, known_query_names={"Customers", "ForceError"}, known_parameter_names={"ForceError"})

        # Must NOT be detected as a merge/cross join
        self.assertEqual(len(graph.merges), 0)
        self.assertIn("ErrorFlag", graph.column_transformations)
        self.assertEqual(graph.column_transformations["ErrorFlag"].operation, "Calculated Column")

    def test_aggregate_table_column_support(self):
        code = """let
    Source = Orders,
    #"Merged Details" = Table.NestedJoin(Source, {"OrderID"}, OrderDetails, {"OrderID"}, "Details", JoinKind.LeftOuter),
    #"Aggregated Details" = Table.AggregateTableColumn(#"Merged Details", "Details", {{"Quantity", List.Sum, "Total Quantity"}, {"Amount", List.Average, "Avg Amount"}})
in
    #"Aggregated Details" """
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code, known_query_names={"Orders", "OrderDetails"})

        self.assertEqual(len(graph.merges), 1)
        self.assertEqual(graph.merges[0].joined_query, "OrderDetails")
        self.assertEqual(graph.merges[0].expanded_columns, ["Total Quantity", "Avg Amount"])

        self.assertIn("Total Quantity", graph.column_transformations)
        self.assertIn("Aggregated from OrderDetails", graph.column_transformations["Total Quantity"].operation)
        self.assertEqual(graph.column_transformations["Total Quantity"].source_column, "Quantity")

        self.assertIn("Avg Amount", graph.column_transformations)
        self.assertEqual(graph.column_transformations["Avg Amount"].source_column, "Amount")

    def test_rename_column_chain_resolution(self):
        code = """let
    Source = Sql.Database("server", "db"),
    #"Added Col" = Table.AddColumn(Source, "GrossAmount", each [Qty] * [Price]),
    #"Renamed Col" = Table.RenameColumns(#"Added Col", {{"GrossAmount", "Total Sales"}})
in
    #"Renamed Col" """
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code)

        # "GrossAmount" should be resolved forward to "Total Sales"
        self.assertNotIn("GrossAmount", graph.column_transformations)
        self.assertIn("Total Sales", graph.column_transformations)
        tf = graph.column_transformations["Total Sales"]
        self.assertEqual(tf.source_column, "GrossAmount")
        self.assertIn("[Qty] * [Price]", tf.m_expression)
        self.assertIn("Renamed from [GrossAmount]", tf.m_expression)

    def test_physical_navigation_extraction(self):
        code = """let
    Source = Sql.Database("prod-server.database.windows.net", "SalesDWH"),
    Navigation = Source{[Schema="sales", Item="FactOrders"]}[Data]
in
    Navigation"""
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code)

        self.assertEqual(len(graph.root_sources), 1)
        src = graph.root_sources[0]
        self.assertEqual(src.source_type, "SQL_SERVER")
        self.assertEqual(src.server, "prod-server.database.windows.net")
        self.assertEqual(src.database, "SalesDWH")
        self.assertEqual(src.endpoint_or_path, "sales.FactOrders")
        self.assertIn("[sales.FactOrders]", src.connection_string)

    def test_native_query_extraction(self):
        code = """let
    Source = Sql.Database("srv", "db"),
    Query = Value.NativeQuery(Source, "SELECT OrderID, Amount FROM dbo.Orders WHERE Status = 'A'")
in
    Query"""
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code)

        native_src = [s for s in graph.root_sources if s.source_type == "SQL_NATIVE_QUERY"]
        self.assertEqual(len(native_src), 1)
        self.assertIn("SELECT OrderID, Amount FROM dbo.Orders", native_src[0].raw_snippet)

    def test_custom_function_metadata(self):
        code = '(x as number, optional y as text) as number => x + 1'
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code)

        self.assertTrue(graph.is_custom_function)
        self.assertEqual(graph.function_return_type, "number")
        self.assertEqual(len(graph.function_parameters), 2)
        self.assertEqual(graph.function_parameters[0].name, "x")
        self.assertFalse(graph.function_parameters[0].is_optional)
        self.assertEqual(graph.function_parameters[1].name, "y")
        self.assertTrue(graph.function_parameters[1].is_optional)

    def test_lineage_steps_with_scope_and_details(self):
        code = """let
    Source = Sql.Database("server", "db"),
    #"Filtered Rows" = Table.SelectRows(Source, each [Amount] > 0),
    #"Added Flag" = Table.AddColumn(#"Filtered Rows", "ErrorFlag", each ForceError),
    #"Selected Cols" = Table.SelectColumns(#"Added Flag", {"OrderID", "ErrorFlag"})
in
    #"Selected Cols" """
        ast = parse_m(code)
        graph = MStepGraph(ast, raw_code=code, known_query_names={"ForceError"}, known_parameter_names={"ForceError"})

        steps = graph.get_lineage_steps()
        self.assertEqual(len(steps), 4)

        # Step 3: Added Flag
        step3 = steps[2]
        self.assertEqual(step3.step_name, "Added Flag")
        self.assertEqual(step3.operation, "Calculated Column")
        self.assertEqual(step3.transformed_column, "ErrorFlag")
        self.assertEqual(step3.referenced_queries, ["ForceError"])
        self.assertIn("ForceError", step3.details)

        # Step 4: Selected Cols
        step4 = steps[3]
        self.assertEqual(step4.step_name, "Selected Cols")
        self.assertIn("OrderID, ErrorFlag", step4.transformed_column)

    def test_parentheses_preservation_in_m_formulas(self):
        from pbip_doc.m_step_graph import _ast_to_raw_snippet

        # 1. Arithmetic operator precedence: (A + B) / C
        code_arith = "(A + B) / C"
        ast_arith = parse_m(code_arith)
        self.assertEqual(_ast_to_raw_snippet(ast_arith), "(A + B) / C")

        # 2. Nested boolean condition in if expression
        code_if = 'if ((TableToFail = "Products" and RandomError = "TRUE") or ForceError = "TRUE") then error "Forced Error" else Products_table'
        ast_if = parse_m(code_if)
        snippet = _ast_to_raw_snippet(ast_if)
        self.assertIn('((TableToFail = "Products" and RandomError = "TRUE") or ForceError = "TRUE")', snippet)

    def test_extended_cloud_and_dataflow_connectors(self):
        cases = [
            (
                'let Source = PowerBI.Dataflows(null) in Source',
                "POWERBI_DATAFLOWS",
                None,
                None,
                None,
            ),
            (
                'let Source = PowerPlatform.Dataflows([]) in Source',
                "POWERPLATFORM_DATAFLOWS",
                None,
                None,
                None,
            ),
            (
                'let Source = Databricks.Catalogs("adb-123.azuredatabricks.net", "/sql/1.0/warehouses/wh1") in Source',
                "DATABRICKS",
                "adb-123.azuredatabricks.net",
                "/sql/1.0/warehouses/wh1",
                None,
            ),
            (
                'let Source = Databricks.Query("adb-123.azuredatabricks.net", "/sql/1.0/warehouses/wh1")("SELECT 1") in Source',
                "DATABRICKS",
                "adb-123.azuredatabricks.net",
                "/sql/1.0/warehouses/wh1",
                None,
            ),
            (
                'let Source = SharePoint.Contents("https://contoso.sharepoint.com/sites/BI") in Source',
                "SHAREPOINT",
                None,
                None,
                "https://contoso.sharepoint.com/sites/BI",
            ),
            (
                'let Source = Lakehouse.Contents(null) in Source',
                "FABRIC_LAKEHOUSE",
                None,
                None,
                None,
            ),
            (
                'let Source = Lakehouse.Contents(null), Nav = Source{[Item="Sales"]}[Data] in Nav',
                "FABRIC_LAKEHOUSE",
                None,
                None,
                "Sales",
            ),
            (
                'let Source = Warehouse.Contents(null) in Source',
                "FABRIC_WAREHOUSE",
                None,
                None,
                None,
            ),
        ]
        for code, expected_type, expected_server, expected_db, expected_ep in cases:
            ast = parse_m(code)
            graph = MStepGraph(ast, raw_code=code)
            self.assertEqual(len(graph.root_sources), 1, f"Failed for: {code}")
            src = graph.root_sources[0]
            self.assertEqual(src.source_type, expected_type, f"Failed for: {code}")
            self.assertEqual(src.server, expected_server, f"Failed for: {code}")
            self.assertEqual(src.database, expected_db, f"Failed for: {code}")
            self.assertEqual(src.endpoint_or_path, expected_ep, f"Failed for: {code}")
            steps = graph.get_lineage_steps()
            self.assertEqual(steps[0].operation, "Source Connection", f"Failed op for: {code}")

    def test_extended_enterprise_db_and_driver_connectors(self):
        cases = [
            (
                'let Source = SapHana.Database("hana.corp.local:30015", [Implementation="2.0"]) in Source',
                "SAP_HANA",
                "hana.corp.local:30015",
                None,
                None,
            ),
            (
                'let Source = SapBusinessWarehouse.Cubes("bw.corp.local", "00", "100") in Source',
                "SAP_BW",
                "bw.corp.local",
                None,
                None,
            ),
            (
                'let Source = AmazonRedshift.Database("rs.cluster.amazonaws.com", "analytics") in Source',
                "AMAZON_REDSHIFT",
                "rs.cluster.amazonaws.com",
                "analytics",
                None,
            ),
            (
                'let Source = Teradata.Database("td.corp.local", [HierarchicalNavigation=true]) in Source',
                "TERADATA",
                "td.corp.local",
                None,
                None,
            ),
            (
                'let Source = OleDb.DataSource("Provider=SQLOLEDB;Data Source=srv;Initial Catalog=db") in Source',
                "OLEDB",
                None,
                None,
                "Provider=SQLOLEDB;Data Source=srv;Initial Catalog=db",
            ),
        ]
        for code, expected_type, expected_server, expected_db, expected_ep in cases:
            ast = parse_m(code)
            graph = MStepGraph(ast, raw_code=code)
            self.assertEqual(len(graph.root_sources), 1, f"Failed for: {code}")
            src = graph.root_sources[0]
            self.assertEqual(src.source_type, expected_type, f"Failed for: {code}")
            self.assertEqual(src.server, expected_server, f"Failed for: {code}")
            self.assertEqual(src.database, expected_db, f"Failed for: {code}")
            self.assertEqual(src.endpoint_or_path, expected_ep, f"Failed for: {code}")
            steps = graph.get_lineage_steps()
            self.assertEqual(steps[0].operation, "Source Connection", f"Failed op for: {code}")

    def test_file_wrapper_connectors_and_lineage_dedup(self):
        parquet_code = 'let Source = Parquet.Document(File.Contents("C:\\Data\\sales.parquet")) in Source'
        json_code = 'let Source = Json.Document(Web.Contents("https://api.example.com/v1/items.json")) in Source'
        xml_code = 'let Source = Xml.Tables(File.Contents("C:\\Data\\config.xml")) in Source'

        for code, expected_type, expected_path in [
            (parquet_code, "PARQUET_FILE", "C:\\Data\\sales.parquet"),
            (json_code, "JSON_FILE", "https://api.example.com/v1/items.json"),
            (xml_code, "XML_FILE", "C:\\Data\\config.xml"),
        ]:
            ast = parse_m(code)
            graph = MStepGraph(ast, raw_code=code)
            matching = [s for s in graph.root_sources if s.source_type == expected_type]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0].endpoint_or_path, expected_path)
            self.assertEqual(matching[0].connection_string, expected_path)
            self.assertEqual(graph.get_lineage_steps()[0].operation, "Source Connection")

        # Verify MLineageResolver deduplicates local & remote wrapper cleanly
        resolver = MLineageResolver(
            {
                "SalesParquet": {"m_code": parquet_code, "target_table": "SalesParquet", "is_staging": False},
                "ItemsJson": {"m_code": json_code, "target_table": "ItemsJson", "is_staging": False},
                "ConfigXml": {"m_code": xml_code, "target_table": "ConfigXml", "is_staging": False},
            }
        )
        p_node = resolver.get_lineage_for_table("SalesParquet")
        self.assertEqual(len(p_node.root_sources), 1)
        self.assertEqual(p_node.root_sources[0].source_type, "PARQUET_FILE")
        self.assertEqual(p_node.root_sources[0].endpoint_or_path, "C:\\Data\\sales.parquet")

        j_node = resolver.get_lineage_for_table("ItemsJson")
        self.assertEqual(len(j_node.root_sources), 1)
        self.assertEqual(j_node.root_sources[0].source_type, "JSON_FILE")
        self.assertEqual(j_node.root_sources[0].endpoint_or_path, "https://api.example.com/v1/items.json")

        x_node = resolver.get_lineage_for_table("ConfigXml")
        self.assertEqual(len(x_node.root_sources), 1)
        self.assertEqual(x_node.root_sources[0].source_type, "XML_FILE")
        self.assertEqual(x_node.root_sources[0].endpoint_or_path, "C:\\Data\\config.xml")

    def test_native_query_preserves_physical_source_without_fake_args0_source(self):
        # Case 1: target is a preceding step identifier (Source) + navigation
        code_step_ref = """let
    Source = Sql.Database("prod-sql.corp", "FinanceDB"),
    Nav = Source{[Schema="dbo", Item="FactGL"]}[Data],
    Query = Value.NativeQuery(Nav, "SELECT * FROM dbo.FactGL WHERE Year = 2025")
in
    Query"""
        graph1 = MStepGraph(parse_m(code_step_ref), raw_code=code_step_ref)
        self.assertEqual(len(graph1.root_sources), 2)
        sql_srcs = [s for s in graph1.root_sources if s.source_type == "SQL_SERVER"]
        nq_srcs = [s for s in graph1.root_sources if s.source_type == "SQL_NATIVE_QUERY"]
        self.assertEqual(len(sql_srcs), 1)
        self.assertEqual(sql_srcs[0].server, "prod-sql.corp")
        self.assertEqual(sql_srcs[0].database, "FinanceDB")
        self.assertEqual(sql_srcs[0].endpoint_or_path, "dbo.FactGL")
        self.assertEqual(len(nq_srcs), 1)
        self.assertIn("SELECT * FROM dbo.FactGL", nq_srcs[0].raw_snippet)
        # Ensure args[0] ("Nav" / "Source") never leaked as a fake connection_string or endpoint
        for s in graph1.root_sources:
            self.assertNotEqual(s.connection_string, "Nav")
            self.assertNotEqual(s.connection_string, "Source")
            self.assertNotEqual(s.endpoint_or_path, "Nav")
            self.assertNotEqual(s.endpoint_or_path, "Source")

        # Case 2: target is an inline connector invocation inside Value.NativeQuery
        code_inline = 'let Query = Value.NativeQuery(PostgreSQL.Database("pg.corp", "dwh"), "SELECT 1") in Query'
        graph2 = MStepGraph(parse_m(code_inline), raw_code=code_inline)
        self.assertEqual(len(graph2.root_sources), 2)
        pg_srcs = [s for s in graph2.root_sources if s.source_type == "POSTGRESQL"]
        nq_srcs2 = [s for s in graph2.root_sources if s.source_type == "SQL_NATIVE_QUERY"]
        self.assertEqual(len(pg_srcs), 1)
        self.assertEqual(pg_srcs[0].server, "pg.corp")
        self.assertEqual(pg_srcs[0].database, "dwh")
        self.assertEqual(len(nq_srcs2), 1)
        self.assertIsNone(nq_srcs2[0].endpoint_or_path)


if __name__ == "__main__":
    unittest.main()

