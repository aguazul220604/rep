# -*- coding: utf-8 -*-
"""Errores compartidos por los modulos de recetas del Flow."""

from __future__ import annotations


class FlowDataError(ValueError):
    """Error generico de datos o procesamiento en una receta del Flow."""


class DataValidationError(FlowDataError):
    """Error de negocio mostrado al usuario cuando un archivo no es valido."""
