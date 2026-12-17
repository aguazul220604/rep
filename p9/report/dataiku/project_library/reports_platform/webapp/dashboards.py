# -*- coding: utf-8 -*-
"""Dashboards por reporte: seed, validacion y persistencia."""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional

from .. import config, storage
from . import charts, panel

WIDGET_TYPES = set(config.DASHBOARD_WIDGET_TYPES)
STATIC_WIDGET_TYPES = set(config.DASHBOARD_STATIC_WIDGET_TYPES)
DATA_WIDGET_TYPES = {"chart", "kpi", "table", "insights"}
MAX_WIDGET_HEIGHT = 40
MAX_TEXT_LENGTH = 4000
MAX_AUDIENCIA_LENGTH = 60
ALIGNMENTS = {"left", "center", "right", "justify"}


class DashboardValidationError(ValueError):
    """El layout o los widgets del dashboard no son validos."""


def dashboard_path(rid: str) -> str:
    return "{}/dashboard.json".format(storage.section_paths(rid)["dashboards"])


def default_dashboard(rid: str, folder=None) -> Dict[str, Any]:
    return {
        "reporte_id": rid,
        "version": 0,
        "updated_by": None,
        "updated_at": None,
        "guide": True,
        "pages": [
            {
                "id": "p1",
                "titulo": "Página 1",
                "widgets": [],
            }
        ],
    }


def project_dashboard_path() -> str:
    return config.PROJECT_DASHBOARD_POINTER


def default_project_dashboard() -> Dict[str, Any]:
    return {
        "dashboard_id": "main",
        "version": 0,
        "updated_by": None,
        "updated_at": None,
        "guide": True,
        "pages": [
            {
                "id": "p1",
                "titulo": "Página 1",
                "widgets": [],
            }
        ],
        "audiencias": [],
        "filters": [],
        "derived_fields": [],
    }


def _project_section_ids(folder=None) -> List[str]:
    return [
        str(section.get("seccion_id"))
        for section in panel.load_sections(folder=folder)
        if section.get("seccion_id")
    ]


def project_dataset_columns(folder=None) -> Dict[str, Optional[List[str]]]:
    """Mapa rid -> columnas del terminal (None si el esquema no esta disponible)."""
    from . import analytics

    result: Dict[str, Optional[List[str]]] = {}
    for rid in _project_section_ids(folder=folder):
        try:
            schema = analytics.dataset_schema(rid, folder=folder)
        except Exception:
            schema = []
        names = [str(item.get("name")) for item in schema if item.get("name")]
        result[rid] = names or None
    return result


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


def _validate_theme(value: Any) -> Optional[Dict[str, str]]:
    if value in (None, ""):
        return None
    if not isinstance(value, dict):
        raise DashboardValidationError("'tema' debe ser un objeto.")
    result: Dict[str, str] = {}
    for key in ("fondo", "superficie", "texto", "acento"):
        if key not in value:
            continue
        color = _color(value.get(key), "tema." + key)
        if color == "transparent":
            raise DashboardValidationError(
                "El color de tema.{} debe tener formato #RRGGBB.".format(key)
            )
        if color:
            result[key] = color
    return result or None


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


def _audiencias(value: Any, owner: str) -> List[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise DashboardValidationError(
            "Las audiencias de {} deben ser una lista.".format(owner)
        )
    result: List[str] = []
    for raw in value:
        text = str(raw or "").strip()
        if not text:
            continue
        text = text[:MAX_AUDIENCIA_LENGTH]
        if text not in result:
            result.append(text)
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
    audiencias = _audiencias(widget.get("audiencias"), widget_id)
    if audiencias:
        normalized["audiencias"] = audiencias
    if "z" in widget:
        normalized["z"] = _as_int(widget.get("z"), "z", 0, 999, 0)
    if "locked" in widget:
        normalized["locked"] = bool(widget.get("locked"))

    if tipo == "insights":
        spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
        rules = spec.get("rules")
        if not isinstance(rules, list) or not rules:
            raise DashboardValidationError(
                "El widget {} requiere reglas de insights.".format(widget_id)
            )
        normalized["spec"] = {"rules": copy.deepcopy(rules)}
        return normalized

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
        measures = spec.get("measures")
        if isinstance(measures, list):
            normalized_measures = []
            for measure in measures:
                if isinstance(measure, dict):
                    cleaned = copy.deepcopy(measure)
                    if "formato" in cleaned:
                        cleaned["formato"] = _validate_formato(
                            cleaned.get("formato"), widget_id
                        )
                    normalized_measures.append(cleaned)
                else:
                    normalized_measures.append(measure)
            spec["measures"] = normalized_measures
        normalized["spec"] = copy.deepcopy(spec)
    elif tipo in ("text", "title"):
        normalized["texto"] = _text(widget.get("texto"), "texto")
    return normalized


FILTER_TYPES = {"multi", "date_range", "search"}
DERIVED_TYPES = {
    "date_diff",
    "date_part",
    "arithmetic",
    "concat",
    "text",
    "if_else",
    "copy",
    "map",
    "lookup",
    "contains_map",
    "regex_map",
    "case",
    "coalesce",
    "bucket",
}
DERIVED_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _column_ref(
    value: Any, field: str, known: Optional[set]
) -> str:
    name = str(value or "").strip()
    if not name:
        raise DashboardValidationError(
            "El campo '{}' requiere una columna.".format(field)
        )
    if known is not None and name not in known:
        raise DashboardValidationError(
            "La columna '{}' no existe en el reporte.".format(name)
        )
    return name


def _validate_filters(
    value: Any, columns: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise DashboardValidationError("Los filtros deben ser una lista.")
    known = set(columns) if columns is not None else None
    result: List[Dict[str, Any]] = []
    seen: set = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DashboardValidationError(
                "El filtro {} debe ser un objeto.".format(index)
            )
        field = _column_ref(
            item.get("field") or item.get("column"), "filters.field", known
        )
        filter_id = str(item.get("id") or field).strip()
        if filter_id in seen:
            raise DashboardValidationError(
                "El filtro '{}' esta duplicado.".format(filter_id)
            )
        seen.add(filter_id)
        tipo = str(item.get("tipo") or item.get("type") or "multi").strip()
        if tipo not in FILTER_TYPES:
            raise DashboardValidationError(
                "El filtro '{}' tiene tipo invalido: {}".format(
                    filter_id, tipo
                )
            )
        result.append(
            {
                "id": filter_id,
                "field": field,
                "tipo": tipo,
                "label": _text(
                    item.get("label") or field, "filters.label", 120
                ),
            }
        )
    return result


def _validate_condition(
    value: Any, known: Optional[set]
) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise DashboardValidationError(
            "La condicion del campo calculado debe ser un objeto."
        )
    field = _column_ref(value.get("field"), "condition.field", known)
    op = str(value.get("op") or "==").strip()
    if op not in ("==", "!=", ">", ">=", "<", "<=", "contains"):
        raise DashboardValidationError(
            "Operador no soportado en la condicion: {}".format(op)
        )
    return {"field": field, "op": op, "value": value.get("value")}


def _validate_derived_fields(
    value: Any, columns: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise DashboardValidationError(
            "Los campos calculados deben ser una lista."
        )
    known = set(columns) if columns is not None else None
    result: List[Dict[str, Any]] = []
    seen: set = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DashboardValidationError(
                "El campo calculado {} debe ser un objeto.".format(index)
            )
        field_id = str(item.get("id") or "").strip()
        if not DERIVED_ID_RE.match(field_id):
            raise DashboardValidationError(
                "El id del campo calculado '{}' no es valido.".format(field_id)
            )
        if field_id in seen:
            raise DashboardValidationError(
                "El campo calculado '{}' esta duplicado.".format(field_id)
            )
        if known is not None and field_id in known:
            raise DashboardValidationError(
                "El campo calculado '{}' coincide con una columna existente.".format(
                    field_id
                )
            )
        seen.add(field_id)
        tipo = str(item.get("tipo") or "").strip()
        if tipo not in DERIVED_TYPES:
            raise DashboardValidationError(
                "El campo calculado '{}' tiene tipo invalido: {}".format(
                    field_id, tipo
                )
            )
        entry: Dict[str, Any] = {
            "id": field_id,
            "label": _text(
                item.get("label") or field_id, "derived.label", 120
            ),
            "tipo": tipo,
        }
        if tipo == "date_diff":
            entry["start"] = _column_ref(
                item.get("start"), "derived.start", known
            )
            entry["end"] = _column_ref(
                item.get("end"), "derived.end", known
            )
            unit = str(item.get("unit") or "hours").strip()
            if unit not in ("hours", "days", "minutes", "seconds"):
                raise DashboardValidationError(
                    "Unidad invalida para '{}': {}".format(field_id, unit)
                )
            entry["unit"] = unit
        elif tipo == "date_part":
            entry["field"] = _column_ref(
                item.get("field"), "derived.field", known
            )
            part = str(item.get("part") or "month").strip()
            if part not in (
                "year",
                "month",
                "day",
                "hour",
                "weekday",
                "week",
            ):
                raise DashboardValidationError(
                    "Parte de fecha invalida para '{}': {}".format(
                        field_id, part
                    )
                )
            entry["part"] = part
        elif tipo == "arithmetic":
            entry["op"] = str(item.get("op") or "add").strip()
            if entry["op"] not in ("add", "subtract", "multiply", "divide"):
                raise DashboardValidationError(
                    "Operacion invalida para '{}': {}".format(
                        field_id, entry["op"]
                    )
                )
            entry["left"] = _column_ref(
                item.get("left"), "derived.left", known
            )
            if item.get("right") not in (None, ""):
                entry["right"] = _column_ref(
                    item.get("right"), "derived.right", known
                )
            elif "constant" in item:
                entry["constant"] = item.get("constant")
            else:
                raise DashboardValidationError(
                    "El campo '{}' requiere 'right' o 'constant'.".format(
                        field_id
                    )
                )
        elif tipo == "concat":
            fields = item.get("fields")
            if not isinstance(fields, list) or not fields:
                raise DashboardValidationError(
                    "El campo '{}' requiere una lista de campos.".format(
                        field_id
                    )
                )
            entry["fields"] = [
                _column_ref(field, "derived.fields", known)
                for field in fields
            ]
            entry["separator"] = _text(
                item.get("separator") or "", "derived.separator", 12
            )
        elif tipo == "text":
            entry["field"] = _column_ref(
                item.get("field"), "derived.field", known
            )
            op = str(item.get("op") or "upper").strip()
            if op not in ("upper", "lower", "trim", "length"):
                raise DashboardValidationError(
                    "Operacion de texto invalida para '{}': {}".format(
                        field_id, op
                    )
                )
            entry["op"] = op
        elif tipo == "if_else":
            entry["condition"] = _validate_condition(
                item.get("condition"), known
            )
            entry["then"] = item.get("then")
            entry["else"] = item.get("else")
        elif tipo == "copy":
            entry["source"] = _column_ref(
                item.get("source"), "derived.source", known
            )
        elif tipo in ("map", "lookup"):
            entry["field"] = _column_ref(
                item.get("field"), "derived.field", known
            )
            mapping = item.get("mapping")
            if not isinstance(mapping, dict) or not mapping:
                raise DashboardValidationError(
                    "El campo '{}' requiere un mapping.".format(field_id)
                )
            entry["mapping"] = {
                str(key): value for key, value in mapping.items()
            }
            entry["default"] = _text(
                item.get("default"), "derived.default", 240
            )
            entry["case_sensitive"] = bool(item.get("case_sensitive"))
        elif tipo in ("contains_map", "regex_map"):
            entry["field"] = _column_ref(
                item.get("field"), "derived.field", known
            )
            rules = item.get("rules")
            if not isinstance(rules, list) or not rules:
                raise DashboardValidationError(
                    "El campo '{}' requiere rules.".format(field_id)
                )
            normalized_rules = []
            for rule in rules:
                if not isinstance(rule, dict):
                    continue
                key = "contains" if tipo == "contains_map" else "pattern"
                needle = str(rule.get(key) or "").strip()
                if not needle:
                    continue
                normalized_rules.append(
                    {key: needle, "value": rule.get("value")}
                )
            if not normalized_rules:
                raise DashboardValidationError(
                    "El campo '{}' no tiene reglas validas.".format(field_id)
                )
            entry["rules"] = normalized_rules
            entry["default"] = _text(
                item.get("default"), "derived.default", 240
            )
            entry["case_sensitive"] = bool(item.get("case_sensitive"))
        elif tipo == "case":
            branches = item.get("branches")
            if not isinstance(branches, list) or not branches:
                raise DashboardValidationError(
                    "El campo '{}' requiere branches.".format(field_id)
                )
            normalized_branches = []
            for branch in branches:
                if not isinstance(branch, dict):
                    continue
                normalized_branches.append(
                    {
                        "condition": _validate_condition(
                            branch.get("condition"), known
                        ),
                        "then": branch.get("then"),
                    }
                )
            if not normalized_branches:
                raise DashboardValidationError(
                    "El campo '{}' no tiene ramas validas.".format(field_id)
                )
            entry["branches"] = normalized_branches
            entry["else"] = item.get("else")
        elif tipo == "coalesce":
            fields = item.get("fields")
            if not isinstance(fields, list) or not fields:
                raise DashboardValidationError(
                    "El campo '{}' requiere una lista de fields.".format(
                        field_id
                    )
                )
            entry["fields"] = [
                _column_ref(name, "derived.fields", known) for name in fields
            ]
            entry["default"] = item.get("default")
        elif tipo == "bucket":
            entry["field"] = _column_ref(
                item.get("field"), "derived.field", known
            )
            edges = item.get("edges")
            if not isinstance(edges, list) or not edges:
                raise DashboardValidationError(
                    "El campo '{}' requiere edges.".format(field_id)
                )
            entry["edges"] = edges
            labels = item.get("labels")
            entry["labels"] = (
                [str(label) for label in labels]
                if isinstance(labels, list)
                else []
            )
        result.append(entry)
        if known is not None:
            known.add(field_id)
    return result


def validate_derived_fields(
    value: Any, columns: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    return _validate_derived_fields(value, columns)


def _validate_insights(value: Any) -> Optional[Dict[str, Any]]:
    if value in (None, ""):
        return None
    if isinstance(value, list):
        value = {"rules": value}
    if not isinstance(value, dict):
        raise DashboardValidationError(
            "'insights' debe ser un objeto con 'rules'."
        )
    raw_rules = value.get("rules")
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, list):
        raise DashboardValidationError(
            "Las reglas de insights deben ser una lista."
        )
    rules: List[Dict[str, Any]] = []
    for index, rule in enumerate(raw_rules):
        if not isinstance(rule, dict):
            raise DashboardValidationError(
                "La regla de insights {} no es un objeto.".format(index)
            )
        rules.append(copy.deepcopy(rule))
    enabled = bool(value.get("enabled", bool(rules)))
    if enabled and not rules:
        raise DashboardValidationError(
            "Los insights activos requieren al menos una regla."
        )
    return {"enabled": enabled, "rules": rules}


def _validate_project_widget(
    widget: Any,
    index: int,
    seen: set,
    datasets: Dict[str, Optional[List[str]]],
) -> Dict[str, Any]:
    if not isinstance(widget, dict):
        raise DashboardValidationError(
            "El widget {} no es un objeto.".format(index)
        )
    tipo = str(widget.get("tipo") or "chart").strip().lower()
    dataset = None
    if tipo in DATA_WIDGET_TYPES:
        dataset = str(widget.get("dataset") or "").strip()
        if not dataset:
            raise DashboardValidationError(
                "El widget {} requiere 'dataset'.".format(
                    widget.get("id") or index
                )
            )
        if dataset not in datasets:
            raise DashboardValidationError(
                "El widget {} usa un dataset desconocido: {}.".format(
                    widget.get("id") or index, dataset
                )
            )
    normalized = _validate_widget(
        widget, index, seen, datasets.get(dataset) if dataset else None
    )
    if dataset:
        normalized["dataset"] = dataset
    return normalized


def _validate_project_filters(
    value: Any,
    datasets: Dict[str, Optional[List[str]]],
) -> List[Dict[str, Any]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise DashboardValidationError("Los filtros deben ser una lista.")
    result: List[Dict[str, Any]] = []
    seen_ids: set = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DashboardValidationError(
                "El filtro {} debe ser un objeto.".format(index)
            )
        dataset = str(item.get("dataset") or "").strip()
        if not dataset:
            raise DashboardValidationError(
                "El filtro {} requiere 'dataset'.".format(index)
            )
        if dataset not in datasets:
            raise DashboardValidationError(
                "El filtro {} usa un dataset desconocido: {}.".format(
                    index, dataset
                )
            )
        partial = dict(item)
        partial.pop("dataset", None)
        normalized = _validate_filters([partial], datasets.get(dataset))
        if not normalized:
            continue
        entry = normalized[0]
        base_id = str(entry.get("id") or entry.get("field") or dataset)
        candidate = base_id
        suffix = 2
        while candidate in seen_ids:
            candidate = "{}.{}".format(base_id, suffix)
            suffix += 1
        seen_ids.add(candidate)
        entry["id"] = candidate
        entry["dataset"] = dataset
        result.append(entry)
    return result


def _validate_project_derived(
    value: Any,
    datasets: Dict[str, Optional[List[str]]],
) -> List[Dict[str, Any]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise DashboardValidationError(
            "Los campos calculados deben ser una lista."
        )
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DashboardValidationError(
                "El campo calculado {} debe ser un objeto.".format(index)
            )
        dataset = str(item.get("dataset") or "").strip()
        if not dataset:
            raise DashboardValidationError(
                "El campo calculado {} requiere 'dataset'.".format(index)
            )
        if dataset not in datasets:
            raise DashboardValidationError(
                "El campo calculado {} usa un dataset desconocido: {}.".format(
                    index, dataset
                )
            )
        partial = dict(item)
        partial.pop("dataset", None)
        groups.setdefault(dataset, []).append(partial)
    result: List[Dict[str, Any]] = []
    for dataset, items in groups.items():
        normalized = _validate_derived_fields(items, datasets.get(dataset))
        for entry in normalized:
            entry = dict(entry)
            entry["dataset"] = dataset
            result.append(entry)
    return result


def _validate_project_insights(
    value: Any,
    datasets: Dict[str, Optional[List[str]]],
) -> Optional[Dict[str, Any]]:
    if value in (None, ""):
        return None
    if isinstance(value, list):
        value = {"rules": value}
    if not isinstance(value, dict):
        raise DashboardValidationError(
            "'insights' debe ser un objeto con 'rules'."
        )
    raw_rules = value.get("rules")
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, list):
        raise DashboardValidationError(
            "Las reglas de insights deben ser una lista."
        )
    rules: List[Dict[str, Any]] = []
    for index, rule in enumerate(raw_rules):
        if not isinstance(rule, dict):
            raise DashboardValidationError(
                "La regla de insights {} no es un objeto.".format(index)
            )
        dataset = str(rule.get("dataset") or "").strip()
        if not dataset:
            raise DashboardValidationError(
                "La regla de insights {} requiere 'dataset'.".format(index)
            )
        if dataset not in datasets:
            raise DashboardValidationError(
                "La regla de insights {} usa un dataset desconocido: {}.".format(
                    index, dataset
                )
            )
        rules.append(copy.deepcopy(rule))
    enabled = bool(value.get("enabled", bool(rules)))
    if enabled and not rules:
        raise DashboardValidationError(
            "Los insights activos requieren al menos una regla."
        )
    return {"enabled": enabled, "rules": rules}


def validate_project_dashboard(
    payload: Any,
    datasets: Optional[Dict[str, Optional[List[str]]]] = None,
) -> Dict[str, Any]:
    datasets = datasets if isinstance(datasets, dict) else {}
    if not isinstance(payload, dict):
        raise DashboardValidationError(
            "El dashboard debe ser un objeto JSON."
        )
    pages = payload.get("pages")
    if not isinstance(pages, list) or not pages:
        raise DashboardValidationError(
            "El dashboard requiere al menos una pagina."
        )

    has_catalog = "audiencias" in payload
    catalog = (
        _audiencias(payload.get("audiencias"), "dashboard") if has_catalog else []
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
            _validate_project_widget(widget, position, seen_widgets, datasets)
            for position, widget in enumerate(widgets)
        ]
        for widget in normalized_widgets:
            tags = widget.get("audiencias") or []
            if has_catalog:
                filtered = [tag for tag in tags if tag in catalog]
                if filtered:
                    widget["audiencias"] = filtered
                else:
                    widget.pop("audiencias", None)
            else:
                for tag in tags:
                    if tag not in catalog:
                        catalog.append(tag)
        normalized_pages.append(
            {
                "id": page_id,
                "titulo": str(page.get("titulo") or "Página {}".format(index + 1)),
                "widgets": normalized_widgets,
            }
        )

    result = copy.deepcopy(payload)
    result["pages"] = normalized_pages
    result["dashboard_id"] = str(
        payload.get("dashboard_id") or "main"
    ).strip() or "main"
    result["audiencias"] = catalog
    result["filters"] = _validate_project_filters(
        payload.get("filters"), datasets
    )
    result["derived_fields"] = _validate_project_derived(
        payload.get("derived_fields"), datasets
    )
    insights = _validate_project_insights(payload.get("insights"), datasets)
    if insights:
        result["insights"] = insights
    else:
        result.pop("insights", None)
    theme = _validate_theme(payload.get("tema"))
    if theme:
        result["tema"] = theme
    else:
        result.pop("tema", None)
    result.pop("global_filters", None)
    result.pop("persisted", None)
    result.pop("reporte_id", None)
    return result


def widgets_by_dataset(dashboard: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    result: Dict[str, List[Dict[str, Any]]] = {}
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            if widget.get("tipo") not in DATA_WIDGET_TYPES:
                continue
            rid = str(widget.get("dataset") or "").strip()
            if rid:
                result.setdefault(rid, []).append(widget)
    return result


def filters_by_dataset(dashboard: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    result: Dict[str, List[Dict[str, Any]]] = {}
    for item in dashboard.get("filters") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("dataset") or "").strip()
        if rid:
            result.setdefault(rid, []).append(item)
    return result


def derived_by_dataset(dashboard: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    result: Dict[str, List[Dict[str, Any]]] = {}
    for item in dashboard.get("derived_fields") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("dataset") or "").strip()
        if rid:
            result.setdefault(rid, []).append(item)
    return result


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
                "titulo": str(page.get("titulo") or "Página {}".format(index + 1)),
                "widgets": normalized_widgets,
            }
        )

    result = copy.deepcopy(payload)
    result["pages"] = normalized_pages
    filters = _validate_filters(
        payload.get("filters", payload.get("global_filters")), columns
    )
    if filters:
        result["filters"] = filters
    else:
        result.pop("filters", None)
    derived_fields = _validate_derived_fields(
        payload.get("derived_fields"), columns
    )
    if derived_fields:
        result["derived_fields"] = derived_fields
    else:
        result.pop("derived_fields", None)
    insights = _validate_insights(payload.get("insights"))
    if insights:
        result["insights"] = insights
    else:
        result.pop("insights", None)
    theme = _validate_theme(payload.get("tema"))
    if theme:
        result["tema"] = theme
    else:
        result.pop("tema", None)
    result.pop("global_filters", None)
    result.pop("persisted", None)
    return result


def _migrate_page_titles(data: Dict[str, Any]) -> Dict[str, Any]:
    pages = data.get("pages")
    if not isinstance(pages, list):
        return data
    for page in pages:
        if not isinstance(page, dict):
            continue
        if str(page.get("id") or "") != "p1":
            continue
        title = str(page.get("titulo") or "").strip()
        if not title or title == "Resumen":
            page["titulo"] = "Página 1"
    return data


def load_dashboard(rid: str, folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, dashboard_path(rid))
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        data = _migrate_page_titles(data)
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


def _migrate_project_dashboard(data: Dict[str, Any]) -> Dict[str, Any]:
    data = _migrate_page_titles(data)
    catalog: List[str] = []

    def add_tag(value: Any) -> None:
        text = str(value or "").strip()[:MAX_AUDIENCIA_LENGTH]
        if text and text not in catalog:
            catalog.append(text)

    raw_catalog = data.get("audiencias")
    if isinstance(raw_catalog, list):
        for tag in raw_catalog:
            add_tag(tag)
    for page in data.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            raw = widget.get("audiencias")
            if isinstance(raw, list):
                for tag in raw:
                    add_tag(tag)
    try:
        from . import presentations

        deck = presentations.load_slides_deck()
        for slide in deck.get("slides") or []:
            if not isinstance(slide, dict):
                continue
            raw = slide.get("tags")
            if isinstance(raw, list):
                for tag in raw:
                    add_tag(tag)
    except Exception:
        pass
    data["audiencias"] = catalog
    return data


def load_project_dashboard(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, project_dashboard_path())
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        data = _migrate_project_dashboard(data)
        data["persisted"] = True
        return data
    seed = default_project_dashboard()
    seed["persisted"] = False
    return seed


def save_project_dashboard(
    payload: Any,
    user: Optional[str] = None,
    folder=None,
    datasets: Optional[Dict[str, Optional[List[str]]]] = None,
) -> Dict[str, Any]:
    if datasets is None:
        datasets = project_dataset_columns(folder=folder)
    normalized = validate_project_dashboard(payload, datasets)
    folder_obj = storage.get_folder(folder=folder)
    previous = storage.read_json(folder_obj, project_dashboard_path()) or {}
    try:
        version = int(previous.get("version") or 0) + 1
    except (TypeError, ValueError):
        version = 1
    normalized.update(
        {
            "version": version,
            "updated_by": user,
            "updated_at": storage.now(),
        }
    )
    storage.write_json(folder_obj, project_dashboard_path(), normalized)
    storage.append_audit(
        folder_obj,
        "/audit.jsonl",
        "dashboard",
        rid=normalized.get("dashboard_id") or "main",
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
