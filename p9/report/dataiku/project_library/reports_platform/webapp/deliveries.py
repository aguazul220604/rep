# -*- coding: utf-8 -*-
"""Configuracion de envios: correos.json, destinatarios y despacho por correo."""

from __future__ import annotations

import json
import os
import re
from html import escape
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from .. import config, storage
from . import presentations

AUDIT_PATH = "/envios/audit.jsonl"
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
CORREOS_VERSION = 4
GENERAL_AUDIENCE = "general"

SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "sc_excel",
        "nombre": "Excel (lun/jue)",
        "adjuntos": ["excel_consolidado", "excel_seccion"],
    },
    {
        "id": "sc_ppt_banamex",
        "nombre": "PPT Banamex (3x semana)",
        "adjuntos": ["ppt_tag"],
    },
    {
        "id": "sc_ppt_citi_info",
        "nombre": "PPT Citi Info (semanal)",
        "adjuntos": ["ppt_tag"],
    },
    {
        "id": "sc_ppt_citi_directores",
        "nombre": "PPT Citi Directores (quincenal)",
        "adjuntos": ["ppt_general"],
    },
]
SCENARIO_IDS = {item["id"] for item in SCENARIOS}

ARTIFACT_LABELS = {
    "ppt_general": "PPT general",
    "ppt_tag": "PPT por audiencia",
    "excel_seccion": "Excel por reporte",
    "excel_consolidado": "Excel consolidado",
}
LEGACY_ARTIFACT_LABELS = {
    "ppt_consolidado": "PPT consolidado (legacy)",
    "ppt_seccion": "PPT por sección (legacy)",
}
ARTIFACTS = set(ARTIFACT_LABELS) | set(LEGACY_ARTIFACT_LABELS)

MIME_TYPES = {
    ".pptx": (
        "application/vnd.openxmlformats-officedocument."
        "presentationml.presentation"
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    ),
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DEFAULT_CHANNEL = "mail-reportes"
MAIL_CHANNEL_ENV = "REPORTES_MAIL_CHANNEL_ID"
DEFAULT_SUBJECT = "Reporte de Incidentes"


class DeliveryValidationError(ValueError):
    """La configuracion de envios o un grupo no es valida."""


class MailDeliveryError(RuntimeError):
    """No se pudo despachar el correo mediante el canal de DSS."""


def correos_path() -> str:
    return config.CORREOS_POINTER


def list_scenarios() -> List[Dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "nombre": item["nombre"],
            "adjuntos": list(item["adjuntos"]),
        }
        for item in SCENARIOS
    ]


def _scenario_id_of(item: Any) -> str:
    if isinstance(item, dict):
        return _text(item.get("id") or item.get("name"))
    return _text(getattr(item, "id", "") or getattr(item, "name", ""))


def _list_project_scenario_ids(project) -> List[str]:
    lister = getattr(project, "list_scenarios", None)
    if not callable(lister):
        return []
    try:
        items = lister(as_type="listitems")
    except TypeError:
        try:
            items = lister()
        except Exception:
            return []
    except Exception:
        return []
    ids: List[str] = []
    for item in items or []:
        scenario_id = _scenario_id_of(item)
        if scenario_id and scenario_id not in ids:
            ids.append(scenario_id)
    return ids


def resolve_project_scenario(project, scenario_id: Any):
    expected = _text(scenario_id)
    if not expected or project is None:
        return "", None
    ids = _list_project_scenario_ids(project)
    lookup = {}
    for item in ids:
        lookup.setdefault(item.lower(), item)
    candidates: List[str] = []
    actual = lookup.get(expected.lower())
    if actual:
        candidates.append(actual)
    for candidate in (expected, expected.upper()):
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    for candidate in candidates:
        try:
            scenario = project.get_scenario(candidate)
        except Exception:
            continue
        resolved = _scenario_id_of(scenario) or candidate
        return resolved, scenario
    return "", None


def _canonical_scenario_id(value: Any) -> str:
    raw = _text(value)
    if not raw:
        return ""
    low = raw.lower()
    for item in SCENARIOS:
        if str(item["id"]).lower() == low:
            return str(item["id"])
    return raw


def artifact_labels() -> Dict[str, str]:
    return dict(ARTIFACT_LABELS)


def _sections_meta(folder=None) -> List[Dict[str, Any]]:
    try:
        from . import panel

        sections = panel.load_sections(folder=folder)
    except Exception:
        sections = []
    if not sections:
        sections = config.default_sections()
    return [item for item in sections if isinstance(item, dict)]


def _section_ids(folder=None) -> List[str]:
    return [
        str(item.get("seccion_id"))
        for item in _sections_meta(folder=folder)
        if item.get("seccion_id")
    ]


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "si", "sí", "yes", "on")
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_emails(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,;\n]+", value)
    elif isinstance(value, (list, tuple, set)):
        parts = []
        for item in value:
            parts.extend(_as_emails(item))
    else:
        parts = [str(value)]
    return [part.strip() for part in parts if part and part.strip()]


def _as_artifacts(value: Any) -> List[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = []
    result: List[str] = []
    for item in items:
        name = str(item)
        if name == "ppt_consolidado":
            name = "ppt_general"
        elif name == "ppt_seccion":
            name = "ppt_tag"
        if name in ARTIFACTS and name not in result:
            result.append(name)
    return result


def viewer_url_status() -> Dict[str, str]:
    url = _text(getattr(config, "VIEWER_URL", ""))
    if not url:
        return {
            "url": "",
            "error": "El enlace al visor no está configurado en el backend (VIEWER_URL).",
        }
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {
            "url": "",
            "error": "VIEWER_URL debe ser una URL absoluta http(s) válida.",
        }
    return {"url": url, "error": ""}


def _default_global() -> Dict[str, Any]:
    return {
        "remitente": "",
        "canal_correo": "",
        "updated_by": None,
        "updated_at": None,
    }


def _default_group(index: int, scenario: str, nombre: str, adjuntos: List[str]):
    return {
        "id": "g_{}".format(scenario),
        "scenario": scenario,
        "audiencia": GENERAL_AUDIENCE,
        "seccion_id": "consolidado",
        "nombre": nombre,
        "to": [],
        "cc": [],
        "adjuntos": adjuntos,
        "link_viewer": True,
        "asunto": DEFAULT_SUBJECT,
        "cuerpo": "",
        "activo": False,
        "updated_by": None,
        "updated_at": None,
    }


def default_correos(folder=None) -> Dict[str, Any]:
    return {
        "version": CORREOS_VERSION,
        "global": _default_global(),
        "grupos": [
            _default_group(0, "sc_excel", "Excel consolidado", ["excel_consolidado"]),
            _default_group(1, "sc_ppt_banamex", "PPT Banamex", ["ppt_tag"]),
            _default_group(2, "sc_ppt_citi_info", "PPT Citi Info", ["ppt_tag"]),
            _default_group(
                3, "sc_ppt_citi_directores", "PPT Citi Directores", ["ppt_general"]
            ),
        ],
    }


def _normalize_global(raw: Any) -> Dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    normalized = _default_global()
    normalized["remitente"] = _text(source.get("remitente"))
    normalized["canal_correo"] = _text(source.get("canal_correo"))
    normalized["updated_by"] = source.get("updated_by")
    normalized["updated_at"] = source.get("updated_at")
    return normalized


def _normalize_group(
    raw: Any, index: int, section_ids: List[str], used_ids: set
) -> Dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    scenario = _canonical_scenario_id(
        _text(source.get("scenario"), SCENARIOS[0]["id"])
    ) or SCENARIOS[0]["id"]
    seccion = _text(source.get("seccion_id"), "consolidado")
    if seccion != "consolidado" and seccion not in section_ids:
        seccion = "consolidado"
    raw_adjuntos = source.get("adjuntos")
    raw_list = (
        [raw_adjuntos]
        if isinstance(raw_adjuntos, str)
        else list(raw_adjuntos or [])
    )
    legacy_ppt_seccion = any(str(item) == "ppt_seccion" for item in raw_list)
    audiencia = _text(source.get("audiencia"), "general") or "general"
    if legacy_ppt_seccion and audiencia == "general" and seccion != "consolidado":
        audiencia = seccion
    adjuntos = _as_artifacts(raw_adjuntos)
    group_id = _text(source.get("id")) or "g{}".format(index + 1)
    base_id = group_id
    suffix = 2
    while group_id in used_ids:
        group_id = "{}_{}".format(base_id, suffix)
        suffix += 1
    used_ids.add(group_id)
    return {
        "id": group_id,
        "scenario": scenario,
        "audiencia": audiencia[:60],
        "seccion_id": seccion,
        "nombre": _text(source.get("nombre"), group_id),
        "to": _as_emails(source.get("to")),
        "cc": _as_emails(source.get("cc")),
        "adjuntos": adjuntos,
        "link_viewer": _as_bool(source.get("link_viewer"), True),
        "asunto": _text(source.get("asunto"), DEFAULT_SUBJECT),
        "cuerpo": _text(source.get("cuerpo")),
        "activo": _as_bool(source.get("activo"), False),
        "updated_by": source.get("updated_by"),
        "updated_at": source.get("updated_at"),
    }


def _legacy_audiencias_contacts(raw: Any) -> Dict[str, Dict[str, List[str]]]:
    source = raw if isinstance(raw, dict) else {}
    result: Dict[str, Dict[str, List[str]]] = {}
    for key, value in source.items():
        tag = _text(key)[:60]
        if not tag:
            continue
        item = value if isinstance(value, dict) else {}
        result[tag] = {
            "to": _as_emails(item.get("to")),
            "cc": _as_emails(item.get("cc")),
        }
    return result


def _migrate_audiencia_contacts(
    groups: List[Dict[str, Any]], audiencias: Dict[str, Dict[str, List[str]]]
) -> None:
    if not audiencias:
        return
    for group in groups:
        tag = _text(group.get("audiencia"), GENERAL_AUDIENCE) or GENERAL_AUDIENCE
        inherited = audiencias.get(tag) or {}
        if not group.get("to"):
            group["to"] = list(inherited.get("to") or [])
        if not group.get("cc"):
            group["cc"] = list(inherited.get("cc") or [])


def normalize_correos(payload: Any, folder=None) -> Dict[str, Any]:
    source = payload if isinstance(payload, dict) else {}
    section_ids = _section_ids(folder=folder)
    used_ids: set = set()
    raw_groups = source.get("grupos")
    if not isinstance(raw_groups, list):
        raw_groups = []
    grupos = [
        _normalize_group(item, index, section_ids, used_ids)
        for index, item in enumerate(raw_groups)
    ]
    _migrate_audiencia_contacts(
        grupos, _legacy_audiencias_contacts(source.get("audiencias"))
    )
    return {
        "version": CORREOS_VERSION,
        "global": _normalize_global(source.get("global")),
        "grupos": grupos,
    }


def _catalog_audiencias(folder=None) -> List[str]:
    result: List[str] = []

    def add_tag(value: Any) -> None:
        tag = _text(value)[:60]
        if tag and tag not in result:
            result.append(tag)

    try:
        from . import dashboards

        dashboard = dashboards.load_project_dashboard(folder=folder)
    except Exception:
        dashboard = {}
    raw = dashboard.get("audiencias") if isinstance(dashboard, dict) else []
    for item in raw or []:
        add_tag(item)
    try:
        deck = presentations.load_slides_deck(folder=folder)
        for tag in presentations.slides_tags(deck, folder=folder):
            add_tag(tag)
    except Exception:
        pass
    try:
        estado = presentations.load_slides_estado(folder=folder)
        versions = estado.get("versiones_autorizadas") or {}
    except Exception:
        versions = {}
    if isinstance(versions, dict):
        for tag in versions.keys():
            if _text(tag) != GENERAL_AUDIENCE:
                add_tag(tag)
    return result


def _validate_emails(label: str, values: List[str]) -> None:
    invalid = [value for value in values if not EMAIL_RE.match(value)]
    if invalid:
        raise DeliveryValidationError(
            "Correo inválido en {}: {}".format(label, ", ".join(invalid))
        )


def validate_correos(payload: Any, folder=None) -> Dict[str, Any]:
    data = normalize_correos(payload, folder=folder)
    glob = data["global"]
    _validate_emails("global.remitente", _as_emails(glob.get("remitente")))
    allowed = set(_catalog_audiencias(folder=folder))
    allowed.add(GENERAL_AUDIENCE)
    groups = data.get("grupos") or []
    for group in groups:
        label = group.get("nombre") or group.get("id")
        if group.get("scenario") not in SCENARIO_IDS:
            raise DeliveryValidationError(
                "Scenario desconocido en '{}': {}".format(
                    label, group.get("scenario")
                )
            )
        audiencia = group.get("audiencia") or GENERAL_AUDIENCE
        if audiencia not in allowed:
            raise DeliveryValidationError(
                "Audiencia desconocida en '{}': {}".format(label, audiencia)
            )
        if not group.get("adjuntos"):
            raise DeliveryValidationError(
                "El grupo '{}' no tiene adjuntos configurados.".format(label)
            )
        if "excel_seccion" in group.get("adjuntos") and (
            not group.get("seccion_id")
            or group.get("seccion_id") == "consolidado"
        ):
            raise DeliveryValidationError(
                "El grupo '{}' requiere un reporte para Excel por reporte.".format(
                    label
                )
            )
        _validate_emails("{}:to".format(label), group.get("to") or [])
        _validate_emails("{}:cc".format(label), group.get("cc") or [])
    return data


def load_correos(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    with storage.LOCK:
        raw = storage.read_json(folder_obj, correos_path())
        if raw is None:
            raw = default_correos(folder=folder)
            storage.write_json(folder_obj, correos_path(), raw)
            return normalize_correos(raw, folder=folder)
        data = normalize_correos(raw, folder=folder)
        legacy = (
            not isinstance(raw, dict)
            or raw.get("version") != CORREOS_VERSION
            or "audiencias" in raw
        )
        if legacy:
            storage.write_json(folder_obj, correos_path(), data)
            previous = (
                raw.get("version") if isinstance(raw, dict) else "?"
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "migrate_correos",
                detail="v{}->v{}".format(previous, CORREOS_VERSION),
            )
        return data


def save_correos(
    payload: Any, user: Optional[str] = None, folder=None
) -> Dict[str, Any]:
    data = validate_correos(payload, folder=folder)
    stamp = storage.now()
    data["global"]["updated_by"] = user
    data["global"]["updated_at"] = stamp
    for group in data.get("grupos") or []:
        group["updated_by"] = user
        group["updated_at"] = stamp
    folder_obj = storage.get_folder(folder=folder)
    with storage.LOCK:
        storage.write_json(folder_obj, correos_path(), data)
    storage.append_audit(folder_obj, AUDIT_PATH, "save_correos", user=user)
    return data


def audience_usage(tag: str, folder=None) -> Dict[str, Any]:
    target = _text(tag)[:60]
    if not target:
        return {"grupos": []}
    data = load_correos(folder=folder)
    groups = [
        group.get("nombre") or group.get("id")
        for group in data.get("grupos") or []
        if (group.get("audiencia") or GENERAL_AUDIENCE) == target
    ]
    return {"grupos": groups}


def recent_activity(folder=None, limit: int = 20) -> List[Dict[str, Any]]:
    folder_obj = storage.get_folder(folder=folder)
    try:
        raw = storage.read_bytes(folder_obj, AUDIT_PATH).decode("utf-8")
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


def _select_groups(
    data: Dict[str, Any], scenario: Optional[str], grupo_id: Optional[str]
) -> List[Dict[str, Any]]:
    groups = [
        group
        for group in data.get("grupos") or []
        if isinstance(group, dict) and group.get("activo")
    ]
    if scenario:
        target = _text(scenario).lower()
        groups = [
            group
            for group in groups
            if _text(group.get("scenario")).lower() == target
        ]
    if grupo_id:
        groups = [group for group in groups if group.get("id") == grupo_id]
    return groups


def _destinations(group: Dict[str, Any]) -> Dict[str, List[str]]:
    return {
        "to": _as_emails(group.get("to")),
        "cc": _as_emails(group.get("cc")),
    }


def _mimetype(filename: str) -> str:
    extension = os.path.splitext(filename)[1].lower()
    return MIME_TYPES.get(extension, "application/octet-stream")


def _group_uses_ppt(group: Dict[str, Any]) -> bool:
    return any(
        tipo in ("ppt_general", "ppt_tag")
        for tipo in (group.get("adjuntos") or [])
    )


def _authorized_slides(folder=None) -> Dict[str, str]:
    estado = presentations.load_slides_estado(folder=folder)
    if estado.get("desactualizado"):
        raise DeliveryValidationError(
            "La presentación está desactualizada. Regenérala y autorízala."
        )
    versions = estado.get("versiones_autorizadas") or {}
    if not isinstance(versions, dict) or not versions:
        raise DeliveryValidationError(
            "No hay versiones autorizadas de la presentación."
        )
    return versions


def _artifact_bytes(
    tipo: str,
    rid: Optional[str],
    folder=None,
    deck: Optional[Dict[str, Any]] = None,
    audiencia: Optional[str] = None,
):
    if tipo == "ppt_general":
        versions = _authorized_slides(folder=folder)
        name = versions.get("general")
        if not name:
            raise DeliveryValidationError(
                "No hay un PPT general autorizado para enviar."
            )
        return presentations.read_slides_version(name, folder=folder), name
    if tipo == "ppt_tag":
        tag = _text(audiencia, "general") or "general"
        if tag == "general":
            versions = _authorized_slides(folder=folder)
            name = versions.get("general")
            if not name:
                raise DeliveryValidationError(
                    "No hay un PPT general autorizado para enviar."
                )
            return presentations.read_slides_version(name, folder=folder), name
        versions = _authorized_slides(folder=folder)
        name = versions.get(tag)
        if not name:
            raise DeliveryValidationError(
                "No hay un PPT autorizado para la audiencia '{}'.".format(tag)
            )
        return presentations.read_slides_version(name, folder=folder), name
    if tipo == "ppt_consolidado":
        estado = presentations.load_estado(folder=folder)
        version = estado.get("version_autorizada")
        if not version:
            raise DeliveryValidationError(
                "No hay una versión de PPT autorizada para enviar."
            )
        name = os.path.basename(version)
        return presentations.read_version(version, folder=folder), name
    if tipo == "ppt_seccion":
        if not rid or rid == "consolidado":
            raise DeliveryValidationError(
                "El PPT por sección requiere una sección válida."
            )
        estado = presentations.load_estado(folder=folder)
        if not estado.get("version_autorizada"):
            raise DeliveryValidationError(
                "No hay una versión de PPT autorizada para enviar."
            )
        current = deck if deck is not None else presentations.load_deck(folder=folder)
        return (
            presentations.build_section_pptx(current, rid, folder=folder),
            "{}.pptx".format(rid),
        )
    if tipo == "excel_seccion":
        if not rid or rid == "consolidado":
            raise DeliveryValidationError(
                "El Excel por sección requiere una sección válida."
            )
        return (
            presentations.build_excel_seccion(rid, folder=folder),
            "{}.xlsx".format(rid),
        )
    if tipo == "excel_consolidado":
        from . import panel

        try:
            sections = panel.load_sections(folder=folder)
        except Exception:
            sections = []
        if not sections:
            sections = config.default_sections()
        return (
            presentations.build_excel_consolidado(
                {"secciones": sections}, folder=folder
            ),
            "reportes_consolidado.xlsx",
        )
    raise DeliveryValidationError("Artefacto desconocido: {}".format(tipo))


def _body(viewer_url: str, group: Dict[str, Any], attachments: List[str]) -> str:
    greeting = group.get("nombre") or DEFAULT_SUBJECT
    parts = [
        "<p>{}</p>".format(escape(str(greeting))),
    ]
    cuerpo = _text(group.get("cuerpo"))
    if cuerpo:
        escaped = escape(cuerpo).replace("\r\n", "\n").replace("\n", "<br>")
        parts.append("<p>{}</p>".format(escaped))
    parts.extend(
        [
            "<p>Se adjunta la siguiente información:</p>",
            "<ul>{}</ul>".format(
                "".join(
                    "<li>{}</li>".format(escape(name)) for name in attachments
                )
            ),
        ]
    )
    if group.get("link_viewer") and viewer_url:
        parts.append(
            '<p><a href="{0}">Ver el reporte en el panel</a></p>'.format(
                escape(str(viewer_url), quote=True)
            )
        )
    return "<html><body>{}</body></html>".format("".join(parts))


def _channel_id(item: Any) -> str:
    if isinstance(item, dict):
        return _text(item.get("id"))
    return _text(getattr(item, "id", ""))


def list_mail_channels(client=None) -> Optional[List[str]]:
    try:
        if client is None:
            import dataiku  # type: ignore

            client = dataiku.api_client()
    except Exception:
        return None
    if not hasattr(client, "list_messaging_channels"):
        return None
    try:
        try:
            items = client.list_messaging_channels(
                channel_family="mail", as_type="listitems"
            )
        except TypeError:
            items = client.list_messaging_channels(channel_family="mail")
    except Exception:
        return None
    ids: List[str] = []
    for item in items or []:
        channel_id = _channel_id(item)
        if channel_id and channel_id not in ids:
            ids.append(channel_id)
    return sorted(ids)


def mail_channel_status(seleccionado: str = "", client=None) -> Dict[str, Any]:
    override = _text(os.environ.get(MAIL_CHANNEL_ENV))
    canales = list_mail_channels(client)
    resuelto = ""
    error = ""
    seleccion = _text(seleccionado)
    if override:
        resuelto = override
    elif canales is None:
        resuelto = seleccion or DEFAULT_CHANNEL
    elif not canales:
        error = "No hay canal de correo mail configurado en DSS."
    elif len(canales) == 1:
        resuelto = canales[0]
    elif seleccion in canales:
        resuelto = seleccion
    else:
        error = "Selecciona un canal de correo DSS (hay varios disponibles)."
    return {
        "canales": canales,
        "override": override,
        "resuelto": resuelto,
        "error": error,
    }


def resolve_mail_channel_id(client, seleccionado: str = "") -> str:
    status = mail_channel_status(seleccionado, client=client)
    if status["error"]:
        if status["canales"] == []:
            raise MailDeliveryError(status["error"])
        raise MailDeliveryError(
            "{} Canales disponibles: {}.".format(
                status["error"], ", ".join(status["canales"] or [])
            )
        )
    return status["resuelto"] or DEFAULT_CHANNEL


def _default_mailer(message: Dict[str, Any]) -> None:
    try:
        import dataiku  # type: ignore
    except ImportError as exc:
        raise MailDeliveryError(
            "Dataiku no está disponible para enviar correos."
        ) from exc

    client = dataiku.api_client()
    project_key = message.get("project_key")
    if not project_key:
        try:
            project_key = client.get_default_project().project_key
        except Exception:
            project_key = os.environ.get("PROJECT_KEY") or ""
    canal = resolve_mail_channel_id(client, message.get("canal_correo") or "")
    attachments = message.get("attachments") or None

    if hasattr(client, "get_messaging_channel"):
        channel = client.get_messaging_channel(canal)
        channel.send(
            project_key=project_key,
            to=message.get("to") or [],
            subject=message.get("asunto") or DEFAULT_SUBJECT,
            body=message.get("body") or "",
            attachments=attachments,
            plain_text=False,
            sender=message.get("remitente") or None,
            cc=message.get("cc") or None,
        )
        return

    from dataiku.core.message_sender import MessageSender  # type: ignore

    sender = MessageSender(
        channel_id=canal, type="mail-scenario", configuration={}
    )
    sender.send(
        message=message.get("body") or "",
        subject=message.get("asunto") or DEFAULT_SUBJECT,
        recipient=",".join(message.get("to") or []),
        sendAsHTML=True,
        attachments=attachments,
    )


def _project_key() -> str:
    key = os.environ.get("PROJECT_KEY")
    if key:
        return key
    try:
        import dataiku  # type: ignore

        return dataiku.api_client().get_default_project().project_key
    except Exception:
        return ""


def send(
    payload: Optional[Dict[str, Any]] = None,
    scenario: Optional[str] = None,
    grupo_id: Optional[str] = None,
    user: Optional[str] = None,
    folder=None,
    mailer: Optional[Callable[[Dict[str, Any]], None]] = None,
    automatic: bool = False,
) -> Dict[str, Any]:
    data = (
        normalize_correos(payload, folder=folder)
        if payload is not None
        else load_correos(folder=folder)
    )
    glob = data.get("global") or {}
    viewer_url = viewer_url_status()["url"]
    groups = _select_groups(data, scenario, grupo_id)
    folder_obj = storage.get_folder(folder=folder)
    scheduled = bool(automatic) or str(user or "") in (
        "scenario",
        "scenario_auto",
    )
    if scenario and scheduled:
        from . import automation

        if not automation.is_authorized(folder=folder):
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "skip",
                user=user,
                detail="automatizacion_no_autorizada",
                scenario=scenario,
            )
            return {
                "ok": True,
                "results": [],
                "message": "automatizacion_no_autorizada",
            }
    if not groups:
        storage.append_audit(
            folder_obj,
            AUDIT_PATH,
            "skip",
            user=user,
            detail="sin_destinatarios",
            scenario=scenario,
        )
        return {
            "ok": True,
            "results": [],
            "message": "sin_destinatarios",
        }

    sync_error = None
    if any(_group_uses_ppt(group) for group in groups):
        try:
            presentations.sync_slides_if_auto(
                user=user or "scenario_auto",
                reason="send",
                folder=folder,
            )
        except Exception as exc:  # noqa: BLE001
            sync_error = str(exc)
    deck = None
    results: List[Dict[str, Any]] = []
    for group in groups:
        label = group.get("nombre") or group.get("id")
        destinations = _destinations(group)
        if not destinations["to"]:
            results.append(
                {"grupo": label, "status": "sin_destinatarios"}
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "skip",
                user=user,
                detail="sin_destinatarios",
                grupo=label,
            )
            continue
        if sync_error and _group_uses_ppt(group):
            motivo = "No se pudo preparar la presentación automática: {}".format(
                sync_error
            )
            results.append(
                {
                    "grupo": label,
                    "status": "error",
                    "motivo": motivo,
                    "omitidos": [{"tipo": "ppt", "motivo": motivo}],
                    "audiencia": group.get("audiencia"),
                }
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "send_error",
                user=user,
                grupo=label,
                detail=motivo,
            )
            continue

        attachments: List[List[Any]] = []
        omitted: List[Dict[str, str]] = []
        for tipo in group.get("adjuntos") or []:
            try:
                content, name = _artifact_bytes(
                    tipo,
                    group.get("seccion_id"),
                    folder=folder,
                    deck=deck,
                    audiencia=group.get("audiencia"),
                )
            except Exception as exc:  # noqa: BLE001
                omitted.append({"tipo": tipo, "motivo": str(exc)})
                continue
            attachments.append([name, content, _mimetype(name)])

        if omitted:
            results.append(
                {
                    "grupo": label,
                    "status": "error",
                    "motivo": "No se pudieron construir todos los adjuntos.",
                    "omitidos": omitted,
                    "audiencia": group.get("audiencia"),
                }
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "send_error",
                user=user,
                grupo=label,
                detail="adjuntos_incompletos",
            )
            continue

        if not attachments:
            results.append(
                {
                    "grupo": label,
                    "status": "sin_adjuntos",
                    "omitidos": omitted,
                }
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "skip",
                user=user,
                detail="sin_adjuntos",
                grupo=label,
            )
            continue

        total = sum(len(item[1]) for item in attachments)
        if total > MAX_ATTACHMENT_BYTES:
            results.append(
                {
                    "grupo": label,
                    "status": "excede_tamano",
                    "bytes": total,
                    "limite": MAX_ATTACHMENT_BYTES,
                }
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "skip",
                user=user,
                detail="excede_tamano",
                grupo=label,
            )
            continue

        message = {
            "canal_correo": _text(glob.get("canal_correo")),
            "project_key": _project_key(),
            "remitente": _text(glob.get("remitente")),
            "to": destinations["to"],
            "cc": destinations["cc"],
            "asunto": group.get("asunto") or DEFAULT_SUBJECT,
            "body": _body(viewer_url, group, [item[0] for item in attachments]),
            "attachments": attachments,
        }
        try:
            (mailer or _default_mailer)(message)
        except Exception as exc:  # noqa: BLE001
            results.append(
                {
                    "grupo": label,
                    "status": "error",
                    "motivo": str(exc),
                    "omitidos": omitted,
                    "audiencia": group.get("audiencia"),
                }
            )
            storage.append_audit(
                folder_obj,
                AUDIT_PATH,
                "send_error",
                user=user,
                grupo=label,
                detail=str(exc),
            )
            continue

        results.append(
            {
                "grupo": label,
                "status": "enviado",
                "to": destinations["to"],
                "cc": destinations["cc"],
                "adjuntos": [item[0] for item in attachments],
                "omitidos": omitted,
                "audiencia": group.get("audiencia"),
            }
        )
        storage.append_audit(
            folder_obj,
            AUDIT_PATH,
            "send",
            user=user,
            grupo=label,
            detail=",".join(item[0] for item in attachments),
        )

    return {"ok": True, "results": results}
