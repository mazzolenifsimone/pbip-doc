"""
Report Page & Visual Markdown Document Builder.

Owns: PageVisualDocBuilder, VisualDocLabels (per-page Markdown visual inventory, filter context, and SVG mini-maps).
Inputs: PageDefinition, PBIPReportModel, DocGenConfig, known model symbols, optional RouteManifest.
Outputs: Modular Markdown page document with YAML frontmatter and scaled SVG canvas mini-map assets.
Depends on: docgen.config, docgen.link_resolver, docgen.section_engine, docgen.layout_engine, docgen.utils, report_schema.
"""

from typing import Dict, Any, List, Optional, Tuple, Callable

from ..config import DocGenConfig
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_markdown
from ..utils import (
    format_yaml_frontmatter,
    sanitize_filename,
    clean_project_name,
    resolve_manifest_rel_doc_path,
    resolve_report_page_slug,
)
from ...report_schema import (
    EvaluatedMetric,
    PageDefinition,
    VisualDefinition,
    PBIPReportModel,
)


class VisualDocLabels:
    """
    Centralized technical documentation labels and terminology for report pages and visuals.
    Maintains rigorous consistency across Markdown catalogs, tables, and AI-RAG metadata.
    """
    # Table column headers
    COL_CANVAS_LOCATION = "Canvas Location"
    COL_SPECS_METRICS_PERIMETER = "Technical Specifications, Metrics & Filter Perimeter"
    COL_TARGET_TABLE = "Target Table"
    COL_TARGET_FIELD = "Target Field"
    COL_OPERATOR = "Operator"
    COL_APPLIED_VALUES = "Applied Value(s)"
    COL_APPLIED_VALUES_DEFAULT = "Applied Value(s) / Default Selection"
    COL_DEFAULT_SELECTION = "Default Selection / Value"
    COL_SLICER_CONTROL = "Slicer Control"
    COL_DEFAULT_STATE = "Default State"
    COL_SYNCED = "Synced Across Pages"
    COL_LOCK_STATUS = "Lock Status"
    COL_VISUAL_CONTAINER = "Visual Container"
    COL_FILTER_TYPE = "Filter Type"

    # Filter section titles & bullets (4-tier filter organization)
    LABEL_FILTER_PANE_REPORT = "Filter Pane (Report Level)"
    LABEL_FILTER_PANE_PAGE = "Filter Pane (Page Level)"
    LABEL_INTERACTIVE_FILTERS = "Interactive Filters"
    LABEL_VISUAL_LEVEL_FILTERS = "Visual-Level Filters"

    # Backward compatibility aliases
    LABEL_ALL_PAGES_FILTERS = "Filter Pane (Report Level)"
    LABEL_LOCKED_PAGE_FILTERS = "Filter Pane (Page Level - Locked)"
    LABEL_INTERACTIVE_PAGE_FILTERS = "Filter Pane (Page Level - Interactive)"
    LABEL_CANVAS_PAGE_SLICERS = "Interactive Filters"

    # Visual specification bullet labels
    LABEL_VISUAL_TYPE = "Visual Type"
    LABEL_VISUAL_ID = "Visual ID"
    LABEL_INDICATIVE_POSITION = "Indicative Position"
    LABEL_EVALUATED_METRICS = "Evaluated DAX Metric(s)"
    LABEL_SLICING_DIMENSIONS = "Slicing Dimension(s) (Axis / Row Context)"
    LABEL_FILTER_PERIMETER = "Applicable Filter Perimeter"

    # Status badges and modifiers
    BADGE_LOCKED = "*(Locked)*"
    BADGE_UNLOCKED = "*(Unlocked)*"
    BADGE_VISIBLE = "*(Visible - Solid Border)*"
    BADGE_HIDDEN = "*(Hidden - Dashed Border)*"
    BADGE_SLICER_CONTROL = "*(Slicer Control)*"
    BADGE_HARD_CONSTRAINT = "*(Hard constraint)*"
    ROLE_PREFIX = "Role"
    TYPE_PREFIX = "Type"
    DEFAULT_PREFIX = "Default"
    AGGREGATION_PREFIX = "Aggregation"
    STATUS_PREFIX = "Status"

    # Placeholders & fallbacks
    VALUE_NONE = "*None*"
    VALUE_NONE_STRUCTURAL = "*None (Structural/Slicer visual)*"
    VALUE_ALL_DEFAULT = "All (No filter applied)"

    # Section callouts & notes
    MSG_NO_REPORT_FILTERS = "> ℹ️ *No report-level filters configured in the filter pane.*"
    MSG_NO_PAGE_FILTERS = "> ℹ️ *No page-level filters configured in the filter pane.*"
    MSG_NO_INTERACTIVE_FILTERS = "> ℹ️ *No interactive on-canvas slicer filters present on this page.*"
    MSG_NO_VISUAL_FILTERS = "> ℹ️ *No active visual-level filters with explicit constraints detected on this page.*"
    MSG_NO_DYNAMIC_VISUALS = "> ℹ️ *No dynamic visuals with metric evaluation or slicing context were detected on this page.*"

    # Backward compatibility aliases
    MSG_NO_ALL_PAGES_FILTERS = MSG_NO_REPORT_FILTERS
    MSG_NO_LOCKED_FILTERS = MSG_NO_PAGE_FILTERS
    MSG_NO_UNLOCKED_FILTERS = MSG_NO_PAGE_FILTERS
    MSG_NO_SLICERS = MSG_NO_INTERACTIVE_FILTERS


class PageVisualDocBuilder:
    """
    Builds a standalone Markdown document for a single report page and all its dynamic visuals.
    """

    def __init__(
        self,
        page: PageDefinition,
        report_model: PBIPReportModel,
        config: Optional[DocGenConfig] = None,
        known_measure_keys: Optional[set] = None,
        known_table_names: Optional[set] = None,
        project_name: Optional[str] = None,
        model_tables: Optional[List[Dict[str, Any]]] = None,
        model_measures: Optional[List[Dict[str, Any]]] = None,
        table_url_resolver: Optional[Callable[[str], Optional[str]]] = None,
        measure_url_resolver: Optional[Callable[[str, str], Optional[str]]] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.page = page
        self.report = report_model
        self.config = config or DocGenConfig()
        self.route_manifest = route_manifest
        self.project_name = clean_project_name(
            project_name or self.config.project_name or (report_model.report_name if report_model else "PBIP")
        )
        page_display_name = getattr(page, "display_name", "Page")
        eff_rep_name = getattr(report_model, "report_name", None) or self.project_name
        self.page_slug = resolve_report_page_slug(
            route_manifest,
            page_display_name,
            project_name,
            getattr(report_model, "report_name", None),
            self.project_name,
        )
        if route_manifest is not None and (table_url_resolver is None or measure_url_resolver is None):
            rel_doc_path = (
                resolve_manifest_rel_doc_path(
                    route_manifest,
                    "report_page",
                    page_display_name,
                    report_name=eff_rep_name,
                    is_html=False,
                )
                or f"{self.config.clean_visuals_subdir}/{self.page_slug}.md"
            )
            lr = LinkResolver.for_builder(
                self.config,
                route_manifest,
                rel_doc_path=rel_doc_path,
                is_html=False,
                target_report_name=eff_rep_name,
            )
            if table_url_resolver is None:
                table_url_resolver = lr.resolve_table_url
            if measure_url_resolver is None:
                measure_url_resolver = lambda t, m: lr.resolve_measure_url(t, m)
        self.table_url_resolver = table_url_resolver
        self.measure_url_resolver = measure_url_resolver
        self.model_tables = model_tables or []
        self.model_measures = model_measures or []
        self.table_map: Dict[str, Dict[str, Any]] = {
            t.get("name"): t for t in self.model_tables if t.get("name")
        }
        self.measure_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for m in self.model_measures:
            m_name = m.get("name")
            m_tbl = m.get("table") or "Model"
            if m_name:
                self.measure_map[(m_tbl, m_name)] = m
                self.measure_map[("", m_name)] = m

        self.known_measure_keys = known_measure_keys or (
            {(m.get("table"), m.get("name")) for m in self.model_measures}
            | {m.get("name") for m in self.model_measures}
        )
        self.known_table_names = known_table_names or set(self.table_map.keys())

        rep_name = getattr(report_model, "report_name", None) if report_model else None
        self.project_name = clean_project_name(
            project_name or self.config.project_name or rep_name
        )

        # Target dataset name from parsed definition.pbir
        self.target_dataset_name = getattr(self.report, "target_dataset_name", None)

    def build_markdown(self) -> str:
        """Assembles the modular markdown document for this report page according to declarative layout."""
        dynamic_visuals = [v for v in self.page.visuals if v.is_dynamic]
        static_count = len(self.page.visuals) - len(dynamic_visuals)

        frontmatter_str = (
            self._build_frontmatter(dynamic_visuals, static_count)
            if self.config.include_yaml_frontmatter
            else None
        )
        header_block = self._build_header_block(dynamic_visuals, static_count)

        registry = {
            "description": lambda: self._section_description(dynamic_visuals),
            "filter_context": self._section_filter_context,
            "visuals": lambda: self._section_visuals_catalog(dynamic_visuals),
            "spatial_layout": lambda: self._section_static_summary(static_count),
            "details": lambda: self._section_static_summary(static_count),
        }

        return render_document_markdown(
            doc_type="visual_page",
            frontmatter_str=frontmatter_str,
            header_block=header_block,
            registry=registry,
            config=self.config,
        )

    def _build_frontmatter(self, dynamic_visuals: List[VisualDefinition], static_count: int) -> str:
        distinct_metrics = {
            m.model_key
            for v in dynamic_visuals
            for m in v.get_effective_evaluated_metrics()
        }

        data = {
            "title": f"Report Page: {self.page.display_name}",
            "pbip_project": self.project_name,
            "doc_type": "report_page_visuals",
            "page_id": self.page.page_id,
            "display_name": self.page.display_name,
            "page_number": self.page.page_number,
            "page_type": self.page.page_type,
            "is_hidden": self.page.is_hidden,
            "dimensions": f"{self.page.width}x{self.page.height}",
            "dynamic_visuals_count": len(dynamic_visuals),
            "omitted_static_elements_count": static_count,
            "evaluated_measures_count": len(distinct_metrics),
            "tags": [
                "report_page",
                "visuals",
                "filter_context",
                sanitize_filename(self.project_name),
                sanitize_filename(self.page.display_name),
                self.report.format,
            ],
        }
        return format_yaml_frontmatter(data)

    def _build_header_block(self, dynamic_visuals: List[VisualDefinition], static_count: int) -> str:
        vis_status = "Hidden in View Mode" if self.page.is_hidden else "Visible in View Mode"
        role_badge = f"`[{self.page.page_type}]`" if self.page.page_type != "NORMAL" else ""

        lines = [
            f"# Report Page: `{self.page.display_name}` {role_badge}".strip(),
            "",
            f"**Report**: `{self.report.report_name}` ({self.report.format}) | "
            f"**Page Number**: `#{self.page.page_number}` | "
            f"**Visibility**: `{vis_status}` | "
            f"**Dynamic Visuals**: `{len(dynamic_visuals)}` | "
            f"**Canvas Dimensions**: `{self.page.width}x{self.page.height}`",
        ]
        return "\n".join(lines)

    def _section_description(self, dynamic_visuals: List[VisualDefinition]) -> DocSection:
        lines = [
            "## Description",
            "",
            f"This technical document specifies the presentation and evaluation context for page **`{self.page.display_name}`**. "
            f"It details the exact filter perimeter (locked panel constraints, interactive defaults, and canvas slicers) "
            f"and provides spatial-to-metric mappings for **{len(dynamic_visuals)}** dynamic visual elements.",
        ]
        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            content="\n".join(lines),
        )

    def _section_filter_context(self) -> DocSection:
        return DocSection(
            section_id="tab-filters",
            title="Report Page Filter Context",
            nav_label="Report Page Filter Context",
            content=self._build_filter_context_section(),
        )

    def _build_filter_context_section(self) -> str:
        first_vis = self.page.visuals[0] if self.page.visuals else None
        calc = first_vis.calculation_context if first_vis else None

        all_pages_filters = (
            calc.all_pages_filters
            if calc and calc.all_pages_filters
            else getattr(self.report, "report_filters", [])
        )
        page_filters = (
            calc.page_filters
            if calc and calc.page_filters
            else ((calc.locked_active_filters if calc else []) + (calc.unlocked_available_filters if calc else []))
        )
        slicers = calc.page_slicers if calc else []

        lbl = VisualDocLabels
        lines = [
            "## Report Page Filter Context",
            "",
            "The filter context below defines the foundational calculation perimeter applied across visuals on this page, starting from global report constraints to page-specific defaults and interactive canvas controls.",
            "",
            f"### 1. {lbl.LABEL_FILTER_PANE_REPORT}",
        ]

        # 1. Filter Pane (report level)
        if all_pages_filters:
            lines.extend([
                "Filters configured in the filter pane applied globally across all report pages. These restrict every visual on this canvas:",
                "",
                f"| {lbl.COL_TARGET_TABLE} | {lbl.COL_TARGET_FIELD} | {lbl.COL_OPERATOR} | {lbl.COL_APPLIED_VALUES} | {lbl.COL_LOCK_STATUS} |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ])
            for f in all_pages_filters:
                t_link = self._format_table_link(f.table)
                vals_str = ", ".join(f.applied_values) if f.applied_values else (f.default_value or lbl.VALUE_ALL_DEFAULT)
                lock_status = "**Locked**" if f.is_locked else "Unlocked"
                lines.append(f"| {t_link} | `{f.field}` | `{f.operator or 'Custom'}` | `{vals_str}` | {lock_status} |")
        else:
            lines.append(lbl.MSG_NO_REPORT_FILTERS)

        # 2. Filter Pane (page level)
        lines.extend([
            "",
            f"### 2. {lbl.LABEL_FILTER_PANE_PAGE}",
        ])
        if page_filters:
            lines.extend([
                "Filters configured in the filter pane for this page. These govern the calculation perimeter across all visuals on this canvas:",
                "",
                f"| {lbl.COL_TARGET_TABLE} | {lbl.COL_TARGET_FIELD} | {lbl.COL_OPERATOR} | {lbl.COL_APPLIED_VALUES_DEFAULT} | {lbl.COL_LOCK_STATUS} |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ])
            for f in page_filters:
                t_link = self._format_table_link(f.table)
                vals_str = ", ".join(f.applied_values) if f.applied_values else (f.default_value or lbl.VALUE_ALL_DEFAULT)
                op_str = f.operator or ("In" if f.applied_values else "—")
                lock_status = "**Locked**" if f.is_locked else "Unlocked"
                lines.append(f"| {t_link} | `{f.field}` | `{op_str}` | `{vals_str}` | {lock_status} |")
        else:
            lines.append(lbl.MSG_NO_PAGE_FILTERS)

        # 3. Interactive Filters
        lines.extend([
            "",
            f"### 3. {lbl.LABEL_INTERACTIVE_FILTERS}",
        ])
        if slicers:
            lines.extend([
                "Interactive on-canvas slicers and synchronized controls available on this page:",
                "",
                f"| {lbl.COL_SLICER_CONTROL} | {lbl.COL_TARGET_FIELD} | {lbl.COL_DEFAULT_STATE} | {lbl.COL_SYNCED} |",
                "| :--- | :--- | :--- | :--- |",
            ])
            for s in slicers:
                t_link = self._format_table_link(s.table)
                synced = "Yes (Synchronized)" if s.is_synced_across_pages else "No"
                lines.append(f"| `{s.model_key}` | {t_link} ➔ `{s.field}` | `{s.default_selection}` | `{synced}` |")
        else:
            lines.append(lbl.MSG_NO_INTERACTIVE_FILTERS)

        return "\n".join(lines)

    def _section_visuals_catalog(self, dynamic_visuals: List[VisualDefinition]) -> DocSection:
        return DocSection(
            section_id="tab-visuals",
            title="In-Scope Dynamic Visuals",
            nav_label=f"Visuals ({len(dynamic_visuals)})",
            content=self._build_visuals_catalog(dynamic_visuals),
        )

    def _section_static_summary(self, static_count: int) -> Optional[DocSection]:
        if static_count <= 0:
            return None
        return DocSection(
            section_id="tab-static",
            title="Omitted Static Elements",
            nav_label="Omitted Static Elements",
            content=self._build_static_summary(static_count),
        )

    def _build_visuals_catalog(self, dynamic_visuals: List[VisualDefinition]) -> str:
        lbl = VisualDocLabels
        lines = [
            "## In-Scope Dynamic Visuals",
            "",
            f"A total of **{len(dynamic_visuals)}** dynamic visual elements were detected on this canvas. "
            "Each element evaluates data model metrics or controls interactive slicing dimensions.",
            "",
        ]

        if not dynamic_visuals:
            lines.append(lbl.MSG_NO_DYNAMIC_VISUALS)
            return "\n".join(lines)

        # Sort visuals in natural reading order: Top-to-Bottom, Left-to-Right
        sorted_visuals = sorted(
            dynamic_visuals,
            key=lambda v: (
                v.spatial_position.bounding_box.y if v.spatial_position else 0,
                v.spatial_position.bounding_box.x if v.spatial_position else 0,
            ),
        )

        for idx, v in enumerate(sorted_visuals, start=1):
            title = v.title or f"Visual {idx}"
            cond_badge = " *(Conditional Title)*" if v.is_conditional_title else ""
            s_pos = v.spatial_position
            zone = s_pos.zone if s_pos else "Canvas"
            indicative_pos = zone.replace("Middle-", "Center-")
            if indicative_pos in ("Center-Center", "Canvas"):
                indicative_pos = "Center"

            details_list = self._build_visual_details(v, indicative_pos)
            svg_url = self.config.resolve_visual_svg_url(self.page.display_name, v.visual_id, page_slug=self.page_slug)
            lines.extend([
                f"### {idx}. {title}{cond_badge}",
                "",
                f"![{title} - Canvas Location]({svg_url})",
                "",
                details_list,
                "",
            ])

        return "\n".join(lines).rstrip()

    def _build_visual_details(self, visual: VisualDefinition, indicative_pos: str) -> str:
        """
        Formats technical specifications, metrics, slicing dimensions, and filter perimeter
        using 100% pure standard Markdown bullet lists.
        """
        lbl = VisualDocLabels
        calc = visual.calculation_context
        status_str = lbl.BADGE_HIDDEN if visual.is_hidden else lbl.BADGE_VISIBLE
        slicer_badge = f" {lbl.BADGE_SLICER_CONTROL}" if visual.is_slicer else ""

        sub_bullet = "  -"
        prefix = "- "

        sections: List[str] = []

        # 1. Identity & Core Specs
        header_lines = [
            f"{prefix}**{lbl.LABEL_VISUAL_TYPE}**: `{visual.visual_type}`{slicer_badge} {status_str}",
            f"{prefix}**{lbl.LABEL_VISUAL_ID}**: `{visual.visual_id}`",
            f"{prefix}**{lbl.LABEL_INDICATIVE_POSITION}**: `{indicative_pos}`",
        ]
        sections.append("\n".join(header_lines))

        # 2. Evaluated DAX Metrics
        metrics_to_render = visual.get_effective_evaluated_metrics()

        if metrics_to_render:
            m_lines = [f"{prefix}**{lbl.LABEL_EVALUATED_METRICS}**:"]
            for m in metrics_to_render:
                is_implicit = bool(m.aggregation) or m.field_type in ("IMPLICIT_MEASURE", "COLUMN")
                m_link = self._format_metric_link(m)
                agg_badge = f" ({lbl.AGGREGATION_PREFIX}: `{m.aggregation}`)" if m.aggregation else ""
                implicit_badge = " *(Implicit Measure)*" if is_implicit else ""
                role_badge = f" *({lbl.ROLE_PREFIX}: {m.role})*" if m.role else ""
                display_badge = f' | Screen Name: "{m.display_name}"' if m.display_name else ""
                m_lines.append(f"{sub_bullet} {m_link}{agg_badge}{implicit_badge}{role_badge}{display_badge}")
            sections.append("\n".join(m_lines))
        elif not visual.is_slicer:
            sections.append(f"{prefix}**{lbl.LABEL_EVALUATED_METRICS}**: {lbl.VALUE_NONE_STRUCTURAL}")

        # 3. Slicing Dimensions
        if calc.slicing_coordinates:
            s_lines = [f"{prefix}**{lbl.LABEL_SLICING_DIMENSIONS}**:"]
            for c in calc.slicing_coordinates:
                t_link = self._format_table_link(c.table)
                display_badge = f' | Screen Name: "{c.display_name}"' if c.display_name else ""
                s_lines.append(f"{sub_bullet} {t_link}[`{c.field}`] *({lbl.ROLE_PREFIX}: {c.role})*{display_badge}")
            sections.append("\n".join(s_lines))

        # 4. Visual-Level Filters (at the individual visual detail level)
        if calc.visual_active_filters:
            vf_lines = [f"{prefix}**{lbl.LABEL_VISUAL_LEVEL_FILTERS}**:"]
            for vf in calc.visual_active_filters:
                t_link = self._format_table_link(vf.table)
                lock_badge = lbl.BADGE_LOCKED if vf.is_locked else lbl.BADGE_UNLOCKED
                vf_lines.append(f"{sub_bullet} {t_link}[`{vf.field}`]: `{vf.condition}` {lock_badge}")
            sections.append("\n".join(vf_lines))
        else:
            sections.append(f"{prefix}**{lbl.LABEL_VISUAL_LEVEL_FILTERS}**: {lbl.VALUE_NONE}")

        return "\n".join(sections)

    def generate_visual_svg(self, visual: VisualDefinition) -> str:
        """
        Generates scaled, semi-transparent SVG mini-map of the page canvas highlighting the visual.
        - Compact default width (360px) preventing Markdown full-page blowout.
        - Semi-transparent canvas background and grid adapting gracefully to both light and dark themes.
        - Highlighted visual rectangle with translucent accent fill.
        """
        page_w = float(self.page.width) if self.page.width and self.page.width > 0 else 1920.0
        page_h = float(self.page.height) if self.page.height and self.page.height > 0 else 1080.0
        calc_height = (360.0 * page_h / page_w) if page_w > 0 else 202.5

        s_pos = visual.spatial_position
        if s_pos:
            bbox = s_pos.bounding_box
            x = bbox.x
            y = bbox.y
            w = bbox.width
            h = bbox.height
            cx = s_pos.center_x
            cy = s_pos.center_y
        else:
            x, y, w, h = 0.0, 0.0, page_w, page_h
            cx, cy = page_w / 2.0, page_h / 2.0

        stroke_style = 'stroke-dasharray="16,10"' if visual.is_hidden else ""

        x1 = page_w / 3.0
        x2 = (page_w * 2.0) / 3.0
        y1 = page_h / 3.0
        y2 = (page_h * 2.0) / 3.0

        d = 16  # Size of the X arms

        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {page_w} {page_h}" width="360" height="{calc_height:.1f}" style="max-width: 100%; height: auto; display: block; border-radius: 6px;">
  <!-- Canvas Background & Page Border (Semi-Transparent Neutral) -->
  <rect x="2" y="2" width="{page_w - 4}" height="{page_h - 4}" fill="rgba(128, 128, 128, 0.05)" stroke="rgba(128, 128, 128, 0.35)" stroke-width="3" rx="4"/>
  
  <!-- Zone Guidelines (3x3 grid - Dashed Semi-Transparent) -->
  <line x1="{x1:.1f}" y1="0" x2="{x1:.1f}" y2="{page_h}" stroke="rgba(128, 128, 128, 0.22)" stroke-width="2" stroke-dasharray="8,8"/>
  <line x1="{x2:.1f}" y1="0" x2="{x2:.1f}" y2="{page_h}" stroke="rgba(128, 128, 128, 0.22)" stroke-width="2" stroke-dasharray="8,8"/>
  <line x1="0" y1="{y1:.1f}" x2="{page_w}" y2="{y1:.1f}" stroke="rgba(128, 128, 128, 0.22)" stroke-width="2" stroke-dasharray="8,8"/>
  <line x1="0" y1="{y2:.1f}" x2="{page_w}" y2="{y2:.1f}" stroke="rgba(128, 128, 128, 0.22)" stroke-width="2" stroke-dasharray="8,8"/>
  
  <!-- Visual Bounding Box (Translucent Blue Highlight) -->
  <rect x="{x}" y="{y}" width="{w}" height="{h}" fill="rgba(59, 130, 246, 0.22)" stroke="rgba(59, 130, 246, 0.85)" stroke-width="5" rx="3" {stroke_style}/>
  
  <!-- Visual Center Marker: Crisp Accent X -->
  <line x1="{cx - d:.1f}" y1="{cy - d:.1f}" x2="{cx + d:.1f}" y2="{cy + d:.1f}" stroke="rgba(59, 130, 246, 0.95)" stroke-width="4" stroke-linecap="square"/>
  <line x1="{cx - d:.1f}" y1="{cy + d:.1f}" x2="{cx + d:.1f}" y2="{cy - d:.1f}" stroke="rgba(59, 130, 246, 0.95)" stroke-width="4" stroke-linecap="square"/>
</svg>"""
        return svg

    def build_svg_assets(self) -> Dict[str, str]:
        """
        Generates all SVG mini-map assets for dynamic visuals on this page.
        Returns a dictionary mapping relative asset path (e.g. 'assets/<Page>/<Visual_Id>.svg')
        to the SVG XML string.
        """
        assets: Dict[str, str] = {}
        clean_page = self.page_slug or sanitize_filename(self.page.display_name)
        assets_sub = self.config.clean_assets_subdir

        dynamic_visuals = [v for v in self.page.visuals if v.is_dynamic]
        for v in dynamic_visuals:
            clean_vid = sanitize_filename(v.visual_id)
            rel_path = f"{assets_sub}/{clean_page}/{clean_vid}.svg" if assets_sub else f"{clean_page}/{clean_vid}.svg"
            assets[rel_path] = self.generate_visual_svg(v)

        return assets

    def _build_static_summary(self, static_count: int) -> str:
        lines = [
            "## Omitted Static Elements",
            "",
            f"This canvas contains **{static_count}** purely static or decorative elements "
            "(such as background shapes, separating lines, static textboxes, and fixed images) "
            "that do not evaluate dynamic model metrics or alter the filter context. "
            "They have been excluded from this technical catalog to preserve document clarity and AI search relevance.",
        ]
        return "\n".join(lines)

    def _format_metric_link(self, metric: EvaluatedMetric) -> str:
        """Formats evaluated metric as clickable link to measure document or external model."""
        clean_m_name = f"[{metric.field}]" if not metric.field.startswith("[") else metric.field

        measure_data = self.measure_map.get((metric.table, metric.field)) or self.measure_map.get(("", metric.field))

        is_implicit = bool(metric.aggregation) or metric.field_type in ("IMPLICIT_MEASURE", "COLUMN")

        is_measure = (
            not is_implicit
            and (
                metric.field_type == "MEASURE"
                or (metric.table, metric.field) in self.known_measure_keys
                or metric.model_key in self.known_measure_keys
                or metric.field in self.known_measure_keys
                or bool(measure_data)
            )
        )

        if is_measure:
            if self.measure_url_resolver:
                url = self.measure_url_resolver(metric.table, metric.field)
                if url:
                    return f"[{clean_m_name}]({url})"
                ext_url = self.config.resolve_external_measure_url_by_name(metric.field, metric.table, self.target_dataset_name)
                if ext_url:
                    return f"[{clean_m_name}]({ext_url}) *(External)*"
                return f"`{clean_m_name}`"

            # 1. Local published measure
            if measure_data and self.config.is_measure_published(measure_data):
                url = self.config.resolve_measure_url_from_visual(metric.table, metric.field)
                return f"[{clean_m_name}]({url})"

            # 2. Local measure dictionary marked as external/inherited
            if measure_data:
                ext_url = self.config.resolve_external_measure_url(measure_data, self.model_tables)
                if ext_url:
                    return f"[{clean_m_name}]({ext_url}) *(External)*"
                return f"`{clean_m_name}` *(External)*"

            # 3. External resolution by name (via external_doc_paths or external_docs_base_url)
            ext_url = self.config.resolve_external_measure_url_by_name(metric.field, metric.table, self.target_dataset_name)
            if ext_url:
                return f"[{clean_m_name}]({ext_url}) *(External)*"

            # 4. Fallback:
            if self.measure_map:
                return f"`{clean_m_name}`"
            url = self.config.resolve_measure_url_from_visual(metric.table, metric.field)
            return f"[{clean_m_name}]({url})"

        # If it's an implicit aggregation over a column
        if metric.table and metric.table != "Unknown":
            if self.table_url_resolver:
                t_url = self.table_url_resolver(metric.table)
                if t_url:
                    return f"[{metric.model_key}]({t_url})"
                ext_url = self.config.resolve_external_table_url_by_name(metric.table, self.target_dataset_name)
                if ext_url:
                    return f"[{metric.model_key}]({ext_url})"
                return f"`{metric.model_key}`"

            table_data = self.table_map.get(metric.table)
            if table_data and self.config.is_table_published(table_data):
                t_url = self.config.resolve_table_url_from_visual(metric.table)
                return f"[{metric.model_key}]({t_url})"

            ext_url = (self.config.resolve_external_table_url(table_data) if table_data else None) or self.config.resolve_external_table_url_by_name(metric.table, self.target_dataset_name)
            if ext_url:
                return f"[{metric.model_key}]({ext_url})"

            if self.table_map:
                return f"`{metric.model_key}`"

            t_url = self.config.resolve_table_url_from_visual(metric.table)
            return f"[{metric.model_key}]({t_url})"

        return f"`{metric.model_key}`"

    def _format_table_link(self, table_name: str) -> str:
        """Formats table reference as clickable link to table document or external model."""
        if not table_name or table_name == "Unknown":
            return "`Unknown`"

        if self.table_url_resolver:
            t_url = self.table_url_resolver(table_name)
            if t_url:
                return f"[{table_name}]({t_url})"
            ext_url = self.config.resolve_external_table_url_by_name(table_name, self.target_dataset_name)
            if ext_url:
                return f"[{table_name}]({ext_url}) *(External)*"
            return f"`{table_name}`"

        table_data = self.table_map.get(table_name)
        if table_data and self.config.is_table_published(table_data):
            t_url = self.config.resolve_table_url_from_visual(table_name)
            return f"[{table_name}]({t_url})"

        if table_data:
            ext_url = self.config.resolve_external_table_url(table_data)
            if ext_url:
                badge = " *(Inherited Entity)*" if table_data.get("is_inherited") else " *(External)*"
                return f"[{table_name}]({ext_url}){badge}"
            elif table_data.get("is_inherited"):
                return f"`{table_name}` *(Inherited Entity)*"
            elif not self.config.is_table_published(table_data):
                return f"`{table_name}`"

        ext_url = self.config.resolve_external_table_url_by_name(table_name, self.target_dataset_name)
        if ext_url:
            return f"[{table_name}]({ext_url}) *(External)*"

        if self.table_map:
            return f"`{table_name}`"

        t_url = self.config.resolve_table_url_from_visual(table_name)
        return f"[{table_name}]({t_url})"
