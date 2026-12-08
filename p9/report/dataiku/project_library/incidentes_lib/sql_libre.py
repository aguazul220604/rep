# -*- coding: utf-8 -*-
"""SQL libre con guardrails.

El paso `sql` permite una consulta SELECT/WITH sobre:
- `input`: dataset base (``input_df``).
- `anterior`: resultado de los pasos visuales previos.

Barreras de seguridad:
- `sqlglot`: una sola sentencia, solo consultas, tablas permitidas y allow-list
  de funciones.
- DuckDB con ``enable_external_access=false``.
- Timeout por interrupcion y limite de filas en la salida.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from .duckdb_engine import _plain_frame
from .pasos import (
    Contexto,
    ErrorPaso,
    Param,
    Paso,
    _FUNCIONES_PERMITIDAS,
    _NOMBRES_ANONIMOS_PERMITIDOS,
    nombre_fuente,
    registrar,
)

try:  # pragma: no cover - dependencia del code env
    import duckdb
except Exception:  # pragma: no cover
    duckdb = None

try:  # pragma: no cover - dependencia del code env
    import sqlglot
    from sqlglot import exp as sqlglot_exp
except Exception:  # pragma: no cover
    sqlglot = None
    sqlglot_exp = None


MAX_FILAS = 100_000
TIMEOUT_SEGUNDOS = 15
TABLAS_PERMITIDAS = {"input", "anterior"}

FUNCIONES_SQL_PERMITIDAS = set(_FUNCIONES_PERMITIDAS) | {
    "ANY_VALUE",
    "ARG_MAX",
    "ARG_MIN",
    "ARRAY_LENGTH",
    "ARRAY_TO_STRING",
    "BOOL_AND",
    "BOOL_OR",
    "DAY",
    "DAYOFWEEK",
    "DAYOFYEAR",
    "DECODE",
    "EPOCH",
    "HOUR",
    "LAST_DAY",
    "LISTAGG",
    "LIST_VALUE",
    "MAKE_DATE",
    "MAKE_TIME",
    "MAKE_TIMESTAMP",
    "MINUTE",
    "MONTH",
    "PERCENTILE_CONT",
    "PERCENTILE_DISC",
    "QUANTILE_CONT",
    "QUANTILE_DISC",
    "SECOND",
    "STRING_AGG",
    "STDDEV_POP",
    "STDDEV_SAMP",
    "TO_CHAR",
    "TO_DATE",
    "TO_TIMESTAMP",
    "TRY_STRPTIME",
    "VAR_POP",
    "VAR_SAMP",
    "YEAR",
}

NOMBRES_ANONIMOS_PERMITIDOS = set(_NOMBRES_ANONIMOS_PERMITIDOS) | {
    "current_timestamp",
    "strftime",
    "strptime",
    "to_char",
    "to_date",
    "to_timestamp",
}

_NOMBRES_PROHIBIDOS = (
    "Command",
    "Create",
    "Drop",
    "Alter",
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Copy",
    "Attach",
    "Detach",
    "Pragma",
    "Set",
    "Use",
    "Transaction",
    "Commit",
    "Rollback",
    "Grant",
    "Revoke",
    "TruncateTable",
    "ReadCSV",
    "ReadParquet",
    "LoadData",
    "Into",
)

_NODOS_PROHIBIDOS = tuple(
    clase
    for clase in (
        getattr(sqlglot_exp, nombre, None) if sqlglot_exp is not None else None
        for nombre in _NOMBRES_PROHIBIDOS
    )
    if clase is not None
)

_TIPOS_CONSULTA = tuple(
    clase
    for clase in (
        getattr(sqlglot_exp, nombre, None) if sqlglot_exp is not None else None
        for nombre in ("Select", "Union", "Intersect", "Except")
    )
    if clase is not None
)


def _validar_funciones(sentencia: Any) -> None:
    for nodo in sentencia.walk():
        if isinstance(nodo, sqlglot_exp.Anonymous):
            nombre = (nodo.name or "").lower()
            if nombre not in NOMBRES_ANONIMOS_PERMITIDOS:
                raise ErrorPaso(
                    "La funcion '{0}' no esta permitida en SQL libre.".format(
                        nombre
                    )
                )
        elif isinstance(nodo, sqlglot_exp.Func):
            nombre = (nodo.sql_name() or "").upper()
            if nombre not in FUNCIONES_SQL_PERMITIDAS:
                raise ErrorPaso(
                    "La funcion '{0}' no esta permitida en SQL libre.".format(
                        nombre
                    )
                )


def validar_consulta(consulta: Any) -> str:
    """Valida una consulta SQL libre y devuelve su texto normalizado."""
    texto = str(consulta or "").strip()
    if not texto:
        raise ErrorPaso("La consulta SQL esta vacia.")
    if sqlglot is None:  # pragma: no cover - entorno sin sqlglot
        raise ErrorPaso(
            "sqlglot no esta disponible; no se puede validar el SQL libre."
        )

    try:
        sentencias = [
            sentencia
            for sentencia in sqlglot.parse(texto, read="duckdb")
            if sentencia is not None
        ]
    except Exception as exc:
        raise ErrorPaso(
            "No se pudo interpretar la consulta SQL: {0}".format(exc)
        ) from exc

    if len(sentencias) != 1:
        raise ErrorPaso("La consulta SQL debe ser una sola sentencia.")
    sentencia = sentencias[0]

    if not _TIPOS_CONSULTA or not isinstance(sentencia, _TIPOS_CONSULTA):
        raise ErrorPaso("Solo se permiten consultas SELECT/WITH.")

    for nodo in sentencia.walk():
        if _NODOS_PROHIBIDOS and isinstance(nodo, _NODOS_PROHIBIDOS):
            raise ErrorPaso(
                "La consulta contiene una construccion no permitida: "
                "'{0}'.".format(type(nodo).__name__)
            )

    ctes = set()
    for cte in sentencia.find_all(sqlglot_exp.CTE):
        if cte.alias:
            ctes.add(str(cte.alias).lower())
    permitidas = TABLAS_PERMITIDAS | ctes

    for tabla in sentencia.find_all(sqlglot_exp.Table):
        nombre = (tabla.name or "").lower()
        if not nombre:
            raise ErrorPaso(
                "No se permiten funciones de archivo ni tablas sin nombre."
            )
        if tabla.db or tabla.catalog:
            raise ErrorPaso(
                "No se permiten tablas calificadas con esquema o catalogo."
            )
        if nombre not in permitidas:
            raise ErrorPaso(
                "La tabla '{0}' no esta permitida. Usa input, anterior o una "
                "CTE propia.".format(tabla.name)
            )

    _validar_funciones(sentencia)
    return texto


def _columnas_proyectadas(consulta: Any) -> List[str]:
    if sqlglot is None:
        return []
    try:
        sentencia = sqlglot.parse_one(str(consulta or ""), read="duckdb")
    except Exception:
        return []
    if not isinstance(sentencia, sqlglot_exp.Select):
        return []
    columnas: List[str] = []
    for proyeccion in sentencia.expressions:
        if isinstance(proyeccion, sqlglot_exp.Alias):
            columnas.append(str(proyeccion.alias))
        elif isinstance(proyeccion, sqlglot_exp.Column):
            columnas.append(str(proyeccion.name))
        else:
            return []
    return columnas


def ejecutar_con_timeout(
    conexion: Any,
    sql: str,
    params: Optional[List[Any]] = None,
    timeout: Optional[float] = None,
) -> Any:
    """Ejecuta SQL interrumpiendo la conexion si excede `timeout` segundos."""
    limite = TIMEOUT_SEGUNDOS if timeout is None else timeout

    def interrumpir():
        try:
            conexion.interrupt()
        except Exception:
            pass

    temporizador = threading.Timer(limite, interrumpir)
    temporizador.daemon = True
    temporizador.start()
    try:
        return conexion.execute(sql, params or [])
    except Exception as exc:
        nombre = type(exc).__name__
        if nombre == "InterruptException" or "INTERRUPT" in str(exc).upper():
            raise ErrorPaso(
                "La consulta excedio el tiempo maximo de {0} segundos.".format(
                    limite
                )
            ) from exc
        raise
    finally:
        temporizador.cancel()


def inferir_esquema(
    consulta: Any,
    anterior_sql: str,
    frame: pd.DataFrame,
    fuentes: Optional[Dict[str, pd.DataFrame]] = None,
) -> List[str]:
    """Infiere columnas de salida ejecutando la consulta con LIMIT 0."""
    if duckdb is None:
        raise ErrorPaso("DuckDB no esta disponible en este entorno.")
    if frame is None:
        raise ErrorPaso("No hay dataset para inferir el esquema del SQL libre.")

    texto = validar_consulta(consulta)
    sql = (
        "WITH input AS (SELECT * FROM input_df), "
        "anterior AS ({anterior})\n"
        "SELECT * FROM (\n{consulta}\n) AS \"__sql_libre\"\nLIMIT 0"
    ).format(anterior=anterior_sql, consulta=texto)

    conexion = duckdb.connect(
        database=":memory:", config={"enable_external_access": "false"}
    )
    try:
        conexion.register("input_df", _plain_frame(frame))
        for nombre, fuente in (fuentes or {}).items():
            conexion.register(nombre_fuente(nombre), _plain_frame(fuente))
        resultado = ejecutar_con_timeout(conexion, sql, [])
        return [descripcion[0] for descripcion in resultado.description]
    finally:
        conexion.close()


@registrar
class PasoSql(Paso):
    op = "sql"
    etiqueta = "SQL libre"
    parametros = [
        Param(
            tipo="expresion",
            nombre="consulta",
            etiqueta="Consulta SQL",
            ayuda="Solo SELECT/WITH. Puede usar input y anterior.",
            widget="sql",
        )
    ]

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        consulta = validar_consulta(self.requerido("consulta"))
        sql = (
            "WITH input AS (SELECT * FROM input_df), "
            "anterior AS (SELECT * FROM {fuente})\n"
            "SELECT * FROM (\n{consulta}\n) AS \"__sql_libre\"\n"
            "LIMIT {limite}"
        ).format(
            fuente=ctx.fuente, consulta=consulta, limite=int(MAX_FILAS)
        )
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        columnas = self.params.get("_columnas")
        if isinstance(columnas, list) and columnas:
            return [str(columna) for columna in columnas]
        return _columnas_proyectadas(self.obtener("consulta"))
