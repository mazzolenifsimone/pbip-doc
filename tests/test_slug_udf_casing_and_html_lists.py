"""Unit tests for slug sanitization, UDF casing preservation, and clean HTML list rendering:
1. Known model UDF casing preservation in DAX formatter & docgen builders.
2. Trailing orphan underscore stripping in sanitize_filename, filenames, and RAG tags.
3. Removal of redundant manual bullet ('<li>• ') inside HTML list items.
"""

import hashlib
import unittest
from pathlib import Path

from pbip_doc.docgen import DocGenConfig, HtmlDocGenerator, MarkdownDocGenerator
from pbip_doc.docgen.html.expression import HtmlExpressionBuilder
from pbip_doc.docgen.html.function import HtmlFunctionBuilder
from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
from pbip_doc.docgen.html.table import HtmlTableBuilder
from pbip_doc.docgen.markdown.function import FunctionDocBuilder
from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
from pbip_doc.docgen.markdown.table import TableDocBuilder
from pbip_doc.docgen.utils import get_known_udf_names, sanitize_filename


SAMPLE_ECOMMERCE = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"


class TestSlugUdfCasingAndHtmlLists(unittest.TestCase):

    def test_sanitize_filename_strips_trailing_orphan_underscores(self):
        self.assertEqual(sanitize_filename("Gross Margin %"), "Gross_Margin")
        self.assertEqual(sanitize_filename("Gross Margin %."), "Gross_Margin")
        self.assertEqual(sanitize_filename("Margin # "), "Margin")
        self.assertEqual(sanitize_filename("A % B"), "A_B")
        # Leading intentional underscore (e.g. _Measures table) must be preserved
        self.assertEqual(sanitize_filename("_Measures"), "_Measures")
        self.assertEqual(sanitize_filename("_Measures %"), "_Measures")
        # Pure special characters fallback safely
        self.assertEqual(sanitize_filename("%%%"), "unnamed")
        self.assertEqual(sanitize_filename("___"), "unnamed")

    def test_get_known_udf_names_extracts_canonical_map(self):
        model = {
            "functions": [
                {"name": "SafeDivide"},
                {"name": "FX_VariancePct"},
                {"name": ""},
            ]
        }
        self.assertEqual(
            get_known_udf_names(model),
            {"safedivide": "SafeDivide", "fx_variancepct": "FX_VariancePct"},
        )
        self.assertEqual(get_known_udf_names({}), {})

    def test_ecommerce_sample_udf_casing_slug_tags_and_no_double_bullets(self):
        cfg = DocGenConfig()
        md_docs = MarkdownDocGenerator(cfg).generate_all_documents(str(SAMPLE_ECOMMERCE))
        html_docs = HtmlDocGenerator(cfg).generate_all_documents(str(SAMPLE_ECOMMERCE))

        # 1 & 2: Trailing '%' stripped cleanly; 'Revenue YoY Growth %' -> Revenue_YoY_Growth,
        # while 'Gross Margin %' collides with 'Gross Margin' and disambiguates without double '_'
        gm_pct_hash = hashlib.sha256("Gross Margin %".encode("utf-8")).hexdigest()[:6]
        gm_pct_md_key = f"measures/Orders/Gross_Margin_{gm_pct_hash}.md"
        gm_pct_html_key = f"measures/Orders/Gross_Margin_{gm_pct_hash}.html"

        self.assertIn("measures/Orders/Revenue_YoY_Growth.md", md_docs)
        self.assertNotIn("measures/Orders/Revenue_YoY_Growth_.md", md_docs)
        self.assertIn(gm_pct_md_key, md_docs)
        self.assertNotIn("measures/Orders/Gross_Margin_.md", md_docs)
        self.assertIn(gm_pct_html_key, html_docs)
        self.assertNotIn("measures/Orders/Gross_Margin_.html", html_docs)

        gm_md = md_docs[gm_pct_md_key]
        self.assertIn("SafeDivide (", gm_md)
        self.assertNotIn("SAFEDIVIDE", gm_md)
        self.assertIn('"Gross_Margin"', gm_md)
        self.assertNotIn('"Gross_Margin_"', gm_md)

        gm_html = html_docs[gm_pct_html_key]
        self.assertIn("SafeDivide (", gm_html)
        self.assertNotIn("SAFEDIVIDE", gm_html)

        # 3: Orders.html has no manual '<li>• ' in Star Schema or RAG sections
        orders_html = html_docs["tables/Orders.html"]
        self.assertNotIn("<li>•", orders_html)
        self.assertIn("<li>Topology: Pure Many-side endpoint sink", orders_html)

        # Ensure no HTML file in the sample contains '<li>•'
        for rel_path, content in html_docs.items():
            if rel_path.endswith(".html"):
                self.assertNotIn("<li>•", content, f"Found redundant bullet in {rel_path}")

    def test_builders_propagate_known_udfs_and_omit_manual_bullets(self):
        model = {
            "model_name": "TestModel",
            "functions": [
                {
                    "name": "SafeDivide",
                    "expression": "DIVIDE(a, b, 0)",
                    "parameters": [
                        {"name": "a", "data_type": "Double"},
                        {"name": "b", "data_type": "Double"},
                    ],
                    "parameters_signature": "(a: Double, b: Double)",
                },
                {
                    "name": "OuterUdf",
                    "expression": "safedivide(sum(Sales[Net]), [Qty])",
                    "parameters": [],
                    "parameters_signature": "()",
                },
            ],
            "tables": [
                {
                    "name": "CalcTbl",
                    "role": "CALCULATED_TABLE",
                    "source_type": "CalculatedTable",
                    "is_calculated": True,
                    "expression": "SUMMARIZE(Sales, \"R\", safedivide(1, 2))",
                    "columns": [
                        {
                            "name": "CalcCol",
                            "data_type": "Double",
                            "is_calculated": True,
                            "origin": "dax",
                            "expression": "safedivide(CalcTbl[A], CalcTbl[B]) + unknownhelper(1)",
                        }
                    ],
                    "classification_reasoning": {
                        "role": "CALCULATED_TABLE",
                        "confidence_score": 0.9,
                        "criteria_matched": ["Topology: Calculated table"],
                    },
                }
            ],
            "measures": [
                {
                    "name": "Margin %",
                    "table": "CalcTbl",
                    "dax_expression": "safedivide(sum(CalcTbl[A]), [Base]) + customfn()",
                    "calculation_depth": 1,
                    "direct_measure_dependencies": ["Base"],
                    "referenced_functions": ["SafeDivide"],
                }
            ],
            "expressions": [
                {
                    "query_name": "StagingQ",
                    "expression_kind": "staging",
                    "is_staging": True,
                    "downstream_tables": ["CalcTbl"],
                }
            ],
            "relationships": [],
        }
        cfg = DocGenConfig()

        # Measure builders (MD + HTML)
        m_md = MeasureDocBuilder(model["measures"][0], model, cfg).build_markdown()
        m_html = HtmlMeasureBuilder(model["measures"][0], model, cfg).build_content()
        for out in (m_md, m_html):
            self.assertIn("SafeDivide ( SUM ( CalcTbl[A] ), [Base] ) + CUSTOMFN ()", out)
            self.assertNotIn("SAFEDIVIDE", out)
        self.assertNotIn("<li>•", m_html)

        # Function builders (MD + HTML) calling another UDF
        f_md = FunctionDocBuilder(model["functions"][1], model, cfg).build_markdown()
        f_html = HtmlFunctionBuilder(model["functions"][1], model, cfg).build_content()
        for out in (f_md, f_html):
            self.assertIn("SafeDivide ( SUM ( Sales[Net] ), [Qty] )", out)
        self.assertNotIn("<li>•", f_html)

        # Table builders (MD + HTML): calculated table + calculated column
        t_md = TableDocBuilder(model["tables"][0], model, cfg).build_markdown()
        t_html = HtmlTableBuilder(model["tables"][0], model, cfg).build_content()
        for out in (t_md, t_html):
            self.assertIn("SafeDivide ( 1, 2 )", out)
            self.assertIn("SafeDivide ( CalcTbl[A], CalcTbl[B] ) + UNKNOWNHELPER ( 1 )", out)
            self.assertNotIn("SAFEDIVIDE", out)
        self.assertNotIn("<li>•", t_html)
        self.assertIn("<li>Topology: Calculated table</li>", t_html)

        # Expression HTML builder RAG context
        e_html = HtmlExpressionBuilder(model["expressions"][0], model, cfg).build_content()
        self.assertNotIn("<li>•", e_html)


if __name__ == "__main__":
    unittest.main()
