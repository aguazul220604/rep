# -*- coding: utf-8 -*-
"""Dataiku Python recipe: ingesta del reporte 3.

Salidas requeridas: reporte_3_base.
"""

from reports_platform.recipes import ingestion

REPORT_ID = "reporte_3"

ingestion.run_ingesta(REPORT_ID)
