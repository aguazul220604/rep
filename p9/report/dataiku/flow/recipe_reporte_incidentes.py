# -*- coding: utf-8 -*-
"""Dataiku Python recipe: genera el PPT editable y el Excel del reporte.

Entrada requerida:
- incidentes_limpios

Salida requerida:
- Managed folder config.REPORT_FOLDER_ID
"""

from __future__ import annotations

import io
import json
import traceback
from datetime import datetime
from typing import Any, Dict, Optional

import dataiku

from incidentes_lib import config, entregables, parsing


def _folder():
    return dataiku.Folder(config.REPORT_FOLDER_ID)


def _leer_bytes(folder, path: str) -> Optional[bytes]:
    try:
        with folder.get_download_stream(path) as stream:
            return stream.read()
    except Exception:
        return None


def _escribir_json(folder, path: str, payload: Dict[str, Any]) -> None:
    contenido = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    folder.upload_stream(path, io.BytesIO(contenido))


def _source_name() -> str:
    try:
        estado = dataiku.Dataset(config.STATUS_DATASET).get_dataframe()
        if not estado.empty and "file_name" in estado.columns:
            valor = estado.iloc[-1].get("file_name")
            if valor:
                return str(valor)
    except Exception:
        pass
    return config.OUTPUT_DATASET


def _metadata(frame, source: str) -> Dict[str, Any]:
    metadata: Dict[str, Any] = {
        "source": source,
        "rows": int(len(frame)),
        "columns": int(len(frame.columns)),
    }
    if "opened_at" in frame.columns and not frame.empty:
        metadata["min_date"] = frame["opened_at"].min().date().isoformat()
        metadata["max_date"] = frame["opened_at"].max().date().isoformat()
    return metadata


def _periodo(metadata: Dict[str, Any]) -> str:
    inicio = metadata.get("min_date")
    fin = metadata.get("max_date")
    if inicio and fin:
        return "{} – {}".format(inicio, fin)
    return datetime.now().strftime("%Y-%m-%d")


def _estado(folder, status: str, message: str, **extra) -> None:
    payload = {
        "status": status,
        "message": message[:2000],
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    payload.update(extra)
    _escribir_json(folder, config.REPORT_STATE_POINTER, payload)


def main() -> None:
    folder = _folder()
    try:
        frame = dataiku.Dataset(config.OUTPUT_DATASET).get_dataframe()
        if frame.empty:
            raise parsing.DataValidationError(
                "El dataset {} no contiene filas.".format(config.OUTPUT_DATASET)
            )

        metadata = _metadata(frame, _source_name())
        kpis = parsing.make_kpis(frame)
        plantilla = _leer_bytes(folder, config.REPORT_TEMPLATE_PATH)
        ppt = entregables.construir_ppt(
            frame,
            metadata,
            kpis,
            plantilla_bytes=plantilla,
        )
        xlsx = entregables.construir_excel(frame, metadata)

        ahora = datetime.now()
        carpeta = "/{}/{:02d}".format(ahora.year, ahora.month)
        marca = ahora.strftime("%Y-%m-%d_%H%M%S")
        ppt_path = "{}/reporte_{}.pptx".format(carpeta, marca)
        xlsx_path = "{}/detalle_{}.xlsx".format(carpeta, marca)
        folder.upload_stream(ppt_path, io.BytesIO(ppt))
        folder.upload_stream(xlsx_path, io.BytesIO(xlsx))

        payload = {
            "status": "GENERATED",
            "generated_at": ahora.isoformat(timespec="seconds"),
            "periodo": _periodo(metadata),
            "source": metadata.get("source"),
            "rows": int(len(frame)),
            "columns": int(len(frame.columns)),
            "kpis": kpis,
            "highlights": entregables.highlights(frame, kpis),
            "ppt_path": ppt_path,
            "xlsx_path": xlsx_path,
            "ppt_bytes": int(len(ppt)),
            "xlsx_bytes": int(len(xlsx)),
            "template_used": bool(plantilla),
        }
        _escribir_json(folder, config.REPORT_LATEST_POINTER, payload)
        _estado(
            folder,
            "GENERATED",
            "Reporte generado correctamente.",
            generated_at=payload["generated_at"],
            ppt_path=ppt_path,
            xlsx_path=xlsx_path,
            periodo=payload["periodo"],
            rows=payload["rows"],
        )
        print(
            "Reporte generado: {} filas, ppt={} bytes, xlsx={} bytes".format(
                len(frame), len(ppt), len(xlsx)
            )
        )
    except Exception as exc:
        traceback.print_exc()
        try:
            _estado(folder, "FAILED", "Error al generar el reporte: {}".format(exc))
        except Exception:
            pass
        raise


main()
