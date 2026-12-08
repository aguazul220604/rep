# -*- coding: utf-8 -*-
"""Nombres y parametros compartidos entre la webapp y el Flow."""

APP_TITLE = "Banamex | Reporte de Incidentes"

# Objetos de Dataiku. Ajustar aqui si el proyecto usa otros nombres.
UPLOAD_FOLDER_ID = "webapp_incidentes_uploads"
OUTPUT_DATASET = "incidentes_limpios"
STATUS_DATASET = "incidentes_carga_estado"

# La webapp ejecuta directamente la recipe del Flow mediante un job de Dataiku.
# No se usa un escenario.
BUILD_JOB_TYPE = "NON_RECURSIVE_FORCED_BUILD"

UPLOAD_PREFIX = "/uploads"
LATEST_POINTER = "/latest.json"
JOB_STATE_POINTER = "/latest_job.json"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
POLL_INTERVAL_MS = 2000
JOB_TIMEOUT_SECONDS = 900
IDEMPOTENCY_WINDOW_SECONDS = 300
STALE_STARTING_SECONDS = 60

# Opcional: conservar solo las ultimas N cargas.
KEEP_UPLOADS = 5

# Entregables de negocio (fase 7).
REPORT_FOLDER_ID = "reportes_incidentes"
REPORT_TEMPLATE_PATH = "/plantillas/plantilla_mvp.pptx"
REPORT_SCENARIO_ID = "reporte_incidentes"
REPORT_EMAIL_CHANNEL = "mail-reportes"
REPORT_LATEST_POINTER = "/latest.json"
REPORT_STATE_POINTER = "/estado.json"
REPORT_MAX_ATTACHMENT_MB = 20
REPORT_RECIPIENTS_VAR = "reporte_destinatarios"
