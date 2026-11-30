"""
Deterministic Route Manifest & Symbol Table for pbip-doc-gen.
Pre-computes the exact universe of published documentation routes as a pure function of
(Knowledge Graph / Model / Report, PublicationScope, DocGenConfig), enabling O(1) link
resolution with relative forward-slash hops and mathematical Zero-404 guarantees.
100% Python Standard Library. Zero external dependencies.
"""

from dataclasses import asdict, dataclass, field, is_dataclass
import os
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .config import (
    DocGenConfig,
    CANONICAL_TABLES_SUBDIR,
    CANONICAL_MEASURES_SUBDIR,
    CANONICAL_FUNCTIONS_SUBDIR,
    CANONICAL_EXPRESSIONS_SUBDIR,
    CANONICAL_VISUALS_SUBDIR,
)
from .link_resolver import PublicationScope
from .utils import (
    build_disambiguated_slug_map,
    clean_project_name,
    is_dataflow_table,
    join_doc_path,
    sanitize_filename,
)


def _norm_table_key(name: str) -> str:
    return name.strip("'\"[]").lower()


def _norm_measure_key(name: str) -> str:
    return name.strip("[]'\"").lower()


def _norm_simple_key(name: str) -> str:
    return name.strip().lower()


def _allocate_measure_slugs(
    pairs: Iterable[Tuple[str, str]],
) -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    """
    Allocates two-level disambiguated slugs for measures grouped by host table.
    Returns (meas_host_slug_map, meas_slug_maps).
    """
    pair_list = list(pairs)
    meas_host_slug_map = build_disambiguated_slug_map([host_tbl for _, host_tbl in pair_list])
    meas_names_by_host: Dict[str, List[str]] = {}
    for meas_name, host_tbl in pair_list:
        meas_names_by_host.setdefault(host_tbl, []).append(meas_name)
    meas_slug_maps: Dict[str, Dict[str, str]] = {
        host_tbl: build_disambiguated_slug_map(m_names)
        for host_tbl, m_names in meas_names_by_host.items()
    }
    return meas_host_slug_map, meas_slug_maps


@dataclass
class RouteTarget:
    """Represents a single deterministically published documentation route."""

    canonical_path: str
    is_external: bool = False
    external_url: Optional[str] = None
    entity_type: str = ""
    model_or_report: str = ""
    entity_name: str = ""
    sub_entity: Optional[str] = None
    md_canonical_path: Optional[str] = None
    external_md_url: Optional[str] = None

    def get_url(
        self,
        from_doc_path: str,
        is_html: bool = True,
        html_extension: str = ".html",
        base_doc_url: Optional[str] = None,
    ) -> str:
        """Computes the exact relative forward-slash (or base_doc_url) URL from from_doc_path to this target."""
        if self.is_external:
            if not is_html and self.external_md_url:
                return self.external_md_url
            if self.external_url:
                return self.external_url

        if is_html:
            clean_ext = (html_extension or ".html").strip()
            ext = clean_ext if clean_ext.startswith(".") else f".{clean_ext}"
            if ext == ".":
                ext = ".html"
            stem = self.canonical_path
        else:
            ext = ".md"
            stem = self.md_canonical_path or self.canonical_path

        target_full_path = f"{stem.replace(chr(92), '/').lstrip('/')}{ext}"
        if base_doc_url:
            return join_doc_path(base_doc_url, target_full_path)

        norm_from = (from_doc_path or "").replace("\\", "/").lstrip("/")
        if not norm_from or norm_from == ".":
            start_dir = "."
        elif norm_from.endswith("/"):
            start_dir = norm_from.rstrip("/") or "."
        else:
            start_dir = os.path.dirname(norm_from)
            if not start_dir or start_dir == ".":
                start_dir = "."

        return os.path.relpath(target_full_path, start_dir).replace("\\", "/")


@dataclass
class RouteManifest:
    """
    Pre-computed symbol table of all published documentation routes.
    Provides O(1) resolution for tables, measures, functions, expressions, reports,
    report pages, model overviews, and ETL overviews.
    """

    routes: Dict[Tuple[str, str, str, Optional[str]], RouteTarget] = field(default_factory=dict)
    html_extension: str = ".html"
    base_doc_url: Optional[str] = None
    _is_built: bool = False

    # Canonical name aliases (lowercase/sanitized/artifact_id -> canonical name)
    _model_aliases: Dict[str, str] = field(default_factory=dict)
    _report_aliases: Dict[str, str] = field(default_factory=dict)

    # Primary entity indices
    _workspace_index: Optional[RouteTarget] = None
    _has_workspace_prefixes: bool = False
    _scope_include_models: bool = True
    _scope_include_etl: bool = True
    _published_models: Set[str] = field(default_factory=set)
    _unpublished_models: Set[str] = field(default_factory=set)
    _published_models_exact: Set[str] = field(default_factory=set)
    _unpublished_models_exact: Set[str] = field(default_factory=set)
    _published_etl_models: Set[str] = field(default_factory=set)
    _unpublished_etl_models: Set[str] = field(default_factory=set)
    _published_etl_models_exact: Set[str] = field(default_factory=set)
    _unpublished_etl_models_exact: Set[str] = field(default_factory=set)
    _models: Dict[str, RouteTarget] = field(default_factory=dict)
    _models_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _etl_indexes: Dict[str, RouteTarget] = field(default_factory=dict)
    _etl_indexes_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _reports: Dict[str, RouteTarget] = field(default_factory=dict)
    _reports_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _report_pages: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _report_pages_norm: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)

    # Table indices
    _tables_by_model: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _tables_by_model_norm: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _tables_global: Dict[str, RouteTarget] = field(default_factory=dict)
    _tables_global_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _table_global_is_native: Dict[str, bool] = field(default_factory=dict)
    _blocked_tables: Set[Tuple[str, str]] = field(default_factory=set)
    _blocked_tables_exact: Set[Tuple[str, str]] = field(default_factory=set)
    _upstream_table_targets: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)

    # Measure indices
    _measures_by_model_table: Dict[Tuple[str, str, str], RouteTarget] = field(default_factory=dict)
    _measures_by_model_table_norm: Dict[Tuple[str, str, str], RouteTarget] = field(default_factory=dict)
    _measures_by_model: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _measures_by_model_norm: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _measures_by_table: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _measures_by_table_norm: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _measures_global: Dict[str, RouteTarget] = field(default_factory=dict)
    _measures_global_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _measure_global_is_native: Dict[str, bool] = field(default_factory=dict)
    _blocked_measures: Set[Tuple[str, str]] = field(default_factory=set)
    _blocked_measures_exact: Set[Tuple[str, str]] = field(default_factory=set)
    _upstream_measure_targets: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)

    # Function indices
    _functions_by_model: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _functions_by_model_norm: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _functions_global: Dict[str, RouteTarget] = field(default_factory=dict)
    _functions_global_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _blocked_functions: Set[Tuple[str, str]] = field(default_factory=set)
    _blocked_functions_exact: Set[Tuple[str, str]] = field(default_factory=set)

    # Expression (ETL) indices
    _expressions_by_model: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _expressions_by_model_norm: Dict[Tuple[str, str], RouteTarget] = field(default_factory=dict)
    _expressions_global: Dict[str, RouteTarget] = field(default_factory=dict)
    _expressions_global_norm: Dict[str, RouteTarget] = field(default_factory=dict)
    _blocked_expressions: Set[Tuple[str, str]] = field(default_factory=set)
    _blocked_expressions_exact: Set[Tuple[str, str]] = field(default_factory=set)

    def _register_model_alias(self, canonical_name: str, *aliases: Optional[str]) -> None:
        candidates = [
            canonical_name,
            clean_project_name(canonical_name),
            sanitize_filename(canonical_name),
        ] + [a for a in aliases if a]
        for alias in candidates:
            self._model_aliases[alias] = canonical_name
            self._model_aliases[alias.lower()] = canonical_name

    def _register_report_alias(self, canonical_name: str, *aliases: Optional[str]) -> None:
        candidates = [
            canonical_name,
            clean_project_name(canonical_name),
            sanitize_filename(canonical_name),
        ] + [a for a in aliases if a]
        for alias in candidates:
            self._report_aliases[alias] = canonical_name
            self._report_aliases[alias.lower()] = canonical_name

    def _canon_model(self, model_name: Optional[str]) -> Optional[str]:
        if not model_name:
            return None
        return (
            self._model_aliases.get(model_name)
            or self._model_aliases.get(model_name.lower())
            or model_name
        )

    def _canon_report(self, report_name: Optional[str]) -> Optional[str]:
        if not report_name:
            return None
        return (
            self._report_aliases.get(report_name)
            or self._report_aliases.get(report_name.lower())
            or report_name
        )

    def register(self, target: RouteTarget, is_native: bool = True) -> None:
        """Registers a RouteTarget into the primary route map and O(1) lookup indices."""
        key = (target.entity_type, target.model_or_report, target.entity_name, target.sub_entity)
        self.routes[key] = target

        etype = target.entity_type
        owner = target.model_or_report
        ename = target.entity_name
        sub = target.sub_entity

        if etype == "workspace_index":
            self._workspace_index = target
        elif etype == "model":
            canon_name = owner or ename
            self._register_model_alias(canon_name)
            self._models[canon_name] = target
            self._models_norm[_norm_simple_key(canon_name)] = target
            if not target.is_external and canon_name:
                self._published_models.add(_norm_simple_key(canon_name))
                self._published_models_exact.add(canon_name)
        cpath = (target.canonical_path or "").replace("\\", "/").lstrip("/")
        if not target.is_external and cpath.startswith(("models/", "reports/")):
            self._has_workspace_prefixes = True
        if etype in ("workspace_index", "model"):
            pass
        elif etype == "etl_index":
            self._register_model_alias(owner)
            self._etl_indexes[owner] = target
            self._etl_indexes_norm[_norm_simple_key(owner)] = target
            if not target.is_external and owner:
                self._published_etl_models.add(_norm_simple_key(owner))
                self._published_etl_models_exact.add(owner)
        elif etype == "table":
            self._index_table_target(owner, ename, target, is_native=is_native)
        elif etype == "measure":
            self._index_measure_target(owner, sub or "Model", ename, target, is_native=is_native)
        elif etype == "function":
            self._functions_by_model[(owner, ename)] = target
            self._functions_by_model_norm[(_norm_simple_key(owner), _norm_simple_key(ename))] = target
            if ename not in self._functions_global:
                self._functions_global[ename] = target
            norm_f = _norm_simple_key(ename)
            if norm_f not in self._functions_global_norm:
                self._functions_global_norm[norm_f] = target
        elif etype == "expression":
            self._expressions_by_model[(owner, ename)] = target
            self._expressions_by_model_norm[(_norm_simple_key(owner), _norm_simple_key(ename))] = target
            if ename not in self._expressions_global:
                self._expressions_global[ename] = target
            norm_e = _norm_simple_key(ename)
            if norm_e not in self._expressions_global_norm:
                self._expressions_global_norm[norm_e] = target
        elif etype == "report":
            self._register_report_alias(owner or ename)
            self._reports[owner or ename] = target
            self._reports_norm[_norm_simple_key(owner or ename)] = target
        elif etype == "report_page":
            self._register_report_alias(owner)
            self._report_pages[(owner, ename)] = target
            self._report_pages_norm[(_norm_simple_key(owner), _norm_simple_key(ename))] = target

    def _index_table_target(self, model_name: str, table_name: str, target: RouteTarget, is_native: bool = True) -> None:
        self._tables_by_model[(model_name, table_name)] = target
        self._tables_by_model_norm[(_norm_simple_key(model_name), _norm_table_key(table_name))] = target

        norm_t = _norm_table_key(table_name)
        prev_native = self._table_global_is_native.get(norm_t, False)
        if table_name not in self._tables_global or (is_native and not prev_native):
            self._tables_global[table_name] = target
        if norm_t not in self._tables_global_norm or (is_native and not prev_native):
            self._tables_global_norm[norm_t] = target
            self._table_global_is_native[norm_t] = is_native

    def _index_measure_target(
        self,
        model_name: str,
        table_name: str,
        measure_name: str,
        target: RouteTarget,
        is_native: bool = True,
    ) -> None:
        norm_m_model = _norm_simple_key(model_name)
        norm_tbl = _norm_table_key(table_name)
        norm_meas = _norm_measure_key(measure_name)

        self._measures_by_model_table[(model_name, table_name, measure_name)] = target
        self._measures_by_model_table_norm[(norm_m_model, norm_tbl, norm_meas)] = target
        self._measures_by_model[(model_name, measure_name)] = target
        self._measures_by_model_norm[(norm_m_model, norm_meas)] = target

        prev_native = self._measure_global_is_native.get(norm_meas, False)
        if (table_name, measure_name) not in self._measures_by_table or (is_native and not prev_native):
            self._measures_by_table[(table_name, measure_name)] = target
        if (norm_tbl, norm_meas) not in self._measures_by_table_norm or (is_native and not prev_native):
            self._measures_by_table_norm[(norm_tbl, norm_meas)] = target

        if measure_name not in self._measures_global or (is_native and not prev_native):
            self._measures_global[measure_name] = target
        if norm_meas not in self._measures_global_norm or (is_native and not prev_native):
            self._measures_global_norm[norm_meas] = target
            self._measure_global_is_native[norm_meas] = is_native

    # ------------------------------------------------------------------
    # O(1) Lookup Methods
    # ------------------------------------------------------------------

    def resolve_workspace_index(self) -> Optional[RouteTarget]:
        return self._workspace_index

    def is_built(self) -> bool:
        """Returns True when the manifest was produced by RouteManifest.build()."""
        return bool(self._is_built)

    def is_workspace_manifest(self) -> bool:
        """Returns True when this manifest covers a multi-artifact workspace layout."""
        return self._workspace_index is not None or self._has_workspace_prefixes

    def canonicalize_model_name(self, model_name: Optional[str]) -> Optional[str]:
        """Public lookup translating a model slug or alias into its canonical model name."""
        return self._canon_model(model_name)

    def is_known_exact_model(self, model_name: Optional[str]) -> bool:
        """Returns True when model_name matches an exact registered/inventoried model name."""
        if not model_name:
            return False
        return (
            model_name in self._published_models_exact
            or model_name in self._unpublished_models_exact
            or model_name in self._published_etl_models_exact
            or model_name in self._unpublished_etl_models_exact
            or model_name in self._models
            or model_name in self._etl_indexes
        )

    def _is_model_unpublished(self, canon_m: str) -> bool:
        if canon_m in self._published_models_exact:
            return False
        if canon_m in self._unpublished_models_exact:
            return True
        norm_m = _norm_simple_key(canon_m)
        if norm_m in self._published_models:
            return False
        return norm_m in self._unpublished_models

    def _is_etl_unpublished(self, canon_m: str) -> bool:
        if canon_m in self._published_etl_models_exact:
            return False
        if canon_m in self._unpublished_etl_models_exact:
            return True
        norm_m = _norm_simple_key(canon_m)
        if norm_m in self._published_etl_models:
            return False
        return norm_m in self._unpublished_etl_models

    def _mark_table_blocked(self, model_name: str, table_name: str) -> None:
        norm_t = _norm_table_key(table_name)
        self._blocked_tables.add((_norm_simple_key(model_name), norm_t))
        self._blocked_tables_exact.add((model_name, norm_t))

    def _mark_measure_blocked(self, model_name: str, measure_name: str) -> None:
        norm_meas = _norm_measure_key(measure_name)
        self._blocked_measures.add((_norm_simple_key(model_name), norm_meas))
        self._blocked_measures_exact.add((model_name, norm_meas))

    def _mark_function_blocked(self, model_name: str, func_name: str) -> None:
        norm_f = _norm_simple_key(func_name)
        self._blocked_functions.add((_norm_simple_key(model_name), norm_f))
        self._blocked_functions_exact.add((model_name, norm_f))

    def _mark_expression_blocked(self, model_name: str, expr_name: str) -> None:
        norm_e = _norm_simple_key(expr_name)
        self._blocked_expressions.add((_norm_simple_key(model_name), norm_e))
        self._blocked_expressions_exact.add((model_name, norm_e))

    def _is_entity_blocked(
        self,
        canon_m: str,
        norm_entity: str,
        exact_set: Set[Tuple[str, str]],
        norm_set: Set[Tuple[str, str]],
    ) -> bool:
        if self.is_known_exact_model(canon_m):
            return (canon_m, norm_entity) in exact_set
        return (_norm_simple_key(canon_m), norm_entity) in norm_set

    def get_model_base_prefix(self, model_name: Optional[str] = None) -> str:
        """Returns the manifest path prefix ('models/<slug>' in workspace mode, '' in single-model mode)."""
        if not self.is_workspace_manifest():
            return ""
        target = self.resolve_model(model_name)
        if target is None or target.is_external or not target.canonical_path:
            target = self.resolve_etl_index(model_name)
        if target is not None and not target.is_external and target.canonical_path:
            parts = [p for p in target.canonical_path.replace("\\", "/").split("/") if p]
            if len(parts) >= 2 and parts[0] == "models":
                return f"{parts[0]}/{parts[1]}"
        if model_name:
            canon = self._canon_model(model_name) or model_name
            return f"models/{sanitize_filename(canon)}"
        return ""

    def get_report_base_prefix(self, report_name: Optional[str] = None) -> str:
        """Returns the manifest path prefix ('reports/<slug>' in workspace mode, '' in single-model mode)."""
        if not self.is_workspace_manifest():
            return ""
        target = self.resolve_report(report_name)
        if target is not None and target.canonical_path:
            parts = [p for p in target.canonical_path.replace("\\", "/").split("/") if p]
            if len(parts) >= 2 and parts[0] == "reports":
                return f"{parts[0]}/{parts[1]}"
        if report_name:
            canon = self._canon_report(report_name) or report_name
            return f"reports/{sanitize_filename(canon)}"
        return ""

    def has_model_tables(self, model_name: str) -> bool:
        """Returns True if at least one local/workspace table route is registered for model_name."""
        if not model_name:
            return False
        canon_m = self._canon_model(model_name) or model_name
        if self.is_known_exact_model(canon_m):
            return any(
                m_k == canon_m and not tgt.is_external
                for (m_k, _), tgt in self._tables_by_model.items()
            )
        norm_m = _norm_simple_key(canon_m)
        return any(
            m_k == norm_m and not tgt.is_external
            for (m_k, _), tgt in self._tables_by_model_norm.items()
        )

    def has_model_measures(self, model_name: str) -> bool:
        """Returns True if at least one local/workspace measure route is registered for model_name."""
        if not model_name:
            return False
        canon_m = self._canon_model(model_name) or model_name
        if self.is_known_exact_model(canon_m):
            return any(
                m_k == canon_m and not tgt.is_external
                for (m_k, _), tgt in self._measures_by_model.items()
            )
        norm_m = _norm_simple_key(canon_m)
        return any(
            m_k == norm_m and not tgt.is_external
            for (m_k, _), tgt in self._measures_by_model_norm.items()
        )

    def has_model_inventory(self, model_name: str) -> bool:
        """
        Returns True if the manifest holds authoritative entity inventory for model_name
        (via RouteManifest.build() or explicit table/measure registrations).
        """
        if not model_name:
            return False
        canon_m = self._canon_model(model_name) or model_name
        if self.is_known_exact_model(canon_m):
            return (
                canon_m in self._published_models_exact
                or canon_m in self._unpublished_models_exact
                or self.has_model_tables(canon_m)
                or self.has_model_measures(canon_m)
            )
        norm_m = _norm_simple_key(canon_m)
        return (
            norm_m in self._published_models
            or norm_m in self._unpublished_models
            or self.has_model_tables(canon_m)
            or self.has_model_measures(canon_m)
        )

    def is_table_blocked(self, model_name: str, table_name: str) -> bool:
        """Returns True if table_name is explicitly excluded or unpublished in model_name."""
        if not self._scope_include_models:
            return True
        if not model_name or not table_name:
            return False
        canon_m = self._canon_model(model_name) or model_name
        if self._is_model_unpublished(canon_m):
            return True
        return self._is_entity_blocked(
            canon_m, _norm_table_key(table_name), self._blocked_tables_exact, self._blocked_tables
        )

    def is_measure_blocked(
        self,
        model_name: str,
        measure_name: str,
        table_name: Optional[str] = None,
    ) -> bool:
        """Returns True if measure_name (or its host table) is excluded or unpublished in model_name."""
        if not self._scope_include_models:
            return True
        if not model_name or not measure_name:
            return False
        canon_m = self._canon_model(model_name) or model_name
        if self._is_model_unpublished(canon_m):
            return True
        if self._is_entity_blocked(
            canon_m, _norm_measure_key(measure_name), self._blocked_measures_exact, self._blocked_measures
        ):
            return True
        if table_name and table_name != "Model" and self._is_entity_blocked(
            canon_m, _norm_table_key(table_name), self._blocked_tables_exact, self._blocked_tables
        ):
            return True
        return False

    def resolve_upstream_table(self, model_name: str, local_table_name: str) -> Optional[RouteTarget]:
        """Returns the resolved upstream RouteTarget for an inherited table (works for both include_inherited_entities=False and True)."""
        if not model_name or not local_table_name:
            return None
        canon_m = self._canon_model(model_name) or model_name
        return self._upstream_table_targets.get((_norm_simple_key(canon_m), _norm_table_key(local_table_name)))

    def resolve_upstream_measure(self, model_name: str, local_measure_name: str) -> Optional[RouteTarget]:
        """Returns the resolved upstream RouteTarget for an inherited/external measure (works for both include_inherited_entities=False and True)."""
        if not model_name or not local_measure_name:
            return None
        canon_m = self._canon_model(model_name) or model_name
        return self._upstream_measure_targets.get((_norm_simple_key(canon_m), _norm_measure_key(local_measure_name)))

    def resolve_model_table(self, model_name: str, table_name: str) -> Optional[RouteTarget]:
        """Resolves a published local or transitively linked workspace table route for model_name (no global fallback)."""
        if not model_name or not table_name or not self._scope_include_models:
            return None
        canon_m = self._canon_model(model_name) or model_name
        norm_m = _norm_simple_key(canon_m)
        norm_t = _norm_table_key(table_name)
        if self._is_model_unpublished(canon_m) or self._is_entity_blocked(
            canon_m, norm_t, self._blocked_tables_exact, self._blocked_tables
        ):
            return None
        target = self._tables_by_model.get((canon_m, table_name))
        if target is None:
            if self.is_known_exact_model(canon_m):
                for (m_k, t_k), tgt in self._tables_by_model.items():
                    if m_k == canon_m and _norm_table_key(t_k) == norm_t:
                        target = tgt
                        break
            else:
                target = self._tables_by_model_norm.get((norm_m, norm_t))
        if target is None or target.is_external:
            return None
        return target

    def resolve_model_measure(
        self,
        model_name: str,
        measure_name: str,
        table_name: Optional[str] = None,
    ) -> Optional[RouteTarget]:
        """
        Resolves a published local or transitively linked workspace measure route for model_name
        (no global fallback) and validates that its host table is published and unblocked.
        """
        if not model_name or not measure_name or not self._scope_include_models:
            return None
        canon_m = self._canon_model(model_name) or model_name
        norm_m = _norm_simple_key(canon_m)
        norm_meas = _norm_measure_key(measure_name)
        if self._is_model_unpublished(canon_m) or self._is_entity_blocked(
            canon_m, norm_meas, self._blocked_measures_exact, self._blocked_measures
        ):
            return None

        exact_known = self.is_known_exact_model(canon_m)
        hit: Optional[RouteTarget] = None
        if table_name and table_name != "Model":
            norm_tbl = _norm_table_key(table_name)
            if self._is_entity_blocked(canon_m, norm_tbl, self._blocked_tables_exact, self._blocked_tables):
                return None
            hit = self._measures_by_model_table.get((canon_m, table_name, measure_name))
            if hit is None:
                if exact_known:
                    for (m_k, t_k, me_k), tgt in self._measures_by_model_table.items():
                        if m_k == canon_m and _norm_table_key(t_k) == norm_tbl and _norm_measure_key(me_k) == norm_meas:
                            hit = tgt
                            break
                else:
                    hit = self._measures_by_model_table_norm.get((norm_m, norm_tbl, norm_meas))
        if hit is None:
            hit = self._measures_by_model.get((canon_m, measure_name))
            if hit is None:
                if exact_known:
                    for (m_k, me_k), tgt in self._measures_by_model.items():
                        if m_k == canon_m and _norm_measure_key(me_k) == norm_meas:
                            hit = tgt
                            break
                else:
                    hit = self._measures_by_model_norm.get((norm_m, norm_meas))
        if hit is None or hit.is_external:
            return None

        owner_m = hit.model_or_report or canon_m
        host_t = hit.sub_entity or (table_name if table_name and table_name != "Model" else None)
        if host_t and host_t != "Model":
            if self.is_table_blocked(owner_m, host_t):
                return None
            if (self.has_model_tables(owner_m) or self.has_model_inventory(owner_m)) and self.resolve_model_table(owner_m, host_t) is None:
                return None
        return hit

    def get_model_function_target(self, model_name: str, func_name: str) -> Optional[RouteTarget]:
        """Returns the local RouteTarget for a DAX UDF function owned by model_name (no global fallback)."""
        if not model_name or not func_name or not self._scope_include_models:
            return None
        canon_m = self._canon_model(model_name) or model_name
        norm_m = _norm_simple_key(canon_m)
        norm_f = _norm_simple_key(func_name)
        if self._is_model_unpublished(canon_m) or self._is_entity_blocked(
            canon_m, norm_f, self._blocked_functions_exact, self._blocked_functions
        ):
            return None
        target = self._functions_by_model.get((canon_m, func_name))
        if target is None:
            if self.is_known_exact_model(canon_m):
                cand = self._functions_by_model_norm.get((norm_m, norm_f))
                if cand is not None and cand.model_or_report == canon_m:
                    target = cand
                else:
                    for (m_k, f_k), tgt in self._functions_by_model.items():
                        if m_k == canon_m and _norm_simple_key(f_k) == norm_f:
                            target = tgt
                            break
            else:
                target = self._functions_by_model_norm.get((norm_m, norm_f))
        if target is None or target.is_external or _norm_simple_key(target.model_or_report) != norm_m:
            return None
        if self.is_known_exact_model(canon_m) and target.model_or_report != canon_m:
            return None
        return target

    def is_model_published(self, model_name: Optional[str] = None) -> bool:
        if not self._scope_include_models:
            return False
        if model_name:
            canon = self._canon_model(model_name) or model_name
            if self._is_model_unpublished(canon):
                return False
            if canon in self._published_models_exact:
                return True
            if self.is_known_exact_model(canon):
                target = self._models.get(canon)
                return target is not None and not target.is_external
            norm_m = _norm_simple_key(canon)
            if norm_m in self._published_models:
                return True
            target = self._models.get(canon) or self._models_norm.get(norm_m)
            return target is not None and not target.is_external
        return bool(self._published_models) or any(not t.is_external for t in self._models.values())

    def is_etl_published(self, model_name: Optional[str] = None) -> bool:
        if not self._scope_include_etl:
            return False
        if model_name:
            canon = self._canon_model(model_name) or model_name
            if self._is_etl_unpublished(canon):
                return False
            if canon in self._published_etl_models_exact:
                return True
            if self.is_known_exact_model(canon):
                return canon in self._etl_indexes
            norm_m = _norm_simple_key(canon)
            if norm_m in self._published_etl_models:
                return True
            return (canon in self._etl_indexes) or (norm_m in self._etl_indexes_norm)
        return bool(self._published_etl_models) or bool(self._etl_indexes)

    def get_model_table_target(self, model_name: str, table_name: str) -> Optional[RouteTarget]:
        """Returns the local RouteTarget for a table owned by model_name (no cross-model fallback)."""
        if not model_name or not table_name:
            return None
        canon_m = self._canon_model(model_name) or model_name
        norm_m = _norm_simple_key(canon_m)
        norm_t = _norm_table_key(table_name)
        target = self._tables_by_model.get((canon_m, table_name))
        if target is None:
            if self.is_known_exact_model(canon_m):
                for (m_k, t_k), tgt in self._tables_by_model.items():
                    if m_k == canon_m and _norm_table_key(t_k) == norm_t:
                        target = tgt
                        break
            else:
                target = self._tables_by_model_norm.get((norm_m, norm_t))
        if target is None or target.is_external or _norm_simple_key(target.model_or_report) != norm_m:
            return None
        if self.is_known_exact_model(canon_m) and target.model_or_report != canon_m:
            return None
        return target

    def get_model_expression_target(self, model_name: str, expr_name: str) -> Optional[RouteTarget]:
        """Returns the local RouteTarget for an ETL expression owned by model_name."""
        if not model_name or not expr_name or not self._scope_include_etl:
            return None
        canon_m = self._canon_model(model_name) or model_name
        norm_m = _norm_simple_key(canon_m)
        norm_e = _norm_simple_key(expr_name)
        target = self._expressions_by_model.get((canon_m, expr_name))
        if target is None:
            if self.is_known_exact_model(canon_m):
                for (m_k, e_k), tgt in self._expressions_by_model.items():
                    if m_k == canon_m and _norm_simple_key(e_k) == norm_e:
                        target = tgt
                        break
            else:
                target = self._expressions_by_model_norm.get((norm_m, norm_e))
        if target is None or target.is_external or _norm_simple_key(target.model_or_report) != norm_m:
            return None
        if self.is_known_exact_model(canon_m) and target.model_or_report != canon_m:
            return None
        return target

    def resolve_model(self, model_name: Optional[str] = None) -> Optional[RouteTarget]:
        if model_name:
            canon = self._canon_model(model_name) or model_name
            if self._is_model_unpublished(canon):
                return None
            if self.is_known_exact_model(canon):
                return self._models.get(canon)
            return self._models.get(canon) or self._models_norm.get(_norm_simple_key(canon))
        if len(self._models) == 1:
            return next(iter(self._models.values()))
        return None

    def resolve_etl_index(self, model_name: Optional[str] = None) -> Optional[RouteTarget]:
        if model_name:
            canon = self._canon_model(model_name) or model_name
            if self._is_etl_unpublished(canon):
                return None
            if self.is_known_exact_model(canon):
                return self._etl_indexes.get(canon)
            return self._etl_indexes.get(canon) or self._etl_indexes_norm.get(_norm_simple_key(canon))
        if len(self._etl_indexes) == 1:
            return next(iter(self._etl_indexes.values()))
        return None

    def resolve_table(self, table_name: str, preferred_model: Optional[str] = None) -> Optional[RouteTarget]:
        if not table_name or table_name == "Unknown":
            return None

        norm_t = _norm_table_key(table_name)
        if preferred_model:
            canon_m = self._canon_model(preferred_model) or preferred_model
            norm_m = _norm_simple_key(canon_m)
            hit = self._tables_by_model.get((canon_m, table_name))
            if hit is None:
                if self.is_known_exact_model(canon_m):
                    for (m_k, t_k), tgt in self._tables_by_model.items():
                        if m_k == canon_m and _norm_table_key(t_k) == norm_t:
                            hit = tgt
                            break
                else:
                    hit = self._tables_by_model_norm.get((norm_m, norm_t))
            if hit:
                return hit
            if self._is_model_unpublished(canon_m) or self._is_entity_blocked(
                canon_m, norm_t, self._blocked_tables_exact, self._blocked_tables
            ):
                return None

        return self._tables_global.get(table_name) or self._tables_global_norm.get(norm_t)

    def resolve_measure(
        self,
        measure_name: str,
        table_name: Optional[str] = None,
        preferred_model: Optional[str] = None,
    ) -> Optional[RouteTarget]:
        if not measure_name:
            return None

        norm_meas = _norm_measure_key(measure_name)
        norm_tbl = _norm_table_key(table_name) if table_name else None

        if preferred_model:
            canon_m = self._canon_model(preferred_model) or preferred_model
            norm_m = _norm_simple_key(canon_m)
            exact_known = self.is_known_exact_model(canon_m)
            if table_name and table_name != "Model":
                hit = self._measures_by_model_table.get((canon_m, table_name, measure_name))
                if hit is None:
                    if exact_known:
                        for (m_k, t_k, me_k), tgt in self._measures_by_model_table.items():
                            if m_k == canon_m and _norm_table_key(t_k) == (norm_tbl or "") and _norm_measure_key(me_k) == norm_meas:
                                hit = tgt
                                break
                    else:
                        hit = self._measures_by_model_table_norm.get((norm_m, norm_tbl or "", norm_meas))
                if hit:
                    return hit
            hit_m = self._measures_by_model.get((canon_m, measure_name))
            if hit_m is None:
                if exact_known:
                    for (m_k, me_k), tgt in self._measures_by_model.items():
                        if m_k == canon_m and _norm_measure_key(me_k) == norm_meas:
                            hit_m = tgt
                            break
                else:
                    hit_m = self._measures_by_model_norm.get((norm_m, norm_meas))
            if hit_m:
                return hit_m
            if self._is_model_unpublished(canon_m) or self._is_entity_blocked(
                canon_m, norm_meas, self._blocked_measures_exact, self._blocked_measures
            ):
                return None
            if norm_tbl and self._is_entity_blocked(
                canon_m, norm_tbl, self._blocked_tables_exact, self._blocked_tables
            ):
                return None

        if table_name and table_name != "Model":
            hit_t = (
                self._measures_by_table.get((table_name, measure_name))
                or self._measures_by_table_norm.get((norm_tbl or "", norm_meas))
            )
            if hit_t:
                return hit_t

        return self._measures_global.get(measure_name) or self._measures_global_norm.get(norm_meas)

    def resolve_function(self, func_name: str, preferred_model: Optional[str] = None) -> Optional[RouteTarget]:
        if not func_name or not self._scope_include_models:
            return None
        norm_f = _norm_simple_key(func_name)
        if preferred_model:
            canon_m = self._canon_model(preferred_model) or preferred_model
            norm_m = _norm_simple_key(canon_m)
            hit = self._functions_by_model.get((canon_m, func_name))
            if hit is None:
                if self.is_known_exact_model(canon_m):
                    for (m_k, f_k), tgt in self._functions_by_model.items():
                        if m_k == canon_m and _norm_simple_key(f_k) == norm_f:
                            hit = tgt
                            break
                else:
                    hit = self._functions_by_model_norm.get((norm_m, norm_f))
            if hit:
                return hit
            if not self.is_model_published(canon_m) or self._is_entity_blocked(
                canon_m, norm_f, self._blocked_functions_exact, self._blocked_functions
            ):
                return None
        return self._functions_global.get(func_name) or self._functions_global_norm.get(norm_f)

    def resolve_expression(self, expr_name: str, preferred_model: Optional[str] = None) -> Optional[RouteTarget]:
        if not expr_name or not self._scope_include_etl:
            return None
        norm_e = _norm_simple_key(expr_name)
        if preferred_model:
            canon_m = self._canon_model(preferred_model) or preferred_model
            norm_m = _norm_simple_key(canon_m)
            hit = self._expressions_by_model.get((canon_m, expr_name))
            if hit is None:
                if self.is_known_exact_model(canon_m):
                    for (m_k, e_k), tgt in self._expressions_by_model.items():
                        if m_k == canon_m and _norm_simple_key(e_k) == norm_e:
                            hit = tgt
                            break
                else:
                    hit = self._expressions_by_model_norm.get((norm_m, norm_e))
            if hit:
                return hit
            if not self.is_etl_published(canon_m) or self._is_entity_blocked(
                canon_m, norm_e, self._blocked_expressions_exact, self._blocked_expressions
            ):
                return None
        return self._expressions_global.get(expr_name) or self._expressions_global_norm.get(norm_e)

    def resolve_report(self, report_name: Optional[str] = None) -> Optional[RouteTarget]:
        if report_name:
            canon = self._canon_report(report_name) or report_name
            return self._reports.get(canon) or self._reports_norm.get(_norm_simple_key(canon))
        if len(self._reports) == 1:
            return next(iter(self._reports.values()))
        return None

    def resolve_report_page(self, report_name: str, page_name: str) -> Optional[RouteTarget]:
        if not page_name:
            return None
        canon_r = self._canon_report(report_name) or report_name
        norm_r = _norm_simple_key(canon_r)
        norm_p = _norm_simple_key(page_name)
        hit = (
            self._report_pages.get((canon_r, page_name))
            or self._report_pages_norm.get((norm_r, norm_p))
        )
        if hit:
            return hit
        if not report_name and len(self._reports) <= 1:
            for (r_k, p_k), target in self._report_pages.items():
                if p_k == page_name:
                    return target
            for (r_k, p_k), target in self._report_pages_norm.items():
                if p_k == norm_p:
                    return target
        return None

    # ------------------------------------------------------------------
    # Direct URL Helpers
    # ------------------------------------------------------------------

    def resolve_table_url(
        self,
        table_name: str,
        from_doc_path: str,
        is_html: bool = True,
        html_extension: Optional[str] = None,
        preferred_model: Optional[str] = None,
        base_doc_url: Optional[str] = None,
    ) -> Optional[str]:
        target = self.resolve_table(table_name, preferred_model=preferred_model)
        if not target:
            return None
        eff_ext = html_extension if html_extension is not None else self.html_extension
        eff_base = base_doc_url if base_doc_url is not None else self.base_doc_url
        return target.get_url(from_doc_path, is_html=is_html, html_extension=eff_ext, base_doc_url=eff_base)

    def resolve_measure_url(
        self,
        measure_name: str,
        from_doc_path: str,
        is_html: bool = True,
        html_extension: Optional[str] = None,
        table_name: Optional[str] = None,
        preferred_model: Optional[str] = None,
        base_doc_url: Optional[str] = None,
    ) -> Optional[str]:
        target = self.resolve_measure(measure_name, table_name=table_name, preferred_model=preferred_model)
        if not target:
            return None
        eff_ext = html_extension if html_extension is not None else self.html_extension
        eff_base = base_doc_url if base_doc_url is not None else self.base_doc_url
        return target.get_url(from_doc_path, is_html=is_html, html_extension=eff_ext, base_doc_url=eff_base)

    # ------------------------------------------------------------------
    # Factory Builder
    # ------------------------------------------------------------------

    @classmethod
    def build(
        cls,
        scan_result: Optional[Any] = None,
        model: Optional[Any] = None,
        report: Optional[Any] = None,
        scope: Optional[PublicationScope] = None,
        config: Optional[DocGenConfig] = None,
        is_workspace: bool = True,
    ) -> "RouteManifest":
        """
        Pure factory computing the deterministic RouteManifest for either
        Workspace Mode (scan_result) or Single-Model Mode (model / report).
        """
        cfg = config or DocGenConfig()
        eff_scope = scope or PublicationScope.from_config(cfg)
        manifest = cls(
            html_extension=cfg.html_ext_suffix,
            base_doc_url=(cfg.base_doc_url if not is_workspace else None),
            _is_built=True,
            _scope_include_models=bool(eff_scope.include_models),
            _scope_include_etl=bool(eff_scope.is_etl_published()),
        )

        if scan_result is not None and is_workspace:
            manifest._build_from_workspace(scan_result, eff_scope, cfg)
        elif scan_result is not None and not is_workspace:
            single_model = model
            single_report = report
            if single_model is None and getattr(scan_result, "models", None):
                dm = next(iter(scan_result.models.values()))
                single_model = dm.model_obj if dm.model_obj is not None else dm
            if single_report is None and getattr(scan_result, "reports", None):
                dr = next(iter(scan_result.reports.values()))
                single_report = dr.report_obj if dr.report_obj is not None else dr
            manifest._build_from_single_artifact(single_model, single_report, eff_scope, cfg)
        else:
            manifest._build_from_single_artifact(model, report, eff_scope, cfg)

        return manifest

    def _build_from_workspace(
        self,
        scan_result: Any,
        scope: PublicationScope,
        cfg: DocGenConfig,
    ) -> None:
        # 1. Root Workspace Index
        self.register(
            RouteTarget(
                canonical_path="index",
                md_canonical_path="README",
                entity_type="workspace_index",
                model_or_report="",
                entity_name="index",
            )
        )

        models_items = sorted(scan_result.models.items(), key=lambda item: (item[1].name, item[0]))
        model_cfgs: Dict[str, DocGenConfig] = {}
        model_pub_meta: Dict[str, Tuple[bool, bool, List[str], Set[str], List[str], List[str]]] = {}
        published_model_names: List[str] = []

        for m_id, dm in models_items:
            scoped_cfg = cfg.get_scoped_config(dm.artifact_id)
            model_cfgs[m_id] = scoped_cfg
            is_model_pub = bool(scope.is_model_published(dm.name) and scoped_cfg.include_models)
            pub_tables = dm.get_published_tables(scoped_cfg)
            pub_tables_set = set(pub_tables)
            raw_df_tables = (
                dm.get_dataflow_tables()
                if hasattr(dm, "get_dataflow_tables")
                else [t for t in pub_tables if getattr(dm, "table_roles", {}).get(t) not in ("CALCULATION_GROUP", "CALC_GROUP")]
            )
            df_tables = [t for t in raw_df_tables if t in pub_tables_set]
            expr_names = list(getattr(dm, "expressions", []) or [])
            has_etl = bool(df_tables or expr_names)
            is_etl_pub = bool(scope.is_etl_published() and scoped_cfg.include_etl)
            model_pub_meta[m_id] = (is_model_pub, has_etl and is_etl_pub, pub_tables, pub_tables_set, df_tables, expr_names)
            if is_model_pub or (has_etl and is_etl_pub):
                published_model_names.append(dm.name)

        model_slug_map = build_disambiguated_slug_map(published_model_names)

        # 2. Local Published Models, Tables, Measures, Functions, and ETL
        for m_id, dm in models_items:
            scoped_cfg = model_cfgs[m_id]
            self._register_model_alias(dm.name, dm.raw_name, dm.artifact_id)

            is_model_pub, is_etl_route_pub, pub_tables, pub_tables_set, df_tables, expr_names = model_pub_meta[m_id]
            safe_m = model_slug_map.get(dm.name, sanitize_filename(dm.name))
            m_base = f"models/{safe_m}"

            pub_measures = dm.get_published_measures(scoped_cfg)
            inherited_tables = getattr(dm, "inherited_tables", {}) or {}
            inherited_measures = getattr(dm, "inherited_measures", {}) or {}

            # Track blocked (excluded or unpublished) tables, measures, and functions in this model
            norm_m = _norm_simple_key(dm.name)
            if is_model_pub:
                self._published_models.add(norm_m)
                self._published_models_exact.add(dm.name)
            else:
                self._unpublished_models.add(norm_m)
                self._unpublished_models_exact.add(dm.name)

            for t_name in getattr(dm, "tables", []):
                is_inh_tbl = t_name in inherited_tables
                if not is_model_pub:
                    if not is_inh_tbl:
                        self._mark_table_blocked(dm.name, t_name)
                elif scoped_cfg.is_table_excluded(t_name):
                    self._mark_table_blocked(dm.name, t_name)

            for meas_name, tbl_name in getattr(dm, "measures", {}).items():
                is_inh_meas = meas_name in inherited_measures
                if not is_model_pub:
                    if not is_inh_meas:
                        self._mark_measure_blocked(dm.name, meas_name)
                elif scoped_cfg.is_table_excluded(tbl_name):
                    self._mark_measure_blocked(dm.name, meas_name)

            if is_model_pub:
                self.register(
                    RouteTarget(
                        canonical_path=f"{m_base}/index",
                        md_canonical_path=f"{m_base}/README",
                        entity_type="model",
                        model_or_report=dm.name,
                        entity_name=dm.name,
                    )
                )

                pub_table_names: List[str] = []
                for t_name in pub_tables:
                    if not scope.is_table_published(t_name, dm.name):
                        self._mark_table_blocked(dm.name, t_name)
                        continue
                    pub_table_names.append(t_name)
                table_slug_map = build_disambiguated_slug_map(pub_table_names)
                for t_name in pub_table_names:
                    clean_t = table_slug_map.get(t_name, sanitize_filename(t_name))
                    self.register(
                        RouteTarget(
                            canonical_path=f"{m_base}/{CANONICAL_TABLES_SUBDIR}/{clean_t}",
                            entity_type="table",
                            model_or_report=dm.name,
                            entity_name=t_name,
                        ),
                        is_native=(t_name not in inherited_tables),
                    )

                pub_measure_entries: List[Tuple[str, str]] = []
                for meas_name, tbl_name in pub_measures.items():
                    if not scope.is_measure_published(tbl_name, meas_name, dm.name):
                        self._mark_measure_blocked(dm.name, meas_name)
                        continue
                    pub_measure_entries.append((meas_name, tbl_name or "Model"))
                meas_host_slug_map, meas_slug_maps = _allocate_measure_slugs(pub_measure_entries)
                for meas_name, host_tbl in pub_measure_entries:
                    clean_t = meas_host_slug_map.get(host_tbl, sanitize_filename(host_tbl))
                    clean_meas = meas_slug_maps[host_tbl].get(meas_name, sanitize_filename(meas_name))
                    self.register(
                        RouteTarget(
                            canonical_path=f"{m_base}/{CANONICAL_MEASURES_SUBDIR}/{clean_t}/{clean_meas}",
                            entity_type="measure",
                            model_or_report=dm.name,
                            entity_name=meas_name,
                            sub_entity=host_tbl,
                        ),
                        is_native=(meas_name not in inherited_measures),
                    )

                pub_fn_names: List[str] = []
                for fn_name in getattr(dm, "functions", []):
                    if not scope.is_function_published(fn_name, dm.name):
                        self._mark_function_blocked(dm.name, fn_name)
                        continue
                    pub_fn_names.append(fn_name)
                fn_slug_map = build_disambiguated_slug_map(pub_fn_names)
                for fn_name in pub_fn_names:
                    clean_fn = fn_slug_map.get(fn_name, sanitize_filename(fn_name))
                    self.register(
                        RouteTarget(
                            canonical_path=f"{m_base}/{CANONICAL_FUNCTIONS_SUBDIR}/{clean_fn}",
                            entity_type="function",
                            model_or_report=dm.name,
                            entity_name=fn_name,
                        )
                    )
            else:
                for fn_name in getattr(dm, "functions", []):
                    self._mark_function_blocked(dm.name, fn_name)

            # ETL Routes (only when model actually has M expressions or PowerQuery tables)
            if is_etl_route_pub:
                self._published_etl_models.add(norm_m)
                self._published_etl_models_exact.add(dm.name)
                self.register(
                    RouteTarget(
                        canonical_path=f"{m_base}/{CANONICAL_EXPRESSIONS_SUBDIR}/index",
                        md_canonical_path=f"{m_base}/{CANONICAL_EXPRESSIONS_SUBDIR}/README",
                        entity_type="etl_index",
                        model_or_report=dm.name,
                        entity_name="etl_index",
                    )
                )
                seen_etl: Set[str] = set()
                pub_etl_names: List[str] = []
                for etl_name in df_tables + expr_names:
                    if etl_name in seen_etl:
                        continue
                    seen_etl.add(etl_name)
                    if not scope.is_expression_published(etl_name, dm.name):
                        self._mark_expression_blocked(dm.name, etl_name)
                        continue
                    pub_etl_names.append(etl_name)
                etl_slug_map = build_disambiguated_slug_map(pub_etl_names)
                for etl_name in pub_etl_names:
                    clean_e = etl_slug_map.get(etl_name, sanitize_filename(etl_name))
                    self.register(
                        RouteTarget(
                            canonical_path=f"{m_base}/{CANONICAL_EXPRESSIONS_SUBDIR}/{clean_e}",
                            entity_type="expression",
                            model_or_report=dm.name,
                            entity_name=etl_name,
                        )
                    )
            else:
                is_etl_pub = bool(scope.is_etl_published() and scoped_cfg.include_etl)
                if not is_etl_pub:
                    self._unpublished_etl_models.add(norm_m)
                    self._unpublished_etl_models_exact.add(dm.name)
                for etl_name in df_tables + expr_names:
                    self._mark_expression_blocked(dm.name, etl_name)

        # 3. Transitive Inheritance Resolution across Workspace Knowledge Graph + External Routes
        for m_id, dm in models_items:
            scoped_cfg = model_cfgs[m_id]
            norm_m = _norm_simple_key(dm.name)

            model_tables_by_name: Dict[str, Any] = {}
            model_measures_by_name: Dict[str, Any] = {}
            model_tables_dicts: List[Dict[str, Any]] = []
            if dm.model_obj is not None:
                raw_tbls = getattr(dm.model_obj, "tables", None) or []
                for t_obj in raw_tbls:
                    if hasattr(t_obj, "to_dict"):
                        t_d = t_obj.to_dict()
                    elif is_dataclass(t_obj):
                        t_d = asdict(t_obj)
                    elif isinstance(t_obj, dict):
                        t_d = t_obj
                    else:
                        t_d = {}
                    t_n = t_d.get("name") or getattr(t_obj, "name", None)
                    if t_n:
                        model_tables_by_name[t_n] = t_d
                        model_tables_dicts.append(t_d)
                raw_meass = getattr(dm.model_obj, "measures", None) or []
                for m_obj in raw_meass:
                    if hasattr(m_obj, "to_dict"):
                        m_d = m_obj.to_dict()
                    elif is_dataclass(m_obj):
                        m_d = asdict(m_obj)
                    elif isinstance(m_obj, dict):
                        m_d = m_obj
                    else:
                        m_d = {}
                    m_n = m_d.get("name") or getattr(m_obj, "name", None)
                    if m_n:
                        model_measures_by_name[m_n] = m_d

            # 3a. Inherited tables (3-level resolution: sourceLineageTag -> inherited_entity_name -> local name)
            for t_name, first_inh_model in (getattr(dm, "inherited_tables", {}) or {}).items():
                norm_t = _norm_table_key(t_name)
                already_published_locally = any(
                    m_k == dm.name and _norm_table_key(t_k) == norm_t
                    for (m_k, t_k) in self._tables_by_model
                )
                if scoped_cfg.is_table_excluded(t_name):
                    self._mark_table_blocked(dm.name, t_name)
                    continue

                if hasattr(scan_result, "resolve_inherited_table"):
                    origin_dm, remote_t_name, last_model_name = scan_result.resolve_inherited_table(dm, t_name)
                else:
                    origin_dm, last_model_name = self._ascend_inherited_table(scan_result, dm, t_name)
                    remote_t_name = (getattr(dm, "inherited_table_entities", {}) or {}).get(t_name) or t_name

                if origin_dm is not None:
                    norm_remote_t = _norm_table_key(remote_t_name)
                    origin_target = (
                        self._tables_by_model.get((origin_dm.name, remote_t_name))
                        or self._tables_by_model_norm.get((_norm_simple_key(origin_dm.name), norm_remote_t))
                        or self._tables_by_model.get((origin_dm.name, t_name))
                        or self._tables_by_model_norm.get((_norm_simple_key(origin_dm.name), norm_t))
                    )
                    if origin_target is not None:
                        self._upstream_table_targets[(norm_m, norm_t)] = origin_target
                        if not already_published_locally:
                            self._tables_by_model[(dm.name, t_name)] = origin_target
                            self._tables_by_model_norm[(norm_m, norm_t)] = origin_target
                    elif not already_published_locally:
                        self._mark_table_blocked(dm.name, t_name)
                else:
                    inh_model_cand = last_model_name or first_inh_model
                    is_known_ws_model = bool(
                        inh_model_cand
                        and (
                            (hasattr(scan_result, "get_model") and scan_result.get_model(inh_model_cand) is not None)
                            or self.has_model_inventory(inh_model_cand)
                            or self.is_table_blocked(inh_model_cand, remote_t_name or t_name)
                        )
                    )
                    if is_known_ws_model:
                        if not already_published_locally:
                            self._mark_table_blocked(dm.name, t_name)
                    else:
                        base_t_dict = model_tables_by_name.get(t_name)
                        t_dict = dict(base_t_dict) if isinstance(base_t_dict, dict) else {
                            "name": t_name,
                            "is_inherited": True,
                            "inherited_model_name": inh_model_cand,
                        }
                        if remote_t_name:
                            t_dict["inherited_entity_name"] = remote_t_name
                        if not t_dict.get("inherited_model_name") and inh_model_cand:
                            t_dict["inherited_model_name"] = inh_model_cand
                        ext_html = scoped_cfg.resolve_external_table_url(t_dict, ext=cfg.html_ext_suffix)
                        ext_md = scoped_cfg.resolve_external_table_url(t_dict, ext=".md")
                        if ext_html or ext_md:
                            ext_target = RouteTarget(
                                canonical_path="",
                                is_external=True,
                                external_url=ext_html or ext_md,
                                external_md_url=ext_md or ext_html,
                                entity_type="table",
                                model_or_report=t_dict.get("inherited_model_name") or dm.name,
                                entity_name=remote_t_name or t_name,
                            )
                            self._upstream_table_targets[(norm_m, norm_t)] = ext_target
                            self._register_external_model_root(
                                t_dict.get("inherited_model_name"),
                                ext_html or ext_md,
                            )
                            if not already_published_locally:
                                self._index_table_target(dm.name, t_name, ext_target, is_native=False)
                        elif not already_published_locally:
                            self._mark_table_blocked(dm.name, t_name)

            # 3b. Inherited measures (3-level resolution: sourceLineageTag -> inherited_measure_name -> local name)
            for meas_name, first_inh_model in (getattr(dm, "inherited_measures", {}) or {}).items():
                tbl_name = getattr(dm, "measures", {}).get(meas_name, "Model")
                norm_meas = _norm_measure_key(meas_name)
                already_published_locally = any(
                    m_k == dm.name and _norm_measure_key(me_k) == norm_meas
                    for (m_k, me_k) in self._measures_by_model
                )
                if scoped_cfg.is_table_excluded(tbl_name):
                    self._mark_measure_blocked(dm.name, meas_name)
                    continue

                m_dict = model_measures_by_name.get(meas_name)
                canonical_remote_m = (
                    (m_dict.get("inherited_measure_name") if isinstance(m_dict, dict) else None)
                    or (getattr(dm, "inherited_measure_names", {}) or {}).get(meas_name)
                    or meas_name
                )

                if hasattr(scan_result, "resolve_inherited_measure"):
                    origin_dm, remote_meas_name, origin_tbl, last_model_name = scan_result.resolve_inherited_measure(dm, meas_name)
                else:
                    origin_dm, origin_tbl, last_model_name = self._ascend_inherited_measure(
                        scan_result, dm, meas_name, canonical_remote_m
                    )
                    remote_meas_name = canonical_remote_m

                if origin_dm is not None:
                    norm_remote = _norm_measure_key(remote_meas_name)
                    origin_target = None
                    if origin_tbl:
                        origin_target = (
                            self._measures_by_model_table.get((origin_dm.name, origin_tbl, remote_meas_name))
                            or self._measures_by_model_table_norm.get((_norm_simple_key(origin_dm.name), _norm_table_key(origin_tbl), norm_remote))
                        )
                    if origin_target is None:
                        origin_target = (
                            self._measures_by_model.get((origin_dm.name, remote_meas_name))
                            or self._measures_by_model_norm.get((_norm_simple_key(origin_dm.name), norm_remote))
                            or self._measures_by_model.get((origin_dm.name, meas_name))
                            or self._measures_by_model_norm.get((_norm_simple_key(origin_dm.name), norm_meas))
                        )
                    if origin_target is not None:
                        self._upstream_measure_targets[(norm_m, norm_meas)] = origin_target
                        if not already_published_locally:
                            self._measures_by_model_table[(dm.name, tbl_name, meas_name)] = origin_target
                            self._measures_by_model_table_norm[(norm_m, _norm_table_key(tbl_name), norm_meas)] = origin_target
                            self._measures_by_model[(dm.name, meas_name)] = origin_target
                            self._measures_by_model_norm[(norm_m, norm_meas)] = origin_target
                    elif not already_published_locally:
                        self._mark_measure_blocked(dm.name, meas_name)
                else:
                    inh_model_cand = last_model_name or first_inh_model
                    is_known_ws_model = bool(
                        inh_model_cand
                        and (
                            (hasattr(scan_result, "get_model") and scan_result.get_model(inh_model_cand) is not None)
                            or self.has_model_inventory(inh_model_cand)
                            or self.is_measure_blocked(inh_model_cand, remote_meas_name or meas_name)
                        )
                    )
                    if is_known_ws_model:
                        if not already_published_locally:
                            self._mark_measure_blocked(dm.name, meas_name)
                    else:
                        eff_m_dict = dict(m_dict) if isinstance(m_dict, dict) else {
                            "name": meas_name,
                            "table": tbl_name,
                            "is_inherited": True,
                            "is_external_measure": True,
                            "inherited_model_name": inh_model_cand,
                        }
                        if remote_meas_name:
                            eff_m_dict["inherited_measure_name"] = remote_meas_name
                        if not eff_m_dict.get("inherited_model_name") and inh_model_cand:
                            eff_m_dict["inherited_model_name"] = inh_model_cand
                        ext_html = scoped_cfg.resolve_external_measure_url(eff_m_dict, model_tables_dicts, ext=cfg.html_ext_suffix)
                        ext_md = scoped_cfg.resolve_external_measure_url(eff_m_dict, model_tables_dicts, ext=".md")
                        if ext_html or ext_md:
                            ext_target = RouteTarget(
                                canonical_path="",
                                is_external=True,
                                external_url=ext_html or ext_md,
                                external_md_url=ext_md or ext_html,
                                entity_type="measure",
                                model_or_report=eff_m_dict.get("inherited_model_name") or dm.name,
                                entity_name=remote_meas_name or meas_name,
                                sub_entity=origin_tbl or tbl_name or "Model",
                            )
                            self._upstream_measure_targets[(norm_m, norm_meas)] = ext_target
                            self._register_external_model_root(
                                eff_m_dict.get("inherited_model_name"),
                                ext_html or ext_md,
                            )
                            if not already_published_locally:
                                self._index_measure_target(dm.name, tbl_name or "Model", meas_name, ext_target, is_native=False)
                        elif not already_published_locally:
                            self._mark_measure_blocked(dm.name, meas_name)

        # 4. Published Reports & Report Visual Pages
        reports_items = sorted(scan_result.reports.items(), key=lambda item: (item[1].name, item[0]))
        published_report_entries: List[Tuple[str, Any]] = []
        for r_id, dr in reports_items:
            scoped_cfg = cfg.get_scoped_config(dr.artifact_id)
            self._register_report_alias(dr.name, dr.raw_name, dr.artifact_id)

            if scope.is_report_published(dr.name) and scoped_cfg.include_reports:
                published_report_entries.append((r_id, dr))

        report_slug_map = build_disambiguated_slug_map([dr.name for _, dr in published_report_entries])
        for r_id, dr in published_report_entries:
            safe_r = report_slug_map.get(dr.name, sanitize_filename(dr.name))
            r_base = f"reports/{safe_r}"
            self.register(
                RouteTarget(
                    canonical_path=f"{r_base}/index",
                    md_canonical_path=f"{r_base}/README",
                    entity_type="report",
                    model_or_report=dr.name,
                    entity_name=dr.name,
                )
            )

            pub_page_names = [
                p_name for p_name in (getattr(dr, "page_names", []) or [])
                if scope.is_report_page_published(dr.name, p_name)
            ]
            page_slug_map = build_disambiguated_slug_map(pub_page_names)
            for p_name in pub_page_names:
                clean_p = page_slug_map.get(p_name, sanitize_filename(p_name))
                self.register(
                    RouteTarget(
                        canonical_path=f"{r_base}/{CANONICAL_VISUALS_SUBDIR}/{clean_p}",
                        entity_type="report_page",
                        model_or_report=dr.name,
                        entity_name=p_name,
                    )
                )

        # 5. Configured External Model Paths (for remote models referenced outside workspace)
        self._register_configured_external_models(cfg)

    def _ascend_inherited_table(
        self,
        scan_result: Any,
        start_model: Any,
        table_name: str,
    ) -> Tuple[Optional[Any], Optional[str]]:
        """Ascends transitive inherited_tables links once at build time to find the originating workspace model."""
        curr = start_model
        visited: Set[str] = {curr.artifact_id}
        last_external_name: Optional[str] = None

        while curr is not None:
            inh_map = getattr(curr, "inherited_tables", {}) or {}
            if table_name not in inh_map:
                if curr is not start_model and table_name in getattr(curr, "tables", []):
                    return curr, None
                break
            inh_model_name = inh_map.get(table_name)
            if not inh_model_name:
                break
            last_external_name = inh_model_name
            parent = scan_result.get_model(inh_model_name)
            if not parent or parent.artifact_id in visited:
                return None, last_external_name
            visited.add(parent.artifact_id)
            curr = parent

        if curr is not None and curr is not start_model and table_name in getattr(curr, "tables", []):
            return curr, None
        return None, last_external_name

    def _ascend_inherited_measure(
        self,
        scan_result: Any,
        start_model: Any,
        measure_name: str,
        remote_measure_name: Optional[str] = None,
    ) -> Tuple[Optional[Any], Optional[str], Optional[str]]:
        """Ascends transitive inherited_measures links once at build time to find the originating workspace model."""
        curr = start_model
        visited: Set[str] = {curr.artifact_id}
        last_external_name: Optional[str] = None
        target_names = [remote_measure_name, measure_name] if remote_measure_name and remote_measure_name != measure_name else [measure_name]

        while curr is not None:
            inh_map = getattr(curr, "inherited_measures", {}) or {}
            matched_key = next((n for n in target_names if n in inh_map), None)
            if not matched_key:
                if curr is not start_model:
                    meas_dict = getattr(curr, "measures", {}) or {}
                    for n in target_names:
                        if n in meas_dict:
                            return curr, meas_dict[n], None
                break
            inh_model_name = inh_map.get(matched_key)
            if not inh_model_name:
                break
            last_external_name = inh_model_name
            parent = scan_result.get_model(inh_model_name)
            if not parent or parent.artifact_id in visited:
                return None, None, last_external_name
            visited.add(parent.artifact_id)
            curr = parent

        if curr is not None and curr is not start_model:
            meas_dict = getattr(curr, "measures", {}) or {}
            for n in target_names:
                if n in meas_dict:
                    return curr, meas_dict[n], None
        return None, None, last_external_name

    def _build_from_single_artifact(
        self,
        model: Optional[Any],
        report: Optional[Any],
        scope: PublicationScope,
        cfg: DocGenConfig,
    ) -> None:
        model_dict = self._coerce_model_dict(model)
        raw_model_name = (
            model_dict.get("model_name")
            or getattr(model, "name", None)
            or cfg.project_name
            or "PBIP"
        )
        project_name = clean_project_name(
            cfg.project_name or model_dict.get("project_name") or raw_model_name
        )
        model_name = str(raw_model_name)
        self._register_model_alias(model_name, project_name)

        tables_list = model_dict.get("tables", []) or []
        measures_list = list(model_dict.get("measures", []) or [])
        if not measures_list and tables_list:
            for t in tables_list:
                t_n = t.get("name")
                for m in t.get("measures", []) or []:
                    m_copy = dict(m)
                    if not m_copy.get("table") and t_n:
                        m_copy["table"] = t_n
                    measures_list.append(m_copy)

        functions_list = model_dict.get("functions", []) or []
        expr_list = model_dict.get("expressions") or model_dict.get("shared_queries") or []

        is_model_pub = bool(scope.is_model_published(model_name) and cfg.include_models)
        is_etl_pub = bool(scope.is_etl_published() and cfg.include_etl)
        norm_m = _norm_simple_key(model_name)

        if model is not None:
            if is_model_pub:
                self._published_models.add(norm_m)
                self._published_models_exact.add(model_name)
            else:
                self._unpublished_models.add(norm_m)
                self._unpublished_models_exact.add(model_name)

            if is_model_pub:
                self.register(
                    RouteTarget(
                        canonical_path="index",
                        md_canonical_path="README",
                        entity_type="model",
                        model_or_report=model_name,
                        entity_name=model_name,
                    )
                )

            pub_tables_entries: List[Tuple[str, Dict[str, Any]]] = []
            for tbl in tables_list:
                t_name = tbl.get("name")
                if not t_name:
                    continue
                is_inh_tbl = bool(tbl.get("is_inherited") or tbl.get("source_type") == "InheritedEntity")
                if is_model_pub and cfg.is_table_published(tbl) and scope.is_table_published(t_name, model_name):
                    pub_tables_entries.append((t_name, tbl))
                elif cfg.is_table_excluded(t_name):
                    self._mark_table_blocked(model_name, t_name)
                elif is_inh_tbl:
                    ext_html = cfg.resolve_external_table_url(tbl, ext=cfg.html_ext_suffix)
                    ext_md = cfg.resolve_external_table_url(tbl, ext=".md")
                    if ext_html or ext_md:
                        ext_t_target = RouteTarget(
                            canonical_path="",
                            is_external=True,
                            external_url=ext_html or ext_md,
                            external_md_url=ext_md or ext_html,
                            entity_type="table",
                            model_or_report=tbl.get("inherited_model_name") or model_name,
                            entity_name=tbl.get("inherited_entity_name") or t_name,
                        )
                        self._upstream_table_targets[(norm_m, _norm_table_key(t_name))] = ext_t_target
                        self._register_external_model_root(
                            tbl.get("inherited_model_name"),
                            ext_html or ext_md,
                        )
                        self.register(
                            RouteTarget(
                                canonical_path="",
                                is_external=True,
                                external_url=ext_html or ext_md,
                                external_md_url=ext_md or ext_html,
                                entity_type="table",
                                model_or_report=model_name,
                                entity_name=t_name,
                            ),
                            is_native=False,
                        )
                    else:
                        self._mark_table_blocked(model_name, t_name)
                else:
                    self._mark_table_blocked(model_name, t_name)

            table_slug_map = build_disambiguated_slug_map([t_n for t_n, _ in pub_tables_entries])
            for t_name, tbl in pub_tables_entries:
                clean_t = table_slug_map.get(t_name, sanitize_filename(t_name))
                self.register(
                    RouteTarget(
                        canonical_path=f"{CANONICAL_TABLES_SUBDIR}/{clean_t}",
                        entity_type="table",
                        model_or_report=model_name,
                        entity_name=t_name,
                    ),
                    is_native=not bool(tbl.get("is_inherited")),
                )

            pub_measure_entries: List[Tuple[str, str, bool]] = []
            for meas in measures_list:
                m_name = meas.get("name")
                m_tbl = meas.get("table") or "Model"
                if not m_name:
                    continue
                is_inh_meas = bool(meas.get("is_inherited") or meas.get("is_external_measure"))
                if is_model_pub and cfg.is_measure_published(meas) and scope.is_measure_published(m_tbl, m_name, model_name):
                    pub_measure_entries.append((m_name, m_tbl, is_inh_meas))
                elif cfg.is_table_excluded(m_tbl):
                    self._mark_measure_blocked(model_name, m_name)
                elif is_inh_meas:
                    ext_html = cfg.resolve_external_measure_url(meas, tables_list, ext=cfg.html_ext_suffix)
                    ext_md = cfg.resolve_external_measure_url(meas, tables_list, ext=".md")
                    if ext_html or ext_md:
                        ext_m_target = RouteTarget(
                            canonical_path="",
                            is_external=True,
                            external_url=ext_html or ext_md,
                            external_md_url=ext_md or ext_html,
                            entity_type="measure",
                            model_or_report=meas.get("inherited_model_name") or model_name,
                            entity_name=meas.get("inherited_measure_name") or m_name,
                            sub_entity=m_tbl,
                        )
                        self._upstream_measure_targets[(norm_m, _norm_measure_key(m_name))] = ext_m_target
                        self._register_external_model_root(
                            meas.get("inherited_model_name"),
                            ext_html or ext_md,
                        )
                        self.register(
                            RouteTarget(
                                canonical_path="",
                                is_external=True,
                                external_url=ext_html or ext_md,
                                external_md_url=ext_md or ext_html,
                                entity_type="measure",
                                model_or_report=model_name,
                                entity_name=m_name,
                                sub_entity=m_tbl,
                            ),
                            is_native=False,
                        )
                    else:
                        self._mark_measure_blocked(model_name, m_name)
                else:
                    self._mark_measure_blocked(model_name, m_name)

            meas_host_slug_map, meas_slug_maps = _allocate_measure_slugs(
                (m_name, m_tbl) for m_name, m_tbl, _ in pub_measure_entries
            )
            for m_name, m_tbl, is_inh_meas in pub_measure_entries:
                clean_t = meas_host_slug_map.get(m_tbl, sanitize_filename(m_tbl))
                clean_meas = meas_slug_maps[m_tbl].get(m_name, sanitize_filename(m_name))
                self.register(
                    RouteTarget(
                        canonical_path=f"{CANONICAL_MEASURES_SUBDIR}/{clean_t}/{clean_meas}",
                        entity_type="measure",
                        model_or_report=model_name,
                        entity_name=m_name,
                        sub_entity=m_tbl,
                    ),
                    is_native=not is_inh_meas,
                )

            pub_fn_names: List[str] = []
            for fn in functions_list:
                fn_name = fn.get("name") if isinstance(fn, dict) else getattr(fn, "name", str(fn))
                if not fn_name:
                    continue
                if not is_model_pub or not scope.is_function_published(fn_name, model_name):
                    self._mark_function_blocked(model_name, fn_name)
                    continue
                pub_fn_names.append(fn_name)
            fn_slug_map = build_disambiguated_slug_map(pub_fn_names)
            for fn_name in pub_fn_names:
                clean_fn = fn_slug_map.get(fn_name, sanitize_filename(fn_name))
                self.register(
                    RouteTarget(
                        canonical_path=f"{CANONICAL_FUNCTIONS_SUBDIR}/{clean_fn}",
                        entity_type="function",
                        model_or_report=model_name,
                        entity_name=fn_name,
                    )
                )

            # ETL Routes (only if ETL enabled AND model actually has ETL items)
            dataflow_tables = [
                t for t in tables_list
                if cfg.is_table_published(t) and is_dataflow_table(t)
            ]
            seen_etl: Set[str] = set()
            etl_candidates: List[str] = []
            for tbl in dataflow_tables:
                t_n = tbl.get("name")
                if t_n and t_n not in seen_etl:
                    seen_etl.add(t_n)
                    etl_candidates.append(t_n)
            for expr in expr_list:
                q_n = (
                    expr.get("query_name") or expr.get("name")
                    if isinstance(expr, dict)
                    else (getattr(expr, "query_name", None) or getattr(expr, "name", None) or str(expr))
                )
                if q_n and q_n not in seen_etl:
                    seen_etl.add(q_n)
                    etl_candidates.append(q_n)

            if etl_candidates and is_etl_pub:
                self._published_etl_models.add(norm_m)
                self._published_etl_models_exact.add(model_name)
                self.register(
                    RouteTarget(
                        canonical_path=f"{CANONICAL_EXPRESSIONS_SUBDIR}/index",
                        md_canonical_path=f"{CANONICAL_EXPRESSIONS_SUBDIR}/README",
                        entity_type="etl_index",
                        model_or_report=model_name,
                        entity_name="etl_index",
                    )
                )
                pub_etl_names: List[str] = []
                for etl_name in etl_candidates:
                    if not scope.is_expression_published(etl_name, model_name):
                        self._mark_expression_blocked(model_name, etl_name)
                        continue
                    pub_etl_names.append(etl_name)
                etl_slug_map = build_disambiguated_slug_map(pub_etl_names)
                for etl_name in pub_etl_names:
                    clean_e = etl_slug_map.get(etl_name, sanitize_filename(etl_name))
                    self.register(
                        RouteTarget(
                            canonical_path=f"{CANONICAL_EXPRESSIONS_SUBDIR}/{clean_e}",
                            entity_type="expression",
                            model_or_report=model_name,
                            entity_name=etl_name,
                        )
                    )
            else:
                if not is_etl_pub:
                    self._unpublished_etl_models.add(norm_m)
                    self._unpublished_etl_models_exact.add(model_name)
                for etl_name in etl_candidates:
                    self._mark_expression_blocked(model_name, etl_name)

        # Single-Model Report Pages
        if report is not None:
            rep_name = (
                report.get("report_name") or report.get("name")
                if isinstance(report, dict)
                else (getattr(report, "report_name", None) or getattr(report, "name", None))
            ) or project_name
            self._register_report_alias(rep_name)
            if scope.is_report_published(rep_name) and cfg.include_reports:
                pages = report.get("pages", []) if isinstance(report, dict) else (getattr(report, "pages", None) or getattr(report, "page_names", None) or [])
                pub_page_names: List[str] = []
                for p in pages:
                    p_name = p if isinstance(p, str) else (p.get("display_name") if isinstance(p, dict) else getattr(p, "display_name", None))
                    if p_name and scope.is_report_page_published(rep_name, p_name):
                        pub_page_names.append(p_name)
                page_slug_map = build_disambiguated_slug_map(pub_page_names)
                for p_name in pub_page_names:
                    clean_p = page_slug_map.get(p_name, sanitize_filename(p_name))
                    self.register(
                        RouteTarget(
                            canonical_path=f"{CANONICAL_VISUALS_SUBDIR}/{clean_p}",
                            entity_type="report_page",
                            model_or_report=rep_name,
                            entity_name=p_name,
                        )
                    )

        self._register_configured_external_models(cfg)

    def _register_external_model_root(self, model_name: Optional[str], raw_url: Optional[str]) -> None:
        """Registers an external model root URL (ARC-028) when not already a known local/workspace model."""
        if not model_name or not raw_url:
            return
        ref_clean = str(model_name).strip()
        url_str = str(raw_url).strip()
        if not ref_clean or not url_str:
            return
        norm_ref = _norm_simple_key(ref_clean)
        if (
            self.resolve_model(ref_clean) is not None
            or norm_ref in self._published_models
            or norm_ref in self._unpublished_models
        ):
            return
        target = RouteTarget(
            canonical_path="",
            is_external=True,
            external_url=url_str,
            external_md_url=url_str,
            entity_type="model",
            model_or_report=ref_clean,
            entity_name=ref_clean,
        )
        self._register_model_alias(ref_clean)
        self._models[ref_clean] = target
        self._models_norm[norm_ref] = target

    def _register_configured_external_models(self, cfg: DocGenConfig) -> None:
        """Registers external model overview routes from config.external_doc_paths when not already local (ARC-028)."""
        ext_paths = getattr(cfg, "external_doc_paths", None) or {}
        for ref_name, raw_url in ext_paths.items():
            if not ref_name or not raw_url:
                continue
            ref_clean = str(ref_name).strip()
            if not ref_clean or self.resolve_model(ref_clean) is not None:
                continue
            url_str = str(raw_url).strip()
            target = RouteTarget(
                canonical_path="",
                is_external=True,
                external_url=url_str,
                external_md_url=url_str,
                entity_type="model",
                model_or_report=ref_clean,
                entity_name=ref_clean,
            )
            self._register_model_alias(ref_clean)
            self._models[ref_clean] = target
            self._models_norm[_norm_simple_key(ref_clean)] = target

    @staticmethod
    def _coerce_model_dict(model: Optional[Any]) -> Dict[str, Any]:
        if model is None:
            return {}
        if isinstance(model, dict):
            return model
        if hasattr(model, "to_dict"):
            return model.to_dict()
        # DiscoveredModel fallback
        tables_raw = getattr(model, "tables", None) or []
        inherited_tables = getattr(model, "inherited_tables", None) or {}
        table_roles = getattr(model, "table_roles", None) or {}
        tables = []
        for t in tables_raw:
            if isinstance(t, dict):
                tables.append(t)
            else:
                t_name = str(t)
                inh_m = inherited_tables.get(t_name)
                tables.append({
                    "name": t_name,
                    "role": table_roles.get(t_name, "DIMENSION"),
                    "is_inherited": t_name in inherited_tables,
                    "inherited_model_name": inh_m,
                    "source_type": "InheritedEntity" if t_name in inherited_tables else "PowerQuery",
                })
        measures_raw = getattr(model, "measures", None) or {}
        inherited_measures = getattr(model, "inherited_measures", None) or {}
        measures = []
        if isinstance(measures_raw, dict):
            for m_name, tbl_name in measures_raw.items():
                measures.append({
                    "name": m_name,
                    "table": tbl_name,
                    "is_inherited": m_name in inherited_measures,
                    "is_external_measure": m_name in inherited_measures,
                    "inherited_model_name": inherited_measures.get(m_name),
                })
        elif isinstance(measures_raw, list):
            measures = measures_raw
        return {
            "model_name": getattr(model, "name", None) or getattr(model, "model_name", "PBIP"),
            "tables": tables,
            "measures": measures,
            "functions": [{"name": f} if isinstance(f, str) else f for f in (getattr(model, "functions", None) or [])],
            "expressions": [{"query_name": e, "name": e} if isinstance(e, str) else e for e in (getattr(model, "expressions", None) or [])],
        }
