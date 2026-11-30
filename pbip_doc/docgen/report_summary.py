"""
Format-Agnostic Workspace & Report Summary Helpers.

Owns: get_published_workspace_summary, resolve_report_models_and_pages.
Inputs: WorkspaceScanResult, DiscoveredReport, optional DiscoveredModel, DocGenConfig, RouteManifest, PublicationScope.
Outputs: Shared format-agnostic workspace summary dicts and per-report/per-page model binding metadata.
Depends on: docgen.config, docgen.link_resolver, docgen.route_manifest, docgen.utils, codebase_scanner.
"""

from typing import Any, Dict, List, Optional, Tuple

from .config import DocGenConfig
from .link_resolver import PublicationScope
from .route_manifest import RouteManifest
from .utils import sanitize_filename
from ..codebase_scanner import WorkspaceScanResult, DiscoveredModel, DiscoveredReport


def get_published_workspace_summary(
    scan_result: WorkspaceScanResult,
    config: Optional[DocGenConfig] = None,
    scope: Optional[PublicationScope] = None,
    route_manifest: Optional[RouteManifest] = None,
) -> Dict[str, Any]:
    """Computes workspace KPIs and inventories strictly filtered by local published routes in RouteManifest."""
    cfg = config or DocGenConfig()
    pub_scope = scope or PublicationScope.from_config(cfg)
    manifest = route_manifest or RouteManifest.build(
        scan_result=scan_result,
        scope=pub_scope,
        config=cfg,
        is_workspace=True,
    )

    def _is_local_model_published(model_name: str) -> bool:
        m_target = manifest.resolve_model(model_name)
        return (m_target is not None and not m_target.is_external) or manifest.is_model_published(model_name)

    def _is_local_report_published(report_name: str) -> bool:
        r_target = manifest.resolve_report(report_name)
        return r_target is not None and not r_target.is_external

    folder_depth = getattr(cfg, "workspace_folder_depth", 1) or 1
    raw_folders = scan_result.get_artifacts_by_folder(folder_depth=folder_depth)
    folders: Dict[str, Dict[str, Any]] = {}
    for f_key, f_data in raw_folders.items():
        has_visible_model = any(
            _is_local_model_published(m.name) or manifest.resolve_etl_index(m.name) is not None
            for m in f_data["models"]
        )
        has_visible_report = any(
            _is_local_report_published(r.name)
            for r in f_data["reports"]
        )
        if has_visible_model or has_visible_report:
            folders[f_key] = f_data

    pub_model_items = [
        (m_id, m) for m_id, m in sorted(scan_result.models.items(), key=lambda x: x[1].name)
        if _is_local_model_published(m.name)
    ]
    pub_report_items = [
        (r_id, r) for r_id, r in sorted(scan_result.reports.items(), key=lambda x: x[1].name)
        if _is_local_report_published(r.name)
    ]
    total_tables = sum(
        len(m.get_published_tables(cfg.get_scoped_config(m.artifact_id)))
        for _, m in pub_model_items
    )
    total_measures = sum(
        len(m.get_published_measures(cfg.get_scoped_config(m.artifact_id)))
        for _, m in pub_model_items
    )
    total_pages = sum(len(r.page_names) for _, r in pub_report_items)
    return {
        "manifest": manifest,
        "folders": folders,
        "pub_model_items": pub_model_items,
        "pub_report_items": pub_report_items,
        "total_tables": total_tables,
        "total_measures": total_measures,
        "total_pages": total_pages,
    }


def resolve_report_models_and_pages(
    report: DiscoveredReport,
    scan_result: WorkspaceScanResult,
    bound_model: Optional[DiscoveredModel],
    manifest: RouteManifest,
    config: Optional[DocGenConfig] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]], Dict[str, int], Dict[str, bool]]:
    """
    Resolves per-page referenced semantic models and the aggregate Models List for a report.
    Supports composite models where individual visuals/pages reference entities across multiple models.
    """
    cfg = config or DocGenConfig()
    r_prefix = manifest.get_report_base_prefix(report.name) or f"reports/{sanitize_filename(report.name)}"
    from_rep_md = f"{r_prefix}/README.md"
    from_rep_html = f"{r_prefix}/index{cfg.html_ext_suffix}"

    def _model_to_info(m: DiscoveredModel, is_primary: bool = False) -> Dict[str, Any]:
        scoped_m_cfg = cfg.get_scoped_config(m.artifact_id)
        t_cnt = len(m.get_published_tables(scoped_m_cfg))
        m_cnt = len(m.get_published_measures(scoped_m_cfg))
        m_target = manifest.resolve_model(m.name)
        if m_target and m_target.is_external:
            m_target = None
        return {
            "key": m.artifact_id,
            "name": m.name,
            "format": m.model_format,
            "scope": "Primary Bound Model (Local Workspace)" if is_primary else "Composite Model Reference (Local Workspace)",
            "is_local": True,
            "is_primary": is_primary,
            "tables_count": t_cnt,
            "measures_count": m_cnt,
            "md_url": m_target.get_url(from_rep_md, is_html=False) if m_target else None,
            "html_url": m_target.get_url(from_rep_html, is_html=True, html_extension=cfg.html_ext_suffix) if m_target else None,
        }

    primary_info: Optional[Dict[str, Any]] = None
    if bound_model:
        primary_info = _model_to_info(bound_model, is_primary=True)
    elif report.bound_model_name:
        primary_info = {
            "key": f"remote:{report.bound_model_name}",
            "name": report.bound_model_name,
            "format": "Remote",
            "scope": "Remote Fabric / PBI Service",
            "is_local": False,
            "is_primary": True,
            "tables_count": "—",
            "measures_count": "—",
            "md_url": None,
            "html_url": None,
        }

    all_models_by_key: Dict[str, Dict[str, Any]] = {}
    if primary_info:
        all_models_by_key[primary_info["key"]] = primary_info

    page_models_map: Dict[str, List[Dict[str, Any]]] = {}
    page_visual_counts: Dict[str, int] = {}
    page_visibility_map: Dict[str, bool] = {}
    preferred_name = bound_model.name if bound_model else None

    pages_by_name = {}
    if report.report_obj and report.report_obj.pages:
        for p_obj in report.report_obj.pages:
            pages_by_name[p_obj.display_name] = p_obj

    for p_name in report.page_names:
        p_obj = pages_by_name.get(p_name)
        page_visibility_map[p_name] = p_obj.is_hidden if p_obj else False
        p_models: Dict[str, Dict[str, Any]] = {}
        if p_obj:
            dyn_vis = [v for v in p_obj.visuals if v.is_dynamic]
            page_visual_counts[p_name] = len(dyn_vis)
            for v in p_obj.visuals:
                cc = v.calculation_context
                for m in cc.evaluated_metrics:
                    if bound_model and (m.field in bound_model.measures or m.table in bound_model.tables):
                        info = _model_to_info(bound_model, is_primary=True)
                        p_models[info["key"]] = info
                        all_models_by_key[info["key"]] = info
                    else:
                        m_matches = scan_result.find_measure(m.field, preferred_model=preferred_name)
                        if m_matches:
                            dm = m_matches[0][0]
                            info = _model_to_info(dm, is_primary=(bound_model is not None and dm.artifact_id == bound_model.artifact_id))
                            p_models[info["key"]] = info
                            all_models_by_key[info["key"]] = info
                        elif m.table:
                            t_matches = scan_result.find_table(m.table, preferred_model=preferred_name)
                            if t_matches:
                                dm = t_matches[0]
                                info = _model_to_info(dm, is_primary=(bound_model is not None and dm.artifact_id == bound_model.artifact_id))
                                p_models[info["key"]] = info
                                all_models_by_key[info["key"]] = info

                table_refs = (
                    [s.table for s in cc.slicing_coordinates]
                    + [vf.table for vf in cc.visual_active_filters]
                    + [pf.table for pf in (cc.page_filters or (cc.locked_active_filters + cc.unlocked_available_filters))]
                    + [af.table for af in cc.all_pages_filters]
                    + [sl.table for sl in cc.page_slicers]
                )
                for t_ref in table_refs:
                    if not t_ref or t_ref == "Unknown":
                        continue
                    if bound_model and t_ref in bound_model.tables:
                        info = _model_to_info(bound_model, is_primary=True)
                        p_models[info["key"]] = info
                        all_models_by_key[info["key"]] = info
                    else:
                        t_matches = scan_result.find_table(t_ref, preferred_model=preferred_name)
                        if t_matches:
                            dm = t_matches[0]
                            info = _model_to_info(dm, is_primary=(bound_model is not None and dm.artifact_id == bound_model.artifact_id))
                            p_models[info["key"]] = info
                            all_models_by_key[info["key"]] = info
        else:
            page_visual_counts[p_name] = 0

        if not p_models and primary_info:
            p_models[primary_info["key"]] = primary_info

        page_models_map[p_name] = list(p_models.values())

    return page_models_map, list(all_models_by_key.values()), page_visual_counts, page_visibility_map
