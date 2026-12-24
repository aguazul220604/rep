# -*- coding: utf-8 -*-
"""Deck de presentacion: modelo, validacion, assets, versiones y autorizacion."""

from __future__ import annotations

import copy
import hashlib
import io
import os
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

from .. import config, storage
from . import analytics, charts, dashboards

ELEMENT_TYPES = {"texto", "titulo", "kpi", "chart", "tabla", "imagen", "forma"}
SHAPE_TYPES = {"rect", "oval", "divisor"}
AUDIT_PATH = "/presentacion/audit.jsonl"
DEFAULT_THEME = {
    "fondo": "#FFFFFF",
    "titulo": "#002A34",
    "acento": "#E1251B",
    "fuente": "Segoe UI",
}


class PresentationValidationError(ValueError):
    """El deck o alguno de sus elementos no es valido."""


def deck_path() -> str:
    return "{}/deck.json".format(config.PRESENTACION_DIR)


def estado_path() -> str:
    return "{}/estado.json".format(config.PRESENTACION_DIR)


def asset_path(name: str) -> str:
    return "{}/{}".format(config.PRESENTACION_ASSETS, os.path.basename(name))


def version_path(name: str) -> str:
    return "{}/{}".format(config.PRESENTACION_VERSIONS, os.path.basename(name))


def default_estado() -> Dict[str, Any]:
    return {
        "estado": "borrador",
        "version_actual": None,
        "version_autorizada": None,
        "hash": None,
        "generated_at": None,
        "authorized_by": None,
        "authorized_at": None,
        "desactualizado": False,
    }


def _sections_meta(folder=None) -> List[Dict[str, Any]]:
    try:
        from . import panel

        sections = panel.load_sections(folder=folder)
    except Exception:
        sections = []
    if not sections:
        sections = config.default_sections()
    return [item for item in sections if isinstance(item, dict)]


def default_deck(folder=None) -> Dict[str, Any]:
    secciones: List[Dict[str, Any]] = []
    for section in _sections_meta(folder=folder):
        rid = section.get("seccion_id")
        if not rid:
            continue
        nombre = section.get("nombre") or rid
        secciones.append(
            {
                "seccion_id": rid,
                "nombre": nombre,
                "divider": {
                    "titulo": nombre,
                    "subtitulo": "",
                    "elementos": [],
                },
                "slides": [],
            }
        )
    return {
        "deck_id": "consolidado",
        "version": 0,
        "updated_by": None,
        "updated_at": None,
        "size": {"w": config.SLIDE_W_EMU, "h": config.SLIDE_H_EMU},
        "theme": dict(DEFAULT_THEME),
        "portada": {
            "titulo": "Reporte de Incidentes",
            "subtitulo": "Banamex",
            "periodo": "",
            "elementos": [],
        },
        "secciones": secciones,
    }


def _as_int(value: Any, label: str, allow_zero: bool = True) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PresentationValidationError("'{}' debe ser numerico.".format(label))
    if isinstance(value, float):
        if value != value:
            raise PresentationValidationError("'{}' no es valido.".format(label))
        value = int(round(value))
    if value < 0 or (not allow_zero and value == 0):
        raise PresentationValidationError("'{}' esta fuera de rango.".format(label))
    return int(value)


def _as_number(value: Any, label: str, default: float = 0.0) -> float:
    if value in (None, ""):
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PresentationValidationError("'{}' debe ser numerico.".format(label))
    return float(value)


def _normalize_size(payload: Any) -> Dict[str, int]:
    data = payload if isinstance(payload, dict) else {}
    width = _as_int(data.get("w", config.SLIDE_W_EMU), "size.w", allow_zero=False)
    height = _as_int(data.get("h", config.SLIDE_H_EMU), "size.h", allow_zero=False)
    return {"w": width, "h": height}


def _normalize_theme(payload: Any) -> Dict[str, str]:
    data = payload if isinstance(payload, dict) else {}
    theme = {}
    for key, value in DEFAULT_THEME.items():
        raw = data.get(key)
        theme[key] = str(raw).strip() if raw not in (None, "") else value
    return theme


def _validate_elemento(
    item: Any,
    size: Dict[str, int],
    seen: set,
    position: int,
) -> Dict[str, Any]:
    if not isinstance(item, dict):
        raise PresentationValidationError(
            "El elemento {} no es un objeto.".format(position)
        )
    element_id = str(item.get("id") or "").strip()
    if not element_id:
        raise PresentationValidationError(
            "El elemento {} no tiene id.".format(position)
        )
    if element_id in seen:
        raise PresentationValidationError(
            "El id de elemento {} esta duplicado.".format(element_id)
        )
    seen.add(element_id)

    tipo = str(item.get("tipo") or "texto").strip().lower()
    if tipo not in ELEMENT_TYPES:
        raise PresentationValidationError(
            "El elemento {} tiene tipo invalido: {}".format(element_id, tipo)
        )

    x = _as_int(item.get("x", 0), "x")
    y = _as_int(item.get("y", 0), "y")
    w = _as_int(item.get("w", 0), "w", allow_zero=False)
    h = _as_int(item.get("h", 0), "h", allow_zero=False)
    if x + w > size["w"] or y + h > size["h"]:
        raise PresentationValidationError(
            "El elemento {} excede el tamano de la diapositiva.".format(element_id)
        )

    normalized: Dict[str, Any] = {
        "id": element_id,
        "tipo": tipo,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "rot": _as_number(item.get("rot"), "rot"),
        "z": int(item.get("z", position)),
        "estilo": copy.deepcopy(item.get("estilo"))
        if isinstance(item.get("estilo"), dict)
        else {},
    }

    if tipo in ("texto", "titulo"):
        normalized["texto"] = str(item.get("texto") or "")
    elif tipo == "kpi":
        spec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
        spec = dict(spec)
        spec.setdefault("tipo", "kpi")
        spec.setdefault("agg", "count")
        try:
            charts.validate_spec(spec)
        except ValueError as exc:
            raise PresentationValidationError(
                "El KPI {} tiene un spec invalido: {}".format(element_id, exc)
            ) from exc
        normalized["spec"] = spec
    elif tipo in ("chart", "tabla"):
        widget_id = str(item.get("widget_id") or "").strip()
        if not widget_id:
            raise PresentationValidationError(
                "El elemento {} requiere 'widget_id'.".format(element_id)
            )
        normalized["widget_id"] = widget_id
        if isinstance(item.get("spec"), dict):
            normalized["spec"] = copy.deepcopy(item["spec"])
    elif tipo == "imagen":
        asset = str(item.get("asset") or "").strip()
        if not asset.startswith(config.PRESENTACION_ASSETS + "/"):
            raise PresentationValidationError(
                "El elemento {} tiene un asset invalido.".format(element_id)
            )
        normalized["asset"] = asset
    elif tipo == "forma":
        forma = str(item.get("forma") or "rect").strip().lower()
        if forma not in SHAPE_TYPES:
            raise PresentationValidationError(
                "El elemento {} tiene forma invalida.".format(element_id)
            )
        normalized["forma"] = forma

    return normalized


def _validate_surface(
    payload: Any,
    size: Dict[str, int],
    seen: set,
    label: str,
) -> Dict[str, Any]:
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise PresentationValidationError(
            "La seccion '{}' debe ser un objeto.".format(label)
        )
    elementos = payload.get("elementos")
    if elementos is None:
        elementos = []
    if not isinstance(elementos, list):
        raise PresentationValidationError(
            "Los elementos de '{}' deben ser una lista.".format(label)
        )
    normalized: Dict[str, Any] = {
        "elementos": [
            _validate_elemento(item, size, seen, position)
            for position, item in enumerate(elementos)
        ]
    }
    for key in ("titulo", "subtitulo", "periodo"):
        if key in payload:
            normalized[key] = str(payload.get(key) or "")
    return normalized


def _validate_slide(
    payload: Any,
    size: Dict[str, int],
    seen_slides: set,
    seen_elements: set,
    index: int,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise PresentationValidationError(
            "La diapositiva {} no es un objeto.".format(index)
        )
    slide_id = str(payload.get("id") or "s{}".format(index + 1)).strip()
    if slide_id in seen_slides:
        raise PresentationValidationError(
            "El id de diapositiva {} esta duplicado.".format(slide_id)
        )
    seen_slides.add(slide_id)
    elementos = payload.get("elementos")
    if elementos is None:
        elementos = []
    if not isinstance(elementos, list):
        raise PresentationValidationError(
            "Los elementos de {} deben ser una lista.".format(slide_id)
        )
    return {
        "id": slide_id,
        "titulo": str(payload.get("titulo") or ""),
        "notas": str(payload.get("notas") or ""),
        "elementos": [
            _validate_elemento(item, size, seen_elements, position)
            for position, item in enumerate(elementos)
        ],
    }


def validate_deck(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise PresentationValidationError("El deck debe ser un objeto JSON.")

    size = _normalize_size(payload.get("size"))
    seen_elements: set = set()
    seen_slides: set = set()

    portada = _validate_surface(payload.get("portada"), size, seen_elements, "portada")

    secciones = payload.get("secciones")
    if not isinstance(secciones, list) or not secciones:
        raise PresentationValidationError(
            "El deck requiere al menos una seccion."
        )

    seen_sections: set = set()
    normalized_sections: List[Dict[str, Any]] = []
    for index, section in enumerate(secciones):
        if not isinstance(section, dict):
            raise PresentationValidationError(
                "La seccion {} no es un objeto.".format(index)
            )
        rid = str(section.get("seccion_id") or "").strip()
        if not rid:
            raise PresentationValidationError(
                "La seccion {} no tiene 'seccion_id'.".format(index)
            )
        if rid in seen_sections:
            raise PresentationValidationError(
                "El id de seccion {} esta duplicado.".format(rid)
            )
        seen_sections.add(rid)
        slides = section.get("slides")
        if slides is None:
            slides = []
        if not isinstance(slides, list):
            raise PresentationValidationError(
                "Las diapositivas de {} deben ser una lista.".format(rid)
            )
        normalized_sections.append(
            {
                "seccion_id": rid,
                "nombre": str(section.get("nombre") or rid),
                "divider": _validate_surface(
                    section.get("divider"), size, seen_elements, rid
                ),
                "slides": [
                    _validate_slide(
                        slide, size, seen_slides, seen_elements, position
                    )
                    for position, slide in enumerate(slides)
                ],
            }
        )

    result = copy.deepcopy(payload)
    result["size"] = size
    result["theme"] = _normalize_theme(payload.get("theme"))
    result["portada"] = portada
    result["secciones"] = normalized_sections
    result.pop("persisted", None)
    return result


def load_deck(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, deck_path())
    if isinstance(data, dict) and isinstance(data.get("secciones"), list):
        data["persisted"] = True
        return data
    seed = default_deck(folder=folder)
    seed["persisted"] = False
    return seed


def save_deck(
    payload: Any,
    user: Optional[str] = None,
    folder=None,
) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    normalized = validate_deck(payload)
    previous = storage.read_json(folder_obj, deck_path()) or {}
    try:
        version = int(previous.get("version") or 0) + 1
    except (TypeError, ValueError):
        version = 1
    normalized.update(
        {
            "deck_id": str(normalized.get("deck_id") or "consolidado"),
            "version": version,
            "updated_by": user,
            "updated_at": storage.now(),
        }
    )
    storage.write_json(folder_obj, deck_path(), normalized)
    storage.append_audit(
        folder_obj,
        AUDIT_PATH,
        "deck",
        user=user,
        detail="version={}".format(version),
    )
    normalized["persisted"] = True
    return normalized


def add_asset(filename: str, data: bytes, folder=None) -> str:
    if data is None:
        raise PresentationValidationError("No se recibio ningun archivo.")
    if len(data) > config.MAX_ASSET_BYTES:
        raise PresentationValidationError(
            "La imagen supera el limite de {} MB.".format(
                config.MAX_ASSET_BYTES // (1024 * 1024)
            )
        )
    extension = os.path.splitext(str(filename or ""))[1].lower()
    if extension not in config.ACCEPTED_IMAGE_EXTENSIONS:
        raise PresentationValidationError(
            "Formato de imagen no soportado: {}".format(extension or "(sin extension)")
        )
    digest = hashlib.sha256(data).hexdigest()[:16]
    name = "{}{}".format(digest, extension)
    folder_obj = storage.get_folder(folder=folder)
    storage.write_bytes(folder_obj, asset_path(name), data)
    return asset_path(name)


def read_asset(name: str, folder=None) -> bytes:
    folder_obj = storage.get_folder(folder=folder)
    return storage.read_bytes(folder_obj, asset_path(name))


def _safe_version(name: str) -> str:
    clean = os.path.basename(str(name or "").strip())
    if not clean or not clean.endswith(".pptx"):
        raise PresentationValidationError("Version de PPT invalida.")
    return clean


def save_version_bytes(
    data: bytes, origen: str = "generado", folder=None
) -> str:
    folder_obj = storage.get_folder(folder=folder)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = "{}_{}.pptx".format(stamp, origen)
    storage.write_bytes(folder_obj, version_path(name), data)
    return name


def read_version(name: str, folder=None) -> bytes:
    target = _safe_version(name)
    folder_obj = storage.get_folder(folder=folder)
    return storage.read_bytes(folder_obj, version_path(target))


def import_version(
    filename: str, data: bytes, user: Optional[str] = None, folder=None
) -> Dict[str, Any]:
    if not data:
        raise PresentationValidationError("El archivo esta vacio.")
    if len(data) > config.MAX_VERSION_BYTES:
        raise PresentationValidationError(
            "El archivo supera el limite de {} MB.".format(
                config.MAX_VERSION_BYTES // (1024 * 1024)
            )
        )
    extension = os.path.splitext(str(filename or ""))[1].lower()
    if extension != ".pptx":
        raise PresentationValidationError(
            "Formato no soportado: se requiere un archivo .pptx."
        )
    if not data.startswith(b"PK"):
        raise PresentationValidationError("El archivo no es un .pptx valido.")
    try:
        import io

        from pptx import Presentation

        Presentation(io.BytesIO(data))
    except Exception as exc:
        raise PresentationValidationError(
            "El archivo no es un .pptx valido."
        ) from exc

    deck = load_deck(folder=folder)
    name = save_version_bytes(data, "manual", folder=folder)
    estado = load_estado(folder=folder)
    estado.update(
        {
            "estado": "ajustado",
            "version_actual": name,
            "version_autorizada": None,
            "hash": source_hash(deck, folder=folder),
            "generated_at": storage.now(),
            "authorized_by": None,
            "authorized_at": None,
            "desactualizado": False,
        }
    )
    save_estado(estado, folder=folder)
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(
        folder_obj, AUDIT_PATH, "version_upload", user=user, detail=name
    )
    return {"version": name, "estado": estado}


def list_versions(folder=None) -> List[str]:
    folder_obj = storage.get_folder(folder=folder)
    try:
        paths = folder_obj.list_paths()
    except Exception:
        return []
    prefix = config.PRESENTACION_VERSIONS.rstrip("/") + "/"
    versions: List[str] = []
    for path in paths or []:
        clean = str(path).replace("\\", "/")
        if not clean.startswith("/"):
            clean = "/" + clean
        if clean.startswith(prefix) and clean.endswith(".pptx"):
            versions.append(clean[len(prefix):])
    return sorted(versions)


def load_estado(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    stored = storage.read_json(folder_obj, estado_path())
    estado = default_estado()
    if isinstance(stored, dict):
        estado.update(stored)
    try:
        if estado.get("hash") and estado.get("version_actual"):
            estado["desactualizado"] = estado["hash"] != source_hash(folder=folder)
    except Exception:
        pass
    return estado


def save_estado(estado: Dict[str, Any], folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    storage.write_json(folder_obj, estado_path(), estado)
    return estado


def _terminal_versions_fingerprint(dataset_ids, folder=None) -> str:
    from . import analytics

    parts: List[str] = []
    for rid in sorted({str(item or "").strip() for item in dataset_ids}):
        if not rid:
            continue
        try:
            version = analytics.terminal_version(rid, folder=folder)
        except Exception:
            version = ("unavailable",)
        parts.append("{}={}".format(rid, version))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def source_hash(deck: Optional[Dict[str, Any]] = None, folder=None) -> str:
    if not isinstance(deck, dict):
        deck = load_deck(folder=folder)
    from . import dashboards

    folder_obj = storage.get_folder(folder=folder)
    parts = ["deck:{}".format(deck.get("version") or 0)]
    dataset_ids: List[str] = []
    for section in deck.get("secciones") or []:
        rid = section.get("seccion_id")
        if not rid:
            continue
        try:
            path = dashboards.dashboard_path(rid)
        except Exception:
            continue
        data = storage.read_json(folder_obj, path) or {}
        parts.append(
            "{}:{}:{}".format(rid, data.get("version"), data.get("updated_at"))
        )
        for page in data.get("pages") or []:
            if not isinstance(page, dict):
                continue
            for widget in page.get("widgets") or []:
                if not isinstance(widget, dict):
                    continue
                dataset = str(widget.get("dataset") or "").strip()
                if dataset and dataset not in dataset_ids:
                    dataset_ids.append(dataset)
    if dataset_ids:
        parts.append(
            "datasets:{}".format(
                _terminal_versions_fingerprint(dataset_ids, folder=folder)
            )
        )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def generate(user: Optional[str] = None, folder=None) -> Dict[str, Any]:
    deck = load_deck(folder=folder)
    data = build_deck_pptx(deck, folder=folder)
    name = save_version_bytes(data, "generado", folder=folder)
    estado = load_estado(folder=folder)
    estado.update(
        {
            "estado": "generado",
            "version_actual": name,
            "hash": source_hash(deck, folder=folder),
            "generated_at": storage.now(),
            "desactualizado": False,
        }
    )
    save_estado(estado, folder=folder)
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(folder_obj, AUDIT_PATH, "generate", user=user, detail=name)
    return {"version": name, "estado": estado, "size": len(data)}


def authorize(
    version: Optional[str] = None,
    user: Optional[str] = None,
    folder=None,
) -> Dict[str, Any]:
    estado = load_estado(folder=folder)
    target = _safe_version(version or estado.get("version_actual") or "")
    folder_obj = storage.get_folder(folder=folder)
    if not storage.exists(folder_obj, version_path(target)):
        raise KeyError("Version no encontrada: {}".format(target))
    estado.update(
        {
            "estado": "autorizado",
            "version_autorizada": target,
            "authorized_by": user,
            "authorized_at": storage.now(),
        }
    )
    save_estado(estado, folder=folder)
    storage.append_audit(
        folder_obj, AUDIT_PATH, "authorize", user=user, detail=target
    )
    return estado


# ---------------------------------------------------------------------------
# V3: presentacion unificada, diapositivas planas, posiciones libres y tags
# ---------------------------------------------------------------------------

SLIDES_ELEMENT_TYPES = {"texto", "forma", "widget"}
SLIDES_WIDGET_TYPES = {"chart", "kpi", "table", "insights"}
SLIDES_THEME_KEYS = ("fondo", "superficie", "texto", "acento")
SLIDES_FORMAT_KEYS = ("decimales", "miles", "prefijo", "sufijo")
SLIDES_AUDIT_PATH = "/slides/audit.jsonl"


def _slides_theme(value: Any) -> Optional[Dict[str, str]]:
    if not isinstance(value, dict):
        return None
    result: Dict[str, str] = {}
    for key in SLIDES_THEME_KEYS:
        color = _hex(value.get(key), "tema." + key)
        if color:
            result[key] = color
    return result or None


def _slides_formato(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    result: Dict[str, Any] = {}
    if "decimales" in value:
        try:
            result["decimales"] = max(0, min(6, int(value.get("decimales"))))
        except (TypeError, ValueError):
            pass
    if "miles" in value:
        result["miles"] = bool(value.get("miles"))
    if "prefijo" in value:
        result["prefijo"] = str(value.get("prefijo") or "")[:12]
    if "sufijo" in value:
        result["sufijo"] = str(value.get("sufijo") or "")[:12]
    return result or None


def _hex(value: Any, label: str) -> Optional[str]:
    if value in (None, ""):
        return None
    text = str(value).strip().upper()
    if (
        len(text) != 7
        or not text.startswith("#")
        or any(char not in "0123456789ABCDEF" for char in text[1:])
    ):
        raise PresentationValidationError(
            "'{}' debe tener formato #RRGGBB.".format(label)
        )
    return text


def slides_deck_path() -> str:
    return config.SLIDES_DECK_POINTER


def slides_estado_path() -> str:
    return config.SLIDES_ESTADO_POINTER


def slides_config_path() -> str:
    return config.SLIDES_CONFIG_POINTER


def slides_version_path(name: str) -> str:
    return "{}/{}".format(config.SLIDES_VERSIONS_DIR, os.path.basename(str(name)))


def default_slides_deck() -> Dict[str, Any]:
    return {
        "deck_id": "main",
        "version": 0,
        "updated_by": None,
        "updated_at": None,
        "size": {"w": config.SLIDE_W_EMU, "h": config.SLIDE_H_EMU},
        "audiencias": [],
        "slides": [],
    }


SLIDES_AUDIENCE_MAX_LENGTH = 60


def _clean_slides_audiencias(value: Any, owner: str) -> List[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise PresentationValidationError(
            "Las audiencias de {} deben ser una lista.".format(owner)
        )
    result: List[str] = []
    for raw in value:
        tag = str(raw or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
        if tag and tag not in result:
            result.append(tag)
    return result


def _element_audiencias(
    element: Dict[str, Any], slide_tags: List[str]
) -> List[str]:
    if not isinstance(element, dict):
        return []
    if "audiencias" in element and element.get("audiencias") is not None:
        return _clean_slides_audiencias(element.get("audiencias"), "elemento")
    return list(slide_tags)


def _slide_uses_audiences(slide: Dict[str, Any]) -> List[str]:
    slide_tags = _clean_slides_audiencias(slide.get("tags"), "diapositiva")
    elements = [
        item for item in (slide.get("elementos") or []) if isinstance(item, dict)
    ]
    has_widgets = False
    has_non_widget = False
    result: List[str] = []

    def add(values) -> None:
        for tag in values:
            if tag and tag not in result:
                result.append(tag)

    for element in elements:
        tipo = str(element.get("tipo") or "").strip().lower()
        if tipo == "widget":
            has_widgets = True
        else:
            has_non_widget = True
    if not has_widgets or has_non_widget:
        add(slide_tags)
    for element in elements:
        if str(element.get("tipo") or "").strip().lower() != "widget":
            continue
        add(_element_audiencias(element, slide_tags))
    return result


def default_slides_estado() -> Dict[str, Any]:
    return {
        "estado": "borrador",
        "version_actual": None,
        "versiones": {},
        "version_autorizada": None,
        "versiones_autorizadas": {},
        "hash": None,
        "generated_at": None,
        "authorized_by": None,
        "authorized_at": None,
        "desactualizado": False,
        "auto_reason": None,
    }


def _normalize_slides_deck_config(value: Any) -> Dict[str, Any]:
    item = value if isinstance(value, dict) else {}
    auto = item.get("auto_publicar")
    if not isinstance(auto, bool):
        auto = bool(config.SLIDES_AUTO_PUBLISH_DEFAULT)
    return {
        "auto_publicar": auto,
        "updated_by": item.get("updated_by"),
        "updated_at": item.get("updated_at"),
    }


def load_slides_config(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    raw = storage.read_json(folder_obj, slides_config_path())
    result: Dict[str, Any] = {
        "version": config.SLIDES_CONFIG_VERSION,
        "decks": {},
    }
    if not isinstance(raw, dict):
        return result
    decks = raw.get("decks")
    if not isinstance(decks, dict):
        return result
    for deck_id, value in decks.items():
        clean = str(deck_id or "").strip()
        if not clean or not isinstance(value, dict):
            continue
        result["decks"][clean] = _normalize_slides_deck_config(value)
    return result


def slides_deck_config(
    deck_id: str = "main", folder=None
) -> Dict[str, Any]:
    clean = str(deck_id or "main").strip() or "main"
    data = load_slides_config(folder=folder)
    entry = _normalize_slides_deck_config(data["decks"].get(clean))
    result = {"deck_id": clean}
    result.update(entry)
    return result


def current_slides_deck_id(folder=None) -> str:
    deck = load_slides_deck(folder=folder)
    return str(deck.get("deck_id") or "main").strip() or "main"


def save_slides_deck_config(
    deck_id: str,
    payload: Any,
    user: Optional[str] = None,
    folder=None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise PresentationValidationError(
            "La configuración de la presentación debe ser un objeto."
        )
    auto = payload.get("auto_publicar")
    if not isinstance(auto, bool):
        raise PresentationValidationError(
            "'auto_publicar' debe ser verdadero o falso."
        )
    clean = str(deck_id or "main").strip() or "main"
    folder_obj = storage.get_folder(folder=folder)
    with storage.LOCK:
        data = load_slides_config(folder=folder)
        data["version"] = config.SLIDES_CONFIG_VERSION
        data["decks"][clean] = {
            "auto_publicar": auto,
            "updated_by": user,
            "updated_at": storage.now(),
        }
        storage.write_json(folder_obj, slides_config_path(), data)
    storage.append_audit(
        folder_obj,
        SLIDES_AUDIT_PATH,
        "slides_config",
        user=user,
        detail="{}:auto_publicar={}".format(clean, "true" if auto else "false"),
    )
    return slides_deck_config(clean, folder=folder)


def _slides_widget_map(folder=None) -> Dict[str, Dict[str, Any]]:
    from . import dashboards

    try:
        dashboard = dashboards.load_project_dashboard(folder=folder)
    except Exception:
        dashboard = {}
    result: Dict[str, Dict[str, Any]] = {}
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            widget_id = str(widget.get("id") or "").strip()
            if widget_id:
                result[widget_id] = widget
    return result


def _validate_slides_element(
    item: Any,
    position: int,
    size: Dict[str, int],
    seen: set,
    widget_map: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    if not isinstance(item, dict):
        raise PresentationValidationError(
            "El elemento {} no es un objeto.".format(position)
        )
    element_id = str(item.get("id") or "").strip()
    if not element_id:
        raise PresentationValidationError(
            "El elemento {} no tiene id.".format(position)
        )
    if element_id in seen:
        raise PresentationValidationError(
            "El id de elemento {} esta duplicado.".format(element_id)
        )
    seen.add(element_id)
    tipo = str(item.get("tipo") or "texto").strip().lower()
    if tipo not in SLIDES_ELEMENT_TYPES:
        raise PresentationValidationError(
            "El elemento {} tiene tipo invalido: {}".format(element_id, tipo)
        )
    x = _as_int(item.get("x", 0), "x")
    y = _as_int(item.get("y", 0), "y")
    w = _as_int(item.get("w", 1000000), "w", allow_zero=False)
    h = _as_int(item.get("h", 500000), "h", allow_zero=False)
    if x + w > size["w"] or y + h > size["h"]:
        raise PresentationValidationError(
            "El elemento {} excede el tamano de la diapositiva.".format(
                element_id
            )
        )
    normalized: Dict[str, Any] = {
        "id": element_id,
        "tipo": tipo,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "rot": _as_number(item.get("rot"), "rot"),
        "z": _as_int(item.get("z", position), "z"),
        "estilo": copy.deepcopy(item.get("estilo"))
        if isinstance(item.get("estilo"), dict)
        else {},
    }
    origen = str(item.get("origen_widget_id") or "").strip()[:120]
    if origen:
        normalized["origen_widget_id"] = origen
    formato = _slides_formato(item.get("formato"))
    if formato:
        normalized["formato"] = formato
    if tipo == "texto":
        normalized["texto"] = str(item.get("texto") or "")
    elif tipo == "forma":
        forma = str(item.get("forma") or "rect").strip().lower()
        if forma not in SHAPE_TYPES:
            raise PresentationValidationError(
                "El elemento {} tiene forma invalida: {}".format(
                    element_id, forma
                )
            )
        normalized["forma"] = forma
    elif tipo == "widget":
        widget_id = str(item.get("widget_id") or "").strip()
        if not widget_id:
            raise PresentationValidationError(
                "El elemento {} requiere 'widget_id'.".format(element_id)
            )
        widget = widget_map.get(widget_id)
        if not widget:
            raise PresentationValidationError(
                "El widget {} no existe en el Dashboard.".format(widget_id)
            )
        widget_tipo = str(widget.get("tipo") or "chart").strip().lower()
        if widget_tipo not in SLIDES_WIDGET_TYPES:
            raise PresentationValidationError(
                "El widget {} no es compatible con diapositivas.".format(
                    widget_id
                )
            )
        dataset = str(widget.get("dataset") or "").strip()
        if not dataset:
            raise PresentationValidationError(
                "El widget {} no tiene dataset.".format(widget_id)
            )
        normalized["widget_id"] = widget_id
        normalized["widget_tipo"] = widget_tipo
        normalized["dataset"] = dataset
        if "audiencias" in item and item.get("audiencias") is not None:
            normalized["audiencias"] = _clean_slides_audiencias(
                item.get("audiencias"), "elemento {}".format(element_id)
            )
    return normalized


def _validate_slides_slide(
    slide: Any,
    index: int,
    size: Dict[str, int],
    seen_slides: set,
    seen_elements: set,
    widget_map: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    if not isinstance(slide, dict):
        raise PresentationValidationError(
            "La diapositiva {} no es un objeto.".format(index)
        )
    slide_id = str(slide.get("id") or "s{}".format(index + 1)).strip()
    if slide_id in seen_slides:
        raise PresentationValidationError(
            "El id de diapositiva {} esta duplicado.".format(slide_id)
        )
    seen_slides.add(slide_id)
    raw_tags = slide.get("tags")
    tags: List[str] = []
    if raw_tags is not None:
        if not isinstance(raw_tags, list):
            raise PresentationValidationError(
                "Los tags de {} deben ser una lista.".format(slide_id)
            )
        for raw in raw_tags:
            tag = str(raw or "").strip()
            if tag and tag not in tags:
                tags.append(tag[:60])
    elementos = slide.get("elementos")
    if elementos is None:
        elementos = []
    if not isinstance(elementos, list):
        raise PresentationValidationError(
            "Los elementos de {} deben ser una lista.".format(slide_id)
        )
    elementos = [
        item
        for item in elementos
        if not (
            isinstance(item, dict)
            and str(item.get("tipo") or "texto").strip().lower() == "logo"
        )
    ]
    normalized_elementos = [
        _validate_slides_element(
            item, position, size, seen_elements, widget_map
        )
        for position, item in enumerate(elementos)
    ]
    raw_page = slide.get("page_id")
    page_id = str(raw_page).strip()[:80] if raw_page not in (None, "") else None
    result: Dict[str, Any] = {
        "id": slide_id,
        "nombre": str(slide.get("nombre") or "").strip()[:80],
        "page_id": page_id or None,
        "notas": str(slide.get("notas") or ""),
        "tags": tags,
        "fondo": _hex(slide.get("fondo"), "fondo") or "#FFFFFF",
        "elementos": normalized_elementos,
    }
    tema = _slides_theme(slide.get("tema"))
    if tema:
        result["tema"] = tema
    return result


def validate_slides_deck(
    payload: Any,
    folder=None,
    widget_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise PresentationValidationError(
            "El deck debe ser un objeto JSON."
        )
    size = _normalize_size(payload.get("size"))
    slides = payload.get("slides")
    if slides is None:
        slides = []
    if not isinstance(slides, list):
        raise PresentationValidationError(
            "Las diapositivas deben ser una lista."
        )
    widgets = widget_map if isinstance(widget_map, dict) else _slides_widget_map(folder)
    catalog = _clean_slides_audiencias(payload.get("audiencias"), "deck")
    catalog_set = set(catalog)
    seen_slides: set = set()
    seen_elements: set = set()
    normalized_slides = [
        _validate_slides_slide(
            slide, index, size, seen_slides, seen_elements, widgets
        )
        for index, slide in enumerate(slides)
    ]
    for slide in normalized_slides:
        for tag in slide.get("tags") or []:
            if tag not in catalog_set:
                raise PresentationValidationError(
                    "La diapositiva {} usa una audiencia desconocida: {}.".format(
                        slide.get("id"), tag
                    )
                )
        for element in slide.get("elementos") or []:
            if not isinstance(element, dict) or "audiencias" not in element:
                continue
            for tag in element.get("audiencias") or []:
                if tag not in catalog_set:
                    raise PresentationValidationError(
                        "El elemento {} usa una audiencia desconocida: {}.".format(
                            element.get("id"), tag
                        )
                    )
    result = copy.deepcopy(payload)
    result["deck_id"] = str(payload.get("deck_id") or "main").strip() or "main"
    result["size"] = size
    result["audiencias"] = catalog
    result["slides"] = normalized_slides
    result.pop("persisted", None)
    return result


def _legacy_audience_values(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    result: List[str] = []
    for item in raw:
        tag = str(item or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
        if tag and tag not in result:
            result.append(tag)
    return result


def _legacy_audience_sources(folder=None):
    folder_obj = storage.get_folder(folder=folder)
    catalog: List[str] = []
    widget_audiencias: Dict[str, List[str]] = {}

    def add_tag(value: Any) -> None:
        tag = str(value or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
        if tag and tag not in catalog:
            catalog.append(tag)

    dashboard = storage.read_json(folder_obj, dashboards.project_dashboard_path())
    if isinstance(dashboard, dict):
        for raw in dashboard.get("audiencias") or []:
            add_tag(raw)
        for page in dashboard.get("pages") or []:
            if not isinstance(page, dict):
                continue
            for widget in page.get("widgets") or []:
                if not isinstance(widget, dict):
                    continue
                values = _legacy_audience_values(widget.get("audiencias"))
                if not values:
                    continue
                widget_id = str(widget.get("id") or "").strip()
                if widget_id:
                    widget_audiencias[widget_id] = values
                for tag in values:
                    add_tag(tag)
    estado = storage.read_json(folder_obj, slides_estado_path())
    versions = (
        estado.get("versiones_autorizadas") if isinstance(estado, dict) else {}
    )
    if isinstance(versions, dict):
        for key in versions.keys():
            tag = str(key or "").strip()
            if tag and tag != "general":
                add_tag(tag)
    correos = storage.read_json(folder_obj, config.CORREOS_POINTER)
    if isinstance(correos, dict) and isinstance(correos.get("audiencias"), dict):
        for key in correos.get("audiencias").keys():
            tag = str(key or "").strip()
            if tag and tag != "general":
                add_tag(tag)
    return catalog, widget_audiencias


def ensure_legacy_audiences_migrated(
    folder=None,
) -> Optional[Dict[str, Any]]:
    folder_obj = storage.get_folder(folder=folder)
    raw = storage.read_json(folder_obj, slides_deck_path())
    if isinstance(raw, dict) and isinstance(raw.get("slides"), list):
        if "audiencias" in raw:
            return raw
        legacy_catalog, widget_audiencias = _legacy_audience_sources(folder)
        migrated = copy.deepcopy(raw)
        catalog: List[str] = []

        def add_tag(value: Any) -> None:
            tag = str(value or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
            if tag and tag not in catalog:
                catalog.append(tag)

        for tag in legacy_catalog:
            add_tag(tag)
        for slide in migrated.get("slides") or []:
            if not isinstance(slide, dict):
                continue
            slide_tags = _legacy_audience_values(slide.get("tags"))
            if isinstance(slide.get("tags"), list):
                slide["tags"] = slide_tags
            for tag in slide_tags:
                add_tag(tag)
            elements = slide.get("elementos")
            if not isinstance(elements, list):
                continue
            for element in elements:
                if not isinstance(element, dict):
                    continue
                tipo = str(element.get("tipo") or "").strip().lower()
                if tipo != "widget":
                    continue
                existing = element.get("audiencias")
                if isinstance(existing, list):
                    existing_values = _legacy_audience_values(existing)
                    element["audiencias"] = existing_values
                    for tag in existing_values:
                        add_tag(tag)
                    continue
                if existing is not None:
                    element.pop("audiencias", None)
                widget_id = str(element.get("widget_id") or "").strip()
                legacy_values = widget_audiencias.get(widget_id) or []
                if not legacy_values:
                    continue
                combined: List[str] = []
                for tag in slide_tags + legacy_values:
                    if tag and tag not in combined:
                        combined.append(tag)
                element["audiencias"] = combined
                for tag in combined:
                    add_tag(tag)
        migrated["audiencias"] = catalog
        with storage.LOCK:
            storage.write_json(folder_obj, slides_deck_path(), migrated)
        storage.append_audit(
            folder_obj,
            SLIDES_AUDIT_PATH,
            "migrate_audiences",
            detail="dashboard->slides:{}".format(len(catalog)),
        )
        return migrated
    if isinstance(raw, dict):
        return None
    legacy_catalog, widget_audiencias = _legacy_audience_sources(folder)
    if not legacy_catalog and not widget_audiencias:
        return None
    seed = default_slides_deck()
    seed["audiencias"] = legacy_catalog
    with storage.LOCK:
        storage.write_json(folder_obj, slides_deck_path(), seed)
    storage.append_audit(
        folder_obj,
        SLIDES_AUDIT_PATH,
        "migrate_audiences",
        detail="dashboard->slides:{}".format(len(legacy_catalog)),
    )
    return seed


def load_slides_deck(folder=None) -> Dict[str, Any]:
    data = ensure_legacy_audiences_migrated(folder=folder)
    if data is None:
        folder_obj = storage.get_folder(folder=folder)
        data = storage.read_json(folder_obj, slides_deck_path())
    if isinstance(data, dict) and isinstance(data.get("slides"), list):
        for slide in data["slides"]:
            if not isinstance(slide, dict) or not isinstance(slide.get("elementos"), list):
                continue
            slide["elementos"] = [
                item
                for item in slide["elementos"]
                if not (
                    isinstance(item, dict)
                    and str(item.get("tipo") or "texto").strip().lower() == "logo"
                )
            ]
        data["persisted"] = True
        return data
    seed = default_slides_deck()
    seed["persisted"] = False
    return seed


def _prune_slides_versions(
    deck: Dict[str, Any], user: Optional[str] = None, folder=None
) -> List[str]:
    """Retira del estado las versiones sin audiencia vigente en el deck.

    Con el deck vacío se retiran todas, incluida la general. Los archivos
    .pptx generados se conservan.
    """
    folder_obj = storage.get_folder(folder=folder)
    with storage.LOCK:
        estado = storage.read_json(folder_obj, slides_estado_path())
        if not isinstance(estado, dict):
            return []
        allowed = set()
        if deck.get("slides"):
            allowed = {"general"} | set(deck.get("audiencias") or [])
        removed = set()
        for key in ("versiones", "versiones_autorizadas"):
            versions = estado.get(key)
            if not isinstance(versions, dict):
                continue
            removed.update(tag for tag in versions if tag not in allowed)
            estado[key] = {
                tag: name for tag, name in versions.items() if tag in allowed
            }
        if not removed:
            return []
        if not allowed:
            estado = default_slides_estado()
        save_slides_estado(estado, folder=folder)
    result = sorted(removed)
    storage.append_audit(
        folder_obj,
        SLIDES_AUDIT_PATH,
        "slides_versions_pruned",
        user=user,
        detail=",".join(result),
    )
    return result


def save_slides_deck(
    payload: Any,
    user: Optional[str] = None,
    folder=None,
    widget_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    current = ensure_legacy_audiences_migrated(folder=folder)
    if isinstance(payload, dict) and "audiencias" not in payload:
        payload = copy.deepcopy(payload)
        catalog: List[str] = []
        if isinstance(current, dict):
            catalog = list(current.get("audiencias") or [])
        for slide in payload.get("slides") or []:
            if not isinstance(slide, dict):
                continue
            for tag in _legacy_audience_values(slide.get("tags")):
                if tag not in catalog:
                    catalog.append(tag)
            for element in slide.get("elementos") or []:
                if not isinstance(element, dict):
                    continue
                if str(element.get("tipo") or "").strip().lower() != "widget":
                    continue
                for tag in _legacy_audience_values(element.get("audiencias")):
                    if tag not in catalog:
                        catalog.append(tag)
        payload["audiencias"] = catalog
    normalized = validate_slides_deck(payload, folder=folder, widget_map=widget_map)
    folder_obj = storage.get_folder(folder=folder)
    previous = storage.read_json(folder_obj, slides_deck_path()) or {}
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
    storage.write_json(folder_obj, slides_deck_path(), normalized)
    storage.append_audit(
        folder_obj,
        SLIDES_AUDIT_PATH,
        "slides_deck",
        user=user,
        detail="version={}".format(version),
    )
    _prune_slides_versions(normalized, user=user, folder=folder)
    normalized["persisted"] = True
    return normalized


def _slides_dataset_ids(
    deck: Dict[str, Any], folder=None
) -> List[str]:
    widgets = _slides_widget_map(folder=folder)
    result: List[str] = []
    for slide in deck.get("slides") or []:
        if not isinstance(slide, dict):
            continue
        for element in slide.get("elementos") or []:
            if not isinstance(element, dict):
                continue
            if str(element.get("tipo") or "").strip().lower() != "widget":
                continue
            widget_id = str(element.get("widget_id") or "").strip()
            widget = widgets.get(widget_id) if widget_id else None
            dataset = str(
                (widget or {}).get("dataset")
                or element.get("dataset")
                or ""
            ).strip()
            if dataset and dataset not in result:
                result.append(dataset)
    return result


def slides_source_hash(
    deck: Optional[Dict[str, Any]] = None, folder=None
) -> str:
    if not isinstance(deck, dict):
        deck = load_slides_deck(folder=folder)
    from . import dashboards

    folder_obj = storage.get_folder(folder=folder)
    parts = ["slides:{}".format(deck.get("version") or 0)]
    data = storage.read_json(folder_obj, dashboards.project_dashboard_path()) or {}
    parts.append(
        "dashboard:{}:{}".format(data.get("version"), data.get("updated_at"))
    )
    dataset_ids = _slides_dataset_ids(deck, folder=folder)
    if dataset_ids:
        parts.append(
            "datasets:{}".format(
                _terminal_versions_fingerprint(dataset_ids, folder=folder)
            )
        )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def load_slides_estado(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, slides_estado_path()) or {}
    estado = default_slides_estado()
    if isinstance(data, dict):
        estado.update(data)
    if estado.get("hash") and estado.get("versiones"):
        try:
            estado["desactualizado"] = estado.get("hash") != slides_source_hash(
                folder=folder
            )
        except Exception:
            estado["desactualizado"] = False
    return estado


def save_slides_estado(estado: Dict[str, Any], folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    storage.write_json(folder_obj, slides_estado_path(), estado)
    return estado


def _slides_slug(text: str) -> str:
    import re

    value = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "").strip()).strip("_")
    return (value or "tag")[:40].lower()


def _save_slides_version(data: bytes, label: str, folder=None) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    name = "{}_{}.pptx".format(stamp, _slides_slug(label))
    folder_obj = storage.get_folder(folder=folder)
    storage.write_bytes(folder_obj, slides_version_path(name), data)
    return name


def list_slides_versions(folder=None) -> List[str]:
    folder_obj = storage.get_folder(folder=folder)
    try:
        paths = folder_obj.list_paths()
    except Exception:
        return []
    prefix = config.SLIDES_VERSIONS_DIR.rstrip("/") + "/"
    result = []
    for path in paths:
        normalized = str(path).replace("\\", "/")
        if not normalized.startswith(prefix):
            continue
        name = normalized[len(prefix):]
        if "/" in name or not name.lower().endswith(".pptx"):
            continue
        result.append(name)
    return sorted(result)


def read_slides_version(name: str, folder=None) -> bytes:
    safe = os.path.basename(str(name))
    if not safe or not safe.lower().endswith(".pptx"):
        raise PresentationValidationError("Version de PPT invalida.")
    folder_obj = storage.get_folder(folder=folder)
    if not storage.exists(folder_obj, slides_version_path(safe)):
        raise KeyError("Version no encontrada: {}".format(safe))
    return storage.read_bytes(folder_obj, slides_version_path(safe))


def slides_tags(deck: Dict[str, Any], folder=None) -> List[str]:
    tags: List[str] = []
    for slide in deck.get("slides") or []:
        if not isinstance(slide, dict):
            continue
        for tag in _slide_uses_audiences(slide):
            if tag not in tags:
                tags.append(tag)
    return tags


def strip_audience_refs(deck: Dict[str, Any], tags) -> int:
    removed = set()
    for tag in tags or []:
        text = str(tag or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
        if text:
            removed.add(text)
    if not removed or not isinstance(deck, dict):
        return 0
    changed = 0
    for slide in deck.get("slides") or []:
        if not isinstance(slide, dict):
            continue
        raw = slide.get("tags")
        if isinstance(raw, list):
            next_tags: List[str] = []
            for tag in raw:
                text = str(tag or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
                if not text:
                    continue
                if text in removed:
                    changed += 1
                    continue
                if text not in next_tags:
                    next_tags.append(text)
            if next_tags != raw:
                slide["tags"] = next_tags
        for element in slide.get("elementos") or []:
            if not isinstance(element, dict):
                continue
            if str(element.get("tipo") or "").strip().lower() != "widget":
                continue
            if "audiencias" not in element or not isinstance(
                element.get("audiencias"), list
            ):
                continue
            raw_audiencias = element.get("audiencias")
            next_audiencias: List[str] = []
            for tag in raw_audiencias:
                text = str(tag or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
                if not text:
                    continue
                if text in removed:
                    changed += 1
                    continue
                if text not in next_audiencias:
                    next_audiencias.append(text)
            if next_audiencias != raw_audiencias:
                if next_audiencias:
                    element["audiencias"] = next_audiencias
                else:
                    element.pop("audiencias", None)
    return changed


def remove_slide_tags(tags, user: Optional[str] = None, folder=None) -> int:
    removed = set()
    for tag in tags or []:
        text = str(tag or "").strip()[:SLIDES_AUDIENCE_MAX_LENGTH]
        if text:
            removed.add(text)
    if not removed:
        return 0
    deck = load_slides_deck(folder=folder)
    if not deck.get("persisted"):
        return 0
    changed = strip_audience_refs(deck, removed)
    catalog = _legacy_audience_values(deck.get("audiencias"))
    next_catalog = [tag for tag in catalog if tag not in removed]
    if next_catalog != catalog:
        deck["audiencias"] = next_catalog
    if not changed:
        return 0
    save_slides_deck(deck, user=user, folder=folder)
    return changed


def generate_slides(user: Optional[str] = None, folder=None) -> Dict[str, Any]:
    deck = load_slides_deck(folder=folder)
    slides = deck.get("slides") or []
    if not slides:
        raise PresentationValidationError(
            "Agrega al menos una diapositiva antes de generar."
        )
    deck = validate_slides_deck(deck, folder=folder)
    general = build_slides_pptx(deck, tags=None, folder=folder)
    general_name = _save_slides_version(general, "general", folder=folder)
    tags = slides_tags(deck, folder=folder)
    versions = {"general": general_name}
    sizes = {"general": len(general)}
    for tag in tags:
        data = build_slides_pptx(deck, tags={tag}, folder=folder)
        name = _save_slides_version(data, tag, folder=folder)
        versions[tag] = name
        sizes[tag] = len(data)
    estado = load_slides_estado(folder=folder)
    estado.update(
        {
            "estado": "generado",
            "version_actual": general_name,
            "versiones": versions,
            "version_autorizada": None,
            "versiones_autorizadas": {},
            "hash": slides_source_hash(deck, folder=folder),
            "generated_at": storage.now(),
            "authorized_by": None,
            "authorized_at": None,
            "desactualizado": False,
            "auto_reason": None,
        }
    )
    save_slides_estado(estado, folder=folder)
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(
        folder_obj, SLIDES_AUDIT_PATH, "slides_generate", user=user, detail=general_name
    )
    return {
        "version": general_name,
        "versiones": versions,
        "estado": estado,
        "size": len(general),
        "sizes": sizes,
    }


def authorize_slides(user: Optional[str] = None, folder=None) -> Dict[str, Any]:
    estado = load_slides_estado(folder=folder)
    versions = estado.get("versiones") or {}
    if not isinstance(versions, dict) or not versions:
        raise PresentationValidationError(
            "Genera la presentacion antes de autorizar."
        )
    folder_obj = storage.get_folder(folder=folder)
    for name in versions.values():
        if not storage.exists(folder_obj, slides_version_path(name)):
            raise KeyError("Version no encontrada: {}".format(name))
    estado.update(
        {
            "estado": "autorizado",
            "versiones_autorizadas": dict(versions),
            "version_autorizada": versions.get("general"),
            "authorized_by": user,
            "authorized_at": storage.now(),
            "auto_reason": None,
        }
    )
    save_slides_estado(estado, folder=folder)
    storage.append_audit(
        folder_obj,
        SLIDES_AUDIT_PATH,
        "slides_authorize",
        user=user,
        detail=",".join(versions.keys()),
    )
    return estado


def _auto_slides_actor(user: Optional[str]) -> str:
    clean = str(user or "").strip()
    return "auto:{}".format(clean) if clean else "auto"


def _ensure_slides_datasets_ready(
    deck: Dict[str, Any], folder=None
) -> None:
    for rid in _slides_dataset_ids(deck, folder=folder):
        try:
            analytics.terminal_version(rid, folder=folder)
        except Exception as exc:
            raise PresentationValidationError(
                "El reporte {} no tiene datos listos para generar la "
                "presentación.".format(rid)
            ) from exc


def sync_slides_if_auto(
    user: Optional[str] = None,
    reason: str = "",
    folder=None,
) -> Dict[str, Any]:
    """Genera y autoriza la presentación si el deck tiene publicación automática."""
    folder_obj = storage.get_folder(folder=folder)
    with storage.LOCK:
        deck = load_slides_deck(folder=folder)
        deck_id = str(deck.get("deck_id") or "main").strip() or "main"
        conf = slides_deck_config(deck_id, folder=folder)
        if not conf.get("auto_publicar"):
            return {"action": "disabled", "deck_id": deck_id}
        if not (deck.get("slides") or []):
            return {
                "action": "no_slides",
                "deck_id": deck_id,
                "estado": load_slides_estado(folder=folder),
            }
        try:
            _ensure_slides_datasets_ready(deck, folder=folder)
            normalized = validate_slides_deck(deck, folder=folder)
            current_hash = slides_source_hash(normalized, folder=folder)
            estado = load_slides_estado(folder=folder)
            authorized = (
                estado.get("versiones_autorizadas")
                if isinstance(estado.get("versiones_autorizadas"), dict)
                else {}
            )
            labels = {"general"} | set(
                slides_tags(normalized, folder=folder)
            )
            current = (
                estado.get("hash") == current_hash
                and not estado.get("desactualizado")
                and bool(authorized)
                and all(
                    authorized.get(label)
                    and storage.exists(
                        folder_obj,
                        slides_version_path(authorized[label]),
                    )
                    for label in labels
                )
            )
            if current:
                return {
                    "action": "noop",
                    "deck_id": deck_id,
                    "estado": estado,
                }
            general = build_slides_pptx(
                normalized, tags=None, folder=folder
            )
            general_name = _save_slides_version(
                general, "general", folder=folder
            )
            versions: Dict[str, str] = {"general": general_name}
            sizes: Dict[str, int] = {"general": len(general)}
            for tag in sorted(labels - {"general"}):
                data = build_slides_pptx(
                    normalized, tags={tag}, folder=folder
                )
                versions[tag] = _save_slides_version(
                    data, tag, folder=folder
                )
                sizes[tag] = len(data)
            stamp = storage.now()
            actor = _auto_slides_actor(user)
            estado = load_slides_estado(folder=folder)
            estado.update(
                {
                    "estado": "autorizado",
                    "version_actual": general_name,
                    "versiones": dict(versions),
                    "version_autorizada": general_name,
                    "versiones_autorizadas": dict(versions),
                    "hash": current_hash,
                    "generated_at": stamp,
                    "authorized_by": actor,
                    "authorized_at": stamp,
                    "desactualizado": False,
                    "auto_reason": reason or None,
                }
            )
            save_slides_estado(estado, folder=folder)
            storage.append_audit(
                folder_obj,
                SLIDES_AUDIT_PATH,
                "slides_auto_generate",
                user=user or "auto",
                detail=general_name,
                reason=reason or "",
            )
            storage.append_audit(
                folder_obj,
                SLIDES_AUDIT_PATH,
                "slides_auto_authorize",
                user=user or "auto",
                detail=",".join(sorted(versions.keys())),
                reason=reason or "",
            )
            return {
                "action": "generated",
                "deck_id": deck_id,
                "estado": estado,
                "versiones": versions,
                "sizes": sizes,
            }
        except Exception as exc:
            storage.append_audit(
                folder_obj,
                SLIDES_AUDIT_PATH,
                "slides_auto_error",
                user=user or "auto",
                detail=str(exc),
                reason=reason or "",
            )
            if isinstance(exc, PresentationValidationError):
                raise
            raise PresentationValidationError(
                "No se pudo generar la presentación automática: {}".format(
                    exc
                )
            ) from exc


DEFAULT_FONT = "Segoe UI"
DEFAULT_TEXT_COLOR = "#1B2B30"
MUTED_COLOR = "#5F7A83"
TABLE_MAX_ROWS = 10
TABLE_MAX_COLUMNS = 6

EXCEL_MAX_ROWS = 100000
EXCEL_HEADER_COLOR = "002A34"
EXCEL_ACCENT_COLOR = "E1251B"


def _rgb(value: Any, fallback: str = DEFAULT_TEXT_COLOR) -> RGBColor:
    text = str(value or fallback).strip().lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        return RGBColor.from_string(text.upper())
    except (TypeError, ValueError):
        return RGBColor.from_string(str(fallback).lstrip("#").upper())


def _align(value: Any):
    text = str(value or "left").strip().lower()
    if text in ("center", "centro"):
        return PP_ALIGN.CENTER
    if text in ("right", "derecha"):
        return PP_ALIGN.RIGHT
    return PP_ALIGN.LEFT


def _slide_size(deck: Dict[str, Any]) -> Tuple[int, int]:
    size = deck.get("size") if isinstance(deck.get("size"), dict) else {}
    try:
        width = int(size.get("w") or config.SLIDE_W_EMU)
        height = int(size.get("h") or config.SLIDE_H_EMU)
    except (TypeError, ValueError):
        width, height = config.SLIDE_W_EMU, config.SLIDE_H_EMU
    return max(1, width), max(1, height)


def _new_presentation(deck: Dict[str, Any]):
    prs = Presentation()
    width, height = _slide_size(deck)
    prs.slide_width = Emu(width)
    prs.slide_height = Emu(height)
    return prs, prs.slide_layouts[6]


def _set_background(slide, color: str) -> None:
    try:
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(color, fallback="#FFFFFF")
    except Exception:
        pass


def _apply_rotation(shape, element: Dict[str, Any]) -> None:
    try:
        rotation = float(element.get("rot") or 0)
    except (TypeError, ValueError):
        rotation = 0.0
    if rotation:
        try:
            shape.rotation = rotation
        except Exception:
            pass


EMU_PER_PX = 9525


def _valid_hex(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if len(text) == 7 and text.startswith("#"):
        try:
            int(text[1:], 16)
            return text.upper()
        except ValueError:
            return None
    return None


def _clamp_number(
    value: Any, default: float = 0.0, minimum: float = 0.0, maximum: float = 100.0
) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float(default)
    return max(minimum, min(maximum, number))


def _hex_luminance(value: Any) -> Optional[float]:
    color = _valid_hex(value)
    if not color:
        return None
    rgb = [int(color[index : index + 2], 16) / 255.0 for index in (1, 3, 5)]

    def _channel(channel: float) -> float:
        return (
            channel / 12.92
            if channel <= 0.03928
            else ((channel + 0.055) / 1.055) ** 2.4
        )

    red, green, blue = (_channel(item) for item in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _is_dark_background(value: Any, default: bool = False) -> bool:
    luminance = _hex_luminance(value)
    if luminance is None:
        return default
    return luminance < 0.4


def _mix_hex(primary: Any, secondary: Any, weight: float) -> str:
    first = _valid_hex(primary) or "#FFFFFF"
    second = _valid_hex(secondary) or "#001114"
    ratio = max(0.0, min(1.0, float(weight)))
    result = []
    for index in (1, 3, 5):
        a = int(first[index : index + 2], 16)
        b = int(second[index : index + 2], 16)
        result.append(int(round(a * ratio + b * (1.0 - ratio))))
    return "#" + "".join("{:02X}".format(item) for item in result)


def _theme_palette(theme: Any, dark: bool) -> Dict[str, str]:
    data = theme if isinstance(theme, dict) else {}
    fondo = _valid_hex(data.get("fondo")) or ("#001114" if dark else "#FFFFFF")
    superficie = _valid_hex(data.get("superficie")) or (
        "#04191F" if dark else "#FFFFFF"
    )
    texto = _valid_hex(data.get("texto")) or (
        "#FFFFFF" if dark else DEFAULT_TEXT_COLOR
    )
    acento = _valid_hex(data.get("acento")) or "#E1251B"
    return {
        "fondo": fondo,
        "superficie": superficie,
        "texto": texto,
        "acento": acento,
        "muted": _mix_hex(texto, fondo, 0.68),
    }


def _card_style(estilo: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], float, float, float]:
    background = estilo.get("background")
    if isinstance(background, str) and background.strip().lower() == "transparent":
        background = None
    background = _valid_hex(background)
    border = estilo.get("border") if isinstance(estilo.get("border"), dict) else {}
    border_color = _valid_hex(border.get("color"))
    border_width = _clamp_number(border.get("width"), 0, 0, 12)
    radius = _clamp_number(border.get("radius"), 0, 0, 48)
    padding = _clamp_number(estilo.get("padding"), 0, 0, 64)
    return background, border_color, border_width, radius, padding


def _add_card(slide, element: Dict[str, Any], estilo: Dict[str, Any]):
    background, border_color, border_width, radius, _padding = _card_style(estilo)
    if not background and not (border_color and border_width > 0):
        return None
    shape_type = (
        MSO_SHAPE.ROUNDED_RECTANGLE if radius > 0 else MSO_SHAPE.RECTANGLE
    )
    shape = slide.shapes.add_shape(
        shape_type,
        Emu(int(element.get("x") or 0)),
        Emu(int(element.get("y") or 0)),
        Emu(max(1, int(element.get("w") or 1))),
        Emu(max(1, int(element.get("h") or 1))),
    )
    try:
        if background:
            shape.fill.solid()
            shape.fill.fore_color.rgb = _rgb(background)
        else:
            shape.fill.background()
    except Exception:
        pass
    try:
        if border_color and border_width > 0:
            shape.line.color.rgb = _rgb(border_color)
            shape.line.width = Pt(max(0.5, border_width * 0.75))
        else:
            shape.line.fill.background()
    except Exception:
        pass
    try:
        shape.shadow.inherit = False
    except Exception:
        pass
    _apply_rotation(shape, element)
    return shape


def _inset_element(element: Dict[str, Any], padding_px: float) -> Dict[str, Any]:
    if padding_px <= 0:
        return element
    pad = int(round(padding_px * EMU_PER_PX))
    result = dict(element)
    width = int(result.get("w") or 1)
    height = int(result.get("h") or 1)
    pad_x = min(pad, max(0, (width - 1) // 2))
    pad_y = min(pad, max(0, (height - 1) // 2))
    result["x"] = int(result.get("x") or 0) + pad_x
    result["y"] = int(result.get("y") or 0) + pad_y
    result["w"] = max(1, width - pad_x * 2)
    result["h"] = max(1, height - pad_y * 2)
    return result


def _format_numeric(value: Any, formato: Any = None) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    data = formato if isinstance(formato, dict) else {}
    decimals = data.get("decimales")
    try:
        places = (
            int(decimals)
            if decimals is not None
            else (0 if float(value).is_integer() else 2)
        )
    except (TypeError, ValueError):
        places = 0 if float(value).is_integer() else 2
    places = max(0, min(6, places))
    numeric = float(value)
    if data.get("miles") is not False:
        text = "{:,.{}f}".format(numeric, places)
    else:
        text = "{:.{}f}".format(numeric, places)
    return "{}{}{}".format(
        data.get("prefijo") or "", text, data.get("sufijo") or ""
    )


def _add_text(
    slide,
    left: int,
    top: int,
    width: int,
    height: int,
    text: str,
    size: float = 18,
    color: str = DEFAULT_TEXT_COLOR,
    bold: bool = False,
    align=None,
    anchor=None,
    font: str = DEFAULT_FONT,
):
    box = slide.shapes.add_textbox(Emu(left), Emu(top), Emu(width), Emu(height))
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = Emu(27432)
    frame.margin_right = Emu(27432)
    frame.margin_top = Emu(9144)
    frame.margin_bottom = Emu(9144)
    lines = str(text or "").split("\n")
    frame.text = lines[0] if lines else ""
    for extra in lines[1:]:
        paragraph = frame.add_paragraph()
        paragraph.text = extra
    for paragraph in frame.paragraphs:
        paragraph.alignment = align or PP_ALIGN.LEFT
        for run in paragraph.runs:
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.name = font
            run.font.color.rgb = _rgb(color, fallback="#1B2B30")
    if anchor is not None:
        frame.vertical_anchor = anchor
    return box


def _placeholder(slide, element: Dict[str, Any], message: str) -> None:
    _add_text(
        slide,
        int(element.get("x") or 0),
        int(element.get("y") or 0),
        int(element.get("w") or config.SLIDE_W_EMU // 2),
        int(element.get("h") or 600000),
        message,
        size=12,
        color=MUTED_COLOR,
    )


def _frame_for(rid: Optional[str], folder=None):
    if not rid:
        return None
    try:
        frame = analytics.load_terminal_frame(rid, folder=folder)
    except Exception:
        return None
    try:
        dashboard = dashboards.load_dashboard(rid, folder=folder)
        fields = dashboard.get("derived_fields")
        if isinstance(fields, list) and fields:
            frame = analytics.apply_derived_fields(frame, fields)
    except Exception:
        pass
    return frame


def _resolve_widget(
    rid: Optional[str], widget_id: Optional[str], folder=None
) -> Optional[Dict[str, Any]]:
    if not rid or not widget_id:
        return None
    try:
        dashboard = dashboards.load_dashboard(rid, folder=folder)
    except Exception:
        return None
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if isinstance(widget, dict) and widget.get("id") == widget_id:
                return widget
    return None


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    try:
        items = list(value)
    except TypeError:
        items = [value]
    result = []
    for item in items:
        if hasattr(item, "item"):
            try:
                item = item.item()
            except Exception:
                pass
        result.append(item)
    return result


def _extract_categories(
    figure: Dict[str, Any], horizontal: bool
) -> Tuple[List[Any], List[Dict[str, Any]]]:
    traces = [
        trace
        for trace in (figure.get("data") or [])
        if isinstance(trace, dict)
    ]
    categories: List[Any] = []
    series: List[Dict[str, Any]] = []
    for trace in traces:
        if horizontal:
            cats = _as_list(trace.get("y"))
            values = _as_list(trace.get("x"))
        else:
            cats = _as_list(trace.get("x"))
            values = _as_list(trace.get("y"))
        if not categories:
            categories = cats
        series.append(
            {
                "name": str(
                    trace.get("name") or "Serie {}".format(len(series) + 1)
                ),
                "values": values,
            }
        )
    return categories, series


def _native_chart_type(tipo: str, horizontal: bool):
    if tipo == "bar":
        return XL_CHART_TYPE.BAR_CLUSTERED if horizontal else XL_CHART_TYPE.COLUMN_CLUSTERED
    if tipo == "bar_stacked":
        return XL_CHART_TYPE.BAR_STACKED if horizontal else XL_CHART_TYPE.COLUMN_STACKED
    if tipo == "bar_100":
        return (
            XL_CHART_TYPE.BAR_STACKED_100
            if horizontal
            else XL_CHART_TYPE.COLUMN_STACKED_100
        )
    if tipo == "bar_horizontal":
        return XL_CHART_TYPE.BAR_CLUSTERED
    if tipo == "line":
        return XL_CHART_TYPE.LINE
    if tipo == "area":
        return XL_CHART_TYPE.AREA
    if tipo == "pie":
        return XL_CHART_TYPE.PIE
    if tipo == "doughnut":
        return XL_CHART_TYPE.DOUGHNUT
    return None


def _add_table(
    slide,
    element: Dict[str, Any],
    headers: List[str],
    rows: List[List[Any]],
    dark: bool = False,
    formato: Any = None,
):
    headers = [str(header) for header in headers][:TABLE_MAX_COLUMNS]
    rows = rows[:TABLE_MAX_ROWS]
    if not headers or not rows:
        _placeholder(slide, element, "Sin datos para la tabla.")
        return
    row_count = len(rows) + 1
    col_count = len(headers)
    shape = slide.shapes.add_table(
        row_count,
        col_count,
        Emu(int(element["x"])),
        Emu(int(element["y"])),
        Emu(int(element["w"])),
        Emu(int(element["h"])),
    )
    table = shape.table
    text_color = "#FFFFFF" if dark else DEFAULT_TEXT_COLOR
    for column, header in enumerate(headers):
        cell = table.cell(0, column)
        cell.text = header
        for paragraph in cell.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(10)
                run.font.bold = True
                run.font.name = DEFAULT_FONT
                run.font.color.rgb = _rgb(text_color)
    for row_index, row in enumerate(rows, start=1):
        for column in range(col_count):
            value = row[column] if column < len(row) else ""
            cell = table.cell(row_index, column)
            cell.text = _format_numeric(value, formato) if formato else (
                "" if value is None else str(value)
            )
            for paragraph in cell.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(9)
                    run.font.name = DEFAULT_FONT
                    run.font.color.rgb = _rgb(text_color)


def _render_chart_spec(
    slide, element, spec, frame, dark: bool = False, theme: Any = None
) -> None:
    if frame is None:
        _placeholder(slide, element, "Datos del reporte no disponibles.")
        return

    spec = spec if isinstance(spec, dict) else {}
    frame, spec = charts.prepare_frame(frame, spec)
    tipo = str(spec.get("tipo") or spec.get("chart") or "bar").strip().lower()
    if tipo == "pivot":
        try:
            payload = charts.build_pivot(frame, spec)
        except Exception as exc:  # noqa: BLE001
            _placeholder(
                slide, element, "No se pudo generar la matriz: {}".format(exc)
            )
            return
        rows = payload.get("rows") or []
        if not rows:
            _placeholder(slide, element, "Sin datos para la matriz.")
            return
        headers = list(rows[0].keys())[:TABLE_MAX_COLUMNS]
        matrix = [
            [record.get(header) for header in headers] for record in rows
        ]
        _add_table(slide, element, headers, matrix, dark=dark)
        return

    try:
        figure = charts.build_figure(frame, spec).to_plotly_json()
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudo generar la grafica: {}".format(exc))
        return

    horizontal = tipo == "bar_horizontal"
    chart_type = _native_chart_type(tipo, horizontal)

    if tipo in ("pie", "doughnut") and chart_type is not None:
        traces = [
            trace
            for trace in (figure.get("data") or [])
            if isinstance(trace, dict)
        ]
        if not traces:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        labels = _as_list(traces[0].get("labels"))
        values = _as_list(traces[0].get("values"))
        if not labels or not values:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        from pptx.chart.data import CategoryChartData

        data = CategoryChartData()
        data.categories = labels
        data.add_series(str(traces[0].get("name") or "Serie"), values)
        _insert_chart(
            slide,
            element,
            chart_type,
            data,
            spec,
            show_legend=True,
            dark=dark,
            theme=theme,
        )
        return

    if chart_type is not None:
        categories, series = _extract_categories(figure, horizontal)
        if not categories or not series:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        length = min([len(categories)] + [len(item["values"]) for item in series])
        if length <= 0:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        from pptx.chart.data import CategoryChartData

        data = CategoryChartData()
        data.categories = categories[:length]
        for item in series:
            data.add_series(item["name"], item["values"][:length])
        _insert_chart(
            slide,
            element,
            chart_type,
            data,
            spec,
            show_legend=len(series) > 1,
            dark=dark,
            theme=theme,
        )
        return

    categories, series = _extract_categories(figure, horizontal)
    if not categories or not series:
        _placeholder(slide, element, "Vista no soportada en PPT.")
        return
    headers = [spec.get("x") or "Categoria"] + [item["name"] for item in series]
    rows = []
    for index, category in enumerate(categories[:TABLE_MAX_ROWS]):
        line = [category]
        for item in series:
            line.append(item["values"][index] if index < len(item["values"]) else "")
        rows.append(line)
    _add_table(slide, element, headers, rows, dark=dark)


def _add_chart_element(slide, element, rid, deck, folder) -> None:
    widget = _resolve_widget(rid, element.get("widget_id"), folder=folder)
    if not widget:
        _placeholder(slide, element, "Referencia de grafica no disponible.")
        return
    spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
    frame = _frame_for(rid, folder=folder)
    _render_chart_spec(slide, element, spec, frame)


def _insert_chart(
    slide,
    element,
    chart_type,
    data,
    spec,
    show_legend: bool,
    dark: bool = False,
    theme: Any = None,
) -> None:
    frame = slide.shapes.add_chart(
        chart_type,
        Emu(int(element["x"])),
        Emu(int(element["y"])),
        Emu(int(element["w"])),
        Emu(int(element["h"])),
        data,
    )
    chart = frame.chart
    palette = _theme_palette(theme, dark)
    title = spec.get("titulo") or spec.get("title")
    if title:
        chart.has_title = True
        chart.chart_title.text_frame.text = str(title)
    chart.font.size = Pt(10)
    chart.font.name = DEFAULT_FONT
    try:
        chart.font.color.rgb = _rgb(palette["texto"])
    except Exception:
        pass
    try:
        if title:
            for paragraph in chart.chart_title.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.color.rgb = _rgb(palette["texto"])
                    run.font.name = DEFAULT_FONT
    except Exception:
        pass
    chart.has_legend = bool(show_legend)
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        try:
            chart.legend.font.color.rgb = _rgb(palette["muted"])
        except Exception:
            pass
    for axis_name in ("category_axis", "value_axis"):
        try:
            axis = getattr(chart, axis_name)
            axis.tick_labels.font.color.rgb = _rgb(palette["muted"])
            axis.tick_labels.font.name = DEFAULT_FONT
        except Exception:
            pass
    _apply_rotation(frame, element)


def _render_kpi_spec(
    slide, element, spec, frame, dark: bool, formato: Any = None, theme: Any = None
) -> None:
    spec = dict(spec or {})
    spec.setdefault("tipo", "kpi")
    if frame is None:
        _placeholder(slide, element, "Datos del reporte no disponibles.")
        return
    try:
        payload = charts.build_kpi(frame, spec)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudo generar el KPI: {}".format(exc))
        return
    palette = _theme_palette(theme, dark)
    value = payload.get("value")
    text_value = _format_numeric(value, formato)
    x = int(element["x"])
    y = int(element["y"])
    w = int(element["w"])
    h = int(element["h"])
    estilo = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    color = estilo.get("color") or palette["texto"]
    _add_text(
        slide,
        x,
        y,
        w,
        int(h * 0.62),
        text_value,
        size=float(estilo.get("size") or 40),
        color=color,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
    )
    _add_text(
        slide,
        x,
        y + int(h * 0.62),
        w,
        int(h * 0.38),
        str(payload.get("label") or ""),
        size=12,
        color=palette["muted"],
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.TOP,
    )


def _add_kpi_element(slide, element, rid, deck, folder, dark: bool) -> None:
    spec = element.get("spec") if isinstance(element.get("spec"), dict) else {}
    frame = _frame_for(rid, folder=folder)
    _render_kpi_spec(slide, element, spec, frame, dark)


def _render_table_spec(
    slide, element, spec, frame, dark: bool, formato: Any = None
) -> None:
    spec = dict(spec or {})
    spec["tipo"] = "table"
    if frame is None:
        _placeholder(slide, element, "Datos del reporte no disponibles.")
        return
    try:
        payload = charts.build_table(frame, spec, limit=TABLE_MAX_ROWS)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudo generar la tabla: {}".format(exc))
        return
    rows = payload.get("rows") or []
    if not rows:
        _placeholder(slide, element, "Sin datos para la tabla.")
        return
    headers = list(rows[0].keys())[:TABLE_MAX_COLUMNS]
    matrix = [[record.get(header) for header in headers] for record in rows]
    _add_table(slide, element, headers, matrix, dark=dark, formato=formato)


def _add_table_element(slide, element, rid, deck, folder, dark: bool) -> None:
    widget = _resolve_widget(rid, element.get("widget_id"), folder=folder)
    if not widget:
        _placeholder(slide, element, "Referencia de tabla no disponible.")
        return
    spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
    frame = _frame_for(rid, folder=folder)
    _render_table_spec(slide, element, spec, frame, dark)


def _add_image_element(slide, element, deck, folder) -> None:
    asset = str(element.get("asset") or "")
    name = asset.rsplit("/", 1)[-1]
    try:
        content = storage.read_bytes(storage.get_folder(folder=folder), asset)
    except Exception:
        _placeholder(slide, element, "Imagen no disponible.")
        return
    try:
        picture = slide.shapes.add_picture(
            io.BytesIO(content),
            Emu(int(element["x"])),
            Emu(int(element["y"])),
            width=Emu(int(element["w"])),
            height=Emu(int(element["h"])),
        )
        _apply_rotation(picture, element)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "Imagen no soportada: {}".format(name))


def _add_shape_element(slide, element, deck, dark: bool) -> None:
    forma = str(element.get("forma") or "rect").strip().lower()
    style = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    x = int(element.get("x") or 0)
    y = int(element.get("y") or 0)
    w = int(element.get("w") or 1)
    h = int(element.get("h") or 1)
    if forma == "divisor":
        thickness = _clamp_number(style.get("thickness"), 2, 1, 24)
        line_height = max(1, int(round(thickness * EMU_PER_PX)))
        line_top = y + max(0, (h - line_height) // 2)
        shape = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Emu(x),
            Emu(line_top),
            Emu(max(1, w)),
            Emu(line_height),
        )
        color = style.get("color") or "#7FAFBC"
        try:
            shape.fill.solid()
            shape.fill.fore_color.rgb = _rgb(color)
            shape.line.fill.background()
            shape.shadow.inherit = False
        except Exception:
            pass
        _apply_rotation(shape, element)
        return
    shape_type = MSO_SHAPE.OVAL if forma == "oval" else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(
        shape_type,
        Emu(x),
        Emu(y),
        Emu(max(1, w)),
        Emu(max(1, h)),
    )
    color = style.get("color") or deck.get("theme", {}).get("acento") or "#E1251B"
    try:
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(color)
    except Exception:
        pass
    try:
        shape.line.color.rgb = _rgb(color)
    except Exception:
        pass
    try:
        shape.shadow.inherit = False
    except Exception:
        pass
    text = str(element.get("texto") or "")
    if text:
        frame = shape.text_frame
        frame.text = text
        for paragraph in frame.paragraphs:
            paragraph.alignment = PP_ALIGN.CENTER
            for run in paragraph.runs:
                run.font.size = Pt(float(style.get("size") or 18))
                run.font.name = DEFAULT_FONT
                run.font.bold = bool(style.get("bold"))
                run.font.color.rgb = _rgb("#FFFFFF" if dark else DEFAULT_TEXT_COLOR)
    _apply_rotation(shape, element)


def _render_element(slide, element: Dict[str, Any], rid, deck, folder, dark: bool) -> None:
    tipo = element.get("tipo")
    estilo = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    if tipo in ("texto", "titulo"):
        default_color = "#FFFFFF" if dark else DEFAULT_TEXT_COLOR
        size = float(estilo.get("size") or (32 if tipo == "titulo" else 18))
        _add_text(
            slide,
            int(element["x"]),
            int(element["y"]),
            int(element["w"]),
            int(element["h"]),
            str(element.get("texto") or ""),
            size=size,
            color=estilo.get("color") or default_color,
            bold=bool(estilo.get("bold")) or tipo == "titulo",
            align=_align(estilo.get("align")),
            font=str(deck.get("theme", {}).get("fuente") or DEFAULT_FONT),
        )
    elif tipo == "kpi":
        _add_kpi_element(slide, element, rid, deck, folder, dark)
    elif tipo == "chart":
        _add_chart_element(slide, element, rid, deck, folder)
    elif tipo == "tabla":
        _add_table_element(slide, element, rid, deck, folder, dark)
    elif tipo == "imagen":
        _add_image_element(slide, element, deck, folder)
    elif tipo == "forma":
        _add_shape_element(slide, element, deck, dark)


def _render_surface(
    slide,
    surface: Dict[str, Any],
    title: Optional[str],
    subtitle: Optional[str],
    rid,
    deck,
    folder,
    dark: bool,
) -> None:
    width, height = _slide_size(deck)
    elements = surface.get("elementos") or []
    has_title_element = any(
        isinstance(element, dict) and element.get("tipo") == "titulo"
        for element in elements
    )
    if title and not has_title_element:
        _add_text(
            slide,
            int(width * 0.05),
            int(height * 0.08),
            int(width * 0.9),
            int(height * 0.16),
            title,
            size=32,
            color="#FFFFFF" if dark else "#002A34",
            bold=True,
            anchor=MSO_ANCHOR.MIDDLE,
            font=str(deck.get("theme", {}).get("fuente") or DEFAULT_FONT),
        )
    if subtitle:
        _add_text(
            slide,
            int(width * 0.05),
            int(height * 0.26),
            int(width * 0.9),
            int(height * 0.10),
            subtitle,
            size=18,
            color="#9BB8BD" if dark else MUTED_COLOR,
            font=str(deck.get("theme", {}).get("fuente") or DEFAULT_FONT),
        )
    for element in sorted(
        [item for item in elements if isinstance(item, dict)],
        key=lambda item: item.get("z") or 0,
    ):
        _render_element(slide, element, rid, deck, folder, dark)


def _to_bytes(prs) -> bytes:
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def _build(
    deck: Dict[str, Any],
    sections: List[Dict[str, Any]],
    folder=None,
    include_portada: bool = False,
) -> bytes:
    prs, blank = _new_presentation(deck)
    theme = deck.get("theme") if isinstance(deck.get("theme"), dict) else {}
    background = theme.get("fondo") or "#FFFFFF"
    dark = theme.get("titulo") or "#002A34"

    if include_portada:
        portada = deck.get("portada") if isinstance(deck.get("portada"), dict) else {}
        cover = prs.slides.add_slide(blank)
        _set_background(cover, dark)
        _render_surface(
            cover,
            portada,
            portada.get("titulo") or "Reporte de Incidentes",
            portada.get("subtitulo") or "",
            None,
            deck,
            folder,
            dark=True,
        )
        if portada.get("periodo"):
            width, height = _slide_size(deck)
            _add_text(
                cover,
                int(width * 0.05),
                int(height * 0.82),
                int(width * 0.9),
                int(height * 0.1),
                str(portada.get("periodo")),
                size=14,
                color="#9BB8BD",
            )

    for section in sections:
        if not isinstance(section, dict):
            continue
        divider = section.get("divider") if isinstance(section.get("divider"), dict) else {}
        slide = prs.slides.add_slide(blank)
        _set_background(slide, dark)
        _render_surface(
            slide,
            divider,
            divider.get("titulo") or section.get("nombre"),
            divider.get("subtitulo") or "",
            section.get("seccion_id"),
            deck,
            folder,
            dark=True,
        )
        for item in section.get("slides") or []:
            if not isinstance(item, dict):
                continue
            content = prs.slides.add_slide(blank)
            _set_background(content, background)
            _render_surface(
                content,
                {"elementos": item.get("elementos") or []},
                item.get("titulo") or None,
                None,
                section.get("seccion_id"),
                deck,
                folder,
                dark=False,
            )
            if item.get("notas"):
                try:
                    content.notes_slide.notes_text_frame.text = str(item["notas"])
                except Exception:
                    pass
    return _to_bytes(prs)


def build_deck_pptx(deck: Dict[str, Any], folder=None) -> bytes:
    sections = [
        item for item in (deck.get("secciones") or []) if isinstance(item, dict)
    ]
    return _build(deck, sections, folder=folder, include_portada=True)


def build_section_pptx(deck: Dict[str, Any], rid: str, folder=None) -> bytes:
    section = None
    for item in deck.get("secciones") or []:
        if isinstance(item, dict) and item.get("seccion_id") == rid:
            section = item
            break
    if section is None:
        raise KeyError("Seccion desconocida: {}".format(rid))
    return _build(deck, [section], folder=folder)


def _project_widget(
    widget_id: Optional[str], folder=None
) -> Optional[Dict[str, Any]]:
    if not widget_id:
        return None
    try:
        dashboard = dashboards.load_project_dashboard(folder=folder)
    except Exception:
        return None
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if isinstance(widget, dict) and widget.get("id") == widget_id:
                return widget
    return None


def _project_frame(dataset: Optional[str], folder=None):
    if not dataset:
        return None
    try:
        frame = analytics.load_terminal_frame(dataset, folder=folder)
    except Exception:
        return None
    try:
        dashboard = dashboards.load_project_dashboard(folder=folder)
        fields = dashboards.derived_by_dataset(dashboard).get(dataset) or []
        if fields:
            frame = analytics.apply_derived_fields(frame, fields)
    except Exception:
        pass
    return frame


def _render_insights_spec(
    slide, element, widget, frame, dark: bool, theme: Any = None
) -> None:
    palette = _theme_palette(theme, dark)
    spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
    rules = spec.get("rules")
    if not isinstance(rules, list) or not rules:
        dataset = str(widget.get("dataset") or element.get("dataset") or "").strip()
        try:
            dashboard = dashboards.load_project_dashboard()
        except Exception:
            dashboard = {}
        configured = (
            dashboard.get("insights") if isinstance(dashboard, dict) else None
        )
        if isinstance(configured, dict) and configured.get("enabled") is not False:
            rules = [
                rule
                for rule in configured.get("rules") or []
                if isinstance(rule, dict)
                and str(rule.get("dataset") or "").strip() == dataset
            ]
        else:
            rules = []
    try:
        items = analytics.build_insights(frame, rules)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudieron generar los hallazgos: {}".format(exc))
        return
    lines = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("titulo") or "Hallazgo")
        text = str(item.get("texto") or "").strip()
        lines.append("• {}: {}".format(title, text) if text else "• {}".format(title))
    if not lines:
        lines = ["Sin hallazgos para los datos actuales."]
    estilo = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    box = _add_text(
        slide,
        int(element["x"]),
        int(element["y"]),
        int(element["w"]),
        int(element["h"]),
        "\n".join(lines),
        size=float(estilo.get("size") or 13),
        color=str(estilo.get("color") or palette["texto"]),
        bold=False,
        align=PP_ALIGN.LEFT,
        anchor=MSO_ANCHOR.TOP,
    )
    _apply_rotation(box, element)


def _add_widget_element(
    slide, element, widget, frame, dark: bool, theme: Any = None
) -> None:
    tipo = str(widget.get("tipo") or "chart").strip().lower()
    spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
    formato = (
        widget.get("formato")
        if isinstance(widget.get("formato"), dict)
        else element.get("formato")
    )
    if tipo == "kpi":
        _render_kpi_spec(
            slide, element, spec, frame, dark, formato=formato, theme=theme
        )
    elif tipo == "table":
        _render_table_spec(
            slide, element, spec, frame, dark, formato=formato
        )
    elif tipo == "insights":
        _render_insights_spec(slide, element, widget, frame, dark, theme=theme)
    else:
        _render_chart_spec(
            slide, element, spec, frame, dark=dark, theme=theme
        )


def _render_slides_element(
    slide, element, folder, dark: bool, theme: Any = None
) -> None:
    tipo = str(element.get("tipo") or "texto").strip().lower()
    if theme is None:
        theme = getattr(slide, "_slides_theme", None)
    estilo = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    _add_card(slide, element, estilo)
    _background, _border_color, _border_width, _radius, padding = _card_style(
        estilo
    )
    content = _inset_element(element, padding)
    palette = _theme_palette(theme, dark)
    if tipo == "texto":
        box = _add_text(
            slide,
            int(content.get("x") or 0),
            int(content.get("y") or 0),
            int(content.get("w") or 1000000),
            int(content.get("h") or 400000),
            str(content.get("texto") or ""),
            size=float(estilo.get("size") or 18),
            color=str(estilo.get("color") or palette["texto"]),
            bold=bool(estilo.get("bold")),
            align=_align(estilo.get("align")),
            font=str(estilo.get("fuente") or DEFAULT_FONT),
        )
        _apply_rotation(box, content)
    elif tipo == "forma":
        _add_shape_element(slide, content, {}, dark)
    elif tipo == "widget":
        widget = _project_widget(content.get("widget_id"), folder=folder)
        if not widget:
            _placeholder(slide, content, "Widget no disponible.")
            return
        dataset = content.get("dataset") or widget.get("dataset")
        frame = _project_frame(dataset, folder=folder)
        if frame is None:
            _placeholder(slide, content, "Datos del dataset no disponibles.")
            return
        _add_widget_element(
            slide, content, widget, frame, dark, theme=theme
        )
    else:
        _placeholder(slide, content, "Elemento no soportado.")


def _slides_elements_for_audience(
    data: Dict[str, Any],
    selected: set,
    widgets: Dict[str, Dict[str, Any]],
) -> Tuple[bool, List[Dict[str, Any]]]:
    elements = [
        item for item in (data.get("elementos") or []) if isinstance(item, dict)
    ]
    if selected is None:
        return True, elements
    slide_tags = _legacy_audience_values(data.get("tags"))
    matching_positions: set = set()
    has_non_widget = False
    for position, element in enumerate(elements):
        tipo = str(element.get("tipo") or "").strip().lower()
        if tipo != "widget":
            has_non_widget = True
            continue
        audiencias = set(_element_audiencias(element, slide_tags))
        if audiencias.intersection(selected):
            matching_positions.add(position)
    if not matching_positions:
        if not (has_non_widget and set(slide_tags).intersection(selected)):
            return False, []
    visible: List[Dict[str, Any]] = []
    for position, element in enumerate(elements):
        tipo = str(element.get("tipo") or "").strip().lower()
        if tipo != "widget" or position in matching_positions:
            visible.append(element)
    return True, visible


def build_slides_pptx(
    deck: Dict[str, Any], tags=None, folder=None
) -> bytes:
    prs, blank = _new_presentation(deck)
    selected = set(tags) if tags else None
    widgets = (
        _slides_widget_map(folder=folder) if selected is not None else {}
    )
    added = 0
    for data in deck.get("slides") or []:
        if not isinstance(data, dict):
            continue
        include, elements = _slides_elements_for_audience(
            data, selected, widgets
        )
        if not include:
            continue
        slide = prs.slides.add_slide(blank)
        added += 1
        theme = data.get("tema") if isinstance(data.get("tema"), dict) else {}
        background = data.get("fondo") or theme.get("fondo") or "#FFFFFF"
        _set_background(slide, background)
        slide_dark = _is_dark_background(background, default=False)
        try:
            slide._slides_theme = theme
        except Exception:
            pass
        for element in sorted(elements, key=lambda item: item.get("z") or 0):
            _render_slides_element(slide, element, folder, slide_dark)
        if data.get("notas"):
            try:
                slide.notes_slide.notes_text_frame.text = str(data["notas"])
            except Exception:
                pass
    if added == 0:
        slide = prs.slides.add_slide(blank)
        _set_background(slide, "#FFFFFF")
        _add_text(
            slide,
            int(config.SLIDE_W_EMU * 0.1),
            int(config.SLIDE_H_EMU * 0.45),
            int(config.SLIDE_W_EMU * 0.8),
            int(config.SLIDE_H_EMU * 0.1),
            "Sin diapositivas para esta audiencia.",
            size=18,
            color=MUTED_COLOR,
            align=PP_ALIGN.CENTER,
        )
    return _to_bytes(prs)


def _sheet_name(value: Any, used: set) -> str:
    text = re.sub(r"[\[\]\*\?/\\:]", " ", str(value or "Reporte"))
    text = " ".join(text.split())[:31] or "Reporte"
    base = text
    suffix = 2
    while text in used:
        tail = "_{}".format(suffix)
        text = base[: 31 - len(tail)] + tail
        suffix += 1
    used.add(text)
    return text


def _cell_value(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.replace(tzinfo=None)
    if isinstance(value, (datetime, date, int, float, bool, str)):
        return value
    return str(value)


def _style_header(cell) -> None:
    cell.font = Font(bold=True, color="FFFFFF", name=DEFAULT_FONT)
    cell.fill = PatternFill("solid", fgColor=EXCEL_HEADER_COLOR)
    cell.alignment = Alignment(horizontal="center", vertical="center")


def _write_title(ws, row: int, text: str) -> int:
    cell = ws.cell(row=row, column=1, value=str(text or ""))
    cell.font = Font(bold=True, size=14, color=EXCEL_HEADER_COLOR, name=DEFAULT_FONT)
    return row + 1


def _write_frame_table(
    ws, frame, start_row: int = 1, max_rows: int = EXCEL_MAX_ROWS
) -> int:
    headers = [str(name) for name in (frame.columns if frame is not None else [])]
    if not headers:
        ws.cell(row=start_row, column=1, value="Sin datos")
        return start_row + 1
    for column, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=column, value=header)
        _style_header(cell)
    if frame is None or frame.empty:
        ws.cell(row=start_row + 1, column=1, value="Sin datos")
        return start_row + 1
    subset = frame.head(max_rows)
    row_number = start_row
    for offset, record in enumerate(subset.itertuples(index=False, name=None), start=1):
        row_number = start_row + offset
        for column, value in enumerate(record, start=1):
            ws.cell(row=row_number, column=column, value=_cell_value(value))
    for column, header in enumerate(headers, start=1):
        letter = get_column_letter(column)
        ws.column_dimensions[letter].width = min(42, max(10, len(header) + 2))
    return row_number + 1


def _kpis_for(rid: str, frame, folder=None) -> List[Dict[str, Any]]:
    try:
        dashboard = dashboards.load_dashboard(rid, folder=folder)
    except Exception:
        return []
    result: List[Dict[str, Any]] = []
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict) or widget.get("tipo") != "kpi":
                continue
            spec = dict(widget.get("spec") or {})
            spec.setdefault("tipo", "kpi")
            try:
                result.append(charts.build_kpi(frame, spec))
            except Exception:
                continue
    return result


def _write_kpi_block(
    ws, rid: str, frame, start_row: int, folder=None
) -> int:
    kpis = _kpis_for(rid, frame, folder=folder)
    if not kpis:
        return start_row
    ws.cell(row=start_row, column=1, value="KPIs").font = Font(
        bold=True, color=EXCEL_ACCENT_COLOR, name=DEFAULT_FONT
    )
    header_row = start_row + 1
    for column, label in enumerate(("Indicador", "Valor", "Agregación", "Campo"), 1):
        _style_header(ws.cell(row=header_row, column=column, value=label))
    row_number = header_row
    for offset, kpi in enumerate(kpis, start=1):
        row_number = header_row + offset
        ws.cell(row=row_number, column=1, value=kpi.get("label"))
        ws.cell(row=row_number, column=2, value=_cell_value(kpi.get("value")))
        ws.cell(row=row_number, column=3, value=kpi.get("agg"))
        ws.cell(row=row_number, column=4, value=kpi.get("field"))
    return row_number + 2


def _workbook_bytes(workbook) -> bytes:
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_excel_seccion(rid: str, folder=None) -> bytes:
    frame = _frame_for(rid, folder=folder)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Resumen"
    section = {"nombre": rid}
    try:
        section = config.get_report(rid)
    except Exception:
        pass
    row = _write_title(summary, 1, section.get("nombre") or rid)
    row = _write_kpi_block(summary, rid, frame, row, folder=folder)
    if row > 2:
        row += 1
    summary.cell(row=row, column=1, value="Generado").font = Font(
        bold=True, name=DEFAULT_FONT
    )
    summary.cell(row=row, column=2, value=datetime.now().strftime("%Y-%m-%d %H:%M"))

    data_sheet = workbook.create_sheet("Datos")
    _write_frame_table(data_sheet, frame, start_row=1)
    return _workbook_bytes(workbook)


def build_excel_consolidado(
    deck: Optional[Dict[str, Any]] = None, folder=None
) -> bytes:
    deck = deck if isinstance(deck, dict) else {}
    workbook = Workbook()
    cover = workbook.active
    cover.title = "Portada"
    portada = deck.get("portada") if isinstance(deck.get("portada"), dict) else {}
    title = portada.get("titulo") or "Reporte de Incidentes"
    row = _write_title(cover, 1, title)
    subtitle = portada.get("subtitulo")
    if subtitle:
        cover.cell(row=row, column=1, value=subtitle)
        row += 1
    periodo = portada.get("periodo")
    if periodo:
        cover.cell(row=row, column=1, value="Periodo: {}".format(periodo))
        row += 1
    cover.cell(row=row, column=1, value="Generado")
    cover.cell(row=row, column=2, value=datetime.now().strftime("%Y-%m-%d %H:%M"))

    sections = [
        item for item in (deck.get("secciones") or []) if isinstance(item, dict)
    ]
    if not sections:
        sections = config.default_sections()

    used_names: set = {"Portada"}
    for section in sections:
        rid = section.get("seccion_id")
        if not rid:
            continue
        nombre = section.get("nombre") or rid
        sheet = workbook.create_sheet(_sheet_name(nombre, used_names))
        frame = _frame_for(rid, folder=folder)
        row = _write_title(sheet, 1, nombre)
        if frame is None:
            sheet.cell(row=row, column=1, value="Sin datos para este reporte.")
            continue
        row = _write_kpi_block(sheet, rid, frame, row, folder=folder)
        if row > 2:
            row += 1
        _write_frame_table(sheet, frame, start_row=row)
    return _workbook_bytes(workbook)
