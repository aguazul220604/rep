# -*- coding: utf-8 -*-
"""Dataiku Python recipe: ingesta del reporte 1.

Salidas requeridas: reporte_1_base.
"""

from reports_platform.recipes import ingestion

REPORT_ID = "reporte_1"

ingestion.run_ingesta(REPORT_ID)
