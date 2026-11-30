"""
Markdown Documentation Subpackage for PBIP Semantic Models and Reports.

Owns: Package boundary for modular dual-purpose (Human Wiki + AI-RAG) Markdown builders and engine.
Inputs: Canonical semantic model dicts, PBIPReportModel, DocGenConfig, RouteManifest.
Outputs: Modular Markdown documents with YAML frontmatter and external SVG diagram references.
Depends on: docgen.config, docgen.route_manifest, docgen.link_resolver, docgen.layout_engine.
"""

from .engine import MarkdownDocGenerator

__all__ = ["MarkdownDocGenerator"]
