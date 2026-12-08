# -*- coding: utf-8 -*-
"""Motor de pasos editables y utilidades SQL seguras.

Un `Paso` no ejecuta SQL: compila a un fragmento (`SELECT ... FROM fuente`) y
una lista de parametros. El `pipeline` encadena los fragmentos como CTEs.

- Los identificadores siempre se citan (comillas dobles) y se escapan.
- Los valores nunca se concatenan en la ejecucion: viajan como parametros `?`.
- Solo para exportacion (`a_sql`) se renderizan literales escapados.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, ClassVar, Dict, List, Optional, Tuple, Type

try:  # pragma: no cover - dependencia del code env
    import sqlglot
    from sqlglot import exp as sqlglot_exp
except Exception:  # pragma: no cover
    sqlglot = None
    sqlglot_exp = None


class ErrorPaso(ValueError):
    """Error de configuracion o de esquema en un paso."""


@dataclass(frozen=True)
class Param:
    """Metadatos de un parametro; la UI genera el formulario desde aqui."""

    tipo: str
    nombre: str
    etiqueta: str
    requerido: bool = True
    ayuda: str = ""
    opciones: Optional[List[Any]] = None
    default: Any = None
    widget: Optional[str] = None


@dataclass
class Contexto:
    """Estado de compilacion: columnas disponibles y fuente SQL anterior."""

    columnas: List[str] = field(default_factory=list)
    fuente: str = "input_df"
    dialecto: str = "duckdb"
    esquemas: Dict[str, List[str]] = field(default_factory=dict)

    def con_fuente(self, columnas: List[str], fuente: str) -> "Contexto":
        return Contexto(
            columnas=list(columnas),
            fuente=fuente,
            dialecto=self.dialecto,
            esquemas=dict(self.esquemas),
        )


class Paso:
    """Clase base de todos los pasos editables."""

    op: ClassVar[str] = ""
    etiqueta: ClassVar[str] = ""
    parametros: ClassVar[List[Param]] = []

    def __init__(self, params: Optional[Dict[str, Any]] = None) -> None:
        self.params: Dict[str, Any] = dict(params or {})

    def obtener(self, nombre: str, default: Any = None) -> Any:
        return self.params.get(nombre, default)

    def requerido(self, nombre: str) -> Any:
        valor = self.params.get(nombre)
        if valor is None or valor == "" or valor == [] or valor == {}:
            raise ErrorPaso(
                "El paso '{op}' requiere el parametro '{nombre}'.".format(
                    op=self.op, nombre=nombre
                )
            )
        return valor

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        raise NotImplementedError

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        raise NotImplementedError

    def validar(self, ctx: Contexto) -> List[str]:
        return []


REGISTRO: Dict[str, Type[Paso]] = {}


def registrar(cls: Type[Paso]) -> Type[Paso]:
    """Registra una clase de paso por su `op`."""
    if not cls.op:
        raise ValueError("La clase {0} no define 'op'.".format(cls.__name__))
    if cls.op in REGISTRO and REGISTRO[cls.op] is not cls:
        raise ValueError("La operacion '{0}' ya esta registrada.".format(cls.op))
    REGISTRO[cls.op] = cls
    return cls


def crear(espec: Dict[str, Any]) -> Paso:
    """Instancia un paso desde su especificacion JSON/dict."""
    if not isinstance(espec, dict):
        raise ErrorPaso("Cada paso debe ser un objeto con 'op' y 'params'.")
    op = espec.get("op")
    cls = REGISTRO.get(op)
    if cls is None:
        raise ErrorPaso(
            "Operacion desconocida: '{0}'. Disponibles: {1}.".format(
                op, ", ".join(operaciones())
            )
        )
    return cls(espec.get("params") or {})


def operaciones() -> List[str]:
    return sorted(REGISTRO)


def catalogo() -> List[Dict[str, Any]]:
    """Catalogo serializable para que la UI arme formularios."""
    return [
        {
            "op": cls.op,
            "etiqueta": cls.etiqueta,
            "parametros": [asdict(param) for param in cls.parametros],
        }
        for cls in REGISTRO.values()
    ]


def exigir_columna(ctx: Contexto, columna: Any) -> str:
    """Valida que una columna exista si el esquema es conocido."""
    nombre = str(columna)
    if ctx.columnas and nombre not in ctx.columnas:
        raise ErrorPaso(
            "La columna '{0}' no existe en este punto del pipeline. "
            "Disponibles: {1}.".format(nombre, ", ".join(ctx.columnas))
        )
    return nombre


def nombre_fuente(nombre: Any) -> str:
    """Nombre de vista DuckDB determinista para una fuente externa."""
    limpio = re.sub(r"[^0-9a-zA-Z_]", "_", str(nombre)).strip("_") or "fuente"
    return "fuente_" + limpio


def citar_ident(nombre: Any) -> str:
    """Devuelve un identificador SQL citado y escapado."""
    if nombre is None:
        raise ValueError("El nombre de columna no puede ser nulo.")
    texto = str(nombre)
    if texto == "*":
        return "*"
    return '"' + texto.replace('"', '""') + '"'


def valor_literal(valor: Any) -> str:
    """Renderiza un valor como literal SQL seguro (solo para exportacion)."""
    if valor is None:
        return "NULL"
    if isinstance(valor, bool):
        return "TRUE" if valor else "FALSE"
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return repr(valor)
    if isinstance(valor, (datetime, date)):
        return "'" + valor.isoformat() + "'"
    texto = str(valor).replace("'", "''")
    return "'" + texto + "'"


def lista_literal(valores: List[Any]) -> str:
    """Renderiza una lista de valores como una lista SQL para `IN (...) `."""
    return ", ".join(valor_literal(valor) for valor in valores)


def agregar_param(inline: bool, valor: Any, params: List[Any]) -> str:
    """Devuelve un placeholder `?` o un literal segun el modo de compilacion."""
    if inline:
        return valor_literal(valor)
    params.append(valor)
    return "?"


OPERADORES = [
    "eq",
    "ne",
    "gt",
    "ge",
    "lt",
    "le",
    "in",
    "no_in",
    "contiene",
    "no_contiene",
    "nulo",
    "no_nulo",
    "entre",
]

_COMPARACION = {"eq": "=", "ne": "<>", "gt": ">", "ge": ">=", "lt": "<", "le": "<="}


@registrar
class Filtrar(Paso):
    op = "filtrar"
    etiqueta = "Filtrar"
    parametros = [
        Param(
            tipo="columna",
            nombre="columna",
            etiqueta="Columna",
            ayuda="Columna sobre la que se aplica el filtro.",
        ),
        Param(
            tipo="opcion",
            nombre="operador",
            etiqueta="Operador",
            default="eq",
            opciones=OPERADORES,
            ayuda="Tipo de comparacion.",
        ),
        Param(
            tipo="valor",
            nombre="valor",
            etiqueta="Valor",
            requerido=False,
            ayuda="Valor o lista de valores segun el operador.",
        ),
        Param(
            tipo="valor",
            nombre="valor2",
            etiqueta="Valor final",
            requerido=False,
            ayuda="Solo para el operador 'entre'.",
        ),
    ]

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        columna = exigir_columna(ctx, self.requerido("columna"))
        col = citar_ident(columna)
        operador = str(self.obtener("operador", "eq")).lower()
        params: List[Any] = []

        if operador in ("nulo", "no_nulo"):
            condicion = "{0} IS NULL".format(col)
            if operador == "no_nulo":
                condicion = "{0} IS NOT NULL".format(col)

        elif operador in ("in", "no_in"):
            valores = self.requerido("valor")
            if not isinstance(valores, (list, tuple)):
                valores = [valores]
            if not valores:
                raise ErrorPaso(
                    "El operador '{0}' requiere al menos un valor.".format(operador)
                )
            if inline:
                condicion = "{0} IN ({1})".format(col, lista_literal(list(valores)))
            else:
                params.append(list(valores))
                condicion = "{0} = ANY(?)".format(col)
            if operador == "no_in":
                condicion = "NOT ({0})".format(condicion)

        elif operador in ("contiene", "no_contiene"):
            valor = self.requerido("valor")
            patron = "%{0}%".format(valor)
            comparacion = "CAST({0} AS VARCHAR) ILIKE {1}".format(
                col, agregar_param(inline, patron, params)
            )
            condicion = comparacion
            if operador == "no_contiene":
                condicion = "NOT ({0})".format(comparacion)

        elif operador == "entre":
            valor = self.requerido("valor")
            valor2 = self.requerido("valor2")
            condicion = "{0} BETWEEN {1} AND {2}".format(
                col,
                agregar_param(inline, valor, params),
                agregar_param(inline, valor2, params),
            )

        else:
            if operador not in _COMPARACION:
                raise ErrorPaso(
                    "Operador '{0}' no soportado. Usa: {1}.".format(
                        operador, ", ".join(OPERADORES)
                    )
                )
            valor = self.requerido("valor")
            condicion = "{0} {1} {2}".format(
                col, _COMPARACION[operador], agregar_param(inline, valor, params)
            )

        sql = "SELECT * FROM {0} WHERE {1}".format(ctx.fuente, condicion)
        return sql, params

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(ctx.columnas)


@registrar
class Seleccionar(Paso):
    op = "seleccionar"
    etiqueta = "Seleccionar / renombrar"
    parametros = [
        Param(
            tipo="columnas",
            nombre="columnas",
            etiqueta="Columnas",
            ayuda="Columnas a conservar, en el orden deseado.",
        ),
        Param(
            tipo="valor",
            nombre="renombrar",
            etiqueta="Renombrar",
            requerido=False,
            ayuda="Mapa opcional {columna_original: nuevo_nombre}.",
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
        columnas = self.requerido("columnas")
        if isinstance(columnas, str):
            columnas = [columnas]
        if not isinstance(columnas, (list, tuple)) or not columnas:
            raise ErrorPaso("'columnas' debe ser una lista no vacia.")

        renombrar = self.obtener("renombrar") or {}
        if isinstance(renombrar, (list, tuple)):
            renombrar = dict(renombrar)
        if not isinstance(renombrar, dict):
            raise ErrorPaso("'renombrar' debe ser un mapa columna -> alias.")

        expresiones: List[str] = []
        salida: List[str] = []
        for columna in columnas:
            origen = exigir_columna(ctx, columna)
            alias = renombrar.get(origen, origen)
            if str(alias) == origen:
                expresiones.append(citar_ident(origen))
            else:
                expresiones.append(
                    "{0} AS {1}".format(citar_ident(origen), citar_ident(alias))
                )
            salida.append(str(alias))

        self._salida = salida
        sql = "SELECT {0} FROM {1}".format(", ".join(expresiones), ctx.fuente)
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(self._salida)


_TOKENS_PROHIBIDOS = (";", "--", "/*", "*/")

_FUNCIONES_PERMITIDAS = {
    "ABS",
    "ARRAY",
    "ARRAY_AGG",
    "AVG",
    "CASE",
    "CAST",
    "CEIL",
    "COALESCE",
    "CONCAT",
    "COUNT",
    "CURRENT_DATE",
    "CURRENT_TIME",
    "CURRENT_TIMESTAMP",
    "DATE_ADD",
    "DATE_SUB",
    "DATE_TRUNC",
    "DATEDIFF",
    "DENSE_RANK",
    "EXP",
    "EXTRACT",
    "FIRST_VALUE",
    "FLOOR",
    "GREATEST",
    "GROUP_CONCAT",
    "IF",
    "LAG",
    "LAST_VALUE",
    "LEAD",
    "LEAST",
    "LENGTH",
    "LN",
    "LOG",
    "LOWER",
    "MAX",
    "MEDIAN",
    "MIN",
    "NULLIF",
    "POWER",
    "RANK",
    "REGEXP_LIKE",
    "REGEXP_REPLACE",
    "REPLACE",
    "ROUND",
    "ROW_NUMBER",
    "SQRT",
    "STDDEV",
    "STR_TO_TIME",
    "SUBSTRING",
    "SUM",
    "TIME_TO_STR",
    "TIMESTAMP_TRUNC",
    "TRIM",
    "TRY_CAST",
    "UPPER",
}

_NOMBRES_ANONIMOS_PERMITIDOS = {
    "now",
    "current_date",
    "current_time",
    "current_timestamp",
    "date_diff",
    "datediff",
    "date_trunc",
    "if",
    "strftime",
    "strptime",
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
    "Table",
    "Subquery",
    "Select",
    "Union",
    "From",
    "With",
    "ReadCSV",
    "ReadParquet",
    "LoadData",
    "DDL",
    "DML",
)

_NODOS_PROHIBIDOS = tuple(
    clase
    for clase in (
        getattr(sqlglot_exp, nombre, None) if sqlglot_exp is not None else None
        for nombre in _NOMBRES_PROHIBIDOS
    )
    if clase is not None
)


def _validar_funciones(consulta: Any) -> None:
    for nodo in consulta.walk():
        if isinstance(nodo, sqlglot_exp.Anonymous):
            nombre = (nodo.name or "").lower()
            if nombre not in _NOMBRES_ANONIMOS_PERMITIDOS:
                raise ErrorPaso(
                    "La funcion '{0}' no esta permitida en una columna "
                    "calculada.".format(nombre)
                )
        elif isinstance(nodo, sqlglot_exp.Func):
            nombre = (nodo.sql_name() or "").upper()
            if nombre not in _FUNCIONES_PERMITIDAS:
                raise ErrorPaso(
                    "La funcion '{0}' no esta permitida en una columna "
                    "calculada.".format(nombre)
                )


def _validar_columnas(consulta: Any, columnas: Optional[List[str]]) -> None:
    permitidas = {str(columna).lower() for columna in (columnas or [])}
    for nodo in consulta.walk():
        if not isinstance(nodo, sqlglot_exp.Column):
            continue
        if len(nodo.parts) > 1:
            raise ErrorPaso(
                "La expresion no puede referenciar tablas; usa solo columnas "
                "del paso anterior: '{0}'.".format(nodo.sql())
            )
        nombre = nodo.name
        if permitidas and nombre.lower() not in permitidas:
            raise ErrorPaso(
                "La columna '{0}' no existe en este punto del pipeline. "
                "Disponibles: {1}.".format(nombre, ", ".join(columnas or []))
            )


def validar_expresion(
    expresion: Any, columnas: Optional[List[str]] = None
) -> str:
    """Valida una expresion de columna calculada con sqlglot y allow-list."""
    texto = str(expresion or "").strip()
    if not texto:
        raise ErrorPaso("La expresion de la columna calculada esta vacia.")

    if sqlglot is None:  # pragma: no cover - entorno sin sqlglot
        for token in _TOKENS_PROHIBIDOS:
            if token in texto:
                raise ErrorPaso(
                    "La expresion contiene el token no permitido '{0}'.".format(
                        token
                    )
                )
        return texto

    try:
        consultas = [c for c in sqlglot.parse(texto, read="duckdb") if c is not None]
    except Exception as exc:
        raise ErrorPaso(
            "No se pudo interpretar la expresion: {0}".format(exc)
        ) from exc

    if len(consultas) != 1:
        raise ErrorPaso("La expresion debe ser una sola sentencia.")

    consulta = consultas[0]
    for nodo in consulta.walk():
        if _NODOS_PROHIBIDOS and isinstance(nodo, _NODOS_PROHIBIDOS):
            raise ErrorPaso(
                "La expresion contiene una construccion no permitida: "
                "'{0}'.".format(type(nodo).__name__)
            )

    _validar_funciones(consulta)
    _validar_columnas(consulta, columnas)
    return texto


@registrar
class Calculada(Paso):
    op = "calculada"
    etiqueta = "Columna calculada"
    parametros = [
        Param(
            tipo="valor",
            nombre="nombre",
            etiqueta="Nuevo nombre",
            ayuda="Nombre de la columna resultante.",
        ),
        Param(
            tipo="expresion",
            nombre="expr",
            etiqueta="Expresion SQL",
            ayuda="Expresion SQL, por ejemplo date_diff('minute', a, b)/60.0.",
        ),
    ]

    def validar(self, ctx: Contexto) -> List[str]:
        errores: List[str] = []
        try:
            nombre = str(self.requerido("nombre"))
            if not nombre:
                raise ErrorPaso("La columna calculada requiere un nombre.")
        except ErrorPaso as exc:
            errores.append(str(exc))
        try:
            validar_expresion(self.requerido("expr"), ctx.columnas)
        except ErrorPaso as exc:
            errores.append(str(exc))
        return errores

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        nombre = str(self.requerido("nombre"))
        expresion = validar_expresion(self.requerido("expr"), ctx.columnas)
        sql = "SELECT *, ({0}) AS {1} FROM {2}".format(
            expresion, citar_ident(nombre), ctx.fuente
        )
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        nombre = str(self.obtener("nombre", ""))
        salida = [col for col in ctx.columnas if col != nombre]
        salida.append(nombre)
        return salida


FUNCIONES = [
    "sum",
    "count",
    "avg",
    "min",
    "max",
    "median",
    "count_distinct",
    "stddev",
]


def _normalizar_agregaciones(agg: Any) -> List[Dict[str, str]]:
    """Acepta {col: func} o [{columna, funcion, alias}] y lo unifica."""
    resultado: List[Dict[str, str]] = []
    if not agg:
        return resultado
    if isinstance(agg, dict):
        for columna, definicion in agg.items():
            if isinstance(definicion, dict):
                funcion = definicion.get("func") or definicion.get("funcion")
                alias = definicion.get("alias")
            else:
                funcion = definicion
                alias = None
            resultado.append(
                {
                    "columna": str(columna),
                    "funcion": str(funcion or "").lower(),
                    "alias": str(alias or columna),
                }
            )
        return resultado
    if isinstance(agg, (list, tuple)):
        for item in agg:
            if not isinstance(item, dict):
                raise ErrorPaso("Cada agregacion debe ser un objeto.")
            columna = item.get("columna") or item.get("col")
            funcion = str(item.get("funcion") or item.get("func") or "").lower()
            alias = item.get("alias") or columna
            resultado.append(
                {"columna": str(columna), "funcion": funcion, "alias": str(alias)}
            )
        return resultado
    raise ErrorPaso("'agg' debe ser un mapa o una lista de agregaciones.")


@registrar
class Agrupar(Paso):
    op = "agrupar"
    etiqueta = "Agrupar / resumir"
    parametros = [
        Param(
            tipo="columnas",
            nombre="por",
            etiqueta="Agrupar por",
            requerido=False,
            ayuda="Columnas de agrupacion. Vacio = total general.",
            default=[],
        ),
        Param(
            tipo="valor",
            nombre="agg",
            etiqueta="Agregaciones",
            ayuda="Mapa {columna: funcion} o lista de {columna, funcion, alias}.",
            widget="agg",
        ),
    ]

    def __init__(self, params: Any = None) -> None:
        super().__init__(params)
        self._salida: List[str] = []

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        por = self.obtener("por") or []
        if isinstance(por, str):
            por = [por]
        if not isinstance(por, (list, tuple)):
            raise ErrorPaso("'por' debe ser una lista de columnas.")

        agregaciones = _normalizar_agregaciones(self.obtener("agg"))
        if not por and not agregaciones:
            raise ErrorPaso("El paso 'agrupar' requiere 'por' o 'agg'.")

        seleccion: List[str] = []
        salida: List[str] = []
        for columna in por:
            nombre = exigir_columna(ctx, columna)
            seleccion.append(citar_ident(nombre))
            salida.append(nombre)

        for agregacion in agregaciones:
            if not agregacion["columna"]:
                raise ErrorPaso("Cada agregacion requiere una columna.")
            if agregacion["funcion"] not in FUNCIONES:
                raise ErrorPaso(
                    "Funcion '{0}' no soportada. Usa: {1}.".format(
                        agregacion["funcion"], ", ".join(FUNCIONES)
                    )
                )
            nombre = exigir_columna(ctx, agregacion["columna"])
            if agregacion["funcion"] == "count_distinct":
                expresion = "count(DISTINCT {0})".format(citar_ident(nombre))
            else:
                expresion = "{0}({1})".format(
                    agregacion["funcion"], citar_ident(nombre)
                )
            alias = agregacion["alias"]
            seleccion.append("{0} AS {1}".format(expresion, citar_ident(alias)))
            salida.append(alias)

        sql = "SELECT {0} FROM {1}".format(", ".join(seleccion), ctx.fuente)
        if por:
            posiciones = ", ".join(str(indice + 1) for indice in range(len(por)))
            sql += " GROUP BY {0}".format(posiciones)

        self._salida = salida
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(self._salida)


_DESC = {"desc", "descendente", "d", "-1", "descend"}


@registrar
class Ordenar(Paso):
    op = "ordenar"
    etiqueta = "Ordenar"
    parametros = [
        Param(
            tipo="columnas",
            nombre="columnas",
            etiqueta="Ordenar por",
            ayuda="Lista de columnas o de {columna, orden: asc|desc}.",
            widget="orden",
        )
    ]

    def compilar(
        self, ctx: Contexto, *, inline: bool = False
    ) -> Tuple[str, List[Any]]:
        columnas = self.requerido("columnas")
        if isinstance(columnas, str):
            columnas = [columnas]
        if not isinstance(columnas, (list, tuple)) or not columnas:
            raise ErrorPaso("'columnas' debe ser una lista no vacia.")

        criterios: List[str] = []
        for item in columnas:
            if isinstance(item, dict):
                columna = item.get("columna") or item.get("col")
                orden = item.get("orden", "asc")
            else:
                columna = item
                orden = "asc"
            nombre = exigir_columna(ctx, columna)
            sentido = "DESC" if str(orden).lower() in _DESC else "ASC"
            criterios.append("{0} {1}".format(citar_ident(nombre), sentido))

        sql = "SELECT * FROM {0} ORDER BY {1}".format(
            ctx.fuente, ", ".join(criterios)
        )
        return sql, []

    def columnas_salida(self, ctx: Contexto) -> List[str]:
        return list(ctx.columnas)


from . import pasos_avanzados  # noqa: E402,F401  (registra los pasos extendidos)
from . import sql_libre  # noqa: E402,F401  (registra el paso SQL libre)
