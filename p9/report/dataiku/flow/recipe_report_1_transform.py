# -*- coding: utf-8 -*-
"""Dataiku Python recipe: enriquecimiento del reporte 1.

Entrada: reporte_1_base. Salida: reporte_1 (o el terminal configurado).
"""

from reports_platform.recipes import mappings

REPORT_ID = "reporte_1"

mappings.run_transform(REPORT_ID)
