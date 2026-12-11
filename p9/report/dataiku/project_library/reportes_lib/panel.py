# -*- coding: utf-8 -*-
"""Secciones, carga, ejecucion y estado del panel de reportes."""

from __future__ import annotations

import hashlib
import os
import posixpath
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import config, flowgraph, ingestion, storage

ESTADO_SIN_ARCHIVO = "sin_archivo"
ESTADO_CARGADO = "cargado"
ESTADO_PROCESANDO = "procesando"
ESTADO_LISTO = "listo"
ESTADO_ERROR = "error"

ESTADOS_VALIDOS = {
    ESTADO_SIN_ARCHIVO,
    ESTADO_CARGADO,
    ESTADO_PROCESANDO,
    ESTADO_LISTO,
    ESTADO_ERROR,
}


class SectionBusyError(RuntimeError):
    """La seccion esta procesando y no admite otra operacion."""


def _normalize_sections(data: Any) -> tuple[List[Dict[str, Any]], bool]:
    if isinstance(data, list):
        items = data
        needs_write = True
    elif isinstance(data, dict) and isinstance(data.get("secciones"), list):
        items = data["secciones"]
        needs_write = data.get("version") != config.PANEL_SECTIONS_VERSION
    else:
        items = []
        needs_write = True

    by_id = {
        item.get("seccion_id"): item
        for item in items
        if isinstance(item, dict) and item.get("seccion_id")
    }
    editable = ("nombre", "activo", "dataset_terminal")
    result: List[Dict[str, Any]] = []
    for default in config.default_sections():
        rid = default["seccion_id"]
        existing = by_id.get(rid)
        merged = dict(default)
        if existing is not None:
            for key in editable:
                if key in existing:
                    merged[key] = existing[key]
            if merged != existing:
                needs_write = True
        else:
            needs_write = True
        result.append(merged)

    if len(items) != len(result):
        needs_write = True
    return result, needs_write


def load_sections(folder=None) -> List[Dict[str, Any]]:
    panel = storage.get_folder(folder=folder)
    with storage.LOCK:
        data = storage.read_json(panel, config.PANEL_SECTIONS_POINTER)
        sections, needs_write = _normalize_sections(data)
        if needs_write:
            save_sections(sections, folder=folder)
        return sections


def save_sections(sections: List[Dict[str, Any]], folder=None) -> None:
    panel = storage.get_folder(folder=folder)
    payload = {
        "version": config.PANEL_SECTIONS_VERSION,
        "secciones": sections,
    }
    with storage.LOCK:
        storage.write_json(panel, config.PANEL_SECTIONS_POINTER, payload)


def get_section(rid: str, folder=None) -> Dict[str, Any]:
    for section in load_sections(folder=folder):
        if section.get("seccion_id") == rid:
            return section
    raise KeyError("Seccion desconocida: {}".format(rid))


def _read_estado(panel, rid: str) -> Dict[str, Any]:
    data = storage.read_json(panel, storage.section_paths(rid)["estado"])
    return data if isinstance(data, dict) else {}


def _write_estado(panel, rid: str, estado: Dict[str, Any]) -> None:
    estado["updated_at"] = storage.now()
    storage.write_json(panel, storage.section_paths(rid)["estado"], estado)


def _file_exists(section: Dict[str, Any], panel, folder=None) -> bool:
    return storage.exists(panel, storage.section_paths(section["seccion_id"])["latest"])


def _infer_estado(section: Dict[str, Any], panel, folder=None) -> Dict[str, Any]:
    return {
        "status": (
            ESTADO_CARGADO if _file_exists(section, panel, folder) else ESTADO_SIN_ARCHIVO
        )
    }


def _ensure_active(section: Dict[str, Any]) -> None:
    if not section.get("activo", True):
        raise ValueError(
            "La seccion {} esta inactiva.".format(section.get("seccion_id"))
        )


def section_status(rid: str, folder=None) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    estado = _read_estado(panel, rid)
    if not estado:
        estado = _infer_estado(section, panel, folder)
    if estado.get("status") not in ESTADOS_VALIDOS:
        estado["status"] = ESTADO_SIN_ARCHIVO
    return estado


def list_states(folder=None) -> List[Dict[str, Any]]:
    panel = storage.get_folder(folder=folder)
    result: List[Dict[str, Any]] = []
    for section in load_sections(folder=folder):
        rid = section.get("seccion_id")
        estado = _read_estado(panel, rid)
        if not estado:
            estado = _infer_estado(section, panel, folder)
        if estado.get("status") not in ESTADOS_VALIDOS:
            estado["status"] = ESTADO_SIN_ARCHIVO
        result.append(
            {
                "seccion_id": rid,
                "nombre": section.get("nombre") or rid,
                "perfil": section.get("perfil"),
                "dataset_base": section.get("dataset_base"),
                "dataset_terminal": (
                    estado.get("dataset_terminal")
                    or section.get("dataset_terminal")
                ),
                "dataset_candidates": estado.get("dataset_candidates"),
                "resolution": estado.get("resolution"),
                "activo": bool(section.get("activo", True)),
                "estado": estado.get("status"),
                "file_name": estado.get("file_name"),
                "message": estado.get("message"),
                "job_id": estado.get("job_id"),
                "updated_at": estado.get("updated_at"),
                "rows": (
                    (estado.get("ingesta") or {}).get("rows")
                    if isinstance(estado.get("ingesta"), dict)
                    else estado.get("rows")
                ),
            }
        )
    return result


def upload(
    rid: str,
    filename: str,
    raw: bytes,
    folder=None,
    user: Optional[str] = None,
) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    _ensure_active(section)
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} esta procesando; espera a que termine.".format(rid)
        )
    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise ValueError(
            "El archivo excede el limite de {} MB.".format(config.UPLOAD_MAX_MB)
        )
    extension = os.path.splitext(str(filename or "").lower())[1]
    if extension not in config.ACCEPTED_EXTENSIONS:
        raise ValueError("Formato no soportado. Usa CSV, XLSX o XLS.")

    detected = ingestion.detect_format(filename, raw)
    content_hash = hashlib.sha256(raw).hexdigest()
    safe_name = storage.safe_filename(filename)
    paths = storage.section_paths(rid)
    upload_path = "{}/{}/{}".format(
        paths["uploads"], content_hash[:16], safe_name
    )
    previous = storage.read_json(panel, paths["latest"]) or {}

    storage.write_bytes(panel, upload_path, raw)
    previous_path = previous.get("path")
    if previous_path and posixpath.dirname(previous_path) != posixpath.dirname(
        upload_path
    ):
        storage.delete_path(panel, posixpath.dirname(previous_path))

    latest = {
        "path": upload_path,
        "original_name": filename,
        "uploaded_at": storage.now(),
        "content_hash": content_hash,
        "size_bytes": len(raw),
        "detected_format": detected,
    }
    storage.write_json(panel, paths["latest"], latest)

    estado = {
        "status": ESTADO_CARGADO,
        "file_name": filename,
        "file_path": upload_path,
        "content_hash": content_hash,
        "size_bytes": len(raw),
        "format": detected,
        "job_id": None,
        "message": None,
    }
    _write_estado(panel, rid, estado)
    storage.append_audit(
        panel,
        paths["audit"],
        "upload",
        rid=rid,
        user=user,
        file=filename,
        hash=content_hash,
        detail="formato={}".format(detected),
    )
    return estado


def _job_state(status: Dict[str, Any]) -> str:
    base = status.get("baseStatus") or {}
    value = base.get("state") or status.get("state") or ""
    return str(value).upper()


def _start_job(section: Dict[str, Any], dataset_terminal: str):
    import dataiku  # type: ignore

    if not dataset_terminal:
        raise ValueError(
            "No se pudo determinar el dataset terminal de {}.".format(
                section.get("seccion_id")
            )
        )
    project = dataiku.api_client().get_default_project()
    try:
        builder = project.new_job(config.BUILD_JOB_TYPE)
        builder.with_output(dataset_terminal, object_type="DATASET")
        return builder.start()
    except (AttributeError, TypeError):
        return project.get_dataset(dataset_terminal).build(
            job_type=config.BUILD_JOB_TYPE, wait=False
        )


def resolve_section_terminal(rid: str, folder=None) -> Dict[str, Any]:
    section = get_section(rid, folder=folder)
    return flowgraph.resolve_terminal(
        section.get("dataset_base"),
        override=section.get("dataset_terminal"),
    )


def set_terminal(
    rid: str,
    dataset_terminal: Optional[str],
    folder=None,
    user: Optional[str] = None,
) -> Dict[str, Any]:
    sections = load_sections(folder=folder)
    updated = None
    for section in sections:
        if section.get("seccion_id") == rid:
            section["dataset_terminal"] = (
                str(dataset_terminal or "").strip() or None
            )
            updated = section
            break
    if updated is None:
        raise KeyError("Seccion desconocida: {}".format(rid))
    save_sections(sections, folder=folder)
    storage.append_audit(
        storage.get_folder(folder=folder),
        storage.section_paths(rid)["audit"],
        "terminal",
        rid=rid,
        user=user,
        detail=str(updated.get("dataset_terminal")),
    )
    return updated


def execute(rid: str, folder=None, user: Optional[str] = None) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    _ensure_active(section)
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} ya esta procesando.".format(rid)
        )
    latest = storage.read_json(panel, storage.section_paths(rid)["latest"]) or {}
    if not latest.get("path"):
        raise ValueError("Primero carga un archivo para {}.".format(rid))

    resolution = resolve_section_terminal(rid, folder=folder)
    run = {
        "file_path": latest.get("path"),
        "content_hash": latest.get("content_hash"),
        "original_name": latest.get("original_name"),
        "uploaded_at": latest.get("uploaded_at"),
        "requested_at": storage.now(),
        "requested_by": user,
    }
    estado = {
        "status": ESTADO_PROCESANDO,
        "file_name": latest.get("original_name"),
        "run": run,
        "job_id": None,
        "message": None,
        "started_at": storage.now(),
        "dataset_base": section.get("dataset_base"),
        "dataset_terminal": resolution.get("dataset_terminal"),
        "dataset_candidates": resolution.get("dataset_candidates"),
        "resolution": resolution.get("resolution"),
    }
    _write_estado(panel, rid, estado)
    try:
        job = _start_job(section, resolution.get("dataset_terminal"))
        estado["job_id"] = getattr(job, "id", None)
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "execute",
            rid=rid,
            user=user,
            file=run.get("original_name"),
            hash=run.get("content_hash"),
            detail="terminal={}".format(estado.get("dataset_terminal")),
        )
        return estado
    except Exception as exc:
        estado["status"] = ESTADO_ERROR
        estado["message"] = "No se pudo iniciar el proceso: {}".format(exc)
        estado["finished_at"] = storage.now()
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "error",
            rid=rid,
            user=user,
            detail=str(exc),
        )
        raise


def _age_seconds(value: Any) -> Optional[float]:
    try:
        started = datetime.fromisoformat(str(value))
    except Exception:
        return None
    reference = datetime.now(started.tzinfo) if started.tzinfo else datetime.now()
    return (reference - started).total_seconds()


def refresh_status(rid: str, folder=None) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    estado = _read_estado(panel, rid)
    if not estado:
        return section_status(rid, folder=folder)
    if estado.get("status") != ESTADO_PROCESANDO:
        return estado

    age = _age_seconds(estado.get("started_at") or estado.get("updated_at"))
    if age is not None and age > config.JOB_TIMEOUT_SECONDS:
        estado["status"] = ESTADO_ERROR
        estado["message"] = "Tiempo de espera agotado para {}.".format(rid)
        estado["finished_at"] = storage.now()
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "error",
            rid=rid,
            detail="timeout",
        )
        return estado

    job_id = estado.get("job_id")
    if not job_id:
        return estado

    try:
        import dataiku  # type: ignore

        project = dataiku.api_client().get_default_project()
        job = project.get_job(job_id)
        state = _job_state(job.get_status())
    except Exception:
        return estado

    if state in ("FAILED", "ABORTED"):
        estado["status"] = ESTADO_ERROR
        estado["message"] = (
            "El procesamiento fallo. Revisa el job {} en Dataiku.".format(job_id)
        )
        estado["finished_at"] = storage.now()
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "error",
            rid=rid,
            detail=str(estado["message"]),
        )
        return estado

    if state == "DONE":
        ingesta = estado.get("ingesta") or {}
        estado["status"] = ESTADO_LISTO
        estado["message"] = "Reporte procesado correctamente."
        estado["rows"] = ingesta.get("rows")
        estado["columns"] = ingesta.get("columns")
        estado["finished_at"] = storage.now()
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "done",
            rid=rid,
            detail=estado.get("dataset_terminal"),
            rows=estado.get("rows"),
        )
        return estado

    return estado


def execution_plan(folder=None) -> List[str]:
    panel = storage.get_folder(folder=folder)
    plan: List[str] = []
    for section in load_sections(folder=folder):
        if not section.get("activo", True):
            continue
        rid = section["seccion_id"]
        estado = _read_estado(panel, rid)
        status = estado.get("status") or (
            ESTADO_CARGADO
            if _file_exists(section, panel, folder)
            else ESTADO_SIN_ARCHIVO
        )
        if status in (ESTADO_CARGADO, ESTADO_ERROR):
            plan.append(rid)
    return plan


def rename_section(
    rid: str, nombre: str, folder=None, user: Optional[str] = None
) -> Dict[str, Any]:
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} esta procesando; no se puede renombrar.".format(rid)
        )
    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre no puede estar vacio.")

    sections = load_sections(folder=folder)
    found = False
    for section in sections:
        if section.get("seccion_id") == rid:
            section["nombre"] = nombre
            found = True
            break
    if not found:
        raise KeyError("Seccion desconocida: {}".format(rid))
    save_sections(sections, folder=folder)

    if _file_exists(get_section(rid, folder=folder), storage.get_folder(folder=folder)):
        _reset(rid, delete_file=True, folder=folder)
    storage.append_audit(
        storage.get_folder(folder=folder),
        storage.section_paths(rid)["audit"],
        "rename",
        rid=rid,
        user=user,
        detail=nombre,
    )
    return get_section(rid, folder=folder)


def reset(rid: str, folder=None, user: Optional[str] = None) -> Dict[str, Any]:
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} esta procesando; no se puede reiniciar.".format(rid)
        )
    _reset(rid, delete_file=False, folder=folder)
    storage.append_audit(
        storage.get_folder(folder=folder),
        storage.section_paths(rid)["audit"],
        "reset",
        rid=rid,
        user=user,
    )
    return section_status(rid, folder=folder)


def reset_all(folder=None, user: Optional[str] = None) -> List[str]:
    rids: List[str] = []
    for section in load_sections(folder=folder):
        rid = section["seccion_id"]
        if section_status(rid, folder=folder).get("status") == ESTADO_PROCESANDO:
            continue
        _reset(rid, delete_file=False, folder=folder)
        storage.append_audit(
            storage.get_folder(folder=folder),
            storage.section_paths(rid)["audit"],
            "reset",
            rid=rid,
            user=user,
        )
        rids.append(rid)
    return rids


def _reset(rid: str, delete_file: bool, folder=None) -> None:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    paths = storage.section_paths(rid)
    if delete_file:
        storage.delete_path(panel, paths["latest"])
        storage.delete_path(panel, paths["uploads"])
        estado: Dict[str, Any] = {"status": ESTADO_SIN_ARCHIVO}
    else:
        estado = {
            "status": (
                ESTADO_CARGADO
                if storage.exists(panel, paths["latest"])
                else ESTADO_SIN_ARCHIVO
            )
        }
    _write_estado(panel, rid, estado)
