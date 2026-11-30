"""
Unit tests for Configurable threshold on Global Relationship SVG Diagram
(--max-global-diagram-tables / DocGenConfig.max_global_diagram_tables) and
Star Cluster-only fallback above threshold.
100% Python Standard Library.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from pbip_doc.cli import build_parser, _load_cli_config
from pbip_doc.docgen.config import DocGenConfig
from pbip_doc.docgen.html.index import HtmlIndexBuilder
from pbip_doc.docgen.markdown.index import IndexDocBuilder
from pbip_doc.docgen.relationship_diagram import RelationshipSvgGenerator


def _make_star_model(
    fact_names,
    dim_count_per_fact=2,
    include_utility=False,
    shared_dim=True,
    model_name="TestModel",
):
    """Builds a synthetic canonical model dict with Facts, Dimensions, and optional Utility table."""
    tables = []
    relationships = []

    if shared_dim:
        tables.append({
            "name": "DimDate",
            "role": "DATE_DIMENSION",
            "columns": [{"name": "DateKey", "data_type": "Int64"}],
        })

    for f_idx, f_name in enumerate(fact_names):
        f_cols = []
        if shared_dim:
            f_cols.append({"name": "DateKey", "data_type": "Int64"})
            relationships.append({
                "from_table": f_name,
                "from_column": "DateKey",
                "to_table": "DimDate",
                "to_column": "DateKey",
                "cardinality": "N:1",
                "cross_filtering_behavior": "Single",
                "is_active": True,
            })

        for d_idx in range(dim_count_per_fact):
            d_name = f"Dim_{f_idx}_{d_idx}"
            key_col = f"Key_{f_idx}_{d_idx}"
            tables.append({
                "name": d_name,
                "role": "DIMENSION",
                "columns": [{"name": key_col, "data_type": "Int64"}],
            })
            f_cols.append({"name": key_col, "data_type": "Int64"})
            relationships.append({
                "from_table": f_name,
                "from_column": key_col,
                "to_table": d_name,
                "to_column": key_col,
                "cardinality": "N:1",
                "cross_filtering_behavior": "Single",
                "is_active": True,
            })

        tables.append({
            "name": f_name,
            "role": "FACT",
            "columns": f_cols,
        })

    if include_utility:
        tables.append({
            "name": "ParamSelector",
            "role": "PARAMETER_UTILITY",
            "columns": [{"name": "Parameter", "data_type": "String"}],
        })

    return {
        "model_name": model_name,
        "project_name": model_name,
        "source_format": "TMDL",
        "tables": tables,
        "measures": [],
        "relationships": relationships,
        "expressions": [],
        "functions": [],
        "data_sources_summary": [],
    }


def _make_zero_fact_model(num_tables=4, include_utility=False):
    """Builds a model with relationships forming a cycle of DIMENSION tables so get_fact_tables() == []."""
    tables = []
    relationships = []
    for idx in range(num_tables):
        t_name = f"DimCycle_{idx}"
        tables.append({
            "name": t_name,
            "role": "DIMENSION",
            "columns": [{"name": "Id", "data_type": "Int64"}],
        })
    for idx in range(num_tables):
        next_idx = (idx + 1) % num_tables
        relationships.append({
            "from_table": f"DimCycle_{idx}",
            "from_column": "Id",
            "to_table": f"DimCycle_{next_idx}",
            "to_column": "Id",
            "cardinality": "1:1",
            "cross_filtering_behavior": "Both",
            "is_active": True,
        })
    if include_utility:
        tables.append({
            "name": "UtilHelper",
            "role": "PARAMETER_UTILITY",
            "columns": [{"name": "Val", "data_type": "Int64"}],
        })
    return {
        "model_name": "ZeroFactModel",
        "project_name": "ZeroFactModel",
        "source_format": "TMDL",
        "tables": tables,
        "measures": [],
        "relationships": relationships,
        "expressions": [],
        "functions": [],
        "data_sources_summary": [],
    }


class TestConfigAndCliThreshold(unittest.TestCase):
    """Tests DocGenConfig and CLI flag plumbing for max_global_diagram_tables."""

    def test_default_value_and_descriptions(self):
        cfg = DocGenConfig()
        self.assertEqual(cfg.max_global_diagram_tables, 40)
        self.assertIn("max_global_diagram_tables", cfg.to_dict())
        self.assertEqual(cfg.to_dict()["max_global_diagram_tables"], 40)
        self.assertIn("max_global_diagram_tables", DocGenConfig.get_descriptions())

    def test_from_dict_and_from_file(self):
        cfg = DocGenConfig.from_dict({"max_global_diagram_tables": 15})
        self.assertEqual(cfg.max_global_diagram_tables, 15)

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "pbip_doc.config.json"
            cfg_path.write_text(
                json.dumps({"max_global_diagram_tables": 0}),
                encoding="utf-8",
            )
            loaded = DocGenConfig.from_file(str(cfg_path))
            self.assertEqual(loaded.max_global_diagram_tables, 0)

    def test_apply_overrides_set_coercion(self):
        cfg = DocGenConfig()
        k, v = DocGenConfig.parse_set_arg("max_global_diagram_tables=12")
        cfg.apply_overrides({k: v})
        self.assertEqual(cfg.max_global_diagram_tables, 12)

        k_neg, v_neg = DocGenConfig.parse_set_arg("max_global_diagram_tables=-1")
        cfg.apply_overrides({k_neg: v_neg})
        self.assertEqual(cfg.max_global_diagram_tables, -1)

        # Invalid int string should keep current value safely
        cfg.apply_overrides({"max_global_diagram_tables": "not_an_int"})
        self.assertEqual(cfg.max_global_diagram_tables, -1)

    def test_cli_flag_parsing(self):
        parser = build_parser()

        args_pos = parser.parse_args(["docgen", "dummy_path", "--max-global-diagram-tables", "25"])
        cfg_pos = _load_cli_config(args_pos)
        self.assertEqual(cfg_pos.max_global_diagram_tables, 25)

        args_zero = parser.parse_args(["docgen", "dummy_path", "--max-global-diagram-tables", "0"])
        cfg_zero = _load_cli_config(args_zero)
        self.assertEqual(cfg_zero.max_global_diagram_tables, 0)

        args_neg = parser.parse_args(["docgen", "dummy_path", "--max-global-diagram-tables", "-1"])
        cfg_neg = _load_cli_config(args_neg)
        self.assertEqual(cfg_neg.max_global_diagram_tables, -1)


class TestGlobalDiagramThresholdBehavior(unittest.TestCase):
    """Tests RelationshipSvgGenerator, HtmlIndexBuilder, and IndexDocBuilder threshold behavior."""

    def test_table_count_excludes_utility_and_excluded_tables(self):
        # 1 Fact + 2 Dims + 1 DimDate = 4 active tables; + 1 Utility table = 5 total tables
        model = _make_star_model(["FactSales"], dim_count_per_fact=2, include_utility=True)
        cfg = DocGenConfig(max_global_diagram_tables=4)
        svg_gen = RelationshipSvgGenerator(model, config=cfg)

        self.assertEqual(svg_gen.get_global_diagram_table_count(), 4)
        self.assertFalse(svg_gen.should_omit_global_diagram())

        # Excluding one connected dim drops active count to 3
        cfg_excl = DocGenConfig(max_global_diagram_tables=3, excluded_tables=["Dim_0_0"])
        svg_gen_excl = RelationshipSvgGenerator(model, config=cfg_excl)
        self.assertEqual(svg_gen_excl.get_global_diagram_table_count(), 3)
        self.assertFalse(svg_gen_excl.should_omit_global_diagram())

    def test_below_and_equal_threshold_emits_global_diagram(self):
        # 2 Facts + 4 Dims + 1 DimDate = 7 active tables
        model = _make_star_model(["FactOrders", "FactReturns"], dim_count_per_fact=2, include_utility=True)
        cfg = DocGenConfig(max_global_diagram_tables=7)

        svg_gen = RelationshipSvgGenerator(model, config=cfg)
        self.assertEqual(svg_gen.get_global_diagram_table_count(), 7)
        self.assertFalse(svg_gen.should_omit_global_diagram())

        assets = svg_gen.build_diagram_assets("diagrams")
        self.assertIn("diagrams/model_relationships.svg", assets)
        self.assertIn("diagrams/utility_relationships.svg", assets)
        self.assertIn("diagrams/FactOrders_relationships.svg", assets)
        self.assertIn("diagrams/FactReturns_relationships.svg", assets)

        html_out = HtmlIndexBuilder(model, config=cfg).build_content()
        self.assertIn('id="sc-tab-galaxy"', html_out)
        self.assertIn('panel-galaxy', html_out)
        self.assertNotIn("global-diagram-omitted-notice", html_out)
        self.assertNotIn("<script", html_out.lower())

        md_out = IndexDocBuilder(model, config=cfg).build_markdown()
        self.assertIn("![Star Schema Relationship Diagram](diagrams/model_relationships.svg)", md_out)
        self.assertIn("FactOrders_relationships.svg", md_out)
        self.assertIn("FactReturns_relationships.svg", md_out)

    def test_above_threshold_multi_fact_omits_global_and_selects_first_star_cluster(self):
        # 7 active tables > threshold 5
        model = _make_star_model(["FactOrders", "FactReturns"], dim_count_per_fact=2, include_utility=True)
        cfg = DocGenConfig(max_global_diagram_tables=5)

        svg_gen = RelationshipSvgGenerator(model, config=cfg)
        self.assertTrue(svg_gen.should_omit_global_diagram())

        assets = svg_gen.build_diagram_assets("diagrams")
        self.assertNotIn("diagrams/model_relationships.svg", assets)
        self.assertIn("diagrams/utility_relationships.svg", assets)
        self.assertIn("diagrams/FactOrders_relationships.svg", assets)
        self.assertIn("diagrams/FactReturns_relationships.svg", assets)

        html_out = HtmlIndexBuilder(model, config=cfg).build_content()
        self.assertNotIn("sc-tab-galaxy", html_out)
        self.assertNotIn("panel-galaxy", html_out)
        self.assertIn("global-diagram-omitted-notice", html_out)
        self.assertIn("7 tables exceed configured threshold", html_out)
        # First Star Cluster tab (alphabetically FactOrders) must be checked
        self.assertIn(
            '<input type="radio" name="starcluster-view" id="sc-tab-factorders" class="starcluster-radio" checked>',
            html_out,
        )
        # Second Star Cluster tab and Utility tab must NOT be checked
        self.assertIn(
            '<input type="radio" name="starcluster-view" id="sc-tab-factreturns" class="starcluster-radio">',
            html_out,
        )
        self.assertIn(
            '<input type="radio" name="starcluster-view" id="sc-tab-utility" class="starcluster-radio">',
            html_out,
        )
        self.assertNotIn("<script", html_out.lower())

        md_out = IndexDocBuilder(model, config=cfg).build_markdown()
        self.assertNotIn("model_relationships.svg", md_out)
        self.assertIn("Global relationship diagram omitted", md_out)
        self.assertIn("### Star Clusters by Fact Table", md_out)
        self.assertIn("diagrams/FactOrders_relationships.svg", md_out)
        self.assertIn("diagrams/FactReturns_relationships.svg", md_out)

    def test_above_threshold_single_fact_renders_star_cluster_only(self):
        # 1 Fact + 4 Dims + 1 DimDate = 6 active tables > threshold 4
        model = _make_star_model(["FactSales"], dim_count_per_fact=4, include_utility=False)
        cfg = DocGenConfig(max_global_diagram_tables=4)

        svg_gen = RelationshipSvgGenerator(model, config=cfg)
        self.assertTrue(svg_gen.should_omit_global_diagram())

        assets = svg_gen.build_diagram_assets("diagrams")
        self.assertNotIn("diagrams/model_relationships.svg", assets)
        self.assertIn("diagrams/FactSales_relationships.svg", assets)

        html_out = HtmlIndexBuilder(model, config=cfg).build_content()
        self.assertNotIn("sc-tab-galaxy", html_out)
        self.assertNotIn("panel-galaxy", html_out)
        self.assertIn("global-diagram-omitted-notice", html_out)
        self.assertIn(
            '<input type="radio" name="starcluster-view" id="sc-tab-factsales" class="starcluster-radio" checked>',
            html_out,
        )
        self.assertNotIn("<script", html_out.lower())

        md_out = IndexDocBuilder(model, config=cfg).build_markdown()
        self.assertNotIn("model_relationships.svg", md_out)
        self.assertIn("Global relationship diagram omitted", md_out)
        self.assertIn("### Star Clusters by Fact Table", md_out)
        self.assertIn("diagrams/FactSales_relationships.svg", md_out)

    def test_zero_threshold_always_omits_global_diagram(self):
        model = _make_star_model(["FactSales"], dim_count_per_fact=1, include_utility=False)
        cfg = DocGenConfig(max_global_diagram_tables=0)
        svg_gen = RelationshipSvgGenerator(model, config=cfg)
        self.assertTrue(svg_gen.should_omit_global_diagram())
        assets = svg_gen.build_diagram_assets("diagrams")
        self.assertNotIn("diagrams/model_relationships.svg", assets)
        self.assertIn("diagrams/FactSales_relationships.svg", assets)

    def test_negative_threshold_disables_cap(self):
        # 1 Fact + 44 Dims + 1 DimDate = 46 active tables (> default 40)
        model = _make_star_model(["FactEnterprise"], dim_count_per_fact=44, include_utility=False)

        cfg_default = DocGenConfig()
        self.assertTrue(RelationshipSvgGenerator(model, config=cfg_default).should_omit_global_diagram())

        cfg_unlimited = DocGenConfig(max_global_diagram_tables=-1)
        svg_gen = RelationshipSvgGenerator(model, config=cfg_unlimited)
        self.assertFalse(svg_gen.should_omit_global_diagram())

        assets = svg_gen.build_diagram_assets("diagrams")
        self.assertIn("diagrams/model_relationships.svg", assets)

        md_out = IndexDocBuilder(model, config=cfg_unlimited).build_markdown()
        self.assertIn("![Star Schema Relationship Diagram](diagrams/model_relationships.svg)", md_out)

    def test_zero_fact_tables_above_threshold_without_utility(self):
        model = _make_zero_fact_model(num_tables=4, include_utility=False)
        cfg = DocGenConfig(max_global_diagram_tables=2)

        svg_gen = RelationshipSvgGenerator(model, config=cfg)
        self.assertEqual(svg_gen.get_fact_tables(), [])
        self.assertTrue(svg_gen.should_omit_global_diagram())

        assets = svg_gen.build_diagram_assets("diagrams")
        self.assertNotIn("diagrams/model_relationships.svg", assets)
        self.assertIn("diagrams/DimCycle_0_relationships.svg", assets)

        html_out = HtmlIndexBuilder(model, config=cfg).build_content()
        self.assertNotIn("sc-tab-galaxy", html_out)
        self.assertIn("global-diagram-omitted-notice", html_out)
        self.assertIn("1-hop relationship diagrams are available on each individual table page", html_out)
        self.assertNotIn("<script", html_out.lower())

        md_out = IndexDocBuilder(model, config=cfg).build_markdown()
        self.assertNotIn("model_relationships.svg", md_out)
        self.assertIn("Global relationship diagram omitted", md_out)
        self.assertIn("1-hop relationship diagrams are available on each individual table page", md_out)

    def test_zero_fact_tables_above_threshold_with_utility_checks_utility_tab(self):
        model = _make_zero_fact_model(num_tables=4, include_utility=True)
        cfg = DocGenConfig(max_global_diagram_tables=2)

        html_out = HtmlIndexBuilder(model, config=cfg).build_content()
        self.assertNotIn("sc-tab-galaxy", html_out)
        self.assertIn("global-diagram-omitted-notice", html_out)
        self.assertIn(
            '<input type="radio" name="starcluster-view" id="sc-tab-utility" class="starcluster-radio" checked>',
            html_out,
        )
        self.assertNotIn("<script", html_out.lower())


if __name__ == "__main__":
    unittest.main()
