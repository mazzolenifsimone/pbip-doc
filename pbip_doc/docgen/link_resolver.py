"""
Publication Scope and Link Resolver Engine.
Enforces the Zero Broken Links (Zero 404) guarantee across HTML and Markdown documentation.
When an entity or macro-documentation family (Model, Report, ETL) is not published,
links degrade gracefully to plain text or styled non-anchor elements.
100% Python Standard Library. Zero external dependencies.
"""

from dataclasses import dataclass, field
import html
import os
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Set, Tuple

if TYPE_CHECKING:
    from .route_manifest import RouteManifest

from .config import (
    CANONICAL_TABLES_SUBDIR,
    CANONICAL_MEASURES_SUBDIR,
    CANONICAL_FUNCTIONS_SUBDIR,
    CANONICAL_EXPRESSIONS_SUBDIR,
    CANONICAL_VISUALS_SUBDIR,
)
from .utils import sanitize_filename, join_doc_path, resolve_manifest_rel_doc_path


@dataclass
class PublicationScope:
    """
    Defines the publication perimeter for documentation generation.
    Tracks both macro-family publication status and granular entity whitelists.
    """
    include_models: bool = True
    include_reports: bool = True
    include_etl: bool = True

    # Granular published entity identifiers (case-sensitive or normalized)
    published_models: Set[str] = field(default_factory=set)
    published_reports: Set[str] = field(default_factory=set)
    published_tables: Set[str] = field(default_factory=set)
    published_measures: Set[Tuple[str, str]] = field(default_factory=set)  # (table, measure)
    published_functions: Set[str] = field(default_factory=set)
    published_expressions: Set[str] = field(default_factory=set)
    published_report_pages: Set[Tuple[str, str]] = field(default_factory=set)  # (report, page)

    @property
    def model_catalog(self) -> bool:
        return bool(self.include_models)

    @property
    def report_catalog(self) -> bool:
        return bool(self.include_reports)

    @property
    def etl_catalog(self) -> bool:
        return bool(self.include_etl)

    @classmethod
    def from_config(cls, config: Optional[Any] = None) -> "PublicationScope":
        """Constructs a PublicationScope faithfully aligned with the given DocGenConfig."""
        if config is None:
            return cls()
        return cls(
            include_models=bool(getattr(config, "include_models", True)),
            include_reports=bool(getattr(config, "include_reports", True)),
            include_etl=bool(getattr(config, "include_etl", True)),
        )

    def is_model_published(self, model_name: Optional[str] = None) -> bool:
        if not self.include_models:
            return False
        if not model_name or not self.published_models:
            return True
        return model_name in self.published_models

    def is_report_published(self, report_name: Optional[str] = None) -> bool:
        if not self.include_reports:
            return False
        if not report_name or not self.published_reports:
            return True
        return report_name in self.published_reports

    def is_etl_published(self) -> bool:
        return bool(self.include_etl)

    def is_table_published(self, table_name: str, model_name: Optional[str] = None) -> bool:
        if not self.include_models:
            return False
        if model_name and self.published_models and model_name not in self.published_models:
            return False
        if self.published_tables:
            return table_name in self.published_tables
        return True

    def is_measure_published(self, table_name: str, measure_name: str, model_name: Optional[str] = None) -> bool:
        if not self.include_models:
            return False
        if model_name and self.published_models and model_name not in self.published_models:
            return False
        if self.published_measures:
            return (table_name, measure_name) in self.published_measures
        if self.published_tables:
            return table_name in self.published_tables
        return True

    def is_function_published(self, func_name: str, model_name: Optional[str] = None) -> bool:
        if not self.include_models:
            return False
        if model_name and self.published_models and model_name not in self.published_models:
            return False
        if self.published_functions:
            return func_name in self.published_functions
        return True

    def is_expression_published(self, expression_name: str, model_name: Optional[str] = None) -> bool:
        if not self.include_etl:
            return False
        if model_name and self.published_models and model_name not in self.published_models:
            return False
        if self.published_expressions:
            return expression_name in self.published_expressions
        return True

    def is_report_page_published(self, report_name: str, page_name: str) -> bool:
        if not self.include_reports:
            return False
        if self.published_reports and report_name not in self.published_reports:
            return False
        if self.published_report_pages:
            return (report_name, page_name) in self.published_report_pages
        return True


class LinkResolver:
    """
    Central link resolution authority.
    Guarantees that an anchor <a> (HTML) or [label](url) (Markdown) is emitted
    ONLY if the target is genuinely published in the active scope.
    Otherwise, returns formatted plain text or non-link span.
    """

    def __init__(
        self,
        scope: Optional[PublicationScope] = None,
        rel_root: str = ".",
        is_html: bool = True,
        tables_subdir: str = CANONICAL_TABLES_SUBDIR,
        measures_subdir: str = CANONICAL_MEASURES_SUBDIR,
        functions_subdir: str = CANONICAL_FUNCTIONS_SUBDIR,
        expressions_subdir: str = CANONICAL_EXPRESSIONS_SUBDIR,
        visuals_subdir: str = CANONICAL_VISUALS_SUBDIR,
        target_model_name: Optional[str] = None,
        target_report_name: Optional[str] = None,
        custom_table_url_resolver: Optional[Callable[[str], Optional[str]]] = None,
        custom_measure_url_resolver: Optional[Callable[[str, str], Optional[str]]] = None,
        manifest: Optional["RouteManifest"] = None,
        current_doc_path: Optional[str] = None,
        html_extension: Optional[str] = None,
        base_doc_url: Optional[str] = None,
    ):
        self.scope = scope or PublicationScope()
        self.rel_root = rel_root.rstrip("/\\") if rel_root != "." else "."
        self.is_html = is_html
        self.tables_subdir = CANONICAL_TABLES_SUBDIR
        self.measures_subdir = CANONICAL_MEASURES_SUBDIR
        self.functions_subdir = CANONICAL_FUNCTIONS_SUBDIR
        self.expressions_subdir = CANONICAL_EXPRESSIONS_SUBDIR
        self.visuals_subdir = CANONICAL_VISUALS_SUBDIR
        self.target_model_name = target_model_name
        self.target_report_name = target_report_name
        self.custom_table_url_resolver = custom_table_url_resolver
        self.custom_measure_url_resolver = custom_measure_url_resolver
        self.manifest = manifest
        if html_extension is not None:
            clean_ext = str(html_extension).strip()
            if clean_ext in ("", "."):
                self.html_extension = ".html"
            else:
                self.html_extension = clean_ext if clean_ext.startswith(".") else f".{clean_ext}"
        elif manifest is not None and getattr(manifest, "html_extension", None):
            self.html_extension = manifest.html_extension
        else:
            self.html_extension = ".html"
        default_doc_file = f"index{self.html_extension}" if self.is_html else "README.md"
        has_explicit_doc_path = bool(current_doc_path is not None and str(current_doc_path).strip())
        raw_doc = str(current_doc_path).replace("\\", "/").lstrip("/") if has_explicit_doc_path else default_doc_file
        prefixed_doc, was_prefixed = self._prefix_workspace_doc_path(
            raw_doc, manifest, target_model_name, target_report_name
        )
        self.current_doc_path = prefixed_doc
        self._doc_path_resolved = has_explicit_doc_path or was_prefixed
        if base_doc_url is not None:
            self.base_doc_url = base_doc_url
        elif manifest is not None:
            self.base_doc_url = getattr(manifest, "base_doc_url", None)
        else:
            self.base_doc_url = None

    @staticmethod
    def _prefix_workspace_doc_path(
        doc_path: str,
        manifest: Optional["RouteManifest"],
        model_name: Optional[str],
        report_name: Optional[str],
    ) -> Tuple[str, bool]:
        if manifest is None or not (hasattr(manifest, "is_workspace_manifest") and manifest.is_workspace_manifest()):
            return doc_path, False
        if doc_path.startswith(("models/", "reports/")):
            return doc_path, True
        if model_name and hasattr(manifest, "get_model_base_prefix"):
            prefix = manifest.get_model_base_prefix(model_name)
            if prefix:
                return f"{prefix}/{doc_path}", True
        if report_name and hasattr(manifest, "get_report_base_prefix"):
            prefix = manifest.get_report_base_prefix(report_name)
            if prefix:
                return f"{prefix}/{doc_path}", True
        return doc_path, False

    def _apply_rel_root_if_unresolved(self, url: Optional[str], is_external: bool = False) -> Optional[str]:
        if url is None or self._doc_path_resolved or self.rel_root == "." or is_external or self.base_doc_url:
            return url
        if "://" in url:
            return url
        return f"{self.rel_root}/{url}" if url else self.rel_root

    @classmethod
    def for_builder(
        cls,
        config: Optional[Any],
        route_manifest: Optional[Any],
        rel_doc_path: str,
        is_html: bool,
        model_data: Optional[Dict[str, Any]] = None,
        target_model_name: Optional[str] = None,
        target_report_name: Optional[str] = None,
    ) -> "LinkResolver":
        """
        Builds a LinkResolver tailored for a documentation builder page, automatically
        aligning current_doc_path with Workspace prefixes when backed by a Workspace RouteManifest.
        """
        manifest = route_manifest

        eff_model = target_model_name
        if not eff_model and isinstance(model_data, dict):
            eff_model = model_data.get("model_name") or model_data.get("project_name")

        clean_rel = (rel_doc_path or "").replace("\\", "/").lstrip("/")
        norm_dir = os.path.dirname(clean_rel)
        depth = len([seg for seg in norm_dir.split("/") if seg]) if norm_dir and norm_dir != "." else 0
        rel_root = "." if depth == 0 else "/".join([".."] * depth)

        current_doc_path = clean_rel or ("index.html" if is_html else "README.md")
        is_ws = bool(manifest is not None and hasattr(manifest, "is_workspace_manifest") and manifest.is_workspace_manifest())

        scope = PublicationScope.from_config(config)
        html_ext = getattr(config, "html_ext_suffix", ".html") if config is not None else ".html"
        base_doc_url = None if is_ws else (getattr(config, "base_doc_url", None) if config is not None else None)
        return cls(
            scope=scope,
            rel_root=rel_root,
            is_html=is_html,
            target_model_name=eff_model,
            target_report_name=target_report_name,
            manifest=manifest,
            current_doc_path=current_doc_path,
            html_extension=html_ext,
            base_doc_url=base_doc_url,
        )

    @classmethod
    def for_entity_builder(
        cls,
        config: Optional[Any],
        route_manifest: Optional[Any],
        entity_type: str,
        entity_name: str,
        fallback_rel_path: str,
        *,
        is_html: bool,
        model_data: Optional[Dict[str, Any]] = None,
        project_name: Optional[str] = None,
        table_name: Optional[str] = None,
        target_model_name: Optional[str] = None,
    ) -> "LinkResolver":
        """
        Resolves `target_model_name` and `rel_doc_path` via `route_manifest` (with
        `fallback_rel_path`) and returns a `LinkResolver` configured for an entity builder.
        """
        eff_model = (
            target_model_name
            or (model_data.get("model_name") if isinstance(model_data, dict) else None)
            or project_name
        )
        html_ext = getattr(config, "html_ext_suffix", ".html") if config is not None else ".html"
        rel_doc_path = (
            resolve_manifest_rel_doc_path(
                route_manifest,
                entity_type,
                entity_name,
                table_name=table_name,
                preferred_model=eff_model,
                is_html=is_html,
                html_extension=html_ext,
            )
            or fallback_rel_path
        )
        return cls.for_builder(
            config,
            route_manifest,
            rel_doc_path=rel_doc_path,
            is_html=is_html,
            model_data=model_data,
            target_model_name=eff_model,
        )

    def _use_manifest_for_model(self, effective_model: Optional[str]) -> bool:
        if self.manifest is None:
            return False
        if hasattr(self.manifest, "is_built") and self.manifest.is_built():
            return True
        if effective_model and hasattr(self.manifest, "has_model_inventory"):
            return bool(self.manifest.has_model_inventory(effective_model))
        return True

    def _build_fallback_url(self, *rel_parts: str) -> str:
        clean_parts = [str(p).strip("/\\").replace("\\", "/") for p in rel_parts if p and str(p).strip("/\\")]
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, *clean_parts)
        rel_path = "/".join(clean_parts)
        if not self._doc_path_resolved and self.rel_root != ".":
            return f"{self.rel_root}/{rel_path}" if rel_path else self.rel_root
        norm_from = (self.current_doc_path or "").replace("\\", "/").lstrip("/")
        if not norm_from or norm_from == ".":
            start_dir = "."
        elif norm_from.endswith("/"):
            start_dir = norm_from.rstrip("/") or "."
        else:
            start_dir = os.path.dirname(norm_from) or "."
        from_segs = [seg for seg in start_dir.split("/") if seg and seg != "."]
        if (
            len(from_segs) >= 2
            and from_segs[0] in ("models", "reports")
            and not rel_path.startswith(("models/", "reports/"))
        ):
            rel_path = f"{from_segs[0]}/{from_segs[1]}/{rel_path}" if rel_path else f"{from_segs[0]}/{from_segs[1]}"
        return os.path.relpath(rel_path, start_dir).replace("\\", "/")

    def _resolve_manifest_url(self, target: Optional[Any]) -> Optional[str]:
        if target is None:
            return None
        url = target.get_url(
            self.current_doc_path,
            is_html=self.is_html,
            html_extension=self.html_extension,
            base_doc_url=self.base_doc_url,
        )
        return self._apply_rel_root_if_unresolved(url, is_external=getattr(target, "is_external", False))

    def _format_node(
        self,
        url: Optional[str],
        label: str,
        css_class: str = "doc-link",
        tag: str = "strong",
        is_code: bool = False,
    ) -> str:
        """Formats an entity reference as either an active link or graceful plain text."""
        escaped_label = html.escape(label) if self.is_html else label

        if self.is_html:
            inner = f"<code>{escaped_label}</code>" if is_code else (f"<{tag}>{escaped_label}</{tag}>" if tag else escaped_label)
            if url:
                cls_attr = f' class="{css_class}"' if css_class else ""
                return f'<a href="{url}"{cls_attr}>{inner}</a>'
            return inner
        else:
            inner = f"`{label}`" if is_code else (f"**{label}**" if tag == "strong" else label)
            if url:
                return f"[{inner}]({url})"
            return inner

    def resolve_table_url(
        self,
        table_name: str,
        model_name: Optional[str] = None,
        model_scoped: bool = False,
    ) -> Optional[str]:
        """Resolves URL to a semantic model table document, or None if unpublished."""
        effective_model = model_name or self.target_model_name
        if self._use_manifest_for_model(effective_model):
            if (
                model_scoped
                and effective_model
                and hasattr(self.manifest, "is_workspace_manifest")
                and self.manifest.is_workspace_manifest()
                and hasattr(self.manifest, "resolve_model_table")
            ):
                target = self.manifest.resolve_model_table(effective_model, table_name)
                return self._resolve_manifest_url(target)
            url = self.manifest.resolve_table_url(
                table_name,
                from_doc_path=self.current_doc_path,
                is_html=self.is_html,
                html_extension=self.html_extension,
                preferred_model=effective_model,
                base_doc_url=self.base_doc_url,
            )
            return self._apply_rel_root_if_unresolved(url)

        if not self.scope.is_table_published(table_name, effective_model):
            return None

        if self.custom_table_url_resolver:
            url = self.custom_table_url_resolver(table_name)
            if url:
                return url

        clean_tbl = sanitize_filename(table_name)
        ext = self.html_extension.lstrip(".") if self.is_html else "md"
        return self._build_fallback_url(self.tables_subdir, f"{clean_tbl}.{ext}")

    def link_to_table(
        self,
        table_name: str,
        label: Optional[str] = None,
        model_name: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
        is_code: bool = False,
    ) -> str:
        """Resolves link to a semantic model table document."""
        lbl = label or table_name
        url = self.resolve_table_url(table_name, model_name=model_name)
        return self._format_node(url, lbl, css_class, tag, is_code)

    def resolve_measure_url(
        self,
        table_name: str,
        measure_name: str,
        model_name: Optional[str] = None,
        model_scoped: bool = False,
    ) -> Optional[str]:
        """Resolves URL to a semantic model measure document, or None if unpublished."""
        effective_model = model_name or self.target_model_name
        if self._use_manifest_for_model(effective_model):
            if (
                model_scoped
                and effective_model
                and hasattr(self.manifest, "is_workspace_manifest")
                and self.manifest.is_workspace_manifest()
                and hasattr(self.manifest, "resolve_model_measure")
            ):
                target = self.manifest.resolve_model_measure(effective_model, measure_name, table_name=table_name)
                return self._resolve_manifest_url(target)
            url = self.manifest.resolve_measure_url(
                measure_name,
                from_doc_path=self.current_doc_path,
                is_html=self.is_html,
                html_extension=self.html_extension,
                table_name=table_name,
                preferred_model=effective_model,
                base_doc_url=self.base_doc_url,
            )
            return self._apply_rel_root_if_unresolved(url)

        if not self.scope.is_measure_published(table_name, measure_name, effective_model):
            return None

        if self.custom_measure_url_resolver:
            url = self.custom_measure_url_resolver(table_name, measure_name)
            if url:
                return url

        clean_tbl = sanitize_filename(table_name or "Model")
        clean_m = sanitize_filename(measure_name)
        ext = self.html_extension.lstrip(".") if self.is_html else "md"
        return self._build_fallback_url(self.measures_subdir, clean_tbl, f"{clean_m}.{ext}")

    def link_to_measure(
        self,
        table_name: str,
        measure_name: str,
        label: Optional[str] = None,
        model_name: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
        is_code: bool = False,
    ) -> str:
        """Resolves link to a semantic model measure document."""
        lbl = label or measure_name
        url = self.resolve_measure_url(table_name, measure_name, model_name=model_name)
        return self._format_node(url, lbl, css_class, tag, is_code)

    def resolve_function_url(
        self,
        func_name: str,
        model_name: Optional[str] = None,
        model_scoped: bool = False,
    ) -> Optional[str]:
        """Resolves URL to a DAX UDF document, or None if unpublished."""
        effective_model = model_name or self.target_model_name
        if self._use_manifest_for_model(effective_model):
            if (
                model_scoped
                and effective_model
                and hasattr(self.manifest, "get_model_function_target")
            ):
                target = self.manifest.get_model_function_target(effective_model, func_name)
            else:
                target = self.manifest.resolve_function(func_name, preferred_model=effective_model)
            return self._resolve_manifest_url(target)

        if not self.scope.is_function_published(func_name, effective_model):
            return None

        clean_f = sanitize_filename(func_name)
        ext = self.html_extension.lstrip(".") if self.is_html else "md"
        return self._build_fallback_url(self.functions_subdir, f"{clean_f}.{ext}")

    def link_to_function(
        self,
        func_name: str,
        label: Optional[str] = None,
        model_name: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
        is_code: bool = False,
    ) -> str:
        """Resolves link to a DAX User-Defined Function (UDF) document."""
        lbl = label or func_name
        url = self.resolve_function_url(func_name, model_name=model_name)
        return self._format_node(url, lbl, css_class, tag, is_code)

    def resolve_expression_url(
        self,
        expression_name: str,
        model_name: Optional[str] = None,
        model_scoped: bool = False,
    ) -> Optional[str]:
        """Resolves URL to a Power Query ETL expression document, or None if unpublished."""
        effective_model = model_name or self.target_model_name
        if self._use_manifest_for_model(effective_model):
            if (
                model_scoped
                and effective_model
                and hasattr(self.manifest, "get_model_expression_target")
            ):
                target = self.manifest.get_model_expression_target(effective_model, expression_name)
            else:
                target = self.manifest.resolve_expression(expression_name, preferred_model=effective_model)
            return self._resolve_manifest_url(target)

        if not self.scope.is_expression_published(expression_name, effective_model):
            return None

        clean_e = sanitize_filename(expression_name)
        ext = self.html_extension.lstrip(".") if self.is_html else "md"
        return self._build_fallback_url(self.expressions_subdir, f"{clean_e}.{ext}")

    def link_to_expression(
        self,
        expression_name: str,
        label: Optional[str] = None,
        model_name: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
        is_code: bool = False,
    ) -> str:
        """Resolves link to a Power Query ETL expression document."""
        lbl = label or expression_name
        url = self.resolve_expression_url(expression_name, model_name=model_name)
        return self._format_node(url, lbl, css_class, tag, is_code)

    def resolve_etl_overview_url(self, model_name: Optional[str] = None) -> Optional[str]:
        """Resolves URL to the ETL Overview index, or None if unpublished."""
        effective_model = model_name or self.target_model_name
        if self._use_manifest_for_model(effective_model):
            target = self.manifest.resolve_etl_index(model_name=effective_model)
            return self._resolve_manifest_url(target)

        if not self.scope.is_etl_published():
            return None

        index_name = f"index{self.html_extension}" if self.is_html else "README.md"
        return self._build_fallback_url(self.expressions_subdir, index_name)

    def link_to_etl_overview(
        self,
        label: str = "Power Query ETL",
        model_name: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
    ) -> str:
        """Resolves link to the ETL Overview index."""
        url = self.resolve_etl_overview_url(model_name=model_name)
        return self._format_node(url, label, css_class, tag, is_code=False)

    def resolve_report_page_url(self, report_name: str, page_name: str) -> Optional[str]:
        """Resolves URL to a report visual page document, or None if unpublished."""
        effective_report = report_name or self.target_report_name or ""
        if self.manifest is not None and (
            (hasattr(self.manifest, "is_built") and self.manifest.is_built())
            or self.manifest.resolve_report(effective_report) is not None
        ):
            target = self.manifest.resolve_report_page(effective_report, page_name)
            return self._resolve_manifest_url(target)

        if not self.scope.is_report_page_published(effective_report, page_name):
            return None

        clean_p = sanitize_filename(page_name)
        ext = self.html_extension.lstrip(".") if self.is_html else "md"
        return self._build_fallback_url(self.visuals_subdir, f"{clean_p}.{ext}")

    def link_to_report_page(
        self,
        report_name: str,
        page_name: str,
        label: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
    ) -> str:
        """Resolves link to a specific report visual page document."""
        lbl = label or page_name
        url = self.resolve_report_page_url(report_name, page_name)
        return self._format_node(url, lbl, css_class, tag, is_code=False)

    def resolve_model_overview_url(self, model_name: Optional[str] = None) -> Optional[str]:
        """Resolves URL to a Semantic Model Overview document, or None if unpublished."""
        effective_model = model_name or self.target_model_name
        is_cross_model = bool(
            model_name
            and (
                not self.target_model_name
                or model_name != self.target_model_name
                or (self.manifest is not None and hasattr(self.manifest, "is_workspace_manifest") and self.manifest.is_workspace_manifest())
            )
        )
        if self.manifest is not None and (self._use_manifest_for_model(effective_model) or is_cross_model):
            if effective_model:
                target = self.manifest.resolve_model(effective_model)
            else:
                target = self.manifest.resolve_model(None) or self.manifest.resolve_workspace_index()
            return self._resolve_manifest_url(target)

        if not self.scope.is_model_published(effective_model):
            return None

        index_name = f"index{self.html_extension}" if self.is_html else "README.md"
        if is_cross_model and model_name:
            return None
        return self._build_fallback_url(index_name)

    def link_to_model_overview(
        self,
        model_name: Optional[str] = None,
        label: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
    ) -> str:
        """Resolves link to a Semantic Model Overview document."""
        effective_model = model_name or self.target_model_name
        lbl = label or (effective_model or "Model Overview")
        url = self.resolve_model_overview_url(model_name=model_name)
        return self._format_node(url, lbl, css_class, tag, is_code=False)

    def resolve_report_overview_url(self, report_name: Optional[str] = None) -> Optional[str]:
        """Resolves URL to a Report Overview document, or None if unpublished."""
        effective_report = report_name or self.target_report_name

        if self.manifest is not None and (
            (hasattr(self.manifest, "is_built") and self.manifest.is_built())
            or self.manifest.resolve_report(effective_report) is not None
        ):
            target = self.manifest.resolve_report(effective_report)
            return self._resolve_manifest_url(target)

        if not self.scope.is_report_published(effective_report):
            return None

        index_name = f"index{self.html_extension}" if self.is_html else "README.md"
        if effective_report:
            clean_r = sanitize_filename(effective_report)
            return self._build_fallback_url("reports", clean_r, index_name)
        return self._build_fallback_url("reports", index_name)

    def link_to_report_overview(
        self,
        report_name: Optional[str] = None,
        label: Optional[str] = None,
        css_class: str = "doc-link",
        tag: str = "strong",
    ) -> str:
        """Resolves link to a Report Overview document."""
        effective_report = report_name or self.target_report_name
        lbl = label or (effective_report or "Report Overview")
        url = self.resolve_report_overview_url(report_name=report_name)
        return self._format_node(url, lbl, css_class, tag, is_code=False)
