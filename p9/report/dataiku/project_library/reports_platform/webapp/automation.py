# -*- coding: utf-8 -*-
"""Autorizacion global de la automatizacion del panel de reportes."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .. import config, storage

SCENARIO_AUTOPROCESS_ID = "sc_autoprocess"
SCENARIO_AUTOPROCESS_NAME = "Auto-proceso de reportes"
SCHEDULED_USERS = ("scenario", "scenario_auto")


class AutomationValidationError(ValueError):
    """La configuracion actual no permite autorizar la automatizacion."""

    def __init__(
        self,
        message: str,
        blockers: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        super().__init__(message)
        self.blockers = list(blockers or [])


def _default_config() -> Dict[str, Any]:
    return {
        "version": config.AUTOMATION_VERSION,
        "autorizado": False,
        "autorizado_por": None,
        "autorizado_at": None,
        "updated_by": None,
        "updated_at": None,
    }


def _normalize_config(value: Any) -> Dict[str, Any]:
    item = value if isinstance(value, dict) else {}
    authorized = item.get("autorizado")
    if not isinstance(authorized, bool):
        authorized = False
    return {
        "version": config.AUTOMATION_VERSION,
        "autorizado": authorized,
        "autorizado_por": item.get("autorizado_por"),
        "autorizado_at": item.get("autorizado_at"),
        "updated_by": item.get("updated_by"),
        "updated_at": item.get("updated_at"),
    }


def load_config(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    raw = storage.read_json(folder_obj, config.AUTOMATION_CONFIG_POINTER)
    if raw is None:
        return _default_config()
    return _normalize_config(raw)


def is_authorized(folder=None) -> bool:
    return bool(load_config(folder=folder).get("autorizado"))


def _write_config(data: Dict[str, Any], folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    normalized = _normalize_config(data)
    with storage.LOCK:
        storage.write_json(
            folder_obj, config.AUTOMATION_CONFIG_POINTER, normalized
        )
    return normalized


def record_alert(
    area: str,
    message: str,
    user: Optional[str] = None,
    reason: str = "",
    folder=None,
) -> None:
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(
        folder_obj,
        config.AUTOMATION_ALERTS_PATH,
        "alert",
        area=str(area or ""),
        message=str(message or ""),
        user=user,
        reason=reason,
    )


def _read_events(
    path: str, limit: int = 20, folder=None
) -> List[Dict[str, Any]]:
    folder_obj = storage.get_folder(folder=folder)
    try:
        raw = storage.read_bytes(folder_obj, path).decode("utf-8")
    except Exception:
        return []
    events: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict):
            events.append(item)
    return list(reversed(events[-max(1, int(limit)) :]))


def _item(
    cid: str,
    area: str,
    label: str,
    status: str,
    detail: str = "",
) -> Dict[str, Any]:
    return {
        "id": cid,
        "area": area,
        "label": label,
        "status": status,
        "detail": detail,
    }


def _section_states(folder=None) -> List[Dict[str, Any]]:
    from . import panel

    try:
        return panel.list_states(folder=folder)
    except Exception:
        return []


def _check_sections(folder=None) -> List[Dict[str, Any]]:
    from . import panel

    try:
        states = panel.list_states(folder=folder)
    except Exception as exc:
        return [
            _item(
                "secciones",
                "Secciones",
                "Secciones de reportes",
                "error",
                "No se pudieron leer las secciones: {}".format(exc),
            )
        ]
    active = [item for item in states if item.get("activo", True)]
    if not active:
        return [
            _item(
                "secciones",
                "Secciones",
                "Secciones de reportes",
                "warn",
                "No hay secciones activas.",
            )
        ]
    problems: List[str] = []
    for item in active:
        estado = str(item.get("estado") or "").strip()
        nombre = item.get("nombre") or item.get("seccion_id")
        if estado == "listo":
            continue
        if estado == "pendiente_seleccion":
            problems.append(
                "{}: requiere selección manual de dataset".format(nombre)
            )
        elif estado == "error":
            problems.append(
                "{}: {}".format(
                    nombre,
                    item.get("message") or "error en el procesamiento",
                )
            )
        elif estado == "procesando":
            problems.append("{}: procesando".format(nombre))
        else:
            problems.append(
                "{}: sin datos procesados ({})".format(
                    nombre, estado or "sin_archivo"
                )
            )
    if problems:
        return [
            _item(
                "secciones",
                "Secciones",
                "Secciones de reportes",
                "warn",
                "; ".join(problems),
            )
        ]
    return [
        _item(
            "secciones",
            "Secciones",
            "Secciones de reportes",
            "ok",
            "{} sección(es) activas listas.".format(len(active)),
        )
    ]


def _check_dashboard(folder=None) -> List[Dict[str, Any]]:
    from . import dashboards

    try:
        dashboard = dashboards.load_project_dashboard(folder=folder)
    except Exception as exc:
        return [
            _item(
                "dashboard",
                "Dashboard",
                "Dashboard",
                "error",
                "No se pudo cargar el dashboard: {}".format(exc),
            )
        ]
    if not isinstance(dashboard, dict) or not (dashboard.get("pages") or []):
        return [
            _item(
                "dashboard",
                "Dashboard",
                "Dashboard",
                "warn",
                "El dashboard no tiene páginas configuradas.",
            )
        ]
    try:
        datasets = dashboards.project_dataset_columns(folder=folder)
        dashboards.validate_project_dashboard(dashboard, datasets)
    except Exception as exc:
        return [
            _item(
                "dashboard",
                "Dashboard",
                "Dashboard",
                "error",
                "Dashboard inválido: {}".format(exc),
            )
        ]
    return [
        _item(
            "dashboard",
            "Dashboard",
            "Dashboard",
            "ok",
            "Configuración válida; los datos se leen en vivo.",
        )
    ]


def _check_slides(
    folder=None,
    authorized: bool = False,
    assume_auto: bool = False,
) -> List[Dict[str, Any]]:
    from . import presentations

    items: List[Dict[str, Any]] = []
    deck: Dict[str, Any] = {}
    slides: List[Any] = []
    try:
        deck = presentations.load_slides_deck(folder=folder)
        slides = deck.get("slides") or []
        if not slides:
            items.append(
                _item(
                    "diapositivas",
                    "Diapositivas",
                    "Diapositivas",
                    "warn",
                    "No hay diapositivas configuradas.",
                )
            )
        else:
            presentations.validate_slides_deck(deck, folder=folder)
            items.append(
                _item(
                    "diapositivas",
                    "Diapositivas",
                    "Diapositivas",
                    "ok",
                    "{} diapositiva(s) válidas.".format(len(slides)),
                )
            )
    except Exception as exc:
        items.append(
            _item(
                "diapositivas",
                "Diapositivas",
                "Diapositivas",
                "error",
                "Diapositivas inválidas: {}".format(exc),
            )
        )
        slides = []

    auto = False
    try:
        deck_id = str(deck.get("deck_id") or "main").strip() or "main"
        conf = presentations.slides_deck_config(deck_id, folder=folder)
        auto = bool(conf.get("auto_publicar")) or bool(assume_auto)
    except Exception as exc:
        items.append(
            _item(
                "auto_publicar",
                "Diapositivas",
                "Publicación automática",
                "error",
                "No se pudo leer la configuración: {}".format(exc),
            )
        )
    else:
        if auto:
            items.append(
                _item(
                    "auto_publicar",
                    "Diapositivas",
                    "Publicación automática",
                    "ok",
                    "Publicación automática activa.",
                )
            )
        elif not slides:
            items.append(
                _item(
                    "auto_publicar",
                    "Diapositivas",
                    "Publicación automática",
                    "warn",
                    "Se activará al autorizar la automatización.",
                )
            )
        else:
            items.append(
                _item(
                    "auto_publicar",
                    "Diapositivas",
                    "Publicación automática",
                    "error" if authorized else "warn",
                    "Se activará al autorizar la automatización."
                    if not authorized
                    else "La publicación automática está desactivada.",
                )
            )

    if slides:
        try:
            estado = presentations.load_slides_estado(folder=folder)
            versions = estado.get("versiones_autorizadas") or {}
            if versions and not estado.get("desactualizado"):
                items.append(
                    _item(
                        "diapositivas_version",
                        "Diapositivas",
                        "Presentación autorizada",
                        "ok",
                        "Versiones vigentes: {}.".format(
                            ", ".join(sorted(versions.keys()))
                        ),
                    )
                )
            else:
                items.append(
                    _item(
                        "diapositivas_version",
                        "Diapositivas",
                        "Presentación autorizada",
                        "warn",
                        "Se generará y autorizará automáticamente al "
                        "autorizar o al llegar nuevos datos.",
                    )
                )
        except Exception as exc:
            items.append(
                _item(
                    "diapositivas_version",
                    "Diapositivas",
                    "Presentación autorizada",
                    "warn",
                    "No se pudo verificar la versión: {}".format(exc),
                )
            )
    return items


def _group_uses_ppt(group: Dict[str, Any]) -> bool:
    return any(
        tipo in ("ppt_general", "ppt_tag")
        for tipo in (group.get("adjuntos") or [])
    )


def _check_deliveries(folder=None) -> List[Dict[str, Any]]:
    from . import deliveries, presentations

    try:
        correos = deliveries.load_correos(folder=folder)
        deliveries.validate_correos(correos, folder=folder)
    except Exception as exc:
        return [
            _item(
                "envios",
                "Envíos",
                "Configuración de envíos",
                "error",
                str(exc),
            )
        ]
    items: List[Dict[str, Any]] = []
    groups = correos.get("grupos") or []
    active = [
        group
        for group in groups
        if isinstance(group, dict) and group.get("activo")
    ]
    if not active:
        items.append(
            _item(
                "envios_active",
                "Envíos",
                "Envíos automáticos",
                "warn",
                "No hay grupos activos; no se enviarán correos automáticos.",
            )
        )
        return items

    missing = [
        group.get("nombre") or group.get("id")
        for group in active
        if not (group.get("to") or [])
    ]
    if missing:
        items.append(
            _item(
                "envios_active",
                "Envíos",
                "Grupos activos",
                "error",
                "Grupos activos sin destinatarios: {}".format(
                    ", ".join(str(name) for name in missing)
                ),
            )
        )
    else:
        items.append(
            _item(
                "envios_active",
                "Envíos",
                "Grupos activos",
                "ok",
                "{} grupo(s) activos con destinatarios.".format(len(active)),
            )
        )

    glob = correos.get("global") or {}
    try:
        canal = deliveries.mail_channel_status(
            str(glob.get("canal_correo") or "")
        )
        if canal.get("error"):
            items.append(
                _item(
                    "envios_canal",
                    "Envíos",
                    "Canal de correo",
                    "error",
                    str(canal.get("error")),
                )
            )
        else:
            items.append(
                _item(
                    "envios_canal",
                    "Envíos",
                    "Canal de correo",
                    "ok",
                    "Canal: {}.".format(
                        canal.get("resuelto") or "predeterminado"
                    ),
                )
            )
    except Exception as exc:
        items.append(
            _item(
                "envios_canal",
                "Envíos",
                "Canal de correo",
                "warn",
                "No se pudo verificar el canal: {}".format(exc),
            )
        )

    if any(group.get("link_viewer") for group in active):
        try:
            viewer = deliveries.viewer_url_status()
            if viewer.get("error"):
                items.append(
                    _item(
                        "envios_viewer",
                        "Envíos",
                        "Enlace al visor",
                        "warn",
                        viewer["error"],
                    )
                )
            else:
                items.append(
                    _item(
                        "envios_viewer",
                        "Envíos",
                        "Enlace al visor",
                        "ok",
                        "Enlace configurado.",
                    )
                )
        except Exception as exc:
            items.append(
                _item(
                    "envios_viewer",
                    "Envíos",
                    "Enlace al visor",
                    "warn",
                    "No se pudo verificar el enlace: {}".format(exc),
                )
            )

    ppt_groups = [group for group in active if _group_uses_ppt(group)]
    if ppt_groups:
        try:
            deck = presentations.load_slides_deck(folder=folder)
            state_slides = deck.get("slides") or []
            estado = presentations.load_slides_estado(folder=folder)
            versions = estado.get("versiones_autorizadas") or {}
            if not state_slides:
                items.append(
                    _item(
                        "envios_ppt",
                        "Envíos",
                        "Presentación para envíos",
                        "warn",
                        "Hay grupos activos con PPT pero no hay "
                        "diapositivas configuradas.",
                    )
                )
            elif versions and not estado.get("desactualizado"):
                items.append(
                    _item(
                        "envios_ppt",
                        "Envíos",
                        "Presentación para envíos",
                        "ok",
                        "Hay versiones autorizadas vigentes para los grupos con PPT.",
                    )
                )
            else:
                items.append(
                    _item(
                        "envios_ppt",
                        "Envíos",
                        "Presentación para envíos",
                        "warn",
                        "Hay grupos activos con PPT; la presentación se "
                        "renovará automáticamente.",
                    )
                )
        except Exception as exc:
            items.append(
                _item(
                    "envios_ppt",
                    "Envíos",
                    "Presentación para envíos",
                    "warn",
                    "No se pudo verificar la presentación: {}".format(exc),
                )
            )
    return items


def _scenario_specs() -> List[tuple]:
    from . import deliveries

    specs: List[tuple] = []
    for item in deliveries.SCENARIOS:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        specs.append(
            (str(item["id"]), item.get("nombre") or str(item["id"]))
        )
    specs.append((SCENARIO_AUTOPROCESS_ID, SCENARIO_AUTOPROCESS_NAME))
    return specs


def scenario_status(folder=None) -> Dict[str, Any]:
    specs = _scenario_specs()
    try:
        import dataiku  # type: ignore

        project = dataiku.api_client().get_default_project()
    except Exception as exc:
        return {
            "available": False,
            "error": str(exc),
            "items": [
                {
                    "id": sid,
                    "nombre": nombre,
                    "active": None,
                    "triggers": None,
                    "active_triggers": None,
                    "error": "no disponible",
                }
                for sid, nombre in specs
            ],
        }
    from . import deliveries

    items: List[Dict[str, Any]] = []
    for sid, nombre in specs:
        entry: Dict[str, Any] = {
            "id": sid,
            "project_id": None,
            "nombre": nombre,
            "active": None,
            "triggers": None,
            "active_triggers": None,
            "error": None,
        }
        actual_id, scenario = deliveries.resolve_project_scenario(project, sid)
        entry["project_id"] = actual_id or None
        if scenario is None:
            entry["error"] = "no se encontró el scenario '{}'".format(sid)
            items.append(entry)
            continue
        try:
            settings = scenario.get_settings()
            active = getattr(settings, "active", None)
            entry["active"] = active if isinstance(active, bool) else None
            raw = getattr(settings, "raw_triggers", None)
            if isinstance(raw, list):
                entry["triggers"] = len(raw)
                entry["active_triggers"] = sum(
                    1
                    for trigger in raw
                    if isinstance(trigger, dict)
                    and trigger.get("active", True)
                )
        except Exception as exc:
            entry["error"] = str(exc)
        items.append(entry)
    return {"available": True, "error": None, "items": items}


def _check_scenarios(scenarios: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not scenarios.get("available"):
        return [
            _item(
                "scenarios_dss",
                "Scenarios DSS",
                "Scenarios de Dataiku",
                "warn",
                "No se pudo verificar en Dataiku: {}".format(
                    scenarios.get("error") or "sin acceso"
                ),
            )
        ]
    items = scenarios.get("items") or []
    problems: List[str] = []
    for entry in items:
        nombre = entry.get("nombre") or entry.get("id")
        if entry.get("error"):
            problems.append("{}: {}".format(nombre, entry["error"]))
        elif entry.get("active") is False:
            problems.append("{}: inactivo".format(nombre))
        elif not entry.get("active_triggers"):
            problems.append("{}: sin trigger activo".format(nombre))
    if problems:
        return [
            _item(
                "scenarios_dss",
                "Scenarios DSS",
                "Scenarios de Dataiku",
                "warn",
                "; ".join(problems),
            )
        ]
    return [
        _item(
            "scenarios_dss",
            "Scenarios DSS",
            "Scenarios de Dataiku",
            "ok",
            "{} scenario(s) activos con trigger.".format(len(items)),
        )
    ]


def _build_checks(
    folder=None,
    authorized: bool = False,
    assume_auto: bool = False,
    scenarios: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    if scenarios is None:
        scenarios = scenario_status(folder=folder)
    checks: List[Dict[str, Any]] = []
    checks.extend(_check_sections(folder))
    checks.extend(_check_dashboard(folder))
    checks.extend(
        _check_slides(
            folder=folder,
            authorized=authorized,
            assume_auto=assume_auto,
        )
    )
    checks.extend(_check_deliveries(folder))
    checks.extend(_check_scenarios(scenarios))
    return checks


def _build_alerts(folder=None) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    try:
        from . import deliveries

        for item in _section_states(folder=folder):
            if not item.get("activo", True):
                continue
            estado = str(item.get("estado") or "")
            nombre = item.get("nombre") or item.get("seccion_id")
            if estado == "error":
                alerts.append(
                    {
                        "ts": item.get("updated_at") or "",
                        "area": "secciones",
                        "message": "{}: {}".format(
                            nombre,
                            item.get("message")
                            or "error en el procesamiento",
                        ),
                    }
                )
            elif estado == "pendiente_seleccion":
                alerts.append(
                    {
                        "ts": item.get("updated_at") or "",
                        "area": "secciones",
                        "message": "{}: requiere selección manual de "
                        "dataset".format(nombre),
                    }
                )
        for event in deliveries.recent_activity(folder=folder, limit=20):
            ev = str(event.get("event") or "")
            detail = str(event.get("detail") or "")
            if ev == "send_error" or (
                ev == "skip"
                and detail in ("sin_adjuntos", "excede_tamano", "sin_destinatarios")
            ):
                alerts.append(
                    {
                        "ts": event.get("ts") or "",
                        "area": "envios",
                        "message": "{}: {} {}".format(
                            event.get("grupo") or "envío", ev, detail
                        ).strip(),
                    }
                )
        for event in _read_events(
            config.AUTOMATION_ALERTS_PATH, limit=20, folder=folder
        ):
            alerts.append(
                {
                    "ts": event.get("ts") or "",
                    "area": event.get("area") or "automatizacion",
                    "message": event.get("message") or "",
                }
            )
    except Exception:
        pass
    alerts.sort(key=lambda item: str(item.get("ts") or ""), reverse=True)
    return alerts[:10]


def status(folder=None) -> Dict[str, Any]:
    cfg = load_config(folder=folder)
    authorized = bool(cfg.get("autorizado"))
    scenarios = scenario_status(folder=folder)
    checks = _build_checks(
        folder=folder, authorized=authorized, scenarios=scenarios
    )
    errors = [item for item in checks if item.get("status") == "error"]
    if not authorized:
        state = "no_autorizada"
    elif errors:
        state = "requiere_atencion"
    else:
        state = "autorizada"
    return {
        "state": state,
        "autorizado": authorized,
        "autorizado_por": cfg.get("autorizado_por"),
        "autorizado_at": cfg.get("autorizado_at"),
        "updated_by": cfg.get("updated_by"),
        "updated_at": cfg.get("updated_at"),
        "checks": checks,
        "alerts": _build_alerts(folder=folder),
        "scenarios": scenarios,
    }


def authorize(
    user: Optional[str] = None, folder=None
) -> Dict[str, Any]:
    scenarios = scenario_status(folder=folder)
    checks = _build_checks(
        folder=folder,
        authorized=True,
        assume_auto=True,
        scenarios=scenarios,
    )
    blockers = [item for item in checks if item.get("status") == "error"]
    if blockers:
        detail = "; ".join(
            str(item.get("detail") or item.get("label")) for item in blockers
        )
        raise AutomationValidationError(
            "No se puede autorizar la automatización: {}".format(detail),
            blockers,
        )
    stamp = storage.now()
    _write_config(
        {
            "version": config.AUTOMATION_VERSION,
            "autorizado": True,
            "autorizado_por": user,
            "autorizado_at": stamp,
            "updated_by": user,
            "updated_at": stamp,
        },
        folder=folder,
    )
    sync_error = None
    try:
        from . import presentations

        deck_id = presentations.current_slides_deck_id(folder=folder)
        presentations.save_slides_deck_config(
            deck_id, {"auto_publicar": True}, user=user, folder=folder
        )
        presentations.sync_slides_if_auto(
            user=str(user or "auto"),
            reason="automation_authorize",
            folder=folder,
        )
    except Exception as exc:
        sync_error = str(exc)
        record_alert(
            "diapositivas",
            "No se pudo publicar automáticamente la presentación: {}".format(
                sync_error
            ),
            user=user,
            reason="automation_authorize",
            folder=folder,
        )
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(
        folder_obj,
        config.AUTOMATION_AUDIT_PATH,
        "automation_authorize",
        user=user,
        detail="auto_publicar=true",
    )
    return {"status": status(folder=folder), "slides_sync_error": sync_error}


def revoke(user: Optional[str] = None, folder=None) -> Dict[str, Any]:
    stamp = storage.now()
    _write_config(
        {
            "version": config.AUTOMATION_VERSION,
            "autorizado": False,
            "autorizado_por": None,
            "autorizado_at": None,
            "updated_by": user,
            "updated_at": stamp,
        },
        folder=folder,
    )
    try:
        from . import presentations

        deck_id = presentations.current_slides_deck_id(folder=folder)
        presentations.save_slides_deck_config(
            deck_id, {"auto_publicar": False}, user=user, folder=folder
        )
    except Exception:
        pass
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(
        folder_obj,
        config.AUTOMATION_AUDIT_PATH,
        "automation_revoke",
        user=user,
        detail="auto_publicar=false",
    )
    return {"status": status(folder=folder), "slides_sync_error": None}
