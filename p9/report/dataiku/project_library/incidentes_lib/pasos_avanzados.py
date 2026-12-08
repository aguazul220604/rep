# -*- coding: utf-8 -*-
"""Pasos avanzados: unir, pivot, dedup, top_n y ventana.

Se registran automaticamente al importar `pasos.py`. Las fuentes externas de
`unir` se pasan como DataFrames a `pipeline.ejecutar` y como esquemas a
`pipeline.a_sql`/`pipeline.validar_cadena`.
"""

from __future__ import annotations

import re
from typing import Any, List, Tuple

from .pasos import (
    Contexto,
    ErrorPaso,
    Param,
    Paso,
    agregar_param,
    citar_ident,
    exigir_columna,
    nombre_fuente,
    registrar,
)

_DESC = {"desc", "descendente", "d", "-1", "descend"}

_TIPOS_JOIN = {
    "left": "LEFT JOIN",
    "inner": "INNER JOIN",
    "right": "RIGHT JOIN",
    "full": "FULL JOIN",
}

_FUNCIONES_PIVOT = ["sum", "count", "avg", "min", "max", "count_distinct"]

_FUNCIONES_VENTANA = [
    "row_number",
    "rank",
    "dense_rank",
    "lag",
    "lead",
    "sum",
    "avg",
    "count",
    "min",
    "max",
    "first_value",
    "last_value",
]

_FUNCIONES_CON_VALOR = {
    "lag",
    "lead",
    "sum",
    "avg",
    "min",
    "max",
    "first_value",
    "last_value",
}


def _lista(valor: Any, nombre: str) -> List[Any]:
    if valor is None:
        return []
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, (list, tuple)):
        return list(valor)
    raise ErrorPaso("'{0}' debe ser una lista.".format(nombre))


def _clausula_particion(ctx: Contexto, particion: List[Any]) -> str:
    if not particion:
        return ""
    nombres = [citar_ident(exigir_columna(ctx, columna)) for columna in particion]
    return "PARTITION BY " + ", ".join(nombres)


def _clausula_orden(
    ctx: Contexto, orden: List[Any], invertir: bool = False
) -> str:
    if not orden:
        return ""
    criterios: List[str] = []
    for item in orden:
        if isinstance(item, dict):
            columna = item.get("columna") or item.get("col")
            sentido = item.get("orden", "asc")
        else:
            columna = item
            sentido = "asc"
        if not columna:
            raise ErrorPaso("Cada criterio de orden requiere una columna.")
        nombre = exigir_columna(ctx, columna)
        descendente = str(sentido).lower() in _DESC
        if invertir:
            descendente = not descendente
        criterios.append(
            "{0} {1}".format(
                citar_ident(nombre), "DESC" if descendente else "ASC"
            )
        )
    return "ORDER BY " + ", ".join(criterios)


def _alias_unico(alias: str, tabla: str, existentes: Any) -> str:
    base = re.sub(
        r"[^0-9a-zA-Z_]", "_", "{0}_{1}".format(alias, tabla)
    ).strip("_") or "col"
    candidato = base
    indice = 2
    while candidato.lower() in existentes:
        candidato = "{0}_{1}".format(base, indice)
        indice += 1
    return candidato


@registrar
class Unir(Paso):
    op = "unir"
    etiqueta = "Unir con otra tabla"
    parametros = [
        Param(
            tipo="valor",
            nombre="tabla",
            etiqueta="Fuente",
            ayuda="Nombre de la fuente secundaria (ej. catalogo).",
            widget="fuente",
        ),
        Param(
            tipo="columnas",
            nombre="izquierda",
            etiqueta="Claves de la tabla actual",
        ),
        Param(
            tipo="columnas",
            nombre="derecha",
            etiqueta="Claves de la fuente",
            requerido=False,
            ayuda="Si se omite, se usan las mismas que 'izquierda'.",
            default=[],
        ),
        Param(
            tipo="opcion",
            nombre="tipo",
            etiqueta="Tipo de union",
            default="left",
            opciones=list(_TIPOS_JOIN),
        ),
        Param(
            tipo="columnas",
            nombre="traer",
            etiqueta="Columnas a traer",
            requerido=False,
            ayuda="Si se omite, se traen todas menos las claves.",
            default=[],
        ),
        Param(
            tipo="valor",
            nombre="renombrar",
            etiqueta="Renombrar",
            requerido=False,
            ayuda="Mapa opcional {columna_fuente: alias}.",
            default={},
            widget="mapa",
        ),
    ]

    def __init__(self, params: Any = None) -> None:
        super().__init__(params)
        self._salida: List[str] = []

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        tabla = str(self.requerido("tabla"))
        if tabla not in ctx.esquemas:
            disponibles = ", ".join(sorted(ctx.esquemas)) or "ninguna"
            raise ErrorPaso(
                "La fuente '{0}' no esta disponible. Fuentes: {1}.".format(
                    tabla, disponibles
                )
            )

        izquierda = _lista(self.requerido("izquierda"), "izquierda")
        derecha = _lista(self.obtener("derecha") or izquierda, "derecha")
        if len(izquierda) != len(derecha):
            raise ErrorPaso(
                "'izquierda' y 'derecha' deben tener la misma cantidad de columnas."
            )

        tipo = str(self.obtener("tipo", "left")).lower()
        if tipo not in _TIPOS_JOIN:
            raise ErrorPaso(
                "Tipo de union '{0}' no soportado. Usa: {1}.".format(
                    tipo, ", ".join(_TIPOS_JOIN)
                )
            )

        for columna in izquierda:
            exigir_columna(ctx, columna)

        columnas_fuente = ctx.esquemas[tabla]
        fuente_por_nombre = {
            str(columna).lower(): columna for columna in columnas_fuente
        }
        for columna in derecha:
            if str(columna).lower() not in fuente_por_nombre:
                raise ErrorPaso(
                    "La columna '{0}' no existe en la fuente '{1}'. "
                    "Disponibles: {2}.".format(
                        columna, tabla, ", ".join(columnas_fuente)
                    )
                )

        traer = _lista(self.obtener("traer"), "traer")
        claves_derecha = {str(columna).lower() for columna in derecha}
        if not traer:
            traer = [
                columna
                for columna in columnas_fuente
                if str(columna).lower() not in claves_derecha
            ]

        renombrar = self.obtener("renombrar") or {}
        if isinstance(renombrar, (list, tuple)):
            renombrar = dict(renombrar)
        if not isinstance(renombrar, dict):
            raise ErrorPaso("'renombrar' debe ser un mapa columna -> alias.")

        existentes = {str(columna).lower() for columna in ctx.columnas}
        seleccion: List[str] = []
        salida: List[str] = list(ctx.columnas)

        for columna in traer:
            clave = str(columna).lower()
            if clave not in fuente_por_nombre:
                raise ErrorPaso(
                    "La columna '{0}' no existe en la fuente '{1}'.".format(
                        columna, tabla
                    )
                )
            real = fuente_por_nombre[clave]
            alias = str(
                renombrar.get(columna, renombrar.get(real, columna))
            )
            if alias.lower() in existentes:
                alias = _alias_unico(alias, tabla, existentes)
            existentes.add(alias.lower())

            expresion = "b.{0}".format(citar_ident(real))
            if alias != str(real):
                expresion += " AS {0}".format(citar_ident(alias))
            seleccion.append(expresion)
            salida.append(alias)

        condiciones = [
            "a.{0} = b.{1}".format(
                citar_ident(izq),
                citar_ident(fuente_por_nombre[str(der).lower()]),
            )
            for izq, der in zip(izquierda, derecha)
        ]

        seleccion_izquierda = "a.*"
        if seleccion:
            seleccion_izquierda += ", " + ", ".join(seleccion)

        sql = "SELECT {0} FROM {1} AS a {2} {3} AS b ON {4}".format(
            seleccion_izquierda,
            ctx.fuente,
            _TIPOS_JOIN[tipo],
            citar_ident(nombre_fuente(tabla)),
            " AND ".join(condiciones),
        )
        self._salida = salida
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(self._salida)


@registrar
class Pivot(Paso):
    op = "pivot"
    etiqueta = "Pivot / tabla dinamica"
    parametros = [
        Param(
            tipo="columnas",
            nombre="filas",
            etiqueta="Filas",
            ayuda="Columnas de agrupacion.",
        ),
        Param(
            tipo="columna",
            nombre="columna",
            etiqueta="Columna pivote",
            ayuda="Columna cuyos valores se convierten en columnas.",
        ),
        Param(
            tipo="columna",
            nombre="valor",
            etiqueta="Valor a agregar",
            requerido=False,
            ayuda="Requerido salvo para la funcion count.",
        ),
        Param(
            tipo="opcion",
            nombre="funcion",
            etiqueta="Funcion",
            default="sum",
            opciones=_FUNCIONES_PIVOT,
        ),
        Param(
            tipo="valor",
            nombre="categorias",
            etiqueta="Categorias del pivote",
            ayuda="Lista explicita de valores de la columna pivote.",
            widget="lista",
        ),
        Param(
            tipo="valor",
            nombre="prefijo",
            etiqueta="Prefijo",
            requerido=False,
            default="",
        ),
    ]

    def __init__(self, params: Any = None) -> None:
        super().__init__(params)
        self._salida: List[str] = []

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        filas = _lista(self.requerido("filas"), "filas")
        columna = exigir_columna(ctx, self.requerido("columna"))
        funcion = str(self.obtener("funcion", "sum")).lower()
        if funcion not in _FUNCIONES_PIVOT:
            raise ErrorPaso(
                "Funcion '{0}' no soportada. Usa: {1}.".format(
                    funcion, ", ".join(_FUNCIONES_PIVOT)
                )
            )

        valor = self.obtener("valor")
        if funcion != "count" and not valor:
            raise ErrorPaso(
                "La funcion '{0}' requiere el parametro 'valor'.".format(funcion)
            )
        if valor:
            valor = exigir_columna(ctx, valor)

        categorias = self.requerido("categorias")
        if not isinstance(categorias, (list, tuple)):
            categorias = [categorias]
        if not categorias:
            raise ErrorPaso("'categorias' debe tener al menos un valor.")

        prefijo = str(self.obtener("prefijo") or "")
        seleccion: List[str] = []
        salida: List[str] = []
        existentes = set()

        for columna_fila in filas:
            nombre = exigir_columna(ctx, columna_fila)
            seleccion.append(citar_ident(nombre))
            salida.append(nombre)
            existentes.add(nombre.lower())

        params: List[Any] = []
        for categoria in categorias:
            alias = prefijo + str(categoria)
            if alias.lower() in existentes:
                raise ErrorPaso(
                    "La columna pivote '{0}' esta duplicada.".format(alias)
                )
            existentes.add(alias.lower())

            condicion = "{0} = {1}".format(
                citar_ident(columna),
                agregar_param(inline, categoria, params),
            )
            if funcion == "count_distinct":
                expresion = "count(DISTINCT CASE WHEN {0} THEN {1} END)".format(
                    condicion, citar_ident(valor)
                )
            elif funcion == "count":
                medida = citar_ident(valor) if valor else "1"
                expresion = "count(CASE WHEN {0} THEN {1} END)".format(
                    condicion, medida
                )
            else:
                expresion = "{0}(CASE WHEN {1} THEN {2} END)".format(
                    funcion, condicion, citar_ident(valor)
                )
            seleccion.append(
                "{0} AS {1}".format(expresion, citar_ident(alias))
            )
            salida.append(alias)

        sql = "SELECT {0} FROM {1}".format(", ".join(seleccion), ctx.fuente)
        if filas:
            posiciones = ", ".join(str(indice + 1) for indice in range(len(filas)))
            sql += " GROUP BY {0}".format(posiciones)

        self._salida = salida
        return sql, params

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(self._salida)


@registrar
class Dedup(Paso):
    op = "dedup"
    etiqueta = "Quitar duplicados"
    parametros = [
        Param(
            tipo="columnas",
            nombre="columnas",
            etiqueta="Columnas clave",
            requerido=False,
            ayuda="Vacio = todas las columnas.",
            default=[],
        ),
        Param(
            tipo="opcion",
            nombre="mantener",
            etiqueta="Mantener",
            default="uno",
            opciones=["uno", "primero", "ultimo"],
        ),
        Param(
            tipo="columnas",
            nombre="orden",
            etiqueta="Orden",
            requerido=False,
            ayuda="Define cual fila se conserva con 'primero' o 'ultimo'.",
            default=[],
            widget="orden",
        ),
    ]

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        columnas = _lista(self.obtener("columnas"), "columnas")
        mantener = str(self.obtener("mantener", "uno")).lower()
        if mantener not in ("uno", "primero", "ultimo"):
            raise ErrorPaso(
                "'mantener' debe ser uno, primero o ultimo."
            )
        orden = _lista(self.obtener("orden"), "orden")

        for columna in columnas:
            exigir_columna(ctx, columna)
        for item in orden:
            if isinstance(item, dict):
                columna = item.get("columna") or item.get("col")
            else:
                columna = item
            if columna:
                exigir_columna(ctx, columna)

        if not columnas and mantener == "uno" and not orden:
            return "SELECT DISTINCT * FROM {0}".format(ctx.fuente), []

        particion = _clausula_particion(ctx, columnas)
        orden_sql = _clausula_orden(
            ctx, orden, invertir=(mantener == "ultimo")
        )
        over = " ".join(parte for parte in (particion, orden_sql) if parte)
        sql = (
            'SELECT * EXCLUDE ("__rn_dedup") FROM '
            '(SELECT *, row_number() OVER ({0}) AS "__rn_dedup" FROM {1}) '
            'WHERE "__rn_dedup" = 1'
        ).format(over, ctx.fuente)
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(ctx.columnas)


@registrar
class TopN(Paso):
    op = "top_n"
    etiqueta = "Top N"
    parametros = [
        Param(tipo="numero", nombre="n", etiqueta="N"),
        Param(
            tipo="columnas",
            nombre="orden",
            etiqueta="Ordenar por",
            ayuda="Criterio que define el Top N.",
            widget="orden",
        ),
        Param(
            tipo="columnas",
            nombre="particion",
            etiqueta="Particion",
            requerido=False,
            ayuda="Opcional: Top N por grupo.",
            default=[],
        ),
    ]

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        try:
            n = int(self.requerido("n"))
        except (TypeError, ValueError):
            raise ErrorPaso("'n' debe ser un entero.")
        if n <= 0:
            raise ErrorPaso("'n' debe ser mayor que cero.")

        orden = _lista(self.requerido("orden"), "orden")
        orden_sql = _clausula_orden(ctx, orden)
        if not orden_sql:
            raise ErrorPaso("El paso 'top_n' requiere 'orden'.")

        particion = _lista(self.obtener("particion"), "particion")
        params: List[Any] = []
        marcador = agregar_param(inline, n, params)

        if particion:
            particion_sql = _clausula_particion(ctx, particion)
            over = " ".join(parte for parte in (particion_sql, orden_sql) if parte)
            sql = (
                'SELECT * EXCLUDE ("__rn_top") FROM '
                '(SELECT *, row_number() OVER ({0}) AS "__rn_top" FROM {1}) '
                'WHERE "__rn_top" <= {2}'
            ).format(over, ctx.fuente, marcador)
        else:
            sql = "SELECT * FROM {0} {1} LIMIT {2}".format(
                ctx.fuente, orden_sql, marcador
            )
        return sql, params

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(ctx.columnas)


@registrar
class Ventana(Paso):
    op = "ventana"
    etiqueta = "Ventana / acumulado"
    parametros = [
        Param(tipo="valor", nombre="nombre", etiqueta="Nueva columna"),
        Param(
            tipo="opcion",
            nombre="funcion",
            etiqueta="Funcion",
            default="row_number",
            opciones=_FUNCIONES_VENTANA,
        ),
        Param(
            tipo="columna",
            nombre="valor",
            etiqueta="Columna valor",
            requerido=False,
        ),
        Param(
            tipo="columnas",
            nombre="particion",
            etiqueta="Particion",
            requerido=False,
            default=[],
        ),
        Param(
            tipo="columnas",
            nombre="orden",
            etiqueta="Orden",
            requerido=False,
            default=[],
            widget="orden",
        ),
        Param(
            tipo="numero",
            nombre="offset",
            etiqueta="Desplazamiento",
            requerido=False,
            default=1,
        ),
        Param(
            tipo="opcion",
            nombre="marco",
            etiqueta="Marco",
            default="completo",
            opciones=["completo", "acumulado"],
        ),
    ]

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        nombre = str(self.requerido("nombre"))
        funcion = str(self.obtener("funcion", "row_number")).lower()
        if funcion not in _FUNCIONES_VENTANA:
            raise ErrorPaso(
                "Funcion '{0}' no soportada. Usa: {1}.".format(
                    funcion, ", ".join(_FUNCIONES_VENTANA)
                )
            )

        particion = _lista(self.obtener("particion"), "particion")
        orden = _lista(self.obtener("orden"), "orden")
        marco = str(self.obtener("marco", "completo")).lower()
        if marco not in ("completo", "acumulado"):
            raise ErrorPaso("'marco' debe ser completo o acumulado.")

        valor = self.obtener("valor")
        if funcion in _FUNCIONES_CON_VALOR and not valor:
            raise ErrorPaso(
                "La funcion '{0}' requiere el parametro 'valor'.".format(funcion)
            )
        if valor:
            valor = exigir_columna(ctx, valor)

        for columna in particion:
            exigir_columna(ctx, columna)
        for item in orden:
            if isinstance(item, dict):
                columna = item.get("columna") or item.get("col")
            else:
                columna = item
            if columna:
                exigir_columna(ctx, columna)

        if funcion in ("row_number", "rank", "dense_rank", "lag", "lead") and not orden:
            raise ErrorPaso(
                "La funcion '{0}' requiere 'orden'.".format(funcion)
            )
        if marco == "acumulado" and not orden:
            raise ErrorPaso("El marco 'acumulado' requiere 'orden'.")

        try:
            offset = int(self.obtener("offset", 1) or 1)
        except (TypeError, ValueError):
            raise ErrorPaso("'offset' debe ser un entero.")
        if offset < 0:
            raise ErrorPaso("'offset' no puede ser negativo.")

        if funcion in ("row_number", "rank", "dense_rank"):
            expresion = "{0}()".format(funcion)
        elif funcion in ("lag", "lead"):
            expresion = "{0}({1}, {2})".format(
                funcion, citar_ident(valor), offset
            )
        elif funcion == "count" and not valor:
            expresion = "count(*)"
        else:
            expresion = "{0}({1})".format(funcion, citar_ident(valor))

        partes_over = [
            parte
            for parte in (
                _clausula_particion(ctx, particion),
                _clausula_orden(ctx, orden),
            )
            if parte
        ]
        if marco == "acumulado":
            partes_over.append(
                "ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW"
            )
        over = " ".join(partes_over)

        sql = "SELECT *, ({0} OVER ({1})) AS {2} FROM {3}".format(
            expresion, over, citar_ident(nombre), ctx.fuente
        )
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        nombre = str(self.obtener("nombre", ""))
        salida = [columna for columna in ctx.columnas if columna != nombre]
        salida.append(nombre)
        return salida
