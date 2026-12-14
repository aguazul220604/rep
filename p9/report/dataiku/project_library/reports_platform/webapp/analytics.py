# -*- coding: utf-8 -*-
"""Consultas, filtros y tabla paginada del dashboard.

DuckDB se usa solo para consultar/filtrar/agregar el dataset terminal al vuelo
en la webapp; el procesamiento de negocio vive en las recetas del Flow.
"""

from __future__ import annotations

import math
import re
import threading
import time
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

import duckdb
import pandas as pd
from pandas.api import types as ptypes

from .. import config
from . import panel


class DataNotReadyError(RuntimeError):
    """El reporte no tiene un dataset terminal listo para consultarse."""


_CACHE: Dict[Any, tuple] = {}
_SAMPLE_CACHE: Dict[Any, Dict[str, Any]] = {}
_SCHEMA_CACHE: Dict[str, List[str]] = {}
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
        _SAMPLE_CACHE.clear()
        _SCHEMA_CACHE.clear()


def _terminal_context(rid: str, folder=None) -> tuple[str, Dict[str, Any], tuple]:
    section = panel.get_section(rid, folder=folder)
    estado = panel.section_status(rid, folder=folder)
    terminal = estado.get("dataset_terminal") or section.get("dataset_terminal")
    if estado.get("status") != panel.ESTADO_LISTO or not terminal:
        raise DataNotReadyError(
            "El reporte {} no tiene una ejecución terminada. "
            "Carga el archivo y ejecuta el proceso.".format(rid)
        )
    key = (str(terminal), estado.get("finished_at"), estado.get("updated_at"))
    return str(terminal), estado, key


def _read_dataset(
    name: str,
    columns: Optional[Iterable[str]] = None,
    sampling: Optional[str] = None,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    import dataiku  # type: ignore

    kwargs: Dict[str, Any] = {"skip_additional_data_checks": True}
    if columns:
        kwargs["columns"] = [str(column) for column in columns]
    if sampling:
        kwargs["sampling"] = str(sampling)
    if limit:
        kwargs["limit"] = int(limit)
    return dataiku.Dataset(name).get_dataframe(**kwargs)


def _dataset_column_names(name: str) -> Optional[List[str]]:
    with _CACHE_LOCK:
        cached = _SCHEMA_CACHE.get(name)
    if cached is not None:
        return cached
    try:
        import dataiku  # type: ignore

        schema = dataiku.Dataset(name).read_schema()
        columns = [
            str(item.get("name"))
            for item in schema.get("columns") or []
            if item.get("name")
        ]
    except Exception:
        return None
    with _CACHE_LOCK:
        _SCHEMA_CACHE[name] = columns
    return columns


def _dss_kind(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if any(
        token in value
        for token in (
            "int",
            "long",
            "short",
            "byte",
            "float",
            "double",
            "decimal",
            "numeric",
            "number",
        )
    ):
        return "numeric"
    if "date" in value or "time" in value:
        return "date"
    return "categorical"


def dataset_schema(rid: str, folder=None) -> List[Dict[str, Any]]:
    """Esquema ligero del dataset terminal, sin cargar sus filas."""
    section = panel.get_section(rid, folder=folder)
    estado = panel.section_status(rid, folder=folder)
    terminal = estado.get("dataset_terminal") or section.get("dataset_terminal")
    if not terminal:
        return []
    try:
        import dataiku  # type: ignore

        schema = dataiku.Dataset(str(terminal)).read_schema()
    except Exception:
        return []
    result: List[Dict[str, Any]] = []
    for item in schema.get("columns") or []:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        dtype = str(item.get("type") or "")
        result.append(
            {"name": name, "kind": _dss_kind(dtype), "dtype": dtype}
        )
    return result


def _filter_columns(
    name: str, columns: Optional[Iterable[str]]
) -> Optional[List[str]]:
    requested = [str(column) for column in columns or [] if column]
    if not requested:
        return None
    known = _dataset_column_names(name)
    if not known:
        return None
    known_set = set(known)
    filtered = [column for column in dict.fromkeys(requested) if column in known_set]
    return filtered or None


def _cache_frame(key: Any, frame: pd.DataFrame, now: float) -> None:
    with _CACHE_LOCK:
        if len(_CACHE) >= 8:
            _CACHE.clear()
        _CACHE[key] = (now, frame)


def load_terminal_frame(rid: str, folder=None) -> pd.DataFrame:
    terminal, _estado, key = _terminal_context(rid, folder=folder)
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] <= config.DASHBOARD_CACHE_TTL_SECONDS:
            return cached[1]
    frame = _read_dataset(terminal)
    _cache_frame(key, frame, now)
    return frame


def load_chart_frame(
    rid: str,
    columns: Optional[Iterable[str]] = None,
    folder=None,
) -> pd.DataFrame:
    terminal, _estado, key = _terminal_context(rid, folder=folder)
    selected = _filter_columns(terminal, columns)
    if not selected:
        return load_terminal_frame(rid, folder=folder)
    cache_key = (key, tuple(selected))
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
        if cached and now - cached[0] <= config.DASHBOARD_CACHE_TTL_SECONDS:
            return cached[1]
    frame = _read_dataset(terminal, columns=selected)
    _cache_frame(cache_key, frame, now)
    return frame


def terminal_version(rid: str, folder=None) -> tuple:
    _terminal, _estado, key = _terminal_context(rid, folder=folder)
    return key


def _dataset_total(estado: Dict[str, Any]) -> Optional[int]:
    rows = estado.get("rows")
    if rows is None:
        terminal = estado.get("dataset_terminal")
        base = estado.get("dataset_base")
        if terminal and base and str(terminal) != str(base):
            return None
        rows = (estado.get("ingesta") or {}).get("rows")
    try:
        return int(rows) if rows is not None else None
    except (TypeError, ValueError):
        return None


def load_table_sample(rid: str, folder=None) -> Dict[str, Any]:
    terminal, estado, key = _terminal_context(rid, folder=folder)
    now = time.time()
    with _CACHE_LOCK:
        cached = _SAMPLE_CACHE.get(key)
        if cached and now - cached["loaded_at"] <= config.DASHBOARD_CACHE_TTL_SECONDS:
            return cached
    frame = _read_dataset(
        terminal,
        sampling=config.TABLE_SAMPLE_SAMPLING,
        limit=config.TABLE_SAMPLE_ROWS,
    )
    result = {
        "frame": frame,
        "profile": column_profile(frame),
        "is_sample": True,
        "sample_size": int(len(frame)),
        "dataset_total": _dataset_total(estado),
        "loaded_at": now,
    }
    with _CACHE_LOCK:
        if len(_SAMPLE_CACHE) >= 8:
            _SAMPLE_CACHE.clear()
        _SAMPLE_CACHE[key] = result
    return result


def _kind(series: pd.Series, row_count: int) -> str:
    if ptypes.is_datetime64_any_dtype(series):
        return "date"
    if ptypes.is_bool_dtype(series):
        return "categorical"
    if ptypes.is_numeric_dtype(series):
        return "numeric"
    try:
        unique = int(series.nunique(dropna=True))
    except Exception:
        unique = 0
    threshold = max(20, int(max(row_count, 1) * 0.05))
    return "categorical" if unique <= threshold else "text"


def column_profile(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    row_count = int(len(frame))
    result: List[Dict[str, Any]] = []
    for name in frame.columns:
        series = frame[name]
        try:
            unique = int(series.nunique(dropna=True))
        except Exception:
            unique = 0
        result.append(
            {
                "name": str(name),
                "dtype": str(series.dtype),
                "kind": _kind(series, row_count),
                "unique": unique,
            }
        )
    return result


def _kinds(frame: pd.DataFrame) -> Dict[str, str]:
    return {item["name"]: str(item["kind"]) for item in column_profile(frame)}


def _plain_for_duck(frame: pd.DataFrame) -> pd.DataFrame:
    plain = frame.copy()
    for name in plain.columns:
        dtype = str(plain[name].dtype)
        if dtype in ("string", "string[python]", "string[pyarrow]"):
            plain[name] = plain[name].astype(object).where(
                plain[name].notna(), None
            )
        elif dtype in (
            "Float64",
            "Float32",
            "Int64",
            "Int32",
            "UInt64",
            "UInt32",
        ):
            plain[name] = plain[name].astype("float64")
        elif dtype == "boolean":
            plain[name] = plain[name].astype(object).where(
                plain[name].notna(), None
            )
    return plain


def _quote(name: str) -> str:
    return '"{}"'.format(str(name).replace('"', '""'))


def _normalize_filters(filters: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    filters = filters if isinstance(filters, dict) else {}
    values = dict(filters.get("values") or {})
    dates = dict(filters.get("dates") or {})
    search = str(filters.get("search") or "").strip()
    for key, value in filters.items():
        if key in ("search", "values", "dates"):
            continue
        if isinstance(value, list):
            values.setdefault(key, value)
        elif isinstance(value, dict) and ("from" in value or "to" in value):
            dates.setdefault(key, value)
    return {"search": search, "values": values, "dates": dates}


def _where_clause(
    frame: pd.DataFrame, filters: Optional[Dict[str, Any]]
) -> tuple[str, List[Any]]:
    normalized = _normalize_filters(filters)
    clauses: List[str] = []
    params: List[Any] = []
    columns = set(frame.columns)

    for field, values in normalized["values"].items():
        if field not in columns:
            raise ValueError("Columna desconocida: {}".format(field))
        clean = [value for value in values if value not in (None, "")]
        if not clean:
            continue
        placeholders = ", ".join("?" for _ in clean)
        clauses.append(
            "CAST({} AS VARCHAR) IN ({})".format(
                _quote(field), placeholders
            )
        )
        params.extend(str(value) for value in clean)

    for field, bounds in normalized["dates"].items():
        if field not in columns:
            raise ValueError("Columna desconocida: {}".format(field))
        start = str((bounds or {}).get("from") or "").strip()
        end = str((bounds or {}).get("to") or "").strip()
        if start:
            clauses.append(
                "CAST({} AS DATE) >= CAST(? AS DATE)".format(_quote(field))
            )
            params.append(start)
        if end:
            clauses.append(
                "CAST({} AS DATE) <= CAST(? AS DATE)".format(_quote(field))
            )
            params.append(end)

    search = normalized["search"]
    if search:
        kinds = _kinds(frame)
        text_columns = [
            name
            for name in frame.columns
            if kinds.get(str(name)) in ("categorical", "text")
        ]
        if text_columns:
            like = "%{}%".format(search.lower())
            parts = [
                "LOWER(CAST({} AS VARCHAR)) LIKE ?".format(_quote(name))
                for name in text_columns
            ]
            clauses.append("(" + " OR ".join(parts) + ")")
            params.extend([like] * len(text_columns))

    if not clauses:
        return "", params
    return " WHERE " + " AND ".join(clauses), params


def filter_frame(
    frame: pd.DataFrame, filters: Optional[Dict[str, Any]] = None
) -> pd.DataFrame:
    if frame is None or frame.empty:
        return frame
    where, params = _where_clause(frame, filters)
    if not where:
        return frame.copy()
    connection = duckdb.connect(database=":memory:")
    try:
        connection.register("reporte", _plain_for_duck(frame))
        result = connection.execute(
            "SELECT * FROM reporte" + where, params
        ).df()
    finally:
        connection.close()
    return result


def distinct_values(
    frame: pd.DataFrame, column: str, limit: int = 100
) -> List[Any]:
    if frame is None or frame.empty or column not in frame.columns:
        return []
    series = frame[column].dropna()
    if series.empty:
        return []
    if ptypes.is_datetime64_any_dtype(series):
        values = series.dt.strftime("%Y-%m-%d").unique().tolist()
    elif ptypes.is_bool_dtype(series):
        values = series.astype(bool).unique().tolist()
    else:
        values = series.astype(str).unique().tolist()
    try:
        values = sorted(values)
    except TypeError:
        values = sorted(values, key=lambda item: str(item))
    return values[: max(1, int(limit))]


def _as_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _condition_mask(
    series: pd.Series, op: str, value: Any
) -> pd.Series:
    if op == "contains":
        return series.astype(str).str.contains(
            str(value if value is not None else ""),
            case=False,
            na=False,
            regex=False,
        )
    if ptypes.is_numeric_dtype(series):
        try:
            target = float(value)
        except (TypeError, ValueError):
            target = value
        candidates = {"==": series.eq, "!=": series.ne,
                      ">": series.gt, ">=": series.ge,
                      "<": series.lt, "<=": series.le}
        return candidates[op](target)
    text = series.astype(str)
    target_text = str(value if value is not None else "")
    if op == "==":
        return text.eq(target_text)
    if op == "!=":
        return text.ne(target_text)
    if op == ">":
        return text.gt(target_text)
    if op == ">=":
        return text.ge(target_text)
    if op == "<":
        return text.lt(target_text)
    return text.le(target_text)


def _text_series(series: pd.Series) -> pd.Series:
    return series.astype("string").fillna("").astype(str).str.strip()


def _map_series(
    series: pd.Series,
    mapping: Dict[Any, Any],
    default: Any,
    case_sensitive: bool = False,
) -> pd.Series:
    lookup: Dict[Any, Any] = {}
    for key, value in (mapping or {}).items():
        lookup[str(key)] = value
    if case_sensitive:
        keys = _text_series(series)
    else:
        lookup = {str(key).strip().lower(): value for key, value in lookup.items()}
        keys = _text_series(series).str.lower()
    return keys.map(lambda value: lookup.get(value, default)).fillna(default)


def _contains_map(
    series: pd.Series,
    rules: List[Dict[str, Any]],
    default: Any,
    case_sensitive: bool = False,
) -> pd.Series:
    text = _text_series(series)
    if not case_sensitive:
        text = text.str.lower()
    result = pd.Series(default, index=series.index, dtype="object")
    assigned = pd.Series(False, index=series.index)
    for rule in rules or []:
        needle = str(rule.get("contains") or "")
        if not needle:
            continue
        if not case_sensitive:
            needle = needle.lower()
        mask = text.str.contains(needle, regex=False, na=False) & ~assigned
        result = result.mask(mask, rule.get("value", default))
        assigned = assigned | mask
    return result


def _regex_map(
    series: pd.Series,
    rules: List[Dict[str, Any]],
    default: Any,
    case_sensitive: bool = False,
) -> pd.Series:
    text = _text_series(series)
    flags = 0 if case_sensitive else re.IGNORECASE
    result = pd.Series(default, index=series.index, dtype="object")
    assigned = pd.Series(False, index=series.index)
    for rule in rules or []:
        pattern = str(rule.get("pattern") or "")
        if not pattern:
            continue
        mask = text.str.contains(pattern, regex=True, flags=flags, na=False) & ~assigned
        result = result.mask(mask, rule.get("value", default))
        assigned = assigned | mask
    return result


def _bucketize(
    series: pd.Series, edges: List[Any], labels: List[str]
) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    parsed = sorted(float(edge) for edge in edges or [])
    if not parsed:
        return pd.Series(None, index=series.index, dtype="object")
    bucket_labels = list(labels or [])
    if len(bucket_labels) < len(parsed) + 1:
        bucket_labels = [
            "{} - {}".format(
                int(parsed[index - 1]) if index else 0,
                int(parsed[index]) - 1,
            )
            for index in range(len(parsed))
        ] + [">{:g}".format(parsed[-1])]
    output = pd.Series(None, index=series.index, dtype="object")
    for index, edge in enumerate(parsed):
        mask = numeric.notna() & (numeric <= edge)
        if index:
            mask = mask & (numeric > parsed[index - 1])
        output = output.mask(mask, bucket_labels[index])
    output = output.mask(numeric > parsed[-1], bucket_labels[len(parsed)])
    return output


def apply_derived_fields(
    frame: pd.DataFrame, fields: Optional[List[Dict[str, Any]]]
) -> pd.DataFrame:
    if frame is None or not fields:
        return frame
    output = frame.copy()
    for item in fields:
        if not isinstance(item, dict):
            continue
        field_id = str(item.get("id") or "").strip()
        tipo = str(item.get("tipo") or "").strip()
        if not field_id or tipo not in (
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
        ):
            continue
        try:
            if tipo == "date_diff":
                start = pd.to_datetime(
                    output.get(str(item.get("start"))), errors="coerce"
                )
                end = pd.to_datetime(
                    output.get(str(item.get("end"))), errors="coerce"
                )
                delta = (end - start).dt.total_seconds()
                unit = item.get("unit") or "hours"
                divisor = {
                    "seconds": 1.0,
                    "minutes": 60.0,
                    "hours": 3600.0,
                    "days": 86400.0,
                }.get(str(unit), 3600.0)
                output[field_id] = delta / divisor
            elif tipo == "date_part":
                series = pd.to_datetime(
                    output.get(str(item.get("field"))), errors="coerce"
                )
                part = str(item.get("part") or "month")
                if part == "year":
                    output[field_id] = series.dt.year
                elif part == "month":
                    output[field_id] = series.dt.month
                elif part == "day":
                    output[field_id] = series.dt.day
                elif part == "hour":
                    output[field_id] = series.dt.hour
                elif part == "weekday":
                    output[field_id] = series.dt.dayofweek.map(
                        dict(enumerate(config.WEEKDAYS_ES))
                    )
                elif part == "week":
                    output[field_id] = series.dt.isocalendar().week
            elif tipo == "arithmetic":
                left = _as_numeric(output.get(str(item.get("left"))))
                if item.get("right") not in (None, ""):
                    right = _as_numeric(output.get(str(item.get("right"))))
                else:
                    right = pd.Series(
                        item.get("constant"), index=output.index
                    )
                    right = _as_numeric(right)
                op = str(item.get("op") or "add")
                if op == "add":
                    output[field_id] = left + right
                elif op == "subtract":
                    output[field_id] = left - right
                elif op == "multiply":
                    output[field_id] = left * right
                else:
                    result = left / right.replace(0, pd.NA)
                    output[field_id] = result.replace(
                        [float("inf"), float("-inf")], pd.NA
                    )
            elif tipo == "concat":
                parts = [
                    output.get(str(name)).astype(str).fillna("")
                    for name in item.get("fields") or []
                ]
                if parts:
                    combined = parts[0]
                    separator = str(item.get("separator") or "")
                    for part in parts[1:]:
                        combined = combined + separator + part
                    output[field_id] = combined
            elif tipo == "text":
                series = output.get(str(item.get("field")))
                if series is not None:
                    op = str(item.get("op") or "upper")
                    text = series.astype(str)
                    if op == "upper":
                        output[field_id] = text.str.upper()
                    elif op == "lower":
                        output[field_id] = text.str.lower()
                    elif op == "trim":
                        output[field_id] = text.str.strip()
                    elif op == "length":
                        output[field_id] = text.str.len()
            elif tipo == "if_else":
                condition = item.get("condition") or {}
                series = output.get(str(condition.get("field")))
                if series is not None:
                    mask = _condition_mask(
                        series,
                        str(condition.get("op") or "=="),
                        condition.get("value"),
                    )
                    output[field_id] = pd.Series(
                        item.get("else"), index=output.index
                    ).mask(mask, item.get("then"))
            elif tipo == "copy":
                source = output.get(str(item.get("source")))
                if source is not None:
                    output[field_id] = source
            elif tipo in ("map", "lookup"):
                source = output.get(str(item.get("field")))
                if source is not None:
                    output[field_id] = _map_series(
                        source,
                        item.get("mapping") or {},
                        item.get("default"),
                        bool(item.get("case_sensitive")),
                    )
            elif tipo == "contains_map":
                source = output.get(str(item.get("field")))
                if source is not None:
                    output[field_id] = _contains_map(
                        source,
                        item.get("rules") or [],
                        item.get("default"),
                        bool(item.get("case_sensitive")),
                    )
            elif tipo == "regex_map":
                source = output.get(str(item.get("field")))
                if source is not None:
                    output[field_id] = _regex_map(
                        source,
                        item.get("rules") or [],
                        item.get("default"),
                        bool(item.get("case_sensitive")),
                    )
            elif tipo == "case":
                result = pd.Series(item.get("else"), index=output.index)
                assigned = pd.Series(False, index=output.index)
                for branch in item.get("branches") or []:
                    condition = branch.get("condition") or {}
                    source = output.get(str(condition.get("field")))
                    if source is None:
                        continue
                    mask = _condition_mask(
                        source,
                        str(condition.get("op") or "=="),
                        condition.get("value"),
                    ) & ~assigned
                    result = result.mask(mask, branch.get("then"))
                    assigned = assigned | mask
                output[field_id] = result
            elif tipo == "coalesce":
                result = pd.Series(None, index=output.index, dtype="object")
                for name in item.get("fields") or []:
                    source = output.get(str(name))
                    if source is not None:
                        result = result.where(result.notna(), source)
                default = item.get("default")
                if default is not None:
                    result = result.fillna(default)
                output[field_id] = result
            elif tipo == "bucket":
                source = output.get(str(item.get("field")))
                if source is not None:
                    output[field_id] = _bucketize(
                        source,
                        item.get("edges") or [],
                        item.get("labels") or [],
                    )
        except Exception:
            continue
    return output


def _scalar(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    if value.__class__.__name__ == "Period":
        return str(value)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, float) and math.isnan(value):
        return None
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return value
    return value


def json_records(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for row in frame.to_dict(orient="records"):
        records.append({str(key): _scalar(value) for key, value in row.items()})
    return records


def _fmt_value(value: Any) -> str:
    if value is None:
        return "sin dato"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number - int(number)) < 1e-9:
        return "{:,}".format(int(number))
    return "{:,.2f}".format(number)


def _fmt_pct(value: Any) -> str:
    try:
        return "{:.1f}%".format(float(value) * 100)
    except (TypeError, ValueError):
        return "sin dato"


def _insight(
    rule: Dict[str, Any], titulo: str, texto: str, valor: Any = None,
    categoria: Any = None, severidad: str = "info",
) -> Dict[str, Any]:
    return {
        "id": str(rule.get("id") or rule.get("tipo") or "insight"),
        "tipo": str(rule.get("tipo") or ""),
        "titulo": titulo,
        "texto": texto,
        "valor": _scalar(valor),
        "categoria": _scalar(categoria),
        "severidad": str(rule.get("severidad") or severidad),
    }


def _rule_dimension(frame: pd.DataFrame, rule: Dict[str, Any]) -> Optional[str]:
    field = rule.get("dimension") or rule.get("field")
    return str(field) if field and field in frame.columns else None


def _rule_measure(frame: pd.DataFrame, rule: Dict[str, Any]) -> Optional[str]:
    field = rule.get("measure")
    return str(field) if field and field in frame.columns else None


def _grouped_values(
    frame: pd.DataFrame, dimension: str, measure: Optional[str], agg: str
) -> pd.Series:
    if measure is None or agg == "count":
        return frame.groupby(dimension, dropna=False).size()
    values = pd.to_numeric(frame[measure], errors="coerce")
    grouped = frame.assign(_valor=values).groupby(dimension, dropna=False)["_valor"]
    if agg == "nunique":
        return grouped.nunique()
    return getattr(grouped, _pandas_agg_analytics(agg))()


def _pandas_agg_analytics(agg: str) -> str:
    return "mean" if agg == "avg" else agg


def build_insights(
    frame: pd.DataFrame, rules: Any
) -> List[Dict[str, Any]]:
    """Motor generico de hallazgos (sin nombres de columna fijos)."""
    if frame is None or frame.empty:
        return []
    if isinstance(rules, dict):
        if rules.get("enabled") is False:
            return []
        rules = rules.get("rules")
    if not isinstance(rules, list):
        return []
    results: List[Dict[str, Any]] = []
    total = len(frame)
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        tipo = str(rule.get("tipo") or "").strip().lower()
        try:
            if tipo == "top_n":
                dimension = _rule_dimension(frame, rule)
                if not dimension:
                    continue
                measure = _rule_measure(frame, rule)
                agg = str(rule.get("agg") or "count")
                n = max(1, min(int(rule.get("n") or 3), 20))
                series = _grouped_values(frame, dimension, measure, agg)
                series = series.sort_values(ascending=False).head(n)
                parts = [
                    "{} ({})".format(name, _fmt_value(value))
                    for name, value in series.items()
                ]
                results.append(
                    _insight(
                        rule,
                        "Top {} · {}".format(n, dimension),
                        "Los mayores valores de {} son: {}.".format(
                            dimension, ", ".join(parts) or "sin datos"
                        ),
                        series.iloc[0] if len(series) else None,
                        series.index[0] if len(series) else None,
                        "info",
                    )
                )
            elif tipo in ("share", "concentration"):
                dimension = _rule_dimension(frame, rule)
                if not dimension:
                    continue
                measure = _rule_measure(frame, rule)
                agg = str(rule.get("agg") or "count")
                series = _grouped_values(frame, dimension, measure, agg)
                if series.empty or float(series.sum()) == 0:
                    continue
                top = series.sort_values(ascending=False)
                top_n = max(1, min(int(rule.get("n") or 1), 10))
                share = float(top.head(top_n).sum()) / float(series.sum())
                threshold = float(
                    rule.get("min_share")
                    or (0.5 if tipo == "share" else 0.8)
                )
                severity = "warn" if share >= threshold else "info"
                results.append(
                    _insight(
                        rule,
                        "Concentración · {}".format(dimension),
                        "El top {} de {} concentra {} del total.".format(
                            top_n, dimension, _fmt_pct(share)
                        ),
                        share,
                        top.index[0] if len(top) else None,
                        severity,
                    )
                )
            elif tipo == "trend":
                date_field = rule.get("date_field") or rule.get("field")
                if not date_field or date_field not in frame.columns:
                    continue
                grain = str(rule.get("grain") or "month")
                dates = pd.to_datetime(frame[date_field], errors="coerce")
                measure = _rule_measure(frame, rule)
                agg = str(rule.get("agg") or "count")
                working = frame.copy()
                working["_periodo"] = dates.dt.to_period(
                    {"month": "M", "week": "W", "day": "D"}.get(grain, "M")
                )
                if measure is None or agg == "count":
                    series = working.groupby("_periodo", dropna=False).size()
                else:
                    values = pd.to_numeric(working[measure], errors="coerce")
                    grouped = working.assign(_valor=values).groupby(
                        "_periodo", dropna=False
                    )["_valor"]
                    series = getattr(
                        grouped, _pandas_agg_analytics(agg)
                    )()
                series = series.sort_index()
                window = rule.get("window")
                if window not in (None, ""):
                    try:
                        series = series.tail(max(2, int(window)))
                    except (TypeError, ValueError):
                        pass
                if len(series) < 2:
                    continue
                current = float(series.iloc[-1])
                previous = float(series.iloc[-2])
                delta = current - previous
                pct = (delta / previous) if previous else None
                results.append(
                    _insight(
                        rule,
                        "Tendencia · {}".format(date_field),
                        "El último periodo ({}) es {} vs el anterior ({}); variación {}.".format(
                            series.index[-1],
                            _fmt_value(current),
                            _fmt_value(previous),
                            _fmt_pct(pct) if pct is not None else "sin base",
                        ),
                        current,
                        series.index[-1],
                        "warn" if pct is not None and abs(pct) >= 0.2 else "info",
                    )
                )
            elif tipo == "outlier":
                group = rule.get("group") or rule.get("dimension")
                measure = _rule_measure(frame, rule)
                if not group or group not in frame.columns or not measure:
                    continue
                agg = str(rule.get("agg") or "avg")
                series = _grouped_values(frame, group, measure, agg).dropna()
                if len(series) < 2:
                    continue
                method = str(rule.get("method") or "zscore").strip().lower()
                if method == "iqr":
                    q1 = float(series.quantile(0.25))
                    q3 = float(series.quantile(0.75))
                    iqr = q3 - q1
                    if iqr == 0:
                        continue
                    low = q1 - 1.5 * iqr
                    high = q3 + 1.5 * iqr
                    outliers = series[
                        (series < low) | (series > high)
                    ].sort_values(ascending=False)
                    detail = "fuera del rango intercuartílico"
                else:
                    mean = float(series.mean())
                    std = float(series.std(ddof=0))
                    if std == 0:
                        continue
                    k = float(rule.get("k") or 2)
                    outliers = series[
                        (series - mean).abs() > k * std
                    ].sort_values(ascending=False)
                    detail = "a más de {} desviaciones del promedio ({})".format(
                        "{:g}".format(k), _fmt_value(mean)
                    )
                if outliers.empty:
                    continue
                top = outliers.index[0]
                results.append(
                    _insight(
                        rule,
                        "Outlier · {}".format(group),
                        "{} = {} está {}.".format(
                            top,
                            _fmt_value(outliers.iloc[0]),
                            detail,
                        ),
                        outliers.iloc[0],
                        top,
                        "warn",
                    )
                )
            elif tipo == "aging":
                field = rule.get("field")
                if not field or field not in frame.columns:
                    continue
                numeric = pd.to_numeric(frame[field], errors="coerce")
                buckets = rule.get("buckets") or [30, 60, 90]
                edges = sorted(float(edge) for edge in buckets)
                if not edges:
                    continue
                over = float((numeric > edges[-1]).sum()) / max(1, int(numeric.notna().sum()))
                results.append(
                    _insight(
                        rule,
                        "Añejamiento · {}".format(field),
                        "{} de los registros con {} superan {}.".format(
                            _fmt_pct(over), field, edges[-1]
                        ),
                        over,
                        ">{}".format(edges[-1]),
                        "warn" if over >= 0.25 else "info",
                    )
                )
            elif tipo == "bottleneck":
                measures = [
                    str(name)
                    for name in (rule.get("measures") or [])
                    if name in frame.columns
                ]
                if not measures:
                    continue
                values = {
                    name: float(
                        pd.to_numeric(frame[name], errors="coerce").mean()
                    )
                    for name in measures
                }
                values = {
                    name: value
                    for name, value in values.items()
                    if value == value
                }
                if not values:
                    continue
                top = max(values, key=values.get)
                results.append(
                    _insight(
                        rule,
                        "Cuello de botella por fase",
                        "La fase con mayor promedio es {} ({}).".format(
                            top, _fmt_value(values[top])
                        ),
                        values[top],
                        top,
                        "warn",
                    )
                )
            elif tipo == "data_quality":
                fields = [
                    str(name)
                    for name in (rule.get("fields") or frame.columns)
                    if name in frame.columns
                ]
                threshold = float(rule.get("threshold") or 0.05)
                issues = []
                for name in fields:
                    rate = float(frame[name].isna().mean())
                    if rate >= threshold:
                        issues.append((name, rate))
                if not issues:
                    results.append(
                        _insight(
                            rule,
                            "Calidad de datos",
                            "No se detectaron nulos por encima del umbral.",
                            None,
                            None,
                            "info",
                        )
                    )
                else:
                    issues.sort(key=lambda item: item[1], reverse=True)
                    name, rate = issues[0]
                    results.append(
                        _insight(
                            rule,
                            "Calidad de datos",
                            "{} tiene {} de valores nulos.".format(
                                name, _fmt_pct(rate)
                            ),
                            rate,
                            name,
                            "warn",
                        )
                    )
            elif tipo == "threshold":
                field = rule.get("field")
                if not field or field not in frame.columns:
                    continue
                agg = str(rule.get("agg") or "avg")
                values = pd.to_numeric(frame[field], errors="coerce")
                value = (
                    len(frame)
                    if agg == "count"
                    else getattr(values, _pandas_agg_analytics(agg))()
                )
                op = str(rule.get("op") or ">=")
                target = rule.get("value")
                try:
                    passed = {
                        ">": value > target,
                        ">=": value >= target,
                        "<": value < target,
                        "<=": value <= target,
                        "==": value == target,
                        "!=": value != target,
                    }[op]
                except Exception:
                    continue
                results.append(
                    _insight(
                        rule,
                        "Umbral · {}".format(field),
                        "{} {} {} (valor {}).".format(
                            _fmt_value(value),
                            op,
                            _fmt_value(target),
                            _fmt_value(value),
                        ),
                        value,
                        field,
                        "high" if not passed else "info",
                    )
                )
        except Exception:
            continue
    return results


def _page_bounds(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or config.DEFAULT_PAGE_SIZE), config.MAX_PAGE_SIZE))
    return page, page_size


def sort_frame(
    frame: pd.DataFrame, sort: Optional[str], direction: Optional[str]
) -> pd.DataFrame:
    if not sort or sort not in frame.columns:
        return frame
    ascending = str(direction or "asc").lower() != "desc"
    return frame.sort_values(
        sort, ascending=ascending, kind="mergesort", na_position="last"
    )


def table_page(
    frame: pd.DataFrame,
    page: int = 1,
    page_size: int = config.DEFAULT_PAGE_SIZE,
    search: str = "",
    sort: Optional[str] = None,
    direction: Optional[str] = "asc",
    columns: Optional[Iterable[str]] = None,
    filters: Optional[Dict[str, Any]] = None,
    profile: Optional[List[Dict[str, Any]]] = None,
    dataset_total: Optional[int] = None,
    is_sample: bool = False,
    sample_size: Optional[int] = None,
) -> Dict[str, Any]:
    effective_filters = dict(filters or {})
    if search:
        effective_filters["search"] = search
    filtered = filter_frame(frame, effective_filters)
    filtered = sort_frame(filtered, sort, direction)
    total = int(len(filtered))
    page, page_size = _page_bounds(page, page_size)

    available = [str(name) for name in frame.columns]
    requested = [str(name) for name in (columns or available)]
    selected = [name for name in requested if name in filtered.columns]
    selected = selected[: config.TABLE_MAX_COLUMNS]

    start = (page - 1) * page_size
    subset = filtered.iloc[start : start + page_size]
    if selected:
        subset = subset[selected]

    return {
        "columns": profile if profile is not None else column_profile(frame),
        "selected": selected,
        "rows": json_records(subset),
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, int(math.ceil(total / page_size))) if page_size else 1,
        "filtered": total,
        "dataset_total": dataset_total,
        "is_sample": bool(is_sample),
        "sample_size": int(sample_size) if sample_size is not None else int(len(frame)),
    }
