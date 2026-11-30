"""
PBIP Codebase Scanner & Lineage Discovery Engine.
Recursively discovers Semantic Models, Reports, and PBIP projects across an entire codebase/workspace.
Resolves report-to-dataset bindings, builds symbol indexes (tables, measures), and maps multi-artifact lineage.
Pure Vanilla Python standard library.
"""

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set, Optional, Any, Tuple, Union

from .docgen.utils import (
    clean_project_name,
    sanitize_filename,
    extract_by_connection_model_candidates,
)
from .docgen.config import DocGenConfig
from .measure_analyzer import compute_upstream_measure_refs
from .model_schema import PBIPSemanticModel, compute_upstream_models, normalize_lineage_tag
from .report_schema import PBIPReportModel


DEFAULT_IGNORED_DIRS = {
    ".git",
    ".github",
    ".vscode",
    ".vs",
    ".idea",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "temp_doc",
    "docs",
    "dist",
    "build",
    "site-packages",
    "bin",
    "obj",
}


class _CanonicalDictNode(Mapping):
    """
    Lightweight Mapping and attribute-access proxy over a canonical pre-documentation JSON dict.
    Both attribute access (`node.x`) and mapping subscript/lookup (`node["x"]`, `node.get("x")`,
    `node.items()`, `node.values()`) wrap nested dicts/lists consistently into `_CanonicalDictNode`.
    Mutations via setattr are written directly back to the underlying dict so to_dict()
    always reflects workspace lineage enrichments (e.g. target_model_slug, bound_reports_info).
    """

    def __init__(self, raw: Dict[str, Any]):
        object.__setattr__(self, "_raw", raw)

    def to_dict(self) -> Dict[str, Any]:
        return object.__getattribute__(self, "_raw")

    @staticmethod
    def _wrap(val: Any) -> Any:
        if isinstance(val, dict):
            return _CanonicalDictNode(val)
        if isinstance(val, list):
            return [
                _CanonicalDictNode._wrap(v) if isinstance(v, (dict, list)) else v
                for v in val
            ]
        return val

    def __getattr__(self, name: str) -> Any:
        raw = object.__getattribute__(self, "_raw")
        if name in raw:
            return _CanonicalDictNode._wrap(raw[name])
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        raw = object.__getattribute__(self, "_raw")
        if isinstance(value, _CanonicalDictNode):
            value = value.to_dict()
        raw[name] = value

    def __getitem__(self, key: str) -> Any:
        raw = object.__getattribute__(self, "_raw")
        return _CanonicalDictNode._wrap(raw[key])

    def __iter__(self):
        return iter(object.__getattribute__(self, "_raw"))

    def __len__(self) -> int:
        return len(object.__getattribute__(self, "_raw"))

    def __bool__(self) -> bool:
        return bool(object.__getattribute__(self, "_raw"))

    def __contains__(self, key: Any) -> bool:
        return key in object.__getattribute__(self, "_raw")

    def __repr__(self) -> str:
        raw = object.__getattribute__(self, "_raw")
        return f"_CanonicalDictNode({raw!r})"


@dataclass
class DiscoveredArtifact:
    """Base representation of a discovered artifact in a PBIP repository."""
    name: str
    path: Path
    rel_path: str
    raw_name: str


@dataclass
class DiscoveredModel(DiscoveredArtifact):
    """Represents a discovered Power BI Semantic Model."""
    model_format: str  # "TMDL", "BIM", "UNKNOWN"
    is_standalone_bim: bool = False
    definition_path: Optional[Path] = None
    bound_reports: List[str] = field(default_factory=list)  # Report artifact IDs
    tables: List[str] = field(default_factory=list)
    inherited_tables: Dict[str, Optional[str]] = field(default_factory=dict)  # table_name -> inherited_model_name
    inherited_table_entities: Dict[str, str] = field(default_factory=dict)  # local_table_name -> inherited_entity_name
    table_roles: Dict[str, str] = field(default_factory=dict)  # table_name -> role (FACT, DIM, etc.)
    table_lineage_tags: Dict[str, str] = field(default_factory=dict)  # lineage_tag_lower -> table_name
    table_source_lineage_tags: Dict[str, str] = field(default_factory=dict)  # table_name -> source_lineage_tag_lower
    table_source_lineage_tags_rev: Dict[str, str] = field(default_factory=dict)  # source_lineage_tag_lower -> table_name
    measures: Dict[str, str] = field(default_factory=dict)  # measure_name -> table_name
    inherited_measures: Dict[str, Optional[str]] = field(default_factory=dict)  # measure_name -> inherited_model_name
    inherited_measure_names: Dict[str, str] = field(default_factory=dict)  # local_measure_name -> inherited_measure_name
    measure_lineage_tags: Dict[str, Tuple[str, str]] = field(default_factory=dict)  # lineage_tag_lower -> (measure_name, table_name)
    measure_source_lineage_tags: Dict[str, str] = field(default_factory=dict)  # measure_name -> source_lineage_tag_lower
    measure_source_lineage_tags_rev: Dict[str, Tuple[str, str]] = field(default_factory=dict)  # source_lineage_tag_lower -> (measure_name, table_name)
    expressions: List[str] = field(default_factory=list)
    functions: List[str] = field(default_factory=list)
    model_obj: Optional[Union[PBIPSemanticModel, _CanonicalDictNode]] = None

    @property
    def artifact_id(self) -> str:
        return self.rel_path.replace("\\", "/")

    def get_published_tables(self, scoped_cfg: Optional[DocGenConfig] = None) -> List[str]:
        """Returns table names that are in local documentation scope (excluding auto-date/excluded and inherited unless enabled)."""
        include_inh = getattr(scoped_cfg, "include_inherited_entities", False) if scoped_cfg else False
        is_excl = scoped_cfg.is_table_excluded if (scoped_cfg and hasattr(scoped_cfg, "is_table_excluded")) else (lambda _: False)
        return [
            t for t in self.tables
            if not is_excl(t) and (include_inh or t not in self.inherited_tables)
        ]

    def get_published_measures(self, scoped_cfg: Optional[DocGenConfig] = None) -> Dict[str, str]:
        """Returns {measure_name: table_name} for measures in local documentation scope."""
        include_inh = getattr(scoped_cfg, "include_inherited_entities", False) if scoped_cfg else False
        is_excl = scoped_cfg.is_table_excluded if (scoped_cfg and hasattr(scoped_cfg, "is_table_excluded")) else (lambda _: False)
        return {
            k: tbl for k, tbl in self.measures.items()
            if not is_excl(tbl) and (include_inh or k not in self.inherited_measures)
        }

    def get_dataflow_tables(self) -> List[str]:
        """Returns tables loaded via Power Query M (excluding DAX calculated tables, calculation groups, and inherited entities)."""
        if self.model_obj and hasattr(self.model_obj, "tables"):
            return [
                t.name for t in self.model_obj.tables
                if t.name in self.tables
                and (
                    getattr(t, "source_type", "PowerQuery") == "PowerQuery"
                    or bool(getattr(getattr(t, "power_query_lineage", None), "full_m_expression", None))
                )
                and getattr(t, "source_type", "") not in ("CalculatedTable", "CalculationGroup", "InheritedEntity")
                and not getattr(t, "is_inherited", False)
                and (getattr(t, "role", None) != "CALCULATION_GROUP" and getattr(getattr(t, "role", None), "value", "") != "CALCULATION_GROUP")
                and t.name not in self.inherited_tables
            ]
        return [
            t for t in self.tables
            if self.table_roles.get(t) not in ("CALCULATION_GROUP", "CALC_GROUP")
            and t not in self.inherited_tables
        ]


@dataclass
class DiscoveredReport(DiscoveredArtifact):
    """Represents a discovered Power BI Report."""
    report_format: str  # "PBIR", "LEGACY"
    bound_model_name: Optional[str] = None
    bound_model_path: Optional[Path] = None
    bound_model_id: Optional[str] = None
    is_external_model: bool = False
    dataset_reference: Optional[Dict[str, Any]] = None
    page_names: List[str] = field(default_factory=list)
    report_obj: Optional[PBIPReportModel] = None

    @property
    def artifact_id(self) -> str:
        return self.rel_path.replace("\\", "/")


@dataclass
class DiscoveredPbip(DiscoveredArtifact):
    """Represents a discovered .pbip project file."""
    artifacts_data: List[Dict[str, Any]] = field(default_factory=list)


def populate_model_symbols_from_dict(
    model: DiscoveredModel,
    data: Dict[str, Any],
    config: Optional[DocGenConfig] = None,
) -> None:
    """Populates DiscoveredModel symbol indexes from a canonical pre-documentation JSON dict."""
    active_cfg = config if config is not None else DocGenConfig()
    scoped_cfg = active_cfg.get_scoped_config(model.artifact_id)
    model.model_obj = _CanonicalDictNode(data)

    raw_tables = [t for t in (data.get("tables") or []) if isinstance(t, dict) and t.get("name")]
    model.tables = [
        t["name"] for t in raw_tables
        if not scoped_cfg.is_table_excluded(t["name"])
    ]
    model.inherited_tables = {
        t["name"]: t.get("inherited_model_name")
        for t in raw_tables
        if (t.get("is_inherited") or t.get("source_type") == "InheritedEntity")
        and not scoped_cfg.is_table_excluded(t["name"])
    }
    model.inherited_table_entities = {
        t["name"]: (t.get("inherited_entity_name") or t["name"])
        for t in raw_tables
        if (t.get("is_inherited") or t.get("source_type") == "InheritedEntity")
        and not scoped_cfg.is_table_excluded(t["name"])
    }
    model.table_roles = {
        t["name"]: str(t.get("role") or "DIM")
        for t in raw_tables
        if not scoped_cfg.is_table_excluded(t["name"])
    }
    model.table_lineage_tags = {}
    model.table_source_lineage_tags = {}
    model.table_source_lineage_tags_rev = {}
    for t in raw_tables:
        t_name = t["name"]
        if scoped_cfg.is_table_excluded(t_name):
            continue
        lt = normalize_lineage_tag(t.get("lineage_tag") or t.get("lineageTag"))
        if lt:
            model.table_lineage_tags[lt] = t_name
        slt = normalize_lineage_tag(t.get("source_lineage_tag") or t.get("sourceLineageTag"))
        if slt:
            model.table_source_lineage_tags[t_name] = slt
            model.table_source_lineage_tags_rev[slt] = t_name

    raw_measures = [m for m in (data.get("measures") or []) if isinstance(m, dict) and m.get("name")]
    if not raw_measures:
        for t in raw_tables:
            t_name = t["name"]
            for m in (t.get("measures") or []):
                if isinstance(m, dict) and m.get("name"):
                    raw_measures.append(m if m.get("table") else {**m, "table": t_name})

    model.measures = {
        m["name"]: (m.get("table") or m.get("table_name") or "")
        for m in raw_measures
        if not scoped_cfg.is_table_excluded(m.get("table") or m.get("table_name") or "")
    }
    model.inherited_measures = {
        m["name"]: m.get("inherited_model_name")
        for m in raw_measures
        if (m.get("is_inherited") or m.get("is_external_measure"))
        and not scoped_cfg.is_table_excluded(m.get("table") or m.get("table_name") or "")
    }
    model.inherited_measure_names = {
        m["name"]: (m.get("inherited_measure_name") or m["name"])
        for m in raw_measures
        if (m.get("is_inherited") or m.get("is_external_measure"))
        and not scoped_cfg.is_table_excluded(m.get("table") or m.get("table_name") or "")
    }
    model.measure_lineage_tags = {}
    model.measure_source_lineage_tags = {}
    model.measure_source_lineage_tags_rev = {}
    for m in raw_measures:
        m_name = m["name"]
        m_tbl = m.get("table") or m.get("table_name") or ""
        if scoped_cfg.is_table_excluded(m_tbl):
            continue
        lt = normalize_lineage_tag(m.get("lineage_tag") or m.get("lineageTag"))
        if lt:
            model.measure_lineage_tags[lt] = (m_name, m_tbl)
        slt = normalize_lineage_tag(m.get("source_lineage_tag") or m.get("sourceLineageTag"))
        if slt:
            model.measure_source_lineage_tags[m_name] = slt
            model.measure_source_lineage_tags_rev[slt] = (m_name, m_tbl)

    raw_exprs = data.get("expressions") or data.get("shared_queries") or []
    model.expressions = [
        (e.get("query_name") or e.get("name") or "")
        for e in raw_exprs
        if isinstance(e, dict) and (e.get("query_name") or e.get("name"))
    ]
    model.functions = [
        f.get("name", "")
        for f in (data.get("functions") or [])
        if isinstance(f, dict) and f.get("name")
    ]


@dataclass
class WorkspaceScanResult:
    """Result of scanning a codebase for PBIP artifacts with full lineage and symbol maps."""
    root_path: Path
    models: Dict[str, DiscoveredModel] = field(default_factory=dict)     # key: artifact_id or unique name
    reports: Dict[str, DiscoveredReport] = field(default_factory=dict)   # key: artifact_id or unique name
    pbips: List[DiscoveredPbip] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @classmethod
    def from_model_dict(
        cls,
        data: Dict[str, Any],
        project_name: str,
        report_model: Optional[Any] = None,
        root_path: Optional[Path] = None,
        config: Optional[DocGenConfig] = None,
        model_obj: Optional[Any] = None,
    ) -> "WorkspaceScanResult":
        """
        Builds a synthetic single-model WorkspaceScanResult from a canonical model
        dictionary (and optional report model) using the canonical symbol extraction pipeline.
        """
        data_dict = data if isinstance(data, dict) else {}
        effective_root = root_path if root_path is not None else Path(project_name)
        model_name = data_dict.get("model_name") or project_name

        dm = DiscoveredModel(
            name=model_name,
            path=effective_root,
            rel_path=f"{model_name}.SemanticModel",
            raw_name=f"{model_name}.SemanticModel",
            model_format=str(data_dict.get("source_format") or "TMDL"),
        )
        populate_model_symbols_from_dict(dm, data_dict, config=config)
        if model_obj is not None and hasattr(model_obj, "to_dict"):
            dm.model_obj = model_obj

        synthetic_scan = cls(root_path=effective_root)
        synthetic_scan.models[dm.artifact_id] = dm

        if report_model is not None:
            rep_name = (
                getattr(report_model, "report_name", None)
                or getattr(report_model, "name", None)
                or project_name
            )
            dr = DiscoveredReport(
                name=rep_name,
                path=effective_root,
                rel_path=f"{rep_name}.Report",
                raw_name=f"{rep_name}.Report",
                report_format=str(getattr(report_model, "format", "PBIR")),
                bound_model_name=model_name,
                bound_model_id=dm.artifact_id,
                page_names=[p.display_name for p in (getattr(report_model, "pages", None) or [])],
                report_obj=report_model,
            )
            synthetic_scan.reports[dr.artifact_id] = dr
            dm.bound_reports.append(dr.artifact_id)

        return synthetic_scan

    @property
    def total_artifacts(self) -> int:
        return len(self.models) + len(self.reports)

    def is_single_artifact(self) -> bool:
        """Returns True if the scanned scope represents a single isolated artifact (e.g. 1 model or 1 model + 1 paired report)."""
        if len(self.models) == 1 and len(self.reports) == 0:
            return True
        if len(self.models) == 0 and len(self.reports) == 1:
            return True
        if len(self.models) == 1 and len(self.reports) == 1:
            m = next(iter(self.models.values()))
            r = next(iter(self.reports.values()))
            if r.bound_model_id == m.artifact_id or r.bound_model_name == m.name:
                return True
        return False

    def get_model(self, key_or_name: str) -> Optional[DiscoveredModel]:
        """Looks up a model by artifact_id, name, or raw_name."""
        if key_or_name in self.models:
            return self.models[key_or_name]
        clean_key = clean_project_name(key_or_name).lower()
        norm_key = re.sub(r'[\s_\-]+', '', key_or_name).lower()
        for m in self.models.values():
            if clean_project_name(m.name).lower() == clean_key or m.raw_name.lower() == key_or_name.lower():
                return m
            if Path(m.rel_path).name.lower() == key_or_name.lower():
                return m
            if re.sub(r'[\s_\-]+', '', m.name).lower() == norm_key:
                return m
            if re.sub(r'[\s_\-]+', '', Path(m.rel_path).stem).lower() == norm_key:
                return m
            if re.sub(r'[\s_\-]+', '', Path(m.rel_path).parent.name).lower() == norm_key:
                return m
        return None

    def get_report(self, key_or_name: str) -> Optional[DiscoveredReport]:
        """Looks up a report by artifact_id, name, or raw_name."""
        if key_or_name in self.reports:
            return self.reports[key_or_name]
        clean_key = clean_project_name(key_or_name).lower()
        norm_key = re.sub(r'[\s_\-]+', '', key_or_name).lower()
        for r in self.reports.values():
            if clean_project_name(r.name).lower() == clean_key or r.raw_name.lower() == key_or_name.lower():
                return r
            if Path(r.rel_path).name.lower() == key_or_name.lower():
                return r
            if re.sub(r'[\s_\-]+', '', r.name).lower() == norm_key:
                return r
            if re.sub(r'[\s_\-]+', '', Path(r.rel_path).stem).lower() == norm_key:
                return r
            if re.sub(r'[\s_\-]+', '', Path(r.rel_path).parent.name).lower() == norm_key:
                return r
        return None

    def get_bound_model_for_report(self, report_key_or_name: str) -> Optional[DiscoveredModel]:
        """Resolves the bound local model for a given report."""
        report = self.get_report(report_key_or_name)
        if not report:
            return None
        if report.bound_model_id and report.bound_model_id in self.models:
            return self.models[report.bound_model_id]
        if report.bound_model_name:
            return self.get_model(report.bound_model_name)
        if report.bound_model_path:
            for m in self.models.values():
                if m.path.resolve() == report.bound_model_path.resolve():
                    return m
        return None

    @staticmethod
    def _lookup_table_name_in_model(model: DiscoveredModel, candidate_name: str) -> Optional[str]:
        if not candidate_name:
            return None
        if candidate_name in model.tables:
            return candidate_name
        clean = candidate_name.strip("'\"[]").lower()
        for t in model.tables:
            if t.strip("'\"[]").lower() == clean:
                return t
        return None

    @staticmethod
    def _lookup_measure_name_in_model(model: DiscoveredModel, candidate_name: str) -> Optional[str]:
        if not candidate_name:
            return None
        if candidate_name in model.measures:
            return candidate_name
        clean = candidate_name.strip("[]'\"").lower()
        for m_k in model.measures:
            if m_k.strip("[]'\"").lower() == clean:
                return m_k
        return None

    def _ordered_candidate_models(
        self,
        visited: Set[str],
        preferred_model_name: Optional[str] = None,
    ) -> List[DiscoveredModel]:
        ordered: List[DiscoveredModel] = []
        seen: Set[str] = set()
        if preferred_model_name:
            pref = self.get_model(preferred_model_name)
            if pref and pref.artifact_id not in visited:
                ordered.append(pref)
                seen.add(pref.artifact_id)
        for m in sorted(self.models.values(), key=lambda x: (x.name.lower(), x.artifact_id)):
            if m.artifact_id not in visited and m.artifact_id not in seen:
                ordered.append(m)
                seen.add(m.artifact_id)
        return ordered

    def resolve_inherited_table_with_path(
        self,
        start_model: DiscoveredModel,
        local_table_name: str,
    ) -> Tuple[Optional[DiscoveredModel], str, Optional[str], List[str]]:
        """
        3-level cross-model identity resolution for an inherited table (ARC-026 / DEV-099):
          Level 1: GUID Match via sourceLineageTag (case-insensitive, supports A -> B -> C chains)
          Level 2: Origin Entity Name (inherited_entity_name) + inherited_model_name
          Level 3: Local Object Name fallback
        Returns (origin_model_or_None, resolved_remote_table_name, last_external_model_name, intermediate_hops).
        """
        curr: Optional[DiscoveredModel] = start_model
        curr_tbl = self._lookup_table_name_in_model(start_model, local_table_name) or local_table_name
        visited: Set[str] = {start_model.artifact_id}
        last_external_name: Optional[str] = None
        intermediate_hops: List[str] = []

        while curr is not None:
            inh_map = getattr(curr, "inherited_tables", {}) or {}
            inh_entities = getattr(curr, "inherited_table_entities", {}) or {}
            src_tags = getattr(curr, "table_source_lineage_tags", {}) or {}

            is_inh_here = curr_tbl in inh_map or curr_tbl in src_tags
            if not is_inh_here:
                if curr is not start_model:
                    matched = self._lookup_table_name_in_model(curr, curr_tbl)
                    if matched:
                        hops = [h for h in intermediate_hops if h != curr.name]
                        return curr, matched, None, hops
                break

            inh_model_name = inh_map.get(curr_tbl)
            remote_ent = inh_entities.get(curr_tbl) or curr_tbl
            src_guid = normalize_lineage_tag(src_tags.get(curr_tbl))

            # Level 1: GUID Match via sourceLineageTag
            if src_guid:
                candidates = self._ordered_candidate_models(visited, preferred_model_name=inh_model_name)
                # 1a. Native owner whose lineageTag matches src_guid
                for cand in candidates:
                    cand_tags = getattr(cand, "table_lineage_tags", {}) or {}
                    cand_inh = getattr(cand, "inherited_tables", {}) or {}
                    if src_guid in cand_tags:
                        cand_tbl = cand_tags[src_guid]
                        if cand_tbl not in cand_inh:
                            hops = [h for h in intermediate_hops if h != cand.name]
                            return cand, cand_tbl, None, hops
                # 1b. Intermediate composite model in multi-hop chain (A -> B -> C)
                next_hop: Optional[Tuple[DiscoveredModel, str]] = None
                for cand in candidates:
                    cand_tags = getattr(cand, "table_lineage_tags", {}) or {}
                    cand_src_rev = getattr(cand, "table_source_lineage_tags_rev", {}) or {}
                    if src_guid in cand_tags:
                        next_hop = (cand, cand_tags[src_guid])
                        break
                    if src_guid in cand_src_rev:
                        next_hop = (cand, cand_src_rev[src_guid])
                        break
                if next_hop is not None:
                    cand, cand_tbl = next_hop
                    visited.add(cand.artifact_id)
                    if cand.name not in intermediate_hops:
                        intermediate_hops.append(cand.name)
                    curr = cand
                    curr_tbl = cand_tbl
                    continue

            # Level 2 & 3: Origin Entity Name -> Local Object Name via inherited_model_name
            if not inh_model_name:
                break
            last_external_name = inh_model_name
            parent = self.get_model(inh_model_name)
            if not parent or parent.artifact_id in visited:
                return None, remote_ent, last_external_name, intermediate_hops

            matched_in_parent = self._lookup_table_name_in_model(parent, remote_ent)
            if not matched_in_parent and remote_ent != curr_tbl:
                matched_in_parent = self._lookup_table_name_in_model(parent, curr_tbl)

            if not matched_in_parent:
                return None, remote_ent, last_external_name, intermediate_hops

            visited.add(parent.artifact_id)
            parent_inh = getattr(parent, "inherited_tables", {}) or {}
            if matched_in_parent not in parent_inh:
                hops = [h for h in intermediate_hops if h != parent.name]
                return parent, matched_in_parent, None, hops
            if parent.name not in intermediate_hops:
                intermediate_hops.append(parent.name)
            curr = parent
            curr_tbl = matched_in_parent

        if curr is not None and curr is not start_model:
            matched = self._lookup_table_name_in_model(curr, curr_tbl)
            if matched:
                hops = [h for h in intermediate_hops if h != curr.name]
                return curr, matched, None, hops
        final_ent = (getattr(curr, "inherited_table_entities", {}) or {}).get(curr_tbl) if curr else None
        return None, final_ent or curr_tbl, last_external_name, intermediate_hops

    def resolve_inherited_table(
        self,
        start_model: DiscoveredModel,
        local_table_name: str,
    ) -> Tuple[Optional[DiscoveredModel], str, Optional[str]]:
        """
        3-level cross-model identity resolution for an inherited table (ARC-026):
          Level 1: GUID Match via sourceLineageTag (case-insensitive, supports A -> B -> C chains)
          Level 2: Origin Entity Name (inherited_entity_name) + inherited_model_name
          Level 3: Local Object Name fallback
        Returns (origin_model_or_None, resolved_remote_table_name, last_external_model_name).
        """
        origin_dm, remote_name, last_ext, _ = self.resolve_inherited_table_with_path(start_model, local_table_name)
        return origin_dm, remote_name, last_ext

    def resolve_inherited_measure_with_path(
        self,
        start_model: DiscoveredModel,
        local_measure_name: str,
    ) -> Tuple[Optional[DiscoveredModel], str, Optional[str], Optional[str], List[str]]:
        """
        3-level cross-model identity resolution for an inherited/external measure (ARC-026 / DEV-099):
          Level 1: GUID Match via sourceLineageTag (case-insensitive, supports A -> B -> C chains)
          Level 2: EXTERNALMEASURE inherited_measure_name + inherited_model_name
          Level 3: Local Object Name fallback
        Returns (origin_model_or_None, resolved_remote_measure_name, resolved_remote_table_name, last_external_model_name, intermediate_hops).
        """
        curr: Optional[DiscoveredModel] = start_model
        curr_meas = self._lookup_measure_name_in_model(start_model, local_measure_name) or local_measure_name
        visited: Set[str] = {start_model.artifact_id}
        last_external_name: Optional[str] = None
        intermediate_hops: List[str] = []

        while curr is not None:
            inh_map = getattr(curr, "inherited_measures", {}) or {}
            inh_names = getattr(curr, "inherited_measure_names", {}) or {}
            src_tags = getattr(curr, "measure_source_lineage_tags", {}) or {}
            curr_tbl = (getattr(curr, "measures", {}) or {}).get(curr_meas)
            curr_remote_tbl = (
                (getattr(curr, "inherited_table_entities", {}) or {}).get(curr_tbl)
                if curr_tbl
                else None
            ) or curr_tbl

            is_inh_here = curr_meas in inh_map or curr_meas in src_tags
            if not is_inh_here:
                if curr is not start_model:
                    matched = self._lookup_measure_name_in_model(curr, curr_meas)
                    if matched:
                        hops = [h for h in intermediate_hops if h != curr.name]
                        return curr, matched, curr.measures.get(matched), None, hops
                break

            inh_model_name = inh_map.get(curr_meas)
            remote_m_name = inh_names.get(curr_meas) or curr_meas
            src_guid = normalize_lineage_tag(src_tags.get(curr_meas))

            # Level 1: GUID Match via sourceLineageTag
            if src_guid:
                candidates = self._ordered_candidate_models(visited, preferred_model_name=inh_model_name)
                # 1a. Native owner whose lineageTag matches src_guid
                for cand in candidates:
                    cand_tags = getattr(cand, "measure_lineage_tags", {}) or {}
                    cand_inh = getattr(cand, "inherited_measures", {}) or {}
                    if src_guid in cand_tags:
                        cand_m, cand_t = cand_tags[src_guid]
                        if cand_m not in cand_inh:
                            hops = [h for h in intermediate_hops if h != cand.name]
                            return cand, cand_m, cand_t, None, hops
                # 1b. Intermediate composite model in multi-hop chain (A -> B -> C)
                next_hop: Optional[Tuple[DiscoveredModel, str]] = None
                for cand in candidates:
                    cand_tags = getattr(cand, "measure_lineage_tags", {}) or {}
                    cand_src_rev = getattr(cand, "measure_source_lineage_tags_rev", {}) or {}
                    if src_guid in cand_tags:
                        next_hop = (cand, cand_tags[src_guid][0])
                        break
                    if src_guid in cand_src_rev:
                        next_hop = (cand, cand_src_rev[src_guid][0])
                        break
                if next_hop is not None:
                    cand, cand_m = next_hop
                    visited.add(cand.artifact_id)
                    if cand.name not in intermediate_hops:
                        intermediate_hops.append(cand.name)
                    curr = cand
                    curr_meas = cand_m
                    continue

            # Level 2 & 3: inherited_measure_name -> local measure name via inherited_model_name
            if not inh_model_name:
                break
            last_external_name = inh_model_name
            parent = self.get_model(inh_model_name)
            if not parent or parent.artifact_id in visited:
                return None, remote_m_name, curr_remote_tbl, last_external_name, intermediate_hops

            matched_in_parent = self._lookup_measure_name_in_model(parent, remote_m_name)
            if not matched_in_parent and remote_m_name != curr_meas:
                matched_in_parent = self._lookup_measure_name_in_model(parent, curr_meas)

            if not matched_in_parent:
                return None, remote_m_name, curr_remote_tbl, last_external_name, intermediate_hops

            visited.add(parent.artifact_id)
            parent_inh = getattr(parent, "inherited_measures", {}) or {}
            if matched_in_parent not in parent_inh:
                hops = [h for h in intermediate_hops if h != parent.name]
                return parent, matched_in_parent, parent.measures.get(matched_in_parent), None, hops
            if parent.name not in intermediate_hops:
                intermediate_hops.append(parent.name)
            curr = parent
            curr_meas = matched_in_parent

        if curr is not None and curr is not start_model:
            matched = self._lookup_measure_name_in_model(curr, curr_meas)
            if matched:
                hops = [h for h in intermediate_hops if h != curr.name]
                return curr, matched, curr.measures.get(matched), None, hops
        final_m = (getattr(curr, "inherited_measure_names", {}) or {}).get(curr_meas) if curr else None
        final_tbl = (getattr(curr, "measures", {}) or {}).get(curr_meas) if curr else None
        if curr and final_tbl:
            final_tbl = (getattr(curr, "inherited_table_entities", {}) or {}).get(final_tbl) or final_tbl
        return None, final_m or curr_meas, final_tbl, last_external_name, intermediate_hops

    def resolve_inherited_measure(
        self,
        start_model: DiscoveredModel,
        local_measure_name: str,
    ) -> Tuple[Optional[DiscoveredModel], str, Optional[str], Optional[str]]:
        """
        3-level cross-model identity resolution for an inherited/external measure (ARC-026):
          Level 1: GUID Match via sourceLineageTag (case-insensitive, supports A -> B -> C chains)
          Level 2: EXTERNALMEASURE inherited_measure_name + inherited_model_name
          Level 3: Local Object Name fallback
        Returns (origin_model_or_None, resolved_remote_measure_name, resolved_remote_table_name, last_external_model_name).
        """
        origin_dm, remote_m, remote_t, last_ext, _ = self.resolve_inherited_measure_with_path(start_model, local_measure_name)
        return origin_dm, remote_m, remote_t, last_ext

    def find_measure(self, measure_name: str, preferred_model: Optional[str] = None) -> List[Tuple[DiscoveredModel, str]]:
        """
        Searches all models in the workspace for a measure by name.
        Returns list of (DiscoveredModel, table_name) tuples.
        Prioritizes native (non-inherited) measures over composite/inherited ones,
        using the 3-level cross-model identity hierarchy when ascending from preferred_model.
        """
        results: List[Tuple[DiscoveredModel, str]] = []
        clean_m_name = measure_name.strip("[]'\"").lower()

        if preferred_model:
            pm = self.get_model(preferred_model)
            if pm:
                for m_k, tbl in pm.measures.items():
                    if m_k.strip("[]'\"").lower() == clean_m_name:
                        is_inh_pm = (
                            (hasattr(pm, "inherited_measures") and m_k in pm.inherited_measures)
                            or (hasattr(pm, "measure_source_lineage_tags") and m_k in pm.measure_source_lineage_tags)
                        )
                        if is_inh_pm:
                            src_m, _, src_tbl, _ = self.resolve_inherited_measure(pm, m_k)
                            if src_m is not None:
                                results.append((src_m, src_tbl or tbl))
                        if (pm, tbl) not in results:
                            results.append((pm, tbl))

        native_matches = []
        inherited_matches = []
        for m_id, model in self.models.items():
            if preferred_model and (model.artifact_id == preferred_model or model.name == preferred_model):
                continue
            for m_k, tbl in model.measures.items():
                if m_k.strip("[]'\"").lower() == clean_m_name:
                    is_inh = (hasattr(model, "inherited_measures") and m_k in model.inherited_measures)
                    if is_inh:
                        inherited_matches.append((model, tbl))
                    else:
                        native_matches.append((model, tbl))

        for item in native_matches:
            if item not in results:
                results.append(item)
        for item in inherited_matches:
            if item not in results:
                results.append(item)

        return results

    def find_table(self, table_name: str, preferred_model: Optional[str] = None) -> List[DiscoveredModel]:
        """
        Searches all models in the workspace for a table by name.
        Prioritizes native (non-inherited) tables over composite/inherited ones,
        using the 3-level cross-model identity hierarchy when ascending from preferred_model.
        """
        results: List[DiscoveredModel] = []
        clean_t_name = table_name.strip("'\"[]").lower()

        if preferred_model:
            pm = self.get_model(preferred_model)
            if pm:
                for t in pm.tables:
                    if t.strip("'\"[]").lower() == clean_t_name:
                        is_inh_pm = (
                            (hasattr(pm, "inherited_tables") and t in pm.inherited_tables)
                            or (hasattr(pm, "table_source_lineage_tags") and t in pm.table_source_lineage_tags)
                        )
                        if is_inh_pm:
                            src_m, _, _ = self.resolve_inherited_table(pm, t)
                            if src_m is not None and src_m not in results:
                                results.append(src_m)
                        if pm not in results:
                            results.append(pm)
                        break

        native_matches = []
        inherited_matches = []
        for m_id, model in self.models.items():
            if preferred_model and (model.artifact_id == preferred_model or model.name == preferred_model):
                continue
            for t in model.tables:
                if t.strip("'\"[]").lower() == clean_t_name:
                    is_inh = (hasattr(model, "inherited_tables") and t in model.inherited_tables)
                    if is_inh:
                        inherited_matches.append(model)
                    else:
                        native_matches.append(model)
                    break

        for m in native_matches:
            if m not in results:
                results.append(m)
        for m in inherited_matches:
            if m not in results:
                results.append(m)

        return results

    def get_model_dependencies(self) -> Dict[str, Set[str]]:
        """
        Builds a mapping of model_id -> set of upstream model_ids that this model depends on
        (via inherited entities, external measures, upstream_models, or DirectQuery / AS partitions).
        """
        deps: Dict[str, Set[str]] = {m_id: set() for m_id in self.models}

        def _register_dep(m_id: str, model: DiscoveredModel, cand: Optional[str]) -> None:
            if not cand or cand == "—":
                return
            up = self.get_model(cand)
            if up and up.artifact_id != m_id:
                deps[m_id].add(up.artifact_id)
            elif not up and cand != m_id and cand != model.name:
                deps[m_id].add(cand)

        remote_source_types = {
            "POWERBI_SEMANTIC_MODEL",
            "ANALYSIS_SERVICES",
            "ANALYSISSERVICES",
            "POWERBI",
        }

        def _register_via_dep(m_id: str, model: DiscoveredModel, via_raw: Optional[str]) -> None:
            if not via_raw or not isinstance(via_raw, str):
                return
            for part in re.split(r"\s*(?:→|,)\s*", via_raw):
                cand = part.strip()
                if cand:
                    _register_dep(m_id, model, cand)

        for m_id, model in self.models.items():
            for t_name, inh_m in getattr(model, "inherited_tables", {}).items():
                _register_dep(m_id, model, inh_m)
            for m_name, inh_m in getattr(model, "inherited_measures", {}).items():
                _register_dep(m_id, model, inh_m)
            if model.model_obj:
                for up_item in getattr(model.model_obj, "upstream_models", []) or []:
                    up_name = (
                        up_item.get("name")
                        if isinstance(up_item, Mapping)
                        else getattr(up_item, "name", None)
                    )
                    _register_dep(m_id, model, up_name)
                    up_via = (
                        up_item.get("via_model")
                        if isinstance(up_item, Mapping)
                        else getattr(up_item, "via_model", None)
                    )
                    _register_via_dep(m_id, model, up_via)
                for ds in getattr(model.model_obj, "data_sources_summary", []) or []:
                    s_db = (
                        ds.get("target_model_name") or ds.get("database")
                        if isinstance(ds, Mapping)
                        else (getattr(ds, "target_model_name", None) or getattr(ds, "database", None))
                    )
                    s_type = ds.get("source_type") if isinstance(ds, Mapping) else getattr(ds, "source_type", None)
                    is_rem = ds.get("is_remote_model", False) if isinstance(ds, Mapping) else getattr(ds, "is_remote_model", False)
                    if s_db and s_db != "—":
                        s_type_up = str(s_type or "").upper()
                        if s_type_up in remote_source_types or is_rem or self.get_model(s_db) is not None:
                            _register_dep(m_id, model, s_db)
                for t in getattr(model.model_obj, "tables", []):
                    inh = t.get("inherited_model_name") if isinstance(t, Mapping) else getattr(t, "inherited_model_name", None)
                    _register_dep(m_id, model, inh)
                    inh_via = t.get("inherited_via_model") if isinstance(t, Mapping) else getattr(t, "inherited_via_model", None)
                    _register_via_dep(m_id, model, inh_via)
                    for s in (t.get("root_data_sources", []) if isinstance(t, Mapping) else getattr(t, "root_data_sources", [])):
                        s_db = (
                            (getattr(s, "target_model_name", None) or getattr(s, "database", None))
                            if not isinstance(s, Mapping)
                            else (s.get("target_model_name") or s.get("database"))
                        )
                        _register_dep(m_id, model, s_db)
                for meas in getattr(model.model_obj, "measures", []):
                    inh = meas.get("inherited_model_name") if isinstance(meas, Mapping) else getattr(meas, "inherited_model_name", None)
                    _register_dep(m_id, model, inh)
                    inh_via = meas.get("inherited_via_model") if isinstance(meas, Mapping) else getattr(meas, "inherited_via_model", None)
                    _register_via_dep(m_id, model, inh_via)
        return deps

    def get_downstream_reports(self, model_key: str) -> List[Dict[str, Any]]:
        """
        Returns all reports connected to this model directly or transitively
        (i.e. reports connected to semantic models that inherit from or connect to this model).
        Ordered deterministically: direct reports sorted by report name, followed by
        transitive reports sorted by report name.
        Returns list of dicts:
            {
                "report": DiscoveredReport,
                "is_direct": bool,
                "via_model": Optional[str],
            }
        """
        target = self.get_model(model_key)
        if not target:
            return []

        direct_results: List[Dict[str, Any]] = []
        transitive_results: List[Dict[str, Any]] = []
        seen_report_ids: Set[str] = set()

        # 1. Direct reports
        for r_id in target.bound_reports:
            rep = self.get_report(r_id)
            if rep and rep.artifact_id not in seen_report_ids:
                seen_report_ids.add(rep.artifact_id)
                direct_results.append({
                    "report": rep,
                    "is_direct": True,
                    "via_model": None,
                })

        # 2. Transitive reports via downstream models (multi-hop BFS: A -> B -> C -> Report)
        deps = self.get_model_dependencies()
        downstream_map: Dict[str, Set[str]] = {m_id: set() for m_id in self.models}
        for down_id, up_set in deps.items():
            for up_id in up_set:
                if up_id in downstream_map:
                    downstream_map[up_id].add(down_id)

        first_hop_ids = sorted(
            [down_id for down_id in downstream_map.get(target.artifact_id, set()) if down_id in self.models],
            key=lambda mid: (self.models[mid].name.lower(), mid),
        )
        queue: List[Tuple[str, str]] = [(down_id, self.models[down_id].name) for down_id in first_hop_ids]
        visited_models: Set[str] = {target.artifact_id}

        while queue:
            curr_id, via_name = queue.pop(0)
            if curr_id in visited_models:
                continue
            visited_models.add(curr_id)
            curr_model = self.models.get(curr_id)
            if not curr_model:
                continue

            for r_id in curr_model.bound_reports:
                rep = self.get_report(r_id)
                if rep and rep.artifact_id not in seen_report_ids:
                    seen_report_ids.add(rep.artifact_id)
                    transitive_results.append({
                        "report": rep,
                        "is_direct": False,
                        "via_model": via_name,
                    })

            next_ids = sorted(
                [nd for nd in downstream_map.get(curr_id, set()) if nd not in visited_models and nd in self.models],
                key=lambda mid: (self.models[mid].name.lower(), mid),
            )
            for next_down in next_ids:
                queue.append((next_down, via_name))

        direct_results.sort(key=lambda item: (item["report"].name.lower(), item["report"].artifact_id))
        transitive_results.sort(key=lambda item: (item["report"].name.lower(), item["report"].artifact_id))
        return direct_results + transitive_results

    def get_artifacts_by_folder(self, folder_depth: int = 1) -> Dict[str, Dict[str, Any]]:
        """
        Groups discovered models and reports by their top-level domain or project directory
        up to folder_depth (default: 1, e.g. 'finance', 'sales').
        Prevents 1-to-1 leaf folder explosion when reports reside in individual subfolders.
        Returns:
            Dict[folder_rel_path, {
                "folder_path": folder_rel_path,
                "folder_name": folder_display_name,
                "models": List[DiscoveredModel],
                "reports": List[DiscoveredReport],
                "total_count": int,
            }]
        Folders are sorted alphabetically, with root (if any) placed first.
        """
        folders: Dict[str, Dict[str, Any]] = {}

        def _get_folder_key(artifact: DiscoveredArtifact) -> str:
            parts = Path(artifact.rel_path).parts
            dir_parts = parts[:-1]
            if not dir_parts:
                return "(Root)"
            eff_depth = max(1, folder_depth)
            chosen = dir_parts[:eff_depth]
            return "/".join(chosen)

        for m in self.models.values():
            f_key = _get_folder_key(m)
            if f_key not in folders:
                folders[f_key] = {
                    "folder_path": "" if f_key == "(Root)" else f_key,
                    "folder_name": Path(self.root_path.name).name if f_key == "(Root)" else Path(f_key).name,
                    "models": [],
                    "reports": [],
                    "total_count": 0,
                }
            folders[f_key]["models"].append(m)
            folders[f_key]["total_count"] += 1

        for r in self.reports.values():
            f_key = _get_folder_key(r)
            if f_key not in folders:
                folders[f_key] = {
                    "folder_path": "" if f_key == "(Root)" else f_key,
                    "folder_name": Path(self.root_path.name).name if f_key == "(Root)" else Path(f_key).name,
                    "models": [],
                    "reports": [],
                    "total_count": 0,
                }
            folders[f_key]["reports"].append(r)
            folders[f_key]["total_count"] += 1

        for f_data in folders.values():
            f_data["models"].sort(key=lambda x: x.name)
            f_data["reports"].sort(key=lambda x: x.name)

        sorted_keys = sorted(
            folders.keys(),
            key=lambda k: (0 if k == "(Root)" else 1, k.lower())
        )
        return {k: folders[k] for k in sorted_keys}


class CodebaseScanner:
    """
    Scans a directory tree to discover all PBIP artifacts, resolve report dataset bindings,
    and index tables/measures for cross-artifact documentation navigation.
    """

    def __init__(
        self,
        root_dir: Union[str, Path],
        config: Optional[DocGenConfig] = None,
        ignored_dirs: Optional[Set[str]] = None,
    ):
        self.root_path = Path(root_dir).resolve()
        self.config = config or DocGenConfig()
        self.ignored_dirs = set(DEFAULT_IGNORED_DIRS)
        if ignored_dirs:
            self.ignored_dirs.update(ignored_dirs)

    def scan(self, populate_symbols: bool = True) -> WorkspaceScanResult:
        """
        Executes the discovery pass across the root path.
        """
        result = WorkspaceScanResult(root_path=self.root_path)

        if not self.root_path.exists():
            return result

        # Handle direct artifact target (single .SemanticModel, .Report, or model.bim given as root)
        if self._is_single_direct_target(self.root_path):
            self._process_direct_target(self.root_path, result, populate_symbols=populate_symbols)
            self._resolve_lineage(result)
            return result

        # 1. Discover file and directory artifacts recursively
        model_paths: List[Path] = []
        report_paths: List[Path] = []
        pbip_paths: List[Path] = []
        standalone_bim_paths: List[Path] = []

        for current_root, dirs, files in os.walk(str(self.root_path)):
            current_path = Path(current_root)

            # Filter out ignored directories in-place to avoid descending into them
            dirs[:] = [
                d for d in dirs
                if d.lower() not in self.ignored_dirs
                and not d.startswith(".")
                and not any(d.lower().startswith(ign) for ign in ("doc_", "temp_doc"))
            ]

            # Check if current directory is a SemanticModel or Report
            if current_path.suffix.lower() == ".semanticmodel":
                if self.config.read_models:
                    model_paths.append(current_path)
                dirs.clear()  # Do not descend inside artifact directory
                continue

            if current_path.suffix.lower() == ".report":
                if self.config.read_reports:
                    report_paths.append(current_path)
                dirs.clear()  # Do not descend inside artifact directory
                continue

            # Check for PBIP and standalone BIM files
            for file_name in files:
                f_lower = file_name.lower()
                f_path = current_path / file_name

                if f_lower.endswith(".pbip"):
                    if self.config.read_models or self.config.read_reports:
                        pbip_paths.append(f_path)
                elif f_lower == "model.bim":
                    # Only treat as standalone if not inside a .SemanticModel
                    if self.config.read_models and not any(p.suffix.lower() == ".semanticmodel" for p in f_path.parents):
                        standalone_bim_paths.append(f_path)

        # 2. Ingest Discovered Models (Ingestion Scope: read_models)
        if self.config.read_models:
            for m_path in model_paths:
                self._ingest_model_dir(m_path, result, populate_symbols=populate_symbols)

            for bim_path in standalone_bim_paths:
                self._ingest_standalone_bim(bim_path, result, populate_symbols=populate_symbols)

        # 3. Ingest Discovered Reports (Ingestion Scope: read_reports)
        if self.config.read_reports:
            for r_path in report_paths:
                self._ingest_report_dir(r_path, result, populate_symbols=populate_symbols)

        # 4. Ingest Discovered PBIP files
        if self.config.read_models or self.config.read_reports:
            for p_path in pbip_paths:
                self._ingest_pbip_file(p_path, result)

        # 5. Resolve Lineage & Bindings
        self._resolve_lineage(result)

        return result

    @staticmethod
    def _is_canonical_model_dict(data: Any) -> bool:
        """Checks whether a parsed JSON payload conforms to the canonical semantic model extract schema."""
        return isinstance(data, dict) and (
            "model_name" in data or isinstance(data.get("tables"), list)
        )

    @staticmethod
    def _read_extracted_model_json(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """
        Reads and validates a canonical semantic model JSON file once (UTF-8 with optional BOM).
        Returns (parsed_dict, error_message).
        """
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.loads(f.read())
        except Exception as exc:
            return None, f"Failed to parse JSON file '{path}': {exc}"

        if not CodebaseScanner._is_canonical_model_dict(data):
            return None, (
                f"JSON file '{path}' is not a valid canonical semantic model extract "
                f"(expected a JSON object containing 'model_name' or a 'tables' list)."
            )

        return data, None

    def _is_single_direct_target(self, path: Path) -> bool:
        """Determines if the root path itself is an individual model, extracted JSON, or report."""
        if path.is_file():
            if path.suffix.lower() in (".pbip", ".bim", ".json") or path.name.lower() in ("model.bim", "report.json"):
                return True
        elif path.is_dir():
            s = path.suffix.lower()
            if s in (".semanticmodel", ".report"):
                return True
            if (path / "model.bim").is_file():
                return True
            if (path / "definition" / "model.tmdl").is_file() or (path / "model.tmdl").is_file():
                return True
            if (
                (path / "definition.pbir").is_file()
                or (path / "report.json").is_file()
                or (path / "definition" / "definition.pbir").is_file()
                or (path / "definition" / "report.json").is_file()
            ):
                return True
        return False

    def _is_report_dir(self, path: Path) -> bool:
        """Checks whether a directory matches PBIR, PBIR-Enhanced, or Legacy report layout."""
        s = path.suffix.lower()
        return (
            s == ".report"
            or (path / "definition.pbir").is_file()
            or (path / "report.json").is_file()
            or (path / "definition" / "definition.pbir").is_file()
            or (path / "definition" / "report.json").is_file()
        )

    def _is_model_dir(self, path: Path) -> bool:
        """Checks whether a directory matches a SemanticModel (TMDL or BIM) layout."""
        s = path.suffix.lower()
        return (
            s == ".semanticmodel"
            or (path / "model.bim").is_file()
            or (path / "definition" / "model.tmdl").is_file()
            or (path / "model.tmdl").is_file()
        )

    def _process_direct_target(self, path: Path, result: WorkspaceScanResult, populate_symbols: bool):
        """Processes a single target directly provided as root, honoring Ingestion Scope toggles."""
        if path.is_file():
            suffix = path.suffix.lower()
            name_lower = path.name.lower()
            if suffix == ".pbip":
                if not self.config.read_models and not self.config.read_reports:
                    return
                self._ingest_pbip_file(path, result)
                parent = path.parent
                seen_paths: Set[Path] = set()
                pbip_entry = result.pbips[-1] if result.pbips else None
                if pbip_entry and pbip_entry.artifacts_data:
                    for art in pbip_entry.artifacts_data:
                        if not isinstance(art, dict):
                            continue
                        for art_key, art_info in art.items():
                            if not isinstance(art_info, dict) or not art_info.get("path"):
                                continue
                            art_p = (parent / art_info["path"]).resolve()
                            if not art_p.exists() or art_p in seen_paths:
                                continue
                            k_low = art_key.lower()
                            if k_low in ("semanticmodel", "dataset", "model"):
                                if self.config.read_models:
                                    if art_p.is_dir():
                                        self._ingest_model_dir(art_p, result, populate_symbols=populate_symbols)
                                        seen_paths.add(art_p)
                                    elif art_p.is_file():
                                        self._ingest_standalone_bim(art_p, result, populate_symbols=populate_symbols)
                                        seen_paths.add(art_p)
                            elif k_low == "report":
                                if self.config.read_reports and art_p.is_dir():
                                    self._ingest_report_dir(art_p, result, populate_symbols=populate_symbols)
                                    seen_paths.add(art_p)

                # Also inspect siblings of the pbip
                for child in parent.iterdir():
                    if child.resolve() in seen_paths:
                        continue
                    if child.is_dir():
                        if child.suffix.lower() == ".semanticmodel":
                            if self.config.read_models:
                                self._ingest_model_dir(child, result, populate_symbols=populate_symbols)
                        elif self._is_report_dir(child):
                            if self.config.read_reports:
                                self._ingest_report_dir(child, result, populate_symbols=populate_symbols)
                    elif child.is_file() and child.name.lower() == "model.bim":
                        if self.config.read_models:
                            self._ingest_standalone_bim(child, result, populate_symbols=populate_symbols)
            elif name_lower == "model.bim" or suffix == ".bim":
                if not self.config.read_models:
                    return
                self._ingest_standalone_bim(path, result, populate_symbols=populate_symbols)
            elif name_lower == "report.json":
                if not self.config.read_reports:
                    return
                report_dir = path.parent.parent if path.parent.name.lower() == "definition" else path.parent
                self._ingest_report_dir(report_dir, result, populate_symbols=populate_symbols)
            elif suffix == ".json":
                if not self.config.read_models:
                    return
                data, err = self._read_extracted_model_json(path)
                if err is not None:
                    result.errors.append(err)
                    return
                self._ingest_extracted_json(path, result, populate_symbols=populate_symbols, parsed_data=data)
        else:
            s = path.suffix.lower()
            if self._is_model_dir(path) and s != ".report":
                if not self.config.read_models:
                    return
                self._ingest_model_dir(path, result, populate_symbols=populate_symbols)
            elif self._is_report_dir(path):
                if not self.config.read_reports:
                    return
                self._ingest_report_dir(path, result, populate_symbols=populate_symbols)

    def _ingest_model_dir(self, model_path: Path, result: WorkspaceScanResult, populate_symbols: bool):
        raw_name = model_path.name
        clean_name = clean_project_name(model_path.stem)
        try:
            rel_path = str(model_path.relative_to(self.root_path))
        except ValueError:
            rel_path = model_path.name

        # Detect format
        model_format = "TMDL"
        def_path = model_path / "definition"
        if not def_path.exists():
            def_path = model_path

        if (model_path / "model.bim").is_file() and not (def_path / "model.tmdl").is_file():
            model_format = "BIM"

        discovered = DiscoveredModel(
            name=clean_name,
            path=model_path,
            rel_path=rel_path,
            raw_name=raw_name,
            model_format=model_format,
            is_standalone_bim=False,
            definition_path=def_path if def_path.exists() else None,
        )

        if populate_symbols:
            self._populate_model_symbols(discovered)

        # Unique key
        key = discovered.artifact_id or clean_name
        result.models[key] = discovered

    def _ingest_standalone_bim(self, bim_path: Path, result: WorkspaceScanResult, populate_symbols: bool):
        parent = bim_path.parent
        raw_name = parent.name if parent != self.root_path else bim_path.stem
        clean_name = clean_project_name(raw_name)
        try:
            rel_path = str(bim_path.relative_to(self.root_path))
        except ValueError:
            rel_path = bim_path.name

        discovered = DiscoveredModel(
            name=clean_name,
            path=bim_path,
            rel_path=rel_path,
            raw_name=raw_name,
            model_format="BIM",
            is_standalone_bim=True,
            definition_path=bim_path,
        )

        if populate_symbols:
            self._populate_model_symbols(discovered)

        key = discovered.artifact_id or clean_name
        result.models[key] = discovered

    def _ingest_extracted_json(
        self,
        json_path: Path,
        result: WorkspaceScanResult,
        populate_symbols: bool,
        parsed_data: Optional[Dict[str, Any]] = None,
    ):
        """Ingests a canonical pre-documentation JSON file produced by `pbip-doc extract`."""
        if parsed_data is None:
            data, err = self._read_extracted_model_json(json_path)
            if err is not None or data is None:
                if err:
                    result.errors.append(err)
                return
        else:
            data = parsed_data
            if not isinstance(data, dict):
                return

        raw_model_name = data.get("model_name") or data.get("project_name") or json_path.stem
        clean_name = clean_project_name(str(raw_model_name))
        raw_name = json_path.name
        try:
            rel_path = str(json_path.relative_to(self.root_path))
            if rel_path == ".":
                rel_path = json_path.name
        except ValueError:
            rel_path = json_path.name

        model_format = str(data.get("source_format") or "JSON")
        discovered = DiscoveredModel(
            name=clean_name,
            path=json_path,
            rel_path=rel_path,
            raw_name=raw_name,
            model_format=model_format,
            is_standalone_bim=False,
            definition_path=json_path,
        )

        if populate_symbols:
            self._populate_model_symbols_from_dict(discovered, data)

        key = discovered.artifact_id or clean_name
        result.models[key] = discovered

    def _populate_model_symbols_from_dict(self, model: DiscoveredModel, data: Dict[str, Any]):
        """Populates DiscoveredModel symbol indexes from a canonical pre-documentation JSON dict."""
        populate_model_symbols_from_dict(model, data, config=self.config)

    def _ingest_report_dir(self, report_path: Path, result: WorkspaceScanResult, populate_symbols: bool):
        raw_name = report_path.name
        clean_name = clean_project_name(report_path.stem)
        try:
            rel_path = str(report_path.relative_to(self.root_path))
        except ValueError:
            rel_path = report_path.name

        # Detect format
        report_format = "PBIR"
        if (report_path / "report.json").is_file() and not (report_path / "definition" / "pages").exists():
            report_format = "LEGACY"

        # Check definition.pbir for datasetReference
        ds_ref, bound_model_name, is_external = self._inspect_pbir(report_path)

        discovered = DiscoveredReport(
            name=clean_name,
            path=report_path,
            rel_path=rel_path,
            raw_name=raw_name,
            report_format=report_format,
            bound_model_name=bound_model_name,
            is_external_model=is_external,
            dataset_reference=ds_ref,
        )

        if populate_symbols:
            self._populate_report_symbols(discovered)

        key = discovered.artifact_id or clean_name
        result.reports[key] = discovered

    def _ingest_pbip_file(self, pbip_path: Path, result: WorkspaceScanResult):
        raw_name = pbip_path.name
        clean_name = clean_project_name(pbip_path.stem)
        try:
            rel_path = str(pbip_path.relative_to(self.root_path))
        except ValueError:
            rel_path = pbip_path.name

        artifacts_data: List[Dict[str, Any]] = []
        try:
            with open(pbip_path, "r", encoding="utf-8") as f:
                content = json.load(f)
            if isinstance(content, dict) and "artifacts" in content:
                artifacts_data = content["artifacts"]
        except Exception:
            pass

        discovered = DiscoveredPbip(
            name=clean_name,
            path=pbip_path,
            rel_path=rel_path,
            raw_name=raw_name,
            artifacts_data=artifacts_data,
        )
        result.pbips.append(discovered)

    def _inspect_pbir(self, report_dir: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str], bool]:
        """Inspects definition.pbir to extract datasetReference."""
        candidates = [
            report_dir / "definition.pbir",
            report_dir / "definition" / "definition.pbir",
            report_dir.parent / f"{report_dir.stem}.pbir",
        ]
        pbir_file = next((c for c in candidates if c.is_file()), None)
        if not pbir_file:
            return None, None, False

        try:
            with open(pbir_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            ds_ref = data.get("datasetReference")
            if not isinstance(ds_ref, dict):
                return None, None, False

            by_path = ds_ref.get("byPath")
            if isinstance(by_path, dict) and "path" in by_path:
                rel = by_path["path"]
                stem = Path(rel).stem or Path(rel).name
                return ds_ref, clean_project_name(stem), False

            by_conn = ds_ref.get("byConnection")
            if isinstance(by_conn, dict):
                candidates = extract_by_connection_model_candidates(by_conn)
                if candidates:
                    return ds_ref, clean_project_name(candidates[0]), True
                return ds_ref, "Remote Semantic Model", True

            return ds_ref, None, False
        except Exception:
            return None, None, False

    def _populate_model_symbols(self, model: DiscoveredModel):
        """Extracts tables, measures, functions, and expressions into model index."""
        scoped_cfg = self.config.get_scoped_config(model.artifact_id)
        try:
            from .parser import PBIPParser
            parser = PBIPParser(config=scoped_cfg)
            parsed_model = parser.parse(str(model.path), config=scoped_cfg)
            model.model_obj = parsed_model
            model.tables = [t.name for t in parsed_model.tables if not scoped_cfg.is_table_excluded(t.name)]
            model.inherited_tables = {
                t.name: getattr(t, "inherited_model_name", None)
                for t in parsed_model.tables
                if (getattr(t, "is_inherited", False) or getattr(t, "source_type", "") == "InheritedEntity")
                and not scoped_cfg.is_table_excluded(t.name)
            }
            model.inherited_table_entities = {
                t.name: (getattr(t, "inherited_entity_name", None) or t.name)
                for t in parsed_model.tables
                if (getattr(t, "is_inherited", False) or getattr(t, "source_type", "") == "InheritedEntity")
                and not scoped_cfg.is_table_excluded(t.name)
            }
            model.table_roles = {
                t.name: (t.role.value if hasattr(t.role, "value") else str(t.role))
                for t in parsed_model.tables
                if not scoped_cfg.is_table_excluded(t.name)
            }
            model.table_lineage_tags = {}
            model.table_source_lineage_tags = {}
            model.table_source_lineage_tags_rev = {}
            for t in parsed_model.tables:
                if scoped_cfg.is_table_excluded(t.name):
                    continue
                lt = normalize_lineage_tag(getattr(t, "lineage_tag", None))
                if lt:
                    model.table_lineage_tags[lt] = t.name
                slt = normalize_lineage_tag(getattr(t, "source_lineage_tag", None))
                if slt:
                    model.table_source_lineage_tags[t.name] = slt
                    model.table_source_lineage_tags_rev[slt] = t.name
            model.measures = {
                m.name: (m.table if hasattr(m, 'table') else getattr(m, 'table_name', ''))
                for m in parsed_model.measures
                if not scoped_cfg.is_table_excluded(getattr(m, 'table', getattr(m, 'table_name', '')))
            }
            model.inherited_measures = {
                m.name: getattr(m, "inherited_model_name", None)
                for m in parsed_model.measures
                if (getattr(m, "is_inherited", False) or getattr(m, "is_external_measure", False))
                and not scoped_cfg.is_table_excluded(getattr(m, 'table', getattr(m, 'table_name', '')))
            }
            model.inherited_measure_names = {
                m.name: (getattr(m, "inherited_measure_name", None) or m.name)
                for m in parsed_model.measures
                if (getattr(m, "is_inherited", False) or getattr(m, "is_external_measure", False))
                and not scoped_cfg.is_table_excluded(getattr(m, 'table', getattr(m, 'table_name', '')))
            }
            model.measure_lineage_tags = {}
            model.measure_source_lineage_tags = {}
            model.measure_source_lineage_tags_rev = {}
            for m in parsed_model.measures:
                m_tbl = m.table if hasattr(m, 'table') else getattr(m, 'table_name', '')
                if scoped_cfg.is_table_excluded(m_tbl):
                    continue
                lt = normalize_lineage_tag(getattr(m, "lineage_tag", None))
                if lt:
                    model.measure_lineage_tags[lt] = (m.name, m_tbl)
                slt = normalize_lineage_tag(getattr(m, "source_lineage_tag", None))
                if slt:
                    model.measure_source_lineage_tags[m.name] = slt
                    model.measure_source_lineage_tags_rev[slt] = (m.name, m_tbl)
            model.expressions = [
                getattr(e, 'name', getattr(e, 'query_name', ''))
                for e in parsed_model.expressions
            ]
            model.functions = [getattr(f, 'name', '') for f in parsed_model.functions]
        except Exception:
            # Fallback to lightweight filesystem inspection if full parse fails
            if model.model_format == "TMDL":
                tables_dir = (model.definition_path or model.path) / "tables"
                if tables_dir.is_dir():
                    model.tables = [
                        f.stem for f in tables_dir.glob("*.tmdl")
                        if not scoped_cfg.is_table_excluded(f.stem)
                    ]
            elif model.path.is_file() and model.path.suffix.lower() == ".bim":
                try:
                    with open(model.path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    m = data.get("model", {})
                    model.tables = [
                        t.get("name") for t in m.get("tables", [])
                        if t.get("name") and not scoped_cfg.is_table_excluded(t.get("name"))
                    ]
                except Exception:
                    pass

    def _populate_report_symbols(self, report: DiscoveredReport):
        """Extracts report page names and optionally parses presentation model."""
        try:
            from .report_parser import ReportParser
            parser = ReportParser()
            parsed_report = parser.parse(str(report.path))
            report.report_obj = parsed_report
            report.page_names = [p.display_name for p in parsed_report.pages]
        except Exception:
            # Fallback: inspect pages directory in PBIR
            pages_dir = report.path / "definition" / "pages"
            if pages_dir.is_dir():
                for p_dir in pages_dir.iterdir():
                    if p_dir.is_dir() and (p_dir / "page.json").is_file():
                        try:
                            with open(p_dir / "page.json", "r", encoding="utf-8") as f:
                                pj = json.load(f)
                            report.page_names.append(pj.get("displayName", p_dir.name))
                        except Exception:
                            report.page_names.append(p_dir.name)

    def _resolve_lineage(self, result: WorkspaceScanResult):
        """Resolves report-to-model bindings and cross-references."""
        # 1. Match Reports via datasetReference
        for report in result.reports.values():
            resolved_model: Optional[DiscoveredModel] = None

            if report.dataset_reference:
                by_path = report.dataset_reference.get("byPath")
                if isinstance(by_path, dict) and "path" in by_path:
                    raw_rel = by_path["path"]
                    # Try resolving relative path from report dir
                    target_path = (report.path / raw_rel).resolve()
                    for m in result.models.values():
                        if m.path.resolve() == target_path:
                            resolved_model = m
                            break

                    # Fallback: check matching stem / name or canonical workspace lookup
                    if not resolved_model:
                        stem = clean_project_name(Path(raw_rel).stem)
                        for m in result.models.values():
                            if clean_project_name(m.name).lower() == stem.lower() or m.raw_name.lower() == Path(raw_rel).name.lower():
                                resolved_model = m
                                break
                        if not resolved_model and stem:
                            resolved_model = result.get_model(stem)

                # Fallback for byConnection (Live Connection / Thin Report):
                # try Initial Catalog first, then pbiModelDatabaseName against local workspace models
                if not resolved_model:
                    by_conn = report.dataset_reference.get("byConnection")
                    if isinstance(by_conn, dict):
                        for cand in extract_by_connection_model_candidates(by_conn):
                            if cand and cand != "Remote Semantic Model":
                                resolved_model = result.get_model(cand)
                                if resolved_model:
                                    break

            # 1b. Canonical lookup via report.bound_model_name if still unresolved
            if not resolved_model and report.bound_model_name and report.bound_model_name != "Remote Semantic Model":
                resolved_model = result.get_model(report.bound_model_name)

            # 2. Sibling / PBIP matching if still unresolved
            if not resolved_model:
                # Check if there is a model in the same parent directory with matching name
                for m in result.models.values():
                    if m.path.parent == report.path.parent:
                        if clean_project_name(m.name).lower() == clean_project_name(report.name).lower():
                            resolved_model = m
                            break

            # 3. Apply resolved binding
            if resolved_model:
                report.bound_model_name = resolved_model.name
                report.bound_model_path = resolved_model.path
                report.bound_model_id = resolved_model.artifact_id
                report.is_external_model = False
                if report.artifact_id not in resolved_model.bound_reports:
                    resolved_model.bound_reports.append(report.artifact_id)
                if resolved_model.model_obj:
                    resolved_model.model_obj.bound_reports_count = len(resolved_model.bound_reports)
            else:
                if report.bound_model_name:
                    # Model not present in local workspace
                    report.is_external_model = True

        # 4. Inject cross-model workspace linkability into pre-documentation model objects
        # Phase 4a: Pre-resolve all multi-hop table/measure chains before mutating symbol maps
        # so multi-hop traversal (e.g. D -> C -> B -> A) is 100% independent of model iteration order.
        _PLACEHOLDER_MODELS = ("Remote Semantic Model", "Remote Model")
        pre_resolved_tables: Dict[Tuple[str, str], Tuple[Optional[DiscoveredModel], str, List[str]]] = {}
        pre_resolved_measures: Dict[Tuple[str, str], Tuple[Optional[DiscoveredModel], str, List[str]]] = {}
        for model in result.models.values():
            if not model.model_obj:
                continue
            for t in getattr(model.model_obj, "tables", []):
                is_inh_t = bool(
                    getattr(t, "is_inherited", False)
                    or getattr(t, "source_type", "") == "InheritedEntity"
                    or getattr(t, "inherited_model_name", None)
                )
                if is_inh_t:
                    origin_dm, origin_t_name, _, hops = result.resolve_inherited_table_with_path(model, t.name)
                    pre_resolved_tables[(model.artifact_id, t.name)] = (origin_dm, origin_t_name, hops)
            for m in getattr(model.model_obj, "measures", []):
                is_inh_m = bool(
                    getattr(m, "is_inherited", False)
                    or getattr(m, "is_external_measure", False)
                    or getattr(m, "inherited_model_name", None)
                )
                if is_inh_m:
                    origin_dm, origin_m_name, _, _, hops = result.resolve_inherited_measure_with_path(model, m.name)
                    pre_resolved_measures[(model.artifact_id, m.name)] = (origin_dm, origin_m_name, hops)

        # Phase 4b: Apply resolved workspace links, deepest owner, intermediate via_model, and upstream summaries
        for model in result.models.values():
            if not model.model_obj:
                continue

            def _resolve_source_workspace_link(src_obj: Any, allow_db_match: bool = False) -> None:
                if src_obj is None:
                    return
                is_rem = bool(getattr(src_obj, "is_remote_model", False))
                cand_name = getattr(src_obj, "target_model_name", None) or getattr(src_obj, "database", None)
                if not cand_name or cand_name == "—":
                    return
                if not is_rem and not allow_db_match:
                    return
                target_dm = result.get_model(cand_name)
                if target_dm:
                    src_obj.is_in_workspace = True
                    src_obj.target_model_slug = sanitize_filename(target_dm.name)
                    src_obj.is_remote_model = True
                    if not getattr(src_obj, "target_model_name", None):
                        src_obj.target_model_name = target_dm.name
                elif is_rem and not getattr(src_obj, "target_model_name", None):
                    src_obj.target_model_name = cand_name

            def _compute_via_model(
                origin_dm: DiscoveredModel,
                hops: List[str],
                prev_inh: Optional[str],
            ) -> Optional[str]:
                clean_hops = [h for h in hops if h and h != origin_dm.name and h != model.name]
                if clean_hops:
                    return " \u2192 ".join(clean_hops)
                if prev_inh and prev_inh not in _PLACEHOLDER_MODELS and prev_inh != origin_dm.name:
                    prev_dm = result.get_model(prev_inh)
                    if prev_dm is not None and prev_dm.name != origin_dm.name and prev_dm.name != model.name:
                        return prev_dm.name
                return None

            for up in getattr(model.model_obj, "upstream_models", []) or []:
                up_name = up.get("name") if isinstance(up, Mapping) else getattr(up, "name", None)
                if not up_name:
                    continue
                target_dm = result.get_model(up_name)
                if target_dm:
                    if isinstance(up, dict):
                        up["is_in_workspace"] = True
                        up["target_model_slug"] = sanitize_filename(target_dm.name)
                    else:
                        up.is_in_workspace = True
                        up.target_model_slug = sanitize_filename(target_dm.name)
            for src in getattr(model.model_obj, "data_sources_summary", []):
                _resolve_source_workspace_link(src, allow_db_match=True)
            for expr in getattr(model.model_obj, "expressions", []) or []:
                for src in getattr(expr, "root_sources", []) or []:
                    _resolve_source_workspace_link(src)
            for expr in getattr(model.model_obj, "shared_queries", []) or []:
                for src in getattr(expr, "root_sources", []) or []:
                    _resolve_source_workspace_link(src)
            recompute_upstreams = False
            for t in getattr(model.model_obj, "tables", []):
                key_t = (model.artifact_id, t.name)
                if key_t in pre_resolved_tables:
                    origin_dm, origin_t_name, hops = pre_resolved_tables[key_t]
                    prev_inh = getattr(t, "inherited_model_name", None)
                    if origin_dm is not None:
                        t.target_model_slug = sanitize_filename(origin_dm.name)
                        if prev_inh != origin_dm.name:
                            recompute_upstreams = True
                        t.inherited_model_name = origin_dm.name
                        via_val = _compute_via_model(origin_dm, hops, prev_inh)
                        if getattr(t, "inherited_via_model", None) != via_val:
                            recompute_upstreams = True
                        t.inherited_via_model = via_val
                        if origin_t_name:
                            t.inherited_entity_name = origin_t_name
                            model.inherited_table_entities[t.name] = origin_t_name
                        model.inherited_tables[t.name] = origin_dm.name
                    elif prev_inh:
                        target_dm = result.get_model(prev_inh)
                        if target_dm:
                            t.target_model_slug = sanitize_filename(target_dm.name)
                for src in getattr(t, "root_data_sources", []) or []:
                    _resolve_source_workspace_link(src)
                pq_lin = getattr(t, "power_query_lineage", None)
                if pq_lin is not None:
                    for src in getattr(pq_lin, "root_sources", []) or []:
                        _resolve_source_workspace_link(src)
            for m in getattr(model.model_obj, "measures", []):
                key_m = (model.artifact_id, m.name)
                if key_m in pre_resolved_measures:
                    origin_dm, origin_m_name, hops = pre_resolved_measures[key_m]
                    prev_inh = getattr(m, "inherited_model_name", None)
                    if origin_dm is not None:
                        m.target_model_slug = sanitize_filename(origin_dm.name)
                        if prev_inh != origin_dm.name:
                            recompute_upstreams = True
                        m.inherited_model_name = origin_dm.name
                        via_val = _compute_via_model(origin_dm, hops, prev_inh)
                        if getattr(m, "inherited_via_model", None) != via_val:
                            recompute_upstreams = True
                        m.inherited_via_model = via_val
                        if origin_m_name:
                            m.inherited_measure_name = origin_m_name
                            model.inherited_measure_names[m.name] = origin_m_name
                        model.inherited_measures[m.name] = origin_dm.name
                    elif prev_inh:
                        target_dm = result.get_model(prev_inh)
                        if target_dm:
                            m.target_model_slug = sanitize_filename(target_dm.name)

            if recompute_upstreams:
                new_ups = compute_upstream_models(
                    getattr(model.model_obj, "tables", []) or [],
                    getattr(model.model_obj, "measures", []) or [],
                )
                for up in new_ups:
                    target_dm = result.get_model(up.name)
                    if target_dm:
                        up.is_in_workspace = True
                        up.target_model_slug = sanitize_filename(target_dm.name)
                if isinstance(model.model_obj, _CanonicalDictNode):
                    model.model_obj.upstream_models = [u.to_dict() for u in new_ups]
                else:
                    model.model_obj.upstream_models = new_ups

            compute_upstream_measure_refs(
                getattr(model.model_obj, "tables", []) or [],
                getattr(model.model_obj, "measures", []) or [],
            )
