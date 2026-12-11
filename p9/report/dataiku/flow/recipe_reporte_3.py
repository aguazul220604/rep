# -*- coding: utf-8 -*-
"""Dataiku Python recipe: ingesta del reporte 3.

Salidas requeridas: reporte_3_base.
"""

from reportes_lib import ingestion

REPORT_ID = "reporte_3"

ingestion.run_ingesta(REPORT_ID)
