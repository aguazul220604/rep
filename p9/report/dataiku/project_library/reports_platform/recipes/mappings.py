# -*- coding: utf-8 -*-
"""Enriquecimiento config-driven para reportes_N del Flow.

Las reglas concretas viven en ``panel_flujos/reporte_N/mappings.json``. Este
modulo solo aplica el contrato de columnas canonicas y escribe el terminal.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from .. import config, storage
from . import datasets, transforms
from .errors import DataValidationError

DEFAULT_CATEGORY = transforms.DEFAULT_CATEGORY
DEFAULT_PHASE_UNIT = "hours"
DATE_COLUMNS = ("opened_at", "resolved_at", "sys_created_on")
DEFAULTS: Dict[str, Any] = {
    "default_category": DEFAULT_CATEGORY,
    "columns": {},
    "value_sources": {},
    "value_maps": {},
    "sector_rules": [],
    "causa_raiz_rules": [],
    "phases": [],
    "aging": {
        "edges": [30, 60, 90],
        "labels": ["0-30", "31-60", "61-90", ">90"],
    },
    "dedupe": ["number"],
}

# Aliases mantenidos para compatibilidad con codigo previo.
_plain_frame = datasets.plain_frame
_slug = transforms.slugify
_text = transforms.normalize_text
_map_series = transforms.map_values
_contains_map = transforms.contains_map
_bucketize = transforms.bucketize
_to_datetime = transforms.to_datetime
ensure_column = transforms.ensure_column


def _first_present(
    frame: pd.DataFrame, names: Any
) -> Optional[str]:
    for name in names or []:
        if name in frame.columns:
            return str(name)
    return None


def _as_of(
    frame: pd.DataFrame, mappings: Dict[str, Any]
) -> pd.Timestamp:
    configured = mappings.get("as_of")
    if configured:
        parsed = pd.to_datetime(configured, errors="coerce")
        if pd.notna(parsed):
            return pd.Timestamp(parsed)
    candidates = []
    for column in ("opened_at", "resolved_at", "sys_created_on"):
        if column in frame.columns:
            values = transforms.to_datetime(frame[column]).dropna()
            if not values.empty:
                candidates.append(values.max())
    if candidates:
        return max(pd.Timestamp(value) for value in candidates)
    return pd.Timestamp.now()


def apply_mappings(
    frame: pd.DataFrame,
    mappings: Optional[Dict[str, Any]] = None,
    as_of: Optional[Any] = None,
) -> pd.DataFrame:
    """Aplica mappings canonicos sobre una copia del frame."""
    if frame is None:
        return frame
    mappings = (
        dict(DEFAULTS, **(mappings or {}))
        if mappings
        else dict(DEFAULTS)
    )
    output = frame.copy()
    default = str(
        mappings.get("default_category") or DEFAULT_CATEGORY
    )

    for canonical, aliases in (mappings.get("columns") or {}).items():
        if isinstance(aliases, str):
            aliases = [aliases]
        transforms.ensure_column(
            output, str(canonical), aliases or []
        )

    for canonical, source in (
        mappings.get("value_sources") or {}
    ).items():
        if canonical in output.columns:
            continue
        if source in output.columns:
            output[canonical] = output[source]

    for canonical, mapping in (mappings.get("value_maps") or {}).items():
        if canonical not in output.columns:
            continue
        output[canonical] = transforms.map_values(
            output[canonical],
            mapping or {},
            default,
            bool(mappings.get("case_sensitive")),
        )

    for rule in mappings.get("sector_rules") or []:
        field = rule.get("field")
        if field in output.columns:
            output["sector"] = transforms.contains_map(
                output[field],
                [
                    {"contains": item, "value": rule.get("value")}
                    for item in (rule.get("contains") or [])
                ],
                default,
                bool(mappings.get("case_sensitive")),
            )
            break
    if "sector" not in output.columns:
        output["sector"] = default

    for rule in mappings.get("causa_raiz_rules") or []:
        field = rule.get("field")
        if field in output.columns:
            output["causa_raiz"] = transforms.contains_map(
                output[field],
                rule.get("rules") or [],
                default,
                bool(mappings.get("case_sensitive")),
            )
            break
    if "causa_raiz" not in output.columns:
        output["causa_raiz"] = default

    if "causante" not in output.columns:
        source = mappings.get("causante_source")
        source = source if source in output.columns else None
        if source:
            output["causante"] = transforms.map_values(
                output[source],
                mappings.get("causante_map") or {},
                default,
                bool(mappings.get("case_sensitive")),
            )
        else:
            output["causante"] = default

    for column in DATE_COLUMNS:
        if column in output.columns:
            output[column] = transforms.to_datetime(output[column])

    if "mttr_hours" not in output.columns and {
        "opened_at",
        "resolved_at",
    }.issubset(output.columns):
        output["mttr_hours"] = transforms.duration_hours(
            output["opened_at"], output["resolved_at"]
        )

    reference = (
        pd.Timestamp(as_of)
        if as_of is not None
        else _as_of(output, mappings)
    )
    if "aging_days" not in output.columns and "opened_at" in output.columns:
        delta = reference - transforms.to_datetime(output["opened_at"])
        seconds = delta.dt.total_seconds()
        output["aging_days"] = (seconds / 86400.0).where(seconds >= 0)

    aging = mappings.get("aging") or {}
    if (
        "aging_days" in output.columns
        and "aging_bucket" not in output.columns
    ):
        output["aging_bucket"] = transforms.bucketize(
            output["aging_days"],
            aging.get("edges") or [30, 60, 90],
            aging.get("labels") or [],
        )

    if "opened_at" in output.columns:
        opened = transforms.to_datetime(output["opened_at"])
        if "month" not in output.columns:
            output["month"] = opened.dt.month
        if "weekday" not in output.columns:
            output["weekday"] = opened.dt.dayofweek.map(
                dict(enumerate(config.WEEKDAYS_ES))
            )

    for phase in mappings.get("phases") or []:
        name = transforms.slugify(
            phase.get("name") or phase.get("id") or "fase"
        )
        target = str(
            phase.get("column") or "fase_{}_hours".format(name)
        )
        if target in output.columns:
            continue
        if phase.get("column") and phase["column"] in output.columns:
            output[target] = pd.to_numeric(
                output[phase["column"]], errors="coerce"
            )
            continue
        start = phase.get("start")
        end = phase.get("end")
        if start in output.columns and end in output.columns:
            output[target] = transforms.duration_hours(
                output[start],
                output[end],
                unit=str(phase.get("unit") or DEFAULT_PHASE_UNIT),
            )

    output = transforms.dedupe(
        output, mappings.get("dedupe") or [], keep="last"
    )
    output = output.reset_index(drop=True)
    return output


def mappings_path(rid: str) -> str:
    return "/{}/mappings.json".format(str(rid).strip("/"))


def load_mappings(
    rid: str, folder=None
) -> Dict[str, Any]:
    folder_obj = storage.get_folder(folder=folder)
    data = storage.read_json(folder_obj, mappings_path(rid))
    if isinstance(data, dict):
        merged = dict(DEFAULTS)
        merged.update(data)
        return merged
    return dict(DEFAULTS)


def run_transform(rid: str, folder=None) -> Dict[str, Any]:
    """Aplica mappings al base y escribe el dataset terminal del reporte."""
    folder_obj = storage.get_folder(folder=folder)
    mappings = load_mappings(rid, folder=folder_obj)
    section = config.get_report(rid)
    base_dataset = (
        mappings.get("base_dataset") or section.get("dataset_base")
    )
    terminal_dataset = (
        mappings.get("terminal_dataset")
        or section.get("dataset_terminal")
        or rid
    )
    frame = datasets.read_dataset(base_dataset)
    output = apply_mappings(frame, mappings)
    datasets.write_dataset(terminal_dataset, output)
    storage.append_audit(
        folder_obj,
        storage.section_paths(rid)["audit"],
        "transformed",
        rid=rid,
        detail="base={} terminal={} rows={}".format(
            base_dataset, terminal_dataset, len(output)
        ),
    )
    return {
        "base_dataset": base_dataset,
        "terminal_dataset": terminal_dataset,
        "rows": int(len(output)),
        "columns": int(len(output.columns)),
    }
