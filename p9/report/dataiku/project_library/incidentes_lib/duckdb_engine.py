# -*- coding: utf-8 -*-
"""Motor analitico DuckDB para el reporte de incidentes.

Es una capa opcional sobre pandas: si DuckDB no esta disponible o una
consulta falla, se delega en las funciones equivalentes de ``parsing`` para
mantener el comportamiento actual de la webapp.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import date
from typing import Any, Dict, List, Optional

import pandas as pd

from . import parsing

try:  # pragma: no cover - depende del code env de Dataiku
    import duckdb
except Exception:  # pragma: no cover
    duckdb = None


_VIEW = "incidentes_df"
_LOCK = threading.RLock()
_CONNECTION = None

_PLAIN_LOCK = threading.Lock()
_PLAIN_CACHE: "OrderedDict[int, tuple]" = OrderedDict()
_PLAIN_CACHE_LIMIT = 4


def available() -> bool:
    """True cuando el modulo duckdb se pudo importar en este entorno."""
    return duckdb is not None


def _dedupe_case_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Elimina columnas duplicadas sin distinguir mayusculas (DuckDB no lo hace).

    Se conserva la ultima aparicion, que corresponde a las columnas derivadas y
    normalizadas (por ejemplo ``app_criticality`` frente a ``App_Criticality``).
    """
    columnas = list(frame.columns)
    ultima = {}
    for indice, columna in enumerate(columnas):
        ultima[str(columna).lower()] = indice
    mantener = [
        columna
        for indice, columna in enumerate(columnas)
        if ultima[str(columna).lower()] == indice
    ]
    if len(mantener) == len(columnas):
        return frame
    return frame.loc[:, mantener]


def _plain_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Convierte dtypes extension de pandas a tipos nativos para DuckDB."""
    key = id(frame)
    with _PLAIN_LOCK:
        cached = _PLAIN_CACHE.get(key)
        if cached is not None and cached[0] is frame:
            _PLAIN_CACHE.move_to_end(key)
            return cached[1]

    output = frame.copy()
    for column in output.columns:
        series = output[column]
        dtype = str(series.dtype)
        if dtype == "string":
            output[column] = series.astype(object).where(series.notna(), None)
        elif dtype in (
            "Float64",
            "Float32",
            "Int64",
            "Int32",
            "UInt64",
            "UInt32",
        ):
            output[column] = series.astype("float64")
        elif dtype == "boolean":
            output[column] = series.astype(object).where(series.notna(), None)

    output = _dedupe_case_columns(output)

    with _PLAIN_LOCK:
        _PLAIN_CACHE[key] = (frame, output)
        _PLAIN_CACHE.move_to_end(key)
        while len(_PLAIN_CACHE) > _PLAIN_CACHE_LIMIT:
            _PLAIN_CACHE.popitem(last=False)
    return output


def _connection():
    global _CONNECTION
    if _CONNECTION is None:
        _CONNECTION = duckdb.connect(database=":memory:")
    return _CONNECTION


def _query(
    frame: pd.DataFrame, sql: str, params: Optional[List[Any]] = None
) -> pd.DataFrame:
    plain = _plain_frame(frame)
    with _LOCK:
        connection = _connection()
        try:
            connection.unregister(_VIEW)
        except Exception:
            pass
        connection.register(_VIEW, plain)
        return connection.execute(sql, params or []).df()


def _float_or_none(value) -> Optional[float]:
    if value is None or pd.isna(value):
        return None
    return float(value)


def apply_filters(
    frame: pd.DataFrame,
    start_date: Optional[str],
    end_date: Optional[str],
    priorities: Optional[List[str]],
    apps: Optional[List[str]],
    groups: Optional[List[str]],
) -> pd.DataFrame:
    if not available():
        return parsing.apply_filters(
            frame, start_date, end_date, priorities, apps, groups
        )

    clauses: List[str] = []
    params: List[Any] = []
    if start_date:
        clauses.append("opened_at::DATE >= ?")
        params.append(date.fromisoformat(str(start_date)[:10]))
    if end_date:
        clauses.append("opened_at::DATE <= ?")
        params.append(date.fromisoformat(str(end_date)[:10]))
    if priorities:
        clauses.append("priority = ANY(?)")
        params.append(list(priorities))
    if apps:
        clauses.append("app = ANY(?)")
        params.append(list(apps))
    if groups:
        clauses.append("assignment_group = ANY(?)")
        params.append(list(groups))

    sql = "SELECT * FROM {}".format(_VIEW)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)

    try:
        return _query(frame, sql, params)
    except Exception:
        return parsing.apply_filters(
            frame, start_date, end_date, priorities, apps, groups
        )


def make_kpis(frame: pd.DataFrame) -> Dict[str, Any]:
    if not available():
        return parsing.make_kpis(frame)

    sql = """
        SELECT
            COUNT(*) AS total,
            median(mttr_hours) AS mttr_median,
            quantile_cont(mttr_hours, 0.9) AS mttr_p90,
            avg(reassignment_count) AS reassign_avg,
            COUNT(DISTINCT assignment_group) AS groups,
            avg(CASE WHEN is_closed THEN 1.0 ELSE 0.0 END) * 100 AS closed_pct
        FROM {view}
    """.format(
        view=_VIEW
    )

    try:
        row = _query(frame, sql).iloc[0]
    except Exception:
        return parsing.make_kpis(frame)

    return {
        "total": int(row["total"]) if not pd.isna(row["total"]) else 0,
        "mttr_median": _float_or_none(row["mttr_median"]),
        "mttr_p90": _float_or_none(row["mttr_p90"]),
        "reassign_avg": _float_or_none(row["reassign_avg"]),
        "groups": int(row["groups"]) if not pd.isna(row["groups"]) else 0,
        "closed_pct": _float_or_none(row["closed_pct"]),
    }


def table_records(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    if not available() or frame.empty:
        return parsing.table_records(frame)

    sql = """
        SELECT
            COALESCE(CAST(number AS VARCHAR), '') AS "Incidente",
            COALESCE(CAST(short_description AS VARCHAR), '') AS "Descripción",
            CAST(app AS VARCHAR) AS "Aplicación",
            CAST(priority AS VARCHAR) AS "Prioridad",
            CAST(assignment_group AS VARCHAR) AS "Grupo",
            CAST(contact_type AS VARCHAR) AS "Canal",
            strftime(opened_at, '%Y-%m-%d %H:%M') AS "Apertura",
            round(mttr_hours, 2) AS "MTTR (h)",
            CAST(resolution_category AS VARCHAR) AS "Resolución",
            CAST(tsa AS VARCHAR) AS "TSA",
            CAST(city AS VARCHAR) AS "Ciudad"
        FROM {view}
    """.format(
        view=_VIEW
    )

    try:
        result = _query(frame, sql)
    except Exception:
        return parsing.table_records(frame)

    result = result.astype(object).where(pd.notna(result), None)
    return result.to_dict("records")


def filter_options(frame: pd.DataFrame) -> Dict[str, List[str]]:
    if not available():
        return parsing.filter_options(frame)

    try:
        priorities = _query(
            frame,
            "SELECT DISTINCT CAST(priority AS VARCHAR) AS value "
            "FROM {} WHERE priority IS NOT NULL".format(_VIEW),
        )["value"].tolist()
        apps = _query(
            frame,
            "SELECT DISTINCT CAST(app AS VARCHAR) AS value "
            "FROM {} WHERE app IS NOT NULL".format(_VIEW),
        )["value"].tolist()
        groups = _query(
            frame,
            "SELECT DISTINCT CAST(assignment_group AS VARCHAR) AS value "
            "FROM {} WHERE assignment_group IS NOT NULL".format(_VIEW),
        )["value"].tolist()
    except Exception:
        return parsing.filter_options(frame)

    ordered = [value for value in parsing.PRIORITY_ORDER if value in set(priorities)]
    extras = sorted(set(priorities) - set(ordered))
    return {
        "priorities": ordered + extras,
        "apps": sorted(apps),
        "groups": sorted(groups),
    }
