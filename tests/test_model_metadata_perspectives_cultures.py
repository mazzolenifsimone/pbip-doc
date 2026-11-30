"""Unit tests for TMDL/TMSL model metadata, perspectives, cultures, and Details rendering."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pbip_doc.parser import PBIPParser
from pbip_doc.docgen import DocGenConfig, HtmlDocGenerator, MarkdownDocGenerator


class TestModelMetadataPerspectivesCultures(unittest.TestCase):
    def setUp(self) -> None:
        self.parser = PBIPParser()

    def test_tmdl_parses_metadata_perspectives_and_cultures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            def_dir = Path(tmpdir) / "definition"
            (def_dir / "tables").mkdir(parents=True)
            (def_dir / "perspectives").mkdir(parents=True)
            (def_dir / "cultures").mkdir(parents=True)

            (def_dir / "database.tmdl").write_text(
                "database\n\tcompatibilityLevel: 1601\n",
                encoding="utf-8",
            )
            (def_dir / "model.tmdl").write_text(
                "\n".join([
                    "model Model",
                    "\tculture: it-IT",
                    "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
                    "\tdiscourageImplicitMeasures",
                    "\tsourceQueryCulture: en-GB",
                    "",
                ]),
                encoding="utf-8",
            )
            (def_dir / "tables" / "Sales.tmdl").write_text(
                "\n".join([
                    "table Sales",
                    "\tcolumn Amount",
                    "\t\tdataType: double",
                    "\tmeasure 'Total Sales' = SUM(Sales[Amount])",
                    "",
                ]),
                encoding="utf-8",
            )
            (def_dir / "perspectives" / "Executive.tmdl").write_text(
                "\n".join([
                    "/// Executive KPI view",
                    "perspective Executive",
                    "\tperspectiveTable Sales",
                    "\t\tperspectiveMeasure 'Total Sales'",
                    "\t\tperspectiveColumn Amount",
                    "\t\tperspectiveHierarchy ByDate",
                    "",
                ]),
                encoding="utf-8",
            )
            (def_dir / "cultures" / "it-IT.tmdl").write_text(
                "\n".join([
                    "cultureInfo it-IT",
                    "\ttranslations",
                    "\t\tmodel Model",
                    "\t\t\ttable Sales",
                    "\t\t\t\tcaption: Vendite",
                    "\t\t\t\tmeasure 'Total Sales'",
                    "\t\t\t\t\tcaption: Totale Vendite",
                    "\t\t\t\t\tdescription: Somma vendite",
                    "\t\t\t\tcolumn Amount",
                    "\t\t\t\t\tcaption: Importo",
                    "",
                ]),
                encoding="utf-8",
            )
            (def_dir / "cultures" / "en-US.tmdl").write_text(
                "cultureInfo en-US\n",
                encoding="utf-8",
            )

            model = self.parser.parse_tmdl_dir(str(def_dir), model_name="TestTMDL")

        self.assertEqual(model.compatibility_level, 1601)
        self.assertEqual(model.culture, "it-IT")
        self.assertEqual(model.default_power_bi_data_source_version, "powerBI_V3")
        self.assertIs(model.discourage_implicit_measures, True)
        self.assertEqual(model.source_query_culture, "en-GB")

        self.assertEqual(len(model.perspectives), 1)
        persp = model.perspectives[0]
        self.assertEqual(persp.name, "Executive")
        self.assertEqual(persp.tables, ["Sales"])
        self.assertEqual(persp.tables_count, 1)
        self.assertEqual(persp.measures_count, 1)
        self.assertEqual(persp.columns_count, 1)
        self.assertEqual(persp.hierarchies_count, 1)
        self.assertEqual(persp.description, "Executive KPI view")

        self.assertEqual(len(model.cultures), 2)
        cult_map = {c.name: c.translations_count for c in model.cultures}
        self.assertEqual(cult_map["it-IT"], 3)
        self.assertEqual(cult_map["en-US"], 0)

        d = model.to_dict()
        self.assertEqual(d["compatibility_level"], 1601)
        self.assertEqual(d["culture"], "it-IT")
        self.assertEqual(d["default_power_bi_data_source_version"], "powerBI_V3")
        self.assertIs(d["discourage_implicit_measures"], True)
        self.assertEqual(d["source_query_culture"], "en-GB")
        self.assertEqual(len(d["perspectives"]), 1)
        self.assertEqual(len(d["cultures"]), 2)

    def test_tmsl_bim_parity_with_tmdl(self) -> None:
        bim_data = {
            "compatibilityLevel": 1601,
            "model": {
                "culture": "it-IT",
                "defaultPowerBIDataSourceVersion": "powerBI_V3",
                "discourageImplicitMeasures": True,
                "sourceQueryCulture": "en-GB",
                "tables": [
                    {
                        "name": "Sales",
                        "columns": [{"name": "Amount", "dataType": "double"}],
                        "measures": [{"name": "Total Sales", "expression": "SUM(Sales[Amount])"}],
                    }
                ],
                "perspectives": [
                    {
                        "name": "Executive",
                        "description": "Executive KPI view",
                        "tables": [
                            {
                                "name": "Sales",
                                "columns": [{"name": "Amount"}],
                                "measures": [{"name": "Total Sales"}],
                                "hierarchies": [{"name": "ByDate"}],
                            }
                        ],
                    }
                ],
                "cultures": [
                    {
                        "name": "it-IT",
                        "translations": {
                            "model": {
                                "tables": [
                                    {
                                        "name": "Sales",
                                        "translatedCaption": "Vendite",
                                        "measures": [
                                            {
                                                "name": "Total Sales",
                                                "translatedCaption": "Totale Vendite",
                                                "translatedDescription": "Somma vendite",
                                            }
                                        ],
                                        "columns": [
                                            {
                                                "name": "Amount",
                                                "translatedCaption": "Importo",
                                            }
                                        ],
                                    }
                                ]
                            }
                        },
                    },
                    {"name": "en-US"},
                ],
            },
        }

        model = self.parser.parse_bim_dict(bim_data, model_name="TestBIM")
        self.assertEqual(model.compatibility_level, 1601)
        self.assertEqual(model.culture, "it-IT")
        self.assertEqual(model.default_power_bi_data_source_version, "powerBI_V3")
        self.assertIs(model.discourage_implicit_measures, True)
        self.assertEqual(model.source_query_culture, "en-GB")

        self.assertEqual(len(model.perspectives), 1)
        persp = model.perspectives[0]
        self.assertEqual(persp.name, "Executive")
        self.assertEqual(persp.tables_count, 1)
        self.assertEqual(persp.measures_count, 1)
        self.assertEqual(persp.columns_count, 1)
        self.assertEqual(persp.hierarchies_count, 1)

        cult_map = {c.name: c.translations_count for c in model.cultures}
        self.assertEqual(cult_map["it-IT"], 3)
        self.assertEqual(cult_map["en-US"], 0)

    def test_details_section_html_and_markdown_rendering(self) -> None:
        bim_data = {
            "compatibilityLevel": 1605,
            "model": {
                "culture": "fr-FR",
                "defaultPowerBIDataSourceVersion": "powerBI_V3",
                "discourageImplicitMeasures": True,
                "sourceQueryCulture": "en-US",
                "tables": [
                    {
                        "name": "Sales",
                        "columns": [{"name": "Amount", "dataType": "double"}],
                        "measures": [{"name": "Total Sales", "expression": "SUM(Sales[Amount])"}],
                    }
                ],
                "perspectives": [
                    {
                        "name": "Finance <Core>",
                        "tables": [
                            {
                                "name": "Sales",
                                "columns": [{"name": "Amount"}],
                                "measures": [{"name": "Total Sales"}],
                            }
                        ],
                    }
                ],
                "cultures": [
                    {
                        "name": "fr-FR",
                        "translations": {
                            "model": {
                                "tables": [
                                    {"name": "Sales", "translatedCaption": "Ventes"}
                                ]
                            }
                        },
                    }
                ],
            },
        }
        model_dict = self.parser.parse_bim_dict(bim_data, model_name="RenderModel").to_dict()

        cfg = DocGenConfig()
        html_docs = HtmlDocGenerator(config=cfg).generate_documents_dict(model_dict)
        md_docs = MarkdownDocGenerator(config=cfg).generate_documents_dict(model_dict)

        html_text = html_docs["index.html"]
        md_text = md_docs["README.md"]

        self.assertNotIn("<script", html_text.lower())
        self.assertIn("1605", html_text)
        self.assertIn("fr-FR", html_text)
        self.assertIn("Discourage Implicit Measures", html_text)
        self.assertIn("Source Query Culture", html_text)
        self.assertIn("Data Source Version", html_text)
        self.assertIn("powerBI_V3", html_text)
        self.assertIn("Finance &lt;Core&gt;", html_text)
        self.assertIn("1 tables, 1 measures, 1 columns", html_text)
        self.assertIn("1 translations", html_text)

        self.assertIn("| **Compatibility Level** | `1605` |", md_text)
        self.assertIn("| **Culture** | `fr-FR` |", md_text)
        self.assertIn("| **Discourage Implicit Measures** | `Yes` |", md_text)
        self.assertIn("| **Source Query Culture** | `en-US` |", md_text)
        self.assertIn("| **Data Source Version** | `powerBI_V3` |", md_text)
        self.assertIn("| **Perspectives** | `Finance <Core>` (1 tables, 1 measures, 1 columns) |", md_text)
        self.assertIn("| **Cultures** | `fr-FR` (1 translations) |", md_text)

    def test_details_section_omits_optional_rows_when_absent(self) -> None:
        bim_data = {
            "compatibilityLevel": 1550,
            "model": {
                "culture": "en-US",
                "tables": [
                    {
                        "name": "DimDate",
                        "columns": [{"name": "DateKey", "dataType": "int64"}],
                    }
                ],
            },
        }
        model_dict = self.parser.parse_bim_dict(bim_data, model_name="MinimalModel").to_dict()

        cfg = DocGenConfig()
        html_docs = HtmlDocGenerator(config=cfg).generate_documents_dict(model_dict)
        md_docs = MarkdownDocGenerator(config=cfg).generate_documents_dict(model_dict)

        html_text = html_docs["index.html"]
        md_text = md_docs["README.md"]

        for label in (
            "Discourage Implicit Measures",
            "Source Query Culture",
            "Data Source Version",
            "Perspectives",
            "Cultures",
        ):
            self.assertNotIn(label, html_text)
            self.assertNotIn(label, md_text)


if __name__ == "__main__":
    unittest.main()
