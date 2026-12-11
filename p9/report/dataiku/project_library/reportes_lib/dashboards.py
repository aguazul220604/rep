# -*- coding: utf-8 -*-
"""Dashboards por reporte: seed, validacion y persistencia."""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from . import charts, config, panel, storage

WIDGET_TYPES = {"chart", "kpi", "table", "text"}
MAX_WIDGET_HEIGHT = 40


class DashboardValidationError(ValueError):
    """El layout o los widgets del dashboard no son validos."""


def dashboard_path(rid: str) -> str:
    return "{}/dashboard.json".format(storage.section_paths(rid)["dashboards"])


def _profile_for(rid: str, folder=None) -> Dict[str, Any]:
    try:
        section = config.get_report(rid)
    except KeyError:
        section = panel.get_section(rid, folder=folder)
    name = section.get("perfil") or "passthrough"
    return config.get_profile(name)


def default_dashboard(rid: str, folder=None) -> Dict[str, Any]:
    profile = _profile_for(rid, folder=folder)
    widgets = copy.deepcopy(profile.get("default_widgets") or [])
    filters = copy.deepcopy(profile.get("global_filters") or [])
    return {
        "reporte_id": rid,
        "version": 0,
        "updated_by": None,
        "updated_at": None,
        "global_filters": filters,
        "pages": [
            {
                "id": "p1",
                "titulo": "Resumen",
                "widgets": widgets,
            }
        ],
    }


def _grid(value: Any, widget_id: str) -> Dict[str, int]:
    if not isinstance(value, dict):
        raise DashboardValidationError(
            "El widget {} no tiene grid.".format(widget_id)
        )
    result = {}
    for key in ("x", "y", "w", "h"):
        raw = value.get(key)
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise DashboardValidationError(
                "El grid del widget {} tiene '{}' invalido.".format(
                    widget_id, key
                )
            )
        result[key] = raw
    if result["x"] < 0 or result["y"] < 0:
        raise DashboardValidationError(
            "El grid del widget {} tiene posiciones negativas.".format(widget_id)
        )
    if result["w"] < 1 or result["h"] < 1:
        raise DashboardValidationError(
            "El grid del widget {} tiene tamano invalido.".format(widget_id)
        )
    if result["x"] + result["w"] > config.GRID_COLUMNS:
        raise DashboardValidationError(
            "El widget {} excede las {} columnas.".format(
                widget_id, config.GRID_COLUMNS
            )
        )
    if result["h"] > MAX_WIDGET_HEIGHT:
        raise DashboardValidationError(
            "El widget {} excede la altura maxima.".format(widget_id)
        )
    return result


def _validate_widget(
    widget: Any, index: int, seen: set, columns: Optional[List[str]] = None
) -> Dict[str, Any]:
    if not isinstance(widget, dict):
        raise DashboardValidationError(
            "El widget {} no es un objeto.".format(index)
        )
    widget_id = str(widget.get("id") or "").strip()
    if not widget_id:
        raise DashboardValidationError(
            "El widget {} no tiene id.".format(index)
        )
    if widget_id in seen:
        raise DashboardValidationError(
            "El id de widget {} esta duplicado.".format(widget_id)
        )
    seen.add(widget_id)

    tipo = str(widget.get("tipo") or "chart").strip().lower()
    if tipo not in WIDGET_TYPES:
        raise DashboardValidationError(
            "El widget {} tiene tipo invalido: {}".format(widget_id, tipo)
        )

    normalized: Dict[str, Any] = {
        "id": widget_id,
        "tipo": tipo,
        "grid": _grid(widget.get("grid"), widget_id),
    }

    if tipo in ("chart", "kpi", "table"):
        spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
        spec = dict(spec)
        if tipo in ("kpi", "table"):
            spec.setdefault("tipo", tipo)
        try:
            charts.validate_spec(spec, columns)
        except ValueError as exc:
            raise DashboardValidationError(
                "El widget {} tiene un spec invalido: {}".format(widget_id, exc)
            ) from exc
        normalized["spec"] = copy.deepcopy(spec)
    elif tipo == "text":
        normalized["texto"] = str(widget.get("texto") or "")
    return normalized


def validate_dashboard(
    payload: Any, columns: Optional[List[str]] = None
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise DashboardValidationError(
            "El dashboard debe ser un objeto JSON."
        )
    pages = payload.get("pages")
    if not isinstance(pages, list) or not pages:
        raise DashboardValidationError(
            "El dashboard requiere al menos una pagina."
        )

    seen_pages: set = set()
    seen_widgets: set = set()
    normalized_pages: List[Dict[str, Any]] = []
    for index, page in enumerate(pages):
        if not isinstance(page, dict):
            raise DashboardValidationError(
                "La pagina {} no es un objeto.".format(index)
            )
        page_id = str(page.get("id") or "p{}".format(index + 1)).strip()
        if page_id in seen_pages:
            raise DashboardValidationError(
                "El id de pagina {} esta duplicado.".format(page_id)
            )
        seen_pages.add(page_id)
        widgets = page.get("widgets")
        if widgets is None:
            widgets = []
        if not isinstance(widgets, list):
            raise DashboardValidationError(
                "Los widgets de {} deben ser una lista.".format(page_id)
            )
        normalized_widgets = [
            _validate_widget(widget, position, seen_widgets, columns)
            for position, widget in enumerate(widgets)
        ]
        normalized_pages.append(
            {
                "id": page_id,
                "titulo": str(page.get("titulo") or "Resumen"),
                "widgets": normalized_widgets,
            }
        )

    filters = payload.get("global_filters")
    if filters is None:
        filters = []
    if not isinstance(filters, list):
        raise DashboardValidationError(
            "'global_filters' debe ser una lista."
        )
    normalized_filters: List[Dict[str, Any]] = []
    for index, item in enumerate(filters):
        if not isinstance(item, dict) or not item.get("field"):
            raise DashboardValidationError(
                "El filtro {} no tiene 'field'.".format(index)
            )
        normalized_filters.append(
            {
                "field": str(item.get("field")),
                "tipo": str(item.get("tipo") or "multi"),
            }
        )

    result = copy.deepcopy(payload)
    result["pages"] = normalized_pages
    result["global_filters"] = normalized_filters
    result.pop("persisted", None)
    return result


def load_dashboard(rid: str, folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, dashboard_path(rid))
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        data["persisted"] = True
        return data
    seed = default_dashboard(rid, folder=folder)
    seed["persisted"] = False
    return seed


def save_dashboard(
    rid: str,
    payload: Any,
    user: Optional[str] = None,
    folder=None,
) -> Dict[str, Any]:
    panel.get_section(rid, folder=folder)
    normalized = validate_dashboard(payload)
    folder_obj = storage.get_folder(folder=folder)
    previous = storage.read_json(folder_obj, dashboard_path(rid)) or {}
    try:
        version = int(previous.get("version") or 0) + 1
    except (TypeError, ValueError):
        version = 1
    normalized.update(
        {
            "reporte_id": rid,
            "version": version,
            "updated_by": user,
            "updated_at": storage.now(),
        }
    )
    storage.write_json(folder_obj, dashboard_path(rid), normalized)
    storage.append_audit(
        folder_obj,
        storage.section_paths(rid)["audit"],
        "dashboard",
        rid=rid,
        user=user,
        detail="version={}".format(version),
    )
    normalized["persisted"] = True
    return normalized


def next_grid_position(
    widgets: List[Dict[str, Any]], width: int, height: int
) -> Dict[str, int]:
    width = max(1, min(int(width), config.GRID_COLUMNS))
    height = max(1, int(height))
    occupied = [
        widget.get("grid")
        for widget in widgets
        if isinstance(widget.get("grid"), dict)
    ]

    def _overlaps(x: int, y: int) -> bool:
        for grid in occupied:
            gx = int(grid.get("x") or 0)
            gy = int(grid.get("y") or 0)
            gw = int(grid.get("w") or 1)
            gh = int(grid.get("h") or 1)
            if x < gx + gw and gx < x + width and y < gy + gh and gy < y + height:
                return True
        return False

    y = 0
    while y < MAX_WIDGET_HEIGHT:
        for x in range(0, config.GRID_COLUMNS - width + 1):
            if not _overlaps(x, y):
                return {"x": x, "y": y, "w": width, "h": height}
        y += 1
    return {"x": 0, "y": 0, "w": width, "h": height}
