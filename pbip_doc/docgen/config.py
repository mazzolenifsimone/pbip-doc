"""
Documentation Generator Configuration & Options.
Controls modular chapter composition, details to include, and RAG optimization flags.
Vanilla Python implementation.
"""

import difflib
import json
import os
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import List, Optional, Dict, Any, Tuple, Union, Iterable, Set

from .utils import sanitize_filename, join_doc_path
from ..model_schema import (
    extract_external_measure_metadata,
    extract_inherited_model_from_source,
)

# Canonical directory conventions for single-model and workspace portals (immutable standards)
CANONICAL_MODELS_SUBDIR = "models"
CANONICAL_REPORTS_SUBDIR = "reports"
CANONICAL_TABLES_SUBDIR = "tables"
CANONICAL_MEASURES_SUBDIR = "measures"
CANONICAL_FUNCTIONS_SUBDIR = "functions"
CANONICAL_EXPRESSIONS_SUBDIR = "etl"
CANONICAL_VISUALS_SUBDIR = "visuals"
CANONICAL_DIAGRAMS_SUBDIR = "diagrams"
CANONICAL_ASSETS_SUBDIR = "assets"


@dataclass
class DocGenConfig:
    # Ingestion Scope toggles (what gets scanned and ingested into the knowledge graph)
    read_models: bool = True
    read_reports: bool = True

    # Macro documentation family publication toggles (Publication Scope / Client-level switches)
    include_models: bool = True
    include_reports: bool = True
    include_etl: bool = True

    # Domain Filtering & Exclusions
    exclude_auto_date_tables: bool = True
    excluded_tables: List[str] = field(default_factory=list)
    excluded_table_patterns: List[str] = field(
        default_factory=lambda: [
            r"^LocalDateTable_.*",
            r"^DateTableTemplate_.*",
            r"^LocalDateTable\b.*",
        ]
    )
    include_inherited_entities: bool = False

    # Layout & Content
    include_yaml_frontmatter: bool = True
    layout_config: Optional[Union[Dict[str, Any], str, Path]] = None
    layout_config_path: Optional[str] = None

    # Output, Presentation & Format
    output_dir: str = "docs"
    output_format: str = "html"  # "markdown", "html", or "both"
    html_extension: str = "html"  # e.g. "html" or "aspx" for SharePoint compatibility
    html_theme: str = "auto"  # "auto", "light", "dark"
    html_title: Optional[str] = None
    sidebar_icon: Optional[str] = "default"  # "default" (pbip_doc_logo_large.svg), preset name, image file path, inline <svg>/<img> snippet, or Data-URI
    include_relationship_diagrams: bool = True
    max_global_diagram_tables: int = 40
    workspace_grouping: str = "folder"  # "folder" or "flat"
    workspace_folder_depth: int = 1
    project_name: Optional[str] = None

    # External Linking & Overrides
    base_doc_url: Optional[str] = None
    external_docs_base_url: Optional[str] = None
    external_doc_paths: Dict[str, str] = field(default_factory=dict)
    overrides: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @property
    def clean_tables_subdir(self) -> str:
        return CANONICAL_TABLES_SUBDIR

    @property
    def clean_measures_subdir(self) -> str:
        return CANONICAL_MEASURES_SUBDIR

    @property
    def clean_functions_subdir(self) -> str:
        return CANONICAL_FUNCTIONS_SUBDIR

    @property
    def clean_expressions_subdir(self) -> str:
        return CANONICAL_EXPRESSIONS_SUBDIR

    @property
    def clean_visuals_subdir(self) -> str:
        return CANONICAL_VISUALS_SUBDIR

    @property
    def clean_diagrams_subdir(self) -> str:
        return CANONICAL_DIAGRAMS_SUBDIR

    @property
    def clean_assets_subdir(self) -> str:
        return CANONICAL_ASSETS_SUBDIR

    @property
    def clean_html_extension(self) -> str:
        """Returns normalized, lowercase file extension without leading dot (e.g. 'aspx' or 'html')."""
        ext = (self.html_extension or "html").strip().lstrip(".").lower()
        return ext if ext else "html"

    @property
    def html_ext_suffix(self) -> str:
        """Returns normalized file extension with leading dot (e.g. '.aspx' or '.html')."""
        return f".{self.clean_html_extension}"

    def get_layout_config(self) -> Dict[str, Any]:
        """Loads and returns the effective layout configuration dictionary."""
        if isinstance(self.layout_config, dict):
            return self.layout_config

        path = self.layout_config_path or (str(self.layout_config) if isinstance(self.layout_config, (str, Path)) else None)
        if path:
            if not os.path.exists(path):
                print(
                    f"[WARNING] Layout configuration file '{path}' not found. Using default layout.",
                    file=sys.stderr,
                )
                return {}
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
                print(
                    f"[WARNING] Layout configuration in '{path}' must be a JSON object. Using default layout.",
                    file=sys.stderr,
                )
            except Exception as e:
                print(
                    f"[WARNING] Failed to load layout config from '{path}': {e}. Using default layout.",
                    file=sys.stderr,
                )
            return {}

        for cand in ("layout_config.json", "pbip_doc_layout.json", ".pbip_doc_layout.json"):
            if os.path.isfile(cand):
                try:
                    with open(cand, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        return data
                except Exception as e:
                    print(
                        f"[WARNING] Failed to load layout config from '{cand}': {e}. Ignoring.",
                        file=sys.stderr,
                    )

        return {}

    def get_scoped_config(self, artifact_identifier: Union[str, Path]) -> "DocGenConfig":
        """
        Returns a clone of this config with any matching path or name overrides applied.
        Matching is performed against:
        1. Exact string match (e.g. 'Sales.Report' or 'models/Sales')
        2. Glob pattern match (e.g. 'reports/executive/**' or '*.Report')
        3. Local config file (.pbip_doc.json or pbip_doc.config.json) if artifact_identifier is a directory.
        """
        import copy
        import fnmatch

        cfg = copy.deepcopy(self)
        target_str = str(artifact_identifier).replace("\\", "/")
        target_name = Path(artifact_identifier).name if isinstance(artifact_identifier, (str, Path)) else ""

        # 1. Apply matching overrides from self.overrides
        for pattern, override_dict in self.overrides.items():
            pattern_norm = pattern.replace("\\", "/")
            if (
                pattern_norm == target_str
                or pattern_norm == target_name
                or fnmatch.fnmatch(target_str, pattern_norm)
                or fnmatch.fnmatch(target_name, pattern_norm)
                or fnmatch.fnmatch(target_str, f"*/{pattern_norm}")
            ):
                if isinstance(override_dict, dict):
                    cfg.apply_overrides(override_dict, source=f"overrides[{pattern}]")

        # 2. Check local config file if directory
        if isinstance(artifact_identifier, (str, Path)):
            p = Path(artifact_identifier)
            if p.is_dir():
                for local_cfg_name in (".pbip_doc.json", "pbip_doc.config.json"):
                    local_cfg_file = p / local_cfg_name
                    if local_cfg_file.is_file():
                        try:
                            with open(local_cfg_file, "r", encoding="utf-8-sig") as f:
                                local_data = json.load(f)
                            if isinstance(local_data, dict):
                                cfg.apply_overrides(local_data, source=str(local_cfg_file))
                        except Exception:
                            pass

        return cfg

    def resolve_measure_url_from_visual(self, table: str, measure_name: str) -> str:
        """Computes relative or absolute URL to a measure doc from a page visual doc."""
        clean_tbl = sanitize_filename(table)
        clean_m = sanitize_filename(measure_name)
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, CANONICAL_MEASURES_SUBDIR, clean_tbl, f"{clean_m}.md")
        return f"../{CANONICAL_MEASURES_SUBDIR}/{clean_tbl}/{clean_m}.md"

    def resolve_table_url_from_visual(self, table: str) -> str:
        """Computes relative or absolute URL to a table doc from a page visual doc."""
        clean_tbl = sanitize_filename(table)
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, CANONICAL_TABLES_SUBDIR, f"{clean_tbl}.md")
        return f"../{CANONICAL_TABLES_SUBDIR}/{clean_tbl}.md"

    def resolve_visual_svg_url(self, page_name: str, visual_id: str, page_slug: Optional[str] = None) -> str:
        """Computes relative or absolute URL to a visual SVG map from a page visual doc."""
        clean_page = page_slug or sanitize_filename(page_name)
        clean_vid = sanitize_filename(visual_id)
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, CANONICAL_VISUALS_SUBDIR, CANONICAL_ASSETS_SUBDIR, clean_page, f"{clean_vid}.svg")
        return f"{CANONICAL_ASSETS_SUBDIR}/{clean_page}/{clean_vid}.svg"

    def resolve_model_diagram_svg_url(self) -> str:
        """Computes relative or absolute URL to model relationship diagram from model index."""
        filename = "model_relationships.svg"
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, CANONICAL_DIAGRAMS_SUBDIR, filename)
        return f"{CANONICAL_DIAGRAMS_SUBDIR}/{filename}"

    def resolve_table_diagram_svg_url(self, table_name: str, table_slug: Optional[str] = None) -> str:
        """Computes relative URL to 1-hop table relationship diagram from a table document."""
        clean_name = table_slug or sanitize_filename(table_name)
        filename = f"{clean_name}_relationships.svg"
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, CANONICAL_DIAGRAMS_SUBDIR, filename)
        return f"../{CANONICAL_DIAGRAMS_SUBDIR}/{filename}"

    def resolve_index_table_diagram_svg_url(self, table_name: str, table_slug: Optional[str] = None) -> str:
        """Computes relative or absolute URL to a table relationship diagram from the model index."""
        clean_name = table_slug or sanitize_filename(table_name)
        filename = f"{clean_name}_relationships.svg"
        if self.base_doc_url:
            return join_doc_path(self.base_doc_url, CANONICAL_DIAGRAMS_SUBDIR, filename)
        return f"{CANONICAL_DIAGRAMS_SUBDIR}/{filename}"

    def is_table_excluded(self, table_name: Optional[str]) -> bool:
        """
        Returns True if the given table name matches any explicit exclusion
        or auto-generated date pattern (e.g. LocalDateTable_*, DateTableTemplate_*).
        """
        if not table_name:
            return False
        
        name_clean = str(table_name).strip()

        # Check explicit table list
        if name_clean in self.excluded_tables:
            return True

        # Check regex patterns if auto table exclusion is active
        if self.exclude_auto_date_tables:
            for pattern in self.excluded_table_patterns:
                try:
                    if re.search(pattern, name_clean, re.IGNORECASE):
                        return True
                except re.error:
                    if pattern.lower() in name_clean.lower():
                        return True

        return False

    def is_table_published(self, table_data: Optional[Dict[str, Any]]) -> bool:
        """
        Returns True if a dedicated Markdown document should be published for this table.
        Inherited tables (partition = entity) are not published when include_inherited_entities is False.
        """
        if not table_data:
            return False
        if self.is_table_excluded(table_data.get("name")):
            return False
        if not self.include_inherited_entities and (table_data.get("is_inherited") or table_data.get("out_of_scope")):
            return False
        return True

    def is_measure_published(self, measure_data: Optional[Dict[str, Any]]) -> bool:
        """
        Returns True if a dedicated Markdown document should be published for this measure.
        External measures (EXTERNALMEASURE) are not published when include_inherited_entities is False.
        """
        if not measure_data:
            return False
        if self.is_table_excluded(measure_data.get("table")):
            return False
        if not self.include_inherited_entities and (
            measure_data.get("is_inherited")
            or measure_data.get("is_external_measure")
            or measure_data.get("out_of_scope")
        ):
            return False
        return True

    def resolve_external_base_url(self, ref_name: Optional[str]) -> Optional[str]:
        """
        Resolves the documentation base URL/path for a given external reference name.
        Checks explicit external_doc_paths first, then external_docs_base_url/<ref_name>.
        """
        if not ref_name:
            return None
        
        name_clean = str(ref_name).strip()
        if not name_clean:
            return None

        # 1. Exact or case-insensitive match in external_doc_paths
        if name_clean in self.external_doc_paths:
            return self.external_doc_paths[name_clean]
        
        for k, v in self.external_doc_paths.items():
            if k.lower() == name_clean.lower():
                return v

        # 2. Global external docs base URL (<external_docs_base_url>/<ref_name>)
        if self.external_docs_base_url:
            folder_name = sanitize_filename(name_clean)
            return join_doc_path(self.external_docs_base_url, folder_name)

        return None

    def resolve_external_table_url(
        self,
        table_data: Optional[Dict[str, Any]],
        ext: Optional[str] = None,
    ) -> Optional[str]:
        """
        Resolves the root documentation URL/path for an external/inherited table's upstream model.
        Per ARC-028, external models outside the workspace link directly to their configured root URL
        (never synthesizing fragile /tables/<Table>.<ext> subpaths).
        Returns None if the table is not external or no external URL is configured.
        """
        if not table_data:
            return None

        is_inherited = table_data.get("is_inherited") or table_data.get("source_type") == "InheritedEntity"
        if not is_inherited:
            return None

        src_expr = table_data.get("inherited_expression_source")
        ent_name = table_data.get("inherited_entity_name") or table_data.get("name")
        tbl_name = table_data.get("name")
        model_name = table_data.get("inherited_model_name") or extract_inherited_model_from_source(src_expr)

        base_url = None
        # 1. Check explicit mappings in external_doc_paths
        for candidate in [model_name, src_expr, ent_name, tbl_name]:
            if candidate:
                cand_clean = str(candidate).strip().strip("'\"")
                if cand_clean in self.external_doc_paths:
                    base_url = self.external_doc_paths[cand_clean]
                    break
                for k, v in self.external_doc_paths.items():
                    if k.strip().strip("'\"").lower() == cand_clean.lower():
                        base_url = v
                        break
                if base_url:
                    break

        # 2. Global external docs base URL (<external_docs_base_url>/<model_name>)
        if not base_url and self.external_docs_base_url:
            ref_folder = model_name or ent_name or tbl_name
            if ref_folder:
                folder_clean = str(ref_folder).strip().strip("'\"")
                folder_name = sanitize_filename(folder_clean)
                base_url = join_doc_path(self.external_docs_base_url, folder_name)

        return base_url or None

    def resolve_external_measure_url(
        self,
        measure_data: Optional[Dict[str, Any]],
        model_tables: Optional[List[Dict[str, Any]]] = None,
        ext: Optional[str] = None,
    ) -> Optional[str]:
        """
        Resolves the root documentation URL/path for an external measure's upstream model.
        Per ARC-028, external models outside the workspace link directly to their configured root URL
        (never synthesizing fragile /measures/<Table>/<Measure>.<ext> subpaths).
        Returns None if the measure is not external or no external URL is configured.
        """
        if not measure_data:
            return None

        is_ext = (
            measure_data.get("is_inherited")
            or measure_data.get("is_external_measure")
        )
        dax = measure_data.get("dax_expression") or ""
        pre_m_name = measure_data.get("inherited_measure_name")
        dax_m_name, dax_source = (None, None)
        if not is_ext or not pre_m_name or not measure_data.get("inherited_model_name"):
            dax_m_name, dax_source = extract_external_measure_metadata(dax, None)
        if not is_ext and not dax_m_name:
            return None

        remote_m_name = (
            pre_m_name.strip()
            if isinstance(pre_m_name, str) and pre_m_name.strip()
            else (dax_m_name or measure_data.get("name"))
        )

        tbl_name = measure_data.get("table")
        host_tbl = next((t for t in model_tables if t.get("name") == tbl_name), None) if model_tables else None

        remote_tbl_name = (host_tbl.get("inherited_entity_name") or tbl_name) if host_tbl else tbl_name
        tbl_source = host_tbl.get("inherited_expression_source") if host_tbl else None

        model_name = (
            measure_data.get("inherited_model_name")
            or (host_tbl.get("inherited_model_name") if host_tbl else None)
            or extract_inherited_model_from_source(dax_source)
            or extract_inherited_model_from_source(tbl_source)
        )

        base_url = None
        # 1. Check explicit mappings in external_doc_paths
        for candidate in [model_name, dax_source, tbl_source, remote_tbl_name, tbl_name, remote_m_name, measure_data.get("name")]:
            if candidate:
                cand_clean = str(candidate).strip().strip("'\"")
                if cand_clean in self.external_doc_paths:
                    base_url = self.external_doc_paths[cand_clean]
                    break
                for k, v in self.external_doc_paths.items():
                    if k.strip().strip("'\"").lower() == cand_clean.lower():
                        base_url = v
                        break
                if base_url:
                    break

        # 2. Global external docs base URL (<external_docs_base_url>/<model_name>)
        if not base_url and self.external_docs_base_url:
            ref_folder = model_name or remote_tbl_name or tbl_name
            if ref_folder:
                folder_clean = str(ref_folder).strip().strip("'\"")
                folder_name = sanitize_filename(folder_clean)
                base_url = join_doc_path(self.external_docs_base_url, folder_name)

        return base_url or None

    def resolve_external_table_url_by_name(
        self,
        table_name: str,
        target_model_name: Optional[str] = None,
        ext: Optional[str] = None,
    ) -> Optional[str]:
        """
        Resolves the root documentation URL/path for an external table given its name
        and an optional target model / dataset name (ARC-028: root URL only, no synthetic subpaths).
        """
        if not table_name:
            return None
        tbl_clean = table_name.strip()
        base_url = None

        # 1. Direct match of table_name in external_doc_paths
        if tbl_clean in self.external_doc_paths:
            base_url = self.external_doc_paths[tbl_clean]
        else:
            for k, v in self.external_doc_paths.items():
                if k.strip().lower() == tbl_clean.lower():
                    base_url = v
                    break

        # 2. Match target_model_name in external_doc_paths
        effective_model = target_model_name
        if not base_url and effective_model:
            mod_clean = effective_model.strip()
            if mod_clean in self.external_doc_paths:
                base_url = self.external_doc_paths[mod_clean]
            else:
                for k, v in self.external_doc_paths.items():
                    if k.strip().lower() == mod_clean.lower():
                        base_url = v
                        break

        # 3. Global external_docs_base_url (<external_docs_base_url>/<effective_model>)
        if not base_url and self.external_docs_base_url:
            ref_folder = effective_model or tbl_clean
            folder_clean = str(ref_folder).strip().strip("'\"")
            folder_name = sanitize_filename(folder_clean)
            base_url = join_doc_path(self.external_docs_base_url, folder_name)

        return base_url or None

    def resolve_external_measure_url_by_name(
        self,
        measure_name: str,
        table_name: Optional[str] = None,
        target_model_name: Optional[str] = None,
        ext: Optional[str] = None,
    ) -> Optional[str]:
        """
        Resolves the root documentation URL/path for an external measure given its name,
        host table name, and optional target model / dataset name (ARC-028: root URL only, no synthetic subpaths).
        """
        if not measure_name:
            return None
        m_clean = measure_name.strip()
        tbl_clean = (table_name or "Model").strip()
        base_url = None

        # 1. Direct match of measure_name in external_doc_paths
        if m_clean in self.external_doc_paths:
            base_url = self.external_doc_paths[m_clean]
        else:
            for k, v in self.external_doc_paths.items():
                if k.strip().lower() == m_clean.lower():
                    base_url = v
                    break

        # 2. Match target_model_name in external_doc_paths
        effective_model = target_model_name
        if not base_url and effective_model:
            mod_clean = effective_model.strip()
            if mod_clean in self.external_doc_paths:
                base_url = self.external_doc_paths[mod_clean]
            else:
                for k, v in self.external_doc_paths.items():
                    if k.strip().lower() == mod_clean.lower():
                        base_url = v
                        break

        # 3. Match table_name in external_doc_paths
        if not base_url and tbl_clean in self.external_doc_paths:
            base_url = self.external_doc_paths[tbl_clean]

        # 4. Global external_docs_base_url (<external_docs_base_url>/<effective_model>)
        if not base_url and self.external_docs_base_url:
            ref_folder = effective_model or tbl_clean
            folder_clean = str(ref_folder).strip().strip("'\"")
            folder_name = sanitize_filename(folder_clean)
            base_url = join_doc_path(self.external_docs_base_url, folder_name)

        return base_url or None

    _CONFIG_META_KEYS = {"$schema", "title", "description", "_comment", "//"}
    _KNOWN_CONFIG_SUGGESTIONS = {
        "theme": "html_theme",
        "format": "output_format",
        "output": "output_dir",
        "extension": "html_extension",
        "diagrams": "include_relationship_diagrams",
        "no_diagrams": "include_relationship_diagrams",
        "max_diagram_tables": "max_global_diagram_tables",
        "global_diagram_threshold": "max_global_diagram_tables",
        "base_doc_path": "base_doc_url",
        "doc_base_url": "base_doc_url",
        "external_docs_base_path": "external_docs_base_url",
        "external_model_doc_paths": "external_doc_paths",
        "external_model_urls": "external_doc_paths",
        "external_paths": "external_doc_paths",
    }

    _OVERRIDE_ALIAS_MAP = {
        "base_doc_path": "base_doc_url",
        "doc_base_url": "base_doc_url",
        "external_docs_base_path": "external_docs_base_url",
        "external_model_doc_paths": "external_doc_paths",
        "external_model_urls": "external_doc_paths",
        "external_paths": "external_doc_paths",
    }

    @classmethod
    def _format_unknown_keys(
        cls,
        unknown_keys: Iterable[Any],
        valid_keys: Set[str],
    ) -> List[str]:
        """Formats unknown configuration keys with known alias and difflib suggestions."""
        sorted_valid = sorted(valid_keys)
        formatted_unknowns = []
        for k in unknown_keys:
            suggestion = cls._KNOWN_CONFIG_SUGGESTIONS.get(k)
            if not suggestion:
                close = difflib.get_close_matches(str(k), sorted_valid, n=1, cutoff=0.6)
                if close:
                    suggestion = close[0]
            if suggestion:
                formatted_unknowns.append(f"'{k}' (did you mean '{suggestion}'?)")
            else:
                formatted_unknowns.append(f"'{k}'")
        return formatted_unknowns

    @classmethod
    def _warn_unknown_keys(
        cls,
        keys: Iterable[Any],
        valid_keys: Optional[Set[str]] = None,
        source: Optional[str] = None,
    ) -> None:
        """Validates configuration keys against DocGenConfig fields and warns on stderr with suggestions."""
        if valid_keys is None:
            valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        unknown_keys = [
            k for k in keys
            if k not in valid_keys
            and k not in cls._CONFIG_META_KEYS
            and not str(k).startswith("//")
            and not str(k).startswith("_comment")
        ]
        if not unknown_keys:
            return
        formatted_unknowns = cls._format_unknown_keys(unknown_keys, valid_keys)
        src_info = f" in '{source}'" if source else ""
        print(
            f"[WARNING] Unknown configuration key(s){src_info}: {', '.join(formatted_unknowns)}. "
            "These keys will be ignored.",
            file=sys.stderr,
        )

    @classmethod
    def from_dict(cls, data: Dict[str, Any], source: Optional[str] = None) -> "DocGenConfig":
        """Creates DocGenConfig from a dictionary, warning on unknown keys."""
        if not isinstance(data, dict):
            raise ValueError(f"Configuration payload must be a JSON object, got {type(data).__name__}")

        normalized_data: Dict[str, Any] = dict(data)
        if "external_model_urls" in normalized_data:
            alias_urls = normalized_data.pop("external_model_urls")
            if isinstance(alias_urls, dict):
                existing = normalized_data.get("external_doc_paths")
                if isinstance(existing, dict):
                    merged = dict(alias_urls)
                    merged.update(existing)
                    normalized_data["external_doc_paths"] = merged
                else:
                    normalized_data["external_doc_paths"] = dict(alias_urls)

        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        cls._warn_unknown_keys(normalized_data.keys(), valid_keys=valid_keys, source=source)

        filtered = {k: v for k, v in normalized_data.items() if k in valid_keys}
        return cls(**filtered)

    @classmethod
    def from_file(cls, filepath: str) -> "DocGenConfig":
        """Loads configuration from a JSON file, warning on unknown keys and falling back to defaults on error."""
        if not os.path.exists(filepath):
            print(f"[WARNING] Configuration file '{filepath}' not found. Using defaults.", file=sys.stderr)
            return cls()
        try:
            with open(filepath, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            return cls.from_dict(data, source=filepath)
        except Exception as e:
            print(f"[WARNING] Failed to load config from '{filepath}': {e}. Using defaults.", file=sys.stderr)
            return cls()

    @classmethod
    def load_from_file(cls, filepath: str) -> "DocGenConfig":
        """Backward-compatible alias for from_file()."""
        return cls.from_file(filepath)

    @classmethod
    def find_and_load_default(cls, base_dir: Optional[str] = None) -> "DocGenConfig":
        """Searches for pbip_doc.config.json in current directory or target path."""
        candidates = ["pbip_doc.config.json", "pbip_doc_config.json", ".pbip_doc.json"]
        if base_dir:
            candidates.insert(0, os.path.join(base_dir, "pbip_doc.config.json"))
        
        for cand in candidates:
            if os.path.isfile(cand):
                return cls.load_from_file(cand)
        return cls()

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        """Serializes current configuration to formatted JSON string."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def apply_overrides(
        self,
        overrides: Dict[str, Any],
        source: Optional[str] = None,
        strict: bool = False,
    ) -> None:
        """
        Applies a dictionary of configuration overrides with automatic type coercion.
        When strict=True (e.g. CLI --set), raises ValueError on unknown keys for fail-fast behavior.
        Otherwise, warns on stderr and ignores keys that do not correspond to valid DocGenConfig fields.
        """
        if not isinstance(overrides, dict):
            return
        valid_fields = self.__dataclass_fields__
        unknown_keys = []
        pending_updates: List[Tuple[str, Any]] = []
        for raw_key, val in overrides.items():
            key = self._OVERRIDE_ALIAS_MAP.get(raw_key, raw_key)
            if key in valid_fields:
                current_val = getattr(self, key)
                coerced = self._coerce_value(current_val, val)
                pending_updates.append((key, coerced))
            else:
                unknown_keys.append(raw_key)
        if unknown_keys and strict:
            formatted = self._format_unknown_keys(unknown_keys, set(valid_fields.keys()))
            raise ValueError(f"Unknown configuration key(s): {', '.join(formatted)}.")
        for key, coerced in pending_updates:
            setattr(self, key, coerced)
        if unknown_keys:
            self._warn_unknown_keys(unknown_keys, valid_keys=set(valid_fields.keys()), source=source)

    @classmethod
    def _coerce_value(cls, current_val: Any, new_val: Any) -> Any:
        if current_val is None:
            if isinstance(new_val, str) and not new_val.strip():
                return None
            return str(new_val) if new_val is not None else None
        elif isinstance(current_val, bool):
            if isinstance(new_val, bool):
                return new_val
            if isinstance(new_val, str):
                lower = new_val.strip().lower()
                if lower in ("true", "1", "yes", "on", "t"):
                    return True
                if lower in ("false", "0", "no", "off", "f"):
                    return False
            return bool(new_val)
        elif isinstance(current_val, int) and not isinstance(current_val, bool):
            try:
                return int(new_val)
            except (ValueError, TypeError):
                return current_val
        elif isinstance(current_val, list):
            if isinstance(new_val, list):
                return new_val
            if isinstance(new_val, str):
                clean = new_val.strip()
                if clean.startswith("[") and clean.endswith("]"):
                    try:
                        parsed = json.loads(clean)
                        if isinstance(parsed, list):
                            return parsed
                    except Exception:
                        pass
                return [item.strip() for item in clean.split(",") if item.strip()]
            return [new_val]
        elif isinstance(current_val, dict):
            if isinstance(new_val, dict):
                return new_val
            if isinstance(new_val, str):
                clean = new_val.strip()
                if clean.startswith("{") and clean.endswith("}"):
                    try:
                        parsed = json.loads(clean)
                        if isinstance(parsed, dict):
                            return parsed
                    except Exception:
                        pass
                pairs = {}
                for part in clean.split(","):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        pairs[k.strip()] = v.strip()
                if pairs:
                    return pairs
            return current_val
        elif isinstance(current_val, str):
            return str(new_val)
        return new_val

    @classmethod
    def parse_set_arg(cls, set_expr: str) -> Tuple[str, str]:
        """Parses a 'key=value' CLI argument into a (key, raw_value) tuple."""
        if "=" not in set_expr:
            raise ValueError(f"Invalid --set expression '{set_expr}'. Expected format: key=value")
        key, val = set_expr.split("=", 1)
        return key.strip(), val.strip()

    @classmethod
    def get_template_dict(cls) -> Dict[str, Any]:
        """Returns a comprehensive dictionary with all available configuration keys, defaults, and descriptions."""
        instance = cls()
        data = asdict(instance)
        template: Dict[str, Any] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": "pbip-doc-gen Configuration",
            "description": "Configuration settings for PBIP model parsing and documentation generation.",
        }
        template.update(data)
        return template

    @classmethod
    def get_descriptions(cls) -> Dict[str, str]:
        """Returns human-readable descriptions for all configuration parameters."""
        return {
            "read_models": "Scan and ingest semantic models into knowledge graph.",
            "read_reports": "Scan and ingest reports into knowledge graph.",
            "include_models": "Publish semantic model documentation (model overview, tables, measures, UDF functions).",
            "include_reports": "Publish report presentation documentation (report overview, visual canvas pages, filters).",
            "include_etl": "Publish Power Query ETL documentation (shared queries, expressions, ETL overview).",
            "exclude_auto_date_tables": "Exclude Power BI auto-generated date tables (LocalDateTable_*, DateTableTemplate_*).",
            "excluded_tables": "List of explicit table names to exclude.",
            "excluded_table_patterns": "List of regex patterns for table names to exclude from documentation.",
            "include_inherited_entities": "Whether to publish documentation for inherited entities (partition = entity) and external measures.",
            "include_yaml_frontmatter": "Include structured YAML frontmatter at top of generated Markdown documents.",
            "layout_config": "Inline 3-level Layout-as-Code configuration dictionary or file path (Document -> Tab -> Block -> Functions).",
            "layout_config_path": "Optional path to external layout configuration JSON file.",
            "output_dir": "Target directory where documentation files are written.",
            "output_format": "Documentation format to emit ('markdown', 'html', or 'both', default: html).",
            "html_extension": "File extension for HTML documentation pages (e.g. 'html' or 'aspx' for SharePoint browsing compatibility, default: html).",
            "html_theme": "Default theme for HTML documentation portal ('auto', 'light', or 'dark').",
            "html_title": "Optional custom header title for HTML documentation portal.",
            "sidebar_icon": "Custom icon for HTML sidebar header: 'default' (pbip_doc_logo_large.svg), preset name ('pbip_doc_logo', 'cube', 'database', 'barchart', 'fabric', 'catalog'), path to .svg/.png/.jpg/.webp/.gif file, inline <svg>/<img> snippet, or Data-URI.",
            "include_relationship_diagrams": "Generate responsive SVG relationship diagrams in HTML documentation portal (Star Schema overview and 1-hop focal views).",
            "max_global_diagram_tables": "Maximum number of tables in the global Star Schema SVG diagram before omitting it in favor of focused Star Cluster views only (default: 40; 0 always omits global diagram; < 0 disables limit).",
            "workspace_grouping": "Grouping strategy for Workspace Catalog and Sidebar: 'folder' (organizes artifacts by repository directory) or 'flat' (division by Semantic Models / Reports).",
            "workspace_folder_depth": "Depth level for directory grouping when workspace_grouping is 'folder' (default: 1 for top-level domain folder, e.g. 'finance', 'sales').",
            "project_name": "Explicit PBIP project name override for frontmatter indexing and portal titling.",
            "base_doc_url": "Base URL or absolute path for the documentation currently being generated (e.g. web portal, intranet wiki, or documentation server root).",
            "external_docs_base_url": "Base URL containing root documentation entry points for external models outside the workspace (resolved as <external_docs_base_url>/<model_name>).",
            "external_doc_paths": "Dictionary mapping external model names (outside the workspace) to their root documentation URL (e.g. Confluence, SharePoint, or external portal URL). Alias: external_model_urls.",
            "overrides": "Scoped configuration overrides keyed by relative artifact path, glob pattern, or artifact name.",
        }

