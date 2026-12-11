# -*- coding: utf-8 -*-
"""Configuracion de reportes, perfiles y rutas del panel."""

from __future__ import annotations

from typing import Any, Dict, List

PANEL_FOLDER_ID = "panel_flujos"
PANEL_SECTIONS_POINTER = "/panel_secciones.json"
CORREOS_POINTER = "/correos.json"
PRESENTACION_DIR = "/presentacion"
PRESENTACION_ASSETS = "/presentacion/assets"
PRESENTACION_VERSIONS = "/presentacion/versiones"
DECK_VERSION = 2
SLIDE_W_EMU = 12192000
SLIDE_H_EMU = 6858000
EMU_PER_PX = 9525
MAX_ASSET_BYTES = 10 * 1024 * 1024
MAX_VERSION_BYTES = 100 * 1024 * 1024
ACCEPTED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")

PANEL_SECTIONS_VERSION = 2

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
UPLOAD_MAX_MB = MAX_UPLOAD_BYTES // (1024 * 1024)
KEEP_UPLOADS = 1
JOB_TIMEOUT_SECONDS = 900
POLL_INTERVAL_MS = 2000
BUILD_JOB_TYPE = "RECURSIVE_FORCED_BUILD"

DASHBOARD_VERSION = 1
GRID_COLUMNS = 12
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200
CHART_TOP_N = 12
CHART_MAX_TOP_N = 50
MAX_SCATTER_POINTS = 5000
TABLE_MAX_COLUMNS = 60
DASHBOARD_CACHE_TTL_SECONDS = 60

CHART_COLORS = [
    "#E1251B",
    "#F2A900",
    "#4FB3A9",
    "#7FA8FF",
    "#FF8A65",
    "#C77DFF",
    "#A5D6A7",
]

ACCEPTED_EXTENSIONS = (".csv", ".xlsx", ".xls")

TERMINAL_TAG = "webapp_terminal"
TERMINAL_SUFFIXES = ("_final", "_pub")

WEEKDAYS_ES = [
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
]

PRIORITY_ORDER = [
    "1 - Critical",
    "2 - High",
    "3 - Moderate",
    "4 - Low",
    "No especificada",
]

REQUIRED_COLUMNS = [
    "number",
    "short_description",
    "u_business_application",
    "priority",
    "opened_at",
    "assignment_group",
    "state",
    "contact_type",
    "location.city",
    "u_resolution_category",
    "reassignment_count",
]

DATE_COLUMNS = ("sys_created_on", "opened_at", "resolved_at")

COLUMN_FIXES = {
    "A\ufffdejamiento": "Añejamiento",
    "Periodo de a\ufffdejamiento": "Periodo de añejamiento",
    "AÃ±ejamiento": "Añejamiento",
    "Periodo de aÃ±ejamiento": "Periodo de añejamiento",
    "A�ejamiento": "Añejamiento",
    "Periodo de a�ejamiento": "Periodo de añejamiento",
}

DEFAULT_INCIDENTES_WIDGETS: List[Dict[str, Any]] = [
    {
        "id": "w1",
        "tipo": "kpi",
        "grid": {"x": 0, "y": 0, "w": 3, "h": 2},
        "spec": {"tipo": "kpi", "agg": "count", "label": "Incidentes totales"},
    },
    {
        "id": "w2",
        "tipo": "kpi",
        "grid": {"x": 3, "y": 0, "w": 3, "h": 2},
        "spec": {
            "tipo": "kpi",
            "agg": "median",
            "field": "mttr_hours",
            "label": "MTTR mediana (h)",
        },
    },
    {
        "id": "w3",
        "tipo": "kpi",
        "grid": {"x": 6, "y": 0, "w": 3, "h": 2},
        "spec": {
            "tipo": "kpi",
            "agg": "sum",
            "field": "is_closed",
            "label": "Cerrados",
        },
    },
    {
        "id": "w4",
        "tipo": "kpi",
        "grid": {"x": 9, "y": 0, "w": 3, "h": 2},
        "spec": {
            "tipo": "kpi",
            "agg": "avg",
            "field": "mttr_hours",
            "label": "MTTR promedio (h)",
        },
    },
    {
        "id": "w5",
        "tipo": "chart",
        "grid": {"x": 0, "y": 2, "w": 6, "h": 4},
        "spec": {
            "tipo": "pie",
            "x": "priority",
            "agg": "count",
            "titulo": "Incidentes por prioridad",
        },
    },
    {
        "id": "w6",
        "tipo": "chart",
        "grid": {"x": 6, "y": 2, "w": 6, "h": 4},
        "spec": {
            "tipo": "bar",
            "x": "app",
            "agg": "count",
            "top_n": 10,
            "titulo": "Top aplicaciones",
        },
    },
    {
        "id": "w7",
        "tipo": "chart",
        "grid": {"x": 0, "y": 6, "w": 6, "h": 4},
        "spec": {
            "tipo": "line",
            "x": "opened_date",
            "agg": "count",
            "titulo": "Incidentes por día",
        },
    },
    {
        "id": "w8",
        "tipo": "chart",
        "grid": {"x": 6, "y": 6, "w": 6, "h": 4},
        "spec": {
            "tipo": "heatmap",
            "x": "hour",
            "y": "weekday",
            "agg": "count",
            "titulo": "Incidentes por día y hora",
        },
    },
    {
        "id": "w9",
        "tipo": "chart",
        "grid": {"x": 0, "y": 10, "w": 6, "h": 4},
        "spec": {
            "tipo": "bar",
            "x": "assignment_group",
            "agg": "count",
            "top_n": 10,
            "titulo": "Top grupos de asignación",
        },
    },
    {
        "id": "w10",
        "tipo": "chart",
        "grid": {"x": 6, "y": 10, "w": 6, "h": 4},
        "spec": {
            "tipo": "histogram",
            "x": "mttr_hours",
            "titulo": "Distribución de MTTR",
        },
    },
]

DEFAULT_PASSTHROUGH_WIDGETS: List[Dict[str, Any]] = [
    {
        "id": "w1",
        "tipo": "kpi",
        "grid": {"x": 0, "y": 0, "w": 3, "h": 2},
        "spec": {"tipo": "kpi", "agg": "count", "label": "Registros"},
    }
]

DEFAULT_INCIDENTES_FILTERS: List[Dict[str, Any]] = [
    {"field": "priority", "tipo": "multi"},
    {"field": "state", "tipo": "multi"},
    {"field": "app", "tipo": "multi"},
    {"field": "assignment_group", "tipo": "multi"},
    {"field": "tsa", "tipo": "multi"},
    {"field": "opened_at", "tipo": "date_range"},
]

REPORTES: List[Dict[str, Any]] = [
    {
        "seccion_id": "reporte_1",
        "nombre": "Incidentes",
        "perfil": "incidentes",
        "dataset_base": "reporte_1_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_1",
        "activo": True,
    },
    {
        "seccion_id": "reporte_2",
        "nombre": "Cambios",
        "perfil": "passthrough",
        "dataset_base": "reporte_2_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_2",
        "activo": True,
    },
    {
        "seccion_id": "reporte_3",
        "nombre": "Reporte 3",
        "perfil": "passthrough",
        "dataset_base": "reporte_3_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_3",
        "activo": True,
    },
    {
        "seccion_id": "reporte_4",
        "nombre": "Reporte 4",
        "perfil": "passthrough",
        "dataset_base": "reporte_4_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_4",
        "activo": True,
    },
]

PROFILES: Dict[str, Dict[str, Any]] = {
    "incidentes": {
        "etiqueta": "Incidentes",
        "required_columns": REQUIRED_COLUMNS,
        "date_columns": DATE_COLUMNS,
        "required_date_columns": ["opened_at"],
        "auto_detect_dates": True,
        "deriver": "incidentes",
        "categoricals": [
            "priority",
            "state",
            "app",
            "assignment_group",
            "contact_type",
            "resolution_category",
            "tsa",
            "app_criticality",
            "city",
        ],
        "measures": ["mttr_hours", "reassignment_count"],
        "default_widgets": DEFAULT_INCIDENTES_WIDGETS,
        "global_filters": DEFAULT_INCIDENTES_FILTERS,
    },
    "passthrough": {
        "etiqueta": "Passthrough",
        "required_columns": [],
        "date_columns": [],
        "required_date_columns": [],
        "auto_detect_dates": True,
        "deriver": None,
        "categoricals": [],
        "measures": [],
        "default_widgets": DEFAULT_PASSTHROUGH_WIDGETS,
        "global_filters": [],
    },
}


def default_sections() -> List[Dict[str, Any]]:
    return [dict(item) for item in REPORTES]


def get_report(rid: str) -> Dict[str, Any]:
    for item in REPORTES:
        if item["seccion_id"] == rid:
            return dict(item)
    raise KeyError("Seccion desconocida: {}".format(rid))


def get_profile(name: str) -> Dict[str, Any]:
    profile = PROFILES.get(str(name or "").strip())
    if profile is None:
        raise KeyError("Perfil desconocido: {}".format(name))
    return dict(profile)
