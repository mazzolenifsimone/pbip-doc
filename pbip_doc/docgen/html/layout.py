"""
Shared HTML Layout Utilities and Workspace Shell for Native Documentation Portal.

Owns: resolve_html_theme_mode, get_html_theme_attr, get_relative_root, get_expression_badge_info, resolve_logo_asset, SVG brand color helpers, and WorkspaceHtmlLayoutBuilder.
Inputs: Theme config strings, relative file paths, expression metadata, custom logo paths/presets, WorkspaceScanResult, DocGenConfig, RouteManifest.
Outputs: HTML theme attributes, relative root prefixes, CSS badge metadata, themed SVG/logo assets, and full enterprise HTML page shells with unified sidebar navigation.
Depends on: model_schema.resolve_expression_type_and_inline, docgen.relationship_diagram, docgen.config, docgen.link_resolver, docgen.route_manifest, docgen.utils, docgen.html.common, codebase_scanner.
"""
from typing import Any, Dict, List, Optional, Tuple, Union
from pathlib import Path
import re
import sys

from ...model_schema import resolve_expression_type_and_inline
from ...codebase_scanner import WorkspaceScanResult, DiscoveredModel, DiscoveredReport
from ... import __version__
from ..config import DocGenConfig
from ..link_resolver import PublicationScope
from ..route_manifest import RouteManifest, RouteTarget
from ..utils import clean_project_name
from .common import (
    escape,
    get_svg_dataflow,
    get_svg_datamodel,
    get_svg_report,
)


def resolve_html_theme_mode(html_theme: Optional[str]) -> Optional[str]:
    """Normalizes html_theme config into 'light', 'dark', or None (for 'auto')."""
    normalized = (html_theme or "auto").strip().lower()
    if normalized in ("light", "dark"):
        return normalized
    return None


def get_html_theme_attr(html_theme: Optional[str]) -> str:
    """Returns the HTML root data-theme attribute string for forced light/dark themes."""
    mode = resolve_html_theme_mode(html_theme)
    return f' data-theme="{mode}"' if mode else ""


def get_relative_root(current_path: str) -> str:
    """Calculates relative root path (e.g. '.', '..', '../..') from current file path."""
    parts = current_path.replace("\\", "/").strip("/").split("/")
    depth = len(parts) - 1
    if depth <= 0:
        return "."
    return "/".join([".."] * depth)


from ..relationship_diagram import (
    ROLE_CONFIG as ROLE_CONFIG,
    get_table_role_badge_class as get_table_role_badge_class,
    get_table_role_short as get_table_role_short,
)


def get_expression_badge_info(expr_or_data: Any) -> Tuple[str, str, str]:
    """
    Returns canonical (badge_class, display_label, short_label) for a Power Query ETL expression.
    - badge_class: CSS badge class ('badge-etl-loaded', 'badge-etl-staging', etc.)
    - display_label: Standard label for titles and KPI cards ('Loaded', 'Staging', 'Param', 'Func', 'Inline')
    - short_label: Standard label for sidebar ('Loaded', 'Staging', 'Param', 'Func', 'Inline')
    """
    if isinstance(expr_or_data, str):
        k = expr_or_data.upper().strip()
    else:
        k = resolve_expression_type_and_inline(expr_or_data)["expression_type"]

    if k in ("LOADED_TABLE", "LOADED", "TABLE"):
        return "badge-etl-loaded", "Loaded", "Loaded"
    if k in ("PARAMETER", "PARAM"):
        return "badge-etl-param", "Param", "Param"
    if k in ("CUSTOM_FUNCTION", "FUNCTION", "FUNC"):
        return "badge-etl-func", "Func", "Func"
    if k in ("INLINE_TABLE", "INLINE"):
        return "badge-etl-inline", "Inline", "Inline"
    return "badge-etl-staging", "Staging", "Staging"


_DEFAULT_LARGE_LOGO_KEYS = {
    "",
    "default",
    "logo",
    "pbip_doc_logo_large",
    "logo_large",
}


def _build_brand_svg_style(
    html_theme: Optional[str] = "auto",
    include_fill: bool = False,
    include_text: bool = False,
) -> Tuple[str, str, str, str]:
    """
    Returns (style_block_inner, stroke_color, fill_color, text_color) aligned with html_theme:
      - 'light': forced light palette (#0078D4 / #2B579A) with NO @media query
      - 'dark': forced dark palette (#50E6FF / #E6E6E6) with NO @media query
      - 'auto': default light palette + @media (prefers-color-scheme: dark) override
    """
    mode = resolve_html_theme_mode(html_theme)
    if mode == "dark":
        lines = ["      .brand-stroke { stroke: #50E6FF; }"]
        if include_fill:
            lines.append("      .brand-fill { fill: #50E6FF; }")
        if include_text:
            lines.append("      .brand-text { fill: #E6E6E6; }")
        return "\n".join(lines), "#50E6FF", "#50E6FF", "#E6E6E6"

    lines = ["      .brand-stroke { stroke: #0078D4; }"]
    if include_fill:
        lines.append("      .brand-fill { fill: #0078D4; }")
    if include_text:
        lines.append("      .brand-text { fill: #2B579A; }")

    if mode != "light":
        dark_rules = ["        .brand-stroke { stroke: #50E6FF; }"]
        if include_fill:
            dark_rules.append("        .brand-fill { fill: #50E6FF; }")
        if include_text:
            dark_rules.append("        .brand-text { fill: #E6E6E6; }")
        lines.append("      @media (prefers-color-scheme: dark) {")
        lines.extend(dark_rules)
        lines.append("      }")

    return "\n".join(lines), "#0078D4", "#0078D4", "#2B579A"


def _build_default_large_logo_svg(html_theme: Optional[str] = "auto") -> str:
    """Builds the default extended PBIP Doc Gen vector logo respecting html_theme."""
    style_css, stroke_hex, fill_hex, text_hex = _build_brand_svg_style(
        html_theme=html_theme,
        include_fill=True,
        include_text=True,
    )
    bracket_stroke = "#50E6FF" if resolve_html_theme_mode(html_theme) == "dark" else "#2B579A"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 180" fill="none">
  <defs>
    <style>
{style_css}
    </style>
  </defs>
  <g class="brand-stroke" stroke="{stroke_hex}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round">
    <!-- Book 1 (Bottom) -->
    <g transform="translate(18, 74)">
      <path d="M 8,12 L 42,-9 V 43 L 0" fill="none" />
      <path d="M 8,12 C 2,16 12,24 22,19 L 41,7 V 58 L 22,71 C 12,76 2,68 8,64 Z" fill="none" />
      <line x1="22" y1="19" x2="22" y2="71" />
    </g>

    <!-- Book 2 (Middle) -->
    <g transform="translate(52, 48)">
      <path d="M 8,12 L 42,-9 V 69 L 0" fill="none" />
      <path d="M 8,12 C 2,16 12,24 22,19 L 41,7 V 85 L 22,97 C 12,102 2,94 8,90 Z" fill="none" />
      <line x1="22" y1="19" x2="22" y2="97" />
    </g>

    <!-- Book 3 (Top) -->
    <g transform="translate(86, 22)">
      <path d="M 8,12 L 42,-9 V 5 L 0" fill="none" />
      <path d="M 8,12 C 2,16 12,24 22,19 L 54,-1 V 103 L 22,123 C 12,128 2,120 8,116 Z" fill="none" />
      <line x1="22" y1="19" x2="22" y2="123" />

      <!-- Isometric Curly Brackets -->
      <g class="brand-stroke" fill="none" stroke="{bracket_stroke}" stroke-width="4" transform="translate(38, 61) scale(0.7) skewY(-31)">
        <path d="M -4,-14 C -8,-14 -10,-12 -10,-8 C -10,-4 -12,-2 -14,0 C -12,2 -10,4 -10,8 C -10,12 -8,14 -4,14" />
        <path d="M 4,-14 C 8,-14 10,-12 10,-8 C 10,-4 12,-2 14,0 C 12,2 10,4 10,8 C 10,12 8,14 4,14" />
      </g>

      <!-- Ribbon Bookmark -->
      <polygon class="brand-fill" points="33.2,12 41.2,7 41.2,34 37.2,30 33.2,37" fill="{fill_hex}" stroke="none" />
      <line x1="22" y1="19" x2="54" y2="-1" />
    </g>
  </g>

  <!-- Project Name -->
  <text class="brand-text" x="160" y="80" fill="{text_hex}" font-family="system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif" font-size="73" font-weight="600" letter-spacing="-0.03em" dominant-baseline="central">pbip-doc</text>
</svg>"""


def _balance_svg_colors(svg_text: str, html_theme: Optional[str] = "auto") -> str:
    """
    Substitutes 'currentColor' in custom SVG markup with an explicit brand hex color
    aligned to `html_theme` ('#50E6FF' when html_theme == 'dark', '#0078D4' otherwise)
    so standalone <img> tags do not fall back to black on dark backgrounds (Edge Case EC-1).
    Ensures the root <svg> element contains xmlns="http://www.w3.org/2000/svg".
    """
    if not svg_text:
        return svg_text

    mode = resolve_html_theme_mode(html_theme)
    brand_hex = "#50E6FF" if mode == "dark" else "#0078D4"

    res = svg_text
    # Ensure xmlns attribute exists for standalone rendering (case-insensitive <svg>)
    if re.search(r"<svg\b", res, re.IGNORECASE) and not re.search(r"\bxmlns\s*=", res, re.IGNORECASE):
        res = re.sub(r"<svg\b", '<svg xmlns="http://www.w3.org/2000/svg"', res, count=1, flags=re.IGNORECASE)

    # Substitute currentColor with theme-aligned brand color
    res = re.sub(r'stroke=["\']currentColor["\']', f'stroke="{brand_hex}"', res, flags=re.IGNORECASE)
    res = re.sub(r'fill=["\']currentColor["\']', f'fill="{brand_hex}"', res, flags=re.IGNORECASE)
    res = re.sub(r'currentColor', brand_hex, res, flags=re.IGNORECASE)
    return res


def resolve_logo_asset(
    icon_choice: Optional[str] = "default",
    base_path: Optional[Path] = None,
    html_theme: Optional[str] = "auto",
) -> Tuple[str, Union[str, bytes], str]:
    """
    DEV-076 / DEV-084 / DEV-085: Resolves the sidebar header logo asset and emits it statically
    once in assets/logo.<ext>, honoring `html_theme` ('light', 'dark', 'auto') and emitting
    informative [WARNING] messages to stderr when a custom logo input falls back to default.
    Supports:
      - 'default' / 'logo' / 'pbip_doc_logo_large' / 'logo_large': Official PBIP Doc Gen large vector logo
      - 'pbip_doc_logo' / 'logo_compact': Official compact square isometric icon
      - Presets: 'cube', 'database', 'barchart', 'fabric', 'catalog', 'book'
      - Path to local .svg file -> assets/logo.svg
      - Path to local .png / .jpg / .jpeg / .webp / .gif file -> assets/logo.<ext> (raw bytes, no Base64)
      - Direct inline <svg> snippet -> assets/logo.svg (case-insensitive)
      - Direct inline <img src="..."> -> decoded/resolved to assets/logo.<ext> (case-insensitive)
      - Direct Data-URI ('data:image/...') -> decoded to assets/logo.<ext> (case-insensitive)
    Returns:
      (asset_rel_path, asset_content, logo_filename)
      e.g. ("assets/logo.svg", svg_content_str, "logo.svg") or ("assets/logo.png", png_bytes, "logo.png")
    100% Python Standard Library.
    """
    choice = (icon_choice or "default").strip()
    choice_lower = choice.lower()

    # 1. Direct Data-URI ('data:image/...')
    if choice_lower.startswith("data:image/"):
        try:
            import base64
            import urllib.parse
            header, data_part = choice.split(",", 1)
            header_lower = header.lower()
            is_b64 = ";base64" in header_lower
            mime = header_lower.split(";")[0][5:].strip()
            ext = ".png"
            if "svg" in mime:
                ext = ".svg"
            elif "jpeg" in mime or "jpg" in mime:
                ext = ".jpg"
            elif "webp" in mime:
                ext = ".webp"
            elif "gif" in mime:
                ext = ".gif"

            if is_b64:
                clean_b64 = re.sub(r"\s+", "", data_part)
                if not clean_b64:
                    raise ValueError("empty base64 payload")
                decoded = base64.b64decode(clean_b64, validate=True)
                if ext == ".svg":
                    content: Union[str, bytes] = _balance_svg_colors(
                        decoded.decode("utf-8", errors="replace"),
                        html_theme=html_theme,
                    )
                else:
                    content = decoded
            else:
                raw_str = urllib.parse.unquote(data_part)
                if ext == ".svg":
                    content = _balance_svg_colors(raw_str, html_theme=html_theme)
                else:
                    content = raw_str.encode("utf-8")
            return f"assets/logo{ext}", content, f"logo{ext}"
        except Exception as exc:
            print(
                f"[WARNING] Failed to decode custom sidebar_icon Data-URI: {exc}. Falling back to default logo.",
                file=sys.stderr,
            )
            return "assets/logo.svg", _build_default_large_logo_svg(html_theme=html_theme), "logo.svg"

    # 2. Direct inline <img ...>
    if choice_lower.startswith("<img"):
        src_match = re.search(r'src=["\']([^"\']+)["\']', choice, re.IGNORECASE)
        if src_match:
            img_src = src_match.group(1).strip()
            if img_src.lower().startswith("data:image/"):
                return resolve_logo_asset(img_src, base_path=base_path, html_theme=html_theme)
            for p in [Path(img_src), (base_path / img_src if base_path else None), Path.cwd() / img_src]:
                if p and p.is_file():
                    return resolve_logo_asset(str(p), base_path=base_path, html_theme=html_theme)
        print(
            f"[WARNING] Could not resolve custom sidebar_icon <img> source '{choice}'. Falling back to default logo.",
            file=sys.stderr,
        )
        return "assets/logo.svg", _build_default_large_logo_svg(html_theme=html_theme), "logo.svg"

    # 3. Direct inline <svg ...>
    if choice_lower.startswith("<svg"):
        return "assets/logo.svg", _balance_svg_colors(choice, html_theme=html_theme), "logo.svg"

    # 4. Built-in presets & Official Logo
    key = choice_lower.replace(".svg", "").replace("-", "_")
    style_stroke, stroke_hex, _, _ = _build_brand_svg_style(html_theme=html_theme)

    if key in ("cube", "semantic_model"):
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{stroke_hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <defs>
    <style>
{style_stroke}
    </style>
  </defs>
  <g class="brand-stroke">
    <path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/>
    <polyline points="3.27 6.96 12 12.01 20.73 6.96"/>
    <line x1="12" y1="22.08" x2="12" y2="12"/>
  </g>
</svg>"""
        return "assets/logo.svg", svg, "logo.svg"

    if key in ("database", "cylinder"):
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{stroke_hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <defs>
    <style>
{style_stroke}
    </style>
  </defs>
  <g class="brand-stroke">
    <ellipse cx="12" cy="5" rx="9" ry="3"/>
    <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/>
    <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/>
  </g>
</svg>"""
        return "assets/logo.svg", svg, "logo.svg"

    if key in ("barchart", "chart", "analytics"):
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{stroke_hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <defs>
    <style>
{style_stroke}
    </style>
  </defs>
  <g class="brand-stroke">
    <line x1="18" y1="20" x2="18" y2="10"/>
    <line x1="12" y1="20" x2="12" y2="4"/>
    <line x1="6" y1="20" x2="6" y2="14"/>
    <line x1="3" y1="20" x2="21" y2="20"/>
  </g>
</svg>"""
        return "assets/logo.svg", svg, "logo.svg"

    if key in ("fabric", "hexagon", "workspace"):
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{stroke_hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <defs>
    <style>
{style_stroke}
    </style>
  </defs>
  <g class="brand-stroke">
    <path d="M12 2L2 7l10 5 10-5-10-5z"/>
    <path d="M2 17l10 5 10-5"/>
    <path d="M2 12l10 5 10-5"/>
  </g>
</svg>"""
        return "assets/logo.svg", svg, "logo.svg"

    if key in ("catalog", "book"):
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{stroke_hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <defs>
    <style>
{style_stroke}
    </style>
  </defs>
  <g class="brand-stroke">
    <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>
    <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>
  </g>
</svg>"""
        return "assets/logo.svg", svg, "logo.svg"

    if key in ("pbip_doc_logo", "logo_compact"):
        compact_style, c_stroke, c_fill, _ = _build_brand_svg_style(
            html_theme=html_theme,
            include_fill=True,
            include_text=False,
        )
        bracket_stroke = "#50E6FF" if resolve_html_theme_mode(html_theme) == "dark" else "#2B579A"
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  <defs>
    <style>
{compact_style}
    </style>
  </defs>
  <g class="brand-stroke" stroke="{c_stroke}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round">
    <!-- Book 1 (Bottom) -->
    <g transform="translate(18, 74)">
      <path d="M 8,12 L 42,-9 V 43 L 0" fill="none" />
      <path d="M 8,12 C 2,16 12,24 22,19 L 41,7 V 58 L 22,71 C 12,76 2,68 8,64 Z" fill="none" />
      <line x1="22" y1="19" x2="22" y2="71" />
    </g>

    <!-- Book 2 (Middle) -->
    <g transform="translate(52, 48)">
      <path d="M 8,12 L 42,-9 V 69 L 0" fill="none" />
      <path d="M 8,12 C 2,16 12,24 22,19 L 41,7 V 85 L 22,97 C 12,102 2,94 8,90 Z" fill="none" />
      <line x1="22" y1="19" x2="22" y2="97" />
    </g>

    <!-- Book 3 (Top) -->
    <g transform="translate(86, 22)">
      <path d="M 8,12 L 42,-9 V 5 L 0" fill="none" />
      <path d="M 8,12 C 2,16 12,24 22,19 L 54,-1 V 103 L 22,123 C 12,128 2,120 8,116 Z" fill="none" />
      <line x1="22" y1="19" x2="22" y2="123" />

      <!-- Isometric Curly Brackets -->
      <g class="brand-stroke" fill="none" stroke="{bracket_stroke}" stroke-width="2" transform="translate(38, 61) scale(0.7) skewY(-31)">
        <path d="M -4,-14 C -8,-14 -10,-12 -10,-8 C -10,-4 -12,-2 -14,0 C -12,2 -10,4 -10,8 C -10,12 -8,14 -4,14" />
        <path d="M 4,-14 C 8,-14 10,-12 10,-8 C 10,-4 12,-2 14,0 C 12,2 10,4 10,8 C 10,12 8,14 4,14" />
      </g>

      <!-- Ribbon Bookmark -->
      <polygon class="brand-fill" points="33.2,12 41.2,7 41.2,34 37.2,30 33.2,37" fill="{c_fill}" stroke="none" />
      <line x1="22" y1="19" x2="54" y2="-1" />
    </g>
  </g>
</svg>"""
        return "assets/logo.svg", svg, "logo.svg"

    # 5. Path to local image file (.svg, .png, .jpg, .webp, etc.)
    if key not in _DEFAULT_LARGE_LOGO_KEYS:
        file_candidate = None
        for p in [Path(choice), (base_path / choice if base_path else None), Path.cwd() / choice]:
            if p and p.is_file():
                file_candidate = p
                break

        if file_candidate and file_candidate.is_file():
            suffix = file_candidate.suffix.lower()
            if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                try:
                    raw_bytes = file_candidate.read_bytes()
                    return f"assets/logo{suffix}", raw_bytes, f"logo{suffix}"
                except Exception as exc:
                    print(
                        f"[WARNING] Failed to read custom sidebar_icon file '{file_candidate}': {exc}. Falling back to default logo.",
                        file=sys.stderr,
                    )
            else:
                try:
                    raw_svg = file_candidate.read_text(encoding="utf-8")
                    return "assets/logo.svg", _balance_svg_colors(raw_svg, html_theme=html_theme), "logo.svg"
                except Exception as exc:
                    print(
                        f"[WARNING] Failed to read custom sidebar_icon SVG '{file_candidate}': {exc}. Falling back to default logo.",
                        file=sys.stderr,
                    )
        else:
            print(
                f"[WARNING] Custom sidebar_icon '{choice}' not found (neither a built-in preset nor an existing file). Falling back to default logo.",
                file=sys.stderr,
            )

    # 6. Default / Extended Large Logo (pbip_doc_logo_large)
    return "assets/logo.svg", _build_default_large_logo_svg(html_theme=html_theme), "logo.svg"


class WorkspaceHtmlLayoutBuilder:
    """
    Renders the unified enterprise HTML shell wrapping all workspace pages
    with an accordion navigation tree spanning all Semantic Models and Reports.
    """

    def __init__(
        self,
        workspace_scan: WorkspaceScanResult,
        config: DocGenConfig,
        workspace_title: Optional[str] = None,
        publication_scope: Optional[PublicationScope] = None,
        route_manifest: Optional[RouteManifest] = None,
    ):
        self.scan = workspace_scan
        self.config = config
        self.publication_scope = publication_scope or PublicationScope.from_config(self.config)
        self.route_manifest = route_manifest or RouteManifest.build(
            scan_result=self.scan,
            scope=self.publication_scope,
            config=self.config,
            is_workspace=True,
        )
        self.workspace_title = workspace_title or self.config.html_title or f"{clean_project_name(self.scan.root_path.name)} Workspace"
        self.logo_rel_path, self.logo_content, self.logo_filename = resolve_logo_asset(
            self.config.sidebar_icon,
            base_path=self.scan.root_path,
            html_theme=self.config.html_theme,
        )

    def wrap_page(
        self,
        current_path: str,
        page_title: str,
        breadcrumbs: List[Tuple[str, Optional[str]]],
        content_html: str,
    ) -> str:
        """Wraps content_html into a responsive enterprise layout with unified sidebar."""
        rel_root = get_relative_root(current_path)
        css_url = f"{rel_root}/assets/style.css"
        ws_target = self.route_manifest.resolve_workspace_index()
        if ws_target is not None:
            index_url = ws_target.get_url(current_path, is_html=True, html_extension=self.config.html_ext_suffix)
        elif self.route_manifest.is_workspace_manifest():
            index_url = f"{rel_root}/index{self.config.html_ext_suffix}"
        else:
            m_target = self.route_manifest.resolve_model()
            index_url = (
                m_target.get_url(current_path, is_html=True, html_extension=self.config.html_ext_suffix)
                if (m_target is not None and not m_target.is_external)
                else None
            )

        sidebar_html = self._build_unified_sidebar(current_path, rel_root)
        breadcrumbs_html = self._build_breadcrumbs(breadcrumbs)

        escaped_title = escape(page_title)
        escaped_workspace = escape(self.workspace_title)
        logo_url = f"{rel_root}/assets/{self.logo_filename}"
        theme_attr = get_html_theme_attr(self.config.html_theme)

        logo_inner = f"""          <div class="sidebar-logo-image">
            <img src="{logo_url}" class="logo-icon" alt="Logo">
          </div>
          <div class="sidebar-logo-text">
            <span class="logo-text">{escaped_workspace}</span>
          </div>"""
        if index_url:
            logo_block = f"""        <a href="{index_url}" class="sidebar-logo" title="{escaped_workspace}">
{logo_inner}
        </a>"""
        else:
            logo_block = f"""        <div class="sidebar-logo" title="{escaped_workspace}">
{logo_inner}
        </div>"""

        return f"""<!DOCTYPE html>
<html lang="en"{theme_attr}>
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{escaped_title} | {escaped_workspace}</title>
  <link rel="stylesheet" href="{css_url}">
</head>
<body>
  <div class="wiki-layout">
    <input type="checkbox" id="sidebar-toggle" class="sidebar-toggle-input" hidden>
    <!-- Sidebar Navigation -->
    <aside class="wiki-sidebar" id="sidebar">
      <div class="sidebar-header">
{logo_block}
      </div>

      <nav class="sidebar-nav">
{sidebar_html}
      </nav>
      <div class="sidebar-footer">
        <div class="sidebar-footer-info">
          <span class="footer-lbl">Generated by</span>
          <span class="footer-app">pbip-doc</span>
          <span class="footer-version">v{__version__}</span>
        </div>
      </div>
    </aside>

    <!-- Main Content Container -->
    <div class="wiki-main">
      <header class="wiki-topbar">
        <label for="sidebar-toggle" class="sidebar-toggle-btn" title="Toggle Sidebar">
          <svg class="sidebar-toggle-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="3" y1="12" x2="21" y2="12"></line>
            <line x1="3" y1="6" x2="21" y2="6"></line>
            <line x1="3" y1="18" x2="21" y2="18"></line>
          </svg>
        </label>
        <div class="topbar-left">
          <div class="wiki-breadcrumbs">
            {breadcrumbs_html}
          </div>
        </div>
      </header>

      <main class="wiki-article">
{content_html}
      </main>
    </div>
  </div>
</body>
</html>
"""

    def _build_breadcrumbs(self, breadcrumbs: List[Tuple[str, Optional[str]]]) -> str:
        lines = []
        for idx, (label, link) in enumerate(breadcrumbs):
            escaped_lbl = escape(label)
            if idx > 0:
                lines.append('<span class="breadcrumb-sep">/</span>')
            if link:
                lines.append(f'<a href="{escape(link)}">{escaped_lbl}</a>')
            else:
                lines.append(f'<span class="breadcrumb-current">{escaped_lbl}</span>')
        return " ".join(lines)

    @staticmethod
    def _is_target_active(target: Optional[RouteTarget], current_path: str, ext_sfx: str) -> bool:
        if target is None or target.is_external or not target.canonical_path:
            return False
        norm_cur = (current_path or "").replace("\\", "/").lstrip("/")
        return norm_cur == f"{target.canonical_path.lstrip('/')}{ext_sfx}"

    def _get_model_sidebar_data(self, model: DiscoveredModel) -> Dict[str, Any]:
        """Resolves publication scope, table routes, and ETL visibility metadata from RouteManifest."""
        manifest = self.route_manifest
        scoped_cfg = self.config.get_scoped_config(model.artifact_id)
        published_tables = model.get_published_tables(scoped_cfg)
        raw_df_tables = model.get_dataflow_tables() if hasattr(model, "get_dataflow_tables") else [
            t for t in published_tables if model.table_roles.get(t) not in ("CALCULATION_GROUP", "CALC_GROUP")
        ]
        df_tables = [t for t in raw_df_tables if t in published_tables]

        model_target = manifest.resolve_model(model.name)
        if model_target is not None and model_target.is_external:
            model_target = None

        table_targets: List[Tuple[str, RouteTarget]] = []
        for t_name in sorted(published_tables):
            t_target = manifest.get_model_table_target(model.name, t_name)
            if t_target is not None:
                table_targets.append((t_name, t_target))

        is_model_pub = (model_target is not None) or bool(table_targets)

        etl_index_target = manifest.resolve_etl_index(model.name)
        if etl_index_target is not None and etl_index_target.is_external:
            etl_index_target = None
        has_etl = etl_index_target is not None

        df_table_targets: List[Tuple[str, RouteTarget]] = []
        expr_targets: List[Tuple[str, RouteTarget]] = []
        if has_etl:
            df_set = set(df_tables)
            for t_name in sorted(df_tables):
                e_target = manifest.get_model_expression_target(model.name, t_name)
                if e_target is not None:
                    df_table_targets.append((t_name, e_target))
            for e_name in sorted(model.expressions):
                if e_name in df_set:
                    continue
                e_target = manifest.get_model_expression_target(model.name, e_name)
                if e_target is not None:
                    expr_targets.append((e_name, e_target))

        return {
            "model": model,
            "scoped_cfg": scoped_cfg,
            "model_target": model_target,
            "table_targets": table_targets,
            "is_model_pub": is_model_pub,
            "etl_index_target": etl_index_target,
            "df_table_targets": df_table_targets,
            "expr_targets": expr_targets,
            "has_etl": has_etl,
        }

    def _render_model_sidebar_items(
        self,
        m_data: Dict[str, Any],
        current_path: str,
        rel_root: str,
        ext_sfx: str,
    ) -> List[str]:
        """Renders ETL and Model Overview/Tables sidebar subgroups for a single model using RouteManifest."""
        lines: List[str] = []
        model: DiscoveredModel = m_data["model"]
        model_target: Optional[RouteTarget] = m_data["model_target"]
        table_targets: List[Tuple[str, RouteTarget]] = m_data["table_targets"]
        is_model_pub: bool = m_data["is_model_pub"]
        etl_index_target: Optional[RouteTarget] = m_data["etl_index_target"]
        df_table_targets: List[Tuple[str, RouteTarget]] = m_data["df_table_targets"]
        expr_targets: List[Tuple[str, RouteTarget]] = m_data["expr_targets"]
        has_etl: bool = m_data["has_etl"]

        norm_cur = (current_path or "").replace("\\", "/").lstrip("/")

        # 1. Model Expressions / ETL Sub-items (rendered first)
        if has_etl and etl_index_target is not None:
            etl_dir = etl_index_target.canonical_path.rsplit("/", 1)[0] if "/" in etl_index_target.canonical_path else ""
            is_current_expr_group = bool(etl_dir and norm_cur.startswith(f"{etl_dir}/"))
            open_expr_attr = " open" if is_current_expr_group else ""
            dataflow_icon = get_svg_dataflow(width=20, height=20, css_class="nav-subgroup-icon")
            lines.append(f"""            <li class="nav-subgroup">
                  <details class="nav-details"{open_expr_attr}>
                    <summary class="nav-subgroup-header" title="ETL &amp; Data Pipelines - {escape(model.name)}">
                      {dataflow_icon}
                      <span>{escape(model.name)}</span>
                    </summary>
                    <ul class="nav-list nav-subgroup-items">""")

            # 1a. ETL Overview
            df_overview_url = etl_index_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
            df_overview_active = " active" if self._is_target_active(etl_index_target, current_path, ext_sfx) else ""
            lines.append(f"""                <li class="nav-item">
                      <a href="{df_overview_url}" class="nav-link{df_overview_active}">
                        <span>ETL Overview</span>
                      </a>
                    </li>""")

            # 1b. Ingested Model Tables (ETL)
            for t_name, t_target in df_table_targets:
                t_url = t_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
                t_active = " active" if self._is_target_active(t_target, current_path, ext_sfx) else ""
                b_class, _, b_short = get_expression_badge_info("LOADED_TABLE")
                lines.append(f"""                <li class="nav-item">
                      <a href="{t_url}" class="nav-link{t_active}" title="{escape(t_name)}">
                        <span>{escape(t_name)}</span>
                        <span class="nav-badge-cell"><span class="nav-item-badge badge {b_class}">{b_short}</span></span>
                      </a>
                    </li>""")

            # 1c. Shared Expressions / Staging / Parameters / Functions
            expr_nodes = {}
            if model.model_obj and getattr(model.model_obj, "expressions", None):
                for en in model.model_obj.expressions:
                    en_name = getattr(en, "query_name", None) or getattr(en, "name", None)
                    if en_name:
                        expr_nodes[en_name] = en

            for e_name, e_target in expr_targets:
                e_url = e_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
                e_active = " active" if self._is_target_active(e_target, current_path, ext_sfx) else ""
                en = expr_nodes.get(e_name)
                b_class, _, b_short = get_expression_badge_info(en or e_name)
                badge = f'<span class="nav-badge-cell"><span class="nav-item-badge badge {b_class}">{b_short}</span></span>'

                lines.append(f"""                <li class="nav-item">
                      <a href="{e_url}" class="nav-link{e_active}" title="{escape(e_name)}">
                        <span>{escape(e_name)}</span>
                        {badge}
                      </a>
                    </li>""")
            lines.append("                </ul>\n              </details>\n            </li>")

        # 2. Model Overview & Tables Sub-items (rendered second)
        if is_model_pub:
            model_dir = ""
            if model_target is not None and "/" in model_target.canonical_path:
                model_dir = model_target.canonical_path.rsplit("/", 1)[0]
            elif table_targets:
                first_path = table_targets[0][1].canonical_path
                if "/tables/" in first_path:
                    model_dir = first_path.split("/tables/", 1)[0]
            if model_dir:
                is_current_model = bool(
                    norm_cur.startswith(f"{model_dir}/") and not norm_cur.startswith(f"{model_dir}/etl/")
                )
            else:
                etl_sub = self.config.clean_expressions_subdir
                vis_sub = self.config.clean_visuals_subdir
                in_etl = bool(etl_sub and norm_cur.startswith(f"{etl_sub}/"))
                in_vis = bool(vis_sub and norm_cur.startswith(f"{vis_sub}/"))
                is_current_model = not in_etl and not in_vis
            open_attr = " open" if is_current_model else ""

            model_icon = get_svg_datamodel(width=20, height=20, css_class="nav-subgroup-icon")
            lines.append(f"""            <li class="nav-subgroup">
                  <details class="nav-details"{open_attr}>
                    <summary class="nav-subgroup-header" title="{escape(model.name)}">
                      {model_icon}
                      <span>{escape(model.name)}</span>
                    </summary>
                    <ul class="nav-list nav-subgroup-items">""")

            if model_target is not None:
                overview_url = model_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
                overview_active = " active" if self._is_target_active(model_target, current_path, ext_sfx) else ""
                lines.append(f"""                      <li class="nav-item">
                        <a href="{overview_url}" class="nav-link{overview_active}">
                          <span>Model Overview</span>
                        </a>
                      </li>""")

            for t, t_target in table_targets:
                t_url = t_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
                t_active = " active" if self._is_target_active(t_target, current_path, ext_sfx) else ""
                role = getattr(model, "table_roles", {}).get(t, "DIM")
                role_class = get_table_role_badge_class(role)
                role_short = get_table_role_short(role)
                lines.append(f"""                <li class="nav-item">
                      <a href="{t_url}" class="nav-link{t_active}" title="{escape(t)}">
                        <span>{escape(t)}</span>
                        <span class="nav-badge-cell"><span class="nav-item-badge badge {role_class}">{role_short}</span></span>
                      </a>
                    </li>""")

            lines.append("                </ul>\n              </details>\n            </li>")

        return lines

    def _render_report_sidebar_item(
        self,
        report: DiscoveredReport,
        r_target: RouteTarget,
        current_path: str,
        ext_sfx: str,
    ) -> List[str]:
        """Renders a single Report subgroup and its published pages in the sidebar using RouteManifest."""
        norm_cur = (current_path or "").replace("\\", "/").lstrip("/")
        r_dir = r_target.canonical_path.rsplit("/", 1)[0] if "/" in r_target.canonical_path else ""
        is_current_report = bool(r_dir and norm_cur.startswith(f"{r_dir}/"))
        open_attr = " open" if is_current_report else ""
        overview_url = r_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
        overview_active = " active" if self._is_target_active(r_target, current_path, ext_sfx) else ""
        report_icon = get_svg_report(width=20, height=20, css_class="nav-subgroup-icon")

        lines = [f"""            <li class="nav-subgroup">
              <details class="nav-details"{open_attr}>
                <summary class="nav-subgroup-header" title="{escape(report.name)}">
                  {report_icon}
                  <span>{escape(report.name)}</span>
                </summary>
                <ul class="nav-list nav-subgroup-items">
                  <li class="nav-item">
                    <a href="{overview_url}" class="nav-link{overview_active}">
                      <span>Report Overview</span>
                    </a>
                  </li>"""]

        for p_idx, p in enumerate(report.page_names, start=1):
            p_target = self.route_manifest.resolve_report_page(report.name, p)
            if p_target is None or p_target.is_external:
                continue
            p_url = p_target.get_url(current_path, is_html=True, html_extension=ext_sfx)
            p_active = " active" if self._is_target_active(p_target, current_path, ext_sfx) else ""
            lines.append(f"""                <li class="nav-item">
                  <a href="{p_url}" class="nav-link{p_active}" title="{escape(p)}">
                    <span>{escape(p)}</span>
                    <span class="nav-badge-cell"><span class="badge badge-dim">#{p_idx}</span></span>
                  </a>
                </li>""")

        lines.append("                </ul>\n              </details>\n            </li>")
        return lines

    def _build_unified_sidebar(self, current_path: str, rel_root: str) -> str:
        lines = []
        ext_sfx = self.config.html_ext_suffix
        ws_target = self.route_manifest.resolve_workspace_index()
        if ws_target is not None or self.route_manifest.is_workspace_manifest():
            ws_url = ws_target.get_url(current_path, is_html=True, html_extension=ext_sfx) if ws_target else f"{rel_root}/index{ext_sfx}"
            index_active = " active" if self._is_target_active(ws_target, current_path, ext_sfx) else ""
            lines.append(f"""        <div class="nav-section">
          <ul class="nav-list">
            <li class="nav-item">
              <a href="{ws_url}" class="nav-link{index_active}">
                <span>Workspace Catalog</span>
              </a>
            </li>
          </ul>
        </div>""")

        grouping_mode = getattr(self.config, "workspace_grouping", "folder") or "folder"

        if grouping_mode == "folder":
            folder_depth = getattr(self.config, "workspace_folder_depth", 1) or 1
            folders = self.scan.get_artifacts_by_folder(folder_depth=folder_depth)
            for f_key, f_data in folders.items():
                visible_models = []
                for m in f_data["models"]:
                    m_data = self._get_model_sidebar_data(m)
                    if m_data["is_model_pub"] or m_data["has_etl"]:
                        visible_models.append(m_data)
                pub_reports: List[Tuple[DiscoveredReport, RouteTarget]] = []
                for r in f_data["reports"]:
                    r_target = self.route_manifest.resolve_report(r.name)
                    if r_target is not None and not r_target.is_external:
                        pub_reports.append((r, r_target))
                if not visible_models and not pub_reports:
                    continue
                visible_count = len(visible_models) + len(pub_reports)

                folder_display = f_data["folder_path"] if f_data["folder_path"] else f"{f_data['folder_name']} (Root)"
                folder_rel = f_data["folder_path"] or "(Root)"
                lines.append(f"""        <div class="nav-section">
          <div class="nav-section-title" title="{escape(folder_rel)}">
            <svg class="nav-folder-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right: 6px; opacity: 0.8; vertical-align: text-bottom;">
              <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path>
            </svg>
            <span>{escape(folder_display)}</span>
            <span class="sidebar-badge">{visible_count}</span>
          </div>
          <ul class="nav-list">""")

                # Models and ETL in this folder
                for m_data in visible_models:
                    lines.extend(self._render_model_sidebar_items(m_data, current_path, rel_root, ext_sfx))

                # Reports in this folder
                for report, r_target in pub_reports:
                    lines.extend(self._render_report_sidebar_item(report, r_target, current_path, ext_sfx))

                lines.append("          </ul>\n        </div>")

        else:
            # Legacy flat mode: Semantic Models, then Reports
            flat_models_data = []
            for _, model in sorted(self.scan.models.items(), key=lambda x: x[1].name):
                m_data = self._get_model_sidebar_data(model)
                if m_data["is_model_pub"] or m_data["has_etl"]:
                    flat_models_data.append(m_data)
            pub_models = [md for md in flat_models_data if md["is_model_pub"]]

            if flat_models_data:
                lines.append(f"""        <div class="nav-section">
          <div class="nav-section-title">
            <span>Semantic Models</span>
            <span class="sidebar-badge">{len(pub_models)}</span>
          </div>
          <ul class="nav-list">""")

                for m_data in flat_models_data:
                    lines.extend(self._render_model_sidebar_items(m_data, current_path, rel_root, ext_sfx))

                lines.append("          </ul>\n        </div>")

            pub_flat_reports: List[Tuple[str, DiscoveredReport, RouteTarget]] = []
            for r_id, r in sorted(self.scan.reports.items(), key=lambda x: x[1].name):
                r_target = self.route_manifest.resolve_report(r.name)
                if r_target is not None and not r_target.is_external:
                    pub_flat_reports.append((r_id, r, r_target))
            if pub_flat_reports:
                lines.append(f"""        <div class="nav-section">
          <div class="nav-section-title">
            <span>Reports & Dashboards</span>
            <span class="sidebar-badge">{len(pub_flat_reports)}</span>
          </div>
          <ul class="nav-list">""")

                for _, report, r_target in pub_flat_reports:
                    lines.extend(self._render_report_sidebar_item(report, r_target, current_path, ext_sfx))

                lines.append("          </ul>\n        </div>")

        return "\n".join(lines)
