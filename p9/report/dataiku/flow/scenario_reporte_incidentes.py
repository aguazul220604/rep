# -*- coding: utf-8 -*-
"""Paso 'Execute Python code' del scenario reporte_incidentes.

Configuracion esperada en Dataiku DSS:
- Managed folder con id config.REPORT_FOLDER_ID como salida de la recipe.
- Scenario con un primer paso que ejecute la recipe de generacion.
- Variable de escenario config.REPORT_RECIPIENTS_VAR con los destinatarios.
"""

from __future__ import annotations

import html
import io
import json
from datetime import datetime
from typing import Any, Dict, List

import dataiku
from dataiku.scenario import Scenario

from incidentes_lib import config


def _leer_json(folder, path: str) -> Dict[str, Any]:
    with folder.get_download_stream(path) as stream:
        return json.loads(stream.read().decode("utf-8"))


def _escribir_estado(folder, status: str, message: str, **extra) -> None:
    payload = {
        "status": status,
        "message": message[:2000],
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    payload.update(extra)
    contenido = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    folder.upload_stream(config.REPORT_STATE_POINTER, io.BytesIO(contenido))


def _destinatarios(scenario: Scenario) -> str:
    params = scenario.get_trigger_params() or {}
    variables = scenario.get_all_variables() or {}
    claves = (config.REPORT_RECIPIENTS_VAR, "destinatarios", "REPORT_RECIPIENTS")
    for origen in (params, variables):
        for clave in claves:
            valor = origen.get(clave)
            if valor:
                if isinstance(valor, (list, tuple, set)):
                    return ", ".join(str(item) for item in valor)
                return str(valor)
    raise ValueError(
        "Define la variable de escenario '{}' con los destinatarios del correo.".format(
            config.REPORT_RECIPIENTS_VAR
        )
    )


def _folder_item(folder_id: str, path: str) -> Dict[str, Any]:
    return {
        "type": "FOLDER_ITEM",
        "params": {
            "folderId": folder_id,
            "attachedItemPath": str(path).lstrip("/"),
        },
    }


def _validar_adjunto(folder, path: str) -> None:
    with folder.get_download_stream(path) as stream:
        stream.read(1)


def _fmt_int(valor: Any) -> str:
    if valor is None:
        return "—"
    return "{:,}".format(int(valor))


def _fmt_horas(valor: Any) -> str:
    if valor is None:
        return "—"
    return "{:.2f}".format(float(valor))


def _fmt_pct(valor: Any) -> str:
    if valor is None:
        return "—"
    return "{:.1f}%".format(float(valor))


def _mensaje(latest: Dict[str, Any]) -> str:
    kpis = latest.get("kpis") or {}
    filas = [
        ("Incidentes", _fmt_int(kpis.get("total"))),
        ("Periodo", html.escape(str(latest.get("periodo", "—")))),
        ("MTTR mediana (h)", _fmt_horas(kpis.get("mttr_median"))),
        ("MTTR P90 (h)", _fmt_horas(kpis.get("mttr_p90"))),
        ("% cerrados", _fmt_pct(kpis.get("closed_pct"))),
        ("Grupos activos", _fmt_int(kpis.get("groups"))),
        ("Reasignaciones promedio", _fmt_horas(kpis.get("reassign_avg"))),
    ]
    tabla = "".join(
        "<tr><td style='padding:4px 10px;border-bottom:1px solid #DDE7E7;'>"
        "{}</td><td style='padding:4px 10px;border-bottom:1px solid #DDE7E7;"
        "text-align:right;font-weight:600;'>{}</td></tr>".format(
            html.escape(etiqueta), html.escape(valor)
        )
        for etiqueta, valor in filas
    )
    hallazgos = "".join(
        "<li style='margin-bottom:5px;'>{}</li>".format(html.escape(str(item)))
        for item in (latest.get("highlights") or [])
    )
    return (
        "<html><body style=\"font-family:Segoe UI,Arial,sans-serif;"
        "color:#1B2B30;font-size:13px;\">"
        "<h2 style=\"color:#003B49;margin-bottom:4px;\">Reporte de incidentes</h2>"
        "<p style=\"color:#5E7A80;margin-top:0;\">{}</p>"
        "<table style=\"border-collapse:collapse;margin:12px 0;\">{}</table>"
        "<h3 style=\"color:#003B49;\">Hallazgos</h3>"
        "<ul style=\"padding-left:18px;\">{}</ul>"
        "<p>Se adjuntan el reporte ejecutivo en PowerPoint editable y el detalle "
        "completo en Excel.</p>"
        "<p style=\"color:#5E7A80;font-size:11px;\">Generado desde Dataiku DSS.</p>"
        "</body></html>"
    ).format(
        html.escape(str(latest.get("periodo", "—"))),
        tabla,
        hallazgos,
    )


def main() -> None:
    folder = dataiku.Folder(config.REPORT_FOLDER_ID)
    try:
        latest = _leer_json(folder, config.REPORT_LATEST_POINTER)
        destinatarios = _destinatarios(Scenario())

        limite = config.REPORT_MAX_ATTACHMENT_MB * 1024 * 1024
        tamano = int(latest.get("ppt_bytes") or 0) + int(latest.get("xlsx_bytes") or 0)
        if tamano > limite:
            raise ValueError(
                "Los adjuntos pesan {} MB y superan el limite configurado de {} MB.".format(
                    round(tamano / 1024 / 1024, 2),
                    config.REPORT_MAX_ATTACHMENT_MB,
                )
            )

        for ruta in (latest["ppt_path"], latest["xlsx_path"]):
            _validar_adjunto(folder, ruta)

        folder_id = folder.get_info()["id"]
        adjuntos = [
            _folder_item(folder_id, latest["ppt_path"]),
            _folder_item(folder_id, latest["xlsx_path"]),
        ]
        print(
            "Adjuntos: folderId={} ppt={} xlsx={}".format(
                folder_id,
                adjuntos[0]["params"]["attachedItemPath"],
                adjuntos[1]["params"]["attachedItemPath"],
            )
        )

        asunto = "Reporte de incidentes · {}".format(latest.get("periodo", ""))
        sender = Scenario().get_message_sender(config.REPORT_EMAIL_CHANNEL)
        sender.send(
            subject=asunto,
            message=_mensaje(latest),
            recipient=destinatarios,
            attachments=adjuntos,
            sendAsHTML=True,
        )

        _escribir_estado(
            folder,
            "SENT",
            "Reporte enviado correctamente.",
            sent_at=datetime.now().isoformat(timespec="seconds"),
            recipients=destinatarios,
            periodo=latest.get("periodo"),
            ppt_path=latest.get("ppt_path"),
            xlsx_path=latest.get("xlsx_path"),
        )
        print("Reporte enviado a: {}".format(destinatarios))
    except Exception as exc:
        try:
            _escribir_estado(
                folder,
                "FAILED",
                "Error al enviar el reporte: {}".format(exc),
            )
        except Exception:
            pass
        raise


main()
