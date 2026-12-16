# -*- coding: utf-8 -*-
"""Lectura y escritura de datasets DSS para recetas Python del Flow."""

from __future__ import annotations

from typing import Iterable, List

import pandas as pd

from .errors import DataValidationError, FlowDataError


def plain_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Convierte dtypes de pandas a tipos seguros para write_with_schema."""
    if frame is None:
        raise DataValidationError("No hay datos para escribir.")
    output = frame.copy()
    for column in output.columns:
        dtype = str(output[column].dtype)
        if dtype in ("string", "string[python]", "string[pyarrow]"):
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


def require_columns(
    frame: pd.DataFrame, columns: Iterable[str]
) -> None:
    """Valida que el frame contenga las columnas indicadas."""
    if frame is None:
        raise DataValidationError("No hay datos para analizar.")
    if isinstance(columns, str):
        columns = [columns]
    wanted: List[str] = []
    for column in columns or []:
        name = str(column)
        if name not in wanted:
            wanted.append(name)
    missing = [name for name in wanted if name not in frame.columns]
    if missing:
        raise DataValidationError(
            "Faltan columnas requeridas: {}".format(", ".join(missing))
        )


def _dataset(dataset_id: str, ignore_flow: bool = False):
    if not dataset_id:
        raise FlowDataError("El identificador del dataset es obligatorio.")
    try:
        import dataiku  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Dataiku no esta disponible. Las funciones de lectura/escritura "
            "solo pueden usarse dentro de una receta de DSS."
        ) from exc
    return dataiku.Dataset(dataset_id, ignore_flow=ignore_flow)


def read_dataset(dataset_id: str, ignore_flow: bool = False) -> pd.DataFrame:
    """Lee un dataset de DSS como DataFrame."""
    return _dataset(dataset_id, ignore_flow=ignore_flow).get_dataframe()


def write_dataset(dataset_id: str, frame: pd.DataFrame) -> None:
    """Escribe un DataFrame en un dataset de DSS con schema."""
    if frame is None:
        raise DataValidationError(
            "No hay datos para escribir en {}.".format(dataset_id)
        )
    _dataset(dataset_id).write_with_schema(plain_frame(frame))
