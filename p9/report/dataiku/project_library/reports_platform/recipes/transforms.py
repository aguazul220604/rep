# -*- coding: utf-8 -*-
"""Operaciones puras reutilizables para recetas Python del Flow."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd

from .errors import DataValidationError

DEFAULT_CATEGORY = "No especificada"

_UNIT_DIVISORS = {
    "seconds": 1.0,
    "minutes": 60.0,
    "hours": 3600.0,
    "days": 86400.0,
}


def slugify(value: Any) -> str:
    """Convierte un texto en un identificador ascii seguro."""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return text or "valor"


def normalize_text(
    series: pd.Series,
    *,
    lower: bool = False,
    strip_accents: bool = False,
) -> pd.Series:
    """Normaliza una serie de texto: nulos a vacio, trim y opciones."""
    text = series.astype("string").fillna("")
    if strip_accents:
        text = text.map(
            lambda value: "".join(
                char
                for char in unicodedata.normalize("NFKD", value)
                if not unicodedata.combining(char)
            )
        )
    text = text.astype(str).str.strip()
    if lower:
        text = text.str.lower()
    return text


def _normalized_keys(
    mapping: Dict[Any, Any], case_sensitive: bool
) -> Dict[Any, Any]:
    if case_sensitive:
        return dict(mapping)
    result: Dict[Any, Any] = {}
    for key, value in mapping.items():
        result[str(key).strip().lower()] = value
    return result


def map_values(
    series: pd.Series,
    mapping: Dict[Any, Any],
    default: Any,
    case_sensitive: bool = False,
) -> pd.Series:
    """Mapea valores de una serie usando un diccionario configurado."""
    lookup = _normalized_keys(mapping or {}, case_sensitive)
    if case_sensitive:
        keys = series.astype("string").fillna("")
    else:
        keys = (
            series.astype("string").fillna("").str.strip().str.lower()
        )
    mapped = keys.map(
        lambda value: lookup.get(value, default)
    )
    return mapped.fillna(default)


def contains_map(
    series: pd.Series,
    rules: List[Dict[str, Any]],
    default: Any,
    case_sensitive: bool = False,
) -> pd.Series:
    """Asigna el valor de la primera regla `contains` que coincida."""
    text = series.astype("string").fillna("")
    if not case_sensitive:
        text = text.str.lower()
    result = pd.Series(default, index=series.index, dtype="object")
    assigned = pd.Series(False, index=series.index)
    for rule in rules or []:
        needle = str(rule.get("contains") or "")
        if not needle:
            continue
        value = rule.get("value", default)
        if not case_sensitive:
            needle = needle.lower()
        mask = text.str.contains(needle, regex=False, na=False) & ~assigned
        result = result.mask(mask, value)
        assigned = assigned | mask
    return result


def ensure_column(
    frame: pd.DataFrame,
    canonical: str,
    aliases: Iterable[str] = (),
) -> pd.DataFrame:
    """Crea `canonical` copiando la primera columna alias presente."""
    if canonical in frame.columns:
        return frame
    if isinstance(aliases, str):
        aliases = [aliases]
    for name in aliases or []:
        if name in frame.columns:
            frame[canonical] = frame[name]
            break
    return frame


def to_datetime(series: Any) -> pd.Series:
    """Convierte una serie a datetime coercitivo."""
    return pd.to_datetime(series, errors="coerce")


def duration_hours(
    start: Any,
    end: Any,
    *,
    unit: str = "hours",
    non_negative: bool = True,
) -> pd.Series:
    """Calcula la duracion entre dos fechas en la unidad indicada."""
    delta = to_datetime(end) - to_datetime(start)
    total = delta.dt.total_seconds()
    divisor = _UNIT_DIVISORS.get(str(unit), 3600.0)
    values = total / divisor
    if non_negative:
        values = values.where(total >= 0)
    return values


def bucketize(
    series: pd.Series,
    edges: List[Any],
    labels: Optional[List[str]] = None,
    default: str = DEFAULT_CATEGORY,
) -> pd.Series:
    """Agrupa una serie numerica en rangos segun los bordes indicados."""
    numeric = pd.to_numeric(series, errors="coerce")
    parsed_edges = sorted(
        float(edge) for edge in edges or [] if edge is not None
    )
    if not parsed_edges:
        return pd.Series(default, index=series.index, dtype="object")
    bucket_labels = list(labels or [])
    if len(bucket_labels) < len(parsed_edges) + 1:
        bucket_labels = [
            "{} - {}".format(
                int(parsed_edges[index - 1]) if index else 0,
                int(parsed_edges[index]) - 1,
            )
            for index in range(len(parsed_edges))
        ] + [">{:g}".format(parsed_edges[-1])]
    output = pd.Series(default, index=series.index, dtype="object")
    for index, edge in enumerate(parsed_edges):
        mask = numeric <= edge
        if index == 0:
            output = output.mask(
                mask & numeric.notna(), bucket_labels[index]
            )
        else:
            previous = parsed_edges[index - 1]
            mask = mask & (numeric > previous)
            output = output.mask(mask, bucket_labels[index])
    last = numeric > parsed_edges[-1]
    output = output.mask(last, bucket_labels[len(parsed_edges)])
    return output


def dedupe(
    frame: pd.DataFrame,
    keys: Iterable[str],
    keep: str = "last",
) -> pd.DataFrame:
    """Elimina duplicados usando la primera clave presente en el frame."""
    if isinstance(keys, str):
        candidates = [keys]
    else:
        candidates = list(keys or [])
    for column in candidates:
        if column in frame.columns:
            return frame.drop_duplicates(
                subset=[column], keep=keep
            ).reset_index(drop=True)
    return frame


def unpivot(
    frame: pd.DataFrame,
    fields: Iterable[str],
    *,
    var: str = "variable",
    value: str = "value",
    labels: Optional[Dict[str, str]] = None,
) -> pd.DataFrame:
    """Convierte columnas anchas en filas (wide -> long)."""
    if frame is None:
        raise DataValidationError("No hay datos para aplicar unpivot.")
    if isinstance(fields, str):
        fields = [fields]
    selected = [name for name in fields or [] if name in frame.columns]
    if not selected:
        raise DataValidationError(
            "Ninguna columna de unpivot existe en el frame."
        )
    id_vars = [name for name in frame.columns if name not in selected]
    output = frame.melt(
        id_vars=id_vars,
        value_vars=selected,
        var_name=var,
        value_name=value,
    )
    if labels:
        output[var] = output[var].map(
            lambda name: labels.get(name, name)
        )
    return output
