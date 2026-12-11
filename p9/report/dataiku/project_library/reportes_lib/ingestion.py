# -*- coding: utf-8 -*-
"""Lectura, deteccion de formato, normalizacion y receta de ingesta."""

from __future__ import annotations

import hashlib
import io
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from pandas.api import types as ptypes

from . import config, storage


class DataValidationError(ValueError):
    """Error de negocio mostrado al usuario cuando el archivo no es valido."""


DATE_DETECTION_SAMPLE = 200
DATE_DETECTION_THRESHOLD = 0.95
DATE_MIN_YEAR = 1900
DATE_MAX_YEAR = 2100
_DATE_LIKE_PATTERN = re.compile(r"\d\D\d")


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


def _is_text_series(series: pd.Series) -> bool:
    return bool(
        ptypes.is_object_dtype(series) or ptypes.is_string_dtype(series)
    )


def _looks_like_date_text(values: pd.Series) -> bool:
    text = values.astype(str).str.strip()
    if text.empty:
        return False
    matches = text.str.contains(_DATE_LIKE_PATTERN, na=False, regex=True)
    return bool(matches.mean() >= DATE_DETECTION_THRESHOLD)


def _detect_date_columns(frame: pd.DataFrame, exclude=()) -> List[Any]:
    """Detecta columnas de fecha por contenido, sin depender del nombre."""
    excluded = {str(column) for column in exclude}
    detected: List[Any] = []
    for column in frame.columns:
        if str(column) in excluded:
            continue
        series = frame[column]
        if ptypes.is_datetime64_any_dtype(series):
            detected.append(column)
            continue
        if not _is_text_series(series):
            continue
        non_null = series.dropna()
        if non_null.empty:
            continue
        sample = non_null.astype(str).head(DATE_DETECTION_SAMPLE)
        if not _looks_like_date_text(sample):
            continue
        parsed_sample = pd.to_datetime(
            sample, errors="coerce", format="mixed"
        )
        if parsed_sample.notna().mean() < DATE_DETECTION_THRESHOLD:
            continue
        years = parsed_sample.dropna().dt.year
        if (
            years.empty
            or years.min() < DATE_MIN_YEAR
            or years.max() > DATE_MAX_YEAR
        ):
            continue
        parsed_full = pd.to_datetime(
            non_null.astype(str), errors="coerce", format="mixed"
        )
        if parsed_full.notna().mean() < DATE_DETECTION_THRESHOLD:
            continue
        detected.append(column)
    return detected


def _coerce_dates(frame: pd.DataFrame, columns) -> None:
    for column in columns:
        if column not in frame.columns:
            continue
        series = frame[column]
        if ptypes.is_datetime64_any_dtype(series):
            continue
        if _is_text_series(series):
            frame[column] = pd.to_datetime(
                series, errors="coerce", format="mixed"
            )
        else:
            frame[column] = pd.to_datetime(series, errors="coerce")


def _date_metadata(
    frame: pd.DataFrame, preferred=()
) -> Dict[str, Any]:
    date_columns = [
        column
        for column in frame.columns
        if ptypes.is_datetime64_any_dtype(frame[column])
    ]
    if not date_columns:
        return {}
    ordered = [column for column in preferred if column in date_columns]
    ordered.extend(
        column for column in date_columns if column not in ordered
    )
    primary = ordered[0]
    series = frame[primary].dropna()
    metadata: Dict[str, Any] = {
        "date_columns": [str(column) for column in date_columns]
    }
    if not series.empty:
        metadata["min_date"] = series.min().date().isoformat()
        metadata["max_date"] = series.max().date().isoformat()
    return metadata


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

    declared_dates = list(profile.get("date_columns", []))
    if profile.get("auto_detect_dates", True):
        detected_dates = _detect_date_columns(frame, exclude=declared_dates)
    else:
        detected_dates = []
    _coerce_dates(frame, declared_dates)
    _coerce_dates(frame, detected_dates)

    original_rows = int(len(frame))
    invalid_dates = 0
    required_dates = [
        column
        for column in profile.get("required_date_columns", [])
        if column in frame.columns
    ]
    if required_dates:
        invalid_mask = frame[required_dates].isna().any(axis=1)
        invalid_dates = int(invalid_mask.sum())
        if invalid_dates:
            frame = frame.loc[~invalid_mask].copy()
        if frame.empty:
            raise DataValidationError(
                "Ninguna fila tiene fechas validas en: "
                + ", ".join(str(column) for column in required_dates)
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
    metadata.update(
        _date_metadata(
            frame,
            preferred=required_dates + declared_dates,
        )
    )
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
