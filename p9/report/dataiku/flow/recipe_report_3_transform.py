# -*- coding: utf-8 -*-
"""Dataiku Python recipe: enriquecimiento del reporte 3.

Entrada: reporte_3_base. Salida: reporte_3 (o el terminal configurado).
"""

from reports_platform.recipes import mappings

REPORT_ID = "reporte_3"

mappings.run_transform(REPORT_ID)
