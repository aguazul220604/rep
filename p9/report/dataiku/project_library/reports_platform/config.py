# -*- coding: utf-8 -*-
"""Configuracion de reportes, rutas y limites del panel.

El procesamiento de negocio (recetas visuales/Python y DuckDB/SQL) vive en el
Flow de Dataiku, entre reporte_N_base y el dataset terminal. Esta libreria no
ejecuta SQL libre de usuario; el antiguo sql_libre de la webapp legacy fue
archivado y no aplica a las recetas del Flow. DuckDB dentro de la libreria se
usa solo en analytics.py para consultas del dashboard.
"""

from __future__ import annotations

from typing import Any, Dict, List

PANEL_FOLDER_ID = "panel_flujos"
PANEL_SECTIONS_POINTER = "/panel_secciones.json"
CORREOS_POINTER = "/correos.json"
AUTOMATION_VERSION = 1
AUTOMATION_CONFIG_POINTER = "/automatizacion/config.json"
AUTOMATION_AUDIT_PATH = "/automatizacion/audit.jsonl"
AUTOMATION_ALERTS_PATH = "/automatizacion/alertas.jsonl"
VIEWER_URL = ""
CALCULADOS_POINTER = "/campos_calculados.json"
PROJECT_DASHBOARD_POINTER = "/dashboard.json"
SLIDES_DIR = "/slides"
SLIDES_DECK_POINTER = "/slides/deck.json"
SLIDES_ESTADO_POINTER = "/slides/estado.json"
SLIDES_CONFIG_POINTER = "/slides/config.json"
SLIDES_VERSIONS_DIR = "/slides/versiones"
SLIDES_VERSION = 3
SLIDES_CONFIG_VERSION = 1
SLIDES_AUTO_PUBLISH_DEFAULT = False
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

MAX_UPLOAD_BYTES = 100 * 1024 * 1024
UPLOAD_MAX_MB = MAX_UPLOAD_BYTES // (1024 * 1024)
KEEP_UPLOADS = 1
JOB_TIMEOUT_SECONDS = 900
JOB_LOOKUP_GRACE_SECONDS = 60
POLL_INTERVAL_MS = 2000
BUILD_JOB_TYPE = "RECURSIVE_FORCED_BUILD"

DASHBOARD_VERSION = 1
PROJECT_DASHBOARD_VERSION = 2
DASHBOARD_WIDGET_TYPES = (
    "chart",
    "kpi",
    "table",
    "insights",
    "text",
    "title",
    "divider",
    "shape",
)
DASHBOARD_STATIC_WIDGET_TYPES = ("text", "title", "divider", "shape")
GRID_COLUMNS = 12
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200
TABLE_SAMPLE_ROWS = 10000
TABLE_SAMPLE_SAMPLING = "random"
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
GATE_DATASET_PREFIX = "dg_"
GATE_CONNECTION = "hdfs_work"
GATE_ZONE = "Landing Zone"
GATE_KEEP_VERSIONS = 1
AUTO_PROCESS_POLL_SECONDS = 5
AUTO_PROCESS_WINDOW_SECONDS = 50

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

COLUMN_FIXES = {
    "A\ufffdejamiento": "Añejamiento",
    "Periodo de a\ufffdejamiento": "Periodo de añejamiento",
    "AÃ±ejamiento": "Añejamiento",
    "Periodo de aÃ±ejamiento": "Periodo de añejamiento",
    "A�ejamiento": "Añejamiento",
    "Periodo de a�ejamiento": "Periodo de añejamiento",
}

REPORTES: List[Dict[str, Any]] = [
    {
        "seccion_id": "reporte_1",
        "nombre": "Incidentes",
        "dataset_base": "reporte_1_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_1",
        "activo": True,
    },
    {
        "seccion_id": "reporte_2",
        "nombre": "Cambios",
        "dataset_base": "reporte_2_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_2",
        "activo": True,
    },
    {
        "seccion_id": "reporte_3",
        "nombre": "Reporte 3",
        "dataset_base": "reporte_3_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_3",
        "activo": True,
    },
    {
        "seccion_id": "reporte_4",
        "nombre": "Reporte 4",
        "dataset_base": "reporte_4_base",
        "dataset_terminal": None,
        "receta": "recipe_reporte_4",
        "activo": True,
    },
]


def default_sections() -> List[Dict[str, Any]]:
    return [dict(item) for item in REPORTES]


def get_report(rid: str) -> Dict[str, Any]:
    for item in REPORTES:
        if item["seccion_id"] == rid:
            return dict(item)
    raise KeyError("Seccion desconocida: {}".format(rid))
