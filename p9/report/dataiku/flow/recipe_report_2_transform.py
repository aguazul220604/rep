# -*- coding: utf-8 -*-
"""Dataiku Python recipe: enriquecimiento del reporte 2.

Entrada: reporte_2_base. Salida: reporte_2 (o el terminal configurado).
"""

from reports_platform.recipes import mappings

REPORT_ID = "reporte_2"

mappings.run_transform(REPORT_ID)
