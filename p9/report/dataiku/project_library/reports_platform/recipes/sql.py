# -*- coding: utf-8 -*-
"""Helper DuckDB en memoria para recetas Python del Flow."""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, Iterator, Mapping, Optional

import pandas as pd

from .datasets import plain_frame
from .errors import FlowDataError

_RELATION_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_relation_name(name: str) -> str:
    text = str(name or "").strip()
    if not _RELATION_NAME.match(text):
        raise FlowDataError(
            "Nombre de relacion invalido para DuckDB: {!r}".format(name)
        )
    return text


class DuckDBSession:
    """Sesion DuckDB en memoria con DataFrames registrados como relaciones."""

    def __init__(self) -> None:
        try:
            import duckdb  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "DuckDB no esta disponible en este entorno."
            ) from exc
        self._connection = duckdb.connect(":memory:")

    def _require_connection(self):
        connection = getattr(self, "_connection", None)
        if connection is None:
            raise FlowDataError("La sesion DuckDB esta cerrada.")
        return connection

    def register(self, name: str, frame: pd.DataFrame) -> None:
        relation = _validate_relation_name(name)
        self._require_connection().register(
            relation, plain_frame(frame)
        )

    def query(
        self,
        sql: str,
        params: Optional[Any] = None,
    ) -> pd.DataFrame:
        if not str(sql or "").strip():
            raise FlowDataError("La consulta SQL esta vacia.")
        connection = self._require_connection()
        if params is None:
            result = connection.execute(sql)
        else:
            result = connection.execute(sql, params)
        return result.df()

    def execute(
        self,
        sql: str,
        params: Optional[Any] = None,
    ) -> None:
        if not str(sql or "").strip():
            raise FlowDataError("La sentencia SQL esta vacia.")
        connection = self._require_connection()
        if params is None:
            connection.execute(sql)
        else:
            connection.execute(sql, params)

    def close(self) -> None:
        connection = getattr(self, "_connection", None)
        if connection is not None:
            try:
                connection.close()
            finally:
                self._connection = None

    def __enter__(self) -> "DuckDBSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


@contextmanager
def session(
    frames: Optional[Mapping[str, pd.DataFrame]] = None,
) -> Iterator[DuckDBSession]:
    """Abre una sesion DuckDB en memoria y cierra la conexion al salir."""
    manager = DuckDBSession()
    try:
        for name, frame in dict(frames or {}).items():
            manager.register(name, frame)
        yield manager
    finally:
        manager.close()


def run_sql(
    frames: Mapping[str, pd.DataFrame],
    sql: str,
    params: Optional[Any] = None,
) -> pd.DataFrame:
    """Ejecuta una consulta SQL parametrizada sobre DataFrames en memoria."""
    with session(frames) as manager:
        return manager.query(sql, params)
