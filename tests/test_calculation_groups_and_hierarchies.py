import unittest
from pathlib import Path
import tempfile

from pbip_doc import (
    PBIPParser,
    CalculationItemDefinition,
    HierarchyDefinition,
    HierarchyLevelDefinition,
    DocGenConfig,
)
from pbip_doc.docgen.html.table import HtmlTableBuilder
from pbip_doc.docgen.markdown.table import TableDocBuilder
from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
from pbip_doc.docgen.markdown.measure import MeasureDocBuilder


class TestCalculationGroupsAndHierarchies(unittest.TestCase):
    def setUp(self):
        self.parser = PBIPParser()

    def test_tmdl_parsing_calc_group_hierarchies_dynamic_format_sort_summarize(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = Path(tmpdir) / "definition"
            tables_dir = def_dir / "tables"
            tables_dir.mkdir(parents=True)

            (def_dir / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")

            # Date table with sortByColumn, summarizeBy, hierarchy, and measure with multiline formatStringDefinition
            (tables_dir / "Date.tmdl").write_text(
                """table Date
\tlineageTag: 11111111-1111-1111-1111-111111111111

\tcolumn MonthName
\t\tdataType: string
\t\tsummarizeBy: none
\t\tsortByColumn: 'Month Number'

\tcolumn 'Month Number'
\t\tdataType: int64
\t\tsummarizeBy: none

\tcolumn Year
\t\tdataType: int64
\t\tsummarizeBy: count

\tmeasure 'Dynamic Sales' =
\t\t\tSUM(Sales[Amount])
\t\tformatString: #,0
\t\tformatStringDefinition =
\t\t\tIF(SELECTEDVALUE(Currency[Code]) = "EUR", "€#,0", "$#,0")

\tmeasure 'Backtick Format' = SUM(Sales[Qty])
\t\tformatStringDefinition = ```dax
\t\t\t"#,0.0"
\t\t```

\t/// Calendar drilldown
\thierarchy Calendar
\t\tdisplayFolder: Time
\t\tisHidden

\t\tlevel Month
\t\t\tordinal: 1
\t\t\tcolumn: MonthName

\t\tlevel Year
\t\t\tordinal: 0
\t\t\tcolumn: Year
\t\t\tdescription: "Calendar Year"

\tpartition Date-p = m
\t\tmode: import
\t\tsource = let Source = #table({}, {}) in Source
""",
                encoding="utf-8",
            )

            # Calculation Group table
            (tables_dir / "Time Intelligence.tmdl").write_text(
                """table 'Time Intelligence'
\tlineageTag: 22222222-2222-2222-2222-222222222222

\tcalculationGroup
\t\tprecedence: 20

\t\tcalculationItem YTD = CALCULATE(SELECTEDMEASURE(), DATESYTD('Date'[Date]))
\t\t\tordinal: 1
\t\t\tdescription: "Year to Date"

\t\tcalculationItem Current = SELECTEDMEASURE()
\t\t\tordinal: 0

\t\tcalculationItem 'YoY %' = DIVIDE(SELECTEDMEASURE() - [PY], [PY])
\t\t\tordinal: 2
\t\t\tformatStringDefinition = "0.0%;-0.0%;0.0%"

\tcolumn 'Time Calculation'
\t\tdataType: string

\tpartition 'Partition_TI' = calculationGroup
""",
                encoding="utf-8",
            )

            model = self.parser.parse_tmdl_dir(str(def_dir), model_name="TestModel")

            date_tbl = next(t for t in model.tables if t.name == "Date")
            month_col = next(c for c in date_tbl.columns if c.name == "MonthName")
            self.assertEqual(month_col.sort_by_column, "Month Number")
            self.assertEqual(month_col.summarize_by, "none")

            year_col = next(c for c in date_tbl.columns if c.name == "Year")
            self.assertEqual(year_col.summarize_by, "count")
            self.assertIsNone(year_col.sort_by_column)

            self.assertEqual(len(date_tbl.hierarchies), 1)
            h = date_tbl.hierarchies[0]
            self.assertIsInstance(h, HierarchyDefinition)
            self.assertEqual(h.name, "Calendar")
            self.assertTrue(h.is_hidden)
            self.assertEqual(h.display_folder, "Time")
            self.assertEqual(h.description, "Calendar drilldown")
            self.assertEqual([lv.name for lv in h.levels], ["Year", "Month"])
            self.assertEqual(h.levels[0].column, "Year")
            self.assertEqual(h.levels[0].ordinal, 0)
            self.assertEqual(h.levels[0].description, "Calendar Year")
            self.assertEqual(h.levels[1].column, "MonthName")
            self.assertEqual(h.levels[1].ordinal, 1)

            dyn_m = next(m for m in model.measures if m.name == "Dynamic Sales")
            self.assertEqual(dyn_m.format_string, "#,0")
            self.assertEqual(
                dyn_m.format_string_definition,
                'IF(SELECTEDVALUE(Currency[Code]) = "EUR", "€#,0", "$#,0")',
            )
            bt_m = next(m for m in model.measures if m.name == "Backtick Format")
            self.assertEqual(bt_m.format_string_definition, '"#,0.0"')

            ti_tbl = next(t for t in model.tables if t.name == "Time Intelligence")
            self.assertEqual(ti_tbl.source_type, "CalculationGroup")
            self.assertEqual(ti_tbl.calculation_group_precedence, 20)
            self.assertEqual([ci.name for ci in ti_tbl.calculation_items], ["Current", "YTD", "YoY %"])
            self.assertIsInstance(ti_tbl.calculation_items[0], CalculationItemDefinition)
            self.assertEqual(ti_tbl.calculation_items[1].description, "Year to Date")
            self.assertEqual(ti_tbl.calculation_items[2].format_string_definition, '"0.0%;-0.0%;0.0%"')

    def test_tmsl_bim_parity(self):
        bim = {
            "compatibilityLevel": 1600,
            "model": {
                "culture": "en-US",
                "tables": [
                    {
                        "name": "Date",
                        "columns": [
                            {"name": "MonthName", "dataType": "string", "sortByColumn": "MonthNo", "summarizeBy": "none"},
                            {"name": "MonthNo", "dataType": "int64", "summarizeBy": "none"},
                        ],
                        "measures": [
                            {
                                "name": "Dynamic Sales",
                                "expression": ["SUM(Sales[Amount])"],
                                "formatString": "#,0",
                                "formatStringDefinition": {"expression": ['IF(TRUE(), "$#,0", "#,0")']},
                            }
                        ],
                        "hierarchies": [
                            {
                                "name": "Fiscal",
                                "isHidden": False,
                                "displayFolder": "Calendars",
                                "description": "Fiscal Calendar",
                                "levels": [
                                    {"name": "Month", "column": "MonthName", "ordinal": 1},
                                    {"name": "Year", "column": "Year", "ordinal": 0, "description": "Fiscal Year"},
                                ],
                            }
                        ],
                    },
                    {
                        "name": "Time Intelligence",
                        "calculationGroup": {
                            "precedence": 15,
                            "calculationItems": [
                                {"name": "YTD", "expression": "CALCULATE(SELECTEDMEASURE(), DATESYTD('Date'[Date]))", "ordinal": 1},
                                {
                                    "name": "YoY %",
                                    "expression": ["DIVIDE(SELECTEDMEASURE() - [PY], [PY])"],
                                    "ordinal": 2,
                                    "formatStringDefinition": {"expression": '"0.0%"'},
                                    "description": "Year over year pct",
                                },
                                {"name": "Current", "expression": "SELECTEDMEASURE()", "ordinal": 0},
                            ],
                        },
                        "columns": [{"name": "Time Calculation", "dataType": "string"}],
                        "partitions": [{"name": "CG", "source": {"type": "calculationGroup"}}],
                    },
                ],
            },
        }
        model = self.parser.parse_bim_dict(bim, model_name="BimModel")

        date_tbl = next(t for t in model.tables if t.name == "Date")
        m_col = next(c for c in date_tbl.columns if c.name == "MonthName")
        self.assertEqual(m_col.sort_by_column, "MonthNo")
        self.assertEqual(m_col.summarize_by, "none")

        self.assertEqual(len(date_tbl.hierarchies), 1)
        self.assertEqual([lv.name for lv in date_tbl.hierarchies[0].levels], ["Year", "Month"])
        self.assertEqual(date_tbl.hierarchies[0].display_folder, "Calendars")

        dyn_m = next(m for m in model.measures if m.name == "Dynamic Sales")
        self.assertEqual(dyn_m.format_string_definition, 'IF(TRUE(), "$#,0", "#,0")')

        ti_tbl = next(t for t in model.tables if t.name == "Time Intelligence")
        self.assertEqual(ti_tbl.calculation_group_precedence, 15)
        self.assertEqual([ci.name for ci in ti_tbl.calculation_items], ["Current", "YTD", "YoY %"])
        self.assertEqual(ti_tbl.calculation_items[2].format_string_definition, '"0.0%"')
        self.assertEqual(ti_tbl.calculation_items[2].description, "Year over year pct")

    def test_html_and_markdown_rendering(self):
        cfg = DocGenConfig(include_yaml_frontmatter=False)
        model_dict = {
            "model_name": "DemoModel",
            "tables": [
                {
                    "name": "Time Intelligence",
                    "role": "CALCULATION_GROUP",
                    "source_type": "CalculationGroup",
                    "storage_mode": "CalculationGroup",
                    "columns": [
                        {
                            "name": "Time Calculation",
                            "data_type": "string",
                            "sort_by_column": "OrdinalCol",
                            "summarize_by": "none",
                        }
                    ],
                    "calculation_group_precedence": 10,
                    "calculation_items": [
                        {
                            "name": "Current",
                            "ordinal": 0,
                            "expression": "SELECTEDMEASURE()",
                            "format_string_definition": None,
                        },
                        {
                            "name": "YoY %",
                            "ordinal": 1,
                            "expression": "DIVIDE([A], [B])",
                            "format_string_definition": '"0.0%"',
                            "description": "Year over year growth",
                        },
                    ],
                    "hierarchies": [
                        {
                            "name": "Calc Hierarchy",
                            "is_hidden": False,
                            "levels": [
                                {"name": "Period", "column": "Time Calculation", "ordinal": None},
                            ],
                        }
                    ],
                }
            ],
            "measures": [
                {
                    "name": "Dynamic Rev",
                    "table": "Time Intelligence",
                    "dax_expression": "SUM(Sales[Rev])",
                    "format_string": "#,0",
                    "format_string_definition": 'IF(TRUE(), "$#,0", "#,0")',
                    "calculation_depth": 0,
                }
            ],
            "relationships": [],
        }

        tbl_data = model_dict["tables"][0]
        html_tbl = HtmlTableBuilder(tbl_data, model_dict, cfg, project_name="DemoModel").build_content()
        self.assertNotIn("<script", html_tbl.lower())
        self.assertIn("Sort by: OrdinalCol", html_tbl)
        self.assertIn("Summarize: none", html_tbl)
        self.assertIn("Calculation Items", html_tbl)
        self.assertIn("<strong>Precedence:</strong> <code>10</code>", html_tbl)
        self.assertIn("SELECTEDMEASURE()", html_tbl)
        self.assertIn("&quot;0.0%&quot;", html_tbl)
        self.assertIn("Year over year growth", html_tbl)
        self.assertIn("Hierarchies", html_tbl)
        self.assertIn("Calc Hierarchy", html_tbl)
        self.assertIn("<td><code>—</code></td>", html_tbl)

        md_tbl = TableDocBuilder(tbl_data, model_dict, cfg, project_name="DemoModel").build_markdown()
        self.assertIn("Sort by: `OrdinalCol`", md_tbl)
        self.assertIn("Summarize: `none`", md_tbl)
        self.assertIn("## Calculation Items (2)", md_tbl)
        self.assertIn("**Precedence**: `10`", md_tbl)
        self.assertIn("Year over year growth", md_tbl)
        self.assertIn("## Hierarchies (1)", md_tbl)
        self.assertIn("### Calc Hierarchy", md_tbl)
        self.assertIn("| — | **Period** | `Time Calculation` | — |", md_tbl)
        self.assertNotIn("<table", md_tbl.lower())

        m_data = model_dict["measures"][0]
        html_m = HtmlMeasureBuilder(m_data, model_dict, cfg, project_name="DemoModel").build_content()
        self.assertNotIn("<script", html_m.lower())
        self.assertIn("Dynamic Format String", html_m)
        self.assertIn("IF(TRUE(), &quot;$#,0&quot;, &quot;#,0&quot;)", html_m)

        md_m = MeasureDocBuilder(m_data, model_dict, cfg, project_name="DemoModel").build_markdown()
        self.assertIn("**Dynamic Format String**", md_m)
        self.assertIn('`IF(TRUE(), "$#,0", "#,0")`', md_m)


if __name__ == "__main__":
    unittest.main()
