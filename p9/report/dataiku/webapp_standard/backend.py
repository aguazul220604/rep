# -*- coding: utf-8 -*-
"""Backend Flask de la Standard webapp del panel de reportes.

Rutas:
    GET  /                         -> index.html
    GET  /styles.css, /app.js      -> assets
    GET  /api/session              -> rol y login (publico)
    GET  /api/sections             -> secciones + estado (editor)
    POST /api/sections             -> renombrar (editor)
    GET  /vendor/plotly.js         -> Plotly.js del paquete instalado (publico)
    GET  /api/table/<rid>          -> tabla paginada con filtros (editor)
    GET  /api/derived-fields       -> biblioteca de campos calculados (editor)
    POST /api/derived-fields       -> guardar campos calculados (editor)
    POST /api/chart                -> spec -> figura/KPI/tabla (publico)
    GET  /api/datasets             -> catalogo de datasets (publico)
    GET  /api/dashboard            -> dashboard unificado (publico)
    POST /api/dashboard            -> guardar dashboard unificado (editor)
    POST /api/dashboard/charts     -> widgets unificados en lote (publico)
    GET  /api/dashboard/version    -> version por dataset (publico)
    GET  /api/dashboard/filters    -> filtros unificados y opciones (publico)
    POST /api/dashboard/insights   -> quick insights unificados (publico)
    GET  /api/dashboard/<rid>      -> dashboard guardado o seed (editor, legacy)
    POST /api/dashboard/<rid>/charts -> widgets en lote (editor, legacy)
    GET  /api/dashboard/<rid>/filters -> filtros configurados y opciones (editor, legacy)
    GET  /api/dashboard/<rid>/version -> version del terminal (editor, legacy)
    POST /api/dashboard/<rid>/insights -> quick insights (editor, legacy)
    POST /api/dashboard/<rid>/derived/preview -> previsualiza campo calculado (editor)
    POST /api/dashboard/<rid>      -> guardar dashboard (editor, legacy)
    GET  /api/deck/versions        -> versiones del deck (editor)
    POST /api/deck/versions        -> subir version PPT editada (editor)
    POST /api/deck/authorize       -> autorizar version (editor)
    GET  /api/presentation         -> presentacion, config y estado (editor)
    POST /api/presentation         -> guardar presentacion (editor)
    GET  /api/presentation/config  -> config de publicacion automatica (editor)
    POST /api/presentation/config  -> guardar publicacion automatica (editor)
    POST /api/presentation/generate -> generar versiones de la presentacion (editor)
    POST /api/presentation/authorize -> autorizar presentacion (editor)
    GET  /api/presentation/versions -> versiones de la presentacion (editor)
    GET  /api/presentation/download/<name> -> descargar PPT (editor)
    GET  /api/automation/status    -> estado de automatizacion (editor)
    POST /api/automation/authorize -> autorizar/revocar automatizacion (editor)
    GET  /api/correos              -> config de envios (editor)
    POST /api/correos              -> guardar config de envios (editor)
    GET  /api/export/<tipo>        -> generar PPT/Excel (editor)
    POST /api/send                 -> despachar version autorizada (editor)
    GET  /api/status/<rid>         -> estado de una seccion (editor)
    GET  /api/gate-sources         -> datasets aprobados de Data Gate (editor)
    POST /api/gate-select/<rid>    -> seleccionar dataset de Data Gate (editor)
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

from reports_platform import config, storage
from reports_platform.webapp import (
    analytics,
    automation,
    charts,
    dashboards,
    deliveries,
    gate,
    panel,
    presentations,
)
from reports_platform.webapp.dashboards import DashboardValidationError
from reports_platform.webapp.deliveries import (
    DeliveryValidationError,
    MailDeliveryError,
)
from reports_platform.webapp.panel import TerminalAmbiguousError
from reports_platform.webapp.presentations import PresentationValidationError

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
    if isinstance(exc, automation.AutomationValidationError):
        return (
            jsonify(
                {
                    "error": str(exc),
                    "blockers": list(getattr(exc, "blockers", []) or []),
                }
            ),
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
    if isinstance(exc, gate.GateUnavailableError):
        return _error(str(exc), 503)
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


def _datasets_catalog():
    result = []
    for state in panel.list_states():
        rid = state.get("seccion_id")
        if not rid:
            continue
        columns = []
        if state.get("estado") == panel.ESTADO_LISTO:
            try:
                columns = analytics.dataset_schema(rid)
            except Exception:
                columns = []
        result.append(
            {
                "seccion_id": rid,
                "nombre": state.get("nombre") or rid,
                "estado": state.get("estado"),
                "dataset_terminal": state.get("dataset_terminal"),
                "rows": state.get("rows"),
                "activo": bool(state.get("activo", True)),
                "columns": columns,
            }
        )
    return result


def _audience_usage_map(deck):
    counts = {}

    def bump(tag, key):
        clean = str(tag or "").strip()
        if not clean:
            return
        entry = counts.setdefault(clean, {"widgets": 0, "slides": 0})
        entry[key] += 1

    def clean_tags(values):
        result = []
        for value in values or []:
            tag = str(value or "").strip()[:60]
            if tag and tag not in result:
                result.append(tag)
        return result

    for slide in (deck or {}).get("slides") or []:
        if not isinstance(slide, dict):
            continue
        slide_tags = clean_tags(slide.get("tags"))
        try:
            used = presentations._slide_uses_audiences(slide)
        except Exception:
            used = slide_tags
        for tag in used:
            bump(tag, "slides")
        for element in slide.get("elementos") or []:
            if not isinstance(element, dict):
                continue
            if str(element.get("tipo") or "").strip().lower() != "widget":
                continue
            if "audiencias" in element and isinstance(
                element.get("audiencias"), list
            ):
                effective = clean_tags(element.get("audiencias"))
            else:
                effective = slide_tags
            for tag in effective:
                bump(tag, "widgets")
    return counts


def _audiences_catalog(folder=None):
    try:
        deck = presentations.load_slides_deck(folder=folder)
    except Exception:
        deck = {}
    tags = []
    for tag in (deck or {}).get("audiencias") or []:
        clean = str(tag or "").strip()[:60]
        if clean and clean not in tags:
            tags.append(clean)
    return {
        "catalogo": tags,
        "uso": _audience_usage_map(deck),
    }


def _dataset_columns_map():
    catalog = _datasets_catalog()
    return {
        item["seccion_id"]: ([column["name"] for column in item["columns"]] or None)
        for item in catalog
    }


def _insights_rules(dashboard, rid, spec):
    rules = spec.get("rules") if isinstance(spec, dict) else None
    if isinstance(rules, list) and rules:
        return rules
    configured = dashboard.get("insights") if isinstance(dashboard, dict) else None
    if isinstance(configured, dict):
        if configured.get("enabled") is False:
            return []
        return [
            rule
            for rule in configured.get("rules") or []
            if isinstance(rule, dict)
            and str(rule.get("dataset") or "").strip() == rid
        ]
    return []


def _rule_columns(rules):
    columns = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        for key in ("dimension", "field", "measure", "group", "date_field"):
            value = rule.get(key)
            if value:
                columns.append(str(value))
        for key in ("fields", "measures"):
            for value in rule.get(key) or []:
                columns.append(str(value))
    return columns


def _dataset_filters(runtime_filters, rid):
    if not isinstance(runtime_filters, dict):
        return {}
    scoped = runtime_filters.get(rid)
    if isinstance(scoped, dict):
        return scoped
    if any(key in runtime_filters for key in ("values", "dates", "search")):
        return runtime_filters
    return {}


TABLE_WITHOUT_FIELDS = "El editor aún no ha elegido las columnas de esta tabla."


def _is_open_table(tipo, spec) -> bool:
    """Tabla sin columnas elegidas: necesita el dataset completo."""
    return tipo == "table" and not charts.table_fields(spec)


def _load_filtered_frame(rid, columns, derived_fields, filters):
    """Lee las columnas de los widgets y las de los filtros, y filtra.

    Las columnas leidas solo para filtrar se descartan al final. Sin columnas
    pedidas (p. ej. una tabla) se lee el dataset completo.
    """
    extras = []
    if derived_fields:
        frame = analytics.load_terminal_frame(rid)
        frame = analytics.apply_derived_fields(frame, derived_fields)
    else:
        requested = list(dict.fromkeys(columns or []))
        if requested and filters:
            normalized = analytics._normalize_filters(filters)
            extras = [
                field
                for field in {**normalized["values"], **normalized["dates"]}
                if field not in requested
            ]
        frame = analytics.load_chart_frame(rid, columns=requested + extras)
    if filters:
        frame = analytics.filter_frame(frame, filters)
    return frame.drop(columns=extras, errors="ignore") if extras else frame


def _published_widgets(dashboard):
    """Widgets guardados por los editores: id -> {id, tipo, dataset, spec}."""
    result = {}
    pages = dashboard.get("pages") if isinstance(dashboard, dict) else None
    for page in pages or []:
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict) or not widget.get("id"):
                continue
            tipo = str(widget.get("tipo") or "chart").strip().lower()
            spec = widget.get("spec")
            spec = dict(spec) if isinstance(spec, dict) else {}
            if tipo in ("kpi", "table"):
                spec["tipo"] = tipo
            result[str(widget["id"])] = {
                "id": str(widget["id"]),
                "tipo": tipo,
                "dataset": str(widget.get("dataset") or "").strip(),
                "spec": spec,
            }
    return result


def _published_rules(dashboard):
    """Reglas de insights guardadas, cada una con su dataset."""
    rules = []
    for widget in _published_widgets(dashboard).values():
        if widget["tipo"] == "insights":
            for rule in widget["spec"].get("rules") or []:
                if isinstance(rule, dict):
                    rules.append(dict(rule, dataset=widget["dataset"]))
    configured = dashboard.get("insights") if isinstance(dashboard, dict) else None
    if isinstance(configured, dict) and configured.get("enabled") is not False:
        rules.extend(
            rule for rule in configured.get("rules") or [] if isinstance(rule, dict)
        )
    return rules


def _viewer_filters(dashboard, runtime_filters, rid):
    """Conserva solo filtros sobre campos que el dashboard ofrece al viewer.

    Son los filtros guardados y los campos de cruce (x/color) de las graficas.
    """
    allowed = {
        str(item.get("field"))
        for item in dashboard.get("filters") or []
        if isinstance(item, dict) and item.get("dataset") == rid
    }
    for widget in _published_widgets(dashboard).values():
        if widget["dataset"] == rid and widget["tipo"] == "chart":
            for key in ("x", "color"):
                if widget["spec"].get(key):
                    allowed.add(str(widget["spec"][key]))
    scoped = _dataset_filters(runtime_filters, rid)
    result = {}
    for kind in ("values", "dates"):
        fields = scoped.get(kind)
        if isinstance(fields, dict):
            kept = {key: val for key, val in fields.items() if key in allowed}
            if kept:
                result[kind] = kept
    return result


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
    @require_editor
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

    def _derived_library():
        folder = storage.get_folder()
        data = storage.read_json(folder, config.CALCULADOS_POINTER) or {}
        fields = data.get("fields") if isinstance(data, dict) else data
        return folder, fields if isinstance(fields, list) else []

    @app.get("/api/derived-fields")
    @require_editor
    def get_derived_fields():
        try:
            _folder, fields = _derived_library()
            return jsonify({"ok": True, "fields": fields})
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/derived-fields")
    @require_editor
    def save_derived_fields():
        payload = request.get_json(silent=True) or {}
        incoming = payload.get("fields") if isinstance(payload, dict) else payload
        if not isinstance(incoming, list):
            return _error("Falta la lista 'fields'.")
        try:
            normalized = dashboards.validate_derived_fields(incoming)
            folder, existing = _derived_library()
            by_id = {
                str(item.get("id")): item
                for item in existing
                if isinstance(item, dict) and item.get("id")
            }
            for item in normalized:
                by_id[str(item["id"])] = item
            fields = list(by_id.values())
            storage.write_json(
                folder, config.CALCULADOS_POINTER, {"fields": fields}
            )
            return jsonify({"ok": True, "fields": fields})
        except Exception as exc:
            return _handle_error(exc)

    @app.get("/api/table/<rid>")
    @require_editor
    def table(rid):
        try:
            sample = analytics.load_table_sample(rid)
            frame = sample["frame"]
            try:
                dashboard = dashboards.load_dashboard(rid)
                derived_fields = dashboard.get("derived_fields") or []
                frame = analytics.apply_derived_fields(frame, derived_fields)
            except Exception:
                pass
            filters = None
            raw_filters = request.args.get("filters")
            if raw_filters:
                try:
                    filters = json.loads(raw_filters)
                except (TypeError, ValueError):
                    filters = None
            payload = analytics.table_page(
                frame,
                page=_int_arg("page", 1),
                page_size=_int_arg("page_size", config.DEFAULT_PAGE_SIZE),
                search=str(request.args.get("search") or ""),
                sort=request.args.get("sort") or None,
                direction=request.args.get("dir") or "asc",
                columns=_parse_columns(request.args.get("columns")),
                filters=filters,
                profile=analytics.column_profile(frame),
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
            derived_fields = payload.get("derived_fields") or []
            filters = payload.get("filters")
            role, _ = _current_role()
            if role != "editor":
                dashboard = dashboards.load_project_dashboard()
                if not any(
                    widget["dataset"] == rid
                    and widget["tipo"] in ("chart", "kpi", "table")
                    and widget["spec"] == spec
                    for widget in _published_widgets(dashboard).values()
                ):
                    return _error(
                        "El widget no está publicado en el dashboard.", 403
                    )
                if _is_open_table(spec.get("tipo"), spec):
                    return _error(TABLE_WITHOUT_FIELDS, 403)
                derived_fields = (
                    dashboards.derived_by_dataset(dashboard).get(rid) or []
                )
                filters = _viewer_filters(dashboard, {rid: filters}, rid)
            frame = _load_filtered_frame(
                rid,
                charts.spec_columns(spec),
                derived_fields,
                filters if isinstance(filters, dict) else {},
            )
            result = charts.build_payload(frame, spec)
            return jsonify(result)
        except Exception as exc:
            return _handle_error(exc)

    @app.get("/api/datasets")
    def datasets_catalog():
        role, _ = _current_role()
        return jsonify({"ok": True, "role": role, "datasets": _datasets_catalog()})

    @app.get("/api/dashboard")
    def get_project_dashboard():
        role, _ = _current_role()
        try:
            dashboard = dashboards.load_project_dashboard()
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "role": role, "dashboard": dashboard})

    @app.post("/api/dashboard")
    @require_editor
    def save_project_dashboard_route():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            datasets = _dataset_columns_map()
            presentations.ensure_legacy_audiences_migrated()
            saved = dashboards.save_project_dashboard(
                payload, user=user, datasets=datasets
            )
            slides_sync_error = None
            try:
                presentations.sync_slides_if_auto(
                    user=str(user or "auto"),
                    reason="dashboard_save",
                )
            except Exception as exc:
                slides_sync_error = str(exc)
        except Exception as exc:
            return _handle_error(exc)
        payload_out = {"ok": True, "dashboard": saved}
        if slides_sync_error:
            payload_out["slides_sync_error"] = slides_sync_error
        return jsonify(payload_out)

    @app.post("/api/dashboard/charts")
    def project_dashboard_charts():
        payload = request.get_json(silent=True) or {}
        items = payload.get("widgets")
        if not isinstance(items, list) or not items:
            return _error("Falta la lista 'widgets'.")
        runtime_filters = payload.get("filters")
        try:
            dashboard = dashboards.load_project_dashboard()
        except Exception:
            dashboard = {}
        role, _ = _current_role()
        derived_map = dashboards.derived_by_dataset(dashboard)
        if role == "editor" and isinstance(payload.get("derived_fields"), list):
            derived_map = dashboards.derived_by_dataset(
                {"derived_fields": payload.get("derived_fields")}
            )
        results = {}
        groups = {}
        columns_map = {}
        full_frame = set()
        seen_any = False
        if role != "editor":
            published = _published_widgets(dashboard)
            requested = [
                str(item.get("id") or "").strip()
                for item in items
                if isinstance(item, dict)
            ]
            items = []
            for widget_id in requested:
                widget = published.get(widget_id)
                if widget and _is_open_table(widget["tipo"], widget["spec"]):
                    seen_any = True
                    results[widget_id] = {
                        "ok": False,
                        "error": TABLE_WITHOUT_FIELDS,
                    }
                elif widget:
                    items.append(widget)
                elif widget_id:
                    seen_any = True
                    results[widget_id] = {
                        "ok": False,
                        "error": "El widget no está publicado en el dashboard.",
                    }
            runtime_filters = {
                rid: _viewer_filters(dashboard, runtime_filters, rid)
                for rid in {item["dataset"] for item in items if item["dataset"]}
            }
        for item in items:
            if not isinstance(item, dict):
                continue
            widget_id = str(item.get("id") or "").strip()
            if not widget_id:
                continue
            spec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
            tipo = str(
                item.get("tipo") or spec.get("tipo") or "chart"
            ).strip().lower()
            if tipo in dashboards.STATIC_WIDGET_TYPES:
                continue
            seen_any = True
            rid = str(item.get("dataset") or "").strip()
            if not rid:
                results[widget_id] = {
                    "ok": False,
                    "error": "El widget no tiene 'dataset'.",
                }
                continue
            groups.setdefault(rid, []).append((widget_id, spec, tipo))
            if tipo == "insights":
                rules = _insights_rules(dashboard, rid, spec)
                columns_map.setdefault(rid, []).extend(_rule_columns(rules))
            else:
                columns_map.setdefault(rid, []).extend(
                    charts.spec_columns(spec)
                )
                if _is_open_table(tipo, spec):
                    full_frame.add(rid)
        if not seen_any:
            return _error("No hay widgets validos.")
        if not groups:
            return jsonify({"ok": True, "results": results})
        versions = {}
        ready = {}
        for rid, widgets in groups.items():
            try:
                versions[rid] = analytics.terminal_version(rid)
                ready[rid] = widgets
            except Exception as exc:
                message = str(exc) or "El dataset no esta listo."
                for widget_id, _spec, _tipo in widgets:
                    results[widget_id] = {"ok": False, "error": message}
        if not ready:
            return jsonify({"ok": True, "results": results})
        cache_payload = {
            "widgets": ready,
            "filters": runtime_filters if isinstance(runtime_filters, dict) else {},
            "derived_fields": derived_map,
        }
        cache_key = (
            "project",
            tuple(sorted((rid, versions[rid]) for rid in ready)),
            hashlib.sha256(
                json.dumps(
                    cache_payload, sort_keys=True, default=str
                ).encode("utf-8")
            ).hexdigest(),
        )
        now = time.time()
        with _CHART_PAYLOAD_LOCK:
            cached = _CHART_PAYLOAD_CACHE.get(cache_key)
            if (
                cached
                and now - cached[0] <= config.DASHBOARD_CACHE_TTL_SECONDS
            ):
                merged = dict(cached[1].get("results") or {})
                merged.update(results)
                return jsonify({"ok": True, "results": merged})
        try:
            for rid, widgets in ready.items():
                frame = _load_filtered_frame(
                    rid,
                    None if rid in full_frame else columns_map.get(rid),
                    derived_map.get(rid) or [],
                    _dataset_filters(runtime_filters, rid),
                )
                for widget_id, spec, tipo in widgets:
                    try:
                        if tipo == "insights":
                            rules = _insights_rules(dashboard, rid, spec)
                            result_payload = {
                                "kind": "insights",
                                "items": analytics.build_insights(frame, rules),
                            }
                        else:
                            result_payload = charts.build_payload(frame, spec)
                        results[widget_id] = {
                            "ok": True,
                            "payload": result_payload,
                        }
                    except Exception as exc:
                        results[widget_id] = {
                            "ok": False,
                            "error": str(exc),
                        }
        except Exception as exc:
            return _handle_error(exc)
        response = {"ok": True, "results": results}
        with _CHART_PAYLOAD_LOCK:
            if len(_CHART_PAYLOAD_CACHE) >= 16:
                _CHART_PAYLOAD_CACHE.clear()
            _CHART_PAYLOAD_CACHE[cache_key] = (now, response)
        return jsonify(response)

    @app.get("/api/dashboard/version")
    def project_dashboard_version():
        try:
            dashboard = dashboards.load_project_dashboard()
        except Exception:
            dashboard = {}
        versions = {}
        for state in panel.list_states():
            rid = state.get("seccion_id")
            if not rid:
                continue
            if state.get("estado") != panel.ESTADO_LISTO:
                versions[rid] = None
                continue
            try:
                versions[rid] = analytics.terminal_version(rid)
            except Exception:
                versions[rid] = None
        return jsonify(
            {
                "ok": True,
                "version": {
                    "datasets": versions,
                    "dashboard": dashboard.get("updated_at"),
                    "layout": dashboard.get("version"),
                },
            }
        )

    @app.get("/api/dashboard/filters")
    def project_dashboard_filters():
        try:
            dashboard = dashboards.load_project_dashboard()
        except Exception:
            dashboard = {}
        derived_map = dashboards.derived_by_dataset(dashboard)
        frames = {}
        result = []
        for item in dashboard.get("filters") or []:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("dataset") or "").strip()
            entry = {
                "id": item.get("id"),
                "dataset": rid,
                "field": item.get("field"),
                "tipo": item.get("tipo") or "multi",
                "label": item.get("label") or item.get("field"),
                "options": [],
            }
            if rid and rid not in frames:
                try:
                    frame = analytics.load_terminal_frame(rid)
                    frame = analytics.apply_derived_fields(
                        frame, derived_map.get(rid) or []
                    )
                    frames[rid] = frame
                except Exception:
                    frames[rid] = None
            frame = frames.get(rid)
            if frame is not None:
                try:
                    entry["options"] = analytics.distinct_values(
                        frame, entry["field"]
                    )
                except Exception:
                    entry["options"] = []
            result.append(entry)
        return jsonify({"ok": True, "filters": result})

    @app.post("/api/dashboard/insights")
    def project_dashboard_insights():
        payload = request.get_json(silent=True) or {}
        rules = payload.get("rules")
        if rules is None:
            rules = payload.get("insights")
        try:
            dashboard = dashboards.load_project_dashboard()
        except Exception:
            dashboard = {}
        if not isinstance(rules, list):
            configured = (
                dashboard.get("insights")
                if isinstance(dashboard, dict)
                else None
            )
            if isinstance(configured, dict):
                if configured.get("enabled") is False:
                    rules = []
                else:
                    rules = [
                        rule
                        for rule in configured.get("rules") or []
                        if isinstance(rule, dict)
                    ]
        if not isinstance(rules, list):
            return _error("Falta la lista 'rules'.")
        default_dataset = str(payload.get("dataset") or "").strip()
        groups = {}
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            rid = str(rule.get("dataset") or default_dataset).strip()
            if not rid:
                continue
            groups.setdefault(rid, []).append(rule)
        derived_map = dashboards.derived_by_dataset(dashboard)
        runtime_filters = payload.get("filters")
        role, _ = _current_role()
        if role != "editor":
            published = _published_rules(dashboard)
            groups = {
                rid: [
                    rule
                    for rule in scoped_rules
                    if dict(rule, dataset=rid) in published
                ]
                for rid, scoped_rules in groups.items()
            }
            groups = {rid: scoped for rid, scoped in groups.items() if scoped}
            runtime_filters = {
                rid: _viewer_filters(dashboard, runtime_filters, rid)
                for rid in groups
            }
        items = []
        try:
            for rid, scoped_rules in groups.items():
                frame = analytics.load_terminal_frame(rid)
                frame = analytics.apply_derived_fields(
                    frame, derived_map.get(rid) or []
                )
                scoped = _dataset_filters(runtime_filters, rid)
                if scoped:
                    frame = analytics.filter_frame(frame, scoped)
                for item in analytics.build_insights(frame, scoped_rules):
                    entry = dict(item)
                    entry["dataset"] = rid
                    items.append(entry)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "items": items})

    @app.post("/api/dashboard/derived/preview")
    @require_editor
    def project_derived_preview():
        payload = request.get_json(silent=True) or {}
        field = payload.get("field")
        if not isinstance(field, dict):
            return _error("Falta la definicion del campo calculado.")
        rid = str(
            field.get("dataset") or payload.get("dataset") or ""
        ).strip()
        if not rid:
            return _error("Falta el 'dataset' del campo calculado.")
        try:
            frame = analytics.load_terminal_frame(rid)
            clean = dict(field)
            clean.pop("dataset", None)
            preview = analytics.apply_derived_fields(frame, [clean])
            field_id = str(clean.get("id") or "").strip()
            if not field_id or field_id not in preview.columns:
                return _error("No se pudo calcular el campo.")
            sources = []
            for key in ("start", "end", "field", "left", "right", "source"):
                value = clean.get(key)
                if value and value in preview.columns and value not in sources:
                    sources.append(str(value))
            for value in clean.get("fields") or []:
                if value in preview.columns and value not in sources:
                    sources.append(str(value))
            selected = sources + [field_id]
            sample = preview[selected].head(20)
            return jsonify(
                {
                    "ok": True,
                    "columns": [str(name) for name in selected],
                    "rows": analytics.json_records(sample),
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/dashboard/<rid>/charts")
    @require_editor
    def dashboard_charts(rid):
        payload = request.get_json(silent=True) or {}
        items = payload.get("widgets")
        if not isinstance(items, list) or not items:
            return _error("Falta la lista 'widgets'.")
        runtime_filters = (
            payload.get("filters")
            if isinstance(payload.get("filters"), dict)
            else {}
        )
        try:
            dashboard = dashboards.load_dashboard(rid)
        except Exception:
            dashboard = {}
        derived_fields = (
            dashboard.get("derived_fields")
            if isinstance(dashboard.get("derived_fields"), list)
            else []
        )
        dashboard_insights = (
            dashboard.get("insights") if isinstance(dashboard, dict) else None
        )
        role, _ = _current_role()
        if role == "editor" and isinstance(payload.get("derived_fields"), list):
            derived_fields = payload.get("derived_fields")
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
            if tipo == "insights":
                rules = spec.get("rules")
                if not (isinstance(rules, list) and rules):
                    if isinstance(dashboard_insights, dict):
                        rules = (
                            []
                            if dashboard_insights.get("enabled") is False
                            else dashboard_insights.get("rules") or []
                        )
                    else:
                        rules = []
                    spec = dict(spec)
                    spec["rules"] = rules
                for rule in spec.get("rules") or []:
                    if not isinstance(rule, dict):
                        continue
                    for key in (
                        "dimension",
                        "field",
                        "measure",
                        "group",
                        "date_field",
                    ):
                        value = rule.get(key)
                        if value:
                            columns.append(str(value))
                    for key in ("fields", "measures"):
                        for value in rule.get(key) or []:
                            columns.append(str(value))
            else:
                columns.extend(charts.spec_columns(spec))
            requested.append((widget_id, spec, tipo))
        if not seen_any:
            return _error("No hay widgets válidos.")
        if not requested:
            return jsonify({"ok": True, "results": {}})
        try:
            version = analytics.terminal_version(rid)
        except Exception as exc:
            return _handle_error(exc)
        cache_payload = {
            "widgets": requested,
            "filters": runtime_filters,
            "derived_fields": derived_fields,
        }
        cache_key = (
            rid,
            version,
            hashlib.sha256(
                json.dumps(
                    cache_payload, sort_keys=True, default=str
                ).encode("utf-8")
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
            if any(_is_open_table(tipo, spec) for _id, spec, tipo in requested):
                columns = None
            frame = _load_filtered_frame(
                rid, columns, derived_fields, runtime_filters
            )
            results = {}
            for widget_id, spec, tipo in requested:
                try:
                    if tipo == "insights":
                        payload = {
                            "kind": "insights",
                            "items": analytics.build_insights(frame, spec),
                        }
                    else:
                        payload = charts.build_payload(frame, spec)
                    results[widget_id] = {"ok": True, "payload": payload}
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

    @app.get("/api/dashboard/<rid>/version")
    @require_editor
    def dashboard_version(rid):
        try:
            version = analytics.terminal_version(rid)
            return jsonify(
                {
                    "ok": True,
                    "version": {
                        "terminal": version[0],
                        "finished_at": version[1],
                        "updated_at": version[2],
                    },
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/dashboard/<rid>/insights")
    @require_editor
    def dashboard_insights(rid):
        payload = request.get_json(silent=True) or {}
        try:
            dashboard = dashboards.load_dashboard(rid)
        except Exception:
            dashboard = {}
        rules = payload.get("rules")
        if rules is None:
            rules = payload.get("insights")
        if not isinstance(rules, list):
            configured = (
                dashboard.get("insights")
                if isinstance(dashboard, dict)
                else None
            )
            if isinstance(configured, dict) and configured.get("enabled") is False:
                rules = []
            elif isinstance(configured, dict):
                rules = configured.get("rules")
        if not isinstance(rules, list):
            return _error("Falta la lista 'rules'.")
        derived_fields = (
            dashboard.get("derived_fields")
            if isinstance(dashboard.get("derived_fields"), list)
            else []
        )
        role, _ = _current_role()
        if role == "editor" and isinstance(payload.get("derived_fields"), list):
            derived_fields = payload.get("derived_fields")
        try:
            frame = analytics.load_terminal_frame(rid)
            frame = analytics.apply_derived_fields(frame, derived_fields)
            filters = payload.get("filters")
            if isinstance(filters, dict) and filters:
                frame = analytics.filter_frame(frame, filters)
            return jsonify(
                {"ok": True, "items": analytics.build_insights(frame, rules)}
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.get("/api/dashboard/<rid>/filters")
    @require_editor
    def dashboard_filters(rid):
        try:
            dashboard = dashboards.load_dashboard(rid)
            frame = analytics.load_terminal_frame(rid)
            derived_fields = dashboard.get("derived_fields") or []
            if isinstance(derived_fields, list):
                frame = analytics.apply_derived_fields(frame, derived_fields)
            definitions = dashboard.get("filters") or []
            result = []
            for item in definitions if isinstance(definitions, list) else []:
                if not isinstance(item, dict):
                    continue
                field = item.get("field")
                result.append(
                    {
                        "id": item.get("id") or field,
                        "field": field,
                        "tipo": item.get("tipo") or "multi",
                        "label": item.get("label") or field,
                        "options": analytics.distinct_values(frame, field),
                    }
                )
            return jsonify(
                {
                    "ok": True,
                    "filters": result,
                    "columns": analytics.column_profile(frame),
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.post("/api/dashboard/<rid>/derived/preview")
    @require_editor
    def dashboard_derived_preview(rid):
        payload = request.get_json(silent=True) or {}
        field = payload.get("field")
        if not isinstance(field, dict):
            return _error("Falta la definición del campo calculado.")
        try:
            frame = analytics.load_terminal_frame(rid)
            preview = analytics.apply_derived_fields(frame, [field])
            field_id = str(field.get("id") or "").strip()
            if not field_id or field_id not in preview.columns:
                return _error("No se pudo calcular el campo.")
            sources = []
            for key in ("start", "end", "field", "left", "right", "source"):
                value = field.get(key)
                if value and value in preview.columns and value not in sources:
                    sources.append(str(value))
            for value in field.get("fields") or []:
                if value in preview.columns and value not in sources:
                    sources.append(str(value))
            selected = sources + [field_id]
            sample = preview[selected].head(20)
            return jsonify(
                {
                    "ok": True,
                    "columns": [str(name) for name in selected],
                    "rows": analytics.json_records(sample),
                }
            )
        except Exception as exc:
            return _handle_error(exc)

    @app.get("/api/dashboard/<rid>")
    @require_editor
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
    @require_editor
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
    @require_editor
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
    @require_editor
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

    @app.get("/api/presentation")
    @require_editor
    def get_slides():
        role, user = _current_role()
        slides_sync_error = None
        try:
            try:
                presentations.sync_slides_if_auto(
                    user=str(user or "auto"), reason="open"
                )
            except Exception as exc:
                slides_sync_error = str(exc)
            deck = presentations.load_slides_deck()
            estado = presentations.load_slides_estado()
            dashboard = dashboards.load_project_dashboard()
            config = presentations.slides_deck_config(
                str(deck.get("deck_id") or "main")
            )
        except Exception as exc:
            return _handle_error(exc)
        payload = {
            "ok": True,
            "role": role,
            "deck": deck,
            "estado": estado,
            "dashboard": dashboard,
            "config": config,
        }
        if slides_sync_error:
            payload["slides_sync_error"] = slides_sync_error
        return jsonify(payload)

    @app.get("/api/presentation/config")
    @require_editor
    def get_slides_config():
        try:
            deck_id = presentations.current_slides_deck_id()
            config = presentations.slides_deck_config(deck_id)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "config": config})

    @app.post("/api/presentation/config")
    @require_editor
    def save_slides_config():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            deck_id = presentations.current_slides_deck_id()
            config = presentations.save_slides_deck_config(
                deck_id, payload, user=user
            )
            slides_sync_error = None
            if config.get("auto_publicar"):
                try:
                    presentations.sync_slides_if_auto(
                        user=str(user or "auto"), reason="config_enable"
                    )
                except Exception as exc:
                    slides_sync_error = str(exc)
            estado = presentations.load_slides_estado()
        except Exception as exc:
            return _handle_error(exc)
        result = {"ok": True, "config": config, "estado": estado}
        if slides_sync_error:
            result["slides_sync_error"] = slides_sync_error
        return jsonify(result)

    @app.post("/api/presentation")
    @require_editor
    def save_slides():
        payload = request.get_json(silent=True) or {}
        _, user = _current_role()
        try:
            previous = presentations.load_slides_deck()
            previous_tags = {
                str(tag or "").strip()[:60]
                for tag in (previous.get("audiencias") or [])
                if str(tag or "").strip()
            }
            if isinstance(payload, dict) and isinstance(
                payload.get("audiencias"), list
            ):
                intended_tags = {
                    str(tag or "").strip()[:60]
                    for tag in payload.get("audiencias") or []
                    if str(tag or "").strip()
                }
                removed = previous_tags - intended_tags
                for tag in sorted(removed):
                    usage = deliveries.audience_usage(tag)
                    if usage.get("grupos"):
                        raise PresentationValidationError(
                            "La audiencia '{}' está en uso en Envíos "
                            "(grupos: {}). Reasígnala o elimina sus grupos "
                            "antes de quitarla.".format(
                                tag, ", ".join(usage["grupos"])
                            )
                        )
                if removed:
                    presentations.strip_audience_refs(payload, removed)
            saved = presentations.save_slides_deck(payload, user=user)
            slides_sync_error = None
            try:
                presentations.sync_slides_if_auto(
                    user=str(user or "auto"), reason="slides_save"
                )
            except Exception as exc:
                slides_sync_error = str(exc)
            estado = presentations.load_slides_estado()
            config = presentations.slides_deck_config(
                str(saved.get("deck_id") or "main")
            )
        except Exception as exc:
            return _handle_error(exc)
        result = {
            "ok": True,
            "deck": saved,
            "estado": estado,
            "config": config,
        }
        if slides_sync_error:
            result["slides_sync_error"] = slides_sync_error
        return jsonify(result)

    @app.post("/api/presentation/generate")
    @require_editor
    def generate_slides():
        _, user = _current_role()
        try:
            result = presentations.generate_slides(user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify(
            {
                "ok": True,
                "version": result.get("version"),
                "versiones": result.get("versiones") or {},
                "estado": result.get("estado") or {},
                "size": result.get("size"),
                "sizes": result.get("sizes") or {},
            }
        )

    @app.post("/api/presentation/authorize")
    @require_editor
    def authorize_slides():
        _, user = _current_role()
        try:
            estado = presentations.authorize_slides(user=user)
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "estado": estado})

    @app.get("/api/presentation/versions")
    @require_editor
    def slides_versions():
        try:
            versions = presentations.list_slides_versions()
            estado = presentations.load_slides_estado()
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, "versions": versions, "estado": estado})

    @app.get("/api/presentation/download/<name>")
    @require_editor
    def download_slides_version(name):
        try:
            data = presentations.read_slides_version(name)
        except FileNotFoundError:
            return _error("Versión no encontrada.", 404)
        except Exception as exc:
            return _handle_error(exc)
        safe_name = os.path.basename(name)
        response = Response(
            data,
            mimetype=(
                "application/vnd.openxmlformats-officedocument."
                "presentationml.presentation"
            ),
        )
        response.headers["Content-Disposition"] = (
            'attachment; filename="{}"'.format(safe_name)
        )
        return response

    @app.get("/api/correos")
    @require_editor
    def get_correos():
        slides_sync_error = None
        try:
            _, user = _current_role()
            try:
                presentations.sync_slides_if_auto(
                    user=str(user or "auto"), reason="envios_open"
                )
            except Exception as exc:
                slides_sync_error = str(exc)
            slides_estado = presentations.load_slides_estado()
            autorizados = slides_estado.get("versiones_autorizadas") or {}
            tags = [
                tag for tag in autorizados.keys() if tag != "general"
            ]
            deck_id = presentations.current_slides_deck_id()
            presentacion_config = presentations.slides_deck_config(deck_id)
            correos = deliveries.load_correos()
            catalogo = _audiences_catalog()
            seleccion = (
                (correos.get("global") or {}).get("canal_correo") or ""
            )
            canal = deliveries.mail_channel_status(seleccion)
            viewer = deliveries.viewer_url_status()
            result = {
                "ok": True,
                "correos": correos,
                "viewer_url": viewer["url"],
                "viewer_url_error": viewer["error"],
                "secciones": panel.load_sections(),
                "scenarios": deliveries.list_scenarios(),
                "artefactos": deliveries.artifact_labels(),
                "estado": slides_estado,
                "autorizados": autorizados,
                "tags": sorted(tags),
                "presentacion_config": presentacion_config,
                "catalogo": catalogo["catalogo"],
                "uso": catalogo["uso"],
                "ultimas_ejecuciones": deliveries.recent_activity(limit=10),
                "canales_correo": canal["canales"],
                "canal_correo_override": canal["override"],
                "canal_correo_resuelto": canal["resuelto"],
                "canal_correo_error": canal["error"],
            }
            if slides_sync_error:
                result["slides_sync_error"] = slides_sync_error
            return jsonify(result)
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

    @app.get("/api/export/<tipo>")
    @require_editor
    def export_artifact(tipo):
        rid = request.args.get("rid") or None
        tag = request.args.get("tag") or None
        _, user = _current_role()
        try:
            if tipo in ("ppt_general", "ppt_tag"):
                presentations.sync_slides_if_auto(
                    user=str(user or "auto"), reason="export"
                )
            if tipo == "ppt_general":
                estado = presentations.load_slides_estado()
                versions = estado.get("versiones_autorizadas") or {}
                name = versions.get("general")
                if not name:
                    raise DeliveryValidationError(
                        "No hay un PPT general autorizado."
                    )
                data = presentations.read_slides_version(name)
                filename = name
            elif tipo == "ppt_tag":
                if not tag:
                    raise DeliveryValidationError("Falta el parámetro 'tag'.")
                estado = presentations.load_slides_estado()
                versions = estado.get("versiones_autorizadas") or {}
                name = versions.get(tag)
                if not name:
                    raise DeliveryValidationError(
                        "No hay un PPT autorizado para '{}'.".format(tag)
                    )
                data = presentations.read_slides_version(name)
                filename = name
            elif tipo == "ppt_consolidado":
                data = presentations.build_deck_pptx(
                    presentations.load_deck()
                )
                filename = "reporte_incidentes.pptx"
            elif tipo == "ppt_seccion":
                if not rid:
                    raise DeliveryValidationError("Falta el parámetro 'rid'.")
                data = presentations.build_section_pptx(
                    presentations.load_deck(), rid
                )
                filename = "{}.pptx".format(rid)
            elif tipo == "excel_seccion":
                if not rid:
                    raise DeliveryValidationError("Falta el parámetro 'rid'.")
                data = presentations.build_excel_seccion(rid)
                filename = "{}.xlsx".format(rid)
            elif tipo == "excel_consolidado":
                sections = panel.load_sections() or config.default_sections()
                data = presentations.build_excel_consolidado(
                    {"secciones": sections}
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
        if isinstance(correos, dict):
            try:
                correos = deliveries.validate_correos(correos)
            except Exception as exc:
                return _handle_error(exc)
        else:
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

    @app.get("/api/automation/status")
    @require_editor
    def get_automation_status():
        try:
            result = automation.status()
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, **result})

    @app.post("/api/automation/authorize")
    @require_editor
    def set_automation_authorization():
        payload = request.get_json(silent=True) or {}
        authorized = payload.get("authorized")
        if not isinstance(authorized, bool):
            return _error("'authorized' debe ser verdadero o falso.")
        _, user = _current_role()
        try:
            result = (
                automation.authorize(user=user)
                if authorized
                else automation.revoke(user=user)
            )
        except Exception as exc:
            return _handle_error(exc)
        return jsonify(
            {
                "ok": True,
                "automation": result.get("status"),
                "slides_sync_error": result.get("slides_sync_error"),
            }
        )

    @app.get("/api/status/<rid>")
    @require_editor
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

    @app.get("/api/gate-sources")
    @require_editor
    def gate_sources():
        try:
            payload = panel.list_gate_sources()
        except Exception as exc:
            return _handle_error(exc)
        return jsonify({"ok": True, **payload})

    @app.post("/api/gate-select/<rid>")
    @require_editor
    def gate_select(rid):
        payload = request.get_json(silent=True) or {}
        dataset_name = payload.get("dataset") or payload.get("dataset_gate")
        confirm = bool(payload.get("confirm") or payload.get("execute"))
        _, user = _current_role()
        try:
            if confirm:
                estado = panel.confirm_selection(rid, dataset_name, user=user)
            else:
                estado = panel.select_gate_dataset(rid, dataset_name, user=user)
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
        payload = request.get_json(silent=True) or {}
        force = bool(payload.get("force"))
        try:
            return jsonify(
                {
                    "ok": True,
                    "secciones": panel.reset_all(user=user, force=force),
                }
            )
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
