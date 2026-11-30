"""
HTML DAX User-Defined Function (UDF) Builder (functions/<function_name>.html).

Owns: HtmlFunctionBuilder.
Inputs: Function metadata dict, canonical semantic model dict, DocGenConfig, LinkResolver.
Outputs: Section-driven HTML body with signature, DAX body, reverse usage, and UDF dependencies.
Depends on: docgen.html.common, docgen.markdown.function, docgen.layout_engine, docgen.link_resolver, docgen.utils, dax_formatter.
"""

from typing import Any, Callable, Dict, List, Optional

from ..config import DocGenConfig
from ..utils import (
    sanitize_filename,
    get_measure_lookup_map,
)
from .common import escape, _render_udf_dependency_table
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_html, render_section_card
from ..markdown.function import FunctionDocBuilder
from ...dax_formatter import format_dax


class HtmlFunctionBuilder:
    """Builds individual DAX UDF page (functions/<Function>.html)."""

    def __init__(
        self,
        function_data: Dict[str, Any],
        full_model: Dict[str, Any],
        config: DocGenConfig,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.doc_builder = FunctionDocBuilder(
            function_data,
            full_model,
            config,
            project_name=project_name,
            route_manifest=route_manifest,
        )
        self.function = self.doc_builder.fn
        self.model = self.doc_builder.model
        self.config = self.doc_builder.config
        self.project_name = self.doc_builder.project_name
        self.name = self.doc_builder.name
        self.signature = self.doc_builder.signature
        self.downstream_measures = self.doc_builder.downstream_measures
        self.known_udfs = self.doc_builder.known_udfs
        self.route_manifest = self.doc_builder.route_manifest
        self.link_resolver = LinkResolver.for_entity_builder(
            self.config,
            self.route_manifest,
            "function",
            self.name,
            f"{self.config.clean_functions_subdir}/{sanitize_filename(self.name)}{self.config.html_ext_suffix}",
            is_html=True,
            model_data=self.model,
            project_name=self.project_name,
        )

    def build_content(self) -> str:
        """Assemble complete HTML content for a DAX UDF Function following section-driven modular layout."""
        rel_root = ".."
        f_name = self.name
        ret_type = (self.function.get("return_type") or "").strip() or "Variant"
        params = self.function.get("parameters", [])

        header_html = f"""      <div class="page-header">
        <h1 class="page-title">
          <span>Function: {escape(f_name)}</span>
          <span class="badge badge-dim">UDF</span>
        </h1>
        <p class="page-subtitle">Parameterized DAX function signature, evaluation logic, and dependent measures.</p>
      </div>"""

        model_url = self.link_resolver.resolve_model_overview_url(self.project_name)
        model_link = f'<a href="{model_url}">{escape(self.project_name)}</a>' if model_url else escape(self.project_name)
        kpis_html = f"""      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Model</div>
          <div class="kpi-value" style="font-size: 1.5rem;">{model_link}</div>
          <div class="kpi-sub">Semantic Model</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Return Type</div>
          <div class="kpi-value" style="font-size: 1.5rem;"><code>{escape(ret_type)}</code></div>
          <div class="kpi-sub">Result Data Type</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Parameters</div>
          <div class="kpi-value">{len(params)}</div>
          <div class="kpi-sub">Input Arguments</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Dependent Measures</div>
          <div class="kpi-value">{len(self.downstream_measures)}</div>
          <div class="kpi-sub">Downstream Usage</div>
        </div>
      </div>"""

        # 3-Tab Structure for UDF Function (Definition, Dependencies, Details)
        registry: Dict[str, Callable[[], Any]] = {
            "description": self._section_description,
            "parameters": self._section_parameters,
            "dax_formula": self._section_dax,
            "referenced_columns": lambda: self._section_referenced_columns(rel_root),
            "upstream_dependency": self._section_upstream_dependency,
            "downstream_dependents": lambda: self._section_downstream_dependents(rel_root),
            "details": lambda: self._section_technical_specifications(ret_type, params),
            "badge_legend": self._section_badge_legend,
            "rag": self._section_rag_context,
            "rag_context": self._section_rag_context,
            "udf_definition": self._section_udf_definition,
        }
        return render_document_html("function", header_html, kpis_html, registry, config=self.config)

    def _section_description(self) -> Optional[DocSection]:
        desc_html = (
            f'<p class="description-text">{escape(self.function["description"])}</p>'
            if self.function.get("description")
            else '<p class="description-text description-empty"><em>No description provided in the data model.</em></p>'
        )
        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            card_css_class="description-card",
            content=desc_html,
        )

    def _section_parameters(self) -> Optional[DocSection]:
        params = self.function.get("parameters", [])
        param_rows = []
        for p in params:
            p_name = str(p.get("name") or "").strip().strip("`")
            p_type = (p.get("data_type") or "").strip() or "Variant"
            p_desc = p.get("description") or "—"
            param_rows.append(f"""          <tr>
            <td><code>{escape(p_name)}</code></td>
            <td><code>{escape(p_type)}</code></td>
            <td>{escape(p_desc)}</td>
          </tr>""")

        param_rows_html = (
            "\n".join(param_rows)
            if param_rows
            else '<tr><td colspan="3"><em>No parameters required.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Parameter Name</th>
                  <th>Data Type</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
{param_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-params",
            title=f"Parameters ({len(params)})",
            nav_label=f"Parameters ({len(params)})",
            content=content,
        )

    def _section_dax(self) -> Optional[DocSection]:
        body = self.function.get("expression") or self.function.get("body") or ""
        formatted_dax = format_dax(
            body,
            name=self.name,
            entity_type="function",
            parameters_signature=self.signature,
            known_udfs=self.known_udfs,
        ) if body else "-- No DAX body provided"

        content = f"""          <div class="code-container">
            <div class="code-header">
              <span>DAX Body</span>
            </div>
            <pre><code id="function-dax-code">{escape(formatted_dax)}</code></pre>
          </div>"""
        return DocSection(
            section_id="tab-dax",
            title="DAX",
            nav_label="DAX",
            content=content,
        )

    def _section_badge_legend(self) -> DocSection:
        content = """          <p style="color: var(--text-muted); margin-bottom: 1rem;">Reference guide explaining DAX user-defined function classifications, parameter roles, and invocation semantics.</p>
          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 140px;">Tag / Badge</th>
                  <th style="width: 180px;">Category</th>
                  <th>Functional Meaning &amp; Role</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="badge badge-dim">UDF</span></td>
                  <td>Architecture</td>
                  <td>User-Defined Function: reusable DAX formula defined at the model level with parameterized signature.</td>
                </tr>
                <tr>
                  <td><code>Type</code></td>
                  <td>Data Type</td>
                  <td>Return and argument types (e.g. Variant, Double, String) enforced during DAX expression evaluation.</td>
                </tr>
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-legend",
            title="Legend",
            nav_label="Legend",
            title_html="Function Documentation Badges &amp; Tags Legend",
            content=content,
        )

    def _section_udf_definition(self) -> Optional[DocSection]:
        s_desc = self._section_description()
        s_params = self._section_parameters()
        s_dax = self._section_dax()
        parts = [render_section_card(s) for s in (s_desc, s_params, s_dax) if s and s.content]
        return DocSection(
            section_id="tab-desc",
            title="UDF Definition",
            nav_label="UDF Definition",
            content="\n\n".join(parts),
            wrap_card=False,
        )

    def _section_referenced_columns(self, rel_root: str) -> Optional[DocSection]:
        ref_cols = self.doc_builder.referenced_cols
        col_rows = []
        for rc in ref_cols:
            if isinstance(rc, dict):
                t_name = rc.get("table", "")
                c_name = rc.get("column", "")
            elif isinstance(rc, (list, tuple)) and len(rc) >= 2:
                t_name, c_name = str(rc[0]), str(rc[1])
            elif isinstance(rc, str) and "[" in rc:
                t_name, c_name = rc.split("[", 1)
                c_name = c_name.rstrip("]")
            else:
                t_name, c_name = "", str(rc)
            t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True) if t_name else None
            if t_url:
                t_cell = f'<a href="{t_url}">{escape(t_name)}</a>'
            elif t_name:
                t_cell = f'<code>{escape(t_name)}</code>'
            else:
                t_cell = "—"
            col_rows.append(f"""          <tr>
            <td>{t_cell}</td>
            <td><code>[{escape(c_name)}]</code></td>
          </tr>""")

        fn_col_rows_html = (
            "\n".join(col_rows)
            if col_rows
            else '<tr><td colspan="2"><em>No physical model columns directly referenced in this UDF body.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Table</th>
                  <th>Column Name</th>
                </tr>
              </thead>
              <tbody>
{fn_col_rows_html}
              </tbody>
            </table>
          </div>"""
        return DocSection(
            section_id="tab-cols",
            title=f"Referenced Columns ({len(ref_cols)})",
            nav_label=f"Referenced Columns ({len(ref_cols)})",
            content=content,
        )

    def _section_upstream_dependency(self) -> Optional[DocSection]:
        ref_funcs = self.doc_builder.referenced_functions
        if ref_funcs:
            upstream_funcs_html = _render_udf_dependency_table(
                ref_funcs, self.model, self.link_resolver, self.project_name
            )
        else:
            upstream_funcs_html = '<p style="color: var(--text-muted);"><em>Leaf UDF: No upstream UDF functions or measures referenced.</em></p>'

        return DocSection(
            section_id="tab-upstream",
            title=f"Upstream Dependency ({len(ref_funcs)})",
            nav_label=f"Upstream ({len(ref_funcs)})",
            content=upstream_funcs_html,
        )

    def _section_downstream_dependents(self, rel_root: str) -> Optional[DocSection]:
        down_measures = self.downstream_measures
        down_funcs = self.doc_builder.downstream_functions
        total_down = len(down_measures) + len(down_funcs)

        measure_lookup = get_measure_lookup_map(self.model)
        meas_rows = []
        for dm in down_measures:
            if isinstance(dm, dict):
                m_name = dm.get("name", "")
                t_name = dm.get("table", "Model")
            else:
                m_name = str(dm)
                m_info = measure_lookup.get(m_name, {})
                t_name = m_info.get("table", "Model")
            m_url = self.link_resolver.resolve_measure_url(t_name, m_name, model_scoped=True)
            t_url = self.link_resolver.resolve_table_url(t_name, model_scoped=True)
            m_cell = f'<strong><a href="{m_url}">[{escape(m_name)}]</a></strong>' if m_url else f'<strong>[{escape(m_name)}]</strong>'
            t_cell = f'<a href="{t_url}">{escape(t_name)}</a>' if t_url else f'<code>{escape(t_name)}</code>'
            meas_rows.append(f"""          <tr>
            <td>{m_cell}</td>
            <td>{t_cell}</td>
          </tr>""")

        funcs_html = ""
        if down_funcs:
            funcs_table = _render_udf_dependency_table(
                down_funcs, self.model, self.link_resolver, self.project_name
            )
            funcs_html = f"""
          <div style="margin-top: 1rem;">
            <div class="spec-group-title">Dependent UDF Functions ({len(down_funcs)})</div>
            {funcs_table}
          </div>"""

        fn_meas_rows_html = (
            "\n".join(meas_rows)
            if meas_rows
            else '<tr><td colspan="2"><em>No measures currently invoke this function.</em></td></tr>'
        )
        content = f"""          <div class="table-responsive">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Measure</th>
                  <th>Host Table</th>
                </tr>
              </thead>
              <tbody>
{fn_meas_rows_html}
              </tbody>
            </table>
          </div>{funcs_html}"""
        return DocSection(
            section_id="tab-downstream",
            title=f"Downstream Dependents ({total_down})",
            nav_label=f"Downstream ({total_down})",
            content=content,
        )

    def _section_technical_specifications(self, ret_type: str, params: List[Dict[str, Any]]) -> Optional[DocSection]:
        safe_ret = (ret_type or "").strip() or "Variant"
        content = f"""          <table class="data-table">
            <tbody>
              <tr><td><strong>Function Name</strong></td><td><code>{escape(self.name)}</code></td></tr>
              <tr><td><strong>Signature</strong></td><td><code>{escape(self.name)}{escape(self.signature)}</code></td></tr>
              <tr><td><strong>Return Type</strong></td><td><code>{escape(safe_ret)}</code></td></tr>
              <tr><td><strong>Parameters Count</strong></td><td>{len(params)}</td></tr>
              <tr><td><strong>Downstream Dependent Measures</strong></td><td>{len(self.downstream_measures)}</td></tr>
            </tbody>
          </table>"""
        return DocSection(
            section_id="tab-tech",
            title="Technical Specifications",
            nav_label="Technical Specifications",
            content=content,
        )

    def _section_rag_context(self) -> Optional[DocSection]:
        content = f"""          <ul class="spec-list">
            <li><strong>Invocation Syntax</strong>: Call this function inside DAX measures or calculated columns using <code>{escape(self.name)}{escape(self.signature)}</code>.</li>
            <li><strong>Reuse Guidance</strong>: Prefer invoking <code>{escape(self.name)}</code> over duplicating its inline DAX logic when implementing new measures with identical parameterization.</li>
          </ul>"""
        return DocSection(
            section_id="tab-rag",
            title="Semantic Context for AI & RAG",
            nav_label="AI & RAG Context",
            title_html="Semantic Context for AI &amp; RAG",
            content=content,
        )
