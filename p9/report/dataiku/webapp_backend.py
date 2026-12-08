# -*- coding: utf-8 -*-
"""Backend Dash para la webapp nativa de Dataiku DSS 14.

Este archivo se pega en el editor Python de una webapp Dash creada por
Dataiku. DSS ya crea el objeto global `app` y arranca el servidor: no se
debe ejecutar app.run() ni crear otro Dash().
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd
from dash import (
    ALL,
    Input,
    Output,
    State,
    callback_context,
    dash_table,
    dcc,
    html,
    no_update,
)
from dash.exceptions import PreventUpdate

from incidentes_lib import charts, config, duckdb_engine, parsing, pasos, pipeline, styles


MESES_ES = {
    1: "enero",
    2: "febrero",
    3: "marzo",
    4: "abril",
    5: "mayo",
    6: "junio",
    7: "julio",
    8: "agosto",
    9: "septiembre",
    10: "octubre",
    11: "noviembre",
    12: "diciembre",
}
DIAS_ES = [
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
]

DASH_OUTPUT_COUNT = 21
MAIN_OUTPUT_COUNT = 25
CACHE: Dict[str, Any] = {"job_id": None, "frame": None}
START_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()

PIPELINE_CACHE: "OrderedDict[str, Any]" = OrderedDict()
PIPELINE_CACHE_LOCK = threading.Lock()
PIPELINE_CACHE_LIMIT = 4

DASHBOARD_REQUIRED_COLUMNS = {
    "opened_at",
    "opened_date",
    "priority",
    "contact_type",
    "app",
    "assignment_group",
    "mttr_hours",
    "resolution_category",
    "tsa",
    "reassignment_count",
    "weekday_num",
    "hour",
    "is_closed",
}

TABLE_REQUIRED_COLUMNS = {
    "number",
    "short_description",
    "app",
    "priority",
    "assignment_group",
    "contact_type",
    "opened_at",
    "mttr_hours",
    "resolution_category",
    "tsa",
    "city",
}

CATALOGO = {entrada["op"]: entrada for entrada in pasos.catalogo()}
OPCIONES_CATALOGO = [
    {"label": entrada["etiqueta"], "value": entrada["op"]}
    for entrada in sorted(pasos.catalogo(), key=lambda item: item["etiqueta"])
    if entrada["op"] not in ("sql", "unir")
]
MODOS = [
    {"label": "Bloqueado", "value": "bloqueado"},
    {"label": "Parametrizado", "value": "parametrizado"},
    {"label": "Libre", "value": "libre"},
]

INDEX_TEMPLATE = """<!DOCTYPE html>
<html>
<head>
  {%metas%}
  <title>{%title%}</title>
  {%favicon%}
  {%css%}
  <style>
__APP_CSS__
  </style>
</head>
<body>
  {%app_entry%}
  <footer>
    {%config%}
    {%scripts%}
    {%renderer%}
  </footer>
</body>
</html>"""


def _today_es() -> str:
    today = datetime.now()
    return "{} {} de {} de {}".format(
        DIAS_ES[today.weekday()],
        today.day,
        MESES_ES[today.month],
        today.year,
    )


def _fmt_int(value) -> str:
    return "—" if value is None else "{:,}".format(int(value))


def _fmt_hours(value) -> str:
    return "—" if value is None else "{:,.2f} h".format(float(value))


def _fmt_decimal(value) -> str:
    return "—" if value is None else "{:.2f}".format(float(value))


def _kpi_card(label: str, value_id: str, hint: str) -> html.Div:
    return html.Div(
        className="kpi-card",
        children=[
            html.P(label, className="kpi-label"),
            html.H2("—", id=value_id, className="kpi-value"),
            html.P(hint, className="kpi-hint"),
        ],
    )


def _chart_card(
    title: str,
    subtitle: str,
    children,
    class_name: str = "",
    header_extra=None,
) -> html.Div:
    return html.Div(
        className="chart-card {}".format(class_name).strip(),
        children=[
            html.Div(
                className="card-head",
                children=[
                    html.Div(
                        className="card-titles",
                        children=[
                            html.H3(title),
                            html.P(subtitle),
                        ],
                    ),
                    header_extra if header_extra is not None else html.Span(),
                ],
            ),
            children,
        ],
    )


def _parametros_catalogo(op: str) -> List[Dict[str, Any]]:
    entrada = CATALOGO.get(op) or {}
    return entrada.get("parametros") or []


def _widget_param(op: str, nombre: str) -> str:
    for meta in _parametros_catalogo(op):
        if meta.get("nombre") == nombre:
            return meta.get("widget") or meta.get("tipo") or "valor"
    return "valor"


def _defaults_paso(op: str) -> Dict[str, Any]:
    defaults: Dict[str, Any] = {}
    for meta in _parametros_catalogo(op):
        valor = meta.get("default")
        if valor not in (None, "", [], {}):
            defaults[meta["nombre"]] = valor
    return defaults


def _nuevo_paso(op: str) -> Dict[str, Any]:
    entrada = CATALOGO.get(op) or {}
    return {
        "id": uuid.uuid4().hex[:8],
        "op": op,
        "etiqueta": entrada.get("etiqueta") or op,
        "params": _defaults_paso(op),
    }


def _modo_permite(modo: str, accion: str) -> bool:
    reglas = {
        "bloqueado": set(),
        "parametrizado": {"editar"},
        "libre": {"editar", "agregar", "eliminar", "reordenar"},
    }
    return accion in reglas.get(str(modo or "libre").lower(), reglas["libre"])


def _id_param(paso_id: str, nombre: str) -> Dict[str, str]:
    return {"type": "p", "paso": paso_id, "param": nombre}


def _id_dir(paso_id: str, nombre: str) -> Dict[str, str]:
    return {"type": "dir", "paso": paso_id, "param": nombre}


def _id_accion(paso_id: str, accion: str) -> Dict[str, str]:
    return {"type": "accion", "paso": paso_id, "accion": accion}


def _valor_orden(valor: Any):
    columnas: List[str] = []
    direccion = "asc"
    if isinstance(valor, list):
        for item in valor:
            if isinstance(item, dict):
                columna = item.get("columna") or item.get("col")
                if columna:
                    columnas.append(str(columna))
                sentido = str(item.get("orden") or "asc").lower()
                if sentido in ("desc", "descendente", "d", "-1", "descend"):
                    direccion = "desc"
            elif item:
                columnas.append(str(item))
    elif isinstance(valor, str) and valor:
        columnas = [valor]
    return columnas, direccion


def _coerce_param(widget: str, valor: Any) -> Any:
    if widget in ("columnas", "lista"):
        if isinstance(valor, list):
            return [str(item) for item in valor if str(item).strip()]
        if isinstance(valor, str):
            return [item.strip() for item in valor.split(",") if item.strip()]
        return []
    if widget == "agg":
        if isinstance(valor, (dict, list)):
            return valor
        if valor is None or str(valor).strip() == "":
            return {}
        try:
            data = json.loads(valor)
        except Exception:
            return str(valor)
        return data if isinstance(data, (dict, list)) else str(valor)
    if widget == "mapa":
        if isinstance(valor, dict):
            return valor
        if valor is None or str(valor).strip() == "":
            return {}
        try:
            data = json.loads(valor)
        except Exception:
            return str(valor)
        return data if isinstance(data, dict) else str(valor)
    if widget == "numero":
        if valor is None or valor == "":
            return None
        try:
            return int(valor)
        except (TypeError, ValueError):
            try:
                return float(valor)
            except (TypeError, ValueError):
                return valor
    return valor


def _opciones_columnas(columnas: List[str]) -> List[Dict[str, str]]:
    return [{"label": str(columna), "value": str(columna)} for columna in columnas]


def _frame_dataset(store: Optional[Dict[str, Any]]):
    if not store or store.get("status") != "done":
        return None
    try:
        return _load_cached_or_dataset(store)
    except Exception:
        return None


def _columnas_dataset(store: Optional[Dict[str, Any]]) -> List[str]:
    frame = _frame_dataset(store)
    return list(frame.columns) if frame is not None else []


def _validar_pasos(lista, columnas, frame=None):
    if not lista:
        return []
    try:
        return pipeline.validar_cadena(lista, columnas, frame=frame)
    except Exception:
        return []


def _cadena_con_sql(lista, sql_store, modo):
    cadena = [dict(paso) for paso in (lista or [])]
    if str(modo or "").lower() != "libre":
        return cadena
    sql_store = sql_store or {}
    if not sql_store.get("activo"):
        return cadena
    consulta = str(sql_store.get("consulta") or "").strip()
    if not consulta:
        return cadena
    cadena.append(
        {
            "id": "sql-libre",
            "op": "sql",
            "etiqueta": "SQL libre",
            "params": {"consulta": consulta},
        }
    )
    return cadena


def _sql_estado(resultado) -> str:
    if not resultado:
        return "Escribe una consulta y presiona Validar SQL."
    if resultado.get("ok"):
        return "Consulta válida."
    errores = resultado.get("errores") or []
    return "Consulta con error: " + " | ".join(str(error) for error in errores)


def _sql_columnas(resultado) -> str:
    if not resultado or not resultado.get("ok"):
        return ""
    columnas = resultado.get("columnas") or []
    if not columnas:
        return "Columnas: (sin inferir)"
    return "Columnas: " + ", ".join(str(columna) for columna in columnas)


def _hash_pasos(cadena) -> str:
    payload = json.dumps(
        cadena or [], sort_keys=True, ensure_ascii=False, default=str
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _pipeline_clave(store, cadena) -> str:
    datos = str(
        (store or {}).get("content_hash")
        or (store or {}).get("job_id")
        or "sin-datos"
    )
    return "{0}:{1}".format(datos, _hash_pasos(cadena))


def _pipeline_cache_get(clave):
    if not clave:
        return None
    with PIPELINE_CACHE_LOCK:
        frame = PIPELINE_CACHE.get(clave)
        if frame is not None:
            PIPELINE_CACHE.move_to_end(clave)
        return frame


def _pipeline_cache_set(clave, frame):
    if not clave or frame is None:
        return
    with PIPELINE_CACHE_LOCK:
        PIPELINE_CACHE[clave] = frame
        PIPELINE_CACHE.move_to_end(clave)
        while len(PIPELINE_CACHE) > PIPELINE_CACHE_LIMIT:
            PIPELINE_CACHE.popitem(last=False)


def _dashboard_compatible(frame) -> bool:
    return DASHBOARD_REQUIRED_COLUMNS.issubset(set(frame.columns))


def _table_compatible(frame) -> bool:
    return TABLE_REQUIRED_COLUMNS.issubset(set(frame.columns))


def _apply_filters_safe(
    frame, start_date, end_date, priorities, apps, groups
):
    columnas = set(frame.columns)
    try:
        return duckdb_engine.apply_filters(
            frame,
            start_date if "opened_at" in columnas else None,
            end_date if "opened_at" in columnas else None,
            priorities if "priority" in columnas else None,
            apps if "app" in columnas else None,
            groups if "assignment_group" in columnas else None,
        )
    except Exception:
        return frame.copy()


def _generic_table_columns(frame):
    return [{"name": str(columna), "id": str(columna)} for columna in frame.columns]


def _generic_table_records(frame, limit=500):
    vista = frame.head(limit).copy()
    for columna in vista.columns:
        if pd.api.types.is_datetime64_any_dtype(vista[columna]):
            vista[columna] = vista[columna].dt.strftime("%Y-%m-%d %H:%M")
    vista = vista.astype(object).where(pd.notna(vista), None)
    return vista.to_dict("records")


def _analysis_valido(store, analysis) -> bool:
    if not analysis or not analysis.get("activo"):
        return False
    datos = str(
        (store or {}).get("content_hash")
        or (store or {}).get("job_id")
        or ""
    )
    return bool(datos) and analysis.get("hash_datos") == datos


def _frame_para_render(store, analysis):
    if _analysis_valido(store, analysis):
        frame = _pipeline_cache_get((analysis or {}).get("hash"))
        if frame is not None:
            return frame
        try:
            base = _load_cached_or_dataset(store)
            resultado = pipeline.ejecutar(
                base,
                (analysis or {}).get("pasos") or [],
                list(base.columns),
            )
            resultado = _normalize_output(resultado)
            _pipeline_cache_set((analysis or {}).get("hash"), resultado)
            return resultado
        except Exception:
            pass
    return _load_cached_or_dataset(store)


def _componente_param(meta, widget, valor, opciones, paso_id, editable):
    componente_id = _id_param(paso_id, meta["nombre"])
    disabled = not editable

    if widget == "columna":
        if opciones:
            return dcc.Dropdown(
                id=componente_id,
                options=opciones,
                value=valor if isinstance(valor, str) or valor is None else str(valor),
                disabled=disabled,
                className="dark-dropdown",
                clearable=True,
            )
        return dcc.Input(
            id=componente_id,
            value=valor if valor is not None else "",
            disabled=disabled,
            className="step-input",
            type="text",
        )

    if widget == "columnas":
        if opciones:
            valores = valor if isinstance(valor, list) else ([valor] if valor else [])
            return dcc.Dropdown(
                id=componente_id,
                options=opciones,
                value=[str(item) for item in valores if item],
                multi=True,
                disabled=disabled,
                className="dark-dropdown",
            )
        texto = ", ".join(str(item) for item in valor) if isinstance(valor, list) else (valor or "")
        return dcc.Input(
            id=componente_id,
            value=texto,
            disabled=disabled,
            className="step-input",
            type="text",
        )

    if widget == "lista":
        texto = ", ".join(str(item) for item in valor) if isinstance(valor, list) else (valor or "")
        return dcc.Input(
            id=componente_id,
            value=texto,
            disabled=disabled,
            className="step-input",
            type="text",
        )

    if widget == "opcion":
        opciones_meta = [
            {"label": str(opcion), "value": opcion}
            for opcion in (meta.get("opciones") or [])
        ]
        return dcc.Dropdown(
            id=componente_id,
            options=opciones_meta,
            value=valor,
            disabled=disabled,
            className="dark-dropdown",
            clearable=False,
        )

    if widget == "numero":
        return dcc.Input(
            id=componente_id,
            value=valor,
            disabled=disabled,
            className="step-input",
            type="number",
        )

    if widget == "expresion":
        return dcc.Textarea(
            id=componente_id,
            value=valor or "",
            disabled=disabled,
            className="step-textarea",
        )

    if widget in ("agg", "mapa"):
        texto = (
            json.dumps(valor, ensure_ascii=False, indent=2)
            if isinstance(valor, (dict, list))
            else (valor or "")
        )
        return dcc.Textarea(
            id=componente_id,
            value=texto,
            disabled=disabled,
            className="step-textarea",
        )

    if widget == "orden":
        columnas, direccion = _valor_orden(valor)
        if opciones:
            selector = dcc.Dropdown(
                id=componente_id,
                options=opciones,
                value=columnas,
                multi=True,
                disabled=disabled,
                className="dark-dropdown",
            )
        else:
            selector = dcc.Input(
                id=componente_id,
                value=", ".join(columnas),
                disabled=disabled,
                className="step-input",
                type="text",
            )
        direccion_input = dcc.Dropdown(
            id=_id_dir(paso_id, meta["nombre"]),
            options=[
                {"label": "Ascendente", "value": "asc"},
                {"label": "Descendente", "value": "desc"},
            ],
            value=direccion,
            clearable=False,
            disabled=disabled,
            className="dark-dropdown step-dir",
        )
        return html.Div(
            className="step-order",
            children=[selector, direccion_input],
        )

    if widget == "fuente":
        return dcc.Input(
            id=componente_id,
            value=valor or "",
            disabled=disabled,
            className="step-input",
            type="text",
        )

    return dcc.Input(
        id=componente_id,
        value="" if valor is None else str(valor),
        disabled=disabled,
        className="step-input",
        type="text",
    )


def _form_paso(paso, entrada_columnas, modo):
    op = paso.get("op")
    params = paso.get("params") or {}
    paso_id = paso.get("id")
    opciones = _opciones_columnas(entrada_columnas)
    editable = _modo_permite(modo, "editar")
    campos = []
    for meta in _parametros_catalogo(op):
        widget = meta.get("widget") or meta.get("tipo") or "valor"
        valor = params.get(meta["nombre"], meta.get("default"))
        children = [
            html.Label(meta.get("etiqueta") or meta["nombre"], className="step-label"),
            _componente_param(meta, widget, valor, opciones, paso_id, editable),
        ]
        if meta.get("ayuda"):
            children.append(html.Span(meta["ayuda"], className="step-help"))
        campos.append(html.Div(className="step-field", children=children))
    return html.Div(className="step-form", children=campos)


def _resumen_pasos(lista, reporte, modo) -> str:
    if not lista:
        return "Sin pasos. Agrega uno desde el catálogo para comenzar."
    ok = sum(1 for resultado in reporte if resultado.get("ok"))
    errores = len(reporte) - ok
    return "{0} pasos · {1} ok · {2} con error · modo {3}".format(
        len(lista), ok, errores, modo or "libre"
    )


def _indice_paso(lista, paso_id):
    for indice, paso in enumerate(lista):
        if paso.get("id") == paso_id:
            return indice
    return None


def _mismo(valor_a, valor_b) -> bool:
    return valor_a == valor_b


def _step_card(paso, indice, entrada_columnas, resultado, modo, total):
    paso_id = paso.get("id")
    ok = bool(resultado and resultado.get("ok"))
    errores = (resultado or {}).get("errores") or []
    badge = html.Span(
        "OK" if ok else "Roto",
        className="step-badge step-badge--ok" if ok else "step-badge step-badge--error",
    )
    acciones = html.Div(
        className="step-actions",
        children=[
            html.Button(
                "↑",
                id=_id_accion(paso_id, "subir"),
                n_clicks=0,
                className="btn-step",
                disabled=(not _modo_permite(modo, "reordenar") or indice == 0),
            ),
            html.Button(
                "↓",
                id=_id_accion(paso_id, "bajar"),
                n_clicks=0,
                className="btn-step",
                disabled=(not _modo_permite(modo, "reordenar") or indice == total - 1),
            ),
            html.Button(
                "Eliminar",
                id=_id_accion(paso_id, "eliminar"),
                n_clicks=0,
                className="btn-step btn-step--danger",
                disabled=not _modo_permite(modo, "eliminar"),
            ),
        ],
    )
    children = [
        html.Div(
            className="step-card-head",
            children=[
                html.Div(
                    className="step-title",
                    children=[
                        html.Span("{0}. ".format(indice + 1)),
                        html.Span(paso.get("etiqueta") or paso.get("op")),
                    ],
                ),
                html.Div(className="step-meta", children=[badge, acciones]),
            ],
        ),
        _form_paso(paso, entrada_columnas, modo),
    ]
    if errores:
        children.insert(
            1,
            html.Ul(
                className="step-errors",
                children=[html.Li(error) for error in errores],
            ),
        )
    return html.Div(className="step-card", children=children)


def _render_constructor(store, dataset_store, modo, sql_store=None):
    lista = (store or {}).get("pasos") or []
    frame = _frame_dataset(dataset_store)
    columnas = list(frame.columns) if frame is not None else []
    cadena = _cadena_con_sql(lista, sql_store, modo)
    reporte = _validar_pasos(cadena, columnas, frame=frame)

    tarjetas = []
    entrada = columnas
    for indice, paso in enumerate(lista):
        resultado = reporte[indice] if indice < len(reporte) else None
        tarjetas.append(
            _step_card(paso, indice, entrada, resultado, modo, len(lista))
        )
        entrada = (resultado or {}).get("columnas", entrada)
    if not tarjetas:
        tarjetas = [
            html.Div(
                "Aún no hay pasos. Agrega uno desde el catálogo.",
                className="steps-empty",
            )
        ]

    incluye_sql = len(cadena) > len(lista)
    resultado_sql = (
        reporte[len(lista)]
        if incluye_sql and len(reporte) > len(lista)
        else None
    )
    es_libre = str(modo or "").lower() == "libre"
    toggle_style = {"display": "block"} if es_libre else {"display": "none"}
    activo = es_libre and bool((sql_store or {}).get("activo"))
    panel_style = {"display": "block"} if activo else {"display": "none"}

    return (
        tarjetas,
        _resumen_pasos(cadena, reporte, modo),
        toggle_style,
        panel_style,
        _sql_estado(resultado_sql),
        _sql_columnas(resultado_sql),
    )


def build_layout():
    header = html.Div(
        className="app-header",
        children=[
            html.Div(
                className="brand",
                children=[
                    html.Div(
                        className="brand-logo-css",
                        title="Banamex",
                        children=[
                            html.Span("B", className="brand-logo-letter")
                        ],
                    ),
                    html.Div(
                        className="brand-text",
                        children=[
                            html.H1("Banamex"),
                            html.P("Reporte de Incidentes"),
                        ],
                    ),
                ],
            ),
            html.Div(_today_es(), className="header-date"),
        ],
    )

    description = html.P(
        "Centralizador para realizar gestión operativa en el manejo del control "
        "de incidentes. Capacidad del sistema para subir los reportes generados "
        "desde ServiceNow correspondientes a las áreas: Incidentes y cambios.",
        className="page-description",
    )

    upload_section = html.Div(
        className="upload-section",
        children=[
            html.P(
                "Permitir la carga del archivo correspondiente al reporte de incidentes",
                className="upload-label",
            ),
            html.Div(
                className="upload-row",
                children=[
                    dcc.Upload(
                        id="upload-data",
                        className="upload-control",
                        multiple=False,
                        accept=".csv,.xlsx",
                        children=html.Div(
                            className="upload-inner",
                            children=[
                                html.Span("↑", className="upload-icon"),
                                html.Div(
                                    children=[
                                        html.Span(
                                            "Subir reporte", className="upload-title"
                                        ),
                                        html.Span(
                                            "CSV o Excel (.xlsx)",
                                            className="upload-hint",
                                        ),
                                    ]
                                ),
                            ],
                        ),
                    ),
                    html.Button(
                        "Autorizar análisis",
                        id="btn-analyze",
                        className="btn-analyze",
                        n_clicks=0,
                        disabled=True,
                    ),
                ],
            ),
            html.Div(
                className="force-reprocess",
                children=[
                    dcc.Checklist(
                        id="force-reprocess",
                        options=[
                            {
                                "label": "Forzar reproceso",
                                "value": "force",
                            }
                        ],
                        value=[],
                    )
                ],
            ),
            html.Div(
                id="upload-filename",
                className="upload-filename",
                children="Ningún archivo seleccionado",
            ),
            html.P(
                "El archivo se guarda en Dataiku y el procesamiento se ejecuta "
                "en el Flow del proyecto.",
                className="upload-flow-note",
            ),
            html.Div(id="analysis-error", className="error-box"),
        ],
    )

    filters = html.Div(
        className="filters",
        children=[
            html.Div(
                className="filter-field",
                children=[
                    html.Label("Periodo", className="filter-label"),
                    dcc.DatePickerRange(
                        id="filter-dates",
                        display_format="DD/MM/YYYY",
                        first_day_of_week=1,
                        start_date_placeholder_text="Desde",
                        end_date_placeholder_text="Hasta",
                        minimum_nights=0,
                        className="date-filter",
                    ),
                ],
            ),
            html.Div(
                className="filter-field",
                children=[
                    html.Label("Prioridad", className="filter-label"),
                    dcc.Dropdown(
                        id="filter-priority",
                        multi=True,
                        placeholder="Todas",
                        className="dark-dropdown",
                    ),
                ],
            ),
            html.Div(
                className="filter-field",
                children=[
                    html.Label("Aplicación", className="filter-label"),
                    dcc.Dropdown(
                        id="filter-app",
                        multi=True,
                        placeholder="Todas",
                        className="dark-dropdown",
                    ),
                ],
            ),
            html.Div(
                className="filter-field",
                children=[
                    html.Label("Grupo de asignación", className="filter-label"),
                    dcc.Dropdown(
                        id="filter-group",
                        multi=True,
                        placeholder="Todos",
                        className="dark-dropdown",
                    ),
                ],
            ),
            html.Button(
                "Limpiar filtros",
                id="btn-clear-filters",
                className="btn-ghost",
                n_clicks=0,
                disabled=True,
            ),
        ],
    )

    kpis = html.Div(
        className="kpi-grid",
        children=[
            _kpi_card("Incidentes", "kpi-total", "Registros analizados"),
            _kpi_card("MTTR mediana", "kpi-mttr-median", "Tiempo de resolución"),
            _kpi_card("MTTR p90", "kpi-mttr-p90", "Percentil 90"),
            _kpi_card("Reasignaciones", "kpi-reassign", "Promedio por incidente"),
            _kpi_card("Grupos activos", "kpi-groups", "Con carga en el periodo"),
        ],
    )

    daily_card = _chart_card(
        "Incidentes por día",
        "Evolución del volumen de reportes en el periodo",
        dcc.Graph(
            id="chart-daily",
            figure=charts.empty_figure("Sube un reporte para visualizar"),
            config=charts.GRAPH_CONFIG,
            className="chart-graph",
            style={"height": "270px"},
        ),
        class_name="daily-card",
        header_extra=dcc.Checklist(
            id="toggle-peak",
            options=[{"label": "Excluir días pico", "value": "peak"}],
            value=[],
            className="peak-toggle",
        ),
    )

    side_card = _chart_card(
        "Prioridad y canal",
        "Composición de la demanda recibida",
        html.Div(
            className="side-charts",
            children=[
                html.Div(
                    className="mini-chart",
                    children=[
                        html.P("Prioridad", className="mini-title"),
                        dcc.Graph(
                            id="chart-priority",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "215px"},
                        ),
                    ],
                ),
                html.Div(
                    className="mini-chart",
                    children=[
                        html.P("Canal de contacto", className="mini-title"),
                        dcc.Graph(
                            id="chart-contact",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "215px"},
                        ),
                    ],
                ),
            ],
        ),
        class_name="side-card",
    )

    apps_card = _chart_card(
        "Top aplicaciones",
        "Volumen por aplicación; color = MTTR mediana",
        dcc.Graph(
            id="chart-apps",
            figure=charts.empty_figure("Sin datos"),
            config=charts.GRAPH_CONFIG,
            style={"height": "270px"},
        ),
        class_name="apps-card",
    )

    primary_grid = html.Div(
        className="primary-grid",
        children=[daily_card, side_card, apps_card],
    )

    extra_section = html.Div(
        className="extra-section",
        children=[
            html.Div(
                className="section-head",
                children=[
                    html.H2("Análisis complementario"),
                    html.P(
                        "Tiempos, grupos, categorías y distribución operativa"
                    ),
                ],
            ),
            html.Div(
                className="extra-grid",
                children=[
                    _chart_card(
                        "Distribución de MTTR",
                        "Rangos de tiempo de resolución",
                        dcc.Graph(
                            id="chart-mttr-dist",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "285px"},
                        ),
                    ),
                    _chart_card(
                        "MTTR por grupo",
                        "Caja por grupo de asignación (escala log)",
                        dcc.Graph(
                            id="chart-mttr-group",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "285px"},
                        ),
                    ),
                    _chart_card(
                        "Categoría de resolución",
                        "Clasificación del cierre del incidente",
                        dcc.Graph(
                            id="chart-resolution",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "285px"},
                        ),
                    ),
                    _chart_card(
                        "Distribución por TSA",
                        "Participación de cada TSA activo",
                        dcc.Graph(
                            id="chart-tsa",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "285px"},
                        ),
                    ),
                    _chart_card(
                        "Reasignaciones",
                        "Número de reasignaciones por incidente",
                        dcc.Graph(
                            id="chart-reassign",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "285px"},
                        ),
                    ),
                    _chart_card(
                        "Mapa de calor por horario",
                        "% de incidentes de cada día por hora",
                        dcc.Graph(
                            id="chart-heatmap",
                            figure=charts.empty_figure("Sin datos"),
                            config=charts.GRAPH_CONFIG,
                            style={"height": "285px"},
                        ),
                    ),
                ],
            ),
        ],
    )

    download_row = html.Div(
        className="download-row",
        children=[
            html.Button(
                "Descargar análisis",
                id="btn-download",
                className="btn-download",
                n_clicks=0,
                disabled=True,
            ),
            dcc.Download(id="download-analysis"),
        ],
    )

    table_section = html.Div(
        className="table-card",
        children=[
            html.Div(
                className="table-head",
                children=[
                    html.Div(
                        className="card-titles",
                        children=[
                            html.H2("Visualización de datos"),
                            html.P(
                                "Detalle de incidentes del periodo seleccionado"
                            ),
                        ],
                    ),
                    html.Span(
                        "Sin registros", id="table-meta", className="table-meta"
                    ),
                ],
            ),
            dash_table.DataTable(
                id="analysis-table",
                columns=parsing.TABLE_COLUMNS,
                data=[],
                page_size=15,
                sort_action="native",
                filter_action="native",
                style_as_list_view=True,
                style_table={"overflowX": "auto"},
                style_header={
                    "backgroundColor": "#00323D",
                    "color": "#FFFFFF",
                    "fontWeight": "600",
                    "fontSize": "11px",
                    "textTransform": "uppercase",
                    "letterSpacing": "0.04em",
                    "border": "none",
                    "padding": "10px",
                    "textAlign": "left",
                },
                style_data={
                    "backgroundColor": "#FFFFFF",
                    "color": "#1B2B30",
                    "fontSize": "12px",
                    "border": "none",
                    "padding": "9px 10px",
                },
                style_data_conditional=[
                    {
                        "if": {"row_index": "odd"},
                        "backgroundColor": "#F3F7F7",
                    },
                    {
                        "if": {
                            "filter_query": "{MTTR (h)} > 24",
                            "column_id": "MTTR (h)",
                        },
                        "color": "#B3261E",
                        "fontWeight": "600",
                    },
                ],
                style_filter={
                    "backgroundColor": "#E8F1F2",
                    "color": "#1B2B30",
                    "fontSize": "11px",
                },
                style_cell={
                    "fontFamily": "Segoe UI, Arial, sans-serif",
                    "textAlign": "left",
                    "minWidth": "90px",
                    "maxWidth": "240px",
                    "whiteSpace": "normal",
                    "height": "auto",
                },
            ),
        ],
    )

    incidentes_content = html.Div(
        className="tab-content",
        children=[
            upload_section,
            html.Div(id="analysis-meta", className="analysis-meta"),
            filters,
            kpis,
            primary_grid,
            extra_section,
            download_row,
            table_section,
        ],
    )

    cambios_content = html.Div(
        className="empty-module",
        children=[
            html.Div("Cambios", className="empty-module-title"),
            html.P(
                "Módulo pendiente. La prueba de concepto se enfoca en el reporte "
                "de incidentes."
            ),
            html.Span("Sin dataset de cambios", className="empty-badge"),
        ],
    )

    constructor_content = html.Div(
        className="tab-content",
        children=[
            html.Div(
                className="section-head",
                children=[
                    html.H2("Análisis editable"),
                    html.P(
                        "Construye la cadena de pasos sin código. La ejecución y "
                        "las gráficas se conectarán en una fase posterior."
                    ),
                ],
            ),
            html.Div(
                className="constructor-toolbar",
                children=[
                    html.Div(
                        className="constructor-mode",
                        children=[
                            html.Label("Modo", className="filter-label"),
                            dcc.Dropdown(
                                id="modo-editor",
                                options=MODOS,
                                value="libre",
                                clearable=False,
                                className="dark-dropdown",
                            ),
                        ],
                    ),
                    html.Div(
                        className="constructor-add",
                        children=[
                            dcc.Dropdown(
                                id="nuevo-op",
                                options=OPCIONES_CATALOGO,
                                placeholder="Agregar paso...",
                                className="dark-dropdown",
                            ),
                            html.Button(
                                "Agregar paso",
                                id="btn-agregar-paso",
                                n_clicks=0,
                                className="btn-analyze",
                            ),
                            html.Button(
                                "Limpiar",
                                id="btn-limpiar-pasos",
                                n_clicks=0,
                                className="btn-ghost",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="constructor-exec",
                children=[
                    html.Button(
                        "Ejecutar análisis",
                        id="btn-ejecutar-analisis",
                        n_clicks=0,
                        className="btn-analyze",
                    ),
                    html.Button(
                        "Descargar SQL",
                        id="btn-descargar-sql",
                        n_clicks=0,
                        className="btn-ghost",
                    ),
                    html.Button(
                        "Exportar resultado",
                        id="btn-exportar-resultado",
                        n_clicks=0,
                        className="btn-ghost",
                    ),
                    html.Button(
                        "Volver al dataset base",
                        id="btn-reset-analisis",
                        n_clicks=0,
                        className="btn-ghost",
                    ),
                    dcc.Download(id="download-sql"),
                    dcc.Download(id="download-resultado"),
                ],
            ),
            html.Div(id="analisis-status", className="analisis-status"),
            html.Div(id="steps-resumen", className="steps-resumen"),
            html.Div(id="steps-editor", className="steps-editor"),
            html.Div(
                id="sql-libre-toggle-wrap",
                className="sql-toggle",
                style={"display": "none"},
                children=[
                    dcc.Checklist(
                        id="sql-libre-toggle",
                        options=[{"label": "SQL libre", "value": "sql"}],
                        value=[],
                        className="sql-toggle-control",
                    )
                ],
            ),
            html.Div(
                id="sql-libre-panel",
                className="sql-panel",
                style={"display": "none"},
                children=[
                    html.Label(
                        "Consulta SQL (usa input o anterior)",
                        className="step-label",
                    ),
                    dcc.Textarea(
                        id="sql-libre-query",
                        className="step-textarea sql-textarea",
                        value="",
                    ),
                    html.Div(
                        className="sql-actions",
                        children=[
                            html.Button(
                                "Validar SQL",
                                id="btn-validar-sql",
                                n_clicks=0,
                                className="btn-analyze",
                            )
                        ],
                    ),
                    html.Div(id="sql-libre-status", className="sql-status"),
                    html.Div(
                        id="sql-libre-columnas", className="sql-columnas"
                    ),
                ],
            ),
        ],
    )

    reportes_content = html.Div(
        className="tab-content",
        children=[
            html.Div(
                className="section-head",
                children=[
                    html.H2("Reporte ejecutivo"),
                    html.P(
                        "Genera el PowerPoint editable y el Excel del dataset completo "
                        "y envíalos por correo mediante el escenario de Dataiku."
                    ),
                ],
            ),
            html.Div(
                className="report-grid",
                children=[
                    html.Div(
                        className="report-card",
                        children=[
                            html.H3("Generación"),
                            html.P(
                                "El reporte usa incidentes_limpios y los destinatarios "
                                "configurados en el escenario (variable "
                                "reporte_destinatarios)."
                            ),
                            html.Button(
                                "Generar y enviar ahora",
                                id="btn-generar-reporte",
                                n_clicks=0,
                                className="btn-analyze",
                            ),
                            html.Div(id="reporte-status", className="analisis-status"),
                            html.Div(id="reporte-files", className="report-files"),
                        ],
                    ),
                    html.Div(
                        className="report-card",
                        children=[
                            html.H3("Último reporte"),
                            html.Div(id="reporte-meta", className="report-meta"),
                            html.Div(
                                className="report-downloads",
                                children=[
                                    html.Button(
                                        "Descargar PPT",
                                        id="btn-descargar-ppt",
                                        n_clicks=0,
                                        className="btn-download",
                                        disabled=True,
                                    ),
                                    html.Button(
                                        "Descargar Excel",
                                        id="btn-descargar-xlsx",
                                        n_clicks=0,
                                        className="btn-download",
                                        disabled=True,
                                    ),
                                ],
                            ),
                            dcc.Download(id="download-reporte-ppt"),
                            dcc.Download(id="download-reporte-xlsx"),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="report-note",
                children=[
                    html.Span("Programación sugerida: 3 veces por semana."),
                    html.Span("Adjuntos: PPT editable y Excel de detalle."),
                    html.Span("Los destinatarios se administran en el escenario."),
                ],
            ),
        ],
    )

    area_tabs = html.Div(
        className="area-tabs-list",
        children=[
            html.Button(
                "Incidentes",
                id="tab-incidentes",
                n_clicks=0,
                className="area-tab area-tab--selected",
            ),
            html.Button(
                "Cambios",
                id="tab-cambios",
                n_clicks=0,
                className="area-tab",
            ),
            html.Button(
                "Análisis editable",
                id="tab-constructor",
                n_clicks=0,
                className="area-tab",
            ),
            html.Button(
                "Reportes",
                id="tab-reportes",
                n_clicks=0,
                className="area-tab",
            ),
        ],
    )

    tabs = html.Div(
        className="area-tabs",
        children=[
            area_tabs,
            html.Div(
                incidentes_content,
                id="area-incidentes",
                className="area-tabs-content",
                style={"display": "block"},
            ),
            html.Div(
                cambios_content,
                id="area-cambios",
                className="area-tabs-content",
                style={"display": "none"},
            ),
            html.Div(
                constructor_content,
                id="area-constructor",
                className="area-tabs-content",
                style={"display": "none"},
            ),
            html.Div(
                reportes_content,
                id="area-reportes",
                className="area-tabs-content",
                style={"display": "none"},
            ),
        ],
    )

    overlay = html.Div(
        id="loading-overlay",
        className="overlay",
        style={"display": "none"},
        children=[
            html.Div(
                className="overlay-modal",
                children=[
                    html.Div(className="spinner"),
                    html.P("Realizando análisis"),
                ],
            )
        ],
    )

    return html.Div(
        className="app-shell",
        children=[
            dcc.Store(id="dataset-store"),
            dcc.Store(id="steps-store", data={"pasos": []}),
            dcc.Store(id="analysis-store", data={"activo": False}),
            dcc.Store(
                id="sql-store",
                data={
                    "activo": False,
                    "consulta": "",
                    "columnas": [],
                    "ok": None,
                    "errores": [],
                },
            ),
            dcc.Store(id="reporte-store", data={"status": "idle"}),
            dcc.Interval(
                id="reporte-poll",
                interval=2000,
                n_intervals=0,
                disabled=True,
            ),
            dcc.Interval(
                id="poll-interval",
                interval=config.POLL_INTERVAL_MS,
                n_intervals=0,
                disabled=True,
            ),
            header,
            html.Div(
                className="page",
                children=[description, tabs],
            ),
            html.Div(
                className="app-footer",
                children=[html.Span("Reporte de Incidentes")],
            ),
            overlay,
        ],
    )


def _safe_filename(filename: str) -> str:
    name = os.path.basename(str(filename or "reporte.csv"))
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return (name[:120] or "reporte.csv")


def _get_folder():
    import dataiku

    return dataiku.Folder(config.UPLOAD_FOLDER_ID)


def _get_project():
    import dataiku

    return dataiku.api_client().get_default_project()


def _get_report_folder():
    import dataiku

    return dataiku.Folder(config.REPORT_FOLDER_ID)


def _get_report_scenario():
    return _get_project().get_scenario(config.REPORT_SCENARIO_ID)


def _read_report_json(folder, path: str) -> Optional[Dict[str, Any]]:
    try:
        with folder.get_download_stream(path) as stream:
            data = json.loads(stream.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _reporte_info() -> Dict[str, Any]:
    try:
        folder = _get_report_folder()
        latest = _read_report_json(folder, config.REPORT_LATEST_POINTER) or {}
        estado = _read_report_json(folder, config.REPORT_STATE_POINTER) or {}
        return {"latest": latest, "estado": estado}
    except Exception:
        return {"latest": {}, "estado": {}}


def _reporte_meta(info: Dict[str, Any]) -> str:
    latest = info.get("latest") or {}
    estado = info.get("estado") or {}
    if not latest:
        return "Aún no hay un reporte generado."
    partes = []
    periodo = latest.get("periodo")
    if periodo:
        partes.append("Periodo: {}".format(periodo))
    filas = latest.get("rows")
    if filas is not None:
        partes.append("{:,} filas".format(int(filas)))
    generado = latest.get("generated_at")
    if generado:
        partes.append("Generado: {}".format(str(generado).replace("T", " ")))
    estado_txt = estado.get("status") or latest.get("status")
    if estado_txt:
        partes.append("Estado: {}".format(estado_txt))
    return " · ".join(partes)


def _reporte_archivos(info: Dict[str, Any]) -> str:
    latest = info.get("latest") or {}
    if not latest:
        return ""
    partes = []
    if latest.get("ppt_path"):
        partes.append("PPT: {}".format(os.path.basename(str(latest["ppt_path"]))))
    if latest.get("xlsx_path"):
        partes.append("Excel: {}".format(os.path.basename(str(latest["xlsx_path"]))))
    return "\n".join(partes)


def _reporte_scenario_estado(baseline_run_id: Optional[str] = None) -> Dict[str, Any]:
    scenario = _get_report_scenario()
    current = scenario.get_current_run()
    if current is not None:
        return {"running": True, "outcome": None, "run_id": current.id}
    runs = scenario.get_last_runs(limit=1)
    if not runs:
        return {"running": False, "outcome": None, "run_id": None}
    run = runs[0]
    if baseline_run_id is not None and run.id == baseline_run_id:
        return {"running": False, "outcome": None, "run_id": run.id}
    outcome = None if run.running else run.outcome
    return {"running": bool(run.running), "outcome": outcome, "run_id": run.id}


def _download_report_file(path: str):
    folder = _get_report_folder()
    with folder.get_download_stream(path) as stream:
        contenido = stream.read()
    nombre = os.path.basename(path)
    if hasattr(dcc, "send_bytes"):
        return dcc.send_bytes(contenido, nombre)
    fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(nombre)[1])
    os.close(fd)
    with open(tmp, "wb") as stream:
        stream.write(contenido)
    try:
        return dcc.send_file(tmp, filename=nombre)
    except TypeError:
        return dcc.send_file(tmp)


def _now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read_job_state(folder) -> Optional[Dict[str, Any]]:
    with STATE_LOCK:
        try:
            with folder.get_download_stream(config.JOB_STATE_POINTER) as stream:
                data = json.loads(stream.read().decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None


def _write_job_state(folder, state: Dict[str, Any]) -> None:
    payload = json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
    with STATE_LOCK:
        folder.upload_stream(
            config.JOB_STATE_POINTER,
            io.BytesIO(payload),
        )


def _recent(state: Dict[str, Any], now: datetime, seconds: int) -> bool:
    value = state.get("updated_at") or state.get("created_at")
    if not value:
        return False
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return False
    return (now - moment).total_seconds() <= seconds


def _within_window(state: Dict[str, Any], now: datetime) -> bool:
    value = (
        state.get("finished_at")
        or state.get("updated_at")
        or state.get("created_at")
    )
    if not value:
        return False
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return False
    return (
        now - moment
    ).total_seconds() <= config.IDEMPOTENCY_WINDOW_SECONDS


def _job_end_text(status: Dict[str, Any]) -> Optional[str]:
    value = status.get("endTime")
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value) / 1000.0).isoformat(
            timespec="seconds"
        )
    except (TypeError, ValueError, OSError):
        return None


def _job_info(
    state: Dict[str, Any], reused: bool, status: str
) -> Dict[str, Any]:
    return {
        "job_id": state.get("job_id"),
        "file_name": state.get("file_name"),
        "file_path": state.get("file_path"),
        "content_hash": state.get("content_hash"),
        "status": status,
        "reused": reused,
    }


def _has_running_output_job(project) -> bool:
    try:
        for item in project.list_running_jobs():
            definition = item.get("def") or item
            for output in definition.get("outputs") or []:
                if output.get("targetDataset") == config.OUTPUT_DATASET:
                    return True
    except Exception:
        pass
    return False


def _mark_job_state(store: Dict[str, Any], status: str) -> None:
    try:
        with START_LOCK:
            folder = _get_folder()
            state = _read_job_state(folder) or {}
            if state.get("job_id") != store.get("job_id"):
                return
            state["status"] = status
            state["updated_at"] = _now_text()
            if status in ("done", "failed"):
                state["finished_at"] = state.get("finished_at") or _now_text()
            _write_job_state(folder, state)
    except Exception:
        pass


def _upload_and_start(
    contents: str, filename: str, force: bool = False
) -> Dict[str, Any]:
    raw = base64.b64decode(contents.split(",", 1)[1])
    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise ValueError(
            "El archivo excede el límite de {} MB.".format(
                config.MAX_UPLOAD_BYTES // (1024 * 1024)
            )
        )

    content_hash = hashlib.sha256(raw).hexdigest()
    safe_name = _safe_filename(filename)
    folder = _get_folder()
    project = _get_project()

    with START_LOCK:
        state = _read_job_state(folder) or {}
        same_hash = state.get("content_hash") == content_hash
        now = datetime.now()
        now_text = now.isoformat(timespec="seconds")

        if same_hash:
            job_id = state.get("job_id")
            if job_id:
                dataiku_state = None
                job_status = None
                try:
                    job = project.get_job(job_id)
                    job_status = job.get_status()
                    dataiku_state = _job_state(job_status)
                except Exception:
                    dataiku_state = None
                if dataiku_state and dataiku_state not in (
                    "DONE",
                    "FAILED",
                    "ABORTED",
                ):
                    return _job_info(state, reused=True, status="running")
                if dataiku_state == "DONE":
                    if not state.get("finished_at"):
                        state["status"] = "done"
                        state["finished_at"] = (
                            _job_end_text(job_status) if job_status else None
                        ) or now_text
                        state["updated_at"] = now_text
                        _write_job_state(folder, state)
                    if not force and _within_window(state, now):
                        return _job_info(state, reused=True, status="done")
            elif (
                state.get("status") == "starting"
                and _recent(state, now, config.STALE_STARTING_SECONDS)
            ):
                raise RuntimeError(
                    "El análisis está iniciando. Espera unos segundos."
                )
        else:
            active = False
            if state.get("job_id"):
                try:
                    active = _job_state(
                        project.get_job(state["job_id"]).get_status()
                    ) not in ("DONE", "FAILED", "ABORTED")
                except Exception:
                    active = False
            starting = (
                state.get("status") == "starting"
                and _recent(state, now, config.STALE_STARTING_SECONDS)
            )
            if active or starting:
                raise RuntimeError(
                    "Ya hay un análisis en curso. Espera a que termine."
                )

        if _has_running_output_job(project):
            raise RuntimeError(
                "Ya hay un análisis en curso. Espera a que termine."
            )

        upload_id = uuid.uuid4().hex
        upload_path = "{}/{}/{}".format(
            config.UPLOAD_PREFIX, content_hash[:16], safe_name
        )
        folder.upload_stream(upload_path, io.BytesIO(raw))
        pointer = {
            "path": upload_path,
            "original_name": filename,
            "uploaded_at": now_text,
            "run_id": upload_id,
            "content_hash": content_hash,
        }
        folder.upload_stream(
            config.LATEST_POINTER,
            io.BytesIO(
                json.dumps(pointer, ensure_ascii=False).encode("utf-8")
            ),
        )

        state = {
            "content_hash": content_hash,
            "job_id": None,
            "file_path": upload_path,
            "file_name": filename,
            "status": "starting",
            "created_at": now_text,
            "updated_at": now_text,
            "finished_at": None,
        }
        _write_job_state(folder, state)

        try:
            builder = project.new_job(config.BUILD_JOB_TYPE)
            builder.with_output(config.OUTPUT_DATASET, object_type="DATASET")
            builder.with_output(config.STATUS_DATASET, object_type="DATASET")
            job = builder.start()
        except (AttributeError, TypeError):
            try:
                job = project.get_dataset(config.OUTPUT_DATASET).build(
                    job_type=config.BUILD_JOB_TYPE,
                    wait=False,
                )
            except Exception:
                state["status"] = "failed"
                state["updated_at"] = _now_text()
                state["finished_at"] = state["updated_at"]
                _write_job_state(folder, state)
                raise
        except Exception:
            state["status"] = "failed"
            state["updated_at"] = _now_text()
            state["finished_at"] = state["updated_at"]
            _write_job_state(folder, state)
            raise

        state["job_id"] = job.id
        state["status"] = "running"
        state["updated_at"] = _now_text()
        try:
            _write_job_state(folder, state)
        except Exception:
            pass
        return _job_info(state, reused=False, status="running")


def _job_state(status: Dict[str, Any]) -> str:
    base = status.get("baseStatus") or {}
    state = base.get("state") or status.get("state") or ""
    return str(state).upper()


def _job_error_message(job, state: str, store: Dict[str, Any]) -> str:
    status = _read_status() or {}
    if (
        str(status.get("status") or "").upper() == "FAILED"
        and status.get("file_path") == store.get("upload_path")
    ):
        return status.get("message") or "El procesamiento falló."

    message = "El job de Dataiku terminó con estado {}. Job: {}.".format(
        state, store.get("job_id")
    )
    try:
        log = job.get_log() or ""
        lines = [line.strip() for line in log.splitlines() if line.strip()]
        if lines:
            message += " Último mensaje: {}".format(lines[-1][:500])
    except Exception:
        pass
    return message


def _read_status() -> Optional[Dict[str, Any]]:
    import dataiku

    try:
        frame = dataiku.Dataset(config.STATUS_DATASET).get_dataframe()
    except Exception:
        return None
    if frame.empty:
        return None
    row = frame.iloc[-1].to_dict()
    return {
        key: (None if pd.isna(value) else value)
        for key, value in row.items()
    }


def _normalize_output(frame: pd.DataFrame) -> pd.DataFrame:
    if "opened_at" in frame.columns:
        frame["opened_at"] = pd.to_datetime(frame["opened_at"], errors="coerce")
    if "resolved_at" in frame.columns:
        frame["resolved_at"] = pd.to_datetime(frame["resolved_at"], errors="coerce")
    if "mttr_hours" in frame.columns:
        frame["mttr_hours"] = pd.to_numeric(frame["mttr_hours"], errors="coerce")
    elif "resolved_at" in frame.columns:
        frame["mttr_hours"] = (
            (frame["resolved_at"] - frame["opened_at"]).dt.total_seconds() / 3600.0
        )
    if "opened_date" in frame.columns:
        frame["opened_date"] = pd.to_datetime(frame["opened_date"], errors="coerce")
    elif "opened_at" in frame.columns:
        frame["opened_date"] = frame["opened_at"].dt.normalize()
    if "hour" not in frame.columns and "opened_at" in frame.columns:
        frame["hour"] = frame["opened_at"].dt.hour
    if "weekday_num" not in frame.columns and "opened_at" in frame.columns:
        frame["weekday_num"] = frame["opened_at"].dt.dayofweek
    if "reassignment_count" in frame.columns:
        frame["reassignment_count"] = pd.to_numeric(
            frame["reassignment_count"], errors="coerce"
        )
    return frame


def _read_output() -> pd.DataFrame:
    import dataiku

    frame = dataiku.Dataset(config.OUTPUT_DATASET).get_dataframe()
    if frame.empty:
        raise ValueError("El dataset de salida está vacío.")
    return _normalize_output(frame)


def _cache_set(job_id: str, frame: pd.DataFrame) -> None:
    CACHE["job_id"] = job_id
    CACHE["frame"] = frame


def _cache_get(job_id: Optional[str]) -> Optional[pd.DataFrame]:
    if job_id and CACHE.get("job_id") == job_id:
        return CACHE.get("frame")
    return None


def _load_cached_or_dataset(store: Dict[str, Any]) -> pd.DataFrame:
    frame = _cache_get(store.get("job_id"))
    if frame is not None:
        return frame
    frame = _read_output()
    _cache_set(store.get("job_id"), frame)
    return frame


def _render(
    frame: pd.DataFrame,
    source: str,
    start_date: Optional[str],
    end_date: Optional[str],
    priorities: Optional[List[str]],
    apps: Optional[List[str]],
    groups: Optional[List[str]],
    exclude_peak: bool,
) -> List[Any]:
    frame = _normalize_output(frame)
    filtered = _apply_filters_safe(
        frame, start_date, end_date, priorities, apps, groups
    )
    compatible = _dashboard_compatible(filtered)
    tabla_compatible = _table_compatible(filtered)
    columnas_tabla = (
        parsing.TABLE_COLUMNS
        if tabla_compatible
        else _generic_table_columns(filtered)
    )

    if filtered.empty:
        vacias = [
            charts.empty_figure("Sin datos para los filtros seleccionados")
            for _ in range(10)
        ]
        return [
            "0",
            "—",
            "—",
            "—",
            "0",
            *vacias,
            [],
            columnas_tabla,
            "0 de {:,} registros".format(len(frame)),
            "Sin resultados para los filtros seleccionados",
            True,
            False,
        ]

    if compatible:
        kpis = duckdb_engine.make_kpis(filtered)
        figures = [
            charts.daily_figure(filtered, exclude_peak=exclude_peak),
            charts.priority_figure(filtered),
            charts.contact_figure(filtered),
            charts.apps_figure(filtered),
            charts.mttr_distribution_figure(filtered),
            charts.mttr_by_group_figure(filtered),
            charts.resolution_figure(filtered),
            charts.tsa_figure(filtered),
            charts.reassignments_figure(filtered),
            charts.heatmap_figure(filtered),
        ]
        total = _fmt_int(kpis["total"])
        mttr_median = _fmt_hours(kpis["mttr_median"])
        mttr_p90 = _fmt_hours(kpis["mttr_p90"])
        reassign = _fmt_decimal(kpis["reassign_avg"])
        groups_value = _fmt_int(kpis["groups"])
        meta = parsing.analysis_meta(filtered, source)
    else:
        total = _fmt_int(len(filtered))
        mttr_median = "—"
        mttr_p90 = "—"
        reassign = "—"
        groups_value = "—"
        figures = [
            charts.empty_figure(
                "El análisis editable no conserva las columnas del dashboard"
            )
            for _ in range(10)
        ]
        meta = "{0} · {1:,} filas · {2:,} columnas".format(
            source or "Resultado", len(filtered), len(filtered.columns)
        )

    datos_tabla = (
        duckdb_engine.table_records(filtered)
        if tabla_compatible
        else _generic_table_records(filtered)
    )
    return [
        total,
        mttr_median,
        mttr_p90,
        reassign,
        groups_value,
        *figures,
        datos_tabla,
        columnas_tabla,
        "{:,} de {:,} registros".format(len(filtered), len(frame)),
        meta,
        False,
        False,
    ]


def _no_updates(count: int) -> List[Any]:
    return [no_update] * count


def _error_outputs(message: str, store: Optional[Dict[str, Any]] = None) -> List[Any]:
    new_store = dict(store or {})
    new_store["status"] = "error"
    new_store["message"] = message
    dash_outputs = _no_updates(DASH_OUTPUT_COUNT)
    dash_outputs[19] = True
    dash_outputs[20] = True
    return [
        new_store,
        {"display": "none"},
        True,
        message,
    ] + dash_outputs


def _running_outputs() -> List[Any]:
    return [
        no_update,
        {"display": "flex"},
        False,
        "",
    ] + _no_updates(DASH_OUTPUT_COUNT)


def _triggered_id() -> Optional[str]:
    if not callback_context.triggered:
        return None
    return callback_context.triggered[0]["prop_id"].split(".")[0]


def register_callbacks(dash_app) -> None:
    @dash_app.callback(
        Output("upload-filename", "children"),
        Input("upload-data", "filename"),
        prevent_initial_call=True,
    )
    def show_selected_file(filename):
        if not filename:
            return "Ningún archivo seleccionado"
        valid = filename.lower().endswith((".csv", ".xlsx"))
        if not valid:
            return "{} · formato no soportado; usa CSV o XLSX".format(filename)
        return filename

    @dash_app.callback(
        Output("btn-analyze", "disabled"),
        Input("upload-data", "filename"),
        Input("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def toggle_analyze_button(filename, store):
        valid = bool(filename) and filename.lower().endswith((".csv", ".xlsx"))
        running = bool(store) and store.get("status") == "running"
        return (not valid) or running

    @dash_app.callback(
        Output("force-reprocess", "value"),
        Input("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def reset_force_reprocess(store):
        if store and store.get("status") == "running":
            return []
        return no_update

    @dash_app.callback(
        Output("dataset-store", "data"),
        Output("loading-overlay", "style"),
        Output("poll-interval", "disabled"),
        Output("analysis-error", "children"),
        Output("kpi-total", "children"),
        Output("kpi-mttr-median", "children"),
        Output("kpi-mttr-p90", "children"),
        Output("kpi-reassign", "children"),
        Output("kpi-groups", "children"),
        Output("chart-daily", "figure"),
        Output("chart-priority", "figure"),
        Output("chart-contact", "figure"),
        Output("chart-apps", "figure"),
        Output("chart-mttr-dist", "figure"),
        Output("chart-mttr-group", "figure"),
        Output("chart-resolution", "figure"),
        Output("chart-tsa", "figure"),
        Output("chart-reassign", "figure"),
        Output("chart-heatmap", "figure"),
        Output("analysis-table", "data"),
        Output("analysis-table", "columns"),
        Output("table-meta", "children"),
        Output("analysis-meta", "children"),
        Output("btn-download", "disabled"),
        Output("btn-clear-filters", "disabled"),
        Input("btn-analyze", "n_clicks"),
        Input("poll-interval", "n_intervals"),
        Input("filter-dates", "start_date"),
        Input("filter-dates", "end_date"),
        Input("filter-priority", "value"),
        Input("filter-app", "value"),
        Input("filter-group", "value"),
        Input("toggle-peak", "value"),
        Input("analysis-store", "data"),
        State("upload-data", "contents"),
        State("upload-data", "filename"),
        State("dataset-store", "data"),
        State("force-reprocess", "value"),
        prevent_initial_call=True,
    )
    def main_callback(
        n_clicks,
        n_intervals,
        start_date,
        end_date,
        priorities,
        apps,
        groups,
        peak,
        analysis,
        contents,
        filename,
        store,
        force_value,
    ):
        triggered = _triggered_id()
        store = store or {}
        analysis = analysis or {}

        if triggered == "btn-analyze":
            if store.get("status") == "running":
                return _no_updates(MAIN_OUTPUT_COUNT)
            if not contents or not filename:
                return _error_outputs(
                    "Selecciona un archivo CSV o XLSX antes de continuar.", store
                )
            force = "force" in (force_value or [])
            try:
                info = _upload_and_start(contents, filename, force=force)
            except Exception as exc:
                return _error_outputs(
                    "No se pudo iniciar el procesamiento: {}".format(exc), store
                )
            new_store = {
                "status": "running",
                "job_id": info.get("job_id"),
                "file_name": info.get("file_name"),
                "upload_path": info.get("file_path"),
                "content_hash": info.get("content_hash"),
                "reused": info.get("reused", False),
                "started_at_epoch": time.time(),
                "started_at": datetime.now().isoformat(timespec="seconds"),
            }
            dash_outputs = _no_updates(DASH_OUTPUT_COUNT)
            dash_outputs[19] = True
            dash_outputs[20] = True
            return [
                new_store,
                {"display": "flex"},
                False,
                "",
            ] + dash_outputs

        if triggered == "poll-interval":
            if store.get("status") != "running":
                return _no_updates(MAIN_OUTPUT_COUNT)
            started = store.get("started_at_epoch") or 0
            if time.time() - started > config.JOB_TIMEOUT_SECONDS:
                return _error_outputs(
                    "El procesamiento excedió el tiempo máximo de espera. "
                    "Revisa el job {} en Dataiku.".format(store.get("job_id")),
                    store,
                )
            try:
                project = _get_project()
                job = project.get_job(store.get("job_id"))
                job_status = job.get_status()
                state = _job_state(job_status)
            except Exception as exc:
                return _error_outputs(
                    "No se pudo consultar el job de Dataiku: {}".format(exc), store
                )
            if state not in ("DONE", "FAILED", "ABORTED"):
                return _running_outputs()
            if state != "DONE":
                _mark_job_state(store, "failed")
                return _error_outputs(
                    _job_error_message(job, state, store), store
                )
            try:
                status = _read_status() or {}
                status_code = str(status.get("status") or "").upper()
                status_matches = status.get("file_path") == store.get(
                    "upload_path"
                )
                if status_code == "FAILED" and status_matches:
                    _mark_job_state(store, "failed")
                    message = status.get("message") or "El procesamiento falló."
                    return _error_outputs(message, store)
                frame = _read_output()
                _mark_job_state(store, "done")
                _cache_set(store.get("job_id"), frame)
                new_store = dict(store)
                new_store["status"] = "done"
                new_store["finished_at"] = datetime.now().isoformat(
                    timespec="seconds"
                )
                dash_outputs = _render(
                    frame,
                    new_store.get("file_name", ""),
                    start_date,
                    end_date,
                    priorities,
                    apps,
                    groups,
                    bool(peak),
                )
                return [
                    new_store,
                    {"display": "none"},
                    True,
                    "",
                ] + dash_outputs
            except Exception as exc:
                return _error_outputs(
                    "No se pudo cargar el dataset procesado: {}".format(exc),
                    store,
                )

        if store.get("status") != "done":
            return _no_updates(MAIN_OUTPUT_COUNT)

        try:
            frame = _frame_para_render(store, analysis)
        except Exception as exc:
            return _error_outputs(
                "No se pudo leer el dataset procesado: {}".format(exc), store
            )

        dash_outputs = _render(
            frame,
            store.get("file_name", ""),
            start_date,
            end_date,
            priorities,
            apps,
            groups,
            bool(peak),
        )
        return _no_updates(4) + dash_outputs

    @dash_app.callback(
        Output("filter-priority", "options"),
        Output("filter-app", "options"),
        Output("filter-group", "options"),
        Input("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def populate_filter_options(store):
        if not store or store.get("status") != "done":
            return no_update, no_update, no_update
        try:
            frame = _load_cached_or_dataset(store)
            options = duckdb_engine.filter_options(frame)
        except Exception:
            return no_update, no_update, no_update
        return (
            [{"label": value, "value": value} for value in options["priorities"]],
            [{"label": value, "value": value} for value in options["apps"]],
            [{"label": value, "value": value} for value in options["groups"]],
        )

    @dash_app.callback(
        Output("filter-dates", "start_date"),
        Output("filter-dates", "end_date"),
        Output("filter-priority", "value"),
        Output("filter-app", "value"),
        Output("filter-group", "value"),
        Output("toggle-peak", "value"),
        Input("btn-clear-filters", "n_clicks"),
        State("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def clear_filters(n_clicks, store):
        if not n_clicks or not store or store.get("status") != "done":
            raise PreventUpdate
        return None, None, None, None, None, []

    @dash_app.callback(
        Output("download-analysis", "data"),
        Input("btn-download", "n_clicks"),
        State("dataset-store", "data"),
        State("filter-dates", "start_date"),
        State("filter-dates", "end_date"),
        State("filter-priority", "value"),
        State("filter-app", "value"),
        State("filter-group", "value"),
        prevent_initial_call=True,
    )
    def download_analysis(
        n_clicks, store, start_date, end_date, priorities, apps, groups
    ):
        if not n_clicks or not store or store.get("status") != "done":
            raise PreventUpdate
        try:
            frame = _load_cached_or_dataset(store)
        except Exception:
            raise PreventUpdate
        filtered = duckdb_engine.apply_filters(
            frame, start_date, end_date, priorities, apps, groups
        )
        if filtered.empty:
            raise PreventUpdate
        metadata = {
            "source": store.get("file_name", "reporte"),
            "min_date": filtered["opened_at"].min().date().isoformat(),
            "max_date": filtered["opened_at"].max().date().isoformat(),
            "rows": int(len(filtered)),
        }
        buffer = parsing.export_excel(filtered, metadata)
        filename = "analisis_incidentes_{}.xlsx".format(
            datetime.now().strftime("%Y%m%d_%H%M")
        )
        if hasattr(dcc, "send_bytes"):
            return dcc.send_bytes(buffer.getvalue(), filename)
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        with open(path, "wb") as stream:
            stream.write(buffer.getvalue())
        try:
            return dcc.send_file(path, filename=filename)
        except TypeError:
            return dcc.send_file(path)

    @dash_app.callback(
        Output("area-incidentes", "style"),
        Output("area-cambios", "style"),
        Output("area-constructor", "style"),
        Output("area-reportes", "style"),
        Output("tab-incidentes", "className"),
        Output("tab-cambios", "className"),
        Output("tab-constructor", "className"),
        Output("tab-reportes", "className"),
        Input("tab-incidentes", "n_clicks"),
        Input("tab-cambios", "n_clicks"),
        Input("tab-constructor", "n_clicks"),
        Input("tab-reportes", "n_clicks"),
        prevent_initial_call=True,
    )
    def cambiar_area(n_incidentes, n_cambios, n_constructor, n_reportes):
        triggered = callback_context.triggered_id
        activo = {
            "tab-cambios": "cambios",
            "tab-constructor": "constructor",
            "tab-reportes": "reportes",
        }.get(triggered, "incidentes")

        def clase(valor):
            if valor == activo:
                return "area-tab area-tab--selected"
            return "area-tab"

        def estilo(valor):
            if valor == activo:
                return {"display": "block"}
            return {"display": "none"}

        return (
            estilo("incidentes"),
            estilo("cambios"),
            estilo("constructor"),
            estilo("reportes"),
            clase("incidentes"),
            clase("cambios"),
            clase("constructor"),
            clase("reportes"),
        )

    @dash_app.callback(
        Output("steps-editor", "children"),
        Output("steps-resumen", "children"),
        Output("sql-libre-toggle-wrap", "style"),
        Output("sql-libre-panel", "style"),
        Output("sql-libre-status", "children"),
        Output("sql-libre-columnas", "children"),
        Input("steps-store", "data"),
        Input("dataset-store", "data"),
        Input("modo-editor", "value"),
        Input("sql-store", "data"),
    )
    def render_constructor(store, dataset_store, modo, sql_store):
        return _render_constructor(store, dataset_store, modo, sql_store)

    @dash_app.callback(
        Output("sql-store", "data"),
        Input("sql-libre-toggle", "value"),
        Input("btn-validar-sql", "n_clicks"),
        State("sql-libre-query", "value"),
        State("sql-store", "data"),
        prevent_initial_call=True,
    )
    def actualizar_sql_libre(
        toggle_value, n_clicks, consulta, sql_store
    ):
        triggered = callback_context.triggered_id
        store = dict(sql_store or {})
        if triggered == "sql-libre-toggle":
            store["activo"] = "sql" in (toggle_value or [])
            return store
        if triggered == "btn-validar-sql":
            if not n_clicks:
                return no_update
            store["consulta"] = consulta or ""
            return store
        return no_update

    @dash_app.callback(
        Output("steps-store", "data"),
        Input("btn-agregar-paso", "n_clicks"),
        Input("btn-limpiar-pasos", "n_clicks"),
        Input({"type": "accion", "paso": ALL, "accion": ALL}, "n_clicks"),
        Input({"type": "p", "paso": ALL, "param": ALL}, "value"),
        Input({"type": "dir", "paso": ALL, "param": ALL}, "value"),
        State("nuevo-op", "value"),
        State("steps-store", "data"),
        State("modo-editor", "value"),
        prevent_initial_call=True,
    )
    def editar_pasos(
        n_agregar,
        n_limpiar,
        n_acciones,
        valores_params,
        valores_dir,
        nuevo_op,
        store,
        modo,
    ):
        triggered = callback_context.triggered_id
        store = store or {}
        lista = [
            {
                "id": paso.get("id"),
                "op": paso.get("op"),
                "etiqueta": paso.get("etiqueta"),
                "params": dict(paso.get("params") or {}),
            }
            for paso in (store.get("pasos") or [])
        ]
        modo = modo or "libre"

        if triggered == "btn-limpiar-pasos":
            if not n_limpiar:
                return no_update
            return {"pasos": []}

        if triggered == "btn-agregar-paso":
            if not n_agregar or not nuevo_op:
                return no_update
            if not _modo_permite(modo, "agregar"):
                return no_update
            lista.append(_nuevo_paso(nuevo_op))
            return {"pasos": lista}

        if isinstance(triggered, dict) and triggered.get("type") == "accion":
            accion = triggered.get("accion")
            permiso = "reordenar" if accion in ("subir", "bajar") else "eliminar"
            if not _modo_permite(modo, permiso):
                return no_update
            indice = _indice_paso(lista, triggered.get("paso"))
            if indice is None:
                return no_update
            if accion == "eliminar":
                lista.pop(indice)
            elif accion == "subir" and indice > 0:
                lista[indice - 1], lista[indice] = lista[indice], lista[indice - 1]
            elif accion == "bajar" and indice < len(lista) - 1:
                lista[indice + 1], lista[indice] = lista[indice], lista[indice + 1]
            else:
                return no_update
            return {"pasos": lista}

        if isinstance(triggered, dict) and triggered.get("type") == "dir":
            if not _modo_permite(modo, "editar"):
                return no_update
            indice = _indice_paso(lista, triggered.get("paso"))
            if indice is None:
                return no_update
            parametro = triggered.get("param")
            direccion = callback_context.triggered[0].get("value") or "asc"
            actual = lista[indice]["params"].get(parametro)
            columnas, _ = _valor_orden(actual)
            nuevo = [
                {"columna": columna, "orden": direccion} for columna in columnas
            ]
            if _mismo(actual, nuevo):
                return no_update
            lista[indice]["params"][parametro] = nuevo
            return {"pasos": lista}

        if isinstance(triggered, dict) and triggered.get("type") == "p":
            if not _modo_permite(modo, "editar"):
                return no_update
            indice = _indice_paso(lista, triggered.get("paso"))
            if indice is None:
                return no_update
            parametro = triggered.get("param")
            op = lista[indice]["op"]
            widget = _widget_param(op, parametro)
            valor = callback_context.triggered[0].get("value")
            if widget == "orden":
                columnas, _ = _valor_orden(valor if isinstance(valor, list) else [])
                _, direccion = _valor_orden(lista[indice]["params"].get(parametro))
                nuevo = [
                    {"columna": columna, "orden": direccion}
                    for columna in columnas
                ]
            else:
                nuevo = _coerce_param(widget, valor)
            actual = lista[indice]["params"].get(parametro)
            if _mismo(actual, nuevo):
                return no_update
            lista[indice]["params"][parametro] = nuevo
            return {"pasos": lista}

        return no_update

    @dash_app.callback(
        Output("analysis-store", "data"),
        Output("analisis-status", "children"),
        Input("btn-ejecutar-analisis", "n_clicks"),
        Input("btn-reset-analisis", "n_clicks"),
        State("steps-store", "data"),
        State("sql-store", "data"),
        State("modo-editor", "value"),
        State("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def aplicar_analisis(n_ejecutar, n_reset, steps, sql_store, modo, store):
        triggered = callback_context.triggered_id
        if triggered == "btn-reset-analisis":
            if not n_reset:
                return no_update, no_update
            return {"activo": False}, "Dashboard restaurado al dataset base."
        if not n_ejecutar:
            return no_update, no_update
        store = store or {}
        if store.get("status") != "done":
            return (
                no_update,
                "Carga y procesa un archivo antes de ejecutar el análisis.",
            )
        cadena = _cadena_con_sql(
            (steps or {}).get("pasos") or [], sql_store, modo
        )
        if not cadena:
            return no_update, "Agrega al menos un paso o activa SQL libre."
        try:
            base = _load_cached_or_dataset(store)
        except Exception as exc:
            return no_update, "No se pudo leer el dataset: {0}".format(exc)

        columnas = list(base.columns)
        reporte = pipeline.validar_cadena(cadena, columnas, frame=base)
        errores = [
            error
            for resultado in reporte
            if not resultado.get("ok")
            for error in (resultado.get("errores") or [])
        ]
        if errores:
            return no_update, "Revisa los pasos: " + " | ".join(errores[:3])

        inicio = time.time()
        try:
            resultado = pipeline.ejecutar(base, cadena, columnas)
        except Exception as exc:
            return no_update, "No se pudo ejecutar el análisis: {0}".format(exc)
        resultado = _normalize_output(resultado)

        clave = _pipeline_clave(store, cadena)
        _pipeline_cache_set(clave, resultado)
        hash_datos = str(
            store.get("content_hash") or store.get("job_id") or ""
        )
        analysis = {
            "activo": True,
            "hash": clave,
            "hash_datos": hash_datos,
            "pasos": cadena,
            "filas": int(len(resultado)),
            "columnas": list(resultado.columns),
            "origen": "Análisis editable",
            "aplicado_en": datetime.now().isoformat(timespec="seconds"),
        }
        segundos = round(time.time() - inicio, 3)
        mensaje = (
            "Análisis aplicado: {0:,} filas · {1:,} columnas · "
            "{2:.2f} s".format(
                len(resultado), len(resultado.columns), segundos
            )
        )
        if not _dashboard_compatible(resultado):
            mensaje += " (vista genérica)"
        return analysis, mensaje

    @dash_app.callback(
        Output("download-sql", "data"),
        Input("btn-descargar-sql", "n_clicks"),
        State("steps-store", "data"),
        State("sql-store", "data"),
        State("modo-editor", "value"),
        State("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def descargar_sql(n_clicks, steps, sql_store, modo, store):
        if not n_clicks:
            raise PreventUpdate
        cadena = _cadena_con_sql(
            (steps or {}).get("pasos") or [], sql_store, modo
        )
        if not cadena:
            raise PreventUpdate
        columnas = _columnas_dataset(store) or None
        try:
            sql = pipeline.a_sql(cadena, columnas)
        except Exception:
            raise PreventUpdate
        contenido = (
            "-- Análisis editable\n"
            "-- Vistas requeridas: input_df\n\n"
            + sql
            + "\n"
        )
        nombre = "analisis_incidentes_{}.sql".format(
            datetime.now().strftime("%Y%m%d_%H%M")
        )
        if hasattr(dcc, "send_bytes"):
            return dcc.send_bytes(contenido.encode("utf-8"), nombre)
        fd, path = tempfile.mkstemp(suffix=".sql")
        os.close(fd)
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(contenido)
        try:
            return dcc.send_file(path, filename=nombre)
        except TypeError:
            return dcc.send_file(path)

    @dash_app.callback(
        Output("download-resultado", "data"),
        Input("btn-exportar-resultado", "n_clicks"),
        State("analysis-store", "data"),
        State("dataset-store", "data"),
        prevent_initial_call=True,
    )
    def exportar_resultado(n_clicks, analysis, store):
        if not n_clicks:
            raise PreventUpdate
        frame = None
        if analysis and analysis.get("activo"):
            frame = _pipeline_cache_get(analysis.get("hash"))
            if frame is None:
                try:
                    base = _load_cached_or_dataset(store)
                    frame = pipeline.ejecutar(
                        base,
                        analysis.get("pasos") or [],
                        list(base.columns),
                    )
                    frame = _normalize_output(frame)
                    _pipeline_cache_set(analysis.get("hash"), frame)
                except Exception:
                    frame = None
        if frame is None:
            try:
                frame = _load_cached_or_dataset(store)
            except Exception:
                raise PreventUpdate
        source = (analysis or {}).get("origen") or (store or {}).get(
            "file_name", ""
        )
        buffer = parsing.export_tabular_excel(frame, source)
        nombre = "resultado_analisis_{}.xlsx".format(
            datetime.now().strftime("%Y%m%d_%H%M")
        )
        if hasattr(dcc, "send_bytes"):
            return dcc.send_bytes(buffer.getvalue(), nombre)
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        with open(path, "wb") as stream:
            stream.write(buffer.getvalue())
        try:
            return dcc.send_file(path, filename=nombre)
        except TypeError:
            return dcc.send_file(path)

    @dash_app.callback(
        Output("reporte-store", "data"),
        Output("reporte-status", "children"),
        Output("reporte-poll", "disabled"),
        Output("btn-generar-reporte", "disabled"),
        Output("reporte-meta", "children"),
        Output("btn-descargar-ppt", "disabled"),
        Output("btn-descargar-xlsx", "disabled"),
        Output("reporte-files", "children"),
        Input("btn-generar-reporte", "n_clicks"),
        Input("reporte-poll", "n_intervals"),
        Input("tab-reportes", "n_clicks"),
        State("reporte-store", "data"),
        prevent_initial_call=True,
    )
    def controlar_reporte(n_clicks, n_intervals, n_tab, store):
        triggered = callback_context.triggered_id
        store = store or {}

        if triggered == "tab-reportes":
            info = _reporte_info()
            latest = info.get("latest") or {}
            return (
                no_update,
                no_update,
                no_update,
                no_update,
                _reporte_meta(info),
                not bool(latest.get("ppt_path")),
                not bool(latest.get("xlsx_path")),
                _reporte_archivos(info),
            )

        if triggered == "btn-generar-reporte":
            if not n_clicks:
                raise PreventUpdate
            if store.get("status") == "running":
                return (
                    no_update,
                    "El reporte ya se está generando.",
                    no_update,
                    True,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                )
            try:
                scenario = _get_report_scenario()
                current = scenario.get_current_run()
                if current is not None:
                    return (
                        no_update,
                        "Ya hay una ejecución en curso. Espera a que termine e intenta de nuevo.",
                        True,
                        False,
                        no_update,
                        no_update,
                        no_update,
                        no_update,
                    )
                runs = scenario.get_last_runs(limit=1)
                baseline = runs[0].id if runs else None
                scenario.run()
            except Exception as exc:
                return (
                    {"status": "error", "message": str(exc)},
                    "No se pudo iniciar el reporte: {}".format(exc),
                    True,
                    False,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                )
            return (
                {
                    "status": "running",
                    "started_at_epoch": time.time(),
                    "started_at": datetime.now().isoformat(timespec="seconds"),
                    "baseline_run_id": baseline,
                },
                "Generando reporte... esto puede tardar unos segundos.",
                False,
                True,
                no_update,
                True,
                True,
                "",
            )

        if triggered == "reporte-poll":
            if store.get("status") != "running":
                return _no_updates(8)
            inicio = float(store.get("started_at_epoch") or 0)
            if inicio and time.time() - inicio > config.JOB_TIMEOUT_SECONDS:
                return (
                    {
                        "status": "error",
                        "message": "El reporte excedió el tiempo máximo de espera.",
                    },
                    "El reporte excedió el tiempo máximo de espera. Revisa el escenario en Dataiku.",
                    True,
                    False,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                )
            try:
                estado_scenario = _reporte_scenario_estado(
                    store.get("baseline_run_id")
                )
            except Exception as exc:
                return (
                    {"status": "error", "message": str(exc)},
                    "No se pudo consultar el escenario: {}".format(exc),
                    True,
                    False,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                )

            info = _reporte_info()
            latest = info.get("latest") or {}
            meta = _reporte_meta(info)
            archivos = _reporte_archivos(info)
            ppt_disabled = not bool(latest.get("ppt_path"))
            xlsx_disabled = not bool(latest.get("xlsx_path"))

            if estado_scenario.get("running"):
                return (
                    no_update,
                    "Generando reporte... esto puede tardar unos segundos.",
                    False,
                    True,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                )

            outcome = estado_scenario.get("outcome")
            if outcome == "SUCCESS":
                estado_local = info.get("estado") or {}
                mensaje = (
                    estado_local.get("message")
                    or "Reporte enviado correctamente."
                )
                return (
                    {
                        "status": "done",
                        "finished_at": datetime.now().isoformat(
                            timespec="seconds"
                        ),
                        "outcome": outcome,
                    },
                    mensaje,
                    True,
                    False,
                    meta,
                    ppt_disabled,
                    xlsx_disabled,
                    archivos,
                )
            if outcome:
                estado_local = info.get("estado") or {}
                mensaje = (
                    estado_local.get("message")
                    or "El escenario terminó con estado {}.".format(outcome)
                )
                return (
                    {"status": "error", "message": mensaje, "outcome": outcome},
                    mensaje,
                    True,
                    False,
                    meta,
                    ppt_disabled,
                    xlsx_disabled,
                    archivos,
                )

            return (
                no_update,
                "Preparando la ejecución del reporte...",
                False,
                True,
                meta,
                ppt_disabled,
                xlsx_disabled,
                archivos,
            )

        return _no_updates(8)

    @dash_app.callback(
        Output("download-reporte-ppt", "data"),
        Input("btn-descargar-ppt", "n_clicks"),
        prevent_initial_call=True,
    )
    def descargar_reporte_ppt(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        try:
            info = _reporte_info()
            path = (info.get("latest") or {}).get("ppt_path")
            if not path:
                raise PreventUpdate
            return _download_report_file(path)
        except PreventUpdate:
            raise
        except Exception:
            raise PreventUpdate

    @dash_app.callback(
        Output("download-reporte-xlsx", "data"),
        Input("btn-descargar-xlsx", "n_clicks"),
        prevent_initial_call=True,
    )
    def descargar_reporte_xlsx(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        try:
            info = _reporte_info()
            path = (info.get("latest") or {}).get("xlsx_path")
            if not path:
                raise PreventUpdate
            return _download_report_file(path)
        except PreventUpdate:
            raise
        except Exception:
            raise PreventUpdate


def configure(dash_app) -> None:
    dash_app.index_string = INDEX_TEMPLATE.replace(
        "__APP_CSS__", styles.APP_CSS
    )
    try:
        dash_app.title = config.APP_TITLE
    except Exception:
        pass
    dash_app.layout = build_layout()
    register_callbacks(dash_app)


# Dataiku ejecuta este archivo con un objeto global `app` ya creado.
# No se debe ejecutar app.run() ni instanciar Dash() aqui.
if "app" in globals():
    configure(app)
