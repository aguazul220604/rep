# -*- coding: utf-8 -*-
"""Lectura, deteccion de formato, normalizacion y receta de ingesta."""

from __future__ import annotations

import hashlib
import io
import os
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from . import config, storage


class DataValidationError(ValueError):
    """Error de negocio mostrado al usuario cuando el archivo no es valido."""


def detect_format(filename: str, content: bytes) -> str:
    extension = os.path.splitext(str(filename or "").lower())[1]
    magic = content[:8]
    if magic.startswith(b"PK\x03\x04"):
        return "xlsx"
    if magic.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    if extension == ".csv":
        return "csv"
    if extension == ".xlsx":
        return "xlsx"
    if extension == ".xls":
        return "xls"
    if not extension:
        return "csv"
    raise DataValidationError(
        "Formato no soportado ({}). Usa CSV, XLSX o XLS.".format(extension)
    )


def _read_csv(contents: bytes) -> pd.DataFrame:
    last_error: Optional[Exception] = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            frame = pd.read_csv(
                io.BytesIO(contents), encoding=encoding, sep=None, engine="python"
            )
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        except pd.errors.EmptyDataError as exc:
            raise DataValidationError("El archivo CSV esta vacio.") from exc
        except Exception as exc:
            last_error = exc
            continue
        if frame.shape[1] == 1:
            try:
                frame = pd.read_csv(
                    io.BytesIO(contents), encoding=encoding, sep=";"
                )
            except Exception:
                pass
        if frame.shape[1] > 0:
            return frame
    raise DataValidationError(
        "No fue posible leer el CSV. Verifica que el archivo no este danado."
    ) from last_error


def _read_excel(contents: bytes, engines: Tuple[str, ...]) -> pd.DataFrame:
    last_error: Optional[Exception] = None
    for engine in engines:
        try:
            return pd.read_excel(
                io.BytesIO(contents), sheet_name=0, engine=engine
            )
        except Exception as exc:
            last_error = exc
            continue
    raise DataValidationError(
        "No fue posible leer el Excel. Verifica que la primera hoja contenga "
        "el reporte y que el archivo no este protegido."
    ) from last_error


def read_frame(contents: bytes, filename: str) -> Tuple[pd.DataFrame, str]:
    detected = detect_format(filename, contents)
    if detected == "csv":
        return _read_csv(contents), detected
    if detected == "xlsx":
        return _read_excel(contents, ("openpyxl", "xlrd")), detected
    if detected == "xls":
        return _read_excel(contents, ("xlrd", "openpyxl")), detected
    raise DataValidationError("Formato no soportado: {}".format(detected))


def _clean_columns(columns) -> List[str]:
    cleaned = []
    for column in columns:
        name = str(column).replace("\ufeff", "").strip()
        cleaned.append(config.COLUMN_FIXES.get(name, name))
    return cleaned


def _derive_incidentes(frame: pd.DataFrame) -> pd.DataFrame:
    output = frame.copy()
    if "resolved_at" in output.columns:
        output["mttr_hours"] = (
            (output["resolved_at"] - output["opened_at"]).dt.total_seconds()
            / 3600.0
        )
    else:
        output["mttr_hours"] = pd.Series(
            pd.NA, index=output.index, dtype="Float64"
        )
    output["mttr_hours"] = output["mttr_hours"].where(output["mttr_hours"] >= 0)
    output["opened_date"] = output["opened_at"].dt.normalize()
    output["opened_day"] = output["opened_at"].dt.date
    output["hour"] = output["opened_at"].dt.hour
    output["weekday_num"] = output["opened_at"].dt.dayofweek
    output["weekday"] = output["weekday_num"].map(
        dict(enumerate(config.WEEKDAYS_ES))
    )
    output["app"] = (
        output["u_business_application"]
        .astype("string")
        .fillna("No especificada")
    )
    output["priority"] = (
        output["priority"].astype("string").fillna("No especificada")
    )
    output["assignment_group"] = (
        output["assignment_group"].astype("string").fillna("No especificado")
    )
    output["contact_type"] = (
        output["contact_type"].astype("string").fillna("No especificado")
    )
    output["city"] = (
        output["location.city"].astype("string").fillna("No especificada")
    )
    output["resolution_category"] = (
        output["u_resolution_category"]
        .astype("string")
        .fillna("Sin categoría")
    )
    output["state"] = (
        output["state"].astype("string").fillna("No especificado")
    )
    output["tsa"] = (
        output["TSA Activo"].astype("string").fillna("No especificado")
        if "TSA Activo" in output.columns
        else pd.Series("No especificado", index=output.index, dtype="string")
    )
    output["app_criticality"] = (
        output["App_Criticality"].astype("string").fillna("No especificada")
        if "App_Criticality" in output.columns
        else pd.Series("No especificada", index=output.index, dtype="string")
    )
    output["is_closed"] = output["state"].str.lower().eq("closed")
    return output


DERIVERS = {"incidentes": _derive_incidentes}


def normalize_bytes(
    contents: bytes, filename: str, profile_name: str
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    profile = config.get_profile(profile_name)
    frame, detected = read_frame(contents, filename)
    frame.columns = _clean_columns(list(frame.columns))
    frame = frame.dropna(how="all").reset_index(drop=True)
    if frame.empty:
        raise DataValidationError("El archivo no contiene filas para analizar.")

    missing = [
        column
        for column in profile.get("required_columns", [])
        if column not in frame.columns
    ]
    if missing:
        raise DataValidationError(
            "El archivo no contiene las columnas requeridas: "
            + ", ".join(missing)
        )

    for column in profile.get("date_columns", []):
        if column in frame.columns:
            frame[column] = pd.to_datetime(frame[column], errors="coerce")

    original_rows = int(len(frame))
    invalid_dates = 0
    if "opened_at" in frame.columns:
        invalid_dates = int(frame["opened_at"].isna().sum())
        if invalid_dates:
            frame = frame.loc[frame["opened_at"].notna()].copy()
        if frame.empty:
            raise DataValidationError(
                "Ninguna fila tiene una fecha de apertura (opened_at) valida."
            )

    deriver = DERIVERS.get(profile.get("deriver") or "")
    if deriver is not None:
        frame = deriver(frame)

    if "reassignment_count" in frame.columns:
        frame["reassignment_count"] = pd.to_numeric(
            frame["reassignment_count"], errors="coerce"
        )
    if "Añejamiento" in frame.columns:
        frame["Añejamiento"] = pd.to_numeric(
            frame["Añejamiento"], errors="coerce"
        )

    metadata: Dict[str, Any] = {
        "source": filename,
        "rows": int(len(frame)),
        "original_rows": original_rows,
        "invalid_dates": invalid_dates,
        "columns": int(len(frame.columns)),
        "detected_format": detected,
    }
    if "opened_at" in frame.columns and not frame.empty:
        metadata["min_date"] = frame["opened_at"].min().date().isoformat()
        metadata["max_date"] = frame["opened_at"].max().date().isoformat()
    return frame, metadata


def _plain_frame(frame: pd.DataFrame) -> pd.DataFrame:
    output = frame.copy()
    for column in output.columns:
        dtype = str(output[column].dtype)
        if dtype == "string":
            output[column] = output[column].astype(object).where(
                output[column].notna(), None
            )
        elif dtype in (
            "Float64",
            "Float32",
            "Int64",
            "Int32",
            "UInt64",
            "UInt32",
        ):
            output[column] = output[column].astype("float64")
        elif dtype == "boolean":
            output[column] = output[column].astype(object).where(
                output[column].notna(), None
            )
    return output


def write_base_dataset(section: Dict[str, Any], frame: pd.DataFrame) -> None:
    import dataiku  # type: ignore

    dataset_id = section.get("dataset_base")
    if not dataset_id:
        raise DataValidationError(
            "La seccion {} no tiene dataset base.".format(
                section.get("seccion_id")
            )
        )
    dataiku.Dataset(dataset_id).write_with_schema(_plain_frame(frame))


def run_ingesta(rid: str, folder=None) -> Dict[str, Any]:
    folder = storage.get_folder(folder=folder)
    section = config.get_report(rid)
    paths = storage.section_paths(rid)
    estado = storage.read_json(folder, paths["estado"]) or {}
    run = dict(estado.get("run") or {})

    if not run.get("file_path"):
        latest = storage.read_json(folder, paths["latest"]) or {}
        run = {
            "file_path": latest.get("path"),
            "content_hash": latest.get("content_hash"),
            "original_name": latest.get("original_name"),
            "uploaded_at": latest.get("uploaded_at"),
        }
    if not run.get("file_path"):
        raise DataValidationError(
            "No hay archivo cargado para {}.".format(rid)
        )

    metadata: Dict[str, Any] = {}
    try:
        raw = storage.read_bytes(folder, run["file_path"])
        expected = run.get("content_hash")
        if expected and hashlib.sha256(raw).hexdigest() != expected:
            raise DataValidationError(
                "El archivo cambio desde que se solicito el proceso. "
                "Vuelve a ejecutar."
            )
        frame, metadata = normalize_bytes(
            raw, run.get("original_name") or run["file_path"], section["perfil"]
        )
        write_base_dataset(section, frame)
        estado.update(
            {
                "status": "procesando",
                "file_name": run.get("original_name"),
                "job_id": estado.get("job_id"),
                "message": "Ingesta completada; esperando el resto de la cadena.",
                "updated_at": storage.now(),
                "ingesta": {
                    "rows": int(len(frame)),
                    "columns": int(len(frame.columns)),
                    "format": metadata.get("detected_format"),
                    "content_hash": run.get("content_hash"),
                    "finished_at": storage.now(),
                },
            }
        )
        storage.write_json(folder, paths["estado"], estado)
        storage.append_audit(
            folder,
            paths["audit"],
            "ingested",
            rid=rid,
            file=run.get("original_name"),
            hash=run.get("content_hash"),
            rows=int(len(frame)),
        )
        return metadata
    except Exception as exc:
        estado.update(
            {
                "status": "error",
                "file_name": run.get("original_name"),
                "message": str(exc),
                "finished_at": storage.now(),
                "updated_at": storage.now(),
            }
        )
        storage.write_json(folder, paths["estado"], estado)
        storage.append_audit(
            folder,
            paths["audit"],
            "error",
            rid=rid,
            file=run.get("original_name"),
            hash=run.get("content_hash"),
            detail=str(exc),
        )
        raise
