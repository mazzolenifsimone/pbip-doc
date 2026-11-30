"""
Utility functions for markdown formatting and YAML frontmatter serialization.
100% Vanilla Python standard library.
"""

import hashlib
import re
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from ..model_schema import (
    PBI_ENDPOINT_MARKERS,
    STORAGE_MODE_DISPLAY_MAP,
    extract_external_measure_metadata,
    extract_inherited_model_from_source,
)


def sanitize_filename(name: str) -> str:
    """
    Cleans output file names and reference links by replacing characters
    prohibited in filesystem paths (\\, /, :, *, ?, ", <, >, |, brackets, quotes, spaces, control chars)
    with the '_' character.
    """
    if not name:
        return "unnamed"
    # Replace prohibited path characters and characters unsafe in paths/links with '_'
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f\t\r\n\[\]\'#%&`]', '_', name)
    cleaned = re.sub(r'[^\w\-\.]', '_', cleaned)
    # Collapse consecutive underscores into a single underscore
    cleaned = re.sub(r'_+', '_', cleaned)
    # Strip trailing dots, spaces, and orphan underscores (e.g. from trailing '%' or '#')
    cleaned = cleaned.rstrip('. _')
    return cleaned or "unnamed"


def build_disambiguated_slug_map(names: Iterable[str]) -> Dict[str, str]:
    """
    Maps each distinct raw name to a deterministic, filesystem-safe slug.
    When two or more distinct raw names collide case-insensitively after
    `sanitize_filename(raw)` (`clean.lower()`), ALL colliding entries receive
    a deterministic 6-char SHA-256 suffix of the raw name (`f"{clean}_{hash6}"`).
    Non-colliding entries retain `sanitize_filename(raw)` unchanged.
    """
    distinct_raws: List[str] = []
    seen_raws: Set[str] = set()
    for raw in names:
        if raw is None:
            continue
        raw_str = str(raw)
        if raw_str not in seen_raws:
            seen_raws.add(raw_str)
            distinct_raws.append(raw_str)

    groups: Dict[str, List[Tuple[str, str]]] = {}
    for raw_str in distinct_raws:
        clean = sanitize_filename(raw_str)
        groups.setdefault(clean.lower(), []).append((raw_str, clean))

    slug_map: Dict[str, str] = {}
    for entries in groups.values():
        if len(entries) == 1:
            raw_str, clean = entries[0]
            slug_map[raw_str] = clean
        else:
            for raw_str, clean in entries:
                digest = hashlib.sha256(raw_str.encode("utf-8")).hexdigest()[:6]
                slug_map[raw_str] = f"{clean}_{digest}"
    return slug_map


def strip_workspace_route_prefix(canonical_path: str) -> str:
    """Strips leading 'models/<slug>/' or 'reports/<slug>/' from a workspace canonical_path."""
    clean = (canonical_path or "").replace("\\", "/").lstrip("/")
    parts = clean.split("/")
    if len(parts) >= 3 and parts[0] in ("models", "reports"):
        return "/".join(parts[2:])
    return clean


def resolve_manifest_entity_target(
    route_manifest: Optional[Any],
    entity_type: str,
    entity_name: str,
    *,
    table_name: Optional[str] = None,
    preferred_model: Optional[str] = None,
    report_name: Optional[str] = None,
) -> Optional[Any]:
    """
    Queries `route_manifest` via its public resolve_* API for a local published RouteTarget.
    Returns None if not found, external, or belonging to a different model in workspace mode.
    """
    if route_manifest is None or not entity_name:
        return None

    target: Optional[Any] = None
    if entity_type == "table" and hasattr(route_manifest, "resolve_table"):
        target = route_manifest.resolve_table(entity_name, preferred_model=preferred_model)
    elif entity_type == "measure" and hasattr(route_manifest, "resolve_measure"):
        target = route_manifest.resolve_measure(
            entity_name,
            table_name=table_name,
            preferred_model=preferred_model,
        )
    elif entity_type == "function" and hasattr(route_manifest, "resolve_function"):
        target = route_manifest.resolve_function(entity_name, preferred_model=preferred_model)
    elif entity_type == "expression" and hasattr(route_manifest, "resolve_expression"):
        target = route_manifest.resolve_expression(entity_name, preferred_model=preferred_model)
    elif entity_type == "report_page" and hasattr(route_manifest, "resolve_report_page"):
        target = route_manifest.resolve_report_page(report_name or "", entity_name)

    if target is None or getattr(target, "is_external", False) or not getattr(target, "canonical_path", None):
        return None

    is_ws = bool(
        hasattr(route_manifest, "is_workspace_manifest")
        and route_manifest.is_workspace_manifest()
    )
    if is_ws and preferred_model and entity_type in ("table", "measure", "function", "expression"):
        canon_pref = (
            route_manifest.canonicalize_model_name(preferred_model)
            if hasattr(route_manifest, "canonicalize_model_name")
            else preferred_model
        ) or preferred_model
        owner = getattr(target, "model_or_report", None) or ""
        if owner and canon_pref:
            is_exact_known = bool(
                hasattr(route_manifest, "is_known_exact_model")
                and route_manifest.is_known_exact_model(canon_pref)
            )
            if is_exact_known:
                if owner != canon_pref:
                    return None
            elif owner.strip().lower() != str(canon_pref).strip().lower():
                return None

    return target


def resolve_manifest_rel_doc_path(
    route_manifest: Optional[Any],
    entity_type: str,
    entity_name: str,
    *,
    table_name: Optional[str] = None,
    preferred_model: Optional[str] = None,
    report_name: Optional[str] = None,
    is_html: bool = False,
    html_extension: str = ".html",
    strip_workspace: bool = True,
) -> Optional[str]:
    """
    Resolves the exact relative document path (including extension) from `route_manifest`
    for writing to disk and aligning builder `rel_doc_path` values.
    """
    target = resolve_manifest_entity_target(
        route_manifest,
        entity_type,
        entity_name,
        table_name=table_name,
        preferred_model=preferred_model,
        report_name=report_name,
    )
    if target is None:
        return None
    raw_stem = (
        getattr(target, "canonical_path", "")
        if is_html
        else (getattr(target, "md_canonical_path", None) or getattr(target, "canonical_path", ""))
    )
    stem = strip_workspace_route_prefix(raw_stem) if strip_workspace else raw_stem.replace("\\", "/").lstrip("/")
    if not stem:
        return None
    if is_html:
        clean_ext = (html_extension or ".html").strip()
        ext = clean_ext if clean_ext.startswith(".") else f".{clean_ext}"
        if ext == ".":
            ext = ".html"
    else:
        ext = ".md"
    return f"{stem}{ext}"


def resolve_manifest_entity_slug(
    route_manifest: Optional[Any],
    entity_type: str,
    entity_name: str,
    *,
    table_name: Optional[str] = None,
    preferred_model: Optional[str] = None,
    report_name: Optional[str] = None,
) -> Optional[str]:
    """Extracts the disambiguated final path stem (slug) from `route_manifest` for an entity."""
    target = resolve_manifest_entity_target(
        route_manifest,
        entity_type,
        entity_name,
        table_name=table_name,
        preferred_model=preferred_model,
        report_name=report_name,
    )
    if target is None:
        return None
    cpath = (getattr(target, "canonical_path", "") or "").replace("\\", "/").rstrip("/")
    if not cpath:
        return None
    return cpath.rsplit("/", 1)[-1]


def resolve_report_page_slug(
    route_manifest: Optional[Any],
    page_name: str,
    *report_candidates: Optional[str],
) -> str:
    """
    Resolves the disambiguated report page stem from `route_manifest`, trying
    ordered report name candidates and falling back to `sanitize_filename(page_name)`.
    """
    if route_manifest is not None and page_name:
        tried: Set[str] = set()
        for rep_cand in list(report_candidates) + [""]:
            key = rep_cand or ""
            if key in tried:
                continue
            tried.add(key)
            slug = resolve_manifest_entity_slug(
                route_manifest,
                "report_page",
                page_name,
                report_name=key,
            )
            if slug:
                return slug
    return sanitize_filename(page_name)


def join_doc_path(base: str, *parts: str) -> str:
    """
    Joins a base URL or file path with one or more path components using forward slashes.
    Preserves http://, https://, file://, Windows drive letters (C:/), and UNC paths (//server/share).
    Avoids duplicate slashes and normalizes paths for Markdown link compatibility.
    """
    if not base:
        sub_parts = [str(p).strip("/\\").replace("\\", "/") for p in parts if str(p).strip("/\\")]
        return "/".join(sub_parts)

    is_network = base.startswith("\\\\") or base.startswith("//")
    clean_base = base.replace("\\", "/").rstrip("/")
    if is_network and not clean_base.startswith("//"):
        clean_base = "/" + clean_base

    sub_parts = [str(p).strip("/\\").replace("\\", "/") for p in parts if str(p).strip("/\\")]
    if not sub_parts:
        return clean_base
    return clean_base + "/" + "/".join(sub_parts)


def clean_project_name(name: Any) -> str:
    """
    Normalizes a PBIP project name by stripping technical suffixes
    such as .SemanticModel, .Report, or .pbip.
    """
    if not name:
        return "PBIP"
    clean = str(name).strip()
    for suffix in [".SemanticModel", ".semanticmodel", ".Report", ".report", ".pbip", ".PBIP"]:
        if clean.endswith(suffix):
            clean = clean[:-len(suffix)]
    return clean or "PBIP"


def resolve_model_index_url(config: Optional[Any], project_name: str, current_rel_dir: str = "") -> str:
    """
    Builds the relative (or base_doc_url-prefixed) Markdown URL pointing back
    to the semantic model's master catalog file from `current_rel_dir`.
    """
    index_file = "README.md"
    if config is not None and getattr(config, "base_doc_url", None):
        return join_doc_path(config.base_doc_url, index_file)
    clean_dir = (current_rel_dir or "").strip("/\\").replace("\\", "/")
    if not clean_dir:
        return index_file
    depth = len([seg for seg in clean_dir.split("/") if seg])
    return ("../" * depth) + index_file


def resolve_bound_reports_count(
    model_data: Any,
    bound_reports_info: Optional[List[Dict[str, Any]]] = None,
    report_model: Optional[Any] = None,
) -> int:
    """
    Resolves the bound reports count for a semantic model across Workspace Mode
    (explicit bound_reports_count / bound_reports_info) and Single-Model Mode
    (associated report_model when PBIPSemanticModel.to_dict() defaults bound_reports_count to 0).
    """
    raw_cnt = (
        model_data.get("bound_reports_count")
        if isinstance(model_data, dict)
        else getattr(model_data, "bound_reports_count", None)
    )
    if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt > 0:
        return raw_cnt
    if bound_reports_info:
        return len(bound_reports_info)
    if report_model is not None:
        return 1
    if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt >= 0:
        return raw_cnt
    return 0


def build_single_report_binding_info(report_model: Any) -> Optional[Dict[str, Any]]:
    """Builds a static Consuming Reports metadata entry from a parsed or mock report_model."""
    if not report_model:
        return None
    if isinstance(report_model, dict):
        rep_name = report_model.get("report_name") or "Report"
        rep_fmt = report_model.get("format") or "PBIR"
        rep_pages = report_model.get("pages") or []
    else:
        rep_name = getattr(report_model, "report_name", None) or "Report"
        rep_fmt = getattr(report_model, "format", None) or "PBIR"
        rep_pages = getattr(report_model, "pages", None) or []
    return {
        "name": rep_name,
        "format": rep_fmt,
        "pages_count": len(rep_pages),
        "md_url": None,
        "html_url": None,
        "is_direct": True,
        "via_model": None,
    }


def is_dataflow_table(table: Any) -> bool:
    """Returns True if a table is loaded via Power Query M (not CalculatedTable, CalculationGroup, InheritedEntity, or DirectLake)."""
    if isinstance(table, dict):
        src_type = table.get("source_type", "PowerQuery")
        pq_lin = table.get("power_query_lineage")
        has_m = bool(
            pq_lin
            and (
                pq_lin.get("full_m_expression")
                if isinstance(pq_lin, dict)
                else getattr(pq_lin, "full_m_expression", None)
            )
        )
        role = (table.get("role") or "").upper()
        is_inh = bool(table.get("is_inherited"))
    else:
        src_type = getattr(table, "source_type", "PowerQuery")
        pq_lin = getattr(table, "power_query_lineage", None)
        has_m = bool(pq_lin and getattr(pq_lin, "full_m_expression", None))
        raw_role = getattr(table, "role", None)
        role = (getattr(raw_role, "value", raw_role) or "").upper()
        is_inh = bool(getattr(table, "is_inherited", False))
    return (
        (src_type == "PowerQuery" or has_m)
        and src_type not in ("CalculatedTable", "CalculationGroup", "InheritedEntity", "DirectLake")
        and not is_inh
        and role not in ("CALCULATION_GROUP", "CALC_GROUP")
    )


def get_directlake_metadata(table_dict: Optional[Dict[str, Any]]) -> Optional[Dict[str, Optional[str]]]:
    """
    Pure read-only presentation helper returning pre-parsed DirectLake partition
    metadata (schema, entity, expression_source) for Markdown and HTML table builders.
    """
    if not isinstance(table_dict, dict):
        return None
    if table_dict.get("source_type") != "DirectLake" or table_dict.get("is_inherited"):
        return None
    table_name = table_dict.get("name", "UnnamedTable")
    parts = table_dict.get("partitions") or []
    ent_part = next(
        (p for p in parts if isinstance(p, dict) and p.get("source_type") == "entity"),
        None,
    )
    schema_name = ent_part.get("schema_name") if ent_part else None
    entity_name = (ent_part.get("entity_name") if ent_part else None) or table_name
    expr_source = ent_part.get("expression_source") if ent_part else None
    if not expr_source:
        up_chain = table_dict.get("upstream_queries_chain") or []
        if up_chain:
            expr_source = up_chain[0]
    qualified_entity = f"{schema_name}.{entity_name}" if schema_name else entity_name
    return {
        "schema_name": schema_name,
        "entity_name": entity_name,
        "qualified_entity": qualified_entity,
        "expression_source": expr_source,
    }


def get_partitions_summary(table_dict: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Pure read-only presentation helper returning normalized partition rows
    for both Markdown and HTML table builders using canonical STORAGE_MODE_DISPLAY_MAP.
    """
    if not isinstance(table_dict, dict):
        return []
    rows: List[Dict[str, str]] = []
    for idx, p in enumerate(table_dict.get("partitions") or [], 1):
        if not isinstance(p, dict):
            continue
        p_name = p.get("name") or f"Partition_{idx}"
        raw_mode = p.get("mode") or "default"
        p_mode = STORAGE_MODE_DISPLAY_MAP.get(raw_mode, raw_mode)
        p_src_type = p.get("source_type") or "m"
        ent = p.get("entity_name")
        sch = p.get("schema_name")
        exp_src = p.get("expression_source")
        if ent:
            ref = f"{sch}.{ent}" if sch else ent
            if exp_src:
                ref = f"{ref} (via {exp_src})"
        elif p_src_type in ("m", "policyRange"):
            ref = "Power Query (M)"
        elif p_src_type == "calculated":
            ref = "DAX Expression"
        elif p_src_type == "calculationGroup":
            ref = "Calculation Group"
        else:
            ref = "—"
        rows.append({
            "name": str(p_name),
            "mode": str(p_mode),
            "source_type": str(p_src_type),
            "reference": str(ref),
            "expression_source": str(exp_src) if exp_src else "",
        })
    return rows


def is_inherited_dataflow_table(table: Any) -> bool:
    """
    Returns True if a table is an InheritedEntity / remote table linked to an upstream
    semantic model or expressionSource for reconciliation in Dataflow Overview (ARC-019).
    Reads only canonical pre-calculated model metadata (Constraint #9).
    """
    if not table:
        return False
    is_inh = bool(
        _get_prop(table, "is_inherited", False)
        or _get_prop(table, "source_type") == "InheritedEntity"
    )
    if not is_inh:
        return False
    if _get_prop(table, "inherited_expression_source") or _get_prop(table, "inherited_model_name"):
        return True
    root_srcs = _get_prop(table, "root_data_sources") or []
    return any(bool(_get_prop(s, "is_remote_model", False)) for s in root_srcs)


def escape_markdown_table_cell(val: Any) -> str:
    """
    Sanitizes a value for safe rendering inside a Markdown table cell:
    collapses CR/LF sequences into single spaces and escapes pipe characters ('|').
    """
    if val is None:
        return ""
    text = re.sub(r"[\r\n]+", " ", str(val))
    return text.replace("|", "\\|").strip()


def extract_by_connection_model_candidates(by_conn: Optional[Dict[str, Any]]) -> List[str]:
    """
    Extracts ordered candidate semantic model names from a PBIR datasetReference.byConnection block.
    Prioritizes `Initial Catalog` from `connectionString` (stripping surrounding quotes/whitespace),
    falling back to `pbiModelDatabaseName` (which in Power BI Service is often a GUID).
    """
    if not isinstance(by_conn, dict):
        return []

    candidates: List[str] = []

    conn_str = by_conn.get("connectionString") or ""
    if isinstance(conn_str, str) and conn_str:
        m = re.search(
            r'Initial\s+Catalog\s*=\s*(?:"([^"]+)"|\'([^\']+)\'|([^;]+))',
            conn_str,
            re.IGNORECASE,
        )
        if m:
            raw_cat = next((g for g in m.groups() if g is not None), "")
            cat = raw_cat.strip().strip('"').strip("'").strip()
            if cat:
                candidates.append(cat)

    pbi_db = by_conn.get("pbiModelDatabaseName")
    if isinstance(pbi_db, str):
        pbi_db_clean = pbi_db.strip().strip('"').strip("'").strip()
        if pbi_db_clean and pbi_db_clean not in candidates:
            candidates.append(pbi_db_clean)

    return candidates


def deduplicate_tags(tags: List[Any]) -> List[Any]:
    """
    Deduplicates a YAML frontmatter tags list while preserving order.
    String tags are compared case-insensitively after stripping whitespace so
    identical or consecutive variants (e.g. matching project/model/report slugs)
    appear only once while keeping the first occurrence's casing.
    """
    seen: set = set()
    deduped: List[Any] = []
    for tag in tags:
        if tag is None:
            continue
        if isinstance(tag, str):
            clean = tag.strip()
            norm = clean.casefold()
            if not norm or norm in seen:
                continue
            seen.add(norm)
            deduped.append(clean)
        else:
            key_val = (type(tag), tag)
            if key_val in seen:
                continue
            seen.add(key_val)
            deduped.append(tag)
    return deduped


def format_yaml_frontmatter(data: Dict[str, Any]) -> str:
    """
    Serializes a dictionary into standard clean YAML frontmatter block.
    Uses json.dumps for safe scalar serialization to prevent invalid escape sequences
    (such as Windows paths \\U or \\m) from breaking YAML parsers.
    No PyYAML or external library required.
    """
    import json

    lines = ["---"]
    for key, val in data.items():
        if val is None:
            continue
        if isinstance(val, (int, float, bool)):
            lines.append(f"{key}: {str(val).lower() if isinstance(val, bool) else val}")
        elif isinstance(val, str):
            # If string contains special characters or backslashes, serialize with json.dumps for safe YAML double-quoting
            if any(ch in val for ch in [':', '#', '@', '{', '}', '[', ']', ',', '&', '*', '?', '|', '>', '!', '%', '\n', '\\', '"', '`']):
                lines.append(f"{key}: {json.dumps(val)}")
            else:
                lines.append(f"{key}: {val}")
        elif isinstance(val, list):
            if key == "tags":
                val = deduplicate_tags(val)
            if not val:
                lines.append(f"{key}: []")
            elif all(isinstance(x, (str, int, float, bool)) for x in val) and len(val) <= 5 and not any(isinstance(x, str) and (':' in x or '"' in x or '\\' in x or '\n' in x) for x in val):
                # Simple inline array
                items_str = ", ".join(json.dumps(x) if isinstance(x, str) else str(x) for x in val)
                lines.append(f"{key}: [{items_str}]")
            else:
                lines.append(f"{key}:")
                for item in val:
                    if isinstance(item, dict):
                        # Nested dict inside list
                        first = True
                        for dk, dv in item.items():
                            dv_str = json.dumps(dv) if isinstance(dv, str) and any(ch in dv for ch in [':', '#', '@', '{', '}', '[', ']', ',', '&', '*', '?', '|', '>', '!', '%', '\n', '\\', '"', '`']) else dv
                            if first:
                                lines.append(f"  - {dk}: {dv_str}")
                                first = False
                            else:
                                lines.append(f"    {dk}: {dv_str}")
                    else:
                        item_str = json.dumps(item) if isinstance(item, str) else str(item)
                        lines.append(f"  - {item_str}")
        elif isinstance(val, dict):
            if not val:
                lines.append(f"{key}: {{}}")
            else:
                lines.append(f"{key}:")
                for dk, dv in val.items():
                    if isinstance(dv, list):
                        items_str = ", ".join(json.dumps(x) if isinstance(x, str) else str(x) for x in dv)
                        lines.append(f"  {dk}: [{items_str}]")
                    else:
                        dv_str = json.dumps(dv) if isinstance(dv, str) and any(ch in dv for ch in [':', '#', '@', '{', '}', '[', ']', ',', '&', '*', '?', '|', '>', '!', '%', '\n', '\\', '"', '`']) else dv
                        lines.append(f"  {dk}: {dv_str}")
    lines.append("---")
    return "\n".join(lines)


def _get_prop(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    val = getattr(obj, key, default)
    return default if val is None else val


def is_table_remote(table_obj_or_dict: Any) -> bool:
    """
    Canonical check determining whether a table (dataclass or dict) represents
    a remote / inherited entity from an upstream semantic model.
    """
    if not table_obj_or_dict:
        return False
    return bool(
        _get_prop(table_obj_or_dict, "is_inherited")
        or _get_prop(table_obj_or_dict, "source_type") == "InheritedEntity"
        or _get_prop(table_obj_or_dict, "inherited_model_name")
    )


def filter_local_scope_relationships(
    relationships: Any,
    tables: Any,
    config: Optional[Any] = None,
) -> List[Any]:
    """
    Filters semantic model relationships according to the local documentation perimeter:
    - Local <-> Local: INCLUDED
    - Local <-> Remote: INCLUDED
    - Remote <-> Remote: EXCLUDED
    Also filters out relationships touching excluded tables when config is provided.
    Supports both dataclass objects and dictionaries.
    """
    if not relationships:
        return []

    table_map: Dict[str, Any] = {}
    for t in (tables or []):
        t_name = _get_prop(t, "name")
        if t_name:
            table_map[t_name] = t

    filtered: List[Any] = []
    for rel in relationships:
        from_t = _get_prop(rel, "from_table")
        to_t = _get_prop(rel, "to_table")
        if config is not None:
            if config.is_table_excluded(from_t) or config.is_table_excluded(to_t):
                continue
        if is_table_remote(table_map.get(from_t)) and is_table_remote(table_map.get(to_t)):
            continue
        filtered.append(rel)
    return filtered


def _get_manifest(model_data: Any = None, route_manifest: Optional[Any] = None) -> Optional[Any]:
    return route_manifest


def normalize_unused_step(step: Any) -> Tuple[str, str, str]:
    """
    Normalizes an entry from `unused_steps` (dict, object with attributes, or str)
    into a safe `(step_name, operation, raw_m_code)` string tuple.
    """
    if step is None:
        return ("", "", "")
    if isinstance(step, str):
        return (step, "", "")
    if isinstance(step, dict):
        s_name = step.get("step_name")
        if s_name is None:
            s_name = step.get("name")
        op = step.get("operation")
        code = step.get("raw_m_code")
        return (
            "" if s_name is None else str(s_name),
            "" if op is None else str(op),
            "" if code is None else str(code),
        )
    s_name = getattr(step, "step_name", None)
    if s_name is None:
        s_name = getattr(step, "name", None)
    op = getattr(step, "operation", None)
    code = getattr(step, "raw_m_code", None)
    return (
        "" if s_name is None else str(s_name),
        "" if op is None else str(op),
        "" if code is None else str(code),
    )


def resolve_workspace_model_slug(
    name: Optional[str],
    model_data: Any = None,
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
) -> Optional[str]:
    """
    Centralized resolver for a semantic model slug within the active workspace.
    Uses RouteManifest as the authoritative Zero-404 source of truth.
    """
    if not name or name == "—":
        return None
    manifest = _get_manifest(model_data, route_manifest)
    if manifest is not None and hasattr(manifest, "resolve_model"):
        target = manifest.resolve_model(name)
        if target is not None and not getattr(target, "is_external", False):
            cpath = getattr(target, "canonical_path", "") or ""
            parts = [p for p in cpath.split("/") if p]
            if len(parts) >= 2 and parts[0] == "models":
                return parts[1]
            owner = getattr(target, "model_or_report", None) or name
            return sanitize_filename(owner)
    return None


_REMOTE_MODEL_PLACEHOLDERS = ("Remote Model", "Remote Semantic Model")


def _clean_remote_model_name(val: Any) -> Optional[str]:
    if not val:
        return None
    cleaned = str(val).strip()
    if not cleaned or cleaned in _REMOTE_MODEL_PLACEHOLDERS:
        return None
    return cleaned


def resolve_workspace_remote_measure_table(
    ws_slug: str,
    measure_name: str,
    fallback_table: str,
    target_tbl_obj: Optional[Dict[str, Any]] = None,
    model_data: Any = None,
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
    model_name: Optional[str] = None,
) -> str:
    """Resolves the host table name of a remote measure inside a target workspace model."""
    manifest = _get_manifest(model_data, route_manifest)
    lookup_model = _clean_remote_model_name(model_name) or _clean_remote_model_name(ws_slug)
    if manifest is not None and lookup_model and measure_name:
        if hasattr(manifest, "resolve_model_measure"):
            m_target = manifest.resolve_model_measure(lookup_model, measure_name)
            if m_target is not None and getattr(m_target, "sub_entity", None):
                return m_target.sub_entity
        elif hasattr(manifest, "resolve_measure"):
            canon_ws = (
                manifest.canonicalize_model_name(lookup_model)
                if hasattr(manifest, "canonicalize_model_name")
                else lookup_model
            )
            m_target = manifest.resolve_measure(measure_name, preferred_model=lookup_model)
            if (
                m_target is not None
                and not getattr(m_target, "is_external", False)
                and getattr(m_target, "sub_entity", None)
                and (not canon_ws or str(m_target.model_or_report).strip().lower() == str(canon_ws).strip().lower())
            ):
                return m_target.sub_entity

    if target_tbl_obj and is_table_remote(target_tbl_obj):
        ent = _get_prop(target_tbl_obj, "inherited_entity_name")
        if ent:
            return ent
    return fallback_table


# Deterministic relative root constants based on canonical directory structure
MODEL_REL_ROOT_FROM_TABLE = ".."
MODEL_REL_ROOT_FROM_MEASURE = "../.."
WS_REL_ROOT_FROM_INDEX = "../.."
WS_REL_ROOT_FROM_TABLE = "../../.."
WS_REL_ROOT_FROM_MEASURE = "../../../.."


def resolve_remote_table_context(
    table_obj: Optional[Dict[str, Any]],
    table_name: str,
    model_data: Any = None,
    route_manifest: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Centralized Single Source of Truth for resolving remote/inherited table metadata:
    origin remote table name, upstream semantic model, and whether locally renamed.
    Prioritizes pre-resolved RouteManifest upstream target (3-level ARC-026 hierarchy)
    and canonical model metadata (Constraint #9).
    """
    manifest = _get_manifest(model_data, route_manifest)
    current_model_name = (
        (_get_prop(model_data, "model_name") or _get_prop(model_data, "project_name"))
        if model_data
        else None
    )

    up_target = None
    if manifest is not None and current_model_name and table_name and hasattr(manifest, "resolve_upstream_table"):
        up_target = manifest.resolve_upstream_table(current_model_name, table_name)

    remote_table_name = (
        (getattr(up_target, "entity_name", None) if up_target is not None else None)
        or (_get_prop(table_obj, "inherited_entity_name") if table_obj else None)
        or table_name
    )
    inh_model = (
        _clean_remote_model_name(getattr(up_target, "model_or_report", None) if up_target is not None else None)
        or _clean_remote_model_name(_get_prop(table_obj, "inherited_model_name") if table_obj else None)
        or _clean_remote_model_name(
            extract_inherited_model_from_source(
                _get_prop(table_obj, "inherited_expression_source") if table_obj else None
            )
        )
    )
    is_renamed = bool(
        remote_table_name
        and table_name
        and str(remote_table_name).strip() != str(table_name).strip()
    )
    via_model = _clean_remote_model_name(_get_prop(table_obj, "inherited_via_model") if table_obj else None)
    return {
        "remote_table_name": remote_table_name,
        "inherited_model_name": inh_model,
        "display_model_name": inh_model or "Remote Model",
        "via_model": via_model,
        "is_renamed": is_renamed,
    }


def resolve_remote_measure_context(
    measure_obj: Optional[Dict[str, Any]],
    measure_name: str,
    host_table_name: str,
    host_table_obj: Optional[Dict[str, Any]],
    model_data: Any = None,
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Centralized Single Source of Truth for resolving remote/inherited measure metadata:
    remote measure name, upstream semantic model, upstream host table name & object,
    and whether locally renamed.
    Prioritizes pre-resolved RouteManifest upstream target (3-level ARC-026 hierarchy)
    and canonical model metadata (Constraint #9).
    """
    manifest = _get_manifest(model_data, route_manifest)
    current_model_name = (
        (_get_prop(model_data, "model_name") or _get_prop(model_data, "project_name"))
        if model_data
        else None
    )
    local_m_name = (_get_prop(measure_obj, "name") if measure_obj else None) or measure_name

    up_target = None
    if manifest is not None and current_model_name and local_m_name and hasattr(manifest, "resolve_upstream_measure"):
        up_target = manifest.resolve_upstream_measure(current_model_name, local_m_name)

    pre_m_name = _get_prop(measure_obj, "inherited_measure_name") if measure_obj else None
    pre_m_model = _clean_remote_model_name(_get_prop(measure_obj, "inherited_model_name") if measure_obj else None)
    pre_t_model = _clean_remote_model_name(_get_prop(host_table_obj, "inherited_model_name") if host_table_obj else None)

    dax_m_name: Optional[str] = None
    dax_source: Optional[str] = None
    if up_target is None and (not pre_m_name or (not pre_m_model and not pre_t_model)):
        dax = (_get_prop(measure_obj, "dax_expression") if measure_obj else None) or ""
        if dax:
            dax_m_name, dax_source = extract_external_measure_metadata(dax, None)

    remote_measure_name = (
        (getattr(up_target, "entity_name", None) if up_target is not None else None)
        or (pre_m_name.strip() if isinstance(pre_m_name, str) and pre_m_name.strip() else None)
        or dax_m_name
        or measure_name
    )

    inh_model = (
        _clean_remote_model_name(getattr(up_target, "model_or_report", None) if up_target is not None else None)
        or pre_m_model
        or pre_t_model
        or _clean_remote_model_name(extract_inherited_model_from_source(dax_source))
        or _clean_remote_model_name(
            extract_inherited_model_from_source(
                _get_prop(host_table_obj, "inherited_expression_source") if host_table_obj else None
            )
        )
    )

    remote_table_name = (
        (getattr(up_target, "sub_entity", None) if up_target is not None else None)
        or (_get_prop(host_table_obj, "inherited_entity_name") if host_table_obj else None)
        or host_table_name
    )
    if not remote_table_name or remote_table_name == "Model":
        remote_table_name = resolve_workspace_remote_measure_table(
            inh_model or "",
            remote_measure_name,
            remote_table_name or host_table_name,
            target_tbl_obj=host_table_obj,
            model_data=model_data,
            config=config,
            route_manifest=manifest,
            model_name=inh_model,
        )

    is_renamed = bool(
        remote_measure_name
        and local_m_name
        and str(remote_measure_name).strip() != str(local_m_name).strip()
    )
    via_model = (
        _clean_remote_model_name(_get_prop(measure_obj, "inherited_via_model") if measure_obj else None)
        or _clean_remote_model_name(_get_prop(host_table_obj, "inherited_via_model") if host_table_obj else None)
    )

    return {
        "remote_measure_name": remote_measure_name,
        "inherited_model_name": inh_model,
        "display_model_name": inh_model or "Remote Model",
        "via_model": via_model,
        "remote_table_name": remote_table_name,
        "remote_table_obj": host_table_obj,
        "is_renamed": is_renamed,
    }


def _resolve_remote_from_doc_path(
    from_doc_path: Optional[str],
    ws_rel_root: Optional[str],
    target: Any,
    manifest: Optional[Any] = None,
    model_name: Optional[str] = None,
    report_name: Optional[str] = None,
) -> str:
    """
    Computes an authoritative workspace-relative `from_doc_path` for `target.get_url(...)`,
    prepending the canonical model/report prefix from `manifest` when needed without synthetic '_' segments.
    """
    target_cpath = (getattr(target, "canonical_path", "") or "").replace("\\", "/").lstrip("/")
    is_ws_target = target_cpath.startswith(("models/", "reports/"))
    norm_from = str(from_doc_path).replace("\\", "/").lstrip("/") if from_doc_path else "index"
    if is_ws_target and not norm_from.startswith(("models/", "reports/")):
        if manifest is not None:
            if model_name and hasattr(manifest, "get_model_base_prefix"):
                prefix = manifest.get_model_base_prefix(model_name)
                if prefix:
                    return f"{prefix}/{norm_from}"
            if report_name and hasattr(manifest, "get_report_base_prefix"):
                prefix = manifest.get_report_base_prefix(report_name)
                if prefix:
                    return f"{prefix}/{norm_from}"
    return norm_from


def _resolve_target_url_with_fallback(
    target: Any,
    from_doc_path: Optional[str],
    ws_rel_root: Optional[str],
    ext: str,
    manifest: Optional[Any] = None,
    model_name: Optional[str] = None,
) -> str:
    is_html = ext.lower() != ".md"
    if from_doc_path:
        eff_from = _resolve_remote_from_doc_path(
            from_doc_path,
            ws_rel_root,
            target,
            manifest=manifest,
            model_name=model_name,
        )
        return target.get_url(eff_from, is_html=is_html, html_extension=ext)
    root_rel_url = target.get_url("index", is_html=is_html, html_extension=ext)
    clean_root = (ws_rel_root or WS_REL_ROOT_FROM_MEASURE).replace("\\", "/").rstrip("/")
    if getattr(target, "is_external", False) or not clean_root or clean_root == ".":
        return root_rel_url
    return f"{clean_root}/{root_rel_url}"


def is_table_ref_published(
    target_tbl: Optional[Dict[str, Any]],
    table_name: str,
    config: Any,
    route_manifest: Optional[Any] = None,
    model_name: Optional[str] = None,
) -> bool:
    """
    Returns True when a table reference may safely emit a local table link.
    When target_tbl is None, defaults to False (Zero-404) unless route_manifest
    explicitly confirms a published route for table_name.
    """
    if target_tbl is not None:
        return bool(config.is_table_published(target_tbl)) if config else True
    if not route_manifest or not table_name:
        return False
    if config and hasattr(config, "is_table_excluded") and config.is_table_excluded(table_name):
        return False
    is_ws = bool(hasattr(route_manifest, "is_workspace_manifest") and route_manifest.is_workspace_manifest())
    if is_ws and model_name and hasattr(route_manifest, "resolve_model_table"):
        return route_manifest.resolve_model_table(model_name, table_name) is not None
    if hasattr(route_manifest, "resolve_table"):
        return route_manifest.resolve_table(table_name, preferred_model=model_name) is not None
    return False


def resolve_remote_table_url(
    table_obj: Optional[Dict[str, Any]],
    table_name: str,
    model_data: Any,
    config: Any,
    ws_rel_root: str,
    ext: str,
    fallback_model_name: Optional[str] = None,
    route_manifest: Optional[Any] = None,
    from_doc_path: Optional[str] = None,
) -> Optional[str]:
    """
    Resolves the URL to an external/inherited table doc, prioritizing
    Workspace Mode cross-model linking via RouteManifest and falling back to external_doc_paths / external_docs_base_url.
    """
    if not config:
        return None

    manifest = _get_manifest(model_data, route_manifest)
    remote_tbl_obj = table_obj if (table_obj is not None and is_table_remote(table_obj)) else None
    clean_fallback_model = _clean_remote_model_name(fallback_model_name)

    inh_model = (
        (_clean_remote_model_name(_get_prop(remote_tbl_obj, "inherited_model_name")) if remote_tbl_obj else None)
        or clean_fallback_model
        or (
            _clean_remote_model_name(
                extract_inherited_model_from_source(_get_prop(remote_tbl_obj, "inherited_expression_source"))
            )
            if remote_tbl_obj
            else None
        )
    )
    remote_ent = (_get_prop(remote_tbl_obj, "inherited_entity_name") if remote_tbl_obj else None) or table_name

    current_model_name = (
        (_get_prop(model_data, "model_name") or _get_prop(model_data, "project_name"))
        if model_data
        else None
    )

    local_t_name = (_get_prop(remote_tbl_obj, "name") if remote_tbl_obj else None) or table_name
    if manifest is not None and current_model_name and local_t_name and hasattr(manifest, "resolve_upstream_table"):
        up_tbl_target = manifest.resolve_upstream_table(current_model_name, local_t_name)
        if up_tbl_target is not None:
            return _resolve_target_url_with_fallback(
                up_tbl_target,
                from_doc_path,
                ws_rel_root,
                ext,
                manifest=manifest,
                model_name=current_model_name,
            )

    if manifest is not None and inh_model and hasattr(manifest, "resolve_model"):
        m_target = manifest.resolve_model(inh_model)
        if m_target is not None and not getattr(m_target, "is_external", False):
            if hasattr(manifest, "resolve_model_table"):
                tbl_target = manifest.resolve_model_table(inh_model, remote_ent)
                if tbl_target is not None:
                    return _resolve_target_url_with_fallback(
                        tbl_target,
                        from_doc_path,
                        ws_rel_root,
                        ext,
                        manifest=manifest,
                        model_name=current_model_name,
                    )
            return None
        if (
            (hasattr(manifest, "is_table_blocked") and manifest.is_table_blocked(inh_model, remote_ent))
            or (hasattr(manifest, "has_model_inventory") and manifest.has_model_inventory(inh_model))
        ):
            return None

    if remote_tbl_obj and (
        _clean_remote_model_name(_get_prop(remote_tbl_obj, "inherited_model_name"))
        or _clean_remote_model_name(
            extract_inherited_model_from_source(_get_prop(remote_tbl_obj, "inherited_expression_source"))
        )
        or not clean_fallback_model
    ):
        ext_url = config.resolve_external_table_url(remote_tbl_obj, ext=ext)
        if ext_url:
            return ext_url
    if inh_model and remote_ent and hasattr(config, "resolve_external_table_url_by_name"):
        return config.resolve_external_table_url_by_name(remote_ent, target_model_name=inh_model, ext=ext)
    return None


def resolve_remote_measure_url(
    measure_obj: Optional[Dict[str, Any]],
    measure_name: str,
    host_table_name: str,
    host_table_obj: Optional[Dict[str, Any]],
    model_data: Any,
    config: Any,
    ws_rel_root: str,
    ext: str,
    route_manifest: Optional[Any] = None,
    from_doc_path: Optional[str] = None,
    remote_context: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """
    Resolves the URL to an external/inherited measure doc, prioritizing
    Workspace Mode cross-model linking via RouteManifest and falling back to external_doc_paths / external_docs_base_url.
    """
    if not config:
        return None

    manifest = _get_manifest(model_data, route_manifest)
    ctx = (
        remote_context
        if remote_context is not None
        else resolve_remote_measure_context(
            measure_obj,
            measure_name,
            host_table_name,
            host_table_obj,
            model_data=model_data,
            config=config,
            route_manifest=manifest,
        )
    )
    remote_m_name = ctx["remote_measure_name"]
    inh_model = ctx["inherited_model_name"]

    current_model_name = (
        (_get_prop(model_data, "model_name") or _get_prop(model_data, "project_name"))
        if model_data
        else None
    )

    local_m_name = (_get_prop(measure_obj, "name") if measure_obj else None) or measure_name
    if manifest is not None and current_model_name and local_m_name and hasattr(manifest, "resolve_upstream_measure"):
        up_m_target = manifest.resolve_upstream_measure(current_model_name, local_m_name)
        if up_m_target is not None:
            return _resolve_target_url_with_fallback(
                up_m_target,
                from_doc_path,
                ws_rel_root,
                ext,
                manifest=manifest,
                model_name=current_model_name,
            )

    if manifest is not None and inh_model and hasattr(manifest, "resolve_model"):
        m_target = manifest.resolve_model(inh_model)
        if m_target is not None and not getattr(m_target, "is_external", False):
            if hasattr(manifest, "resolve_model_measure"):
                m_target_meas = manifest.resolve_model_measure(inh_model, remote_m_name)
                if m_target_meas is not None:
                    return _resolve_target_url_with_fallback(
                        m_target_meas,
                        from_doc_path,
                        ws_rel_root,
                        ext,
                        manifest=manifest,
                        model_name=current_model_name,
                    )
            return None
        if (
            (hasattr(manifest, "is_measure_blocked") and manifest.is_measure_blocked(inh_model, remote_m_name))
            or (hasattr(manifest, "has_model_inventory") and manifest.has_model_inventory(inh_model))
        ):
            return None

    if measure_obj:
        tables_list = _get_prop(model_data, "tables", []) or []
        return config.resolve_external_measure_url(measure_obj, tables_list, ext=ext)
    return None


def get_model_upstream_summaries(
    model_data: Any,
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Reads pre-calculated upstream_models from model_data (or delegates to compute_upstream_models
    for raw test dicts) and ensures target_model_slug and is_in_workspace are populated.
    """
    if not model_data:
        return []

    manifest = _get_manifest(model_data, route_manifest)
    raw_up = _get_prop(model_data, "upstream_models")
    if not raw_up:
        from ..model_schema import compute_upstream_models
        tables = _get_prop(model_data, "tables", []) or []
        measures = _get_prop(model_data, "measures", []) or []
        raw_up = [
            u.to_dict() if hasattr(u, "to_dict") else asdict(u)
            for u in compute_upstream_models(tables, measures)
        ]

    results: List[Dict[str, Any]] = []
    for item in raw_up:
        d = asdict(item) if is_dataclass(item) else (dict(item) if isinstance(item, Mapping) else {})
        if not d:
            continue
        t_list = d.get("tables", [])
        m_list = d.get("measures", [])
        d["tables_count"] = d.get("tables_count") if d.get("tables_count") is not None else len(t_list)
        d["measures_count"] = d.get("measures_count") if d.get("measures_count") is not None else len(m_list)
        d["mode"] = d.get("mode", "DirectQuery")
        d["via_model"] = d.get("via_model") or None
        if manifest is not None and hasattr(manifest, "is_built") and manifest.is_built():
            slug = resolve_workspace_model_slug(d.get("name"), model_data, config, route_manifest=manifest)
            d["target_model_slug"] = slug
            d["is_in_workspace"] = bool(slug)
        elif not d.get("target_model_slug"):
            slug = resolve_workspace_model_slug(d.get("name"), model_data, config, route_manifest=manifest)
            if slug:
                d["target_model_slug"] = slug
                d["is_in_workspace"] = True
        results.append(d)
    return results


def normalize_data_source_entry(
    src: Any,
    model_data: Any = None,
    config: Optional[Any] = None,
    up_names: Optional[Set[str]] = None,
    route_manifest: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Returns a normalized dict for a PowerQuerySource entry with pre-resolved
    target_model_slug, is_remote_model, and parameter_query_name.
    """
    manifest = _get_manifest(model_data, route_manifest)
    d = asdict(src) if is_dataclass(src) else (dict(src) if isinstance(src, Mapping) else {})
    conn = d.get("connection_string") or "—"
    server = d.get("server") or ""
    db = d.get("database") or ""
    stype_upper = (d.get("source_type") or "").upper()

    if not d.get("parameter_query_name") and model_data:
        expr_list = _get_prop(model_data, "expressions") or _get_prop(model_data, "shared_queries") or []
        for e in expr_list:
            q_name = _get_prop(e, "query_name")
            if q_name == conn and (
                _get_prop(e, "expression_kind") == "parameter"
                or "IsParameterQuery" in (_get_prop(e, "full_m_expression") or "")
            ):
                d["parameter_query_name"] = q_name
                d["parameter_value"] = _get_prop(e, "parameter_value")
                break

    lookup_model = d.get("target_model_name") or db
    if lookup_model and lookup_model != "—":
        was_in_ws = bool(d.get("is_in_workspace") or d.get("target_model_slug"))
        if manifest is not None and hasattr(manifest, "is_built") and manifest.is_built():
            slug = resolve_workspace_model_slug(lookup_model, model_data, config, route_manifest=manifest)
            d["target_model_slug"] = slug
            d["is_in_workspace"] = bool(slug)
        elif not d.get("target_model_slug"):
            slug = resolve_workspace_model_slug(lookup_model, model_data, config, route_manifest=manifest)
            if slug:
                d["target_model_slug"] = slug
                d["is_in_workspace"] = True
        if not d.get("is_remote_model"):
            if (
                d.get("is_in_workspace")
                or was_in_ws
                or d.get("target_model_slug")
                or stype_upper in ("ANALYSIS_SERVICES", "ANALYSISSERVICES", "POWERBI_SEMANTIC_MODEL", "POWERBI")
                or any(pbi in server.lower() for pbi in PBI_ENDPOINT_MARKERS)
                or (up_names is not None and lookup_model in up_names)
            ):
                d["is_remote_model"] = True
        if d.get("is_remote_model") and not d.get("target_model_name"):
            d["target_model_name"] = lookup_model

    return d


_MEASURE_MAP_CACHE: Dict[int, Any] = {}


def _get_cached_measure_maps(model_data: Any):
    measures = _get_prop(model_data, "measures") or []
    cache_key = id(measures)
    cached = _MEASURE_MAP_CACHE.get(cache_key)
    if cached is not None and cached[0] is measures and cached[1] == len(measures):
        return cached[2], cached[3]

    lookup_map: Dict[str, Dict[str, Any]] = {}
    table_map: Dict[str, str] = {}
    for m in measures:
        d = asdict(m) if is_dataclass(m) else (m if isinstance(m, dict) else {})
        m_name = d.get("name")
        if m_name:
            lookup_map[m_name] = d
            table_map[m_name] = d.get("table") or "Model"

    if len(_MEASURE_MAP_CACHE) > 32:
        _MEASURE_MAP_CACHE.clear()
    _MEASURE_MAP_CACHE[cache_key] = (measures, len(measures), lookup_map, table_map)
    return lookup_map, table_map


def get_measure_lookup_map(model_data: Any) -> Dict[str, Dict[str, Any]]:
    """
    Returns an O(1) lookup dictionary mapping measure name to its metadata dictionary,
    cached by the identity and length of model_data['measures'].
    """
    lookup_map, _ = _get_cached_measure_maps(model_data)
    return lookup_map


def get_measure_table_map(model_data: Any) -> Dict[str, str]:
    """
    Returns an O(1) lookup dictionary mapping measure name to its host table name,
    cached by the identity and length of model_data['measures'].
    """
    _, table_map = _get_cached_measure_maps(model_data)
    return table_map


_TABLE_MAP_CACHE: Dict[int, Any] = {}


def get_table_lookup_map(model_data: Any) -> Dict[str, Dict[str, Any]]:
    """
    Returns an O(1) lookup dictionary mapping table name to its metadata dictionary,
    cached by the identity and length of model_data['tables'].
    """
    tables = _get_prop(model_data, "tables") or []
    cache_key = id(tables)
    cached = _TABLE_MAP_CACHE.get(cache_key)
    if cached is not None and cached[0] is tables and cached[1] == len(tables):
        return cached[2]

    lookup_map: Dict[str, Dict[str, Any]] = {}
    for t in tables:
        d = asdict(t) if is_dataclass(t) else (t if isinstance(t, dict) else {})
        t_name = d.get("name")
        if t_name:
            lookup_map[t_name] = d

    if len(_TABLE_MAP_CACHE) > 32:
        _TABLE_MAP_CACHE.clear()
    _TABLE_MAP_CACHE[cache_key] = (tables, len(tables), lookup_map)
    return lookup_map


def get_upstream_measure_ref(
    measure_data: Optional[Dict[str, Any]],
    dep_name: str,
    model_data: Any = None,
    measure_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
    table_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    O(1) reader for pre-computed upstream measure provenance (`upstream_measure_refs`)
    populated in the domain layer (DEV-067 / Constraint #9).
    Falls back to O(1) dictionary lookups on `measure_lookup` and `table_lookup`
    (never linear scans) only for synthetic test dictionaries that bypassed
    `MeasureDependencyResolver.analyze()`.
    """
    pre_refs = _get_prop(measure_data, "upstream_measure_refs") if measure_data else None
    if isinstance(pre_refs, Mapping) and dep_name in pre_refs:
        entry = pre_refs[dep_name]
        if isinstance(entry, Mapping):
            return dict(entry)

    m_lookup = measure_lookup if measure_lookup is not None else get_measure_lookup_map(model_data)
    t_lookup = table_lookup if table_lookup is not None else get_table_lookup_map(model_data)

    u_m = m_lookup.get(dep_name) if m_lookup else None
    if u_m is None:
        return {
            "table": "",
            "is_known": False,
            "is_remote": False,
            "inherited_model_name": None,
            "inherited_via_model": None,
            "remote_measure_name": dep_name,
            "remote_table_name": "",
            "is_renamed": False,
        }

    local_tbl = _get_prop(u_m, "table") or ""
    host_tbl = t_lookup.get(local_tbl) if (t_lookup and local_tbl) else None
    is_tbl_inherited = is_table_remote(host_tbl)
    is_m_remote = bool(_get_prop(u_m, "is_inherited") or _get_prop(u_m, "is_external_measure"))
    is_remote = is_m_remote or is_tbl_inherited

    pre_m_name = _get_prop(u_m, "inherited_measure_name")
    inh_model = _get_prop(u_m, "inherited_model_name") or (
        _get_prop(host_tbl, "inherited_model_name") if host_tbl else None
    )
    dax_m_name: Optional[str] = None
    dax_source: Optional[str] = None
    if is_remote and (not pre_m_name or not inh_model):
        dax = _get_prop(u_m, "dax_expression") or ""
        if dax:
            dax_m_name, dax_source = extract_external_measure_metadata(dax, None)
    if is_remote and not inh_model:
        inh_model = extract_inherited_model_from_source(dax_source) or extract_inherited_model_from_source(
            _get_prop(host_tbl, "inherited_expression_source") if host_tbl else None
        )

    inh_via = _get_prop(u_m, "inherited_via_model") or (
        _get_prop(host_tbl, "inherited_via_model") if host_tbl else None
    )
    remote_m_name = (
        (pre_m_name.strip() if isinstance(pre_m_name, str) and pre_m_name.strip() else None)
        or dax_m_name
        or dep_name
    )
    remote_tbl_name = (
        (_get_prop(host_tbl, "inherited_entity_name") if host_tbl else None)
        or local_tbl
    )
    is_renamed = bool(
        remote_m_name
        and dep_name
        and str(remote_m_name).strip() != str(dep_name).strip()
    )
    return {
        "table": local_tbl,
        "is_known": True,
        "is_remote": is_remote,
        "inherited_model_name": inh_model,
        "inherited_via_model": inh_via,
        "remote_measure_name": remote_m_name,
        "remote_table_name": remote_tbl_name,
        "is_renamed": is_renamed,
    }


def resolve_upstream_model_references(
    table_data: Dict[str, Any],
    model_data: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Resolves and deduplicates upstream DAX references (Tables, Columns, Measures)
    for calculated tables. Single source of truth shared by Markdown and HTML builders.
    """
    table_data = table_data or {}
    model_data = model_data or {}

    ref_tables = table_data.get("referenced_tables", []) or []
    ref_cols = table_data.get("referenced_columns", []) or []
    ref_measures = table_data.get("referenced_measures", []) or []

    model_tables = model_data.get("tables", []) or []
    table_lookup: Dict[str, Dict[str, Any]] = {}
    table_lookup_ci: Dict[str, Dict[str, Any]] = {}
    for t in model_tables:
        t_name = t.get("name")
        if t_name:
            table_lookup[t_name] = t
            table_lookup_ci[t_name.lower()] = t

    measure_lookup: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    measure_lookup_ci: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for m in model_data.get("measures", []) or []:
        m_name = m.get("name")
        if m_name:
            home_tbl = m.get("table") or "Model"
            measure_lookup[m_name] = (home_tbl, m)
            measure_lookup_ci[m_name.lower()] = (home_tbl, m)

    # Fallback: inspect nested measures inside tables
    for t in model_tables:
        t_name = t.get("name") or "Model"
        for m in t.get("measures", []) or []:
            m_name = m.get("name")
            if m_name and m_name not in measure_lookup:
                m_dict = dict(m)
                if not m_dict.get("table"):
                    m_dict["table"] = t_name
                home_tbl = m_dict.get("table") or t_name
                measure_lookup[m_name] = (home_tbl, m_dict)
                measure_lookup_ci[m_name.lower()] = (home_tbl, m_dict)

    tables_with_cols: Set[str] = {
        rc.get("table")
        for rc in ref_cols
        if isinstance(rc, dict) and rc.get("table")
    }
    tables_with_cols_ci: Set[str] = {t.lower() for t in tables_with_cols if isinstance(t, str)}

    standalone_tables: List[Dict[str, Any]] = []
    seen_standalone: Set[str] = set()
    for t in ref_tables:
        if not t:
            continue
        t_low = str(t).lower()
        if t in tables_with_cols or t_low in tables_with_cols_ci or t_low in seen_standalone:
            continue
        seen_standalone.add(t_low)
        t_obj = table_lookup.get(t) or table_lookup_ci.get(t_low)
        standalone_tables.append({
            "name": t,
            "table_obj": t_obj,
        })

    columns_list: List[Dict[str, Any]] = []
    for rc in ref_cols:
        if isinstance(rc, dict):
            t_name = rc.get("table", "") or ""
            c_name = rc.get("column", "") or ""
        else:
            t_name = ""
            c_name = str(rc)
        t_obj = (table_lookup.get(t_name) or table_lookup_ci.get(t_name.lower())) if t_name else None
        columns_list.append({
            "table": t_name,
            "column": c_name,
            "table_obj": t_obj,
        })

    measures_list: List[Dict[str, Any]] = []
    for m in ref_measures:
        if not m:
            continue
        resolved = measure_lookup.get(m) or measure_lookup_ci.get(str(m).lower())
        if resolved:
            m_home_tbl, m_obj = resolved
            home_tbl_obj = table_lookup.get(m_home_tbl) or table_lookup_ci.get(m_home_tbl.lower())
        else:
            m_home_tbl, m_obj, home_tbl_obj = None, None, None
        measures_list.append({
            "name": m,
            "home_table": m_home_tbl,
            "measure_obj": m_obj,
            "home_table_obj": home_tbl_obj,
        })

    return {
        "standalone_tables": standalone_tables,
        "columns": columns_list,
        "measures": measures_list,
    }


def get_known_udf_names(model_data: Any) -> Dict[str, str]:
    """
    Extracts a case-insensitive lookup mapping {lower_name: canonical_name}
    of User-Defined Functions declared in model_data['functions'].
    """
    if not model_data:
        return {}
    functions = _get_prop(model_data, "functions") or []
    udfs: Dict[str, str] = {}
    for fn in functions:
        fn_name = _get_prop(fn, "name")
        if fn_name:
            clean = str(fn_name).strip()
            if clean:
                udfs[clean.lower()] = clean
    return udfs


def resolve_function_metadata(
    model_data: Optional[Dict[str, Any]],
    fn_name: str,
    fallback_model_name: Optional[str] = None,
) -> Dict[str, str]:
    """
    Resolves canonical metadata for a referenced DAX UDF function (Dumb Renderer - Constraint #9).
    Performs exact-match lookup first, then case-insensitive DAX lookup.
    Returns a dict with:
      - name: str
      - parameters_signature: str, canonical pre-calculated signature or '()' fallback
      - return_type: str, e.g. 'DOUBLE', 'Variant' (default when defined in metadata), or '—' (when absent)
      - model_name: str, canonical model_name or fallback model name
    """
    functions_list = model_data.get("functions", []) if isinstance(model_data, dict) else []
    fn_obj = next((f for f in functions_list if isinstance(f, dict) and f.get("name") == fn_name), None)
    if fn_obj is None and fn_name:
        fn_lower = str(fn_name).lower()
        fn_obj = next(
            (f for f in functions_list if isinstance(f, dict) and str(f.get("name") or "").lower() == fn_lower),
            None,
        )

    fallback_mod = (
        (model_data.get("model_name") if isinstance(model_data, dict) else None)
        or fallback_model_name
        or "Local"
    )

    if fn_obj is not None:
        sig = (fn_obj.get("parameters_signature") or "").strip() or "()"
        ret_type = (fn_obj.get("return_type") or "").strip() or "Variant"
        mod_name = (fn_obj.get("model_name") or "").strip() or fallback_mod
    else:
        sig = "()"
        ret_type = "—"
        mod_name = fallback_mod

    return {
        "name": fn_name,
        "parameters_signature": sig,
        "return_type": ret_type,
        "model_name": mod_name,
    }


def count_external_measures_for_model(
    model_data: Any,
    target_model_name: str,
    config: Optional[Any] = None,
) -> int:
    """
    Counts non-excluded external/inherited measures belonging to a given upstream semantic model.
    """
    if not target_model_name or target_model_name == "Remote Semantic Model":
        return 0
    target_low = target_model_name.strip().lower()
    measures = _get_prop(model_data, "measures") or []
    count = 0
    for m in measures:
        if not (_get_prop(m, "is_external_measure") or _get_prop(m, "is_inherited")):
            continue
        tbl_name = _get_prop(m, "table")
        if config is not None and hasattr(config, "is_table_excluded") and config.is_table_excluded(tbl_name):
            continue
        inh = (_get_prop(m, "inherited_model_name") or "").strip().lower()
        if inh == target_low:
            count += 1
    return count


def extract_normalized_expression_sources(
    raw_sources: List[Any],
    model_data: Any,
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Normalizes an expression's root data sources and extracts deduplicated remote semantic model entries.
    Returns (norm_sources, remote_sources).
    """
    up_models = get_model_upstream_summaries(model_data, config, route_manifest=route_manifest)
    up_names = {m.get("name", "") for m in up_models}
    norm_sources = [
        normalize_data_source_entry(s, model_data, config, up_names=up_names, route_manifest=route_manifest)
        for s in (raw_sources or [])
    ]
    remote_sources: List[Dict[str, Any]] = []
    seen_remote_keys: Set[str] = set()
    for s in norm_sources:
        if s.get("is_remote_model"):
            rm_name = s.get("target_model_name") or s.get("database") or "Remote Semantic Model"
            rm_key = rm_name.strip().lower()
            if rm_key not in seen_remote_keys:
                seen_remote_keys.add(rm_key)
                remote_sources.append(s)
    return norm_sources, remote_sources


def normalize_etl_source_key(s_norm: Dict[str, Any]) -> Tuple[Any, ...]:
    """
    Computes a stable deduplication key for a normalized ETL physical or remote semantic model source.
    """
    if s_norm.get("is_remote_model"):
        rm_name = (s_norm.get("target_model_name") or s_norm.get("database") or "").strip().lower()
        return ("REMOTE_MODEL", (s_norm.get("server") or "").strip().lower(), rm_name, "", "")
    return (
        s_norm.get("source_type"),
        s_norm.get("server"),
        s_norm.get("database"),
        s_norm.get("schema"),
        s_norm.get("item") or s_norm.get("endpoint_or_path"),
    )


def collect_etl_data_sources(
    model_data: Any,
    tables: List[Dict[str, Any]],
    exprs: List[Dict[str, Any]],
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
) -> Dict[Tuple[Any, ...], Dict[str, Any]]:
    """
    Consolidates and deduplicates physical/remote data sources across tables and expressions,
    tracking feeding target pipelines for each normalized source entry.
    """
    sources_map: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    up_models = get_model_upstream_summaries(model_data, config, route_manifest=route_manifest)
    up_names = {m.get("name", "") for m in up_models}

    def _register_source(raw_s: Any, target_names: List[str]) -> None:
        s_norm = normalize_data_source_entry(
            raw_s, model_data, config, up_names=up_names, route_manifest=route_manifest
        )
        key = normalize_etl_source_key(s_norm)
        if key not in sources_map:
            sources_map[key] = {
                "source": s_norm,
                "targets": [],
            }
        for tn in target_names:
            if tn and tn not in sources_map[key]["targets"]:
                sources_map[key]["targets"].append(tn)

    for t in (tables or []):
        t_name = t.get("name")
        for s in t.get("root_data_sources", []):
            _register_source(s, [t_name] if t_name else [])

    for e in (exprs or []):
        q_name = e.get("query_name", e.get("name"))
        down_tbls = [
            dt for dt in (e.get("downstream_tables") or [])
            if not (config is not None and hasattr(config, "is_table_excluded") and config.is_table_excluded(dt))
        ]
        targets = ([q_name] if q_name else []) + down_tbls
        for s in e.get("root_sources", []):
            _register_source(s, targets)

    return sources_map


def collect_upstream_model_flows(
    model_data: Any,
    exprs: List[Dict[str, Any]],
    inherited_tables: List[Dict[str, Any]],
    config: Optional[Any] = None,
    route_manifest: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Builds deduplicated upstream semantic model lineage flows across DirectQuery / composite expressions
    plus fallback flows for orphan inherited tables grouped by upstream model name.
    """
    up_models = get_model_upstream_summaries(model_data, config, route_manifest=route_manifest)
    up_names = {m.get("name", "") for m in up_models}

    remote_flows: List[Dict[str, Any]] = []
    covered_tables: Set[str] = set()

    for e in sorted(exprs or [], key=lambda x: x.get("query_name", x.get("name", ""))):
        q_name = e.get("query_name") or e.get("name") or "Expression"
        norm_srcs = [
            normalize_data_source_entry(s, model_data, config, up_names=up_names, route_manifest=route_manifest)
            for s in (e.get("root_sources") or [])
        ]
        rem_srcs = [s for s in norm_srcs if s.get("is_remote_model")]
        if not rem_srcs:
            continue
        q_low = q_name.strip().strip("'\"").lower()
        fed_set: Set[str] = {
            dt for dt in (e.get("downstream_tables") or [])
            if not (config is not None and hasattr(config, "is_table_excluded") and config.is_table_excluded(dt))
        }
        for t in (inherited_tables or []):
            t_src = (t.get("inherited_expression_source") or "").strip().strip("'\"").lower()
            if t_src and t_src == q_low and t.get("name"):
                fed_set.add(t["name"])
        fed_tables = sorted(fed_set)
        covered_tables.update(fed_tables)

        seen_models: Set[str] = set()
        for rs in rem_srcs:
            m_name = rs.get("target_model_name") or rs.get("database") or "Remote Semantic Model"
            m_key = m_name.strip().lower()
            if m_key in seen_models:
                continue
            seen_models.add(m_key)
            remote_flows.append({
                "model_name": m_name,
                "expression": q_name,
                "tables": fed_tables,
            })

    orphan_by_model: Dict[str, List[str]] = {}
    for t in (inherited_tables or []):
        t_name = t.get("name")
        if not t_name or t_name in covered_tables:
            continue
        m_name = t.get("inherited_model_name") or "Remote Semantic Model"
        orphan_by_model.setdefault(m_name, []).append(t_name)
    for m_name, t_list in sorted(orphan_by_model.items()):
        remote_flows.append({
            "model_name": m_name,
            "expression": "DirectQuery",
            "tables": sorted(t_list),
        })

    return remote_flows



