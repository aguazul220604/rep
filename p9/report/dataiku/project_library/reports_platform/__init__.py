# -*- coding: utf-8 -*-
"""Plataforma compartida del panel de reportes de incidentes.

Reune la base compartida, los modulos de la webapp y los helpers de recetas
Python del Flow. El procesamiento de negocio vive en Dataiku y en
``mappings.json``; esta libreria expone primitivas genericas y no ejecuta SQL
libre de usuario.
"""

__version__ = "2.1.0"
