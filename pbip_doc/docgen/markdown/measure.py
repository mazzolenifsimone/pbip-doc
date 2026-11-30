"""
Measure Markdown Document Builder.

Owns: MeasureDocBuilder (per-measure Markdown documentation with formatted DAX, lineage, and KPI metadata).
Inputs: Measure dict, canonical semantic model dict, DocGenConfig, optional RouteManifest.
Outputs: Modular Markdown document with YAML frontmatter for a single DAX measure.
Depends on: docgen.config, docgen.link_resolver, docgen.section_engine, docgen.layout_engine, docgen.utils, dax_formatter.
"""

from typing import Dict, Any, Optional
from ..config import (
    DocGenConfig,
    CANONICAL_MEASURES_SUBDIR,
)
from ..link_resolver import LinkResolver
from ..section_engine import DocSection
from ..layout_engine import render_document_markdown
from ..utils import (
    WS_REL_ROOT_FROM_MEASURE,
    format_yaml_frontmatter,
    sanitize_filename,
    clean_project_name,
    get_measure_lookup_map,
    get_measure_table_map,
    get_table_lookup_map,
    get_upstream_measure_ref,
    resolve_remote_table_context,
    resolve_remote_table_url,
    resolve_remote_measure_url,
    resolve_remote_measure_context,
    resolve_function_metadata,
    get_known_udf_names,
    escape_markdown_table_cell,
)
from ...dax_formatter import format_dax


class MeasureDocBuilder:
    """
    Builds modular markdown chapters for a single DAX measure in the semantic model.
    """

    def __init__(
        self,
        measure_data: Dict[str, Any],
        full_model: Dict[str, Any],
        config: Optional[DocGenConfig] = None,
        project_name: Optional[str] = None,
        route_manifest: Optional[Any] = None,
    ):
        self.measure = measure_data
        self.model = full_model
        self.config = config or DocGenConfig()
        self.project_name = clean_project_name(
            project_name or self.config.project_name or full_model.get("project_name") or full_model.get("model_name")
        )
        self.name = measure_data.get("name", "UnnamedMeasure")
        self.table = measure_data.get("table", "Model")
        self.route_manifest = route_manifest
        self.link_resolver = LinkResolver.for_entity_builder(
            self.config,
            self.route_manifest,
            "measure",
            self.name,
            f"{CANONICAL_MEASURES_SUBDIR}/{sanitize_filename(self.table)}/{sanitize_filename(self.name)}.md",
            is_html=False,
            model_data=self.model,
            project_name=self.project_name,
            table_name=self.table,
        )
        self.depth = measure_data.get("calculation_depth", 0)
        self.dax = measure_data.get("dax_expression", "")
        self.format_string = measure_data.get("format_string")
        self.format_string_definition = measure_data.get("format_string_definition")
        self.description = measure_data.get("description")
        self.direct_deps = measure_data.get("direct_measure_dependencies", [])
        self.all_upstream = measure_data.get("all_upstream_measures", [])
        self.downstream = measure_data.get("downstream_measures", [])
        self.referenced_functions = measure_data.get("referenced_functions", [])
        norm_cols = []
        for rc in measure_data.get("referenced_columns", []):
            if isinstance(rc, dict):
                t_name = rc.get("table", self.table)
                c_name = rc.get("column", "")
            elif isinstance(rc, (list, tuple)) and len(rc) >= 2:
                t_name, c_name = str(rc[0]), str(rc[1])
            elif isinstance(rc, str) and "[" in rc:
                t_name, c_name = rc.split("[", 1)
                c_name = c_name.rstrip("]")
            else:
                t_name, c_name = self.table, str(rc)
            if not self.config.is_table_excluded(t_name):
                norm_cols.append({"table": t_name, "column": c_name})
        self.referenced_cols = norm_cols
        self.referenced_tables = [
            t for t in measure_data.get("referenced_tables", [])
            if not self.config.is_table_excluded(t)
        ]
        self.measure_lookup = get_measure_lookup_map(full_model)
        self.measure_table_map = get_measure_table_map(full_model)
        self.table_lookup = get_table_lookup_map(full_model)
        self.known_udfs = get_known_udf_names(full_model)

    def _is_measure_published(self, target_measure_name: str) -> bool:
        """Checks if a target measure is published as a dedicated markdown file."""
        target_m = self.measure_lookup.get(target_measure_name)
        if target_m:
            return self.config.is_measure_published(target_m)
        return True

    def _get_measure_link(self, target_measure_name: str) -> Optional[str]:
        """Computes the relative or absolute markdown link to another measure file."""
        target_table = self.measure_table_map.get(target_measure_name, self.table)
        return self.link_resolver.resolve_measure_url(target_table, target_measure_name, model_scoped=True)

    def _format_table_reference_md(self, table_name: str) -> str:
        """Formats a table reference link from a measure page, including Workspace cross-model resolution."""
        target_tbl = self.table_lookup.get(table_name)
        tbl_published = self.config.is_table_published(target_tbl) if target_tbl else True
        if tbl_published:
            target_url = self.link_resolver.resolve_table_url(table_name, model_scoped=True)
            return f"[{table_name}]({target_url})" if target_url else f"`{table_name}`"
        ext_url = resolve_remote_table_url(
            target_tbl,
            table_name,
            self.model,
            self.config,
            WS_REL_ROOT_FROM_MEASURE,
            ".md",
            route_manifest=self.route_manifest,
            from_doc_path=self.link_resolver.current_doc_path,
        )
        t_ctx = resolve_remote_table_context(target_tbl, table_name, self.model, route_manifest=self.route_manifest) if target_tbl else None
        origin_suffix = f" *(Origin: `{t_ctx['remote_table_name']}`)*" if (t_ctx and t_ctx["is_renamed"]) else ""
        if ext_url:
            return f"[{table_name}]({ext_url}) *(Inherited Entity)*{origin_suffix}"
        if target_tbl and target_tbl.get("is_inherited"):
            return f"`{table_name}` *(Inherited Entity)*{origin_suffix}"
        return f"`{table_name}`"

    def _resolve_host_table_link(self) -> str:
        return self._format_table_reference_md(self.table)

    def build_markdown(self) -> str:
        """Assembles all enabled modular sections into a pristine Markdown document according to document layout."""
        frontmatter_str = self._build_frontmatter() if self.config.include_yaml_frontmatter else None
        header_block = self._build_header_block()

        registry = {
            "description": self._section_description,
            "dax_formula": self._section_dax,
            "dax": self._section_dax,
            "referenced_columns": self._section_referenced_columns,
            "direct_dependencies": self._section_upstream,
            "upstream_dependencies": self._section_upstream,
            "upstream": self._section_upstream,
            "downstream_dependencies": self._section_downstream,
            "downstream": self._section_downstream,
            "details": self._section_tech_specs,
            "tech_specs": self._section_tech_specs,
            "rag": self._section_rag,
            "rag_context": self._section_rag,
        }
        return render_document_markdown(
            doc_type="measure",
            frontmatter_str=frontmatter_str,
            header_block=header_block,
            registry=registry,
            config=self.config,

        )

    def _build_frontmatter(self) -> str:
        """Constructs YAML frontmatter for RAG indexing and cataloging."""
        tags = [
            "semantic_model",
            "dax_measure",
            f"depth_{self.depth}",
            sanitize_filename(self.table),
            sanitize_filename(self.name),
        ]
        if self.project_name:
            tags.append(sanitize_filename(self.project_name))
        if self.depth == 0:
            tags.append("base_measure")
        else:
            tags.append("composite_measure")

        frontmatter_data = {
            "title": f"Measure: [{self.name}]",
            "pbip_project": self.project_name,
            "entity_name": self.name,
            "doc_type": "dax_measure",
            "table_name": self.table,
            "calculation_depth": self.depth,
            "is_base_measure": self.depth == 0,
            "is_inherited": self.measure.get("is_inherited", False),
            "is_external_measure": self.measure.get("is_external_measure", False),
            "out_of_scope": self.measure.get("out_of_scope", False),
            "description": self.description,
            "format_string": self.format_string or "Standard",
            "direct_dependencies_count": len(self.direct_deps),
            "upstream_dependencies_count": len(self.all_upstream),
            "referenced_functions_count": len(self.referenced_functions),
            "downstream_measures_count": len(self.downstream),
            "referenced_tables_count": len(self.referenced_tables),
            "referenced_columns_count": len(self.referenced_cols),
            "tags": tags,
        }
        return format_yaml_frontmatter(frontmatter_data)

    def _build_header_block(self) -> str:
        table_link = self._resolve_host_table_link()
        model_url = self.link_resolver.resolve_model_overview_url()
        model_link = f"[{self.project_name}]({model_url})" if model_url else f"`{self.project_name}`"
        return "\n".join([
            f"# Measure: `[{self.name}]`",
            "",
            f"**Model**: {model_link} | **Home Table**: {table_link} | **Calculation Depth**: `Depth {self.depth}` | **Downstream Impact**: `{len(self.downstream)} Dependent Measures`",
        ])

    # 1. Description
    def _section_description(self) -> DocSection:
        lines = [
            "## Description",
            "",
        ]

        if self.description:
            lines.append(f"> {self.description}")
        else:
            lines.append("*No description provided.*")
        lines.append("")

        eff_table = self.table
        if self.measure.get("is_inherited") or self.measure.get("is_external_measure"):
            host_tbl = next((t for t in self.model.get("tables", []) if t.get("name") == self.table), None)
            ctx = resolve_remote_measure_context(
                self.measure,
                self.name,
                self.table,
                host_tbl,
                model_data=self.model,
                config=self.config,
                route_manifest=self.route_manifest,
            )
            eff_table = ctx["remote_table_name"]
            ext_url = resolve_remote_measure_url(
                self.measure,
                self.name,
                self.table,
                host_tbl,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_MEASURE,
                ".md",
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
                remote_context=ctx,
            )
            origin_note = f" (Origin: `[{ctx['remote_measure_name']}]`)" if ctx.get("is_renamed") else ""
            via_model = ctx.get("via_model")
            via_note = f" *(via `{via_model}`)*" if via_model else ""
            if ext_url:
                lines.append(f"> ℹ️ **External Measure**: This measure is declared via `EXTERNALMEASURE(...)` pointing to upstream measure [{self.name}]({ext_url}){via_note}{origin_note}.")
            else:
                lines.append(f"> ℹ️ **External Measure**: This measure is declared via `EXTERNALMEASURE(...)` pointing to an upstream semantic model{via_note}{origin_note}.")
            lines.append("")

        if self.depth == 0:
            lines.append(
                f"The measure **`[{self.name}]`** is a base-level metric that directly aggregates records "
                f"from the physical table `{eff_table}` without intermediate measures."
            )
        else:
            lines.append(
                f"The measure **`[{self.name}]`** is a derived KPI of level {self.depth}. It combines or alters the evaluation "
                f"context of {len(self.direct_deps)} upstream measures ({', '.join(f'`[{d}]`' for d in self.direct_deps)})."
            )

        return DocSection(
            section_id="tab-desc",
            title="Description",
            nav_label="Description",
            content="\n".join(lines),
        )

    # 2. DAX
    def _section_dax(self) -> Optional[DocSection]:
        dax_formatted = format_dax(
            self.dax,
            name=self.name,
            entity_type="measure",
            table_name=self.table,
            known_udfs=self.known_udfs,
        )
        content = "\n".join([
            "## DAX Formula",
            "```dax",
            dax_formatted,
            "```",
        ])
        return DocSection(
            section_id="tab-dax",
            title="DAX",
            nav_label="DAX",
            content=content,
        )

    # 3. Referenced Columns
    def _section_referenced_columns(self) -> Optional[DocSection]:
        lines = ["## Referenced Physical Columns & Tables"]

        if self.referenced_cols:
            lines.append("The DAX formula directly accesses the following fields from the data model:")
            lines.append("")
            for rc in self.referenced_cols:
                tbl = rc.get("table", "")
                col = rc.get("column", "")
                table_link = self._format_table_reference_md(tbl)
                lines.append(f"- Table {table_link} ➔ Column `{col}`")
        elif self.referenced_tables:
            lines.append("The DAX formula references the following tables:")
            lines.append("")
            for tbl in self.referenced_tables:
                table_link = self._format_table_reference_md(tbl)
                lines.append(f"- Table {table_link}")
        else:
            lines.append("- *No physical or calculated columns directly referenced.*")

        return DocSection(
            section_id="tab-cols",
            title="Referenced Columns",
            nav_label=f"Referenced Columns ({len(self.referenced_cols)})",
            content="\n".join(lines),
        )

    def _format_upstream_measure_md(self, dep_name: str) -> str:
        """Formats a single upstream measure reference in Markdown, reading pre-computed provenance (DEV-067)."""
        ref = get_upstream_measure_ref(
            self.measure,
            dep_name,
            self.model,
            measure_lookup=self.measure_lookup,
            table_lookup=self.table_lookup,
        )
        if not ref.get("is_known"):
            return f"`[{dep_name}]`"

        dep_m = self.measure_lookup.get(dep_name)
        local_target_tbl = ref.get("table") or self.measure_table_map.get(dep_name) or ""
        target_tbl_obj = self.table_lookup.get(local_target_tbl) if local_target_tbl else None
        is_remote = bool(ref.get("is_remote"))

        if (not self.config.include_inherited_entities and is_remote) or (not self._is_measure_published(dep_name) and is_remote):
            ctx = resolve_remote_measure_context(
                dep_m,
                dep_name,
                local_target_tbl,
                target_tbl_obj,
                model_data=self.model,
                config=self.config,
                route_manifest=self.route_manifest,
            )
            inh_model = ctx["inherited_model_name"]
            model_url = self.link_resolver.resolve_model_overview_url(inh_model) if inh_model else None
            if model_url:
                model_suffix = f" - Model: [**{inh_model}**]({model_url})"
            elif inh_model:
                model_suffix = f" - Model: `{inh_model}`"
            else:
                model_suffix = ""
            ext_url = resolve_remote_measure_url(
                dep_m,
                dep_name,
                local_target_tbl,
                target_tbl_obj,
                self.model,
                self.config,
                WS_REL_ROOT_FROM_MEASURE,
                ".md",
                route_manifest=self.route_manifest,
                from_doc_path=self.link_resolver.current_doc_path,
                remote_context=ctx,
            )
            origin_suffix = f" *(Origin: `[{ctx['remote_measure_name']}]`)*" if ctx.get("is_renamed") else ""
            via_model = ctx.get("via_model")
            via_suffix = f" *(via `{via_model}`)*" if via_model else ""
            if ext_url:
                return f"[{dep_name}]({ext_url}) *(External Measure{model_suffix})*{via_suffix}{origin_suffix}"
            return f"`[{dep_name}]` *(External Measure{model_suffix})*{via_suffix}{origin_suffix}"

        if self._is_measure_published(dep_name):
            meas_link = (
                self.link_resolver.resolve_measure_url(local_target_tbl, dep_name, model_scoped=True)
                if local_target_tbl
                else None
            )
            return f"[{dep_name}]({meas_link})" if meas_link else f"`[{dep_name}]`"
        return f"`[{dep_name}]`"

    # 4. Upstream Dependency
    def _section_upstream(self) -> Optional[DocSection]:
        lines = ["## Upstream Calculation Tree (Direct and Transitive Dependencies)"]

        if not self.direct_deps:
            lines.append(
                "- **Dependencies on other Measures**: None (Terminal base measure computed directly over physical columns)."
            )
        else:
            lines.append("### Directly Referenced Measures:")
            for dep in self.direct_deps:
                lines.append(f"- {self._format_upstream_measure_md(dep)}")

            if len(self.all_upstream) > len(self.direct_deps):
                lines.append("")
                lines.append("### Full Transitive Closure (All recursively upstream measures):")
                for u in self.all_upstream:
                    lines.append(f"- {self._format_upstream_measure_md(u)}")

        if self.referenced_functions:
            lines.append("")
            lines.append("### Referenced User-Defined Functions (UDFs):")
            lines.append("This measure invokes the following custom model functions defined in `functions.tmdl`:")
            lines.append("")
            lines.append("| Function | Parameters | Return Type | Data Model |")
            lines.append("| :--- | :--- | :--- | :--- |")
            for fn_name in self.referenced_functions:
                fn_meta = resolve_function_metadata(self.model, fn_name, fallback_model_name=self.project_name)
                fn_url = self.link_resolver.resolve_function_url(fn_name, model_scoped=True)
                fn_link = f"[{fn_name}]({fn_url})" if fn_url else f"`{fn_name}`"
                sig_esc = escape_markdown_table_cell(fn_meta["parameters_signature"])
                ret_esc = escape_markdown_table_cell(fn_meta["return_type"])
                mod_esc = escape_markdown_table_cell(fn_meta["model_name"])
                lines.append(f"| {fn_link} | {sig_esc} | {ret_esc} | {mod_esc} |")

        total_upstream = len(self.direct_deps) + len(self.referenced_functions)
        return DocSection(
            section_id="tab-upstream",
            title="Upstream Dependency",
            nav_label=f"Upstream ({total_upstream})",
            content="\n".join(lines),
        )

    # 5. Downstream Dependency
    def _section_downstream(self) -> Optional[DocSection]:
        lines = [
            "## Downstream Impact Analysis (Where Used)",
            "",
        ]

        if not self.downstream:
            lines.append(
                "This measure is **not referenced by any other DAX measures**. "
                "It serves as an end-user indicator exposed directly to reports, visual cards, or dashboards."
            )
        else:
            lines.append(
                f"⚠️ **Impact Warning**: Modifying the logic or data type of this measure will directly affect **{len(self.downstream)}** downstream measures:"
            )
            lines.append("")
            for child in sorted(self.downstream):
                child_link = self._get_measure_link(child)
                link = f"[{child}]({child_link})" if child_link else f"`[{child}]`"
                lines.append(f"- {link}")

        return DocSection(
            section_id="tab-downstream",
            title="Downstream Dependency",
            nav_label=f"Downstream ({len(self.downstream)})",
            content="\n".join(lines),
        )

    def _get_depth_label(self) -> str:
        return (
            "Base Measure (Depth 0 - direct calculation over physical columns)"
            if self.depth == 0
            else f"Composite Measure (Depth {self.depth} - calculated over other measures)"
        )

    # 6. Technical Specifications
    def _section_tech_specs(self) -> DocSection:
        depth_label = self._get_depth_label()
        model_key = self.measure.get("model_key", f"{self.table}[{self.name}]")
        table_link = self._resolve_host_table_link()
        disp_folder = self.measure.get("display_folder") or self.measure.get("displayFolder") or "—"
        fmt_str = f"`{self.format_string}`" if self.format_string else "—"
        hidden_str = "Yes" if self.measure.get("is_hidden") else "No"
        ext_str = "Yes" if self.measure.get("is_external_measure") else "No"

        lines = [
            "## Technical Specifications",
            "",
            "| Property | Value |",
            "| :--- | :--- |",
            f"| **Model Key** | `{model_key}` |",
            f"| **Host Table** | {table_link} |",
            f"| **Calculation Depth** | `Depth {self.depth}` |",
            f"| **DAG Hierarchy** | `{depth_label}` |",
            f"| **Display Folder** | `{disp_folder}` |",
            f"| **Format String** | {fmt_str} |",
        ]
        if self.format_string_definition:
            clean_fmt_def = escape_markdown_table_cell(" ".join(str(self.format_string_definition).split()))
            lines.append(f"| **Dynamic Format String** | `{clean_fmt_def}` |")
        lines.extend([
            f"| **Hidden in View Mode** | `{hidden_str}` |",
            f"| **External Bound (Composite)** | `{ext_str}` |",
        ])
        return DocSection(
            section_id="tab-tech",
            title="Technical Specifications",
            nav_label="Technical Specifications",
            content="\n".join(lines),
        )

    # 7. Semantic Context for AI & RAG (always after Technical Specifications)
    def _section_rag(self) -> Optional[DocSection]:
        lines = [
            "## Semantic Context for AI & RAG",
            "",
            "Semantic retrieval guidance for AI assistants and Vector Search engines:",
            "",
            f"- **Business Concept**: `{self.name}` within the `{self.table}` domain.",
            f"- **Complexity Level**: Level {self.depth} in the Directed Acyclic Graph (DAG).",
            "- **Common Business Questions Answered by This Measure**:",
            f"  - What is the value or trend of `{self.name}`?",
            f"  - How is `{self.name}` calculated in the semantic model?",
            f"  - Which underlying metrics contribute to `{self.name}`?",
        ]

        if self.downstream:
            lines.append(f"  - If the logic of `{self.name}` changes, which other measures will be affected?")

        return DocSection(
            section_id="tab-rag",
            title="Semantic Context for AI & RAG",
            nav_label="AI & RAG Context",
            content="\n".join(lines),
        )
