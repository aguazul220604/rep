# -*- coding: utf-8 -*-
"""Configuracion de envios: correos.json, destinatarios y despacho por correo."""

from __future__ import annotations

import os
import re
from html import escape
from typing import Any, Callable, Dict, List, Optional

from .. import config, storage
from . import presentations

AUDIT_PATH = "/envios/audit.jsonl"
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
CORREOS_VERSION = 2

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


def _default_global() -> Dict[str, Any]:
    return {
        "modo_prueba": True,
        "correo_prueba": "",
        "remitente": "",
        "canal_correo": DEFAULT_CHANNEL,
        "link_viewer": "",
        "updated_by": None,
        "updated_at": None,
    }


def _default_group(index: int, scenario: str, nombre: str, adjuntos: List[str]):
    return {
        "id": "g_{}".format(scenario),
        "scenario": scenario,
        "audiencia": "general",
        "seccion_id": "consolidado",
        "nombre": nombre,
        "to": [],
        "cc": [],
        "bcc": [],
        "adjuntos": adjuntos,
        "link_viewer": True,
        "asunto": DEFAULT_SUBJECT,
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
    normalized["modo_prueba"] = _as_bool(
        source.get("modo_prueba"), normalized["modo_prueba"]
    )
    normalized["correo_prueba"] = _text(source.get("correo_prueba"))
    normalized["remitente"] = _text(source.get("remitente"))
    normalized["canal_correo"] = _text(
        source.get("canal_correo"), DEFAULT_CHANNEL
    )
    normalized["link_viewer"] = _text(source.get("link_viewer"))
    normalized["updated_by"] = source.get("updated_by")
    normalized["updated_at"] = source.get("updated_at")
    return normalized


def _normalize_group(
    raw: Any, index: int, section_ids: List[str], used_ids: set
) -> Dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    scenario = _text(source.get("scenario"), SCENARIOS[0]["id"])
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
    if not adjuntos:
        adjuntos = ["excel_consolidado"]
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
        "bcc": _as_emails(source.get("bcc")),
        "adjuntos": adjuntos,
        "link_viewer": _as_bool(source.get("link_viewer"), True),
        "asunto": _text(source.get("asunto"), DEFAULT_SUBJECT),
        "activo": _as_bool(source.get("activo"), False),
        "updated_by": source.get("updated_by"),
        "updated_at": source.get("updated_at"),
    }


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
    return {
        "version": CORREOS_VERSION,
        "global": _normalize_global(source.get("global")),
        "grupos": grupos,
    }


def _validate_emails(label: str, values: List[str]) -> None:
    invalid = [value for value in values if not EMAIL_RE.match(value)]
    if invalid:
        raise DeliveryValidationError(
            "Correo inválido en {}: {}".format(label, ", ".join(invalid))
        )


def validate_correos(payload: Any, folder=None) -> Dict[str, Any]:
    data = normalize_correos(payload, folder=folder)
    glob = data["global"]
    _validate_emails("global.correo_prueba", _as_emails(glob.get("correo_prueba")))
    _validate_emails("global.remitente", _as_emails(glob.get("remitente")))
    groups = data.get("grupos") or []
    for group in groups:
        label = group.get("nombre") or group.get("id")
        if group.get("scenario") not in SCENARIO_IDS:
            raise DeliveryValidationError(
                "Scenario desconocido en '{}': {}".format(
                    label, group.get("scenario")
                )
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
        _validate_emails("{}:bcc".format(label), group.get("bcc") or [])
    return data


def load_correos(folder=None) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    with storage.LOCK:
        raw = storage.read_json(folder_obj, correos_path())
        if raw is None:
            raw = default_correos(folder=folder)
            storage.write_json(folder_obj, correos_path(), raw)
        return normalize_correos(raw, folder=folder)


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


def _select_groups(
    data: Dict[str, Any], scenario: Optional[str], grupo_id: Optional[str]
) -> List[Dict[str, Any]]:
    groups = [
        group
        for group in data.get("grupos") or []
        if isinstance(group, dict) and group.get("activo")
    ]
    if scenario:
        groups = [group for group in groups if group.get("scenario") == scenario]
    if grupo_id:
        groups = [group for group in groups if group.get("id") == grupo_id]
    return groups


def _destinations(data: Dict[str, Any], group: Dict[str, Any]):
    glob = data.get("global") or {}
    if _as_bool(glob.get("modo_prueba")):
        to = _as_emails(glob.get("correo_prueba"))
        if not to:
            raise DeliveryValidationError(
                "El modo prueba está activo y no hay 'correo_prueba' configurado."
            )
        return {"to": to, "cc": [], "bcc": [], "modo_prueba": True}
    return {
        "to": _as_emails(group.get("to")),
        "cc": _as_emails(group.get("cc")),
        "bcc": _as_emails(group.get("bcc")),
        "modo_prueba": False,
    }


def _mimetype(filename: str) -> str:
    extension = os.path.splitext(filename)[1].lower()
    return MIME_TYPES.get(extension, "application/octet-stream")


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


def _body(glob: Dict[str, Any], group: Dict[str, Any], attachments: List[str]) -> str:
    greeting = group.get("nombre") or DEFAULT_SUBJECT
    parts = [
        "<p>{}</p>".format(escape(str(greeting))),
        "<p>Se adjunta la siguiente información:</p>",
        "<ul>{}</ul>".format(
            "".join(
                "<li>{}</li>".format(escape(name)) for name in attachments
            )
        ),
    ]
    link = glob.get("link_viewer")
    if group.get("link_viewer") and link:
        parts.append(
            '<p><a href="{0}">Ver el reporte en el panel</a></p>'.format(
                escape(str(link), quote=True)
            )
        )
    return "<html><body>{}</body></html>".format("".join(parts))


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
    canal = message.get("canal_correo") or DEFAULT_CHANNEL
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
            bcc=message.get("bcc") or None,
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
) -> Dict[str, Any]:
    data = (
        normalize_correos(payload, folder=folder)
        if payload is not None
        else load_correos(folder=folder)
    )
    glob = data.get("global") or {}
    modo_prueba = _as_bool(glob.get("modo_prueba"))
    if modo_prueba and not _as_emails(glob.get("correo_prueba")):
        raise DeliveryValidationError(
            "El modo prueba está activo y no hay 'correo_prueba' configurado."
        )

    groups = _select_groups(data, scenario, grupo_id)
    folder_obj = storage.get_folder(folder=folder)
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

    deck = None
    results: List[Dict[str, Any]] = []
    for group in groups:
        label = group.get("nombre") or group.get("id")
        destinations = _destinations(data, group)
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
            "canal_correo": glob.get("canal_correo") or DEFAULT_CHANNEL,
            "project_key": _project_key(),
            "remitente": _text(glob.get("remitente")),
            "to": destinations["to"],
            "cc": destinations["cc"],
            "bcc": destinations["bcc"],
            "asunto": group.get("asunto") or DEFAULT_SUBJECT,
            "body": _body(glob, group, [item[0] for item in attachments]),
            "attachments": attachments,
            "modo_prueba": destinations["modo_prueba"],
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
                "bcc": destinations["bcc"],
                "adjuntos": [item[0] for item in attachments],
                "omitidos": omitted,
                "audiencia": group.get("audiencia"),
                "modo_prueba": destinations["modo_prueba"],
            }
        )
        storage.append_audit(
            folder_obj,
            AUDIT_PATH,
            "send",
            user=user,
            grupo=label,
            detail=",".join(item[0] for item in attachments),
            modo_prueba=destinations["modo_prueba"],
        )

    return {"ok": True, "results": results}


def send_test(
    payload: Optional[Dict[str, Any]] = None,
    grupo_id: Optional[str] = None,
    user: Optional[str] = None,
    folder=None,
    mailer: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    data = (
        normalize_correos(payload, folder=folder)
        if payload is not None
        else load_correos(folder=folder)
    )
    glob = data.get("global") or {}
    to = _as_emails(glob.get("correo_prueba"))
    if not to:
        raise DeliveryValidationError(
            "Configure 'correo_prueba' antes de enviar una prueba."
        )
    _validate_emails("global.correo_prueba", to)
    group = None
    attachments: Optional[List[List[Any]]] = None
    group_label = None
    if grupo_id:
        group = next(
            (
                item
                for item in data.get("grupos") or []
                if item.get("id") == grupo_id
            ),
            None,
        )
        if not group:
            raise DeliveryValidationError(
                "Grupo no encontrado: {}".format(grupo_id)
            )
        group_label = group.get("nombre") or group.get("id")
        prepared: List[List[Any]] = []
        for tipo in group.get("adjuntos") or []:
            try:
                content, name = _artifact_bytes(
                    tipo,
                    group.get("seccion_id"),
                    folder=folder,
                    audiencia=group.get("audiencia"),
                )
            except Exception as exc:  # noqa: BLE001
                raise DeliveryValidationError(
                    "No se pudo preparar '{}': {}".format(tipo, exc)
                ) from exc
            prepared.append([name, content, _mimetype(name)])
        total = sum(len(item[1]) for item in prepared)
        if total > MAX_ATTACHMENT_BYTES:
            raise DeliveryValidationError(
                "Los adjuntos de la prueba exceden el límite de {} MB.".format(
                    MAX_ATTACHMENT_BYTES // (1024 * 1024)
                )
            )
        attachments = prepared
    if group is not None:
        subject = "[Prueba] {}".format(
            group.get("asunto") or DEFAULT_SUBJECT
        )
        body = _body(glob, group, [item[0] for item in attachments or []])
    else:
        subject = "Prueba de envío - {}".format(DEFAULT_SUBJECT)
        body = (
            "<html><body><p>Este es un correo de prueba del panel de reportes."
            "</p><p>La configuración de envíos funciona correctamente.</p>"
            "</body></html>"
        )
    message = {
        "canal_correo": glob.get("canal_correo") or DEFAULT_CHANNEL,
        "project_key": _project_key(),
        "remitente": _text(glob.get("remitente")),
        "to": to,
        "cc": [],
        "bcc": [],
        "asunto": subject,
        "body": body,
        "attachments": attachments,
        "modo_prueba": True,
    }
    try:
        (mailer or _default_mailer)(message)
    except Exception as exc:  # noqa: BLE001
        raise MailDeliveryError(str(exc)) from exc
    folder_obj = storage.get_folder(folder=folder)
    storage.append_audit(
        folder_obj,
        AUDIT_PATH,
        "send_test",
        user=user,
        to=to,
        grupo=group_label,
    )
    return {
        "ok": True,
        "status": "enviado",
        "to": to,
        "grupo": group_label,
        "adjuntos": [item[0] for item in attachments or []],
    }
