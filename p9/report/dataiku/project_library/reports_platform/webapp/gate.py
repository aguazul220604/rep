# -*- coding: utf-8 -*-
"""Descubrimiento y validacion de datasets aterrizados por Data Gate."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .. import config

_SUFFIX_RE = re.compile(r"^(.+)_(\d{14})$")


class GateUnavailableError(RuntimeError):
    """No se pudo consultar el proyecto de Dataiku."""


def _project(project=None):
    if project is not None:
        return project
    import dataiku  # type: ignore

    return dataiku.api_client().get_default_project()


def _connection(item: Dict[str, Any]) -> str:
    params = item.get("params")
    if isinstance(params, dict):
        connection = params.get("connection")
        if connection:
            return str(connection)
    connection = item.get("connection")
    return str(connection) if connection else ""


def list_gate_datasets(project=None) -> List[Dict[str, Any]]:
    try:
        project = _project(project)
        items = project.list_datasets()
    except Exception as exc:
        raise GateUnavailableError(
            "No se pudo consultar el proyecto de Dataiku: {}".format(exc)
        ) from exc

    result: List[Dict[str, Any]] = []
    prefix = config.GATE_DATASET_PREFIX.lower()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or not name.lower().startswith(prefix):
            continue
        connection = _connection(item)
        if connection and connection != config.GATE_CONNECTION:
            continue
        result.append(
            {
                "name": name,
                "connection": connection or config.GATE_CONNECTION,
                "type": str(item.get("type") or ""),
            }
        )
    result.sort(key=lambda item: item["name"].lower())
    return result


def base_dataset_name(rid: str) -> str:
    return "{}{}".format(config.GATE_DATASET_PREFIX, rid).lower()


def is_base_dataset(rid: str, dataset_name: str) -> bool:
    return str(dataset_name or "").strip().lower() == base_dataset_name(rid)


def is_timestamped_dataset(dataset_name: str) -> bool:
    return dataset_timestamp(dataset_name) > 0


def matches_section(dataset_name: str, rid: str) -> bool:
    lowered = str(dataset_name or "").strip().lower()
    expected = base_dataset_name(rid)
    if lowered == expected:
        return True
    if not lowered.startswith(expected + "_"):
        return False
    suffix = lowered[len(expected) + 1 :]
    return len(suffix) == 14 and suffix.isdigit()


def dataset_timestamp(dataset_name: str) -> int:
    match = _SUFFIX_RE.match(str(dataset_name or "").strip().lower())
    if not match:
        return 0
    try:
        return int(match.group(2))
    except ValueError:
        return 0


def section_candidates(
    rid: str,
    datasets: Optional[List[Dict[str, Any]]] = None,
    base_newest: bool = False,
) -> List[Dict[str, Any]]:
    if datasets is None:
        datasets = list_gate_datasets()
    matches = [item for item in datasets if matches_section(item["name"], rid)]
    base_name = base_dataset_name(rid)

    def _order_key(item: Dict[str, Any]):
        name = str(item.get("name") or "")
        lowered = name.lower()
        if lowered == base_name:
            return (2, 0, lowered) if base_newest else (0, 0, lowered)
        return (1, dataset_timestamp(name), lowered)

    matches.sort(key=_order_key, reverse=True)
    return matches


def auto_candidate(
    rid: str,
    datasets: Optional[List[Dict[str, Any]]] = None,
    base_newest: bool = False,
) -> Optional[Dict[str, Any]]:
    matches = section_candidates(
        rid, datasets=datasets, base_newest=base_newest
    )
    return matches[0] if matches else None


def validate_dataset(dataset_name: str, project=None) -> Dict[str, Any]:
    name = str(dataset_name or "").strip()
    if not name:
        raise ValueError("Debes seleccionar un dataset de Data Gate.")
    if not name.lower().startswith(config.GATE_DATASET_PREFIX.lower()):
        raise ValueError(
            "El dataset seleccionado no fue aterrizado por Data Gate."
        )
    for item in list_gate_datasets(project=project):
        if item["name"].lower() == name.lower():
            return item
    raise ValueError(
        "El dataset '{}' no existe en la zona de Data Gate ({} / {}).".format(
            name, config.GATE_ZONE, config.GATE_CONNECTION
        )
    )
