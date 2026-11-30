"""
Unit tests for CLI commands in pbip_doc.cli.
Vanilla Python unittest suite.
"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pbip_doc import __version__
from pbip_doc.cli import main, build_parser
from pbip_doc.docgen.config import DocGenConfig


class TestCLIReportInspect(unittest.TestCase):
    def setUp(self):
        self.sample_root = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        self.report_folder = self.sample_root / "Ecommerce Sales.Report"

    def test_report_inspect_on_report_folder(self):
        """Verifies report-inspect succeeds on .Report directory without UnboundLocalError."""
        self.assertTrue(self.report_folder.exists(), f"Sample folder missing: {self.report_folder}")
        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            exit_code = main(["report-inspect", str(self.report_folder)])
        output = stdout_buf.getvalue()
        self.assertEqual(exit_code or 0, 0)
        self.assertIn("PBIP REPORT: Ecommerce Sales", output)
        self.assertIn("PAGE: 'Executive Summary'", output)
        self.assertIn("PAGE: 'Customer Analytics'", output)

    def test_report_inspect_on_solution_root(self):
        """Verifies report-inspect succeeds on PBIP solution root directory."""
        self.assertTrue(self.sample_root.exists(), f"Sample root missing: {self.sample_root}")
        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            exit_code = main(["report-inspect", str(self.sample_root)])
        output = stdout_buf.getvalue()
        self.assertEqual(exit_code or 0, 0)
        self.assertIn("PBIP REPORT: Ecommerce Sales", output)
        self.assertIn("PAGE: 'Executive Summary'", output)
        self.assertIn("PAGE: 'Customer Analytics'", output)

    def test_cli_prog_name_and_help(self):
        """Verifies CLI prog name is pbip-doc and help reflects pbip-doc branding and HTML Wiki Portal."""
        parser = build_parser()
        self.assertEqual(parser.prog, "pbip-doc")
        help_buf = io.StringIO()
        with contextlib.redirect_stdout(help_buf):
            parser.print_help()
        help_text = help_buf.getvalue()
        self.assertIn("pbip-doc:", help_text)
        self.assertNotIn("pbip-doc-gen:", help_text)
        self.assertIn("HTML Wiki Portal", help_text)
        self.assertIn("Markdown docs", help_text)

    def test_cli_version_flags(self):
        """Verifies `python -m pbip_doc --version` and `-V` exit with 0 and print __version__."""
        pkg_root = str(Path(__file__).resolve().parent.parent)
        for flag in ("--version", "-V"):
            proc = subprocess.run(
                [sys.executable, "-m", "pbip_doc", flag],
                cwd=pkg_root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"{flag} failed: {proc.stderr}")
            combined_out = proc.stdout + proc.stderr
            self.assertIn(__version__, combined_out)
            self.assertIn("pbip-doc", combined_out)


class TestCLIEarlyValidationAndConfigWarnings(unittest.TestCase):
    def test_docgen_nonexistent_path_fails_early_without_progress(self):
        """Verifies docgen exits immediately with code 1 and no [1/4] progress when path does not exist."""
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            with self.assertRaises(SystemExit) as ctx:
                main(["docgen", "non_existent_pbip_folder_xyz"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("[ERROR] Path not found: non_existent_pbip_folder_xyz", stderr_buf.getvalue())
        self.assertNotIn("[1/4]", stdout_buf.getvalue())

    def test_inspect_and_report_inspect_nonexistent_path_fail_early(self):
        """Verifies inspect and report-inspect reject nonexistent paths immediately with code 1."""
        for cmd in ("inspect", "report-inspect"):
            stderr_buf = io.StringIO()
            with contextlib.redirect_stderr(stderr_buf):
                with self.assertRaises(SystemExit) as ctx:
                    main([cmd, "missing_input_path_xyz"])
            self.assertEqual(ctx.exception.code, 1)
            self.assertIn("[ERROR] Path not found: missing_input_path_xyz", stderr_buf.getvalue())

    def test_config_from_dict_and_file_warns_on_unknown_keys(self):
        """Verifies DocGenConfig.from_dict() and from_file() warn on stderr for unknown keys with suggestions."""
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            cfg = DocGenConfig.from_dict({
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "title": "Test Config",
                "description": "Metadata",
                "_comment": "Ignore me",
                "//": "Also ignore",
                "theme": "dark",
                "totally_unknown_key": True,
            })
        warn_out = stderr_buf.getvalue()
        self.assertIsInstance(cfg, DocGenConfig)
        self.assertIn("[WARNING]", warn_out)
        self.assertIn("'theme' (did you mean 'html_theme'?)", warn_out)
        self.assertIn("'totally_unknown_key'", warn_out)
        self.assertNotIn("$schema", warn_out)
        self.assertNotIn("title", warn_out)
        self.assertNotIn("description", warn_out)
        self.assertNotIn("_comment", warn_out)

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "pbip_doc.config.json"
            cfg_path.write_text(json.dumps({"format": "both", "html_theme": "light"}), encoding="utf-8")
            stderr_buf_file = io.StringIO()
            with contextlib.redirect_stderr(stderr_buf_file):
                cfg_file = DocGenConfig.from_file(str(cfg_path))
            file_warn = stderr_buf_file.getvalue()
            self.assertEqual(cfg_file.html_theme, "light")
            self.assertIn("[WARNING]", file_warn)
            self.assertIn("'format' (did you mean 'output_format'?)", file_warn)

    def test_apply_overrides_non_strict_warns_on_unknown_keys(self):
        """Verifies non-strict apply_overrides() warns on stderr with suggestions while applying valid keys."""
        cfg = DocGenConfig()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            cfg.apply_overrides({
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "_comment": "Ignore comment",
                "//": "Ignore double slash",
                "theme": "dark",
                "html_theem": "light",
                "nonexistent_flag_xyz": "123",
                "output_dir": "custom_out",
            })
        warn_out = stderr_buf.getvalue()
        self.assertEqual(cfg.output_dir, "custom_out")
        self.assertIn("[WARNING]", warn_out)
        self.assertIn("'theme' (did you mean 'html_theme'?)", warn_out)
        self.assertIn("'html_theem' (did you mean 'html_theme'?)", warn_out)
        self.assertIn("'nonexistent_flag_xyz'", warn_out)
        self.assertNotIn("$schema", warn_out)
        self.assertNotIn("_comment", warn_out)

    def test_cli_set_fails_fast_on_unknown_keys_and_accepts_valid_aliases(self):
        """Verifies CLI --set fails fast with exit code 1 and [ERROR] on unknown keys, while supporting valid aliases."""
        # 1. strict apply_overrides raises ValueError and does not partially mutate config
        strict_cfg = DocGenConfig()
        with self.assertRaises(ValueError) as ctx_strict:
            strict_cfg.apply_overrides({"output_dir": "should_not_apply", "unknown_key": "123"}, strict=True)
        self.assertIn("'unknown_key'", str(ctx_strict.exception))
        self.assertEqual(strict_cfg.output_dir, "docs")

        # 2. CLI `config --set` with unknown key fails fast with exit code 1 and suggestion
        stdout_cli = io.StringIO()
        stderr_cli = io.StringIO()
        with contextlib.redirect_stdout(stdout_cli), contextlib.redirect_stderr(stderr_cli):
            with self.assertRaises(SystemExit) as ctx_cli:
                main(["config", "--set", "theme=dark", "--set", "output_dir=cli_out"])
        self.assertEqual(ctx_cli.exception.code, 1)
        self.assertEqual(stdout_cli.getvalue(), "")
        cli_err = stderr_cli.getvalue()
        self.assertIn("[ERROR]", cli_err)
        self.assertIn("'theme' (did you mean 'html_theme'?)", cli_err)

        # 3. CLI `docgen --set unknown_key=123` fails fast before scanning
        sample_root = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        stdout_doc = io.StringIO()
        stderr_doc = io.StringIO()
        with contextlib.redirect_stdout(stdout_doc), contextlib.redirect_stderr(stderr_doc):
            with self.assertRaises(SystemExit) as ctx_doc:
                main(["docgen", str(sample_root), "--set", "unknown_key=123"])
        self.assertEqual(ctx_doc.exception.code, 1)
        self.assertNotIn("[1/4]", stdout_doc.getvalue())
        self.assertIn("[ERROR]", stderr_doc.getvalue())
        self.assertIn("'unknown_key'", stderr_doc.getvalue())

        # 4. CLI --set with valid key and known alias in _OVERRIDE_ALIAS_MAP succeeds without warnings
        stdout_alias = io.StringIO()
        stderr_alias = io.StringIO()
        with contextlib.redirect_stdout(stdout_alias), contextlib.redirect_stderr(stderr_alias):
            exit_alias = main([
                "config",
                "--set", "output_dir=cli_out",
                "--set", "base_doc_path=https://docs.example.com",
            ])
        self.assertEqual(exit_alias or 0, 0)
        self.assertEqual(stderr_alias.getvalue(), "")
        parsed_alias = json.loads(stdout_alias.getvalue())
        self.assertEqual(parsed_alias["output_dir"], "cli_out")
        self.assertEqual(parsed_alias["base_doc_url"], "https://docs.example.com")

    def test_docgen_aspx_omits_open_in_browser_and_shows_sharepoint_note(self):
        """Verifies docgen with --html-extension aspx omits file:// Open in Browser and prints SharePoint note."""
        sample_root = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"
        with tempfile.TemporaryDirectory() as tmpdir:
            aspx_out = Path(tmpdir) / "sp_docs"
            stdout_aspx = io.StringIO()
            with contextlib.redirect_stdout(stdout_aspx):
                exit_aspx = main([
                    "docgen", str(sample_root),
                    "-o", str(aspx_out),
                    "-f", "html",
                    "--html-extension", "aspx",
                ])
            self.assertEqual(exit_aspx or 0, 0)
            out_aspx = stdout_aspx.getvalue()
            self.assertIn(f"-> Portal Entry: {aspx_out}/index.aspx", out_aspx)
            self.assertNotIn("Open in Browser:", out_aspx)
            self.assertNotIn("file://", out_aspx)
            self.assertIn("SharePoint Document Library", out_aspx)

            html_out = Path(tmpdir) / "html_docs"
            stdout_html = io.StringIO()
            with contextlib.redirect_stdout(stdout_html):
                exit_html = main([
                    "docgen", str(sample_root),
                    "-o", str(html_out),
                    "-f", "html",
                ])
            self.assertEqual(exit_html or 0, 0)
            out_html = stdout_html.getvalue()
            self.assertIn(f"-> Portal Entry: {html_out}/index.html", out_html)
            self.assertIn("-> Open in Browser: file://", out_html)

    def test_explicit_missing_config_and_layout_config_fail_explicitly(self):
        """Verifies --config and --layout-config fail with code 1 instead of silently falling back to defaults."""
        sample_root = Path(__file__).resolve().parent.parent / "samples" / "Ecommerce_Sales"

        with tempfile.TemporaryDirectory() as tmpdir:
            # Place a valid local config in tmpdir to ensure --config does NOT silently fall back to it
            local_cfg = Path(tmpdir) / "pbip_doc.config.json"
            local_cfg.write_text(json.dumps({"html_theme": "dark"}), encoding="utf-8")

            missing_cfg = str(Path(tmpdir) / "missing_config.json")
            missing_layout = str(Path(tmpdir) / "missing_layout.json")

            # 1. `config --config <missing>`
            stderr_cfg = io.StringIO()
            with contextlib.redirect_stderr(stderr_cfg):
                with self.assertRaises(SystemExit) as ctx_cfg:
                    main(["config", "--config", missing_cfg])
            self.assertEqual(ctx_cfg.exception.code, 1)
            self.assertIn("[ERROR] Configuration file not found:", stderr_cfg.getvalue())

            # 2. `docgen <valid_sample> --config <missing>`
            stdout_doc_cfg = io.StringIO()
            stderr_doc_cfg = io.StringIO()
            with contextlib.redirect_stdout(stdout_doc_cfg), contextlib.redirect_stderr(stderr_doc_cfg):
                with self.assertRaises(SystemExit) as ctx_doc_cfg:
                    main(["docgen", str(sample_root), "--config", missing_cfg])
            self.assertEqual(ctx_doc_cfg.exception.code, 1)
            self.assertIn("[ERROR] Configuration file not found:", stderr_doc_cfg.getvalue())
            self.assertNotIn("[1/4]", stdout_doc_cfg.getvalue())

            # 3. `docgen <valid_sample> --layout-config <missing>`
            stdout_doc_lay = io.StringIO()
            stderr_doc_lay = io.StringIO()
            with contextlib.redirect_stdout(stdout_doc_lay), contextlib.redirect_stderr(stderr_doc_lay):
                with self.assertRaises(SystemExit) as ctx_doc_lay:
                    main(["docgen", str(sample_root), "--layout-config", missing_layout])
            self.assertEqual(ctx_doc_lay.exception.code, 1)
            self.assertIn("[ERROR] Layout configuration file not found:", stderr_doc_lay.getvalue())
            self.assertNotIn("[1/4]", stdout_doc_lay.getvalue())

            # 4. Passing a directory instead of a file for --config fails explicitly
            stderr_dir = io.StringIO()
            with contextlib.redirect_stderr(stderr_dir):
                with self.assertRaises(SystemExit) as ctx_dir:
                    main(["config", "--config", tmpdir])
            self.assertEqual(ctx_dir.exception.code, 1)
            self.assertIn("[ERROR] Configuration path is not a file:", stderr_dir.getvalue())

    def test_utf8_bom_support_for_config_and_layout_json(self):
        """Verifies UTF-8 BOM (utf-8-sig) files produced on Windows load cleanly without errors or warnings."""
        from pbip_doc.docgen.layout_engine import get_effective_document_layout

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)

            # 1. Config JSON with explicit UTF-8 BOM (\ufeff)
            cfg_bom_path = tmp_path / "bom_config.json"
            cfg_payload = {"html_theme": "dark", "output_format": "both", "include_etl": False}
            cfg_bom_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(cfg_payload).encode("utf-8"))

            stderr_cfg = io.StringIO()
            with contextlib.redirect_stderr(stderr_cfg):
                loaded_cfg = DocGenConfig.from_file(str(cfg_bom_path))
            self.assertEqual(stderr_cfg.getvalue(), "")
            self.assertEqual(loaded_cfg.html_theme, "dark")
            self.assertEqual(loaded_cfg.output_format, "both")
            self.assertFalse(loaded_cfg.include_etl)

            # Verify CLI `config --config <bom_file>` works cleanly too
            stdout_cli = io.StringIO()
            stderr_cli = io.StringIO()
            with contextlib.redirect_stdout(stdout_cli), contextlib.redirect_stderr(stderr_cli):
                exit_code = main(["config", "--config", str(cfg_bom_path)])
            self.assertEqual(exit_code or 0, 0)
            self.assertEqual(stderr_cli.getvalue(), "")
            self.assertEqual(json.loads(stdout_cli.getvalue())["html_theme"], "dark")

            # 2. Layout JSON with explicit UTF-8 BOM (\ufeff)
            layout_bom_path = tmp_path / "bom_layout.json"
            layout_payload = {
                "table": {
                    "tabs": [
                        {
                            "id": "tab-bom-custom",
                            "label": "BOM Custom Tab",
                            "blocks": [{"id": "b1", "functions": ["description"]}],
                        }
                    ]
                }
            }
            layout_bom_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(layout_payload).encode("utf-8"))

            stderr_lay = io.StringIO()
            with contextlib.redirect_stderr(stderr_lay):
                cfg_with_layout = DocGenConfig(layout_config_path=str(layout_bom_path))
                eff_layout = get_effective_document_layout("table", config=cfg_with_layout)
            self.assertEqual(stderr_lay.getvalue(), "")
            self.assertEqual(len(eff_layout.tabs), 1)
            self.assertEqual(eff_layout.tabs[0].id, "tab-bom-custom")
            self.assertEqual(eff_layout.tabs[0].label, "BOM Custom Tab")

            # 3. Scoped local .pbip_doc.json with UTF-8 BOM
            scoped_dir = tmp_path / "Sales.Report"
            scoped_dir.mkdir()
            local_bom_cfg = scoped_dir / ".pbip_doc.json"
            local_bom_cfg.write_bytes(b"\xef\xbb\xbf" + json.dumps({"html_title": "Scoped BOM Title"}).encode("utf-8"))

            stderr_scoped = io.StringIO()
            with contextlib.redirect_stderr(stderr_scoped):
                scoped_cfg = DocGenConfig().get_scoped_config(scoped_dir)
            self.assertEqual(stderr_scoped.getvalue(), "")
            self.assertEqual(scoped_cfg.html_title, "Scoped BOM Title")


if __name__ == "__main__":
    unittest.main()
