"""Unit tests for pbip_doc.measure_analyzer (Scope-Stack DAX Resolver)."""
import unittest

from pbip_doc.measure_analyzer import MeasureDependencyResolver
from pbip_doc.model_schema import (
    ColumnDefinition,
    FunctionDefinition,
    MeasureDefinition,
    TableDefinition,
    TableRole,
    TableRoleClassification,
)


def _make_table(name: str, cols, role: TableRole = TableRole.FACT) -> TableDefinition:
    return TableDefinition(
        name=name,
        role=role,
        classification_reasoning=TableRoleClassification(role, 1.0),
        columns=[ColumnDefinition(name=c, data_type="decimal") for c in cols],
    )


class TestMeasureAnalyzer(unittest.TestCase):

    def test_comments_inside_string_literals_do_not_truncate_references(self):
        tbl = _make_table("FactSales", ["Amount", "Url"])
        m_other = MeasureDefinition(name="Base Sales", table="FactSales", dax_expression="SUM(FactSales[Amount])")
        m_target = MeasureDefinition(
            name="Url Label",
            table="FactSales",
            dax_expression=(
                'VAR _u = "https://example.com//path -- not comment /* keep */"\n'
                'RETURN _u & " " & FORMAT([Base Sales], "#,0") + SUM(FactSales[Amount])'
            ),
        )
        resolver = MeasureDependencyResolver([m_other, m_target], [tbl])
        resolver.analyze()

        self.assertEqual(m_target.direct_measure_dependencies, ["Base Sales"])
        self.assertEqual(m_target.referenced_columns, [{"table": "FactSales", "column": "Amount"}])
        self.assertEqual(m_target.referenced_tables, ["FactSales"])

    def test_escaped_table_and_column_identifiers(self):
        tbl_client = _make_table("Client's Sales", ["Amount", "Col]1"])
        m = MeasureDefinition(
            name="Escaped Total",
            table="Client's Sales",
            dax_expression="SUM('Client''s Sales'[Amount]) + SUM('Client''s Sales'[Col]]1])",
        )
        resolver = MeasureDependencyResolver([m], [tbl_client])
        resolver.analyze()

        self.assertEqual(m.referenced_tables, ["Client's Sales"])
        self.assertEqual(
            m.referenced_columns,
            [
                {"table": "Client's Sales", "column": "Amount"},
                {"table": "Client's Sales", "column": "Col]1"},
            ],
        )

    def test_var_homonym_of_model_table_not_added_to_referenced_tables(self):
        tbl_sales = _make_table("Sales", ["Amount"])
        tbl_kpi = _make_table("KPI", [], role=TableRole.PARAMETER_UTILITY)
        m_other = MeasureDefinition(name="Other", table="KPI", dax_expression="100")
        m_calc = MeasureDefinition(
            name="VarShadowTest",
            table="KPI",
            dax_expression="VAR Sales = 10 RETURN Sales + [Other]",
        )
        resolver = MeasureDependencyResolver([m_other, m_calc], [tbl_sales, tbl_kpi])
        resolver.analyze()

        self.assertEqual(m_calc.direct_measure_dependencies, ["Other"])
        self.assertEqual(m_calc.referenced_tables, [])
        self.assertEqual(m_calc.referenced_columns, [])

    def test_table_var_propagates_scope_to_iterator(self):
        tbl_budget = _make_table("DimBudget", ["Amount"], role=TableRole.DIMENSION)
        tbl_sales = _make_table("FactSales", ["Amount", "Qty"], role=TableRole.FACT)
        tbl_kpi = _make_table("KPI", [], role=TableRole.PARAMETER_UTILITY)
        m = MeasureDefinition(
            name="Filtered Var Sum",
            table="KPI",
            dax_expression=(
                "VAR _f = FILTER(FactSales, FactSales[Qty] > 0)\n"
                "RETURN SUMX(_f, [Amount])"
            ),
        )
        resolver = MeasureDependencyResolver([m], [tbl_budget, tbl_sales, tbl_kpi])
        resolver.analyze()

        # Even though DimBudget < FactSales lexicographically and also owns [Amount],
        # VAR _f carries FactSales into SUMX(_f, [Amount]).
        self.assertEqual(m.referenced_tables, ["FactSales"])
        self.assertEqual(
            m.referenced_columns,
            [
                {"table": "FactSales", "column": "Amount"},
                {"table": "FactSales", "column": "Qty"},
            ],
        )

    def test_nested_table_functions_scope_disambiguation(self):
        tbl_budget = _make_table("DimBudget", ["Amount", "Price"], role=TableRole.DIMENSION)
        tbl_prod = _make_table("DimProduct", ["Category", "Price", "Active"], role=TableRole.DIMENSION)
        tbl_sales = _make_table("FactSales", ["Amount", "Qty", "Price"], role=TableRole.FACT)
        tbl_kpi = _make_table("KPI", [], role=TableRole.PARAMETER_UTILITY)

        m_sumx_filter = MeasureDefinition(
            name="SumxFilter",
            table="KPI",
            dax_expression="SUMX(FILTER(FactSales, [Qty] > 0), [Amount])",
        )
        m_addcols_summarize = MeasureDefinition(
            name="AddColsSummarize",
            table="KPI",
            dax_expression='COUNTROWS(ADDCOLUMNS(SUMMARIZE(FactSales, DimProduct[Category]), "NewCol", [Amount]))',
        )
        m_topn_filter = MeasureDefinition(
            name="TopNFilter",
            table="KPI",
            dax_expression="SUMX(TOPN(5, FILTER(DimProduct, [Active] = 1), [Price]), [Price])",
        )
        # Nested iterators over two tables that both own [Amount]
        m_nested_diff = MeasureDefinition(
            name="NestedDifferentScopes",
            table="KPI",
            dax_expression="SUMX(FactSales, [Amount] + SUMX(DimBudget, [Amount]))",
        )

        resolver = MeasureDependencyResolver(
            [m_sumx_filter, m_addcols_summarize, m_topn_filter, m_nested_diff],
            [tbl_budget, tbl_prod, tbl_sales, tbl_kpi],
        )
        resolver.analyze()

        self.assertEqual(
            m_sumx_filter.referenced_columns,
            [
                {"table": "FactSales", "column": "Amount"},
                {"table": "FactSales", "column": "Qty"},
            ],
        )
        self.assertEqual(
            m_addcols_summarize.referenced_columns,
            [
                {"table": "DimProduct", "column": "Category"},
                {"table": "FactSales", "column": "Amount"},
            ],
        )
        self.assertEqual(
            m_topn_filter.referenced_columns,
            [
                {"table": "DimProduct", "column": "Active"},
                {"table": "DimProduct", "column": "Price"},
            ],
        )
        self.assertEqual(
            m_nested_diff.referenced_columns,
            [
                {"table": "DimBudget", "column": "Amount"},
                {"table": "FactSales", "column": "Amount"},
            ],
        )

    def test_case_insensitive_measure_lookup_and_self_reference_exclusion(self):
        tbl_sales = _make_table("Sales", ["Amount"])
        m_base = MeasureDefinition(
            name="Total Sales",
            table="Sales",
            dax_expression="SUM(Sales[Amount])",
        )
        m_naked_ci = MeasureDefinition(
            name="Double Sales",
            table="Sales",
            dax_expression="[total sales] * 2",
        )
        m_qual_ci = MeasureDefinition(
            name="Triple Sales",
            table="Sales",
            dax_expression="'Sales'[TOTAL SALES] * 3",
        )
        m_self = MeasureDefinition(
            name="Self Guard",
            table="Sales",
            dax_expression="IF(ISBLANK([self guard]), [total sales], 0)",
        )
        resolver = MeasureDependencyResolver(
            [m_base, m_naked_ci, m_qual_ci, m_self],
            [tbl_sales],
        )
        resolver.analyze()

        self.assertEqual(m_naked_ci.direct_measure_dependencies, ["Total Sales"])
        self.assertEqual(m_qual_ci.direct_measure_dependencies, ["Total Sales"])
        self.assertEqual(m_self.direct_measure_dependencies, ["Total Sales"])
        self.assertNotIn("Self Guard", m_self.direct_measure_dependencies)

    def test_temporary_aliases_and_unknown_naked_brackets_ignored_safely(self):
        tbl_sales = _make_table("FactSales", ["Amount"])
        m = MeasureDefinition(
            name="WithAliases",
            table="FactSales",
            dax_expression=(
                'VAR _t = ADDCOLUMNS(FactSales, "@Total", [Amount] * 2, "TempAlias", 1)\n'
                "RETURN SUMX(_t, [@Total] + [TempAlias])"
            ),
        )
        resolver = MeasureDependencyResolver([m], [tbl_sales])
        resolver.analyze()

        self.assertEqual(m.direct_measure_dependencies, [])
        self.assertEqual(m.referenced_tables, ["FactSales"])
        self.assertEqual(m.referenced_columns, [{"table": "FactSales", "column": "Amount"}])

    def test_udf_invocations_and_malformed_dax_resilience(self):
        tbl_sales = _make_table("FactSales", ["Amount"])
        fn_div = FunctionDefinition(name="SafeDivide", expression="DIVIDE(a, b)")
        fn_quoted = FunctionDefinition(name="Tax Calc", expression="x * 0.22")
        fn_bracket = FunctionDefinition(name="BracketFn", expression="x + 1")
        m = MeasureDefinition(
            name="UseUdfs",
            table="FactSales",
            dax_expression=(
                "MyNS.SafeDivide(SUM(FactSales[Amount]), 10) "
                "+ 'Tax Calc'(5) + [BracketFn](1) + )))"
            ),
        )
        resolver = MeasureDependencyResolver(
            [m], [tbl_sales], functions=[fn_div, fn_quoted, fn_bracket]
        )
        resolver.analyze()

        self.assertEqual(m.referenced_functions, ["BracketFn", "SafeDivide", "Tax Calc"])
        self.assertEqual(m.referenced_columns, [{"table": "FactSales", "column": "Amount"}])


if __name__ == "__main__":
    unittest.main()
