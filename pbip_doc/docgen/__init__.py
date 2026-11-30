"""
Documentation Generator Package for PBIP Semantic Models.
Produces modular, AI-RAG-optimized and human-readable Markdown documents with YAML frontmatter.
"""

from .config import DocGenConfig
from .link_resolver import PublicationScope, LinkResolver
from .route_manifest import RouteTarget, RouteManifest
from .section_engine import DocSection, assemble_markdown_document, assemble_html_document, DEFAULT_PAGE_HTML_TEMPLATE
from .layout_engine import (
    BlockLayout,
    TabLayout,
    DocumentLayout,
    DEFAULT_LAYOUT_CONFIG,
    normalize_document_layout,
    get_effective_document_layout,
    render_document_tabs,
    render_document_html,
    get_default_layout_json,
)
from .markdown.table import TableDocBuilder
from .markdown.measure import MeasureDocBuilder
from .markdown.function import FunctionDocBuilder
from .markdown.expression import ExpressionDocBuilder
from .markdown.index import IndexDocBuilder
from .markdown.visual import PageVisualDocBuilder, VisualDocLabels
from .markdown.report import ReportDocBuilder, WorkspaceIndexDocBuilder
from .markdown.engine import MarkdownDocGenerator
from .html.layout import WorkspaceHtmlLayoutBuilder
from .html.report import HtmlReportBuilder, HtmlWorkspaceIndexBuilder
from .html.engine import HtmlDocGenerator
from .workspace_engine import WorkspaceDocGenerator

__all__ = [
    "DocGenConfig",
    "PublicationScope",
    "LinkResolver",
    "RouteTarget",
    "RouteManifest",
    "DocSection",
    "assemble_markdown_document",
    "assemble_html_document",
    "DEFAULT_PAGE_HTML_TEMPLATE",
    "TableDocBuilder",
    "MeasureDocBuilder",
    "FunctionDocBuilder",
    "ExpressionDocBuilder",
    "IndexDocBuilder",
    "PageVisualDocBuilder",
    "VisualDocLabels",
    "ReportDocBuilder",
    "WorkspaceIndexDocBuilder",
    "MarkdownDocGenerator",
    "HtmlDocGenerator",
    "HtmlReportBuilder",
    "HtmlWorkspaceIndexBuilder",
    "WorkspaceDocGenerator",
    "WorkspaceHtmlLayoutBuilder",
    "BlockLayout",
    "TabLayout",
    "DocumentLayout",
    "DEFAULT_LAYOUT_CONFIG",
    "normalize_document_layout",
    "get_effective_document_layout",
    "render_document_tabs",
    "render_document_html",
    "get_default_layout_json",
]

