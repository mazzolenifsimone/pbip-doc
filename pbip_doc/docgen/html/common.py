"""
Shared HTML escaping, inline SVG icon helpers, and reusable UDF dependency table renderer.

Owns: escape, get_svg_galaxy, get_svg_star, get_svg_utility, get_svg_dataflow, get_svg_datamodel, get_svg_report, _render_udf_dependency_table.
Inputs: Raw strings/values, SVG dimensions/classes, UDF function lists and model metadata.
Outputs: Escaped HTML strings, inline SVG markup, and HTML table fragments.
Depends on: html (stdlib), docgen.utils.resolve_function_metadata.
"""

from typing import Any, Dict, List, Optional
import html

from ..utils import resolve_function_metadata


def escape(val: Any, quote: bool = True) -> str:
    """Safe HTML escaping for strings and values."""
    if val is None:
        return ""
    return html.escape(str(val), quote=quote)


def get_svg_galaxy(width: int = 14, height: int = 14, css_class: str = "") -> str:
    """Returns minimal elegant SVG icon for full galaxy multi-fact schema."""
    cls = f"svg-icon-galaxy {css_class}".strip() if css_class != "svg-icon-galaxy" else "svg-icon-galaxy"
    return (
        f'<svg class="{cls}" width="{width}" height="{height}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align: -2px;">'
        '<circle cx="12" cy="12" r="2.5"></circle>'
        '<ellipse cx="12" cy="12" rx="10" ry="4" transform="rotate(-30 12 12)"></ellipse>'
        '<ellipse cx="12" cy="12" rx="10" ry="4" transform="rotate(30 12 12)"></ellipse>'
        '</svg>'
    )


def get_svg_star(width: int = 14, height: int = 14, css_class: str = "") -> str:
    """Returns minimal elegant SVG icon for star cluster schema."""
    cls = f"svg-icon-star {css_class}".strip() if css_class != "svg-icon-star" else "svg-icon-star"
    return (
        f'<svg class="{cls}" width="{width}" height="{height}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align: -2px;">'
        '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"></polygon>'
        '</svg>'
    )


def get_svg_utility(width: int = 14, height: int = 14, css_class: str = "") -> str:
    """Returns minimal elegant SVG icon for utility tables & parameters."""
    cls = f"svg-icon-utility {css_class}".strip() if css_class != "svg-icon-utility" else "svg-icon-utility"
    return (
        f'<svg class="{cls}" width="{width}" height="{height}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align: -2px;">'
        '<rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect>'
        '<line x1="3" y1="9" x2="21" y2="9"></line>'
        '<line x1="9" y1="21" x2="9" y2="9"></line>'
        '</svg>'
    )


def get_svg_dataflow(width: int = 20, height: int = 20, css_class: str = "") -> str:
    """Returns minimal theme-reactive SVG icon for Power Query ETL / Dataflow."""
    cls = f"svg-icon-dataflow {css_class}".strip() if css_class != "svg-icon-dataflow" else "svg-icon-dataflow"
    return (
        f'<svg class="{cls}" width="{width}" height="{height}" viewBox="0 0 100 100" fill="none" '
        'stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="10" y="10" width="80" height="80" rx="8" fill="none" stroke="currentColor" stroke-width="7" />'
        '<path d="M 38 32 V 68 M 38 50 H 57 A 5 5 0 0 0 62 45 V 32" fill="none" stroke="currentColor" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" />'
        '<circle cx="38" cy="32" r="8" fill="currentColor" stroke="none" />'
        '<circle cx="62" cy="32" r="8" fill="currentColor" stroke="none" />'
        '<circle cx="38" cy="68" r="8" fill="currentColor" stroke="none" />'
        '</svg>'
    )


def get_svg_datamodel(width: int = 20, height: int = 20, css_class: str = "") -> str:
    """Returns minimal theme-reactive SVG icon for Semantic Model."""
    cls = f"svg-icon-datamodel {css_class}".strip() if css_class != "svg-icon-datamodel" else "svg-icon-datamodel"
    return (
        f'<svg class="{cls}" width="{width}" height="{height}" viewBox="0 0 100 100" fill="none" '
        'stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="10" y="10" width="80" height="80" rx="8" fill="none" stroke="currentColor" stroke-width="7" />'
        '<circle cx="29" cy="39" r="7" fill="currentColor" stroke="none" />'
        '<circle cx="50" cy="39" r="7" fill="currentColor" stroke="none" />'
        '<circle cx="71" cy="39" r="7" fill="currentColor" stroke="none" />'
        '<circle cx="29" cy="61" r="7" fill="currentColor" stroke="none" />'
        '<circle cx="50" cy="61" r="7" fill="currentColor" stroke="none" />'
        '</svg>'
    )


def get_svg_report(width: int = 20, height: int = 20, css_class: str = "") -> str:
    """Returns minimal theme-reactive SVG icon for Report."""
    cls = f"svg-icon-report {css_class}".strip() if css_class != "svg-icon-report" else "svg-icon-report"
    return (
        f'<svg class="{cls}" width="{width}" height="{height}" viewBox="0 0 100 100" fill="none" '
        'stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="10" y="10" width="80" height="80" rx="8" fill="none" stroke="currentColor" stroke-width="7" />'
        '<path d="M 33 28 V 72 M 50 41 V 72 M 67 54 V 72" fill="none" stroke="currentColor" stroke-width="7" stroke-linecap="round" />'
        '</svg>'
    )


def _render_udf_dependency_table(
    functions: List[str],
    model: Dict[str, Any],
    link_resolver: Optional[Any] = None,
    project_name: Optional[str] = None,
) -> str:
    """
    Renders standardized HTML table for DAX User-Defined Functions (UDFs) dependencies.
    Columns: | Function | Parameters | Return Type | Data Model |
    100% Vanilla Python standard library.
    """
    if not functions:
        return ""
    fn_rows = []
    for fn in functions:
        f_meta = resolve_function_metadata(model, fn, fallback_model_name=project_name)
        fn_url = link_resolver.resolve_function_url(fn, model_scoped=True) if link_resolver else ""
        fn_cell = f'<a href="{escape(fn_url, quote=True)}"><code>{escape(fn)}()</code></a>' if fn_url else f'<code>{escape(fn)}()</code>'
        params_cell = f'<code>{escape(f_meta["parameters_signature"])}</code>'
        ret_val = f_meta["return_type"]
        ret_cell = f'<code>{escape(ret_val)}</code>' if ret_val != "—" else '<code>—</code>'
        mod_cell = f'<span class="badge badge-outline">{escape(f_meta["model_name"])}</span>'
        fn_rows.append(f"""          <tr>
            <td>{fn_cell}</td>
            <td>{params_cell}</td>
            <td>{ret_cell}</td>
            <td>{mod_cell}</td>
          </tr>""")

    return f"""<div class="table-responsive">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Function</th>
                    <th>Parameters</th>
                    <th>Return Type</th>
                    <th>Data Model</th>
                  </tr>
                </thead>
                <tbody>
{chr(10).join(fn_rows)}
                </tbody>
              </table>
            </div>"""
