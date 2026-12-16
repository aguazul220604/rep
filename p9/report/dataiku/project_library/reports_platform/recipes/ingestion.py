# -*- coding: utf-8 -*-
"""Lectura, deteccion de formato, normalizacion y receta de ingesta."""

from __future__ import annotations

import io
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from pandas.api import types as ptypes

from .. import config, storage
from . import datasets
from .errors import DataValidationError

_plain_frame = datasets.plain_frame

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


def normalize_dataframe(
    frame: pd.DataFrame,
    filename: str = "dataset",
    detected_format: str = "dataset",
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    if frame is None:
        raise DataValidationError("No hay datos para analizar.")
    frame = frame.copy()
    frame.columns = _clean_columns(list(frame.columns))
    frame = frame.dropna(how="all").reset_index(drop=True)
    if frame.empty:
        raise DataValidationError("El archivo no contiene filas para analizar.")

    detected_dates = _detect_date_columns(frame)
    _coerce_dates(frame, detected_dates)

    original_rows = int(len(frame))
    metadata: Dict[str, Any] = {
        "source": filename,
        "rows": int(len(frame)),
        "original_rows": original_rows,
        "invalid_dates": 0,
        "columns": int(len(frame.columns)),
        "detected_format": detected_format,
    }
    metadata.update(_date_metadata(frame))
    return frame, metadata


def normalize_bytes(
    contents: bytes, filename: str
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    frame, detected = read_frame(contents, filename)
    return normalize_dataframe(frame, filename, detected)


def write_base_dataset(section: Dict[str, Any], frame: pd.DataFrame) -> None:
    dataset_id = section.get("dataset_base")
    if not dataset_id:
        raise DataValidationError(
            "La seccion {} no tiene dataset base.".format(
                section.get("seccion_id")
            )
        )
    datasets.write_dataset(dataset_id, frame)


def run_ingesta(rid: str, folder=None) -> Dict[str, Any]:
    folder = storage.get_folder(folder=folder)
    section = config.get_report(rid)
    paths = storage.section_paths(rid)
    estado = storage.read_json(folder, paths["estado"]) or {}
    run = dict(estado.get("run") or {})
    dataset_name = run.get("dataset")
    if not dataset_name:
        selection = storage.read_json(folder, paths["gate_selection"]) or {}
        if isinstance(selection, dict):
            dataset_name = selection.get("dataset")
    if not dataset_name:
        raise DataValidationError(
            "No hay dataset aprobado de Data Gate para {}.".format(rid)
        )
    dataset_name = str(dataset_name)

    metadata: Dict[str, Any] = {}
    try:
        try:
            raw_frame = datasets.read_dataset(dataset_name, ignore_flow=True)
        except Exception as exc:
            raise DataValidationError(
                "No se pudo leer el dataset '{}' de Data Gate: {}".format(
                    dataset_name, exc
                )
            ) from exc
        frame, metadata = normalize_dataframe(
            raw_frame, filename=dataset_name, detected_format="dataset"
        )
        metadata["dataset"] = dataset_name
        write_base_dataset(section, frame)
        estado.update(
            {
                "status": "procesando",
                "source": "datagate",
                "dataset_gate": dataset_name,
                "file_name": dataset_name,
                "job_id": estado.get("job_id"),
                "message": "Ingesta completada; esperando el resto de la cadena.",
                "updated_at": storage.now(),
                "ingesta": {
                    "rows": int(len(frame)),
                    "columns": int(len(frame.columns)),
                    "format": metadata.get("detected_format"),
                    "dataset": dataset_name,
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
            file=dataset_name,
            rows=int(len(frame)),
        )
        return metadata
    except Exception as exc:
        estado.update(
            {
                "status": "error",
                "source": "datagate",
                "dataset_gate": dataset_name,
                "file_name": dataset_name,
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
            file=dataset_name,
            detail=str(exc),
        )
        raise
