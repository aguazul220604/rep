# -*- coding: utf-8 -*-
"""Dataiku Python recipe: enriquecimiento del reporte 4.

Entrada: reporte_4_base. Salida: reporte_4 (o el terminal configurado).
"""

from reports_platform.recipes import mappings

REPORT_ID = "reporte_4"

mappings.run_transform(REPORT_ID)
