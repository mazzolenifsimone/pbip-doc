"""
Unit tests for the 3-Level Layout-as-Code Configuration Engine.
Verifies Document -> Radio Tab -> Block [Riquadro] -> Functions hierarchy,
schema normalization, multi-function unified card rendering, and builder integration.
"""

import json
import unittest
from pathlib import Path
from typing import Any, Dict

from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.section_engine import DocSection, assemble_html_document
from pbip_doc.docgen.layout_engine import (
    BlockLayout,
    TabLayout,
    DocumentLayout,
    DEFAULT_LAYOUT_CONFIG,
    normalize_document_layout,
    get_effective_document_layout,
    render_block,
    render_document_tabs,
    render_document_markdown,
    get_default_layout_json,
)
from pbip_doc.docgen.html.table import HtmlTableBuilder


class TestLayoutEngine(unittest.TestCase):
    def setUp(self):
        self.sample_table = {
            "name": "Orders",
            "description": "Sales orders fact table.",
            "source_type": "m",
            "role": "FACT",
            "columns": [
                {"name": "OrderID", "data_type": "Int64", "is_key": True},
                {"name": "Amount", "data_type": "Decimal"},
            ],
            "measures": [
                {"name": "OrderCount", "expression": "COUNTROWS('Orders')"}
            ],
            "relationships": [],
        }
        self.sample_model = {
            "tables": [self.sample_table],
            "relationships": [],
            "expressions": [],
            "measures": [
                {"name": "OrderCount", "table": "Orders", "expression": "COUNTROWS('Orders')"}
            ],
        }

    def test_default_layout_integrity(self):
        """Checks that DEFAULT_LAYOUT_CONFIG includes all archetypes and normalizes cleanly."""
        expected_docs = [
            "table", "model", "measure", "expression",
            "visual_page", "function", "dataflow_overview", "report_overview"
        ]
        for doc_type in expected_docs:
            self.assertIn(doc_type, DEFAULT_LAYOUT_CONFIG)
            layout = normalize_document_layout(DEFAULT_LAYOUT_CONFIG[doc_type], doc_type)
            self.assertIsInstance(layout, DocumentLayout)
            self.assertEqual(layout.document_type, doc_type)
            self.assertTrue(len(layout.tabs) > 0)
            for tab in layout.tabs:
                self.assertIsInstance(tab, TabLayout)
                self.assertTrue(tab.id)
                self.assertTrue(tab.label)
                self.assertTrue(len(tab.blocks) > 0)
                for block in tab.blocks:
                    self.assertIsInstance(block, BlockLayout)
                    self.assertTrue(len(block.functions) > 0)

    def test_normalize_canonical_3_level_schema(self):
        """Verifies parsing of the formal canonical 3-level schema."""
        raw = {
            "tabs": [
                {
                    "id": "tab-overview",
                    "label": "General Overview",
                    "blocks": [
                        {
                            "id": "info_block",
                            "title": "General Info",
                            "functions": ["description", "data_source_summary"]
                        }
                    ]
                },
                {
                    "id": "tab-schema",
                    "label": "Schema",
                    "blocks": [
                        {
                            "id": "cols_block",
                            "title": "Columns",
                            "functions": ["data_dictionary"]
                        },
                        {
                            "id": "rels_block",
                            "title": "Relations",
                            "functions": ["relationships"]
                        }
                    ]
                }
            ]
        }
        layout = normalize_document_layout(raw, "table")
        self.assertEqual(len(layout.tabs), 2)
        self.assertEqual(layout.tabs[0].id, "tab-overview")
        self.assertEqual(layout.tabs[0].label, "General Overview")
        self.assertEqual(len(layout.tabs[0].blocks), 1)
        self.assertEqual(layout.tabs[0].blocks[0].id, "info_block")
        self.assertEqual(layout.tabs[0].blocks[0].title, "General Info")
        self.assertEqual(layout.tabs[0].blocks[0].functions, ["description", "data_source_summary"])

        self.assertEqual(layout.tabs[1].id, "tab-schema")
        self.assertEqual(len(layout.tabs[1].blocks), 2)
        self.assertEqual(layout.tabs[1].blocks[0].functions, ["data_dictionary"])
        self.assertEqual(layout.tabs[1].blocks[1].functions, ["relationships"])

    def test_normalize_dict_shorthand_formats(self):
        """Verifies that dict-of-dicts and dict-of-lists shorthand normalizes seamlessly."""
        # Format A: Dict of Dicts
        shorthand_a = {
            "Overview": {
                "General Info": ["description", "data_source_summary"],
                "Upstream": ["upstream_pipeline"]
            },
            "Schema": {
                "Dictionary": ["data_dictionary"]
            }
        }
        layout_a = normalize_document_layout(shorthand_a, "table")
        self.assertEqual(len(layout_a.tabs), 2)
        self.assertEqual(layout_a.tabs[0].label, "Overview")
        self.assertEqual(layout_a.tabs[0].id, "tab-overview")
        self.assertEqual(len(layout_a.tabs[0].blocks), 2)
        self.assertEqual(layout_a.tabs[0].blocks[0].title, "General Info")
        self.assertEqual(layout_a.tabs[0].blocks[0].functions, ["description", "data_source_summary"])

        # Format B: Dict of Lists
        shorthand_b = {
            "Overview": ["description", "data_source_summary"],
            "Lineage": ["power_query_lineage"]
        }
        layout_b = normalize_document_layout(shorthand_b, "table")
        self.assertEqual(len(layout_b.tabs), 2)
        self.assertEqual(layout_b.tabs[0].label, "Overview")
        self.assertEqual(len(layout_b.tabs[0].blocks), 1)
        self.assertEqual(layout_b.tabs[0].blocks[0].functions, ["description", "data_source_summary"])

    def test_multi_function_single_block_card_rendering(self):
        """Verifies that 2+ functions inside 1 block are combined into a SINGLE riquadro (.content-card)."""
        block = BlockLayout(
            id="combined_block",
            title="Combined Information",
            functions=["fn_a", "fn_b"]
        )

        def fn_a():
            return DocSection(
                section_id="sec-a",
                title="Alpha Subtitle",
                content='<p>Content A</p>'
            )

        def fn_b():
            return DocSection(
                section_id="sec-b",
                title="Beta Subtitle",
                content='<p>Content B</p>'
            )

        registry = {"fn_a": fn_a, "fn_b": fn_b}
        rendered = render_block(block, registry)
        self.assertIsNotNone(rendered)

        # Must have exactly ONE outer .content-card
        self.assertEqual(rendered.count('class="content-card"'), 1)
        self.assertIn('id="block-combined_block"', rendered)
        self.assertIn("Combined Information", rendered)

        # Both functions must be embedded inside with .content-block-section
        self.assertIn('id="fn-fn_a"', rendered)
        self.assertIn('id="fn-fn_b"', rendered)
        self.assertIn("Alpha Subtitle", rendered)
        self.assertIn("Beta Subtitle", rendered)
        self.assertIn("<p>Content A</p>", rendered)
        self.assertIn("<p>Content B</p>", rendered)

    def test_single_function_card_rendering(self):
        """Verifies that 1 function inside a block wraps cleanly in .content-card without regex."""
        block = BlockLayout(
            id="single_block",
            functions=["fn_single"]
        )

        def fn_single():
            return DocSection(
                section_id="sec-single",
                title="Single Card",
                content='<p>Single Content</p>'
            )

        registry = {"fn_single": fn_single}
        rendered = render_block(block, registry)
        self.assertIsNotNone(rendered)
        self.assertEqual(rendered.count('class="content-card"'), 1)
        self.assertIn('id="block-single_block"', rendered)
        self.assertIn('<h3 class="content-card-title">Single Card</h3>', rendered)
        self.assertIn("<p>Single Content</p>", rendered)

    def test_custom_layout_in_html_table_builder(self):
        """End-to-end test: HtmlTableBuilder custom layout with grouped tabs and blocks."""
        custom_layout = {
            "table": {
                "tabs": [
                    {
                        "id": "tab-summary",
                        "label": "Summary",
                        "blocks": [
                            {
                                "id": "general_block",
                                "title": "General & Sources",
                                "functions": ["description", "data_source_summary"]
                            }
                        ]
                    },
                    {
                        "id": "tab-structure",
                        "label": "Structure",
                        "blocks": [
                            {
                                "id": "dict_block",
                                "title": "Columns",
                                "functions": ["data_dictionary"]
                            },
                            {
                                "id": "meas_block",
                                "title": "Measures",
                                "functions": ["measures"]
                            }
                        ]
                    }
                ]
            }
        }
        cfg = DocGenConfig(layout_config=custom_layout)
        builder = HtmlTableBuilder(self.sample_table, self.sample_model, cfg)
        html_out = builder.build_content()

        # Should only render the 2 custom configured tabs in the tab bar
        self.assertIn('for="page-tab-tab-summary"', html_out)
        self.assertIn('for="page-tab-tab-structure"', html_out)
        self.assertNotIn('for="page-tab-tab-cols"', html_out)
        self.assertNotIn('for="page-tab-tab-rels"', html_out)

        # Tab summary must contain General & Sources card uniting description and data sources
        self.assertIn('id="block-general_block"', html_out)
        self.assertIn("General &amp; Sources", html_out)
        self.assertIn("Sales orders fact table.", html_out)

        # Tab structure must contain 2 separate blocks (Columns and Measures)
        self.assertIn('id="block-dict_block"', html_out)
        self.assertIn('id="block-meas_block"', html_out)
        self.assertIn("OrderID", html_out)
        self.assertIn("OrderCount", html_out)

    def test_empty_blocks_and_tabs_omitted(self):
        """Verifies that blocks and tabs with no output are omitted cleanly."""
        block = BlockLayout(id="empty_block", functions=["fn_none"])
        registry = {"fn_none": lambda: None}
        self.assertIsNone(render_block(block, registry))

        empty_layout = {
            "table": {
                "tabs": [
                    {
                        "id": "tab-empty",
                        "label": "Empty Tab",
                        "blocks": [{"id": "empty_block", "functions": ["fn_none"]}]
                    }
                ]
            }
        }
        sections = render_document_tabs("table", registry, layout_override=empty_layout)
        self.assertEqual(len(sections), 0)

    def test_dump_default_layout_json(self):
        """Verifies get_default_layout_json produces valid JSON with all document types."""
        json_str = get_default_layout_json(indent=2)
        parsed = json.loads(json_str)
        self.assertIsInstance(parsed, dict)
        self.assertIn("table", parsed)
        self.assertIn("model", parsed)
        self.assertIn("measure", parsed)
        self.assertIn("expression", parsed)

    def test_dual_engine_layout_parity_html_and_markdown(self):
        """
        Verifies that HTML and Markdown rendering engines adhere to the exact same tab and section order
        defined in DEFAULT_LAYOUT_CONFIG and support user-defined custom reordering seamlessly.
        """
        # Mock registry with recognizable section outputs
        mock_registry = {
            "description": lambda: DocSection("tab-summary", "Description", "Description", "## Description Section"),
            "relationship_diagram": lambda: DocSection("tab-summary", "Diagram", "Diagram", "![Diagram](diagrams/rel.svg)"),
            "data_source_summary": lambda: DocSection("tab-summary", "Sources", "Sources", "### Data Sources Section"),
            "upstream_pipeline": lambda: None,
            "data_dictionary": lambda: DocSection("tab-cols", "Columns", "Columns", "## Table Columns Section"),
            "calculated_columns": lambda: DocSection("tab-calc-cols", "Calc Cols", "Calc Cols", "## Calculated Columns Section"),
            "relationship_table": lambda: DocSection("tab-rels", "Relationships", "Relationships", "## Relationships Matrix Section"),
            "measures": lambda: DocSection("tab-meas", "Measures", "Measures", "## Measures Section"),
            "details": lambda: DocSection("tab-details", "Details", "Details", "## Details Section"),
            "badge_legend": lambda: None,
        }

        # 1. Default Layout Parity on 'table'
        md_default = render_document_markdown(
            doc_type="table",
            frontmatter_str="---\ntitle: Orders\n---",
            header_block="# Table: Orders",
            registry=mock_registry,
        )

        # Check section order in Markdown
        pos_desc = md_default.find("## Description Section")
        pos_diag = md_default.find("![Diagram](diagrams/rel.svg)")
        pos_cols = md_default.find("## Table Columns Section")
        pos_calc = md_default.find("## Calculated Columns Section")
        pos_rels = md_default.find("## Relationships Matrix Section")
        pos_meas = md_default.find("## Measures Section")
        pos_details = md_default.find("## Details Section")

        self.assertTrue(0 <= pos_desc < pos_diag < pos_cols < pos_calc < pos_rels < pos_meas < pos_details)

        # Check HTML tab order in HTML
        sections_html = render_document_tabs(doc_type="table", registry=mock_registry)
        tab_ids = [s.section_id for s in sections_html]
        self.assertEqual(tab_ids, ["tab-summary", "tab-cols", "tab-calc-cols", "tab-rels", "tab-meas", "tab-details"])

        # 2. Custom Layout Reordering Parity: Inverting Measures before Columns
        custom_inverted_layout = {
            "table": {
                "tabs": [
                    {
                        "id": "tab-meas",
                        "label": "Measures First",
                        "blocks": [{"id": "meas_block", "functions": ["measures"]}]
                    },
                    {
                        "id": "tab-cols",
                        "label": "Columns Second",
                        "blocks": [{"id": "cols_block", "functions": ["data_dictionary"]}]
                    }
                ]
            }
        }

        md_custom = render_document_markdown(
            doc_type="table",
            frontmatter_str=None,
            header_block=None,
            registry=mock_registry,
            layout_override=custom_inverted_layout,
        )

        pos_meas_custom = md_custom.find("## Measures Section")
        pos_cols_custom = md_custom.find("## Table Columns Section")
        self.assertTrue(0 <= pos_meas_custom < pos_cols_custom)
        self.assertNotIn("## Relationships Matrix Section", md_custom)

        sections_html_custom = render_document_tabs(
            doc_type="table",
            registry=mock_registry,
            layout_override=custom_inverted_layout,
        )
        tab_ids_custom = [s.section_id for s in sections_html_custom]
        self.assertEqual(tab_ids_custom, ["tab-meas", "tab-cols"])


    def test_table_dax_and_rag_opt_in_layout(self):
        """Verifies table calculated DAX block and declarative RAG opt-in tab via layout_config."""
        cfg_default = DocGenConfig()
        # 1. RAG disabled by default across archetypes
        layout_meas_def = get_effective_document_layout("measure", cfg_default)
        self.assertNotIn("tab-rag", [t.id for t in layout_meas_def.tabs])

        layout_tbl_def = get_effective_document_layout("table", cfg_default)
        self.assertNotIn("tab-rag", [t.id for t in layout_tbl_def.tabs])

        # 2. RAG enabled via declarative layout_config
        cfg_rag = DocGenConfig(
            layout_config={
                "measure": {
                    "tabs": [
                        {"id": "tab-definition", "label": "Definition", "blocks": [{"id": "b1", "functions": ["description", "dax_formula"]}]},
                        {"id": "tab-rag", "label": "Semantic Context", "blocks": [{"id": "rag_block", "functions": ["rag"]}]},
                    ]
                },
                "table": {
                    "tabs": [
                        {"id": "tab-summary", "label": "Summary", "blocks": [{"id": "b1", "functions": ["description", "dax_formula"]}]},
                        {"id": "tab-rag", "label": "Semantic Context", "blocks": [{"id": "rag_block", "functions": ["rag"]}]},
                    ]
                },
            }
        )
        layout_meas_rag = get_effective_document_layout("measure", cfg_rag)
        self.assertIn("tab-rag", [t.id for t in layout_meas_rag.tabs])

        layout_tbl_rag = get_effective_document_layout("table", cfg_rag)
        self.assertIn("tab-rag", [t.id for t in layout_tbl_rag.tabs])

        # 3. Table summary tab includes dax_block with dax_formula and referenced_columns
        summary_tab = next(t for t in layout_tbl_def.tabs if t.id == "tab-summary")
        all_funcs = [fn for b in summary_tab.blocks for fn in b.functions]
        self.assertIn("dax_formula", all_funcs)
        self.assertIn("referenced_columns", all_funcs)

        # 4. Model layout does NOT include tab-dataflow by default (ETL referenced via physical sources)
        layout_model = get_effective_document_layout("model", cfg_default)
        self.assertNotIn("tab-dataflow", [t.id for t in layout_model.tabs])

    def test_dev103_unused_steps_opt_in_default_excluded(self):
        """DEV-103: 'unused_steps' is absent from default expression layout and renders only when opt-in."""
        from pbip_doc.docgen.layout_engine import DEFAULT_LAYOUT_CONFIG
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.html.expression import HtmlExpressionBuilder

        expr_tabs = DEFAULT_LAYOUT_CONFIG["expression"]["tabs"]
        default_funcs = [fn for tab in expr_tabs for b in tab["blocks"] for fn in b["functions"]]
        self.assertNotIn("unused_steps", default_funcs)

        expr_data = {
            "query_name": "StagingSales",
            "target_table": None,
            "is_staging": True,
            "full_m_expression": 'let\n  Source = #table({"Id"}, {{1}}),\n  DeadStep = Table.Distinct(Source),\n  Final = Source\nin Final',
            "steps": [
                {"step_name": "Source", "operation": "InlineTable", "raw_m_code": '#table({"Id"}, {{1}})', "is_unused": False},
                {"step_name": "DeadStep", "operation": "Distinct", "raw_m_code": "Table.Distinct(Source)", "is_unused": True},
                {"step_name": "Final", "operation": "Reference", "raw_m_code": "Source", "is_unused": False},
            ],
            "unused_steps": [{"step_name": "DeadStep", "operation": "Distinct"}],
            "direct_dependencies": [],
        }
        full_model = {"model_name": "TestModel", "tables": [], "expressions": [expr_data]}

        md_def = ExpressionDocBuilder(expr_data, full_model, DocGenConfig()).build_markdown()
        html_def = HtmlExpressionBuilder(expr_data, full_model, DocGenConfig()).build_content()
        self.assertNotIn("Unused / Dead Steps", md_def)
        self.assertNotIn("Unused / Dead Steps", html_def)

        cfg_opt_in = DocGenConfig(
            layout_config={
                "expression": {
                    "tabs": [
                        {
                            "id": "tab-steps",
                            "label": "Steps",
                            "blocks": [{"id": "u", "functions": ["unused_steps"]}],
                        }
                    ]
                }
            }
        )
        md_opt = ExpressionDocBuilder(expr_data, full_model, cfg_opt_in).build_markdown()
        html_opt = HtmlExpressionBuilder(expr_data, full_model, cfg_opt_in).build_content()
        self.assertIn("DeadStep", md_opt)
        self.assertIn("DeadStep", html_opt)

    def test_dev110_unused_steps_defensive_types_dict_obj_str(self):
        """DEV-110: unused_steps accepts dict (even with None fields), objects, and str in MD & HTML."""
        from types import SimpleNamespace
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.html.expression import HtmlExpressionBuilder

        expr_data = {
            "query_name": "MixedUnused",
            "is_staging": True,
            "full_m_expression": "let A = 1 in A",
            "steps": [],
            "unused_steps": [
                {"step_name": "DictStep", "operation": "Filter", "raw_m_code": "Table.SelectRows(...)"},
                {"step_name": None, "operation": None, "raw_m_code": None},
                SimpleNamespace(step_name="ObjStep", operation="Sort", raw_m_code="Table.Sort(...)"),
                "StrDeadStep",
            ],
            "direct_dependencies": [],
        }
        full_model = {"model_name": "TestModel", "tables": [], "expressions": [expr_data]}
        cfg = DocGenConfig(
            layout_config={
                "expression": {
                    "tabs": [
                        {
                            "id": "tab-steps",
                            "label": "Steps",
                            "blocks": [{"id": "u", "functions": ["unused_steps"]}],
                        }
                    ]
                }
            }
        )

        md_out = ExpressionDocBuilder(expr_data, full_model, cfg).build_markdown()
        html_out = HtmlExpressionBuilder(expr_data, full_model, cfg).build_content()

        for expected in ("DictStep", "ObjStep", "StrDeadStep"):
            self.assertIn(expected, md_out)
            self.assertIn(expected, html_out)
        self.assertNotIn("`None`", md_out)
        self.assertNotIn("<code>None</code>", html_out)

    def test_dev101_rag_and_rag_context_parity_across_md_and_html(self):
        """DEV-101: Both 'rag' and 'rag_context' keys work across Markdown and HTML builders."""
        from pbip_doc.docgen.markdown.table import TableDocBuilder
        from pbip_doc.docgen.markdown.measure import MeasureDocBuilder
        from pbip_doc.docgen.markdown.function import FunctionDocBuilder
        from pbip_doc.docgen.markdown.expression import ExpressionDocBuilder
        from pbip_doc.docgen.html.table import HtmlTableBuilder
        from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
        from pbip_doc.docgen.html.function import HtmlFunctionBuilder
        from pbip_doc.docgen.html.expression import HtmlExpressionBuilder

        tbl = {
            "name": "Orders",
            "role": "FACT",
            "columns": [{"name": "OrderId", "data_type": "Int64"}],
            "description": "Order facts.",
        }
        meas = {
            "name": "Total Orders",
            "table": "Orders",
            "dax_expression": "COUNTROWS(Orders)",
            "calculation_depth": 0,
            "description": "Counts orders.",
        }
        fn = {
            "name": "SafeDiv",
            "return_type": "Double",
            "parameters": [{"name": "num", "data_type": "Double", "is_optional": False}],
            "expression": "(num) => num",
            "description": "Safe division helper.",
        }
        expr = {
            "query_name": "Orders",
            "target_table": "Orders",
            "is_staging": False,
            "full_m_expression": 'let\n  Source = #table({"Id"}, {{1}})\nin Source',
            "steps": [],
            "direct_dependencies": [],
        }
        full_model = {
            "model_name": "TestModel",
            "tables": [tbl],
            "measures": [meas],
            "functions": [fn],
            "expressions": [expr],
        }

        for rag_key in ("rag", "rag_context"):
            cfg = DocGenConfig(
                layout_config={
                    arch: {
                        "tabs": [
                            {"id": "tab-rag", "label": "AI Context", "blocks": [{"id": "rag_b", "functions": [rag_key]}]}
                        ]
                    }
                    for arch in ("table", "measure", "function", "expression")
                }
            )
            self.assertIn("RAG", TableDocBuilder(tbl, full_model, cfg).build_markdown(), msg=f"table md failed for {rag_key}")
            self.assertIn("RAG", MeasureDocBuilder(meas, full_model, cfg).build_markdown(), msg=f"measure md failed for {rag_key}")
            self.assertIn("RAG", FunctionDocBuilder(fn, full_model, cfg).build_markdown(), msg=f"function md failed for {rag_key}")
            self.assertIn("RAG", ExpressionDocBuilder(expr, full_model, cfg).build_markdown(), msg=f"expression md failed for {rag_key}")

            self.assertIn("Semantic Context", HtmlTableBuilder(tbl, full_model, cfg).build_content(), msg=f"table html failed for {rag_key}")
            self.assertIn("Semantic Context", HtmlMeasureBuilder(meas, full_model, cfg).build_content(), msg=f"measure html failed for {rag_key}")
            self.assertIn("Semantic Context", HtmlFunctionBuilder(fn, full_model, cfg).build_content(), msg=f"function html failed for {rag_key}")
            self.assertIn("Semantic Context", HtmlExpressionBuilder(expr, full_model, cfg).build_content(), msg=f"expression html failed for {rag_key}")

    def test_dev106_render_block_metadata_and_no_regex(self):
        """DEV-106: render_block handles title override, title_html badges, card_css_class, card_id, wrap_card=False."""
        import inspect
        import pbip_doc.docgen.layout_engine as le
        import pbip_doc.docgen.section_engine as se

        self.assertFalse(hasattr(le, "extract_card_content"))
        self.assertNotIn("import re", inspect.getsource(se))

        # 1. Single function with title_html badge + card_css_class + card_id
        def fn_badge():
            return DocSection(
                section_id="sec-badge",
                title="Plain Title",
                title_html='Inline Table (<span class="badge badge-dim">NEW</span>)',
                card_css_class="description-card",
                card_id="custom-card-anchor",
                content="<p>Body</p>",
            )

        res_badge = render_block(
            BlockLayout(id="b1", functions=["fn_badge"], css_class="extra-cls"),
            {"fn_badge": fn_badge},
        )
        self.assertIn('class="content-card description-card extra-cls"', res_badge)
        self.assertIn('id="custom-card-anchor"', res_badge)
        self.assertIn('<h3 class="content-card-title">Inline Table (<span class="badge badge-dim">NEW</span>)</h3>', res_badge)

        # 2. Single function with block.title override (escaped, wins over title_html)
        res_override = render_block(
            BlockLayout(id="b2", title="Sales & Margin", functions=["fn_badge"]),
            {"fn_badge": fn_badge},
        )
        self.assertIn('<h3 class="content-card-title">Sales &amp; Margin</h3>', res_override)
        self.assertNotIn("badge-dim", res_override)

        # 3. Single function with title_html="" suppresses <h3>
        def fn_no_h3():
            return DocSection(section_id="sec-noh3", title="Hidden Title", title_html="", content="<p>Diagram</p>")

        res_noh3 = render_block(BlockLayout(id="b3", functions=["fn_no_h3"]), {"fn_no_h3": fn_no_h3})
        self.assertNotIn("<h3", res_noh3)
        self.assertIn("<p>Diagram</p>", res_noh3)

        # 4. wrap_card=False preserves multi-card or raw fragments without outer .content-card
        def fn_raw():
            return DocSection(
                section_id="sec-raw",
                title="Raw",
                wrap_card=False,
                content='<div class="content-card">A</div>\n<div class="content-card">B</div>',
            )

        res_raw = render_block(BlockLayout(id="b4", functions=["fn_raw"]), {"fn_raw": fn_raw})
        self.assertEqual(res_raw.count('class="content-card"'), 2)
        self.assertTrue(res_raw.startswith('<div class="content-card">A</div>'))

        # 5. Multi-function block uses title_html in <h4> subtitle cleanly
        res_multi = render_block(
            BlockLayout(id="b5", title="Combined & Grouped", functions=["fn_badge", "fn_no_h3"]),
            {"fn_badge": fn_badge, "fn_no_h3": fn_no_h3},
        )
        self.assertEqual(res_multi.count('class="content-card"'), 1)
        self.assertIn('<h3 class="content-card-title">Combined &amp; Grouped</h3>', res_multi)
        self.assertIn('<h4 class="content-block-subtitle">Inline Table (<span class="badge badge-dim">NEW</span>)</h4>', res_multi)
        self.assertIn('<h4 class="content-block-subtitle">Hidden Title</h4>', res_multi)

    def test_dev106_assemble_html_document_empty_sections_no_tabs_container(self):
        """DEV-106: assemble_html_document(sections=[]) emits no page-tabs-container for default and custom templates."""
        header = '<div class="page-header"><h1>Header</h1></div>'
        kpis = '<div class="kpi-grid"><div>KPI</div></div>'

        out_default = assemble_html_document(header, kpis, [])
        self.assertIn("<h1>Header</h1>", out_default)
        self.assertIn("<div>KPI</div>", out_default)
        self.assertNotIn("page-tabs-container", out_default)

        custom_tpl = "{{PAGE_HEADER}}\n{{PAGE_KPIS}}\n<div class=\"page-tabs-container\">\n{{PAGE_TAB_RADIOS}}\n{{PAGE_TAB_STYLES}}\n{{PAGE_TAB_NAV}}\n{{PAGE_TAB_PANELS}}\n</div>"
        out_custom = assemble_html_document(header, kpis, [], template=custom_tpl)
        self.assertIn("<h1>Header</h1>", out_custom)
        self.assertNotIn("page-tabs-container", out_custom)

    @staticmethod
    def _has_nested_content_cards(html_out: str) -> bool:
        """Returns True if any <div class='...content-card...'> is nested inside another."""
        from html.parser import HTMLParser

        class NestedCardDetector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.card_depth = 0
                self.nested_detected = False
                self.div_card_stack = []

            def handle_starttag(self, tag, attrs):
                if tag == "div":
                    cls = dict(attrs).get("class", "")
                    is_card = "content-card" in cls.split()
                    if is_card:
                        if self.card_depth > 0:
                            self.nested_detected = True
                        self.card_depth += 1
                    self.div_card_stack.append(is_card)

            def handle_endtag(self, tag):
                if tag == "div" and self.div_card_stack:
                    if self.div_card_stack.pop():
                        self.card_depth -= 1

        detector = NestedCardDetector()
        detector.feed(html_out)
        return detector.nested_detected

    def test_dev106_no_nested_content_cards_across_html_builders(self):
        """DEV-106: Verifies zero nested <div class='content-card'> across generated HTML pages."""
        from pbip_doc.docgen.html.index import HtmlIndexBuilder
        from pbip_doc.docgen.html.table import HtmlTableBuilder
        from pbip_doc.docgen.html.measure import HtmlMeasureBuilder
        from pbip_doc.docgen.html.function import HtmlFunctionBuilder
        from pbip_doc.docgen.html.expression import HtmlExpressionBuilder
        from pbip_doc.docgen.html.dataflow import HtmlDataflowOverviewBuilder

        tbl = {
            "name": "Orders",
            "role": "FACT",
            "source_type": "CalculatedTable",
            "is_calculated": True,
            "expression": "SUMMARIZE('Sales', 'Sales'[OrderId])",
            "columns": [{"name": "OrderId", "data_type": "Int64"}],
            "description": "Order facts.",
            "incremental_refresh_policy": {"is_enabled": True, "mode": "Import"},
        }
        meas = {
            "name": "Total Orders",
            "table": "Orders",
            "dax_expression": "COUNTROWS(Orders)",
            "calculation_depth": 0,
            "description": "Counts orders.",
        }
        fn = {
            "name": "SafeDiv",
            "return_type": "Double",
            "parameters": [{"name": "num", "data_type": "Double", "is_optional": False}],
            "expression": "(num) => num",
            "description": "Safe division helper.",
        }
        expr = {
            "query_name": "OrdersQuery",
            "target_table": "Orders",
            "is_staging": False,
            "full_m_expression": 'let\n  Source = #table({"Id"}, {{1}})\nin Source',
            "steps": [{"step_name": "Source", "operation": "InlineTable", "raw_m_code": '#table({"Id"}, {{1}})'}],
            "direct_dependencies": [],
        }
        full_model = {
            "model_name": "TestModel",
            "tables": [tbl],
            "measures": [meas],
            "functions": [fn],
            "expressions": [expr],
            "relationships": [],
        }
        cfg = DocGenConfig()
        pages = [
            ("model", HtmlIndexBuilder(full_model, cfg).build_content()),
            ("table", HtmlTableBuilder(tbl, full_model, cfg).build_content()),
            ("measure", HtmlMeasureBuilder(meas, full_model, cfg).build_content()),
            ("function", HtmlFunctionBuilder(fn, full_model, cfg).build_content()),
            ("expression", HtmlExpressionBuilder(expr, full_model, cfg).build_content()),
            ("dataflow", HtmlDataflowOverviewBuilder(full_model, cfg).build_content()),
        ]
        for label, html_out in pages:
            self.assertFalse(self._has_nested_content_cards(html_out), msg=f"Nested .content-card found in {label}")
            self.assertIn('class="content-card', html_out, msg=f"No .content-card found in {label}")

    def test_multi_function_block_mixed_wrap_card_prevents_nested_cards(self):
        """Verifies mixed wrap_card=True and wrap_card=False sections in one block never nest .content-card."""
        def fn_wrapped_a():
            return DocSection(
                section_id="sec-a",
                title="Alpha Card",
                content="<p>Alpha body</p>",
                wrap_card=True,
            )

        def fn_wrapped_b():
            return DocSection(
                section_id="sec-b",
                title="Beta Card",
                content="<p>Beta body</p>",
                wrap_card=True,
            )

        def fn_unwrapped():
            return DocSection(
                section_id="sec-raw",
                title="Self Managed",
                wrap_card=False,
                content=(
                    '<div class="content-card"><h3 class="content-card-title">Self Card 1</h3><p>One</p></div>\n'
                    '<div class="content-card"><h3 class="content-card-title">Self Card 2</h3><p>Two</p></div>'
                ),
            )

        registry = {
            "fn_a": fn_wrapped_a,
            "fn_b": fn_wrapped_b,
            "fn_raw": fn_unwrapped,
        }

        # 1. wrap_card=True followed by wrap_card=False
        out_tf = render_block(
            BlockLayout(id="mixed_tf", title="Ignored Mixed Title", functions=["fn_a", "fn_raw"]),
            registry,
        )
        self.assertIsNotNone(out_tf)
        self.assertFalse(self._has_nested_content_cards(out_tf))
        self.assertEqual(out_tf.count('class="content-card"'), 3)
        self.assertIn('<h3 class="content-card-title">Alpha Card</h3>', out_tf)
        self.assertIn('id="block-mixed_tf"', out_tf)
        self.assertTrue(out_tf.index("Alpha body") < out_tf.index("Self Card 1") < out_tf.index("Self Card 2"))

        # 2. wrap_card=False followed by two contiguous wrap_card=True sections
        out_ftt = render_block(
            BlockLayout(id="mixed_ftt", title="Grouped Trailing", functions=["fn_raw", "fn_a", "fn_b"]),
            registry,
        )
        self.assertIsNotNone(out_ftt)
        self.assertFalse(self._has_nested_content_cards(out_ftt))
        self.assertEqual(out_ftt.count('class="content-card"'), 3)
        self.assertIn('<h3 class="content-card-title">Grouped Trailing</h3>', out_ftt)
        self.assertIn('id="fn-fn_a"', out_ftt)
        self.assertIn('id="fn-fn_b"', out_ftt)
        self.assertTrue(out_ftt.index("Self Card 2") < out_ftt.index("Alpha body") < out_ftt.index("Beta body"))

        # 3. wrap_card=True, wrap_card=False, wrap_card=True keeps order and distinct block IDs
        out_tft = render_block(
            BlockLayout(id="mixed_tft", functions=["fn_a", "fn_raw", "fn_b"]),
            registry,
        )
        self.assertIsNotNone(out_tft)
        self.assertFalse(self._has_nested_content_cards(out_tft))
        self.assertEqual(out_tft.count('class="content-card"'), 4)
        self.assertIn('id="block-mixed_tft-1"', out_tft)
        self.assertIn('id="block-mixed_tft-2"', out_tft)
        self.assertTrue(out_tft.index("Alpha body") < out_tft.index("Self Card 1") < out_tft.index("Beta body"))

    def test_multi_function_block_multiple_unwrapped_sections_no_outer_card(self):
        """Verifies multiple wrap_card=False sections in one block emit directly without an outer .content-card."""
        def fn_raw_one():
            return DocSection(
                section_id="raw-1",
                title="Raw One",
                wrap_card=False,
                content='<div class="content-card">First</div>',
            )

        def fn_raw_two():
            return DocSection(
                section_id="raw-2",
                title="Raw Two",
                wrap_card=False,
                content='<div class="content-card">Second</div>\n<div class="content-card">Third</div>',
            )

        out = render_block(
            BlockLayout(id="all_unwrapped", title="Should Not Wrap", functions=["fn_raw_one", "fn_raw_two"]),
            {"fn_raw_one": fn_raw_one, "fn_raw_two": fn_raw_two},
        )
        self.assertIsNotNone(out)
        self.assertFalse(self._has_nested_content_cards(out))
        self.assertEqual(out.count('class="content-card"'), 3)
        self.assertNotIn("content-block-section", out)
        self.assertTrue(out.index("First") < out.index("Second") < out.index("Third"))

    def test_custom_layout_combining_self_card_builder_sections_avoids_nesting(self):
        """End-to-end check: custom layout mixing wrap_card=False and wrap_card=True builder sections has zero nested cards."""
        from pbip_doc.docgen.html.index import HtmlIndexBuilder
        from pbip_doc.docgen.html.table import HtmlTableBuilder

        tbl = {
            "name": "Orders",
            "role": "FACT",
            "source_type": "m",
            "columns": [{"name": "OrderId", "data_type": "Int64"}],
            "description": "Order facts.",
            "m_steps": [{"step_name": "Source", "operation": "InlineTable", "raw_m_code": '#table({"Id"}, {{1}})'}],
            "full_m_expression": 'let\n  Source = #table({"Id"}, {{1}})\nin Source',
            "incremental_refresh_policy": {"is_enabled": True, "mode": "Import"},
        }
        expr = {
            "query_name": "Orders",
            "target_table": "Orders",
            "is_staging": False,
            "full_m_expression": 'let\n  Source = #table({"Id"}, {{1}})\nin Source',
            "steps": [{"step_name": "Source", "operation": "InlineTable", "raw_m_code": '#table({"Id"}, {{1}})'}],
            "direct_dependencies": [],
        }
        full_model = {
            "model_name": "TestModel",
            "tables": [tbl],
            "measures": [],
            "expressions": [expr],
            "relationships": [],
            "data_sources": [
                {"source_type": "SQL", "connection": "srv/db", "server": "srv", "database": "db"}
            ],
            "upstream_models": [
                {"model_name": "CoreModel", "connection_mode": "DirectQuery", "inherited_tables_count": 1, "external_measures_count": 0}
            ],
        }
        custom_cfg = DocGenConfig(
            layout_config={
                "table": {
                    "tabs": [
                        {
                            "id": "tab-combined",
                            "label": "Combined",
                            "blocks": [
                                {
                                    "id": "mixed_table_block",
                                    "functions": ["description", "details", "power_query_lineage", "badge_legend"],
                                }
                            ],
                        }
                    ]
                },
                "model": {
                    "tabs": [
                        {
                            "id": "tab-combined-model",
                            "label": "Combined Model",
                            "blocks": [
                                {
                                    "id": "mixed_model_block",
                                    "functions": ["physical_data_sources", "details", "badge_legend"],
                                }
                            ],
                        }
                    ]
                },
            }
        )

        table_html = HtmlTableBuilder(tbl, full_model, custom_cfg).build_content()
        self.assertFalse(self._has_nested_content_cards(table_html), msg="Nested .content-card in custom table layout")
        self.assertIn("Order facts.", table_html)
        self.assertIn("Star Schema Classification Analysis", table_html)
        self.assertIn("Power Query Lineage", table_html)

        model_html = HtmlIndexBuilder(full_model, custom_cfg).build_content()
        self.assertFalse(self._has_nested_content_cards(model_html), msg="Nested .content-card in custom model layout")
        self.assertIn("Physical Data Sources", model_html)
        self.assertIn("Upstream Models", model_html)


if __name__ == "__main__":
    unittest.main()
