"""
DAX Measure Dependency & Lineage Analyzer.
Parses DAX expressions using the shared lexical scanner (pbip_doc.dax_lexer)
and a parenthesis/scope-stack resolver to extract:
- References to other measures ([MeasureName] or 'Table'[MeasureName])
- References to table columns ('Table'[ColumnName] or Table[ColumnName])
- References to tables and user-defined functions (UDFs)
- Calculation DAG (Directed Acyclic Graph)
- Topological sort & calculation depth
- Impact analysis (downstream referenced_by index)
Vanilla Python implementation.
"""

from collections import deque
from collections.abc import Mapping
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from .dax_lexer import tokenize_dax, unescape_dax_bracket, unescape_dax_table
from .model_schema import (
    FunctionDefinition,
    MeasureDefinition,
    TableDefinition,
    extract_external_measure_metadata,
    extract_inherited_model_from_source,
)


def _node_prop(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    val = getattr(obj, key, default)
    return default if val is None else val


def compute_upstream_measure_refs(tables: Any, measures: Any) -> None:
    """
    Pre-computes canonical provenance metadata (`upstream_measure_refs`) on every measure
    for each upstream measure in `direct_measure_dependencies | all_upstream_measures` (DEV-067).
    Works seamlessly on dataclass objects (`MeasureDefinition` / `TableDefinition`),
    `_CanonicalDictNode` wrappers, and plain dictionaries in O(T + M * D).
    """
    if not measures:
        return

    tables_by_name: Dict[str, Any] = {}
    for t in (tables or []):
        t_name = _node_prop(t, "name")
        if t_name:
            tables_by_name[t_name] = t

    measures_by_name: Dict[str, Any] = {}
    for m in measures:
        m_name = _node_prop(m, "name")
        if m_name:
            measures_by_name[m_name] = m

    for m in measures:
        direct_deps = _node_prop(m, "direct_measure_dependencies") or []
        all_up = _node_prop(m, "all_upstream_measures") or []
        seen: Set[str] = set()
        dep_names: List[str] = []
        for dep in list(direct_deps) + list(all_up):
            if dep and dep not in seen:
                seen.add(dep)
                dep_names.append(dep)

        refs: Dict[str, Dict[str, Any]] = {}
        for dep_name in dep_names:
            u_m = measures_by_name.get(dep_name)
            if u_m is None:
                refs[dep_name] = {
                    "table": "",
                    "is_known": False,
                    "is_remote": False,
                    "inherited_model_name": None,
                    "inherited_via_model": None,
                    "remote_measure_name": dep_name,
                    "remote_table_name": "",
                    "is_renamed": False,
                }
                continue

            local_tbl = _node_prop(u_m, "table") or ""
            host_tbl = tables_by_name.get(local_tbl) if local_tbl else None
            is_tbl_inherited = bool(
                host_tbl
                and (
                    _node_prop(host_tbl, "is_inherited")
                    or _node_prop(host_tbl, "source_type") == "InheritedEntity"
                    or _node_prop(host_tbl, "inherited_model_name")
                )
            )
            is_m_remote = bool(
                _node_prop(u_m, "is_inherited") or _node_prop(u_m, "is_external_measure")
            )
            is_remote = is_m_remote or is_tbl_inherited

            pre_m_name = _node_prop(u_m, "inherited_measure_name")
            inh_model = _node_prop(u_m, "inherited_model_name") or (
                _node_prop(host_tbl, "inherited_model_name") if host_tbl else None
            )
            dax_m_name: Optional[str] = None
            dax_source: Optional[str] = None
            if is_remote and (not pre_m_name or not inh_model):
                dax = _node_prop(u_m, "dax_expression") or ""
                if dax:
                    dax_m_name, dax_source = extract_external_measure_metadata(dax, None)
            if is_remote and not inh_model:
                inh_model = extract_inherited_model_from_source(dax_source) or extract_inherited_model_from_source(
                    _node_prop(host_tbl, "inherited_expression_source") if host_tbl else None
                )

            inh_via = _node_prop(u_m, "inherited_via_model") or (
                _node_prop(host_tbl, "inherited_via_model") if host_tbl else None
            )
            remote_m_name = (
                (pre_m_name.strip() if isinstance(pre_m_name, str) and pre_m_name.strip() else None)
                or dax_m_name
                or dep_name
            )
            remote_tbl_name = (
                (_node_prop(host_tbl, "inherited_entity_name") if host_tbl else None)
                or local_tbl
            )
            is_renamed = bool(
                remote_m_name
                and dep_name
                and str(remote_m_name).strip() != str(dep_name).strip()
            )
            refs[dep_name] = {
                "table": local_tbl,
                "is_known": True,
                "is_remote": is_remote,
                "inherited_model_name": inh_model,
                "inherited_via_model": inh_via,
                "remote_measure_name": remote_m_name,
                "remote_table_name": remote_tbl_name,
                "is_renamed": is_renamed,
            }

        if isinstance(m, dict):
            m["upstream_measure_refs"] = refs
        else:
            setattr(m, "upstream_measure_refs", refs)


class _ScopeFrame:
    """Tracks parenthesis nesting, argument index, iterator tables, and VAR scopes."""

    __slots__ = (
        "func_name",
        "arg_index",
        "scope_tables",
        "local_vars",
        "var_tables",
        "active_var_name",
        "expecting_var_name",
        "awaiting_var_equals",
        "accepts_table_in_group",
    )

    def __init__(self, func_name: str, accepts_table_in_group: bool = False) -> None:
        self.func_name: str = func_name
        self.arg_index: int = 0
        self.scope_tables: Set[str] = set()
        self.local_vars: Set[str] = set()
        self.var_tables: Dict[str, Set[str]] = {}
        self.active_var_name: Optional[str] = None
        self.expecting_var_name: bool = False
        self.awaiting_var_equals: bool = False
        self.accepts_table_in_group: bool = accepts_table_in_group


class MeasureDependencyResolver:
    """
    Parses DAX formulas, resolves measure-to-measure DAG,
    computes calculation depth, and tracks column/table/function dependencies.
    """

    # 3-State DFS constants for cycle-safe O(V + E) depth calculation
    _UNVISITED = 0
    _VISITING = 1
    _VISITED = 2

    # DAX scalar iterator functions (arg 0 is a table; subsequent args evaluate in row context)
    _SCALAR_ITERATOR_FUNCTIONS: FrozenSet[str] = frozenset((
        "SUMX", "AVERAGEX", "MINX", "MAXX", "COUNTX", "COUNTAX",
        "PRODUCTX", "CONCATENATEX", "MEDIANX",
        "PERCENTILEX.INC", "PERCENTILEX.EXC",
        "STDEVX.S", "STDEVX.P", "VARX.S", "VARX.P",
        "GEOMEANX", "RANKX", "COUNTROWS", "ISEMPTY", "LINESTX",
    ))

    # DAX functions that return a table (propagate scope_tables up to parent on ')')
    _TABLE_RETURNING_FUNCTIONS: FrozenSet[str] = frozenset((
        "FILTER", "ADDCOLUMNS", "SELECTCOLUMNS", "SUMMARIZE", "SUMMARIZECOLUMNS",
        "CALCULATETABLE", "GENERATE", "GENERATEALL", "VALUES", "DISTINCT",
        "ALL", "ALLEXCEPT", "ALLNOBLANKROW", "ALLSELECTED", "RELATEDTABLE",
        "CROSSJOIN", "UNION", "INTERSECT", "EXCEPT", "TOPN", "SAMPLE",
        "KEEPFILTERS", "NATURALINNERJOIN", "NATURALLEFTOUTERJOIN", "TREATAS",
        "GROUPBY", "ROLLUP", "ROLLUPADDISSUBTOTAL", "SUBSTITUTEWITHINDEX",
        "WINDOW", "OFFSET", "INDEX", "DATATABLE", "CALENDAR", "CALENDARAUTO",
        "GENERATESERIES", "DETAILROWS", "CURRENTGROUP", "REMOVEFILTERS",
        "ALLCROSSFILTERED", "FILTERS",
    ))

    # Table-argument position classifications
    _ALL_ARGS_TABLE_FUNCTIONS: FrozenSet[str] = frozenset((
        "UNION", "INTERSECT", "EXCEPT", "CROSSJOIN",
        "NATURALINNERJOIN", "NATURALLEFTOUTERJOIN",
        "SUMMARIZECOLUMNS", "WINDOW", "OFFSET", "INDEX",
    ))
    _ARG1_TABLE_FUNCTIONS: FrozenSet[str] = frozenset(("TOPN", "SAMPLE"))
    _ARG0_AND_ARG1_TABLE_FUNCTIONS: FrozenSet[str] = frozenset(("GENERATE", "GENERATEALL"))
    _ARG0_TABLE_FUNCTIONS: FrozenSet[str] = (
        (_SCALAR_ITERATOR_FUNCTIONS | _TABLE_RETURNING_FUNCTIONS)
        - _ALL_ARGS_TABLE_FUNCTIONS
        - _ARG1_TABLE_FUNCTIONS
        - _ARG0_AND_ARG1_TABLE_FUNCTIONS
    )

    # Functions that accept a qualified column (Table[Col]) as a 1-column table argument
    _COLUMN_AS_TABLE_FUNCTIONS: FrozenSet[str] = frozenset((
        "VALUES", "DISTINCT", "ALL", "ALLEXCEPT", "ALLNOBLANKROW",
        "ALLSELECTED", "KEEPFILTERS", "SUMMARIZECOLUMNS",
        "REMOVEFILTERS", "FILTERS",
    ))

    # Control-flow functions that may return tables when placed in a table context
    _TABLE_PROPAGATING_CONTROL_FUNCTIONS: FrozenSet[str] = frozenset(("IF", "SWITCH"))

    # Bare DAX syntax keywords that cannot be standalone unquoted table identifiers
    _NON_TABLE_KEYWORDS: FrozenSet[str] = frozenset((
        "VAR", "RETURN", "TRUE", "FALSE", "IN", "NOT", "ASC", "DESC",
    ))

    def __init__(
        self,
        measures: List[MeasureDefinition],
        tables: List[TableDefinition],
        functions: Optional[List[FunctionDefinition]] = None,
    ):
        self.measures_map: Dict[str, MeasureDefinition] = {m.name: m for m in measures}
        self.measures_lookup: Dict[str, str] = {m.name.lower(): m.name for m in measures}
        self.tables_map: Dict[str, TableDefinition] = {t.name: t for t in tables}
        self.tables_lookup: Dict[str, str] = {t.name.lower(): t.name for t in tables}
        self.functions_list: List[FunctionDefinition] = functions or []
        self.functions_map: Dict[str, FunctionDefinition] = {f.name: f for f in self.functions_list}
        self.functions_lookup: Dict[str, str] = {f.name.lower(): f.name for f in self.functions_list}

        # Pre-index columns for O(1) hash lookup: col_name.lower() -> sorted [table_names]
        self.known_columns: Set[Tuple[str, str]] = set()
        col_tables_sets: Dict[str, Set[str]] = {}
        self._col_canonical: Dict[Tuple[str, str], str] = {}
        for t in tables:
            for c in t.columns:
                self.known_columns.add((t.name, c.name))
                col_lower = c.name.lower()
                col_tables_sets.setdefault(col_lower, set()).add(t.name)
                self._col_canonical[(t.name, col_lower)] = c.name
        self.column_to_tables: Dict[str, List[str]] = {
            col_lower: sorted(tbls) for col_lower, tbls in col_tables_sets.items()
        }

    def analyze(self) -> Dict[str, List[str]]:
        """
        Executes full dependency analysis across all measures and UDF functions.
        Returns the direct dependency DAG {measure_name: [dep_measure1, dep_measure2]}.
        """
        # Step 1: Extract direct measure, function & column references from DAX
        for measure_name, measure in self.measures_map.items():
            direct_measures, col_refs, table_refs, direct_funcs = self._parse_dax_references(
                measure.dax_expression,
                measure_name,
                current_table_name=measure.table,
            )
            measure.direct_measure_dependencies = sorted(list(direct_measures))
            measure.referenced_functions = sorted(list(direct_funcs))
            measure.referenced_columns = [
                {"table": t, "column": c} for t, c in sorted(list(col_refs))
            ]
            measure.referenced_tables = sorted(list(table_refs))

        # Step 2: Inverted index - compute downstream dependencies for measures and functions
        for measure_name, measure in self.measures_map.items():
            # Measure -> Measure downstream
            for dep in measure.direct_measure_dependencies:
                if dep in self.measures_map:
                    self.measures_map[dep].downstream_measures.append(measure_name)

            # Measure -> Function downstream (Function is called by Measure)
            for fn_dep in measure.referenced_functions:
                if fn_dep in self.functions_map:
                    self.functions_map[fn_dep].downstream_measures.append(measure_name)

        # Step 3: Analyze functions expressions for inter-function or column references
        for fn_name, fn_obj in self.functions_map.items():
            _, fn_cols, fn_tables, fn_funcs = self._parse_dax_references(
                fn_obj.expression, current_measure_name=""
            )
            fn_obj.referenced_functions = sorted([f for f in fn_funcs if f != fn_name])
            fn_obj.referenced_columns = [
                {"table": t, "column": c} for t, c in sorted(list(fn_cols))
            ]
            fn_obj.referenced_tables = sorted(list(fn_tables))

            for called_fn in fn_obj.referenced_functions:
                if called_fn in self.functions_map:
                    self.functions_map[called_fn].downstream_functions.append(fn_name)

        # Sort and deduplicate all downstream lists for consistency
        for m_obj in self.measures_map.values():
            if m_obj.downstream_measures:
                m_obj.downstream_measures = sorted(list(set(m_obj.downstream_measures)))

        for fn_obj in self.functions_map.values():
            fn_obj.downstream_measures = sorted(list(set(fn_obj.downstream_measures)))
            fn_obj.downstream_functions = sorted(list(set(fn_obj.downstream_functions)))

        # Step 3.5: Analyze Calculated Tables expressions for table/column/measure dependencies
        for tbl in self.tables_map.values():
            if tbl.source_type == "CalculatedTable" and tbl.expression:
                tbl_measures, tbl_cols, tbl_tables, tbl_funcs = self._parse_dax_references(
                    tbl.expression,
                    current_measure_name="",
                    current_table_name=tbl.name,
                )
                tbl.referenced_tables = sorted([t for t in tbl_tables if t != tbl.name])
                tbl.referenced_columns = [
                    {"table": t, "column": c} for t, c in sorted(list(tbl_cols))
                ]
                tbl.referenced_measures = sorted(list(tbl_measures))
                tbl.referenced_functions = sorted(list(tbl_funcs))

        # Step 4: Compute transitive upstream measures & calculation depth (O(V + E) memoized 3-state DFS)
        dag: Dict[str, List[str]] = {}
        depth_cache: Dict[str, int] = {}
        visit_state: Dict[str, int] = {}
        for measure_name, measure in self.measures_map.items():
            dag[measure_name] = measure.direct_measure_dependencies
            all_upstream = self._get_transitive_upstream(measure_name)
            measure.all_upstream_measures = sorted(list(all_upstream))
            measure.calculation_depth = self._calculate_depth(
                measure_name, depth_cache=depth_cache, state=visit_state
            )

        # Step 5: Pre-compute canonical upstream_measure_refs provenance map (DEV-067)
        compute_upstream_measure_refs(
            list(self.tables_map.values()),
            list(self.measures_map.values()),
        )

        return dag

    def _resolve_table_name(self, candidate: str) -> Optional[str]:
        """Resolves a table name candidate (exact or case-insensitive) to canonical model table name."""
        if not candidate:
            return None
        if candidate in self.tables_map:
            return candidate
        return self.tables_lookup.get(candidate.lower())

    def _resolve_measure_name(self, candidate: str) -> Optional[str]:
        """Resolves a measure name candidate (exact or case-insensitive) to canonical model measure name."""
        if not candidate:
            return None
        if candidate in self.measures_map:
            return candidate
        return self.measures_lookup.get(candidate.lower())

    @classmethod
    def _frame_accepts_table(cls, frame: _ScopeFrame) -> bool:
        """Returns True if the current argument slot of `frame` accepts a table expression."""
        fn = frame.func_name
        if fn == "":
            return frame.accepts_table_in_group
        if fn in cls._ALL_ARGS_TABLE_FUNCTIONS:
            return True
        if fn in cls._ARG1_TABLE_FUNCTIONS:
            return frame.arg_index == 1
        if fn in cls._ARG0_AND_ARG1_TABLE_FUNCTIONS:
            return frame.arg_index in (0, 1)
        if fn in cls._ARG0_TABLE_FUNCTIONS:
            return frame.arg_index == 0
        if fn == "IF":
            return frame.accepts_table_in_group and frame.arg_index in (1, 2)
        if fn == "SWITCH":
            return frame.accepts_table_in_group and frame.arg_index >= 2
        return False

    @classmethod
    def _register_tables_in_frame(cls, frame: _ScopeFrame, tables: Set[str]) -> None:
        """Records resolved table(s) into the frame's iterator scope and/or active VAR RHS."""
        if not tables:
            return
        if cls._frame_accepts_table(frame):
            frame.scope_tables.update(tables)
        if frame.active_var_name is not None and not frame.awaiting_var_equals:
            frame.var_tables.setdefault(frame.active_var_name, set()).update(tables)

    @staticmethod
    def _is_local_var(scope_stack: List[_ScopeFrame], ident_lower: str) -> bool:
        """Checks whether `ident_lower` is declared as a VAR in any active scope frame."""
        for frame in reversed(scope_stack):
            if ident_lower in frame.local_vars:
                return True
        return False

    @staticmethod
    def _lookup_var_tables(scope_stack: List[_ScopeFrame], ident_lower: str) -> Set[str]:
        """Returns propagated table names for the innermost active VAR matching `ident_lower`."""
        for frame in reversed(scope_stack):
            if ident_lower in frame.local_vars:
                return frame.var_tables.get(ident_lower, set())
        return set()

    def _resolve_naked_column_table(
        self,
        candidate_tables: List[str],
        active_scopes: List[FrozenSet[str]],
        referenced_tables: Set[str],
        current_table_name: str,
    ) -> str:
        """
        Deterministically resolves which table an unqualified [Column] belongs to:
        1. Active lexical/iterator scope chain at the reference point (innermost -> outermost).
        2. Explicitly referenced tables elsewhere in the formula.
        3. The host table of the current measure (current_table_name).
        4. Lexicographically smallest table name owning that column.
        """
        for scope_tables in active_scopes:
            scope_matches = [t for t in candidate_tables if t in scope_tables]
            if scope_matches:
                if current_table_name and current_table_name in scope_matches:
                    return current_table_name
                return scope_matches[0]  # candidate_tables is pre-sorted lexicographically

        ref_matches = [t for t in candidate_tables if t in referenced_tables]
        if ref_matches:
            if current_table_name and current_table_name in ref_matches:
                return current_table_name
            return ref_matches[0]

        if current_table_name and current_table_name in candidate_tables:
            return current_table_name

        return candidate_tables[0]

    def _resolve_udf_call(self, kind: str, raw_value: str) -> Optional[str]:
        """Matches a function call token against registered model UDFs."""
        if not self.functions_lookup:
            return None
        if kind == "WORD":
            lower_full = raw_value.strip().lower()
            if lower_full in self.functions_lookup:
                return self.functions_lookup[lower_full]
            if "." in lower_full:
                short_name = lower_full.rsplit(".", 1)[-1]
                if short_name in self.functions_lookup:
                    return self.functions_lookup[short_name]
            return None
        if kind == "TABLE":
            q_name = unescape_dax_table(raw_value).strip().lower()
            return self.functions_lookup.get(q_name)
        if kind == "BRACKET":
            b_name = unescape_dax_bracket(raw_value).strip().lower()
            return self.functions_lookup.get(b_name)
        return None

    def _parse_dax_references(
        self,
        dax: str,
        current_measure_name: str,
        current_table_name: str = "",
    ) -> Tuple[Set[str], Set[Tuple[str, str]], Set[str], Set[str]]:
        """
        Extracts measures, columns, tables, and UDF functions from a DAX expression
        using the shared lexer and a parenthesis/scope-stack parser.
        """
        if not dax:
            return set(), set(), set(), set()

        tokens = tokenize_dax(dax, include_trivia=False, include_comments=False)
        if not tokens:
            return set(), set(), set(), set()

        direct_measures: Set[str] = set()
        referenced_columns: Set[Tuple[str, str]] = set()
        referenced_tables: Set[str] = set()
        referenced_functions: Set[str] = set()

        # Stack of lexical scopes; index 0 is the root expression frame (never popped)
        scope_stack: List[_ScopeFrame] = [_ScopeFrame(func_name="<ROOT>")]
        pending_naked_brackets: List[Tuple[str, List[FrozenSet[str]]]] = []

        n = len(tokens)
        i = 0

        while i < n:
            tok = tokens[i]
            kind = tok.kind
            top = scope_stack[-1]

            # Handle expected variable name right after VAR
            if top.expecting_var_name:
                top.expecting_var_name = False
                if kind == "WORD":
                    var_lower = tok.value.lower()
                    top.local_vars.add(var_lower)
                    top.active_var_name = var_lower
                    top.awaiting_var_equals = True
                    i += 1
                    continue

            # Handle expected '=' right after VAR <name>
            if top.awaiting_var_equals:
                if kind == "OPERATOR" and tok.value == "=":
                    top.awaiting_var_equals = False
                    i += 1
                    continue
                # Malformed VAR declaration without '=' -> reset safely and continue processing tok
                top.awaiting_var_equals = False
                top.active_var_name = None

            # 1. Function call: WORD / TABLE / BRACKET followed by LPAREN
            if kind in ("WORD", "TABLE", "BRACKET") and i + 1 < n and tokens[i + 1].kind == "LPAREN":
                matched_udf = self._resolve_udf_call(kind, tok.value)
                if matched_udf is not None:
                    referenced_functions.add(matched_udf)

                if kind == "WORD":
                    func_upper = tok.value.upper()
                elif kind == "TABLE":
                    func_upper = unescape_dax_table(tok.value).strip().upper()
                else:
                    func_upper = unescape_dax_bracket(tok.value).strip().upper()

                parent_wants_table = self._frame_accepts_table(top) or (
                    top.active_var_name is not None and not top.awaiting_var_equals
                )
                accepts_in_ctrl = (
                    parent_wants_table and func_upper in self._TABLE_PROPAGATING_CONTROL_FUNCTIONS
                )
                scope_stack.append(_ScopeFrame(func_name=func_upper, accepts_table_in_group=accepts_in_ctrl))
                i += 2
                continue

            # 2. Grouping open parenthesis '(' (not a function call)
            if kind == "LPAREN":
                parent_wants_table = self._frame_accepts_table(top) or (
                    top.active_var_name is not None and not top.awaiting_var_equals
                )
                scope_stack.append(_ScopeFrame(func_name="", accepts_table_in_group=parent_wants_table))
                i += 1
                continue

            # 3. Closing parenthesis ')'
            if kind == "RPAREN":
                if len(scope_stack) > 1:
                    popped = scope_stack.pop()
                    parent = scope_stack[-1]
                    propagates = (
                        popped.func_name in self._TABLE_RETURNING_FUNCTIONS
                        or (popped.func_name == "" and popped.accepts_table_in_group)
                        or (
                            popped.func_name in self._TABLE_PROPAGATING_CONTROL_FUNCTIONS
                            and popped.accepts_table_in_group
                        )
                    )
                    if propagates and popped.scope_tables:
                        self._register_tables_in_frame(parent, popped.scope_tables)
                i += 1
                continue

            # 4. Argument separator ',' or ';'
            if kind in ("COMMA", "SEMI"):
                top.arg_index += 1
                top.active_var_name = None
                top.expecting_var_name = False
                top.awaiting_var_equals = False
                i += 1
                continue

            # 5. Qualified reference: Table[Item] or 'Table Name'[Item]
            if kind in ("TABLE", "WORD") and i + 1 < n and tokens[i + 1].kind == "BRACKET":
                raw_table = (
                    unescape_dax_table(tok.value).strip()
                    if kind == "TABLE"
                    else tok.value.strip()
                )
                item_name = unescape_dax_bracket(tokens[i + 1].value).strip()
                canon_table = self._resolve_table_name(raw_table)
                canon_measure = self._resolve_measure_name(item_name)

                if canon_table is not None:
                    referenced_tables.add(canon_table)
                    if top.func_name in self._COLUMN_AS_TABLE_FUNCTIONS and self._frame_accepts_table(top):
                        top.scope_tables.add(canon_table)

                    is_col_on_table = (canon_table, item_name.lower()) in self._col_canonical
                    is_measure_elsewhere = (
                        canon_measure is not None
                        and self.measures_map[canon_measure].table != canon_table
                        and is_col_on_table
                    )
                    if canon_measure is not None and not is_measure_elsewhere:
                        if canon_measure != current_measure_name:
                            direct_measures.add(canon_measure)
                        elif is_col_on_table:
                            canon_col = self._col_canonical[(canon_table, item_name.lower())]
                            referenced_columns.add((canon_table, canon_col))
                    else:
                        canon_col = self._col_canonical.get((canon_table, item_name.lower()), item_name)
                        referenced_columns.add((canon_table, canon_col))
                else:
                    if canon_measure is not None and canon_measure != current_measure_name:
                        direct_measures.add(canon_measure)

                i += 2
                continue

            # 6. Naked bracket: [Measure] or [Column] or temporary alias (e.g. [@Tmp])
            if kind == "BRACKET":
                item_name = unescape_dax_bracket(tok.value).strip()
                active_scopes: List[FrozenSet[str]] = [
                    frozenset(frame.scope_tables)
                    for frame in reversed(scope_stack)
                    if frame.scope_tables
                ]
                pending_naked_brackets.append((item_name, active_scopes))
                i += 1
                continue

            # 7. Standalone quoted table identifier: 'Table Name'
            if kind == "TABLE":
                raw_table = unescape_dax_table(tok.value).strip()
                canon_table = self._resolve_table_name(raw_table)
                if canon_table is not None:
                    referenced_tables.add(canon_table)
                    self._register_tables_in_frame(top, {canon_table})
                i += 1
                continue

            # 8. Standalone WORD: VAR / RETURN, local variable reference, or unquoted table name
            if kind == "WORD":
                word_upper = tok.value.upper()
                if word_upper == "VAR":
                    top.active_var_name = None
                    top.awaiting_var_equals = False
                    top.expecting_var_name = True
                    i += 1
                    continue

                if word_upper == "RETURN":
                    top.active_var_name = None
                    top.awaiting_var_equals = False
                    top.expecting_var_name = False
                    i += 1
                    continue

                if word_upper in self._NON_TABLE_KEYWORDS:
                    i += 1
                    continue

                word_lower = tok.value.lower()
                if self._is_local_var(scope_stack, word_lower):
                    var_tbls = self._lookup_var_tables(scope_stack, word_lower)
                    if var_tbls:
                        self._register_tables_in_frame(top, var_tbls)
                    i += 1
                    continue

                canon_table = self._resolve_table_name(tok.value)
                if canon_table is not None:
                    referenced_tables.add(canon_table)
                    self._register_tables_in_frame(top, {canon_table})
                i += 1
                continue

            # All other tokens (STRING, NUMBER, OPERATOR, LBRACE, RBRACE, AT, OTHER)
            i += 1

        # Snapshot explicit formula tables before resolving naked brackets so resolution is order-independent
        explicit_referenced_tables = set(referenced_tables)

        # Resolve deferred naked brackets with deterministic priority:
        # 1. Measure (case-insensitive, excluding self-reference)
        # 2. Known column resolved via local scope chain -> explicit tables -> host table -> lexicographic
        # 3. Unknown / temporary alias (e.g. [@Tmp], ADDCOLUMNS alias) -> ignored safely
        for item_name, active_scopes in pending_naked_brackets:
            if not item_name:
                continue
            canon_measure = self._resolve_measure_name(item_name)
            if canon_measure is not None and canon_measure != current_measure_name:
                direct_measures.add(canon_measure)
            else:
                candidate_tables = self.column_to_tables.get(item_name.lower())
                if candidate_tables:
                    chosen_tbl = self._resolve_naked_column_table(
                        candidate_tables=candidate_tables,
                        active_scopes=active_scopes,
                        referenced_tables=explicit_referenced_tables,
                        current_table_name=current_table_name,
                    )
                    canon_col = self._col_canonical.get((chosen_tbl, item_name.lower()), item_name)
                    referenced_columns.add((chosen_tbl, canon_col))
                    referenced_tables.add(chosen_tbl)

        return direct_measures, referenced_columns, referenced_tables, referenced_functions

    def _get_transitive_upstream(self, measure_name: str) -> Set[str]:
        """Calculates transitive closure of all upstream measures in O(V + E)."""
        if measure_name not in self.measures_map:
            return set()

        upstream: Set[str] = set()
        visited: Set[str] = {measure_name}
        queue: deque = deque()
        for dep in self.measures_map[measure_name].direct_measure_dependencies:
            if dep in self.measures_map and dep not in visited:
                visited.add(dep)
                queue.append(dep)

        while queue:
            curr = queue.popleft()
            upstream.add(curr)
            for parent in self.measures_map[curr].direct_measure_dependencies:
                if parent in self.measures_map and parent not in visited:
                    visited.add(parent)
                    queue.append(parent)

        return upstream

    def _get_transitive_downstream(self, measure_name: str) -> Set[str]:
        """Calculates transitive closure of all downstream measures in O(V + E)."""
        if measure_name not in self.measures_map:
            return set()

        downstream: Set[str] = set()
        visited: Set[str] = {measure_name}
        queue: deque = deque()
        for dep in self.measures_map[measure_name].downstream_measures:
            if dep in self.measures_map and dep not in visited:
                visited.add(dep)
                queue.append(dep)

        while queue:
            curr = queue.popleft()
            downstream.add(curr)
            for child in self.measures_map[curr].downstream_measures:
                if child in self.measures_map and child not in visited:
                    visited.add(child)
                    queue.append(child)

        return downstream

    def _calculate_depth(
        self,
        measure_name: str,
        visited: Optional[Set[str]] = None,
        depth_cache: Optional[Dict[str, int]] = None,
        state: Optional[Dict[str, int]] = None,
    ) -> int:
        """
        Calculates calculation depth using memoized 3-state DFS (UNVISITED / VISITING / VISITED).
        Base measures = 0. Measures calling base measures = 1, etc.
        Safely breaks cycles without infinite recursion or stack overflow.
        """
        if depth_cache is None:
            depth_cache = {}
        if state is None:
            state = {}
        if visited:
            for v in visited:
                state.setdefault(v, self._VISITING)

        if measure_name in depth_cache:
            return depth_cache[measure_name]
        if measure_name not in self.measures_map or state.get(measure_name, self._UNVISITED) == self._VISITING:
            return 0

        stack: List[Tuple[str, bool]] = [(measure_name, False)]
        while stack:
            node, post_order = stack.pop()
            if post_order:
                deps = self.measures_map[node].direct_measure_dependencies
                if not deps:
                    depth_cache[node] = 0
                else:
                    max_child_depth = 0
                    for dep in deps:
                        if dep in depth_cache and depth_cache[dep] > max_child_depth:
                            max_child_depth = depth_cache[dep]
                    depth_cache[node] = max_child_depth + 1
                state[node] = self._VISITED
                continue

            if state.get(node, self._UNVISITED) != self._UNVISITED or node not in self.measures_map:
                continue

            measure = self.measures_map[node]
            if not measure.direct_measure_dependencies:
                depth_cache[node] = 0
                state[node] = self._VISITED
                continue

            state[node] = self._VISITING
            stack.append((node, True))
            for dep in measure.direct_measure_dependencies:
                if dep in self.measures_map and state.get(dep, self._UNVISITED) == self._UNVISITED:
                    stack.append((dep, False))

        return depth_cache.get(measure_name, 0)
