# -*- coding: utf-8 -*-
"""Dashboards por reporte: seed, validacion y persistencia."""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from . import charts, config, panel, storage

WIDGET_TYPES = set(config.DASHBOARD_WIDGET_TYPES)
STATIC_WIDGET_TYPES = set(config.DASHBOARD_STATIC_WIDGET_TYPES)
DATA_WIDGET_TYPES = {"chart", "kpi", "table"}
MAX_WIDGET_HEIGHT = 40
MAX_TEXT_LENGTH = 4000
ALIGNMENTS = {"left", "center", "right", "justify"}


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
    return {
        "reporte_id": rid,
        "version": 0,
        "updated_by": None,
        "updated_at": None,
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


def _as_int(
    value: Any, field: str, minimum: int, maximum: int, default: int = 0
) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise DashboardValidationError(
            "El campo {} debe ser un entero.".format(field)
        )
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise DashboardValidationError(
            "El campo {} debe ser un entero.".format(field)
        ) from exc
    if isinstance(value, float) and not value.is_integer():
        raise DashboardValidationError(
            "El campo {} debe ser un entero.".format(field)
        )
    return max(minimum, min(maximum, number))


def _text(value: Any, field: str, max_length: int = MAX_TEXT_LENGTH) -> str:
    if value is None:
        return ""
    text = str(value)
    if len(text) > max_length:
        text = text[:max_length]
    return text


def _align(value: Any, field: str) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return "left"
    if text not in ALIGNMENTS:
        raise DashboardValidationError(
            "La alineacion de {} no es valida: {}".format(field, text)
        )
    return text


def _color(value: Any, field: str) -> Optional[str]:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if text.lower() == "transparent":
        return "transparent"
    if (
        len(text) != 7
        or not text.startswith("#")
        or any(char not in "0123456789abcdefABCDEF" for char in text[1:])
    ):
        raise DashboardValidationError(
            "El color de {} debe tener formato #RRGGBB o 'transparent'.".format(
                field
            )
        )
    return text.upper()


def _validate_style(style: Any, widget_id: str) -> Dict[str, Any]:
    if style in (None, ""):
        return {}
    if not isinstance(style, dict):
        raise DashboardValidationError(
            "El estilo del widget {} debe ser un objeto.".format(widget_id)
        )
    result: Dict[str, Any] = {}
    if "background" in style:
        background = _color(style.get("background"), "background")
        if background:
            result["background"] = background
    if "align" in style:
        result["align"] = _align(style.get("align"), "align")
    if "padding" in style:
        result["padding"] = _as_int(
            style.get("padding"), "padding", 0, 64, 12
        )
    border = style.get("border")
    if isinstance(border, dict):
        result["border"] = {
            "color": _color(border.get("color"), "border.color"),
            "width": _as_int(border.get("width"), "border.width", 0, 12, 0),
            "radius": _as_int(
                border.get("radius"), "border.radius", 0, 48, 0
            ),
        }
    for key, default_size, default_weight in (
        ("titulo", 14, 600),
        ("subtitulo", 11, 400),
    ):
        block = style.get(key)
        if not isinstance(block, dict):
            continue
        result[key] = {
            "texto": _text(block.get("texto"), key, 240),
            "align": _align(block.get("align"), key),
            "size": _as_int(
                block.get("size"), key + ".size", 8, 72, default_size
            ),
            "color": _color(block.get("color"), key + ".color"),
            "weight": _as_int(
                block.get("weight"), key + ".weight", 100, 900, default_weight
            ),
        }
    shape = style.get("shape")
    if isinstance(shape, dict):
        result["shape"] = {
            "fill": _color(shape.get("fill"), "shape.fill"),
            "thickness": _as_int(
                shape.get("thickness"), "shape.thickness", 0, 24, 2
            ),
        }
    return result


def _validate_formato(formato: Any, widget_id: str) -> Dict[str, Any]:
    if formato in (None, ""):
        return {}
    if not isinstance(formato, dict):
        raise DashboardValidationError(
            "El formato del widget {} debe ser un objeto.".format(widget_id)
        )
    result: Dict[str, Any] = {}
    if "decimales" in formato:
        result["decimales"] = _as_int(
            formato.get("decimales"), "decimales", 0, 6, 2
        )
    if "miles" in formato:
        result["miles"] = bool(formato.get("miles"))
    if "prefijo" in formato:
        result["prefijo"] = _text(formato.get("prefijo"), "prefijo", 12)
    if "sufijo" in formato:
        result["sufijo"] = _text(formato.get("sufijo"), "sufijo", 12)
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

    style = _validate_style(widget.get("style"), widget_id)
    if style:
        normalized["style"] = style
    formato = _validate_formato(widget.get("formato"), widget_id)
    if formato:
        normalized["formato"] = formato
    if "z" in widget:
        normalized["z"] = _as_int(widget.get("z"), "z", 0, 999, 0)
    if "locked" in widget:
        normalized["locked"] = bool(widget.get("locked"))

    if tipo in DATA_WIDGET_TYPES:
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
    elif tipo in ("text", "title"):
        normalized["texto"] = _text(widget.get("texto"), "texto")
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

    result = copy.deepcopy(payload)
    result["pages"] = normalized_pages
    result.pop("global_filters", None)
    result.pop("persisted", None)
    return result


def load_dashboard(rid: str, folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, dashboard_path(rid))
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        data.pop("global_filters", None)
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
