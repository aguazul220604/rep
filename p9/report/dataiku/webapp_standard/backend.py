# -*- coding: utf-8 -*-
"""Backend Flask de la Standard webapp - seccion "Carga".

Se pega/ejecuta dentro de la pestaña Python de la Standard webapp de Dataiku.
DSS inyecta un objeto global ``app``; si no existe (ejecucion local) se crea
uno para pruebas y se registran las mismas rutas.

Rutas (plan §21):
    GET  /                      -> index.html
    GET  /styles.css, /app.js   -> assets
    GET  /api/session           -> rol y login
    GET  /api/sections          -> secciones + estado
    POST /api/sections          -> renombrar (editor)
    GET  /api/status/<rid>      -> estado de una seccion
    POST /api/upload/<rid>      -> subir archivo (editor)
    POST /api/execute/<rid>     -> ejecutar proceso (editor)
    POST /api/execute-all       -> plan de ejecucion encadenada (editor)
    POST /api/reset/<rid>       -> reiniciar seccion (editor)
    POST /api/reset-all         -> reiniciar todas (editor)
"""

from __future__ import annotations

import functools
import os

from flask import Flask, jsonify, request, send_from_directory

from incidentes_lib import panel

GRUPO_EDITORES = "INCreport_team"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# Autenticacion / autorizacion (contrato plan §4.2)
# ---------------------------------------------------------------------------
def _browser_identity():
    """Devuelve el auth_info del usuario DSS o None si es anonimo."""
    try:
        import dataiku  # type: ignore

        return dataiku.api_client().get_auth_info_from_browser_headers(
            dict(request.headers)
        )
    except Exception:
        return None


def es_editor(info) -> bool:
    return bool(info) and GRUPO_EDITORES in (info.get("groups") or [])


def _current_role():
    if os.environ.get("PANEL_DEV_EDITOR") == "1":
        return "editor", "dev"
    info = _browser_identity()
    user = None
    if info:
        user = info.get("login") or info.get("user") or info.get("name")
    return ("editor" if es_editor(info) else "viewer"), user


def require_editor(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        role, _ = _current_role()
        if role != "editor":
            return jsonify({"error": "Se requieren permisos de editor."}), 403
        return func(*args, **kwargs)

    return wrapper


def _error(message: str, code: int = 400):
    return jsonify({"error": message}), code


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------
def register_routes(app) -> None:
    # En DSS la webapp puede servir el HTML/CSS/JS por su cuenta; solo se
    # registran estas rutas si los archivos existen junto al backend.
    static_files = {
        "/": "index.html",
        "/styles.css": "styles.css",
        "/app.js": "app.js",
    }
    for route, filename in static_files.items():
        if not os.path.exists(os.path.join(BASE_DIR, filename)):
            continue
        endpoint = "static_" + (filename.replace(".", "_"))

        def _view(filename=filename):
            return send_from_directory(BASE_DIR, filename)

        app.add_url_rule(route, endpoint, _view)

    @app.get("/api/session")
    def session():
        role, user = _current_role()
        return jsonify({"role": role, "user": user})

    @app.get("/api/sections")
    def sections():
        role, _ = _current_role()
        try:
            secciones = panel.list_states()
        except Exception as exc:  # pragma: no cover - depende de DSS
            return _error("No se pudo leer la configuracion: {}".format(exc), 500)
        return jsonify({"role": role, "secciones": secciones})

    @app.post("/api/sections")
    @require_editor
    def rename_section():
        payload = request.get_json(silent=True) or {}
        rid = payload.get("seccion_id")
        nombre = payload.get("nombre")
        if not rid:
            return _error("Falta 'seccion_id'.")
        try:
            section = panel.rename_section(rid, nombre)
        except KeyError as exc:
            return _error(str(exc), 404)
        except ValueError as exc:
            return _error(str(exc))
        return jsonify({"ok": True, "seccion": section})

    @app.get("/api/status/<rid>")
    def status(rid):
        try:
            return jsonify(panel.refresh_status(rid))
        except KeyError as exc:
            return _error(str(exc), 404)
        except Exception as exc:  # pragma: no cover
            return _error("No se pudo consultar el estado: {}".format(exc), 500)

    @app.post("/api/upload/<rid>")
    @require_editor
    def upload(rid):
        file = request.files.get("file")
        if file is None or not file.filename:
            return _error("No se recibio ningun archivo.")
        try:
            estado = panel.upload(rid, file.filename, file.read())
        except KeyError as exc:
            return _error(str(exc), 404)
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:  # pragma: no cover
            return _error("No se pudo guardar el archivo: {}".format(exc), 500)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/execute/<rid>")
    @require_editor
    def execute(rid):
        try:
            estado = panel.execute(rid)
        except KeyError as exc:
            return _error(str(exc), 404)
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:  # pragma: no cover
            return _error("No se pudo iniciar el proceso: {}".format(exc), 500)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/execute-all")
    @require_editor
    def execute_all():
        try:
            plan = panel.execution_plan()
        except Exception as exc:  # pragma: no cover
            return _error("No se pudo calcular el plan: {}".format(exc), 500)
        return jsonify({"ok": True, "secciones": plan})

    @app.post("/api/reset/<rid>")
    @require_editor
    def reset(rid):
        try:
            estado = panel.reset(rid)
        except KeyError as exc:
            return _error(str(exc), 404)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/reset-all")
    @require_editor
    def reset_all():
        return jsonify({"ok": True, "secciones": panel.reset_all()})


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    register_routes(app)
    return app


# DSS inyecta ``app`` en el espacio global de la pestaña Python. Si existe, se
# registran las rutas sobre el; si no, se crea una instancia local.
try:
    _dss_app = app  # noqa: F821
except NameError:
    _dss_app = None

if _dss_app is not None:
    register_routes(_dss_app)
else:
    app = create_app()
