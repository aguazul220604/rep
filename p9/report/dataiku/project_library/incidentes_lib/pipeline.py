# -*- coding: utf-8 -*-
"""Motor de ejecucion de pasos sobre DuckDB.

- `ejecutar` corre la cadena con valores parametrizados (`?`).
- `a_sql` devuelve la misma cadena con literales escapados para exportar.
- `validar_cadena` valida paso a paso sin romper toda la cadena.

El nucleo no importa `dataiku`: funciona fuera del code env para pruebas.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from .duckdb_engine import _plain_frame
from .pasos import Contexto, ErrorPaso, crear, nombre_fuente
from . import sql_libre

try:  # pragma: no cover - depende del entorno
    import duckdb
except Exception:  # pragma: no cover
    duckdb = None

_VIEW = "input_df"


class PipelineError(RuntimeError):
    """Error de ejecucion del pipeline."""


def _nombre_cte(indice: int, op: str) -> str:
    limpio = re.sub(r"[^0-9a-zA-Z_]", "_", str(op)).strip("_") or "paso"
    return "paso_{0}_{1}".format(indice, limpio)


def _columnas_unicas(columnas: Optional[List[str]]) -> List[str]:
    """Conserva la ultima columna ante duplicados que difieren solo en mayusculas."""
    columnas = list(columnas or [])
    ultima = {str(columna).lower(): indice for indice, columna in enumerate(columnas)}
    return [
        columna
        for indice, columna in enumerate(columnas)
        if ultima[str(columna).lower()] == indice
    ]


def _indentar(sql: str, sangria: str = "        ") -> str:
    return "\n".join(sangria + linea.strip() for linea in sql.splitlines() if linea.strip())


def _construir_sql(
    partes: List[Dict[str, Any]], comentarios: bool = False
) -> str:
    if not partes:
        return "SELECT * FROM {0}".format(_VIEW)

    bloques: List[str] = ["WITH"]
    for indice, parte in enumerate(partes):
        if comentarios:
            bloques.append(
                "-- Paso {0}: {1}".format(indice + 1, parte.get("etiqueta", parte["nombre"]))
            )
        sufijo = "," if indice < len(partes) - 1 else ""
        bloques.append(
            "    {0} AS (\n{1}\n    ){2}".format(
                parte["nombre"], _indentar(parte["sql"]), sufijo
            )
        )
    bloques.append("SELECT * FROM {0}".format(partes[-1]["nombre"]))
    return "\n".join(bloques)


def compilar_cadena(
    pasos: List[Dict[str, Any]],
    columnas_iniciales: Optional[List[str]] = None,
    *,
    inline: bool = False,
    esquemas: Optional[Dict[str, List[str]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Any], Contexto]:
    """Compila los pasos y devuelve las CTEs, los parametros y el contexto final."""
    pasos = pasos or []
    if not isinstance(pasos, (list, tuple)):
        raise ErrorPaso("'pasos' debe ser una lista de objetos.")

    ctx = Contexto(
        columnas=_columnas_unicas(columnas_iniciales),
        fuente=_VIEW,
        esquemas=dict(esquemas or {}),
    )
    partes: List[Dict[str, Any]] = []
    params: List[Any] = []

    for indice, espec in enumerate(pasos, 1):
        paso = crear(espec)
        etiqueta = espec.get("etiqueta") or paso.etiqueta or paso.op
        sql, paso_params = paso.compilar(ctx, inline=inline)
        nombre = _nombre_cte(indice, paso.op)
        partes.append({"nombre": nombre, "sql": sql, "etiqueta": etiqueta})
        params.extend(paso_params)
        ctx = ctx.con_fuente(paso.columnas_salida(ctx), nombre)

    return partes, params, ctx


def ejecutar(
    frame: pd.DataFrame,
    pasos: List[Dict[str, Any]],
    columnas_iniciales: Optional[List[str]] = None,
    fuentes: Optional[Dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """Ejecuta la cadena de pasos sobre `frame` con parametros seguros."""
    if duckdb is None:
        raise PipelineError("DuckDB no esta disponible en este entorno.")
    if frame is None:
        raise PipelineError("El DataFrame de entrada es nulo.")

    plain = _plain_frame(frame)
    columnas = list(plain.columns)

    fuentes_planas: Dict[str, pd.DataFrame] = {}
    esquemas: Dict[str, List[str]] = {}
    for nombre, fuente in (fuentes or {}).items():
        if fuente is None:
            raise PipelineError(
                "La fuente '{0}' es nula.".format(nombre)
            )
        fuente_plana = _plain_frame(fuente)
        fuentes_planas[str(nombre)] = fuente_plana
        esquemas[str(nombre)] = list(fuente_plana.columns)

    partes, params, _ = compilar_cadena(
        pasos, columnas, inline=False, esquemas=esquemas
    )
    sql = _construir_sql(partes)

    conexion = duckdb.connect(
        database=":memory:", config={"enable_external_access": "false"}
    )
    try:
        conexion.register(_VIEW, plain)
        for nombre, fuente_plana in fuentes_planas.items():
            conexion.register(nombre_fuente(nombre), fuente_plana)
        resultado = sql_libre.ejecutar_con_timeout(
            conexion, sql, params or [], sql_libre.TIMEOUT_SEGUNDOS
        )
        return resultado.df()
    except ErrorPaso as exc:
        raise PipelineError(str(exc)) from exc
    except Exception as exc:  # pragma: no cover - mensaje de contexto
        raise PipelineError("Fallo al ejecutar la cadena: {0}".format(exc)) from exc
    finally:
        conexion.close()


def a_sql(
    pasos: List[Dict[str, Any]],
    columnas_iniciales: Optional[List[str]] = None,
    esquemas_fuentes: Optional[Dict[str, List[str]]] = None,
) -> str:
    """Devuelve SQL autocontenido (literales escapados) que reproduce el resultado."""
    partes, _params, _ctx = compilar_cadena(
        pasos,
        columnas_iniciales,
        inline=True,
        esquemas=esquemas_fuentes,
    )
    sql = _construir_sql(partes, comentarios=True)
    if esquemas_fuentes:
        cabecera = "-- Fuentes requeridas: " + ", ".join(
            nombre_fuente(nombre) for nombre in esquemas_fuentes
        )
        sql = cabecera + "\n" + sql
    return sql


def validar_cadena(
    pasos: List[Dict[str, Any]],
    columnas_iniciales: Optional[List[str]] = None,
    esquemas_fuentes: Optional[Dict[str, List[str]]] = None,
    frame: Optional[pd.DataFrame] = None,
    fuentes: Optional[Dict[str, pd.DataFrame]] = None,
) -> List[Dict[str, Any]]:
    """Valida los pasos de forma incremental y reporta errores por paso.

    Si se entrega `frame`, los pasos SQL infieren su esquema con LIMIT 0 para
    que los pasos posteriores y la UI reciban las columnas reales.
    """
    pasos = pasos or []
    ctx = Contexto(
        columnas=_columnas_unicas(columnas_iniciales),
        fuente=_VIEW,
        esquemas=dict(esquemas_fuentes or {}),
    )
    resultado: List[Dict[str, Any]] = []
    partes_validas: List[Dict[str, Any]] = []

    for indice, espec in enumerate(pasos, 1):
        op = espec.get("op") if isinstance(espec, dict) else None
        entrada = list(ctx.columnas)
        errores: List[str] = []
        try:
            paso = crear(espec)
            errores.extend(paso.validar(ctx))
            if not errores:
                sql_paso, _ = paso.compilar(ctx, inline=True)
                if paso.op == "sql" and frame is not None:
                    params_espec = (
                        espec.get("params") if isinstance(espec, dict) else {}
                    ) or {}
                    anterior_sql = _construir_sql(partes_validas)
                    try:
                        columnas_sql = sql_libre.inferir_esquema(
                            params_espec.get("consulta"),
                            anterior_sql,
                            frame,
                            fuentes,
                        )
                        paso.params["_columnas"] = columnas_sql
                    except ErrorPaso as exc:
                        errores.append(str(exc))
                if not errores:
                    nombre_cte = _nombre_cte(indice, paso.op)
                    partes_validas.append(
                        {
                            "nombre": nombre_cte,
                            "sql": sql_paso,
                            "etiqueta": paso.etiqueta or paso.op,
                        }
                    )
                    ctx = ctx.con_fuente(
                        paso.columnas_salida(ctx), nombre_cte
                    )
        except ErrorPaso as exc:
            errores.append(str(exc))
        except Exception as exc:  # pragma: no cover - errores inesperados
            errores.append("Error inesperado: {0}".format(exc))
        resultado.append(
            {
                "indice": indice,
                "op": op,
                "ok": not errores,
                "errores": errores,
                "columnas_entrada": entrada,
                "columnas": list(ctx.columnas),
            }
        )

    return resultado
