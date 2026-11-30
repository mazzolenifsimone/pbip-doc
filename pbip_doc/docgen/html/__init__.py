"""
HTML Documentation Subpackage for PBIP Semantic Models and Reports.

Owns: Package boundary for modular Zero-JS HTML builders, layout helpers, assets, and engine.
Inputs: Canonical semantic model dicts, PBIPReportModel, DocGenConfig, RouteManifest.
Outputs: Self-contained offline HTML5/ASPX documentation pages and CSS assets.
Depends on: docgen.config, docgen.route_manifest, docgen.link_resolver, docgen.layout_engine.
"""

from .engine import HtmlDocGenerator

__all__ = ["HtmlDocGenerator"]
