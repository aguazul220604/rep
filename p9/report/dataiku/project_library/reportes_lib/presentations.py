# -*- coding: utf-8 -*-
"""Deck de presentacion: modelo, validacion, assets, versiones y autorizacion."""

from __future__ import annotations

import copy
import hashlib
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import charts, config, storage

ELEMENT_TYPES = {"texto", "titulo", "kpi", "chart", "tabla", "imagen", "forma"}
SHAPE_TYPES = {"rect", "oval"}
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


def source_hash(deck: Optional[Dict[str, Any]] = None, folder=None) -> str:
    if not isinstance(deck, dict):
        deck = load_deck(folder=folder)
    from . import dashboards

    folder_obj = storage.get_folder(folder=folder)
    parts = ["deck:{}".format(deck.get("version") or 0)]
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
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def generate(user: Optional[str] = None, folder=None) -> Dict[str, Any]:
    from . import exports

    deck = load_deck(folder=folder)
    data = exports.build_deck_pptx(deck, folder=folder)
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
