# -*- coding: utf-8 -*-
"""Dataiku Python recipe: ingesta del reporte 2.

Salidas requeridas: reporte_2_base.
"""

from reports_platform.recipes import ingestion

REPORT_ID = "reporte_2"

ingestion.run_ingesta(REPORT_ID)
