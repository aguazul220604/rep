# -*- coding: utf-8 -*-
"""Dataiku Python recipe: ingesta del reporte 4.

Salidas requeridas: reporte_4_base.
"""

from reports_platform.recipes import ingestion

REPORT_ID = "reporte_4"

ingestion.run_ingesta(REPORT_ID)
