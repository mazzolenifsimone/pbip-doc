"""
Power Query (M) Lineage Resolver.
Analyzes M expressions, detects connector source calls, and resolves
multi-step query dependencies transitively from raw data sources to final model tables.
100% Python Standard Library implementation with zero external runtime dependencies.
Powered by AST recursive-descent parsing (m_parser.py) and step graph analysis (m_step_graph.py).
"""

from typing import Dict, List, Set, Tuple, Optional, Any
from .model_schema import (
    PowerQuerySource,
    PowerQueryLineageNode,
    PowerQueryMergeJoin,
    PowerQueryColumnTransformation,
    RE_DIRECTQUERY_AS_SOURCE,
    PBI_ENDPOINT_MARKERS,
    extract_inherited_model_from_source,
)
from .m_table_parser import parse_m_inline_table
from .m_parser import parse_m, MSectionDocument, MLiteral, MMetadataExpr, MUnresolvedExpr
from .m_step_graph import MStepGraph, _ast_to_raw_snippet


class MLineageResolver:
    """
    Parses Power Query M code, tracks inter-query dependencies,
    and extracts original data sources (SQL, SharePoint, Web, Excel, etc.)
    using AST analysis, backward slicing, and symbolic dataflow.
    """

    def __init__(self, raw_queries: Dict[str, Dict[str, Any]]):
        """
        raw_queries: dictionary of query_name -> {
            "m_code": str,
            "target_table": Optional[str],
            "is_staging": bool
        }
        """
        self.raw_queries = dict(raw_queries)
        self._unpack_section_queries()
        self.known_query_names = set(self.raw_queries.keys())
        self.known_parameter_names = {
            q_name for q_name, q_info in self.raw_queries.items()
            if q_info.get("kind") == "parameter"
            or q_info.get("expression_kind") == "parameter"
            or "IsParameterQuery" in q_info.get("m_code", "")
            or "IsParameterQuery" in q_info.get("expression", "")
        }
        self.nodes: Dict[str, PowerQueryLineageNode] = {}
        self._build_nodes()
        self._resolve_transitive_lineage()

    def _unpack_section_queries(self):
        """
        If any query in raw_queries defines an M section document
        (e.g. 'section SecName; shared QueryA = ...; shared QueryB = ...;'),
        extracts each shared member into raw_queries as an autonomous entry.
        """
        extra_queries: Dict[str, Dict[str, Any]] = {}
        sections_to_remove: List[str] = []

        for q_name, q_info in list(self.raw_queries.items()):
            code = q_info.get("m_code") or q_info.get("expression") or ""
            if "section" in code:
                try:
                    ast = parse_m(code)
                    if isinstance(ast, MSectionDocument):
                        sections_to_remove.append(q_name)
                        for member in ast.members:
                            if member.is_shared:
                                code_str = getattr(member, "raw_code", "") or _ast_to_raw_snippet(member.expression, max_len=0)
                                extra_queries[member.name] = {
                                    "m_code": code_str,
                                    "expression_ast": member.expression,
                                    "target_table": None,
                                    "is_staging": True,
                                    "section_name": ast.section_name,
                                }
                except Exception:
                    pass

        if extra_queries:
            for s_name in sections_to_remove:
                if s_name not in extra_queries:
                    del self.raw_queries[s_name]
            self.raw_queries.update(extra_queries)

    @staticmethod
    def _endpoint_key(val: str) -> str:
        """Normalizes path/endpoint string for deduplication."""
        return val.strip().lower().replace("/", "\\")

    @classmethod
    def _source_identity_key(cls, s: PowerQuerySource) -> str:
        """Computes resource identity key prioritizing endpoint/connection over generic types."""
        if s.endpoint_or_path:
            return f"path:{cls._endpoint_key(s.endpoint_or_path)}"
        if s.server and s.database:
            return f"server_db:{s.server.strip().lower()} / {s.database.strip().lower()}"
        if s.server:
            return f"server:{s.server.strip().lower()}"
        if s.database:
            return f"db:{s.database.strip().lower()}"
        if s.connection_string:
            return f"conn:{cls._endpoint_key(s.connection_string)}"
        return f"{s.source_type}:{s.raw_snippet or ''}"

    _PBI_ENDPOINT_MARKERS = PBI_ENDPOINT_MARKERS

    @classmethod
    def _is_pbi_endpoint(cls, server: Optional[str]) -> bool:
        if not server:
            return False
        srv_low = str(server).lower()
        return any(pbi in srv_low for pbi in cls._PBI_ENDPOINT_MARKERS)

    @classmethod
    def _enrich_remote_model_source(cls, src: PowerQuerySource, query_name: Optional[str] = None) -> None:
        """Promotes Analysis Services / Power BI endpoints and DirectQuery-to-AS queries to canonical remote model metadata."""
        q_clean = str(query_name).strip().strip("'\"") if query_name else ""
        dq_model = extract_inherited_model_from_source(q_clean) if (q_clean and RE_DIRECTQUERY_AS_SOURCE.search(q_clean)) else None
        stype_up = (src.source_type or "").upper()
        is_pbi_ep = cls._is_pbi_endpoint(src.server)

        if stype_up == "ANALYSIS_SERVICES" and (is_pbi_ep or dq_model):
            src.source_type = "POWERBI_SEMANTIC_MODEL"
            stype_up = "POWERBI_SEMANTIC_MODEL"

        if stype_up == "POWERBI_SEMANTIC_MODEL" or (stype_up == "ANALYSIS_SERVICES" and dq_model):
            src.is_remote_model = True
            if not src.target_model_name:
                src.target_model_name = (src.database if src.database and src.database != "—" else None) or dq_model
        elif src.is_remote_model and not src.target_model_name:
            src.target_model_name = (src.database if src.database and src.database != "—" else None) or dq_model

    @classmethod
    def _merge_source_into_dict(cls, sources_dict: Dict[str, PowerQuerySource], s: PowerQuerySource):
        """Merges a source into dictionary, allowing specialized source types to supersede generic ones."""
        key = cls._source_identity_key(s)
        if key not in sources_dict:
            sources_dict[key] = s
        else:
            existing = sources_dict[key]
            if existing.source_type in (
                "LOCAL_FILE",
                "WEB_API",
                "SHAREPOINT",
                "AZURE_BLOB",
                "AZURE_DATALAKE",
            ) and s.source_type in (
                "EXCEL_FILE",
                "CSV_FILE",
                "PARQUET_FILE",
                "JSON_FILE",
                "XML_FILE",
            ):
                sources_dict[key] = s
            elif existing.source_type == "INHERITED_ENTITY" and s.source_type in ("ANALYSIS_SERVICES", "POWERBI_SEMANTIC_MODEL"):
                sources_dict[key] = s
            elif existing.source_type == "ANALYSIS_SERVICES" and s.source_type == "POWERBI_SEMANTIC_MODEL":
                sources_dict[key] = s
            elif s.is_remote_model and not existing.is_remote_model:
                existing.is_remote_model = True
                if s.target_model_name and not existing.target_model_name:
                    existing.target_model_name = s.target_model_name

    def _extract_column_transformations_and_merges(
        self, m_code: str
    ) -> Tuple[Dict[str, Any], List[PowerQueryMergeJoin]]:
        """
        Extracts column-level transformations (AddColumn, CombineColumns, DuplicateColumn,
        IndexColumn, SplitColumn, RenameColumns) and detailed table joins (NestedJoin, Join, CrossJoin, ExpandTableColumn).
        """
        if not m_code:
            return {}, []
        try:
            ast = parse_m(m_code)
            graph = MStepGraph(ast, raw_code=m_code, known_query_names=self.known_query_names, known_parameter_names=self.known_parameter_names)
            return graph.column_transformations, graph.merges
        except Exception:
            return {}, []

    def _build_nodes(self):
        """Initial pass: parse dependencies, immediate sources, column transformations, and merges for each query."""
        for query_name, info in self.raw_queries.items():
            m_code = info.get("m_code") or info.get("expression") or ""
            target_table = info.get("target_table")
            is_staging = info.get("is_staging", False)

            # AST and Step Graph analysis
            try:
                ast = info.get("expression_ast") or parse_m(m_code)
            except Exception:
                ast = MUnresolvedExpr(raw=m_code)
            graph = MStepGraph(ast, raw_code=m_code, known_query_names=self.known_query_names, known_parameter_names=self.known_parameter_names)

            steps = graph.get_lineage_steps()
            unused_steps = graph.get_unused_steps()
            immediate_sources = list(graph.root_sources)
            for src in immediate_sources:
                self._enrich_remote_model_source(src, query_name=query_name)
            col_transformations = graph.column_transformations
            merges = graph.merges

            # Tag source table on transformations if not set
            for tf in col_transformations.values():
                if not tf.get("m_source_table"):
                    if isinstance(tf, PowerQueryColumnTransformation):
                        tf.m_source_table = query_name
                    elif isinstance(tf, dict):
                        tf["m_source_table"] = query_name

            # Detect direct dependencies
            direct_deps = sorted(list(graph.direct_dependencies - {query_name}))

            # Detect inline table (#table)
            inline_tbl = parse_m_inline_table(m_code)
            is_inline = inline_tbl is not None
            inline_cols = inline_tbl.columns if inline_tbl else []
            inline_types = inline_tbl.column_types if inline_tbl else {}
            inline_rows = inline_tbl.rows if inline_tbl else []
            inline_md = inline_tbl.to_markdown_table() if inline_tbl else None

            description = info.get("description")
            query_group = info.get("query_group")
            lineage_tag = info.get("lineage_tag")
            kind = info.get("kind")

            # Check parameter query
            is_param = graph.is_parameter or ("IsParameterQuery" in m_code or "meta [IsParameterQuery=true" in m_code)
            if is_param:
                kind = "parameter"
                is_staging = False

            # Check M custom function (AST-driven via MFunctionExpr)
            is_m_fn = graph.is_custom_function or (kind == "function")
            fn_params = graph.function_parameters
            fn_ret = graph.function_return_type
            if is_m_fn and not kind:
                kind = "function"

            effective_target_table = target_table or (query_name if (not is_staging and not is_param) else None)
            if is_m_fn or kind == "function":
                expr_type = "CUSTOM_FUNCTION"
            elif is_param or kind == "parameter" or "IsParameterQuery" in m_code or "IsParameterQueryRequired" in m_code:
                expr_type = "PARAMETER"
            elif effective_target_table:
                expr_type = "LOADED_TABLE"
            elif is_inline or "#table" in m_code:
                expr_type = "INLINE_TABLE"
            else:
                expr_type = "STAGING_QUERY"

            self.nodes[query_name] = PowerQueryLineageNode(
                query_name=query_name,
                target_table=effective_target_table,
                is_staging=is_staging,
                direct_dependencies=direct_deps,
                all_upstream_queries=[],
                downstream_queries=[],
                downstream_tables=[],
                root_sources=immediate_sources,
                full_m_expression=m_code,
                steps=steps,
                unused_steps=unused_steps,
                merges=merges,
                column_transformations=col_transformations,
                description=description,
                query_group=query_group,
                lineage_tag=lineage_tag,
                expression_kind=kind,
                is_m_function=is_m_fn,
                m_function_parameters=fn_params,
                m_function_return_type=fn_ret,
                parameter_value=graph.parameter_value,
                parameter_type=graph.parameter_type,
                parameter_required=graph.parameter_required,
                is_inline_table=is_inline,
                inline_table_columns=inline_cols,
                inline_table_column_types=inline_types,
                inline_table_rows=inline_rows,
                inline_table_markdown=inline_md,
                expression_type=expr_type,
            )

    def _resolve_transitive_lineage(self):
        """
        Computes transitive upstream dependencies, propagates root sources,
        inherits upstream column transformations & merges, resolves cross-expression parameters,
        and computes downstream pointers.
        """
        # First compute downstream pointers
        for name, node in self.nodes.items():
            for dep in node.direct_dependencies:
                if dep in self.nodes:
                    if name not in self.nodes[dep].downstream_queries:
                        self.nodes[dep].downstream_queries.append(name)

        # Transitive closure for all_upstream_queries, root_sources, and column_transformations
        for query_name, node in self.nodes.items():
            visited: Set[str] = set()
            all_sources: Dict[str, PowerQuerySource] = {}

            # Add direct sources
            for s in node.root_sources:
                self._merge_source_into_dict(all_sources, s)

            # Breadth-first search for ancestors
            queue = list(node.direct_dependencies)
            while queue:
                curr = queue.pop(0)
                if curr in visited or curr not in self.nodes or curr == query_name:
                    continue
                visited.add(curr)
                parent_node = self.nodes[curr]

                # Inherit root sources from parent
                for s in parent_node.root_sources:
                    self._merge_source_into_dict(all_sources, s)

                # Queue grandparents
                for p_dep in parent_node.direct_dependencies:
                    if p_dep not in visited:
                        queue.append(p_dep)

            node.all_upstream_queries = sorted(list(visited))
            node.root_sources = list(all_sources.values())

            # Inherit column transformations and merges from upstream queries (e.g. Staging queries)
            for u_query in node.all_upstream_queries:
                if u_query in self.nodes:
                    parent_node = self.nodes[u_query]
                    for col_name, tf in parent_node.column_transformations.items():
                        if col_name not in node.column_transformations:
                            node.column_transformations[col_name] = tf
                    for m_join in parent_node.merges:
                        if not any(existing.step_name == m_join.step_name and existing.joined_query == m_join.joined_query for existing in node.merges):
                            node.merges.append(m_join)

        # Parameter resolution: if any root source uses a parameter query name, resolve its value via AST
        parameter_values: Dict[str, str] = {}
        for q_name, q_node in self.nodes.items():
            if q_node.expression_kind == "parameter" or "meta [IsParameterQuery" in q_node.full_m_expression:
                if q_node.parameter_value is not None:
                    parameter_values[q_name] = q_node.parameter_value
                elif q_node.full_m_expression:
                    try:
                        p_ast = parse_m(q_node.full_m_expression)
                        if isinstance(p_ast, MMetadataExpr):
                            p_ast = p_ast.expr
                        if isinstance(p_ast, MLiteral):
                            if p_ast.literal_type == "boolean":
                                parameter_values[q_name] = "true" if p_ast.value else "false"
                            elif p_ast.value is not None:
                                parameter_values[q_name] = str(p_ast.value)
                    except Exception:
                        pass

        if parameter_values:
            for q_name, node in self.nodes.items():
                for src in node.root_sources:
                    if src.server and src.server in parameter_values:
                        src.server = parameter_values[src.server]
                    if src.database and src.database in parameter_values:
                        src.database = parameter_values[src.database]
                    if src.endpoint_or_path and src.endpoint_or_path in parameter_values:
                        src.endpoint_or_path = parameter_values[src.endpoint_or_path]
                    self._enrich_remote_model_source(src, query_name=q_name)

        # Compute downstream final tables for all queries (especially staging)
        for query_name, node in self.nodes.items():
            downstream_tables: Set[str] = set()
            visited: Set[str] = set()
            queue = list(node.downstream_queries)

            if node.target_table:
                downstream_tables.add(node.target_table)

            while queue:
                curr = queue.pop(0)
                if curr in visited or curr not in self.nodes:
                    continue
                visited.add(curr)
                child_node = self.nodes[curr]
                if child_node.target_table:
                    downstream_tables.add(child_node.target_table)
                queue.extend(child_node.downstream_queries)

            node.downstream_tables = sorted(list(downstream_tables))

    def get_lineage_for_table(self, table_name: str) -> Optional[PowerQueryLineageNode]:
        """Returns the complete lineage node for a specific table."""
        if table_name in self.nodes:
            return self.nodes[table_name]
        for node in self.nodes.values():
            if node.target_table == table_name:
                return node
        return None

    def get_lineage_for_query(self, query_name: str) -> Optional[PowerQueryLineageNode]:
        """Alias for get_lineage_for_expression."""
        return self.nodes.get(query_name)

    def get_all_nodes(self) -> Dict[str, PowerQueryLineageNode]:
        return self.nodes

    def get_all_root_sources(self) -> List[PowerQuerySource]:
        """Returns unique physical sources across the entire semantic model."""
        unique_sources: Dict[str, PowerQuerySource] = {}
        for node in self.nodes.values():
            for s in node.root_sources:
                self._merge_source_into_dict(unique_sources, s)
        return list(unique_sources.values())
