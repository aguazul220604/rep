# -*- coding: utf-8 -*-
"""Logica del panel de carga (seccion "Carga" de la Standard webapp).

Maneja la configuracion de las secciones, el estado por seccion, la carga de
archivos, la ejecucion de la receta del Flow y el reinicio de procesos.

El almacenamiento usa el managed folder de Dataiku (``config.PANEL_FOLDER_ID``).
Fuera de Dataiku se puede apuntar a una carpeta local con la variable de
entorno ``PANEL_LOCAL_DIR`` para pruebas.

Estructura dentro del folder::

    panel_secciones.json
    reporte_1/latest.json        (realmente en config.UPLOAD_FOLDER_ID)
    reporte_1/estado.json
    reporte_1/uploads/<hash>/<archivo>
    reporte_2/...
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import config

_SECTION_LOCK = threading.RLock()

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


# ---------------------------------------------------------------------------
# Almacenamiento (Dataiku Folder o carpeta local para pruebas)
# ---------------------------------------------------------------------------
class _LocalFolder:
    """Shim minimo de ``dataiku.Folder`` sobre el sistema de archivos."""

    def __init__(self, base: str) -> None:
        self.base = base
        os.makedirs(base, exist_ok=True)

    def _path(self, name: str) -> str:
        name = str(name).lstrip("/").replace("\\", "/")
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise ValueError("Ruta no permitida: {}".format(name))
        return os.path.join(self.base, *parts)

    def get_download_stream(self, name: str):
        path = self._path(name)
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        with open(path, "rb") as stream:
            return io.BytesIO(stream.read())

    def upload_stream(self, name: str, stream) -> None:
        path = self._path(name)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        data = stream.read()
        tmp = path + ".tmp"
        with open(tmp, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)

    def delete_path(self, name: str) -> None:
        path = self._path(name)
        if os.path.isdir(path):
            for root, dirs, files in os.walk(path, topdown=False):
                for item in files:
                    os.remove(os.path.join(root, item))
                for item in dirs:
                    os.rmdir(os.path.join(root, item))
            os.rmdir(path)
        elif os.path.exists(path):
            os.remove(path)


def _folder(folder_id: str, folder=None):
    if folder is not None:
        return folder
    try:
        import dataiku  # type: ignore

        return dataiku.Folder(folder_id)
    except ImportError:
        base = os.environ.get("PANEL_LOCAL_DIR")
        if not base:
            raise RuntimeError(
                "Dataiku no esta disponible. Define PANEL_LOCAL_DIR para "
                "trabajar con una carpeta local de pruebas."
            )
        return _LocalFolder(os.path.join(base, folder_id))


# ---------------------------------------------------------------------------
# Utilidades JSON
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read_json(folder, path: str) -> Optional[Any]:
    try:
        with folder.get_download_stream(path) as stream:
            return json.loads(stream.read().decode("utf-8"))
    except Exception:
        return None


def _write_json(folder, path: str, payload: Any) -> None:
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    folder.upload_stream(path, io.BytesIO(data))


def _exists(folder, path: str) -> bool:
    try:
        with folder.get_download_stream(path) as stream:
            return bool(stream.read())
    except Exception:
        return False


def _safe_filename(filename: str) -> str:
    name = os.path.basename(str(filename or "reporte.csv"))
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:120] or "reporte.csv"


def _estado_pointer(rid: str) -> str:
    return "/{}/estado.json".format(rid)


# ---------------------------------------------------------------------------
# Secciones
# ---------------------------------------------------------------------------
def _default_sections() -> List[Dict[str, Any]]:
    return [dict(item) for item in config.SECCIONES_DEFAULT]


def load_sections(folder=None) -> List[Dict[str, Any]]:
    """Lee ``panel_secciones.json``; lo crea con los valores por defecto."""
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    with _SECTION_LOCK:
        data = _read_json(panel, config.PANEL_SECTIONS_POINTER)
        if not isinstance(data, list) or not data:
            data = _default_sections()
            _write_json(panel, config.PANEL_SECTIONS_POINTER, data)
        return data


def save_sections(sections: List[Dict[str, Any]], folder=None) -> None:
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    with _SECTION_LOCK:
        _write_json(panel, config.PANEL_SECTIONS_POINTER, sections)


def get_section(rid: str, folder=None) -> Dict[str, Any]:
    for section in load_sections(folder):
        if section.get("seccion_id") == rid:
            return section
    raise KeyError("Seccion desconocida: {}".format(rid))


# ---------------------------------------------------------------------------
# Estado por seccion
# ---------------------------------------------------------------------------
def _read_estado(panel, rid: str) -> Dict[str, Any]:
    data = _read_json(panel, _estado_pointer(rid))
    return data if isinstance(data, dict) else {}


def _save_estado(panel, rid: str, estado: Dict[str, Any]) -> None:
    estado["updated_at"] = _now()
    with _SECTION_LOCK:
        _write_json(panel, _estado_pointer(rid), estado)


def _tiene_archivo(section: Dict[str, Any], folder=None) -> bool:
    try:
        upload = _folder(section["folder_id"], folder)
        return _exists(upload, section["latest"])
    except Exception:
        return False


def section_status(rid: str, folder=None) -> Dict[str, Any]:
    """Devuelve el estado resuelto de una seccion (sin consultar el job)."""
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    section = get_section(rid, folder)
    estado = _read_estado(panel, rid)
    if not estado:
        estado = {
            "status": ESTADO_CARGADO if _tiene_archivo(section, folder) else ESTADO_SIN_ARCHIVO
        }
    if estado.get("status") not in ESTADOS_VALIDOS:
        estado["status"] = ESTADO_SIN_ARCHIVO
    return estado


def list_states(folder=None) -> List[Dict[str, Any]]:
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    result: List[Dict[str, Any]] = []
    for section in load_sections(folder):
        rid = section.get("seccion_id")
        estado = _read_estado(panel, rid)
        if not estado:
            estado = {
                "status": (
                    ESTADO_CARGADO
                    if _tiene_archivo(section, folder)
                    else ESTADO_SIN_ARCHIVO
                )
            }
        if estado.get("status") not in ESTADOS_VALIDOS:
            estado["status"] = ESTADO_SIN_ARCHIVO
        result.append(
            {
                "seccion_id": rid,
                "nombre": section.get("nombre") or rid,
                "tiene_receta": bool(section.get("tiene_receta")),
                "estado": estado.get("status"),
                "file_name": estado.get("file_name"),
                "message": estado.get("message"),
                "job_id": estado.get("job_id"),
                "updated_at": estado.get("updated_at"),
            }
        )
    return result


# ---------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------
def upload(rid: str, filename: str, raw: bytes, folder=None) -> Dict[str, Any]:
    """Guarda el archivo en el upload de la seccion y la deja ``cargado``."""
    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise ValueError(
            "El archivo excede el limite de {} MB.".format(
                config.MAX_UPLOAD_BYTES // (1024 * 1024)
            )
        )
    lower = str(filename or "").lower()
    if not lower.endswith((".csv", ".xlsx")):
        raise ValueError("Formato no soportado. Usa un archivo CSV o XLSX.")

    panel = _folder(config.PANEL_FOLDER_ID, folder)
    section = get_section(rid, folder)
    content_hash = hashlib.sha256(raw).hexdigest()
    safe_name = _safe_filename(filename)
    upload_path = "{}/{}/{}".format(
        section["uploads"].rstrip("/"), content_hash[:16], safe_name
    )

    upload_folder = _folder(section["folder_id"], folder)
    upload_folder.upload_stream(upload_path, io.BytesIO(raw))
    _write_json(
        upload_folder,
        section["latest"],
        {
            "path": upload_path,
            "original_name": filename,
            "uploaded_at": _now(),
            "content_hash": content_hash,
        },
    )

    estado = {
        "status": ESTADO_CARGADO,
        "file_name": filename,
        "file_path": upload_path,
        "content_hash": content_hash,
        "job_id": None,
        "message": None,
    }
    _save_estado(panel, rid, estado)
    return estado


# ---------------------------------------------------------------------------
# Ejecucion (job de DSS)
# ---------------------------------------------------------------------------
def _job_state(status: Dict[str, Any]) -> str:
    base = status.get("baseStatus") or {}
    value = base.get("state") or status.get("state") or ""
    return str(value).upper()


def _start_job(section: Dict[str, Any]):
    import dataiku  # type: ignore

    project = dataiku.api_client().get_default_project()
    try:
        builder = project.new_job(config.BUILD_JOB_TYPE)
        builder.with_output(section["dataset_out"], object_type="DATASET")
        if section.get("dataset_status"):
            builder.with_output(section["dataset_status"], object_type="DATASET")
        return builder.start()
    except (AttributeError, TypeError):
        return project.get_dataset(section["dataset_out"]).build(
            job_type=config.BUILD_JOB_TYPE, wait=False
        )


def _status_dataset_message(section: Dict[str, Any]) -> Optional[str]:
    if not section.get("dataset_status"):
        return None
    try:
        import dataiku  # type: ignore

        frame = dataiku.Dataset(section["dataset_status"]).get_dataframe()
        if frame.empty:
            return None
        value = frame.iloc[-1].get("message")
        return str(value) if value else None
    except Exception:
        return None


def execute(rid: str, folder=None) -> Dict[str, Any]:
    """Lanza el job del Flow para la seccion. Requiere receta configurada."""
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    section = get_section(rid, folder)
    if not section.get("tiene_receta") or not section.get("dataset_out"):
        raise ValueError("La seccion {} no tiene una receta configurada.".format(rid))
    if not _tiene_archivo(section, folder):
        raise ValueError("Primero carga un archivo para {}.".format(rid))

    job = _start_job(section)
    estado = {
        "status": ESTADO_PROCESANDO,
        "job_id": getattr(job, "id", None),
        "file_name": (section_status(rid, folder) or {}).get("file_name"),
        "message": None,
        "started_at": _now(),
    }
    _save_estado(panel, rid, estado)
    return estado


def refresh_status(rid: str, folder=None) -> Dict[str, Any]:
    """Refresca el estado consultando el job de DSS si esta en proceso."""
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    section = get_section(rid, folder)
    estado = _read_estado(panel, rid)
    if not estado:
        return section_status(rid, folder)

    if estado.get("status") == ESTADO_PROCESANDO and estado.get("job_id"):
        try:
            import dataiku  # type: ignore

            project = dataiku.api_client().get_default_project()
            job = project.get_job(estado["job_id"])
            state = _job_state(job.get_status())
        except Exception:
            return estado

        if state == "DONE":
            estado["status"] = ESTADO_LISTO
            estado["message"] = "Reporte procesado correctamente."
            estado["finished_at"] = _now()
            _save_estado(panel, rid, estado)
        elif state in ("FAILED", "ABORTED"):
            estado["status"] = ESTADO_ERROR
            estado["message"] = (
                _status_dataset_message(section)
                or "El procesamiento fallo. Revisa el job {} en Dataiku.".format(
                    estado.get("job_id")
                )
            )
            estado["finished_at"] = _now()
            _save_estado(panel, rid, estado)
        return estado

    return estado


def execution_plan(folder=None) -> List[str]:
    """Devuelve, en orden, las secciones listas para ejecutar."""
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    plan: List[str] = []
    for section in load_sections(folder):
        if not section.get("tiene_receta"):
            continue
        estado = _read_estado(panel, section["seccion_id"])
        status = estado.get("status") or (
            ESTADO_CARGADO
            if _tiene_archivo(section, folder)
            else ESTADO_SIN_ARCHIVO
        )
        if status in (ESTADO_CARGADO, ESTADO_ERROR):
            plan.append(section["seccion_id"])
    return plan


# ---------------------------------------------------------------------------
# Renombrado y reinicio
# ---------------------------------------------------------------------------
def rename_section(rid: str, nombre: str, folder=None) -> Dict[str, Any]:
    """Renombra la seccion; si tiene archivo, la resetea (plan §6)."""
    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre no puede estar vacio.")

    sections = load_sections(folder)
    encontrada = False
    for section in sections:
        if section.get("seccion_id") == rid:
            section["nombre"] = nombre
            encontrada = True
            break
    if not encontrada:
        raise KeyError("Seccion desconocida: {}".format(rid))
    save_sections(sections, folder)

    if _tiene_archivo(get_section(rid, folder), folder):
        _reset(rid, folder, delete_file=True)
    return get_section(rid, folder)


def reset(rid: str, folder=None) -> Dict[str, Any]:
    """Reinicia el estado conservando el archivo cargado (re-ejecutable)."""
    _reset(rid, folder, delete_file=False)
    return section_status(rid, folder)


def reset_all(folder=None) -> List[str]:
    rids = [section["seccion_id"] for section in load_sections(folder)]
    for rid in rids:
        _reset(rid, folder, delete_file=False)
    return rids


def _reset(rid: str, folder, delete_file: bool) -> None:
    panel = _folder(config.PANEL_FOLDER_ID, folder)
    section = get_section(rid, folder)
    upload = _folder(section["folder_id"], folder)

    if delete_file:
        try:
            upload.delete_path(section["latest"])
        except Exception:
            pass
        try:
            upload.delete_path(section["uploads"].rstrip("/"))
        except Exception:
            pass
        estado = {"status": ESTADO_SIN_ARCHIVO}
    else:
        estado = {
            "status": (
                ESTADO_CARGADO
                if _exists(upload, section["latest"])
                else ESTADO_SIN_ARCHIVO
            )
        }
    _save_estado(panel, rid, estado)
