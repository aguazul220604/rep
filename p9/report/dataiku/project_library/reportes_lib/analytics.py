# -*- coding: utf-8 -*-
"""Consultas, filtros y tabla paginada del dashboard."""

from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

import duckdb
import pandas as pd
from pandas.api import types as ptypes

from . import config, panel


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
        if len(_CACHE) >= 2:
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
        if len(_SAMPLE_CACHE) >= 4:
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
            "{} IN ({})".format(_quote(field), placeholders)
        )
        params.extend(clean)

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


def _scalar(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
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
