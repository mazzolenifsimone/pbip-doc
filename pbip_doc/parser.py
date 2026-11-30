"""
PBIP Semantic Model Parser.
Supports both TMDL (Tabular Model Definition Language) directory structures
and TMSL (model.bim) JSON files.
Vanilla Python implementation.
"""

import json
import os
import re
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any

from .model_schema import (
    PBIPSemanticModel,
    TableDefinition,
    PartitionDefinition,
    ColumnDefinition,
    RelationshipDefinition,
    MeasureDefinition,
    CalculationItemDefinition,
    HierarchyLevelDefinition,
    HierarchyDefinition,
    FunctionDefinition,
    FunctionParameter,
    PerspectiveDefinition,
    CultureDefinition,
    IncrementalRefreshPolicy,
    TableRole,
    TableRoleClassification,
    PowerQuerySource,
    UpstreamModelSummary,
    compute_upstream_models,
    RE_DIRECTQUERY_AS_SOURCE,
    PBI_ENDPOINT_MARKERS,
    FABRIC_DIRECTLAKE_ENDPOINT_MARKERS,
    FABRIC_DIRECTLAKE_SOURCE_TYPES,
    STORAGE_MODE_DISPLAY_MAP,
    extract_external_measure_metadata,
    extract_inherited_model_from_source,
)
from .m_lineage import MLineageResolver
from .star_schema import StarSchemaResolver
from .measure_analyzer import MeasureDependencyResolver
from .tmdl_lexer import (
    TMDLBlock,
    parse_tmdl,
    find_blocks,
    find_first_block,
    unquote_tmdl_name,
    clean_multiline_code,
    clean_tmdl_description,
)
from .dax_lexer import tokenize_dax, unescape_dax_table, unescape_dax_bracket


def _clean_lineage_tag(raw: Optional[Any]) -> Optional[str]:
    """Cleans a TMDL/TMSL lineageTag or sourceLineageTag string, returning None if empty."""
    if not raw:
        return None
    cleaned = str(raw).strip().strip("'\"")
    return cleaned if cleaned else None


_PARTITION_MODE_MAP = {
    "import": "import",
    "directquery": "directQuery",
    "dual": "dual",
    "directlake": "directLake",
    "calculated": "calculated",
    "calculationgroup": "calculationGroup",
    "default": "default",
    "push": "push",
}

_STORAGE_MODE_ORDER = ("Import", "DirectQuery", "Dual", "DirectLake", "Push")

_FABRIC_DIRECTLAKE_M_CALLS = (
    "azurestorage.datalake",
    "lakehouse.contents",
    "warehouse.contents",
    "fabric.lakehouse",
)


def _normalize_partition_mode(raw_mode: Optional[str], source_type: str = "") -> str:
    """Normalizes TOM/TMDL partition mode into canonical camelCase string."""
    if raw_mode is not None:
        cleaned = str(raw_mode).strip().strip("'\"")
        if cleaned:
            return _PARTITION_MODE_MAP.get(cleaned.lower(), cleaned)
    st_low = (source_type or "").strip().lower()
    if st_low == "calculated":
        return "calculated"
    if st_low == "calculationgroup":
        return "calculationGroup"
    if st_low == "entity":
        return "default"
    return "import"


def _parse_optional_int(val: Any) -> Optional[int]:
    """Safely converts a raw property value to int, returning None if invalid or absent."""
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return None


def _extract_bim_format_string_definition(raw_val: Any) -> Optional[str]:
    """Extracts the DAX expression string from a TMSL formatStringDefinition object or string."""
    if isinstance(raw_val, dict):
        expr = raw_val.get("expression", "")
        if isinstance(expr, list):
            expr = "\n".join(expr)
        cleaned = str(expr).strip() if expr is not None else ""
        return cleaned or None
    if isinstance(raw_val, str):
        cleaned = raw_val.strip()
        return cleaned or None
    return None


def _compute_table_storage_mode(
    source_type: str,
    partitions: List[PartitionDefinition],
    incremental_refresh_policy: Optional[IncrementalRefreshPolicy] = None,
) -> str:
    """
    Deterministically computes human-readable canonical storage_mode for a table
    from its source_type, partitions, and optional incremental_refresh_policy.
    """
    if source_type == "CalculationGroup":
        return "CalculationGroup"
    if source_type == "CalculatedTable":
        return "Calculated"

    raw_modes: List[str] = []
    for part in (partitions or []):
        m = part.mode or "default"
        if source_type == "DirectLake" and part.source_type == "entity" and m in ("default", "directQuery"):
            m = "directLake"
        raw_modes.append(m)

    explicit_modes = [m for m in raw_modes if m != "default"]
    distinct_display: List[str] = []
    seen = set()
    for m in explicit_modes:
        disp = STORAGE_MODE_DISPLAY_MAP.get(m, m)
        if disp not in seen:
            seen.add(disp)
            distinct_display.append(disp)

    if not distinct_display:
        if source_type == "DirectLake":
            distinct_display = ["DirectLake"]
        elif source_type == "InheritedEntity":
            distinct_display = ["DirectQuery"]
        else:
            distinct_display = ["Import"]

    if len(distinct_display) == 1:
        single = distinct_display[0]
        if (
            incremental_refresh_policy is not None
            and getattr(incremental_refresh_policy, "is_enabled", False)
            and str(getattr(incremental_refresh_policy, "mode", "") or "").strip().lower() == "hybrid"
            and single == "Import"
        ):
            return "Hybrid (Import + DirectQuery)"
        return single

    ordered = [m for m in _STORAGE_MODE_ORDER if m in distinct_display]
    remaining = sorted(m for m in distinct_display if m not in _STORAGE_MODE_ORDER)
    combined = ordered + remaining
    return f"Hybrid ({' + '.join(combined)})"


def _classify_entity_table(
    tbl: TableDefinition,
    expr_node: Optional[Any],
    src_expr_name: str,
    schema_name: Optional[str],
) -> str:
    """
    3-level resilient classification of entity-partitioned tables into 'DirectLake' vs 'InheritedEntity':
      Level 1: Explicit TOM mode == 'directLake' (or pre-tagged DirectLake).
      Level 2: M AST / root_sources inspection of expressionSource in m_resolver.nodes.
      Level 3: Deterministic fallback when expressions.tmdl is absent or expressionSource is opaque.
    """
    entity_parts = [p for p in (tbl.partitions or []) if p.source_type == "entity"]

    # Level 1: Explicit TOM mode (or programmatic DirectLake table without partitions)
    if any(p.mode == "directLake" for p in entity_parts) or (not entity_parts and tbl.source_type == "DirectLake"):
        return "DirectLake"

    # Level 2: AST M inspection of expressionSource in m_resolver.nodes
    if expr_node is not None:
        expr_m_low = (getattr(expr_node, "full_m_expression", "") or "").lower()
        root_srcs = getattr(expr_node, "root_sources", None) or []

        has_as_or_pbi_source = any(
            (getattr(s, "source_type", "") or "").upper() in ("ANALYSIS_SERVICES", "POWERBI_SEMANTIC_MODEL")
            or bool(getattr(s, "is_remote_model", False))
            for s in root_srcs
        )
        has_pbi_marker = any(marker in expr_m_low for marker in PBI_ENDPOINT_MARKERS)
        if has_as_or_pbi_source or has_pbi_marker:
            return "InheritedEntity"

        has_fabric_source = any(
            (getattr(s, "source_type", "") or "").upper() in FABRIC_DIRECTLAKE_SOURCE_TYPES
            for s in root_srcs
        )
        has_fabric_marker = (
            any(marker in expr_m_low for marker in FABRIC_DIRECTLAKE_ENDPOINT_MARKERS)
            or any(fn_call in expr_m_low for fn_call in _FABRIC_DIRECTLAKE_M_CALLS)
        )
        if has_fabric_source or has_fabric_marker:
            return "DirectLake"

    # Level 3: Deterministic fallback
    is_dq_as_expr = bool(src_expr_name and RE_DIRECTQUERY_AS_SOURCE.search(src_expr_name))
    if is_dq_as_expr:
        return "InheritedEntity"

    if any(p.mode == "directQuery" for p in entity_parts):
        return "InheritedEntity"

    if schema_name:
        return "DirectLake"

    return "InheritedEntity"


def _infer_provisional_table_source(
    partitions: List[PartitionDefinition],
    is_calc_group: bool,
    fallback_source_type: str = "PowerQuery",
) -> Tuple[str, bool]:
    """
    DRY provisional table source_type and is_inherited inference shared by TMSL and TMDL parsers.
    Tables with mixed partitions (e.g. m + entity) remain PowerQuery (not inherited).
    """
    if is_calc_group:
        return "CalculationGroup", False
    has_m = any(p.source_type in ("m", "policyRange") for p in partitions)
    has_calc = any(p.source_type == "calculated" for p in partitions)
    ent_parts = [p for p in partitions if p.source_type == "entity"]

    if ent_parts and not has_m and not has_calc:
        first_schema = ent_parts[0].schema_name
        first_expr_src = ent_parts[0].expression_source or ""
        is_dq_as = bool(first_expr_src and RE_DIRECTQUERY_AS_SOURCE.search(first_expr_src))
        if any(p.mode == "directLake" for p in ent_parts) or (
            first_schema and not is_dq_as and not any(p.mode == "directQuery" for p in ent_parts)
        ):
            return "DirectLake", False
        return "InheritedEntity", True
    if has_m:
        return "PowerQuery", False
    if has_calc:
        return "CalculatedTable", False
    return fallback_source_type, False


def _normalize_relationship_endpoints(
    from_t: str,
    from_c: str,
    to_t: str,
    to_c: str,
    from_card_raw: Optional[str],
    to_card_raw: Optional[str],
    explicit_cardinality: Optional[str] = None,
) -> Tuple[str, str, str, str, str]:
    """
    Normalizes relationship cardinality and endpoint direction (Many -> One)
    per Microsoft TMDL/TMSL specification:
    - Omitted fromCardinality defaults to 'many'.
    - Omitted toCardinality defaults to 'one'.
    """
    raw_from = (from_card_raw or "").strip().lower()
    raw_to = (to_card_raw or "").strip().lower()

    if raw_from or raw_to:
        from_card = raw_from or "many"
        to_card = raw_to or "one"
        if from_card == "one" and to_card == "one":
            return from_t, from_c, to_t, to_c, "1:1"
        if from_card == "many" and to_card == "many":
            return from_t, from_c, to_t, to_c, "N:N"
        if from_card == "one" and to_card == "many":
            # Normalize so from_table is Many (child/FK) and to_table is One (parent/PK)
            return to_t, to_c, from_t, from_c, "1:N"
        return from_t, from_c, to_t, to_c, "1:N"

    card_map = {
        "OneToMany": "1:N",
        "1:N": "1:N",
        "ManyToOne": "1:N",
        "N:1": "1:N",
        "OneToOne": "1:1",
        "1:1": "1:1",
        "ManyToMany": "N:N",
        "N:N": "N:N",
    }
    cardinality = card_map.get(explicit_cardinality or "1:N", explicit_cardinality or "1:N")
    return from_t, from_c, to_t, to_c, cardinality


class PBIPParser:
    """
    Parses a PBIP semantic model from either a directory (TMDL/BIM) or a single BIM file.
    Orchestrates M Lineage, Star Schema, and Measure dependency resolution.
    Supports table exclusion configuration (e.g. LocalDateTable_*, DateTableTemplate_*).
    """

    def __init__(self, config: Optional[Any] = None):
        self.config = config

    def parse(self, target_path: str, config: Optional[Any] = None) -> PBIPSemanticModel:
        """
        Auto-detects format (TMDL directory vs BIM JSON file) and executes extraction.
        Applies table exclusion filters from config (e.g. auto date/time tables).
        """
        active_config = config or self.config
        if active_config is None:
            from .docgen.config import DocGenConfig
            base_dir = target_path if os.path.isdir(target_path) else os.path.dirname(target_path)
            active_config = DocGenConfig.find_and_load_default(base_dir)
        self.active_config = active_config

        path = Path(target_path)
        model: PBIPSemanticModel

        if path.is_file() and (path.suffix.lower() == ".json" or path.name.lower() == "model.bim"):
            model = self.parse_bim_file(str(path))
        elif path.is_dir():
            # Check if there is a definition/ subfolder (TMDL standard)
            tmdl_dir = path / "definition"
            if tmdl_dir.exists() and (tmdl_dir / "tables").exists():
                model = self.parse_tmdl_dir(str(tmdl_dir), model_name=path.stem)
            # Check if target_path is itself the definition folder
            elif (path / "tables").exists():
                model = self.parse_tmdl_dir(str(path), model_name=path.parent.stem)
            # Check for model.bim inside directory
            elif (path / "model.bim").exists():
                model = self.parse_bim_file(str(path / "model.bim"))
            else:
                # Recursive search for definition or model.bim
                found = False
                for sub in path.rglob("definition"):
                    if sub.is_dir() and (sub / "tables").exists():
                        model = self.parse_tmdl_dir(str(sub), model_name=path.stem)
                        found = True
                        break
                if not found:
                    for bim in path.rglob("model.bim"):
                        model = self.parse_bim_file(str(bim))
                        found = True
                        break
                if not found:
                    raise FileNotFoundError(
                        f"Could not find valid TMDL directory (with 'tables/' folder) or model.bim in: {target_path}"
                    )
        else:
            raise FileNotFoundError(f"Path not found: {target_path}")

        # Filter out auto-generated or user-excluded tables
        if active_config:
            model.filter_excluded_tables(active_config.is_table_excluded)

        return model

    # =========================================================================
    # BIM / TMSL Parser
    # =========================================================================

    def parse_bim_file(self, bim_path: str) -> PBIPSemanticModel:
        """Parses standard model.bim JSON format."""
        with open(bim_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        return self.parse_bim_dict(data, model_name=Path(bim_path).stem)

    def parse_bim_dict(self, data: Dict[str, Any], model_name: str = "SemanticModel") -> PBIPSemanticModel:
        """Parses model.bim JSON dictionary."""
        model_data = data.get("model", data)
        culture = model_data.get("culture") or "en-US"
        compat_level = data.get("compatibilityLevel", 1550)
        default_pbi_version = model_data.get("defaultPowerBIDataSourceVersion")
        raw_discourage = model_data.get("discourageImplicitMeasures")
        discourage_implicit = raw_discourage if isinstance(raw_discourage, bool) else None
        source_query_culture = model_data.get("sourceQueryCulture")

        tables: List[TableDefinition] = []
        relationships: List[RelationshipDefinition] = []
        measures: List[MeasureDefinition] = []
        raw_queries: Dict[str, Dict[str, Any]] = {}

        # 1. Parse Shared Expressions (M staging / parameters)
        for expr in model_data.get("expressions", []):
            q_name = expr.get("name", "")
            raw_m = expr.get("expression", "")
            if isinstance(raw_m, list):
                raw_m = "\n".join(raw_m)
            raw_queries[q_name] = {
                "m_code": raw_m,
                "target_table": None,
                "is_staging": True,
                "description": expr.get("description"),
                "lineage_tag": expr.get("lineageTag"),
                "query_group": expr.get("queryGroup"),
                "kind": expr.get("kind", "m"),
            }

        # 2. Parse Tables, Columns, Measures, and Table Partitions (M)
        for tbl in model_data.get("tables", []):
            t_name = tbl.get("name", "")
            description = tbl.get("description")
            is_hidden = tbl.get("isHidden", False)

            # Columns
            cols: List[ColumnDefinition] = []
            for col in tbl.get("columns", []):
                col_name = col.get("name", "")
                data_type = col.get("dataType", "string")
                is_col_hidden = col.get("isHidden", False)
                is_key = col.get("isKey", False)
                format_string = col.get("formatString")
                col_desc = col.get("description")
                col_expr = col.get("expression")
                if isinstance(col_expr, list):
                    col_expr = "\n".join(col_expr)
                is_calculated = (
                    col.get("type", "").lower() == "calculated"
                    or (col_expr is not None and len(str(col_expr).strip()) > 0)
                )
                display_folder = col.get("displayFolder")
                col_data_cat = col.get("dataCategory")

                source_column = col.get("sourceColumn")
                sort_by_column = col.get("sortByColumn")
                summarize_by = col.get("summarizeBy")
                col_lineage_tag = _clean_lineage_tag(col.get("lineageTag"))
                col_source_lineage_tag = _clean_lineage_tag(col.get("sourceLineageTag"))
                cols.append(
                    ColumnDefinition(
                        name=col_name,
                        data_type=data_type,
                        is_hidden=is_col_hidden,
                        is_key=is_key,
                        is_calculated=is_calculated,
                        format_string=format_string,
                        data_category=col_data_cat,
                        description=col_desc,
                        expression=col_expr,
                        display_folder=display_folder,
                        sort_by_column=sort_by_column,
                        summarize_by=summarize_by,
                        source_column=source_column,
                        origin="dax" if is_calculated else "source",
                        lineage_tag=col_lineage_tag,
                        source_lineage_tag=col_source_lineage_tag,
                    )
                )

            # Partitions (Power Query M, Calculated, DirectLake, or Inherited Entity)
            partitions: List[PartitionDefinition] = []
            source_type = "PowerQuery"
            table_m_code = ""
            table_expression = None
            is_inherited = False
            inherited_entity_name = None
            inherited_expression_source = None

            for idx_p, part in enumerate(tbl.get("partitions", [])):
                part_name = part.get("name") or f"{t_name}_Partition_{idx_p + 1}"
                part_source = part.get("source", {})
                if not isinstance(part_source, dict):
                    part_source = {}
                p_type_raw = str(part_source.get("type", "") or "").strip()
                p_type = p_type_raw.lower()
                raw_mode = part.get("mode")
                part_state = part.get("state")

                query_body = part_source.get("query", "")
                if isinstance(query_body, list):
                    query_body = "\n".join(query_body)

                expr_body = part_source.get("expression", "")
                if isinstance(expr_body, list):
                    expr_body = "\n".join(expr_body)

                if p_type == "entity" or "entityName" in part_source:
                    raw_ent = part_source.get("entityName", t_name)
                    ent_name = str(raw_ent).strip().strip("'\"") if raw_ent else t_name
                    raw_schema = part_source.get("schemaName")
                    schema_name = str(raw_schema).strip().strip("'\"") if raw_schema else None
                    raw_exp = part_source.get("expressionSource")
                    exp_src = str(raw_exp).strip().strip("'\"") if raw_exp else None
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="entity")
                    partitions.append(
                        PartitionDefinition(
                            name=part_name,
                            mode=norm_mode,
                            source_type="entity",
                            entity_name=ent_name,
                            schema_name=schema_name,
                            expression_source=exp_src,
                            state=part_state,
                        )
                    )
                    if not inherited_entity_name:
                        inherited_entity_name = ent_name
                    if not inherited_expression_source and exp_src:
                        inherited_expression_source = exp_src
                elif p_type in ("m", "policyrange") or (p_type != "calculated" and "let" in query_body):
                    m_candidate = expr_body or query_body
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="m")
                    partitions.append(
                        PartitionDefinition(
                            name=part_name,
                            mode=norm_mode,
                            source_type="policyRange" if p_type == "policyrange" else "m",
                            m_expression=m_candidate.strip() if m_candidate and m_candidate.strip() else None,
                            state=part_state,
                        )
                    )
                    if not table_m_code and m_candidate and m_candidate.strip():
                        table_m_code = m_candidate
                elif p_type == "calculated" or expr_body:
                    calc_candidate = (expr_body or query_body).strip()
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="calculated")
                    partitions.append(
                        PartitionDefinition(
                            name=part_name,
                            mode=norm_mode,
                            source_type="calculated",
                            dax_expression=calc_candidate or None,
                            state=part_state,
                        )
                    )
                    if not table_expression and calc_candidate:
                        table_expression = calc_candidate
                elif p_type == "calculationgroup":
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="calculationGroup")
                    partitions.append(
                        PartitionDefinition(
                            name=part_name,
                            mode=norm_mode,
                            source_type="calculationGroup",
                            state=part_state,
                        )
                    )
                else:
                    norm_mode = _normalize_partition_mode(raw_mode, source_type=p_type or "query")
                    partitions.append(
                        PartitionDefinition(
                            name=part_name,
                            mode=norm_mode,
                            source_type=p_type_raw or "query",
                            m_expression=query_body.strip() if query_body and query_body.strip() else None,
                            state=part_state,
                        )
                    )

            source_type, is_inherited = _infer_provisional_table_source(
                partitions,
                is_calc_group=bool(tbl.get("calculationGroup")),
                fallback_source_type=source_type,
            )

            if table_m_code:
                raw_queries[t_name] = {
                    "m_code": table_m_code,
                    "target_table": t_name,
                    "is_staging": False,
                }

            # Measures
            for m in tbl.get("measures", []):
                m_name = m.get("name", "")
                m_expr = m.get("expression", "")
                if isinstance(m_expr, list):
                    m_expr = "\n".join(m_expr)
                m_format = m.get("formatString")
                m_format_def = _extract_bim_format_string_definition(m.get("formatStringDefinition"))
                m_desc = m.get("description")
                m_hidden = m.get("isHidden", False)
                m_folder = m.get("displayFolder")

                is_ext = bool(re.search(r'^\s*EXTERNALMEASURE\s*\(', m_expr, re.IGNORECASE))
                m_lineage_tag = _clean_lineage_tag(m.get("lineageTag"))
                m_source_lineage_tag = _clean_lineage_tag(m.get("sourceLineageTag"))
                inh_m_name = None
                if is_ext:
                    inh_m_name, _ = extract_external_measure_metadata(m_expr, m_name)

                measures.append(
                    MeasureDefinition(
                        name=m_name,
                        table=t_name,
                        dax_expression=m_expr,
                        format_string=m_format,
                        format_string_definition=m_format_def,
                        description=m_desc,
                        is_hidden=m_hidden,
                        display_folder=m_folder,
                        is_inherited=is_ext,
                        is_external_measure=is_ext,
                        inherited_measure_name=inh_m_name,
                        out_of_scope=is_ext,
                        lineage_tag=m_lineage_tag,
                        source_lineage_tag=m_source_lineage_tag,
                    )
                )

            t_refresh_policy = tbl.get("refreshPolicy")
            inc_policy = None
            if t_refresh_policy and isinstance(t_refresh_policy, dict):
                src_expr = t_refresh_policy.get("sourceExpression")
                if isinstance(src_expr, list):
                    src_expr = "\n".join(src_expr)
                poll_expr = t_refresh_policy.get("pollingExpression")
                if isinstance(poll_expr, list):
                    poll_expr = "\n".join(poll_expr)
                inc_policy = IncrementalRefreshPolicy(
                    is_enabled=True,
                    policy_type=t_refresh_policy.get("policyType", "basic"),
                    mode=t_refresh_policy.get("mode", "import"),
                    rolling_window_periods=t_refresh_policy.get("rollingWindowPeriods"),
                    rolling_window_granularity=t_refresh_policy.get("rollingWindowGranularity"),
                    incremental_periods=t_refresh_policy.get("incrementalPeriods") or t_refresh_policy.get("incrementalWindowPeriods"),
                    incremental_granularity=t_refresh_policy.get("incrementalGranularity") or t_refresh_policy.get("incrementalWindowGranularity"),
                    source_expression=src_expr,
                    polling_expression=poll_expr,
                    raw_policy=t_refresh_policy,
                )

            # Calculation Group (TMSL)
            calculation_items: List[CalculationItemDefinition] = []
            calculation_group_precedence: Optional[int] = None
            cg_obj = tbl.get("calculationGroup")
            if isinstance(cg_obj, dict):
                calculation_group_precedence = _parse_optional_int(cg_obj.get("precedence"))
                for ci in cg_obj.get("calculationItems", []):
                    if not isinstance(ci, dict):
                        continue
                    ci_name = ci.get("name", "")
                    if not ci_name:
                        continue
                    ci_expr = ci.get("expression", "")
                    if isinstance(ci_expr, list):
                        ci_expr = "\n".join(ci_expr)
                    ci_expr = str(ci_expr).strip() if ci_expr is not None else ""
                    ci_ord = _parse_optional_int(ci.get("ordinal"))
                    ci_fmt_def = _extract_bim_format_string_definition(ci.get("formatStringDefinition"))
                    ci_desc = ci.get("description")
                    calculation_items.append(
                        CalculationItemDefinition(
                            name=ci_name,
                            expression=ci_expr,
                            ordinal=ci_ord,
                            format_string_definition=ci_fmt_def,
                            description=ci_desc,
                        )
                    )
                calculation_items.sort(key=lambda item: (item.ordinal is None, item.ordinal if item.ordinal is not None else 0))

            # Hierarchies (TMSL)
            hierarchies: List[HierarchyDefinition] = []
            for h in tbl.get("hierarchies", []):
                if not isinstance(h, dict):
                    continue
                h_name = h.get("name", "")
                if not h_name:
                    continue
                levels: List[HierarchyLevelDefinition] = []
                for lvl in h.get("levels", []):
                    if not isinstance(lvl, dict):
                        continue
                    l_name = lvl.get("name", "")
                    if not l_name:
                        continue
                    levels.append(
                        HierarchyLevelDefinition(
                            name=l_name,
                            column=lvl.get("column", "") or "",
                            ordinal=_parse_optional_int(lvl.get("ordinal")),
                            description=lvl.get("description"),
                        )
                    )
                levels.sort(key=lambda lv: (lv.ordinal is None, lv.ordinal if lv.ordinal is not None else 0))
                hierarchies.append(
                    HierarchyDefinition(
                        name=h_name,
                        levels=levels,
                        is_hidden=bool(h.get("isHidden", False)),
                        description=h.get("description"),
                        display_folder=h.get("displayFolder"),
                    )
                )

            t_data_cat = tbl.get("dataCategory")
            t_lineage_tag = _clean_lineage_tag(tbl.get("lineageTag"))
            t_source_lineage_tag = _clean_lineage_tag(tbl.get("sourceLineageTag"))
            table_def = TableDefinition(
                name=t_name,
                role=TableRole.UNKNOWN,
                classification_reasoning=TableRoleClassification(TableRole.UNKNOWN, 0.0),
                columns=cols,
                is_hidden=is_hidden,
                description=description,
                data_category=t_data_cat,
                source_type=source_type,
                storage_mode=_compute_table_storage_mode(source_type, partitions, inc_policy),
                partitions=partitions,
                expression=table_expression,
                incremental_refresh_policy=inc_policy,
                is_inherited=is_inherited,
                inherited_entity_name=inherited_entity_name,
                inherited_expression_source=inherited_expression_source,
                out_of_scope=is_inherited,
                lineage_tag=t_lineage_tag,
                source_lineage_tag=t_source_lineage_tag,
                calculation_items=calculation_items,
                calculation_group_precedence=calculation_group_precedence,
                hierarchies=hierarchies,
            )
            tables.append(table_def)

        # 3. Parse Relationships
        rel_index = 1
        for rel in model_data.get("relationships", []):
            from_t = rel.get("fromTable", "")
            from_c = rel.get("fromColumn", "")
            to_t = rel.get("toTable", "")
            to_c = rel.get("toColumn", "")
            cardinality = rel.get("cardinality", "1:N")
            cross_dir = rel.get("crossFilteringBehavior", "Single")
            is_active = rel.get("isActive", True)
            rel_id = rel.get("name", f"rel_{rel_index}_{from_t}_{to_t}")
            rel_index += 1

            # Standardize cardinality representation
            from_t, from_c, to_t, to_c, cardinality = _normalize_relationship_endpoints(
                from_t,
                from_c,
                to_t,
                to_c,
                rel.get("fromCardinality"),
                rel.get("toCardinality"),
                explicit_cardinality=cardinality,
            )

            relationships.append(
                RelationshipDefinition(
                    id=rel_id,
                    from_table=from_t,
                    from_column=from_c,
                    to_table=to_t,
                    to_column=to_c,
                    cardinality=cardinality,
                    cross_filtering_behavior=cross_dir,
                    is_active=is_active,
                )
            )

        # 4. Parse Functions (if defined in BIM)
        functions: List[FunctionDefinition] = []
        for fn in model_data.get("functions", []):
            fn_name = fn.get("name", "UnnamedFunction")
            fn_expr = fn.get("expression", "")
            if isinstance(fn_expr, list):
                fn_expr = "\n".join(fn_expr)
            fn_desc = fn.get("description")
            fn_type = fn.get("dataType")
            fn_hidden = fn.get("isHidden", False)
            fn_tag = fn.get("lineageTag")

            params: List[FunctionParameter] = []
            for p in fn.get("parameters", []):
                params.append(
                    FunctionParameter(
                        name=p.get("name", "param"),
                        data_type=p.get("dataType"),
                        is_optional=p.get("isOptional", False),
                        default_value=p.get("defaultValue"),
                        description=p.get("description"),
                    )
                )

            sig = ""
            if params:
                param_strs = []
                for p in params:
                    s = p.name
                    if p.data_type:
                        s += f": {p.data_type}"
                    if p.default_value is not None:
                        s += f" = {p.default_value}"
                    param_strs.append(s)
                sig = f"({', '.join(param_strs)})"

            functions.append(
                FunctionDefinition(
                    name=fn_name,
                    expression=fn_expr,
                    parameters=params,
                    parameters_signature=sig,
                    return_type=fn_type,
                    description=fn_desc,
                    is_hidden=fn_hidden,
                    lineage_tag=fn_tag,
                )
            )

        # 6. Parse Perspectives & Cultures (TMSL parity)
        perspectives: List[PerspectiveDefinition] = []
        for p in model_data.get("perspectives", []):
            p_name = p.get("name", "")
            if not p_name:
                continue
            p_tables_raw = p.get("tables", [])
            p_tables = [t.get("name", "") for t in p_tables_raw if t.get("name")]
            perspectives.append(
                PerspectiveDefinition(
                    name=p_name,
                    tables=p_tables,
                    tables_count=len(p_tables),
                    columns_count=sum(len(t.get("columns", [])) for t in p_tables_raw),
                    measures_count=sum(len(t.get("measures", [])) for t in p_tables_raw),
                    hierarchies_count=sum(len(t.get("hierarchies", [])) for t in p_tables_raw),
                    description=p.get("description"),
                )
            )

        def _count_bim_translations(node: Any) -> int:
            if isinstance(node, dict):
                has_tr = any(
                    k in node
                    for k in ("translatedCaption", "translatedDescription", "translatedDisplayFolder")
                )
                cnt = 1 if has_tr else 0
                for v in node.values():
                    cnt += _count_bim_translations(v)
                return cnt
            if isinstance(node, list):
                return sum(_count_bim_translations(item) for item in node)
            return 0

        cultures: List[CultureDefinition] = []
        for c in model_data.get("cultures", []):
            c_name = c.get("name", "")
            if not c_name:
                continue
            tr_count = _count_bim_translations(c.get("translations", {}))
            cultures.append(CultureDefinition(name=c_name, translations_count=tr_count))

        return self._enrich_and_resolve(
            model_name=model_name,
            source_format="BIM",
            compat_level=compat_level,
            culture=culture,
            default_power_bi_data_source_version=default_pbi_version,
            discourage_implicit_measures=discourage_implicit,
            source_query_culture=source_query_culture,
            tables=tables,
            relationships=relationships,
            measures=measures,
            raw_queries=raw_queries,
            functions=functions,
            perspectives=perspectives,
            cultures=cultures,
        )

    # =========================================================================
    # TMDL Parser
    # =========================================================================

    def parse_tmdl_dir(self, definition_dir: str, model_name: str = "SemanticModel") -> PBIPSemanticModel:
        """Parses TMDL definition folder."""
        def_path = Path(definition_dir)
        tables: List[TableDefinition] = []
        relationships: List[RelationshipDefinition] = []
        measures: List[MeasureDefinition] = []
        functions: List[FunctionDefinition] = []
        perspectives: List[PerspectiveDefinition] = []
        cultures: List[CultureDefinition] = []
        raw_queries: Dict[str, Dict[str, Any]] = {}

        compat_level: int = 1600
        compat_found = False
        culture: str = "en-US"
        default_pbi_version: Optional[str] = None
        discourage_implicit: Optional[bool] = None
        source_query_culture: Optional[str] = None

        # 0. Parse database.tmdl and model.tmdl for real model metadata
        db_file = def_path / "database.tmdl"
        if db_file.exists():
            with open(db_file, "r", encoding="utf-8") as f:
                db_roots = parse_tmdl(f.read())
            db_block = find_first_block(db_roots, "database")
            if db_block and "compatibilityLevel" in db_block.properties:
                try:
                    compat_level = int(db_block.properties["compatibilityLevel"].strip())
                    compat_found = True
                except ValueError:
                    pass

        model_file = def_path / "model.tmdl"
        if model_file.exists():
            with open(model_file, "r", encoding="utf-8") as f:
                model_roots = parse_tmdl(f.read())
            model_block = find_first_block(model_roots, "model")
            if model_block:
                raw_culture = model_block.properties.get("culture")
                if raw_culture:
                    culture = unquote_tmdl_name(raw_culture) or "en-US"
                raw_dsv = model_block.properties.get("defaultPowerBIDataSourceVersion")
                if raw_dsv:
                    default_pbi_version = unquote_tmdl_name(raw_dsv)
                raw_sqc = model_block.properties.get("sourceQueryCulture")
                if raw_sqc:
                    source_query_culture = unquote_tmdl_name(raw_sqc)
                if "discourageImplicitMeasures" in model_block.flags:
                    discourage_implicit = True
                elif "discourageImplicitMeasures" in model_block.properties:
                    val_str = model_block.properties["discourageImplicitMeasures"].strip().lower()
                    if val_str in ("true", "false"):
                        discourage_implicit = val_str == "true"
                if not compat_found and "compatibilityLevel" in model_block.properties:
                    try:
                        compat_level = int(model_block.properties["compatibilityLevel"].strip())
                    except ValueError:
                        pass

        # 1. Parse expressions from expressions.tmdl or expressions/*.tmdl
        expr_file = def_path / "expressions.tmdl"
        if expr_file.exists():
            with open(expr_file, "r", encoding="utf-8") as f:
                content = f.read()
            self._parse_tmdl_expressions(content, raw_queries)

        expr_dir = def_path / "expressions"
        if expr_dir.is_dir():
            for e_file in expr_dir.glob("*.tmdl"):
                with open(e_file, "r", encoding="utf-8") as f:
                    content = f.read()
                self._parse_tmdl_expressions(content, raw_queries, default_name=e_file.stem)

        # 2. Parse tables from tables/*.tmdl
        tables_dir = def_path / "tables"
        if tables_dir.exists():
            for t_file in tables_dir.glob("*.tmdl"):
                with open(t_file, "r", encoding="utf-8") as f:
                    content = f.read()
                table_def, tbl_measures, tbl_m_code = self._parse_single_table_tmdl(content, t_file.stem)
                tables.append(table_def)
                measures.extend(tbl_measures)
                if tbl_m_code:
                    raw_queries[table_def.name] = {
                        "m_code": tbl_m_code,
                        "target_table": table_def.name,
                        "is_staging": False,
                    }

        # 3. Parse relationships.tmdl
        rel_file = def_path / "relationships.tmdl"
        if rel_file.exists():
            with open(rel_file, "r", encoding="utf-8") as f:
                content = f.read()
            relationships = self._parse_tmdl_relationships(content)

        # 4. Parse functions from functions.tmdl or definition/functions.tmdl
        fn_candidates = [
            def_path / "functions.tmdl",
            def_path.parent / "functions.tmdl",
        ]
        fn_candidates.extend(list(def_path.glob("**/functions.tmdl")))
        if (def_path / "functions").is_dir():
            fn_candidates.extend(list((def_path / "functions").glob("*.tmdl")))

        seen_fn_files = set()
        for fn_file in fn_candidates:
            try:
                resolved = fn_file.resolve()
            except Exception:
                resolved = fn_file
            if fn_file.exists() and resolved not in seen_fn_files:
                seen_fn_files.add(resolved)
                with open(fn_file, "r", encoding="utf-8") as f:
                    f_content = f.read()
                parsed_fns = self._parse_tmdl_functions(f_content)
                functions.extend(parsed_fns)

        # 5. Parse perspectives from perspectives.tmdl or perspectives/*.tmdl
        seen_perspectives: set = set()
        persp_file = def_path / "perspectives.tmdl"
        if persp_file.exists():
            with open(persp_file, "r", encoding="utf-8") as f:
                for p in self._parse_tmdl_perspectives(f.read()):
                    if p.name not in seen_perspectives:
                        seen_perspectives.add(p.name)
                        perspectives.append(p)

        persp_dir = def_path / "perspectives"
        if persp_dir.is_dir():
            for p_file in sorted(persp_dir.glob("*.tmdl")):
                with open(p_file, "r", encoding="utf-8") as f:
                    for p in self._parse_tmdl_perspectives(f.read(), default_name=p_file.stem):
                        if p.name not in seen_perspectives:
                            seen_perspectives.add(p.name)
                            perspectives.append(p)

        # 6. Parse cultures from cultures.tmdl or cultures/*.tmdl
        seen_cultures: set = set()
        cult_file = def_path / "cultures.tmdl"
        if cult_file.exists():
            with open(cult_file, "r", encoding="utf-8") as f:
                for c in self._parse_tmdl_cultures(f.read()):
                    if c.name not in seen_cultures:
                        seen_cultures.add(c.name)
                        cultures.append(c)

        cult_dir = def_path / "cultures"
        if cult_dir.is_dir():
            for c_file in sorted(cult_dir.glob("*.tmdl")):
                with open(c_file, "r", encoding="utf-8") as f:
                    for c in self._parse_tmdl_cultures(f.read(), default_name=c_file.stem):
                        if c.name not in seen_cultures:
                            seen_cultures.add(c.name)
                            cultures.append(c)

        return self._enrich_and_resolve(
            model_name=model_name,
            source_format="TMDL",
            compat_level=compat_level,
            culture=culture,
            default_power_bi_data_source_version=default_pbi_version,
            discourage_implicit_measures=discourage_implicit,
            source_query_culture=source_query_culture,
            tables=tables,
            relationships=relationships,
            measures=measures,
            raw_queries=raw_queries,
            functions=functions,
            perspectives=perspectives,
            cultures=cultures,
        )

    def _parse_tmdl_perspectives(
        self, content: str, default_name: Optional[str] = None
    ) -> List[PerspectiveDefinition]:
        """Extracts perspectives from perspectives.tmdl or perspectives/*.tmdl."""
        roots = parse_tmdl(content)
        p_blocks = find_blocks(roots, "perspective", recursive=True)
        res: List[PerspectiveDefinition] = []
        for pb in p_blocks:
            p_name = pb.name or default_name or ""
            if not p_name:
                continue
            p_tables: List[str] = []
            cols_count = 0
            meas_count = 0
            hier_count = 0
            for pt in find_blocks(pb.children, "perspectiveTable", recursive=False):
                if pt.name and pt.name not in p_tables:
                    p_tables.append(pt.name)
                cols_count += len(find_blocks(pt.children, "perspectiveColumn", recursive=False))
                meas_count += len(find_blocks(pt.children, "perspectiveMeasure", recursive=False))
                hier_count += len(find_blocks(pt.children, "perspectiveHierarchy", recursive=False))
            desc = clean_tmdl_description(pb.properties.get("description")) or pb.doc_comment
            res.append(
                PerspectiveDefinition(
                    name=p_name,
                    tables=p_tables,
                    tables_count=len(p_tables),
                    columns_count=cols_count,
                    measures_count=meas_count,
                    hierarchies_count=hier_count,
                    description=desc,
                )
            )
        return res

    def _parse_tmdl_cultures(
        self, content: str, default_name: Optional[str] = None
    ) -> List[CultureDefinition]:
        """Extracts cultures and translation counts from cultures.tmdl or cultures/*.tmdl."""
        roots = parse_tmdl(content)
        c_blocks = find_blocks(roots, "cultureInfo", recursive=True)
        if not c_blocks:
            c_blocks = find_blocks(roots, "culture", recursive=True)

        def _count_translated_nodes(block: TMDLBlock) -> int:
            has_tr = any(
                k in block.properties for k in ("caption", "description", "displayFolder")
            )
            cnt = 1 if has_tr else 0
            for child in block.children:
                cnt += _count_translated_nodes(child)
            return cnt

        res: List[CultureDefinition] = []
        for cb in c_blocks:
            c_name = cb.name or default_name or ""
            if not c_name:
                continue
            tr_blocks = find_blocks(cb.children, "translations", recursive=False)
            tr_count = sum(_count_translated_nodes(tb) for tb in tr_blocks)
            res.append(CultureDefinition(name=c_name, translations_count=tr_count))
        return res

    def _parse_tmdl_expressions(self, content: str, raw_queries: Dict[str, Dict[str, Any]], default_name: Optional[str] = None):
        """Extracts shared queries from expressions.tmdl or definition/expressions/*.tmdl using TMDLBlock parser."""
        roots = parse_tmdl(content)
        expr_blocks = find_blocks(roots, "expression", recursive=True)
        if not expr_blocks and roots:
            for r in roots:
                if r.expression or r.properties.get("source"):
                    expr_blocks.append(r)

        for eb in expr_blocks:
            q_name = eb.name or default_name or "Expression"
            m_code = eb.expression or eb.properties.get("source", "")
            description = clean_tmdl_description(eb.properties.get("description")) or eb.doc_comment
            lineage_tag = eb.properties.get("lineageTag")
            query_group = eb.properties.get("queryGroup")

            raw_queries[q_name] = {
                "m_code": m_code.strip() if m_code else "",
                "target_table": None,
                "is_staging": True,
                "description": description,
                "lineage_tag": lineage_tag,
                "query_group": query_group,
            }

    def _parse_single_table_tmdl(self, content: str, default_name: str) -> Tuple[TableDefinition, List[MeasureDefinition], str]:
        """Parses a table .tmdl file into columns, measures, and M code using TMDLBlock parser."""
        roots = parse_tmdl(content)
        tbl_block = find_first_block(roots, "table", recursive=True)

        table_name = default_name
        description = None
        is_hidden = False
        source_type = "PowerQuery"
        table_expression = None
        table_doc = None
        table_data_cat = None
        table_lineage_tag = None
        table_source_lineage_tag = None

        if tbl_block:
            table_name = tbl_block.name or default_name
            table_doc = tbl_block.doc_comment
            description = clean_tmdl_description(tbl_block.properties.get("description")) or table_doc
            is_hidden = "isHidden" in tbl_block.flags
            table_data_cat = tbl_block.properties.get("dataCategory")
            table_lineage_tag = _clean_lineage_tag(tbl_block.properties.get("lineageTag"))
            table_source_lineage_tag = _clean_lineage_tag(tbl_block.properties.get("sourceLineageTag"))
            if tbl_block.expression:
                source_type = "CalculatedTable"
                table_expression = tbl_block.expression

        columns: List[ColumnDefinition] = []
        measures: List[MeasureDefinition] = []
        partitions: List[PartitionDefinition] = []
        calculation_items: List[CalculationItemDefinition] = []
        calculation_group_precedence: Optional[int] = None
        hierarchies: List[HierarchyDefinition] = []
        table_m_code = ""
        is_inherited = False
        inherited_entity_name = None
        inherited_expression_source = None

        children = tbl_block.children if tbl_block else roots

        # 1. Partitions & source detection
        part_idx = 0
        for child in children:
            if child.keyword == "partition":
                part_idx += 1
                p_name = child.name or f"{table_name}_Partition_{part_idx}"
                p_inline_raw = (child.inline_value or "").strip()
                p_inline = p_inline_raw.lower()
                raw_mode = child.properties.get("mode")
                part_state = child.properties.get("state")

                entity_props = dict(child.properties)
                source_block = next((c for c in child.children if c.keyword == "source"), None)
                if source_block:
                    entity_props.update(source_block.properties)

                # Entity partition (DirectLake / DirectQuery Composite)
                if p_inline == "entity" or "entityName" in entity_props:
                    raw_ent = entity_props.get("entityName")
                    ent_name = unquote_tmdl_name(raw_ent) if raw_ent else table_name
                    raw_schema = entity_props.get("schemaName")
                    schema_name = unquote_tmdl_name(raw_schema) if raw_schema else None
                    raw_exp = entity_props.get("expressionSource")
                    exp_src = str(raw_exp).strip().strip("'\"") if raw_exp else None
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="entity")
                    partitions.append(
                        PartitionDefinition(
                            name=p_name,
                            mode=norm_mode,
                            source_type="entity",
                            entity_name=ent_name,
                            schema_name=schema_name,
                            expression_source=exp_src,
                            state=part_state,
                        )
                    )
                    if not inherited_entity_name:
                        inherited_entity_name = ent_name
                    if not inherited_expression_source and exp_src:
                        inherited_expression_source = exp_src
                # M / PolicyRange Partition
                elif p_inline in ("m", "policyrange") or "let" in child.properties.get("source", ""):
                    m_src = child.properties.get("source", "")
                    if not m_src and source_block and source_block.expression:
                        m_src = source_block.expression
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="m")
                    partitions.append(
                        PartitionDefinition(
                            name=p_name,
                            mode=norm_mode,
                            source_type="policyRange" if p_inline == "policyrange" else "m",
                            m_expression=m_src.strip() if m_src and m_src.strip() else None,
                            state=part_state,
                        )
                    )
                    if not table_m_code and m_src and m_src.strip():
                        table_m_code = m_src
                # CalculationGroup partition
                elif p_inline == "calculationgroup":
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="calculationGroup")
                    partitions.append(
                        PartitionDefinition(
                            name=p_name,
                            mode=norm_mode,
                            source_type="calculationGroup",
                            state=part_state,
                        )
                    )
                # Calculated partition
                elif p_inline == "calculated" or child.properties.get("source") or child.expression:
                    calc_expr = child.properties.get("source") or child.expression
                    norm_mode = _normalize_partition_mode(raw_mode, source_type="calculated")
                    partitions.append(
                        PartitionDefinition(
                            name=p_name,
                            mode=norm_mode,
                            source_type="calculated",
                            dax_expression=calc_expr.strip() if calc_expr and calc_expr.strip() else None,
                            state=part_state,
                        )
                    )
                    if not table_expression and calc_expr:
                        table_expression = calc_expr
                else:
                    norm_mode = _normalize_partition_mode(raw_mode, source_type=p_inline or "query")
                    partitions.append(
                        PartitionDefinition(
                            name=p_name,
                            mode=norm_mode,
                            source_type=p_inline_raw or "query",
                            state=part_state,
                        )
                    )

            elif child.keyword == "calculationGroup":
                source_type = "CalculationGroup"
                raw_prec = child.properties.get("precedence")
                parsed_prec = _parse_optional_int(raw_prec)
                if parsed_prec is not None:
                    calculation_group_precedence = parsed_prec
                for cg_child in child.children:
                    if cg_child.keyword != "calculationItem":
                        continue
                    ci_name = cg_child.name
                    if not ci_name:
                        continue
                    ci_expr = (cg_child.expression or cg_child.inline_value or "").strip()
                    ci_ord = _parse_optional_int(cg_child.properties.get("ordinal"))
                    raw_ci_fmt = cg_child.properties.get("formatStringDefinition")
                    ci_fmt_def = raw_ci_fmt.strip() if raw_ci_fmt and raw_ci_fmt.strip() else None
                    ci_desc = clean_tmdl_description(cg_child.properties.get("description")) or cg_child.doc_comment
                    calculation_items.append(
                        CalculationItemDefinition(
                            name=ci_name,
                            expression=ci_expr,
                            ordinal=ci_ord,
                            format_string_definition=ci_fmt_def,
                            description=ci_desc,
                        )
                    )
                calculation_items.sort(key=lambda item: (item.ordinal is None, item.ordinal if item.ordinal is not None else 0))

            elif child.keyword == "hierarchy":
                h_name = child.name
                if not h_name:
                    continue
                h_hidden = "isHidden" in child.flags
                h_desc = clean_tmdl_description(child.properties.get("description")) or child.doc_comment
                h_folder = child.properties.get("displayFolder")
                h_levels: List[HierarchyLevelDefinition] = []
                for lvl in child.children:
                    if lvl.keyword != "level":
                        continue
                    l_name = lvl.name
                    if not l_name:
                        continue
                    raw_l_col = lvl.properties.get("column")
                    l_col = unquote_tmdl_name(raw_l_col) if raw_l_col else ""
                    l_ord = _parse_optional_int(lvl.properties.get("ordinal"))
                    l_desc = clean_tmdl_description(lvl.properties.get("description")) or lvl.doc_comment
                    h_levels.append(
                        HierarchyLevelDefinition(
                            name=l_name,
                            column=l_col,
                            ordinal=l_ord,
                            description=l_desc,
                        )
                    )
                h_levels.sort(key=lambda lv: (lv.ordinal is None, lv.ordinal if lv.ordinal is not None else 0))
                hierarchies.append(
                    HierarchyDefinition(
                        name=h_name,
                        levels=h_levels,
                        is_hidden=h_hidden,
                        description=h_desc,
                        display_folder=h_folder,
                    )
                )

        is_calc_group = bool(
            tbl_block
            and ("calculationGroup" in tbl_block.properties or any(c.keyword == "calculationGroup" for c in children))
        ) or source_type == "CalculationGroup"
        source_type, is_inherited = _infer_provisional_table_source(
            partitions,
            is_calc_group=is_calc_group,
            fallback_source_type=source_type,
        )

        # 2. Columns
        for child in children:
            if child.keyword == "column":
                c_name = child.name
                if not c_name:
                    continue

                data_type = child.properties.get("dataType", "string")
                format_string = child.properties.get("formatString")
                col_data_cat = child.properties.get("dataCategory")
                is_col_hidden = "isHidden" in child.flags
                is_key = "isKey" in child.flags
                c_desc = clean_tmdl_description(child.properties.get("description")) or child.doc_comment
                c_expr = child.expression or child.properties.get("expression")
                is_calculated = bool(c_expr and c_expr.strip())
                source_col = child.properties.get("sourceColumn")
                if source_col:
                    source_col = unquote_tmdl_name(source_col)
                display_folder = child.properties.get("displayFolder")
                raw_sort_by = child.properties.get("sortByColumn")
                sort_by_column = unquote_tmdl_name(raw_sort_by) if raw_sort_by else None
                raw_sum_by = child.properties.get("summarizeBy")
                summarize_by = raw_sum_by.strip() if raw_sum_by and raw_sum_by.strip() else None
                col_lineage_tag = _clean_lineage_tag(child.properties.get("lineageTag"))
                col_source_lineage_tag = _clean_lineage_tag(child.properties.get("sourceLineageTag"))

                columns.append(
                    ColumnDefinition(
                        name=c_name,
                        data_type=data_type,
                        is_hidden=is_col_hidden,
                        is_key=is_key,
                        is_calculated=is_calculated,
                        format_string=format_string,
                        data_category=col_data_cat,
                        description=c_desc,
                        expression=c_expr,
                        source_column=source_col,
                        display_folder=display_folder,
                        sort_by_column=sort_by_column,
                        summarize_by=summarize_by,
                        origin="dax" if is_calculated else "source",
                        lineage_tag=col_lineage_tag,
                        source_lineage_tag=col_source_lineage_tag,
                    )
                )

        # 3. Measures
        for child in children:
            if child.keyword == "measure":
                m_name = child.name
                if not m_name:
                    continue

                dax_expr = child.expression or child.inline_value or ""
                is_ext = bool(re.search(r'^\s*EXTERNALMEASURE\s*\(', dax_expr, re.IGNORECASE))
                format_string = child.properties.get("formatString")
                raw_fmt_def = child.properties.get("formatStringDefinition")
                if not raw_fmt_def:
                    fmt_def_block = next((c for c in child.children if c.keyword == "formatStringDefinition"), None)
                    if fmt_def_block:
                        raw_fmt_def = fmt_def_block.expression or fmt_def_block.properties.get("expression")
                format_string_definition = raw_fmt_def.strip() if raw_fmt_def and raw_fmt_def.strip() else None
                m_desc = clean_tmdl_description(child.properties.get("description")) or child.doc_comment
                m_folder = child.properties.get("displayFolder")
                m_hidden = "isHidden" in child.flags
                m_lineage_tag = _clean_lineage_tag(child.properties.get("lineageTag"))
                m_source_lineage_tag = _clean_lineage_tag(child.properties.get("sourceLineageTag"))
                inh_m_name = None
                if is_ext:
                    inh_m_name, _ = extract_external_measure_metadata(dax_expr, m_name)

                measures.append(
                    MeasureDefinition(
                        name=m_name,
                        table=table_name,
                        dax_expression=dax_expr,
                        format_string=format_string,
                        format_string_definition=format_string_definition,
                        description=m_desc,
                        is_hidden=m_hidden,
                        display_folder=m_folder,
                        is_inherited=is_ext,
                        is_external_measure=is_ext,
                        inherited_measure_name=inh_m_name,
                        out_of_scope=is_ext,
                        lineage_tag=m_lineage_tag,
                        source_lineage_tag=m_source_lineage_tag,
                    )
                )

        inc_policy = self._parse_tmdl_refresh_policy(content)

        table_def = TableDefinition(
            name=table_name,
            role=TableRole.UNKNOWN,
            classification_reasoning=TableRoleClassification(TableRole.UNKNOWN, 0.0),
            columns=columns,
            is_hidden=is_hidden,
            description=description,
            data_category=table_data_cat,
            source_type=source_type,
            storage_mode=_compute_table_storage_mode(source_type, partitions, inc_policy),
            partitions=partitions,
            expression=table_expression,
            incremental_refresh_policy=inc_policy,
            is_inherited=is_inherited,
            inherited_entity_name=inherited_entity_name,
            inherited_expression_source=inherited_expression_source,
            out_of_scope=is_inherited,
            lineage_tag=table_lineage_tag,
            source_lineage_tag=table_source_lineage_tag,
            calculation_items=calculation_items,
            calculation_group_precedence=calculation_group_precedence,
            hierarchies=hierarchies,
        )

        return table_def, measures, table_m_code

    def _parse_tmdl_refresh_policy(self, content: str) -> Optional[IncrementalRefreshPolicy]:
        """Parses TMDL refreshPolicy block or JSON assignment."""
        match = re.search(
            r'^\s{1,4}refreshPolicy(?:\s*=\s*(?P<json_str>\{[\s\S]*?\}))?(?P<rest>[^\r\n]*(?:\n\s{2,}[\s\S]*?)?)(?=^\s{1,4}(?:column|measure|partition|hierarchy)|\s*\Z)',
            content,
            re.MULTILINE
        )
        if not match:
            return None

        json_str = match.group("json_str")
        raw_dict = {}
        if json_str:
            try:
                raw_dict = json.loads(json_str)
            except Exception:
                pass

        if raw_dict:
            src_expr = raw_dict.get("sourceExpression")
            if isinstance(src_expr, list):
                src_expr = "\n".join(src_expr)
            poll_expr = raw_dict.get("pollingExpression")
            if isinstance(poll_expr, list):
                poll_expr = "\n".join(poll_expr)
            return IncrementalRefreshPolicy(
                is_enabled=True,
                policy_type=raw_dict.get("policyType", "basic"),
                mode=raw_dict.get("mode", "import"),
                rolling_window_periods=raw_dict.get("rollingWindowPeriods"),
                rolling_window_granularity=raw_dict.get("rollingWindowGranularity"),
                incremental_periods=raw_dict.get("incrementalPeriods") or raw_dict.get("incrementalWindowPeriods"),
                incremental_granularity=raw_dict.get("incrementalGranularity") or raw_dict.get("incrementalWindowGranularity"),
                source_expression=src_expr,
                polling_expression=poll_expr,
                raw_policy=raw_dict,
            )

        combined_text = match.group("rest") or ""

        policy_type_m = re.search(r'policyType:\s*([^\r\n]+)', combined_text, re.IGNORECASE)
        policy_type = policy_type_m.group(1).strip() if policy_type_m else "basic"

        mode_m = re.search(r'mode:\s*([^\r\n]+)', combined_text, re.IGNORECASE)
        mode = mode_m.group(1).strip() if mode_m else "import"

        roll_per_m = re.search(r'rollingWindowPeriods:\s*(\d+)', combined_text, re.IGNORECASE)
        roll_per = int(roll_per_m.group(1)) if roll_per_m else None

        roll_gran_m = re.search(r'rollingWindowGranularity:\s*([^\r\n]+)', combined_text, re.IGNORECASE)
        roll_gran = roll_gran_m.group(1).strip() if roll_gran_m else None

        inc_per_m = re.search(r'(?:incrementalPeriods|incrementalWindowPeriods):\s*(\d+)', combined_text, re.IGNORECASE)
        inc_per = int(inc_per_m.group(1)) if inc_per_m else None

        inc_gran_m = re.search(r'(?:incrementalGranularity|incrementalWindowGranularity):\s*([^\r\n]+)', combined_text, re.IGNORECASE)
        inc_gran = inc_gran_m.group(1).strip() if inc_gran_m else None

        poll_m = re.search(r'pollingExpression:\s*(.+)', combined_text, re.IGNORECASE)
        poll_expr = poll_m.group(1).strip() if poll_m else None

        src_m = re.search(r'sourceExpression:\s*(.+)', combined_text, re.IGNORECASE)
        src_expr = src_m.group(1).strip() if src_m else None

        return IncrementalRefreshPolicy(
            is_enabled=True,
            policy_type=policy_type,
            mode=mode,
            rolling_window_periods=roll_per,
            rolling_window_granularity=roll_gran,
            incremental_periods=inc_per,
            incremental_granularity=inc_gran,
            source_expression=src_expr,
            polling_expression=poll_expr,
            raw_policy={
                "policyType": policy_type,
                "mode": mode,
                "rollingWindowPeriods": roll_per,
                "rollingWindowGranularity": roll_gran,
                "incrementalPeriods": inc_per,
                "incrementalGranularity": inc_gran,
            },
        )

    def _parse_tmdl_relationships(self, content: str) -> List[RelationshipDefinition]:
        """Parses relationships.tmdl using TMDLBlock parser."""
        relationships: List[RelationshipDefinition] = []
        roots = parse_tmdl(content)
        rel_blocks = find_blocks(roots, "relationship", recursive=True)

        for rb in rel_blocks:
            rel_id = rb.name or "relationship"
            from_raw = rb.properties.get("fromColumn", "")
            to_raw = rb.properties.get("toColumn", "")

            if not from_raw or not to_raw:
                continue

            if "." in from_raw:
                from_t, from_c = from_raw.split(".", 1)
            else:
                from_t, from_c = "", from_raw

            if "." in to_raw:
                to_t, to_c = to_raw.split(".", 1)
            else:
                to_t, to_c = "", to_raw

            from_t = unquote_tmdl_name(from_t)
            from_c = unquote_tmdl_name(from_c)
            to_t = unquote_tmdl_name(to_t)
            to_c = unquote_tmdl_name(to_c)

            is_active = rb.properties.get("isActive", "true").lower() != "false"
            cross_dir = rb.properties.get("crossFilteringBehavior", "Single")

            # Check cardinality and normalize endpoints per Microsoft TMDL spec
            from_t, from_c, to_t, to_c, cardinality = _normalize_relationship_endpoints(
                from_t,
                from_c,
                to_t,
                to_c,
                rb.properties.get("fromCardinality"),
                rb.properties.get("toCardinality"),
            )

            relationships.append(
                RelationshipDefinition(
                    id=rel_id,
                    from_table=from_t,
                    from_column=from_c,
                    to_table=to_t,
                    to_column=to_c,
                    cardinality=cardinality,
                    cross_filtering_behavior=cross_dir,
                    is_active=is_active,
                )
            )

        return relationships

    # =========================================================================
    # Enrichment & Resolution Pipeline
    # =========================================================================

    def _parse_tmdl_functions(self, content: str) -> List[FunctionDefinition]:
        """Parses DAX User-Defined Functions from functions.tmdl using TMDLBlock parser."""
        functions: List[FunctionDefinition] = []
        roots = parse_tmdl(content)
        fn_blocks = find_blocks(roots, "function", recursive=True)

        for fb in fn_blocks:
            fn_name = fb.name or "UnnamedFunction"
            fn_doc = fb.doc_comment
            description = clean_tmdl_description(fb.properties.get("description")) or fn_doc
            return_type = fb.properties.get("dataType")
            lineage_tag = fb.properties.get("lineageTag")
            is_hidden = "isHidden" in fb.flags

            code_block = clean_multiline_code(fb.expression or fb.inline_value or "") or ""
            if code_block.startswith("`") and code_block.endswith("`") and len(code_block) >= 2:
                code_block = code_block.strip("`").strip()

            # Parse parameters signature and implementation expression using DAX lexer
            # Syntax: (param1: type = default, ...) [: returnType] => expression
            parameters: List[FunctionParameter] = []
            tokens = tokenize_dax(code_block, include_trivia=False, include_comments=False)

            paren_depth = 0
            arrow_idx = -1
            for idx, tok in enumerate(tokens):
                if tok.kind in ("LPAREN", "LBRACE"):
                    paren_depth += 1
                elif tok.kind in ("RPAREN", "RBRACE"):
                    if paren_depth > 0:
                        paren_depth -= 1
                elif tok.kind == "OPERATOR" and tok.value == "=>" and paren_depth == 0:
                    arrow_idx = idx
                    break

            if arrow_idx != -1:
                arrow_tok = tokens[arrow_idx]
                expression = clean_multiline_code(code_block[arrow_tok.end:].strip()) or ""
                sig_tokens = tokens[:arrow_idx]

                open_idx = -1
                close_idx = -1
                depth = 0
                for idx, tok in enumerate(sig_tokens):
                    if tok.kind == "LPAREN":
                        if depth == 0 and open_idx == -1:
                            open_idx = idx
                        depth += 1
                    elif tok.kind == "RPAREN":
                        if depth > 0:
                            depth -= 1
                            if depth == 0 and open_idx != -1:
                                close_idx = idx
                                break

                if open_idx != -1 and close_idx != -1:
                    inner_sig = code_block[sig_tokens[open_idx].end : sig_tokens[close_idx].start]
                    parameters = self._parse_function_parameters(inner_sig)
                    after_paren = sig_tokens[close_idx + 1 :]
                    if after_paren and after_paren[0].kind == "OPERATOR" and after_paren[0].value == ":":
                        ret_tokens = [t.value for t in after_paren[1:] if t.kind != "OTHER"]
                        inline_ret = " ".join(ret_tokens).strip()
                        if inline_ret and not return_type:
                            return_type = inline_ret
                elif sig_tokens:
                    parameters = self._parse_function_parameters(code_block[:arrow_tok.start].strip())
            else:
                expression = clean_multiline_code(code_block.strip()) or ""

            if parameters:
                param_strs = []
                for p in parameters:
                    s = p.name
                    if p.data_type:
                        s += f": {p.data_type}"
                    if p.default_value is not None:
                        s += f" = {p.default_value}"
                    param_strs.append(s)
                sig_str = f"({', '.join(param_strs)})"
            else:
                sig_str = "()"

            functions.append(
                FunctionDefinition(
                    name=fn_name,
                    expression=expression,
                    parameters=parameters,
                    parameters_signature=sig_str,
                    return_type=return_type,
                    description=description,
                    is_hidden=is_hidden,
                    lineage_tag=lineage_tag,
                )
            )

        return functions

    def _parse_function_parameters(self, sig: str) -> List[FunctionParameter]:
        """Parses parameter string like 'Numerator: double, Denominator: double, Alt: double = 0'."""
        params: List[FunctionParameter] = []
        if not sig or not sig.strip():
            return params

        tokens = tokenize_dax(sig, include_trivia=False, include_comments=False)
        if not tokens:
            return params

        # Unwrap matching outer parentheses if caller passed '(a: int64, ...)'
        if tokens[0].kind == "LPAREN":
            depth = 0
            match_idx = -1
            for idx, tok in enumerate(tokens):
                if tok.kind == "LPAREN":
                    depth += 1
                elif tok.kind == "RPAREN":
                    depth -= 1
                    if depth == 0:
                        match_idx = idx
                        break
            if match_idx == len(tokens) - 1:
                tokens = tokens[1:-1]
                if not tokens:
                    return params

        # Split parameter tokens by COMMA at depth 0
        param_slices: List[List[Any]] = []
        curr_slice: List[Any] = []
        depth = 0
        for tok in tokens:
            if tok.kind in ("LPAREN", "LBRACE"):
                depth += 1
                curr_slice.append(tok)
            elif tok.kind in ("RPAREN", "RBRACE"):
                if depth > 0:
                    depth -= 1
                curr_slice.append(tok)
            elif tok.kind == "COMMA" and depth == 0:
                if curr_slice:
                    param_slices.append(curr_slice)
                    curr_slice = []
            else:
                curr_slice.append(tok)
        if curr_slice:
            param_slices.append(curr_slice)

        for p_toks in param_slices:
            # Find '=' at depth 0 for optional default value
            eq_idx = -1
            d = 0
            for idx, tok in enumerate(p_toks):
                if tok.kind in ("LPAREN", "LBRACE"):
                    d += 1
                elif tok.kind in ("RPAREN", "RBRACE"):
                    if d > 0:
                        d -= 1
                elif tok.kind == "OPERATOR" and tok.value == "=" and d == 0:
                    eq_idx = idx
                    break

            if eq_idx != -1:
                is_opt = True
                val_toks = p_toks[eq_idx + 1 :]
                default_val: Optional[str] = (
                    sig[val_toks[0].start : val_toks[-1].end].strip() if val_toks else ""
                )
                head_toks = p_toks[:eq_idx]
            else:
                is_opt = False
                default_val = None
                head_toks = p_toks

            # Find ':' at depth 0 for type annotation
            colon_idx = -1
            d = 0
            for idx, tok in enumerate(head_toks):
                if tok.kind in ("LPAREN", "LBRACE"):
                    d += 1
                elif tok.kind in ("RPAREN", "RBRACE"):
                    if d > 0:
                        d -= 1
                elif tok.kind == "OPERATOR" and tok.value == ":" and d == 0:
                    colon_idx = idx
                    break

            if colon_idx != -1:
                name_toks = head_toks[:colon_idx]
                type_toks = head_toks[colon_idx + 1 :]
            else:
                name_toks = head_toks
                type_toks = []

            name_parts: List[str] = []
            for t in name_toks:
                if t.kind == "WORD":
                    name_parts.append(t.value)
                elif t.kind == "TABLE":
                    name_parts.append(unescape_dax_table(t.value))
                elif t.kind == "BRACKET":
                    name_parts.append(unescape_dax_bracket(t.value))
                elif t.kind == "STRING":
                    inner = t.value[1:-1] if len(t.value) >= 2 else t.value
                    name_parts.append(inner.replace('""', '"'))
            p_name = " ".join(" ".join(name_parts).split())
            if not p_name:
                continue

            p_type: Optional[str] = None
            if type_toks:
                t_parts = [t.value for t in type_toks if t.kind != "OTHER"]
                joined_type = " ".join(" ".join(t_parts).split())
                if joined_type:
                    p_type = joined_type

            params.append(
                FunctionParameter(
                    name=p_name,
                    data_type=p_type,
                    is_optional=is_opt,
                    default_value=default_val,
                )
            )

        return params

    @staticmethod
    def compute_upstream_models(
        tables: List[TableDefinition],
        measures: List[MeasureDefinition],
    ) -> List[UpstreamModelSummary]:
        """Groups remote/inherited tables and external measures by upstream semantic model."""
        return compute_upstream_models(tables, measures)

    def resolve_semantic_model(
        self,
        model_name: str,
        tables: List[TableDefinition],
        relationships: List[RelationshipDefinition],
        measures: List[MeasureDefinition],
        raw_power_query_expressions: Optional[Dict[str, Dict[str, Any]]] = None,
        source_format: str = "TMDL",
        compat_level: int = 1600,
        culture: str = "en-US",
        functions: Optional[List[FunctionDefinition]] = None,
        default_power_bi_data_source_version: Optional[str] = None,
        discourage_implicit_measures: Optional[bool] = None,
        source_query_culture: Optional[str] = None,
        perspectives: Optional[List[PerspectiveDefinition]] = None,
        cultures: Optional[List[CultureDefinition]] = None,
    ) -> PBIPSemanticModel:
        """Programmatic helper to resolve lineages, star schema, and dependencies for a semantic model."""
        return self._enrich_and_resolve(
            model_name=model_name,
            source_format=source_format,
            compat_level=compat_level,
            culture=culture,
            default_power_bi_data_source_version=default_power_bi_data_source_version,
            discourage_implicit_measures=discourage_implicit_measures,
            source_query_culture=source_query_culture,
            tables=tables,
            relationships=relationships,
            measures=measures,
            raw_queries=raw_power_query_expressions or {},
            functions=functions,
            perspectives=perspectives,
            cultures=cultures,
        )

    def _enrich_and_resolve(
        self,
        model_name: str,
        source_format: str,
        compat_level: int,
        culture: str,
        tables: List[TableDefinition],
        relationships: List[RelationshipDefinition],
        measures: List[MeasureDefinition],
        raw_queries: Dict[str, Dict[str, Any]],
        functions: Optional[List[FunctionDefinition]] = None,
        default_power_bi_data_source_version: Optional[str] = None,
        discourage_implicit_measures: Optional[bool] = None,
        source_query_culture: Optional[str] = None,
        perspectives: Optional[List[PerspectiveDefinition]] = None,
        cultures: Optional[List[CultureDefinition]] = None,
    ) -> PBIPSemanticModel:
        """
        Executes the resolution algorithms:
        1. Power Query M lineage (root data sources & multi-hop chains)
        2. Star Schema & Snowflake outrigger paths (Fact -> Dim -> Lookup)
        3. DAX Measure & UDF Function dependency DAG
        """
        # --- 1. Power Query M Lineage Resolution ---
        m_resolver = MLineageResolver(raw_queries)
        for tbl in tables:
            lineage = m_resolver.get_lineage_for_table(tbl.name)
            entity_parts = [p for p in (tbl.partitions or []) if p.source_type == "entity"]
            non_entity_parts = [p for p in (tbl.partitions or []) if p.source_type != "entity"]
            is_entity_only = bool(
                not non_entity_parts
                and (
                    entity_parts
                    or tbl.is_inherited
                    or tbl.source_type in ("InheritedEntity", "DirectLake", "Entity")
                )
            )
            if lineage:
                tbl.power_query_lineage = lineage
                tbl.root_data_sources = lineage.root_sources
                tbl.upstream_queries_chain = list(lineage.all_upstream_queries)

            # Orthogonally link entity partition expressionSource(s) for mixed tables (e.g. m + entity)
            # without altering tbl.source_type, tbl.is_inherited, or tbl.out_of_scope.
            if entity_parts and non_entity_parts:
                for ep in entity_parts:
                    ep_src = (ep.expression_source or "").strip().strip("'\"")
                    if not ep_src:
                        continue
                    ep_node = None
                    for q_name, node in m_resolver.nodes.items():
                        if q_name.strip().strip("'\"").lower() == ep_src.lower():
                            ep_node = node
                            break
                    if ep_node:
                        if tbl.name not in ep_node.downstream_tables:
                            ep_node.downstream_tables.append(tbl.name)
                            ep_node.downstream_tables.sort()
                        if ep_node.query_name not in tbl.upstream_queries_chain:
                            tbl.upstream_queries_chain.append(ep_node.query_name)
            elif not lineage and is_entity_only:
                primary_ent = entity_parts[0] if entity_parts else None
                entity_label = (
                    (primary_ent.entity_name if primary_ent and primary_ent.entity_name else None)
                    or tbl.inherited_entity_name
                    or tbl.name
                )
                schema_name = primary_ent.schema_name if primary_ent else None
                raw_expr_src = (
                    (primary_ent.expression_source if primary_ent and primary_ent.expression_source else None)
                    or tbl.inherited_expression_source
                )
                src_expr_name = raw_expr_src.strip().strip("'\"") if raw_expr_src else ""

                # Try to resolve expression in m_resolver
                expr_node = None
                if src_expr_name:
                    for q_name, node in m_resolver.nodes.items():
                        if q_name.strip().strip("'\"").lower() == src_expr_name.lower():
                            expr_node = node
                            break

                entity_class = _classify_entity_table(tbl, expr_node, src_expr_name, schema_name)

                if entity_class == "DirectLake":
                    tbl.source_type = "DirectLake"
                    tbl.is_inherited = False
                    tbl.out_of_scope = False
                    tbl.inherited_model_name = None
                    tbl.inherited_entity_name = None
                    tbl.inherited_expression_source = None

                    if expr_node:
                        if tbl.name not in expr_node.downstream_tables:
                            expr_node.downstream_tables.append(tbl.name)
                            expr_node.downstream_tables.sort()
                        tbl.upstream_queries_chain = [expr_node.query_name]

                    if expr_node and expr_node.root_sources:
                        dl_sources: List[PowerQuerySource] = []
                        for s in expr_node.root_sources:
                            dl_sources.append(
                                PowerQuerySource(
                                    source_type=s.source_type,
                                    connection_string=s.connection_string,
                                    server=s.server,
                                    database=s.database,
                                    schema=schema_name or s.schema,
                                    item=entity_label or s.item,
                                    endpoint_or_path=s.endpoint_or_path or (f"{schema_name}.{entity_label}" if schema_name else entity_label),
                                    authentication_mode=s.authentication_mode,
                                    raw_snippet=s.raw_snippet,
                                    is_remote_model=False,
                                )
                            )
                        tbl.root_data_sources = dl_sources
                    else:
                        ep = f"{schema_name}.{entity_label}" if schema_name else entity_label
                        conn_str = f"DirectLake: {ep}"
                        if src_expr_name:
                            conn_str += f" (Source: {src_expr_name})"
                        tbl.root_data_sources = [
                            PowerQuerySource(
                                source_type="FABRIC_LAKEHOUSE",
                                connection_string=conn_str,
                                schema=schema_name,
                                item=entity_label,
                                endpoint_or_path=ep,
                                is_remote_model=False,
                            )
                        ]
                else:
                    tbl.source_type = "InheritedEntity"
                    tbl.is_inherited = True
                    tbl.out_of_scope = True
                    tbl.inherited_entity_name = entity_label
                    if src_expr_name:
                        tbl.inherited_expression_source = src_expr_name

                    remote_model = None
                    matched_source = None

                    if expr_node:
                        # Link table downstream to expression node so it is never an orphaned staging query
                        if tbl.name not in expr_node.downstream_tables:
                            expr_node.downstream_tables.append(tbl.name)
                            expr_node.downstream_tables.sort()
                        tbl.upstream_queries_chain = [expr_node.query_name]

                        # Check if expression node has physical sources (e.g. AnalysisServices.Database)
                        if expr_node.root_sources:
                            as_src = next(
                                (
                                    s
                                    for s in expr_node.root_sources
                                    if s.source_type in ("ANALYSIS_SERVICES", "POWERBI_SEMANTIC_MODEL")
                                    or s.is_remote_model
                                    or s.database
                                ),
                                None,
                            )
                            if as_src:
                                matched_source = as_src
                                if as_src.target_model_name:
                                    remote_model = as_src.target_model_name
                                elif as_src.database:
                                    remote_model = as_src.database

                    # Fallback: parse model name from expression name if starts with DirectQuery to AS -
                    if not remote_model and src_expr_name:
                        remote_model = extract_inherited_model_from_source(src_expr_name)

                    if remote_model:
                        tbl.inherited_model_name = remote_model

                    is_dq_as_expr = bool(src_expr_name and RE_DIRECTQUERY_AS_SOURCE.search(src_expr_name))
                    has_pbi_endpoint = bool(
                        expr_node
                        and any(
                            pbi in (expr_node.full_m_expression or "").lower()
                            for pbi in PBI_ENDPOINT_MARKERS
                        )
                    )

                    if matched_source:
                        if matched_source.source_type == "ANALYSIS_SERVICES" and (
                            has_pbi_endpoint
                            or is_dq_as_expr
                            or MLineageResolver._is_pbi_endpoint(matched_source.server)
                        ):
                            matched_source.source_type = "POWERBI_SEMANTIC_MODEL"
                        matched_source.is_remote_model = True
                        if not matched_source.target_model_name:
                            matched_source.target_model_name = (
                                matched_source.database if matched_source.database and matched_source.database != "—" else None
                            ) or remote_model
                        tbl.root_data_sources = [matched_source]
                    elif remote_model:
                        stype = "POWERBI_SEMANTIC_MODEL" if (has_pbi_endpoint or is_dq_as_expr) else "ANALYSIS_SERVICES"
                        as_source = PowerQuerySource(
                            source_type=stype,
                            connection_string=f"Analysis Services / {remote_model}",
                            database=remote_model,
                            endpoint_or_path=entity_label,
                            is_remote_model=True,
                            target_model_name=remote_model,
                        )
                        tbl.root_data_sources = [as_source]
                        if expr_node and not expr_node.root_sources:
                            expr_node.root_sources.append(as_source)
                    else:
                        conn_str = f"Entity: {entity_label}"
                        if tbl.inherited_expression_source:
                            conn_str += f" (Source: {tbl.inherited_expression_source})"
                        tbl.root_data_sources = [
                            PowerQuerySource(
                                source_type="INHERITED_ENTITY",
                                connection_string=conn_str,
                                endpoint_or_path=entity_label,
                            )
                        ]

            tbl.storage_mode = _compute_table_storage_mode(
                tbl.source_type,
                tbl.partitions,
                tbl.incremental_refresh_policy,
            )

            # Resolve Column Lineage & Power Query Transformations
            for col in tbl.columns:
                if col.is_calculated or col.expression:
                    col.origin = "dax"
                elif lineage and lineage.is_inline_table:
                    col.origin = "power_query"
                    col.m_operation = "Inline Table (#table)"
                elif lineage and lineage.column_transformations:
                    tf = lineage.column_transformations.get(col.name)
                    if not tf and col.source_column:
                        tf = lineage.column_transformations.get(col.source_column)
                    if tf:
                        col.origin = "power_query"
                        col.m_expression = tf.get("m_expression")
                        col.m_step_name = tf.get("step_name")
                        col.m_operation = tf.get("operation")
                        col.m_source_table = tf.get("m_source_table")
                        if not col.source_column and tf.get("source_column"):
                            col.source_column = tf.get("source_column")
                    else:
                        col.origin = "source"
                else:
                    col.origin = "source"

        # Resolve inherited_model_name for external measures and inherited tables
        known_inherited_model_names = {
            t.inherited_model_name for t in tables if getattr(t, "inherited_model_name", None)
        }
        dq_query_model_names: List[str] = []
        for q_name, node in m_resolver.nodes.items():
            dq_m = RE_DIRECTQUERY_AS_SOURCE.search(q_name.strip().strip("'\""))
            if dq_m:
                dq_query_model_names.append(dq_m.group(1).strip().strip("'\""))
            elif node.root_sources:
                for rs in node.root_sources:
                    if rs.source_type in ("ANALYSIS_SERVICES", "POWERBI_SEMANTIC_MODEL") and rs.database:
                        dq_query_model_names.append(rs.database)

        fallback_model_name = (
            next(iter(known_inherited_model_names))
            if len(known_inherited_model_names) == 1
            else (dq_query_model_names[0] if len(set(dq_query_model_names)) == 1 else None)
        )

        for tbl in tables:
            if (tbl.is_inherited or tbl.source_type == "InheritedEntity") and not tbl.inherited_model_name:
                tbl.inherited_model_name = fallback_model_name or "Remote Semantic Model"

        for m in measures:
            if m.is_inherited or m.is_external_measure:
                remote_m_name, raw_sname = extract_external_measure_metadata(m.dax_expression, m.name)
                if remote_m_name:
                    m.inherited_measure_name = remote_m_name
                elif not m.inherited_measure_name:
                    m.inherited_measure_name = m.name

                # Step 1: Inherit from host table if known (and not generic fallback when multiple models exist)
                host_tbl = next((t for t in tables if t.name == m.table), None)
                is_host_inherited = bool(
                    host_tbl and (host_tbl.is_inherited or host_tbl.source_type == "InheritedEntity")
                )
                if is_host_inherited and host_tbl.inherited_model_name and host_tbl.inherited_model_name != "Remote Semantic Model":
                    m.inherited_model_name = host_tbl.inherited_model_name
                elif is_host_inherited and getattr(host_tbl, "inherited_expression_source", None):
                    m.inherited_model_name = extract_inherited_model_from_source(host_tbl.inherited_expression_source)

                # Step 2: Extract from EXTERNALMEASURE 3rd argument
                if not m.inherited_model_name and raw_sname:
                    raw_sname_clean = raw_sname.strip().strip("'\"")
                    matched_node = None
                    for q_name, node in m_resolver.nodes.items():
                        if q_name.strip().strip("'\"").lower() == raw_sname_clean.lower():
                            matched_node = node
                            break
                    if matched_node and matched_node.root_sources:
                        as_src = next((s for s in matched_node.root_sources if s.database), None)
                        if as_src and as_src.database:
                            m.inherited_model_name = as_src.database
                    if not m.inherited_model_name:
                        m.inherited_model_name = extract_inherited_model_from_source(raw_sname_clean)

                # Step 3: Multi-Upstream deterministic binding via referenced inherited tables in DAX formula
                if not m.inherited_model_name and m.dax_expression:
                    dax_text = m.dax_expression
                    for t in tables:
                        if (t.is_inherited or t.source_type == "InheritedEntity") and t.inherited_model_name and t.inherited_model_name != "Remote Semantic Model":
                            t_pat = r"(?:'" + re.escape(t.name) + r"'|\b" + re.escape(t.name) + r"\b)"
                            if re.search(t_pat, dax_text, re.IGNORECASE):
                                m.inherited_model_name = t.inherited_model_name
                                break

                # Step 4: Deterministic fallback (single known model -> DQ query model -> "Remote Semantic Model")
                if not m.inherited_model_name:
                    if fallback_model_name:
                        m.inherited_model_name = fallback_model_name
                    elif dq_query_model_names:
                        m.inherited_model_name = dq_query_model_names[0]
                    elif is_host_inherited and host_tbl.inherited_model_name:
                        m.inherited_model_name = host_tbl.inherited_model_name
                    else:
                        m.inherited_model_name = "Remote Semantic Model"

        cfg = getattr(self, "active_config", None) or self.config
        if cfg is None:
            from .docgen.config import DocGenConfig
            cfg = DocGenConfig()

        include_inherited = getattr(cfg, "include_inherited_entities", False) if cfg else False
        for tbl in tables:
            if tbl.is_inherited:
                tbl.out_of_scope = not include_inherited
        for m in measures:
            if m.is_inherited or m.is_external_measure:
                m.out_of_scope = not include_inherited

        table_names = {t.name for t in tables}
        shared_queries = [
            node for node in m_resolver.get_all_nodes().values()
            if node.target_table is None or node.is_staging or node.query_name not in table_names or node.expression_kind in ("parameter", "function")
        ]

        # Consolidate all root physical data sources (from queries + inherited tables)
        all_root_sources = m_resolver.get_all_root_sources()
        unique_sources: Dict[str, PowerQuerySource] = {}
        for s in all_root_sources:
            MLineageResolver._merge_source_into_dict(unique_sources, s)

        for tbl in tables:
            for s in tbl.root_data_sources:
                if s.source_type != "INHERITED_ENTITY" or not unique_sources:
                    MLineageResolver._merge_source_into_dict(unique_sources, s)

        all_root_sources = list(unique_sources.values())

        # --- Filter Excluded Tables according to configuration BEFORE Topology Estimation ---
        excluded_names = set()
        if hasattr(cfg, "is_table_excluded"):
            excluded_names = {t.name for t in tables if cfg.is_table_excluded(t.name)}

        if excluded_names:
            tables = [t for t in tables if t.name not in excluded_names]
            relationships = [
                r for r in relationships
                if r.from_table not in excluded_names and r.to_table not in excluded_names
            ]
            measures = [m for m in measures if m.table not in excluded_names]
            for m in measures:
                m.referenced_tables = [t for t in m.referenced_tables if t not in excluded_names]
                m.referenced_columns = [
                    rc for rc in m.referenced_columns if rc.get("table") not in excluded_names
                ]
            for fn in (functions or []):
                fn.referenced_tables = [t for t in fn.referenced_tables if t not in excluded_names]
                fn.referenced_columns = [
                    rc for rc in fn.referenced_columns if rc.get("table") not in excluded_names
                ]

        # --- 2. Star Schema & Snowflake Outrigger Resolution ---
        is_excl_fn = cfg.is_table_excluded if cfg and hasattr(cfg, "is_table_excluded") else None
        star_resolver = StarSchemaResolver(
            tables,
            relationships,
            is_table_excluded_fn=is_excl_fn,
        )
        star_resolver.classify_tables()
        star_topology = star_resolver.resolve_topology_and_snowflakes()

        # --- 3. DAX Measure & Function Dependency Resolution ---
        # Ensure tables defined with DAX (e.g. calculated tables) do not erroneously enter the measures list
        known_table_names = {t.name for t in tables}
        valid_measures = []
        for m in measures:
            if not m.table and m.name in known_table_names:
                # Erroneous table entry placed in measures without host table
                continue
            valid_measures.append(m)
        measures = valid_measures

        func_list = functions or []
        for fn in func_list:
            if not getattr(fn, "model_name", None):
                fn.model_name = model_name
        measure_resolver = MeasureDependencyResolver(measures, tables, functions=func_list)
        measure_dag = measure_resolver.analyze()

        # --- 4. Compute Upstream Models Summary & Enrich Physical Data Sources ---
        upstream_models = self.compute_upstream_models(tables, measures)
        up_names = {u.name for u in upstream_models}
        param_map = {
            e.query_name: e for e in shared_queries
            if e.expression_kind == "parameter"
            or "IsParameterQuery" in (e.full_m_expression or "")
            or "IsParameterQueryRequired" in (e.full_m_expression or "")
        }

        def _enrich_source_obj(src: PowerQuerySource, owner_query: Optional[str] = None) -> None:
            if src.connection_string in param_map:
                src.parameter_query_name = src.connection_string
                src.parameter_value = param_map[src.connection_string].parameter_value
            MLineageResolver._enrich_remote_model_source(src, query_name=owner_query)
            stype_up = (src.source_type or "").upper()
            srv_low = (src.server or "").lower()
            if (
                stype_up in ("ANALYSIS_SERVICES", "ANALYSISSERVICES", "POWERBI_SEMANTIC_MODEL", "POWERBI")
                or any(pbi in srv_low for pbi in PBI_ENDPOINT_MARKERS)
                or bool(src.database and src.database in up_names)
            ):
                src.is_remote_model = True
                if stype_up in ("ANALYSIS_SERVICES", "ANALYSISSERVICES") and any(
                    pbi in srv_low for pbi in PBI_ENDPOINT_MARKERS
                ):
                    src.source_type = "POWERBI_SEMANTIC_MODEL"
                if not src.target_model_name and src.database and src.database != "—":
                    src.target_model_name = src.database

        for src in all_root_sources:
            _enrich_source_obj(src)
        for node in shared_queries:
            if excluded_names and node.downstream_tables:
                node.downstream_tables = [dt for dt in node.downstream_tables if dt not in excluded_names]
            for src in node.root_sources:
                _enrich_source_obj(src, owner_query=node.query_name)
        for tbl in tables:
            for src in tbl.root_data_sources:
                _enrich_source_obj(src, owner_query=tbl.inherited_expression_source or tbl.name)
            if tbl.power_query_lineage:
                for src in tbl.power_query_lineage.root_sources:
                    _enrich_source_obj(src, owner_query=tbl.power_query_lineage.query_name)

        # Assemble full model
        model = PBIPSemanticModel(
            model_name=model_name,
            source_format=source_format,
            compatibility_level=compat_level,
            culture=culture,
            default_power_bi_data_source_version=default_power_bi_data_source_version,
            discourage_implicit_measures=discourage_implicit_measures,
            source_query_culture=source_query_culture,
            tables=tables,
            relationships=relationships,
            measures=measures,
            functions=func_list,
            perspectives=perspectives or [],
            cultures=cultures or [],
            shared_queries=shared_queries,
            expressions=shared_queries,
            data_sources_summary=all_root_sources,
            star_schema=star_topology,
            measure_dependency_dag=measure_dag,
            excluded_tables_count=len(excluded_names),
            excluded_tables_list=sorted(list(excluded_names)),
            upstream_models=upstream_models,
        )

        return model
