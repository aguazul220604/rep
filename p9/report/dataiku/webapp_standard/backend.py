# -*- coding: utf-8 -*-
"""Backend Flask de la Standard webapp del panel de reportes.

Rutas:
    GET  /                         -> index.html
    GET  /styles.css, /app.js      -> assets
    GET  /api/session              -> rol y login
    GET  /api/sections             -> secciones + estado
    POST /api/sections             -> renombrar (editor)
    GET  /vendor/plotly.js         -> Plotly.js del paquete instalado
    GET  /api/table/<rid>          -> tabla paginada con filtros
    POST /api/chart                -> spec -> figura/KPI/tabla
    GET  /api/dashboard/<rid>      -> dashboard guardado o seed
    POST /api/dashboard/<rid>      -> guardar dashboard (editor)
    GET  /api/deck/versions        -> versiones del deck
    POST /api/deck/versions        -> subir version PPT editada (editor)
    POST /api/deck/authorize       -> autorizar version (editor)
    GET  /api/correos              -> config de envios (editor)
    POST /api/correos              -> guardar config de envios (editor)
    POST /api/correos/test         -> enviar correo de prueba (editor)
    GET  /api/export/<tipo>        -> generar PPT/Excel (editor)
    POST /api/send                 -> despachar version autorizada (editor)
    GET  /api/status/<rid>         -> estado de una seccion
    POST /api/upload/<rid>         -> subir archivo (editor)
    POST /api/execute/<rid>        -> ejecutar proceso (editor)
    POST /api/execute-all          -> plan de ejecucion encadenada (editor)
    POST /api/reset/<rid>          -> reiniciar seccion (editor)
    POST /api/reset-all            -> reiniciar todas (editor)
"""

from __future__ import annotations

import functools
import hashlib
import json
import mimetypes
import os
import threading
import time

from flask import Flask, Response, jsonify, request, send_from_directory

from reportes_lib import (
    analytics,
    charts,
    config,
    dashboards,
    deliveries,
    exports,
    panel,
    presentations,
)
from reportes_lib.dashboards import DashboardValidationError
from reportes_lib.deliveries import DeliveryValidationError, MailDeliveryError
from reportes_lib.flowgraph import TerminalAmbiguousError
from reportes_lib.presentations import PresentationValidationError

GRUPOS_EDITORES = {"INCreport_team", "administrators"}
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CHART_PAYLOAD_CACHE = {}
_CHART_PAYLOAD_LOCK = threading.Lock()


def _browser_identity():
    try:
        import dataiku  # type: ignore

        return dataiku.api_client().get_auth_info_from_browser_headers(
            dict(request.headers)
        )
    except Exception:
        return None


def es_editor(info) -> bool:
    return bool(info) and bool(
        GRUPOS_EDITORES.intersection(info.get("groups") or [])
    )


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


def _handle_error(exc: Exception):
    if isinstance(exc, TerminalAmbiguousError):
        return (
            jsonify({"error": str(exc), "candidates": exc.candidates}),
            409,
        )
    if isinstance(exc, panel.SectionBusyError):
        return _error(str(exc), 409)
    if isinstance(exc, analytics.DataNotReadyError):
        return _error(str(exc), 409)
    if isinstance(exc, DashboardValidationError):
        return _error(str(exc), 400)
    if isinstance(exc, PresentationValidationError):
        return _error(str(exc), 400)
    if isinstance(exc, DeliveryValidationError):
        return _error(str(exc), 400)
    if isinstance(exc, MailDeliveryError):
        return _error(str(exc), 502)
    if isinstance(exc, KeyError):
        return _error(str(exc), 404)
    if isinstance(exc, ValueError):
        return _error(str(exc), 400)
    return _error("Error interno: {}".format(exc), 500)


def _parse_columns(raw):
    if not raw:
        return None
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _int_arg(name: str, default: int) -> int:
    raw = request.args.get(name)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("El parámetro '{}' debe ser un entero.".format(name)) from exc


def register_static_routes(app) -> None:
    static_files = {
        "/": "index.html",
        "/styles.css": "styles.css",
        "/app.js": "app.js",
    }
    for route, filename in static_files.items():
        if not os.path.exists(os.path.join(BASE_DIR, filename)):
            continue
        endpoint = "static_" + filename.replace(".", "_")

        def _view(filename=filename):
            return send_from_directory(BASE_DIR, filename)

        app.add_url_rule(route, endpoint, _view)


def register_api_routes(app) -> None:
    @app.get("/vendor/plotly.js")
    def plotly_js():
        try:
            import plotly.offline as plotly_offline

            payload = plotly_offline.get_plotlyjs()
        except Exception as exc:
            return _error("No se pudo cargar Plotly: {}".format(exc), 500)
        response = Response(payload, mimetype="application/javascript")
        response.headers["Cache-Control"] = "public, max-age=86400"
        return response

    @app.get("/api/session")
    def session():
        role, user = _current_role()
        return jsonify({"role": role, "user": user})

    @app.get("/api/sections")
    def sections():
        role, _ = _current_role()
        try:
            return jsonify({"role": role, "secciones": panel.list_states()})
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/sections")
    @require_editor
    def rename_section():
        payload = request.get_json(silent=True) or {}
        rid = payload.get("seccion_id")
        nombre = payload.get("nombre")
        if not rid:
            return _error("Falta el parámetro 'seccion_id'.")
        _, user = _current_role()
        try:
            section = panel.rename_section(rid, nombre, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "seccion": section})

    @app.get("/api/table/<rid>")
    def table(rid):
        try:
            sample = analytics.load_table_sample(rid)
            payload = analytics.table_page(
                sample["frame"],
                page=_int_arg("page", 1),
                page_size=_int_arg("page_size", config.DEFAULT_PAGE_SIZE),
                search=str(request.args.get("search") or ""),
                sort=request.args.get("sort") or None,
                direction=request.args.get("dir") or "asc",
                columns=_parse_columns(request.args.get("columns")),
                profile=sample.get("profile"),
                dataset_total=sample.get("dataset_total"),
                is_sample=sample.get("is_sample", True),
                sample_size=sample.get("sample_size"),
            )
            return jsonify(payload)
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/chart")
    def chart():
        payload = request.get_json(silent=True) or {}
        rid = payload.get("rid")
        if not rid:
            return _error("Falta el parámetro 'rid'.")
        try:
            spec = payload.get("spec") or {}
            frame = analytics.load_chart_frame(
                rid, columns=charts.spec_columns(spec)
            )
            result = charts.build_payload(frame, spec)
            return jsonify(result)
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/dashboard/<rid>/charts")
    def dashboard_charts(rid):
        payload = request.get_json(silent=True) or {}
        items = payload.get("widgets")
        if not isinstance(items, list) or not items:
            return _error("Falta la lista 'widgets'.")
        requested = []
        columns = []
        seen_any = False
        for item in items:
            if not isinstance(item, dict):
                continue
            widget_id = str(item.get("id") or "").strip()
            spec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
            if not widget_id:
                continue
            seen_any = True
            tipo = str(
                item.get("tipo") or spec.get("tipo") or "chart"
            ).strip().lower()
            if tipo in dashboards.STATIC_WIDGET_TYPES:
                continue
            requested.append((widget_id, spec))
            columns.extend(charts.spec_columns(spec))
        if not seen_any:
            return _error("No hay widgets válidos.")
        if not requested:
            return jsonify({"ok": True, "results": {}})
        try:
            version = analytics.terminal_version(rid)
        except Exception as exc:
            return _handle_error(exc)
        cache_key = (
            rid,
            version,
            hashlib.sha256(
                json.dumps(requested, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest(),
        )
        now = time.time()
        with _CHART_PAYLOAD_LOCK:
            cached = _CHART_PAYLOAD_CACHE.get(cache_key)
            if (
                cached
                and now - cached[0] <= config.DASHBOARD_CACHE_TTL_SECONDS
            ):
                return jsonify(cached[1])
        try:
            frame = analytics.load_chart_frame(rid, columns=columns)
            results = {}
            for widget_id, spec in requested:
                try:
                    results[widget_id] = {
                        "ok": True,
                        "payload": charts.build_payload(frame, spec),
                    }
                except Exception as exc:
                    results[widget_id] = {"ok": False, "error": str(exc)}
            response = {"ok": True, "results": results}
        except Exception as exc:
            return _handle_error(exc)
        with _CHART_PAYLOAD_LOCK:
            if len(_CHART_PAYLOAD_CACHE) >= 8:
                _CHART_PAYLOAD_CACHE.clear()
            _CHART_PAYLOAD_CACHE[cache_key] = (now, response)
        return jsonify(response)

    @app.get("/api/dashboard/<rid>")
    def get_dashboard(rid):
        role, _ = _current_role()
        try:
            dashboard = dashboards.load_dashboard(rid)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "role": role, "dashboard": dashboard})

    @app.post("/api/dashboard/<rid>")
    @require_editor
    def save_dashboard(rid):
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            saved = dashboards.save_dashboard(rid, payload, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "dashboard": saved})

    @app.get("/api/deck")
    def get_deck():
        role, _ = _current_role()
        try:
            return jsonify(
                {
                    "ok": True,
                    "role": role,
                    "deck": presentations.load_deck(),
                    "estado": presentations.load_estado(),
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/deck")
    @require_editor
    def save_deck():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            deck = presentations.save_deck(payload, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "deck": deck})

    @app.post("/api/deck/asset")
    @require_editor
    def add_deck_asset():
        file = request.files.get("file")
        if file is None or not file.filename:
            return _error("No se recibió ninguna imagen.")
        try:
            asset = presentations.add_asset(file.filename, file.read())
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "asset": asset})

    @app.get("/presentacion/assets/<name>")
    def presentation_asset(name):
        try:
            data = presentations.read_asset(name)
        except FileNotFoundError:
            return _error("Imagen no encontrada.", 404)
        except Exception as exc:
            return _handle_error(exc)
        mimetype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        response = Response(data, mimetype=mimetype)
        response.headers["Cache-Control"] = "public, max-age=86400"
        return response

    @app.post("/api/deck/generate")
    @require_editor
    def generate_deck():
        _, user = _current_role()
        try:
            result = presentations.generate(user=user)
        except Exception as exc:
            return _handle_error(exc)
        payload = {"ok": True}
        payload.update(result)
        return jsonify(payload)

    @app.get("/api/deck/versions")
    def deck_versions():
        try:
            return jsonify(
                {
                    "ok": True,
                    "versions": presentations.list_versions(),
                    "estado": presentations.load_estado(),
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/deck/authorize")
    @require_editor
    def authorize_deck():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            estado = presentations.authorize(
                version=payload.get("version"), user=user
            )
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/deck/versions")
    @require_editor
    def upload_deck_version():
        file = request.files.get("file")
        if file is None or not file.filename:
            return _error("No se recibió ningún archivo.")
        _, user = _current_role()
        try:
            result = presentations.import_version(
                file.filename, file.read(), user=user
            )
        except Exception as exc:
            return _handle_error(exc)
        payload = {"ok": True}
        payload.update(result)
        return jsonify(payload)

    @app.get("/api/download/<version>")
    @require_editor
    def download_version(version):
        try:
            data = presentations.read_version(version)
        except FileNotFoundError:
            return _error("Versión no encontrada.", 404)
        except Exception as exc:
            return _handle_error(exc)
        name = os.path.basename(version)
        response = Response(
            data,
            mimetype=(
                "application/vnd.openxmlformats-officedocument."
                "presentationml.presentation"
            ),
        )
        response.headers["Content-Disposition"] = (
            'attachment; filename="{}"'.format(name)
        )
        return response

    @app.get("/api/correos")
    @require_editor
    def get_correos():
        try:
            return jsonify(
                {
                    "ok": True,
                    "correos": deliveries.load_correos(),
                    "secciones": panel.load_sections(),
                    "scenarios": deliveries.list_scenarios(),
                    "artefactos": deliveries.artifact_labels(),
                    "estado": presentations.load_estado(),
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/correos")
    @require_editor
    def save_correos():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            data = deliveries.save_correos(payload, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "correos": data})

    @app.post("/api/correos/test")
    @require_editor
    def test_correos():
        payload = request.get_json(silent=True) or None
        _, user = _current_role()
        try:
            result = deliveries.send_test(payload, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify(result)

    @app.get("/api/export/<tipo>")
    @require_editor
    def export_artifact(tipo):
        rid = request.args.get("rid") or None
        try:
            if tipo == "ppt_consolidado":
                data = exports.build_deck_pptx(presentations.load_deck())
                filename = "reporte_incidentes.pptx"
            elif tipo == "ppt_seccion":
                if not rid:
                    raise DeliveryValidationError("Falta el parámetro 'rid'.")
                data = exports.build_section_pptx(
                    presentations.load_deck(), rid
                )
                filename = "{}.pptx".format(rid)
            elif tipo == "excel_seccion":
                if not rid:
                    raise DeliveryValidationError("Falta el parámetro 'rid'.")
                data = exports.build_excel_seccion(rid)
                filename = "{}.xlsx".format(rid)
            elif tipo == "excel_consolidado":
                data = exports.build_excel_consolidado(
                    presentations.load_deck()
                )
                filename = "reportes_consolidado.xlsx"
            else:
                raise DeliveryValidationError(
                    "Tipo de exportación desconocido: {}".format(tipo)
                )
        except Exception as exc:
            return _handle_error(exc)
        mimetype = deliveries.MIME_TYPES.get(
            os.path.splitext(filename)[1].lower(), "application/octet-stream"
        )
        response = Response(data, mimetype=mimetype)
        response.headers["Content-Disposition"] = (
            'attachment; filename="{}"'.format(filename)
        )
        return response

    @app.post("/api/send")
    @require_editor
    def send_reportes():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        correos = payload.get("correos")
        if not isinstance(correos, dict):
            correos = None
        try:
            result = deliveries.send(
                payload=correos,
                scenario=payload.get("scenario") or None,
                grupo_id=payload.get("grupo_id") or payload.get("grupo") or None,
                user=user,
            )
        except Exception as exc:
            return _handle_error(exc)
        return jsonify(result)

    @app.get("/api/status/<rid>")
    def status(rid):
        try:
            return jsonify(panel.refresh_status(rid))
        except Exception as exc:
            return _handle_error(exc)

    @app.get("/api/terminal/<rid>")
    @require_editor
    def terminal(rid):
        try:
            return jsonify(panel.resolve_section_terminal(rid))
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/terminal/<rid>")
    @require_editor
    def set_terminal(rid):
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            section = panel.set_terminal(
                rid, payload.get("dataset_terminal"), user=user
            )
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "seccion": section})

    @app.post("/api/upload/<rid>")
    @require_editor
    def upload(rid):
        file = request.files.get("file")
        if file is None or not file.filename:
            return _error("No se recibió ningún archivo.")
        _, user = _current_role()
        try:
            estado = panel.upload(rid, file.filename, file.read(), user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/execute/<rid>")
    @require_editor
    def execute(rid):
        _, user = _current_role()
        try:
            estado = panel.execute(rid, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/execute-all")
    @require_editor
    def execute_all():
        try:
            plan = panel.execution_plan()
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "secciones": plan})

    @app.post("/api/reset/<rid>")
    @require_editor
    def reset(rid):
        _, user = _current_role()
        try:
            estado = panel.reset(rid, user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "estado": estado})

    @app.post("/api/reset-all")
    @require_editor
    def reset_all():
        _, user = _current_role()
        try:
            return jsonify({"ok": True, "secciones": panel.reset_all(user=user)})
        except Exception as exc:
            return _handle_error(exc)


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    register_static_routes(app)
    register_api_routes(app)
    return app


try:
    _dss_app = app  # noqa: F821
except NameError:
    _dss_app = None

if _dss_app is not None:
    register_api_routes(_dss_app)
else:
    app = create_app()
