# -*- coding: utf-8 -*-
"""Secciones, carga, ejecucion y estado del panel de reportes."""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any, Dict, Iterable, List, Optional, Set

from .. import config, storage
from . import gate

ESTADO_SIN_ARCHIVO = "sin_archivo"
ESTADO_CARGADO = "cargado"
ESTADO_PROCESANDO = "procesando"
ESTADO_LISTO = "listo"
ESTADO_ERROR = "error"
ESTADO_PENDIENTE_SELECCION = "pendiente_seleccion"

ESTADOS_VALIDOS = {
    ESTADO_SIN_ARCHIVO,
    ESTADO_CARGADO,
    ESTADO_PROCESANDO,
    ESTADO_LISTO,
    ESTADO_ERROR,
    ESTADO_PENDIENTE_SELECCION,
}


class SectionBusyError(RuntimeError):
    """La seccion esta procesando y no admite otra operacion."""


def _normalize_sections(data: Any) -> tuple[List[Dict[str, Any]], bool]:
    if isinstance(data, list):
        items = data
        needs_write = True
    elif isinstance(data, dict) and isinstance(data.get("secciones"), list):
        items = data["secciones"]
        needs_write = data.get("version") != config.PANEL_SECTIONS_VERSION
    else:
        items = []
        needs_write = True

    by_id = {
        item.get("seccion_id"): item
        for item in items
        if isinstance(item, dict) and item.get("seccion_id")
    }
    editable = ("nombre", "activo", "dataset_terminal")
    result: List[Dict[str, Any]] = []
    for default in config.default_sections():
        rid = default["seccion_id"]
        existing = by_id.get(rid)
        merged = dict(default)
        if existing is not None:
            for key in editable:
                if key in existing:
                    merged[key] = existing[key]
            if merged != existing:
                needs_write = True
        else:
            needs_write = True
        result.append(merged)

    if len(items) != len(result):
        needs_write = True
    return result, needs_write


def load_sections(folder=None) -> List[Dict[str, Any]]:
    panel = storage.get_folder(folder=folder)
    with storage.LOCK:
        data = storage.read_json(panel, config.PANEL_SECTIONS_POINTER)
        sections, needs_write = _normalize_sections(data)
        if needs_write:
            save_sections(sections, folder=folder)
        return sections


def save_sections(sections: List[Dict[str, Any]], folder=None) -> None:
    panel = storage.get_folder(folder=folder)
    payload = {
        "version": config.PANEL_SECTIONS_VERSION,
        "secciones": sections,
    }
    with storage.LOCK:
        storage.write_json(panel, config.PANEL_SECTIONS_POINTER, payload)


def get_section(rid: str, folder=None) -> Dict[str, Any]:
    for section in load_sections(folder=folder):
        if section.get("seccion_id") == rid:
            return section
    raise KeyError("Seccion desconocida: {}".format(rid))


def _estado_status(estado: Any) -> str:
    data = estado if isinstance(estado, dict) else {}
    status = data.get("status")
    return status if status in ESTADOS_VALIDOS else ESTADO_SIN_ARCHIVO


def _active_gate_dataset(panel, rid: str, estado: Dict[str, Any]):
    active = estado.get("dataset_gate")
    if active:
        return str(active)
    selected = _selected_dataset(panel, rid)
    if selected:
        return selected
    run = estado.get("run")
    if isinstance(run, dict) and run.get("dataset"):
        return str(run.get("dataset"))
    return None


def _base_cleaned_after_last_done(folder, rid: str) -> bool:
    folder = storage.get_folder(folder=folder)
    path = storage.section_paths(rid)["audit"]
    try:
        with folder.get_download_stream(path) as stream:
            lines = stream.read().decode("utf-8").splitlines()
    except Exception:
        return False
    last_done = -1
    records = []
    for line in lines:
        try:
            record = json.loads(line)
        except Exception:
            continue
        records.append(record)
        if record.get("event") == "done":
            last_done = len(records) - 1
    if last_done < 0:
        return False
    base_name = gate.base_dataset_name(rid)
    for record in records[last_done + 1 :]:
        if (
            record.get("event") == "cleanup_dataset"
            and str(record.get("detail") or "").strip().lower() == base_name
        ):
            return True
    return False


def _gate_candidates(
    rid: str,
    estado: Optional[Dict[str, Any]],
    datasets: Optional[List[Dict[str, Any]]],
    active: Optional[str] = None,
    status: Optional[str] = None,
    folder=None,
) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if datasets is None:
        datasets = gate.list_gate_datasets()
    estado = estado if isinstance(estado, dict) else {}
    status = status or _estado_status(estado)
    base_present = any(
        isinstance(item, dict)
        and gate.is_base_dataset(rid, item.get("name"))
        for item in datasets
    )
    explicit_sentinel = bool(estado.get("gate_base_sentinel"))
    sentinel = explicit_sentinel
    base_newest = False
    if (
        base_present
        and not explicit_sentinel
        and active
        and not gate.is_base_dataset(rid, active)
    ):
        if _base_cleaned_after_last_done(folder, rid):
            base_newest = True
        else:
            sentinel = True
    candidates = gate.section_candidates(
        rid, datasets=datasets, base_newest=base_newest
    )
    if sentinel and not (active and gate.is_base_dataset(rid, active)):
        candidates = [
            item
            for item in candidates
            if not gate.is_base_dataset(rid, item.get("name"))
        ]
    meta = {
        "base_present": base_present,
        "sentinel": sentinel,
        "base_newest": base_newest,
    }
    return candidates, meta


def _selection_gate_fields(
    rid: str,
    dataset_name: str,
    estado: Dict[str, Any],
    datasets: List[Dict[str, Any]],
    active: Optional[str] = None,
    status: Optional[str] = None,
    folder=None,
) -> tuple[bool, List[str]]:
    candidates, meta = _gate_candidates(
        rid,
        estado,
        datasets,
        active=active,
        status=status,
        folder=folder,
    )
    is_base = gate.is_base_dataset(rid, dataset_name)
    base_sentinel = bool(
        meta["base_present"] and not is_base and not meta["base_newest"]
    )
    superseded: List[str] = []
    if is_base and meta["base_newest"]:
        superseded = [
            str(item.get("name"))
            for item in candidates
            if isinstance(item, dict)
            and item.get("name")
            and not gate.is_base_dataset(rid, item.get("name"))
        ]
    return base_sentinel, superseded


def _read_estado(panel, rid: str) -> Dict[str, Any]:
    data = storage.read_json(panel, storage.section_paths(rid)["estado"])
    return data if isinstance(data, dict) else {}


def _write_estado(panel, rid: str, estado: Dict[str, Any]) -> None:
    estado["updated_at"] = storage.now()
    storage.write_json(panel, storage.section_paths(rid)["estado"], estado)


def _file_exists(section: Dict[str, Any], panel, folder=None) -> bool:
    paths = storage.section_paths(section["seccion_id"])
    return storage.exists(panel, paths["gate_selection"]) or storage.exists(
        panel, paths["latest"]
    )


def _read_selection(panel, rid: str) -> Dict[str, Any]:
    data = storage.read_json(panel, storage.section_paths(rid)["gate_selection"])
    if isinstance(data, dict) and data.get("dataset"):
        return data
    return {}


def _selected_dataset(panel, rid: str) -> Optional[str]:
    selection = _read_selection(panel, rid)
    dataset = selection.get("dataset")
    return str(dataset) if dataset else None


def _infer_estado(section: Dict[str, Any], panel, folder=None) -> Dict[str, Any]:
    return {
        "status": (
            ESTADO_CARGADO if _file_exists(section, panel, folder) else ESTADO_SIN_ARCHIVO
        )
    }


def _ensure_active(section: Dict[str, Any]) -> None:
    if not section.get("activo", True):
        raise ValueError(
            "La seccion {} esta inactiva.".format(section.get("seccion_id"))
        )


def section_status(rid: str, folder=None) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    estado = _read_estado(panel, rid)
    if not estado:
        estado = _infer_estado(section, panel, folder)
    if estado.get("status") not in ESTADOS_VALIDOS:
        estado["status"] = ESTADO_SIN_ARCHIVO
    return estado


def _state_rows(estado: Dict[str, Any]) -> Optional[int]:
    if "rows" in estado:
        return estado.get("rows")
    ingesta = estado.get("ingesta")
    if isinstance(ingesta, dict):
        return ingesta.get("rows")
    return None


def list_states(folder=None) -> List[Dict[str, Any]]:
    panel = storage.get_folder(folder=folder)
    result: List[Dict[str, Any]] = []
    for section in load_sections(folder=folder):
        rid = section.get("seccion_id")
        estado = _read_estado(panel, rid)
        if not estado:
            estado = _infer_estado(section, panel, folder)
        if estado.get("status") not in ESTADOS_VALIDOS:
            estado["status"] = ESTADO_SIN_ARCHIVO
        dataset_gate = estado.get("dataset_gate") or _selected_dataset(panel, rid)
        result.append(
            {
                "seccion_id": rid,
                "nombre": section.get("nombre") or rid,
                "dataset_base": section.get("dataset_base"),
                "dataset_terminal": (
                    estado.get("dataset_terminal")
                    or section.get("dataset_terminal")
                ),
                "dataset_candidates": estado.get("dataset_candidates"),
                "resolution": estado.get("resolution"),
                "activo": bool(section.get("activo", True)),
                "estado": estado.get("status"),
                "source": estado.get("source")
                or ("datagate" if dataset_gate else None),
                "dataset_gate": dataset_gate,
                "file_name": estado.get("file_name") or dataset_gate,
                "message": estado.get("message"),
                "job_id": estado.get("job_id"),
                "updated_at": estado.get("updated_at"),
                "rows": _state_rows(estado),
                "selection_mode": estado.get("selection_mode"),
                "observed_candidate": estado.get("observed_candidate"),
                "processed_candidate": estado.get("processed_candidate"),
                "failed_candidate": estado.get("failed_candidate"),
            }
        )
    return result


def list_gate_sources(folder=None) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    datasets = gate.list_gate_datasets()
    secciones: Dict[str, Any] = {}
    for section in load_sections(folder=folder):
        rid = section["seccion_id"]
        estado = _read_estado(panel, rid)
        active = _active_gate_dataset(panel, rid, estado)
        status = _estado_status(estado)
        matches, _meta = _gate_candidates(
            rid,
            estado,
            datasets,
            active=active,
            status=status,
            folder=folder,
        )
        secciones[rid] = {
            "auto": matches[0] if matches else None,
            "seleccionado": _selected_dataset(panel, rid),
            "coincidencias": matches,
        }
    return {"datasets": datasets, "secciones": secciones}


def _save_gate_selection(
    rid: str,
    dataset: Dict[str, Any],
    user: Optional[str],
    folder=None,
    auto: bool = False,
    observed_candidate: Optional[str] = None,
    base_sentinel: Optional[bool] = None,
    superseded: Optional[List[str]] = None,
) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    paths = storage.section_paths(rid)
    previous = _read_estado(panel, rid)
    selected_at = storage.now()
    mode = "auto" if auto else "manual"
    observed = observed_candidate or dataset["name"]
    if base_sentinel is None:
        base_sentinel = bool(previous.get("gate_base_sentinel"))
    if superseded is None:
        superseded = list(previous.get("gate_superseded") or [])
    selection = {
        "source": "datagate",
        "dataset": dataset["name"],
        "connection": dataset.get("connection") or config.GATE_CONNECTION,
        "selected_by": user,
        "selected_at": selected_at,
        "auto": bool(auto),
        "mode": mode,
        "observed_candidate": observed,
        "base_sentinel": bool(base_sentinel),
        "superseded": list(superseded),
    }
    storage.write_json(panel, paths["gate_selection"], selection)
    estado = {
        "status": ESTADO_CARGADO,
        "source": "datagate",
        "dataset_gate": dataset["name"],
        "file_name": dataset["name"],
        "selected_by": user,
        "selected_at": selected_at,
        "job_id": None,
        "message": None,
        "selection_mode": mode,
        "observed_candidate": observed,
        "gate_base_sentinel": bool(base_sentinel),
        "gate_superseded": list(superseded),
    }
    _write_estado(panel, rid, estado)
    storage.append_audit(
        panel,
        paths["audit"],
        "gate_select",
        rid=rid,
        user=user,
        detail="dataset={}{}".format(
            dataset["name"], " (auto)" if auto else ""
        ),
    )
    return estado


def select_gate_dataset(
    rid: str,
    dataset_name: str,
    folder=None,
    user: Optional[str] = None,
) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    _ensure_active(section)
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} esta procesando; espera a que termine.".format(rid)
        )
    dataset = gate.validate_dataset(dataset_name)
    observed = dataset["name"]
    base_sentinel = False
    superseded: List[str] = []
    try:
        datasets = gate.list_gate_datasets()
        active = _active_gate_dataset(panel, rid, current)
        candidates, _meta = _gate_candidates(
            rid,
            current,
            datasets,
            active=active,
            status=current.get("status"),
            folder=folder,
        )
        if candidates:
            observed = candidates[0]["name"]
        base_sentinel, superseded = _selection_gate_fields(
            rid,
            dataset["name"],
            current,
            datasets,
            active=active,
            status=current.get("status"),
            folder=folder,
        )
    except Exception:
        pass
    return _save_gate_selection(
        rid,
        dataset,
        user,
        folder=folder,
        auto=False,
        observed_candidate=observed,
        base_sentinel=base_sentinel,
        superseded=superseded,
    )


def confirm_selection(
    rid: str,
    dataset_name: str,
    folder=None,
    user: Optional[str] = None,
) -> Dict[str, Any]:
    select_gate_dataset(rid, dataset_name, folder=folder, user=user)
    return execute(rid, folder=folder, user=user)


def _resolve_gate_selection(
    rid: str, user: Optional[str] = None, folder=None
) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    selection = _read_selection(panel, rid)
    if selection:
        try:
            gate.validate_dataset(selection["dataset"])
        except gate.GateUnavailableError:
            raise
        except ValueError as exc:
            raise ValueError(
                "El dataset seleccionado '{}' ya no esta disponible en Data Gate.".format(
                    selection["dataset"]
                )
            ) from exc
        return selection
    estado = _read_estado(panel, rid)
    active = _active_gate_dataset(panel, rid, estado)
    datasets = gate.list_gate_datasets()
    candidates, _meta = _gate_candidates(
        rid,
        estado,
        datasets,
        active=active,
        status=_estado_status(estado),
        folder=folder,
    )
    candidate = candidates[0] if candidates else None
    if not candidate:
        raise ValueError(
            "No hay datasets aprobados de Data Gate para {}.".format(rid)
        )
    base_sentinel, superseded = _selection_gate_fields(
        rid,
        candidate["name"],
        estado,
        datasets,
        active=active,
        status=_estado_status(estado),
        folder=folder,
    )
    _save_gate_selection(
        rid,
        candidate,
        user or "auto",
        folder=folder,
        auto=True,
        observed_candidate=candidate["name"],
        base_sentinel=base_sentinel,
        superseded=superseded,
    )
    return _read_selection(panel, rid)


def _terminal_row_count(project, dataset_name: Optional[str]) -> Optional[int]:
    if not dataset_name:
        return None
    try:
        metrics = project.get_dataset(str(dataset_name)).get_last_metric_values()
        value = metrics.get_global_value("records:COUNT_RECORDS")
    except Exception:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _job_state(status: Dict[str, Any]) -> str:
    base = status.get("baseStatus") or {}
    value = base.get("state") or status.get("state") or ""
    return str(value).upper()


def _start_job(section: Dict[str, Any], dataset_terminal: str):
    import dataiku  # type: ignore

    if not dataset_terminal:
        raise ValueError(
            "No se pudo determinar el dataset terminal de {}.".format(
                section.get("seccion_id")
            )
        )
    project = dataiku.api_client().get_default_project()
    try:
        builder = project.new_job(config.BUILD_JOB_TYPE)
        builder.with_output(dataset_terminal, object_type="DATASET")
        return builder.start()
    except (AttributeError, TypeError):
        return project.get_dataset(dataset_terminal).build(
            job_type=config.BUILD_JOB_TYPE, wait=False
        )


def resolve_section_terminal(rid: str, folder=None) -> Dict[str, Any]:
    section = get_section(rid, folder=folder)
    return resolve_terminal(
        section.get("dataset_base"),
        override=section.get("dataset_terminal"),
    )


def set_terminal(
    rid: str,
    dataset_terminal: Optional[str],
    folder=None,
    user: Optional[str] = None,
) -> Dict[str, Any]:
    sections = load_sections(folder=folder)
    updated = None
    for section in sections:
        if section.get("seccion_id") == rid:
            section["dataset_terminal"] = (
                str(dataset_terminal or "").strip() or None
            )
            updated = section
            break
    if updated is None:
        raise KeyError("Seccion desconocida: {}".format(rid))
    save_sections(sections, folder=folder)
    storage.append_audit(
        storage.get_folder(folder=folder),
        storage.section_paths(rid)["audit"],
        "terminal",
        rid=rid,
        user=user,
        detail=str(updated.get("dataset_terminal")),
    )
    return updated


def execute(rid: str, folder=None, user: Optional[str] = None) -> Dict[str, Any]:
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    _ensure_active(section)
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} ya esta procesando.".format(rid)
        )
    selection = _resolve_gate_selection(rid, user=user, folder=folder)
    selection_mode = "auto" if selection.get("auto") else "manual"

    resolution = resolve_section_terminal(rid, folder=folder)
    run = {
        "source": "datagate",
        "dataset": selection["dataset"],
        "connection": selection.get("connection") or config.GATE_CONNECTION,
        "selected_at": selection.get("selected_at"),
        "requested_at": storage.now(),
        "requested_by": user,
        "selection_mode": selection_mode,
    }
    estado = {
        "status": ESTADO_PROCESANDO,
        "source": "datagate",
        "dataset_gate": selection["dataset"],
        "file_name": selection["dataset"],
        "run": run,
        "job_id": None,
        "message": None,
        "started_at": storage.now(),
        "dataset_base": section.get("dataset_base"),
        "dataset_terminal": resolution.get("dataset_terminal"),
        "dataset_candidates": resolution.get("dataset_candidates"),
        "resolution": resolution.get("resolution"),
        "selection_mode": selection_mode,
        "observed_candidate": selection.get("observed_candidate"),
        "processed_candidate": selection["dataset"],
        "failed_candidate": None,
        "gate_base_sentinel": bool(selection.get("base_sentinel")),
        "gate_superseded": list(selection.get("superseded") or []),
    }
    _write_estado(panel, rid, estado)
    try:
        job = _start_job(section, resolution.get("dataset_terminal"))
        estado["job_id"] = getattr(job, "id", None)
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "execute",
            rid=rid,
            user=user,
            file=run.get("dataset"),
            detail="terminal={} dataset={}".format(
                estado.get("dataset_terminal"), run.get("dataset")
            ),
        )
        return estado
    except Exception as exc:
        estado["status"] = ESTADO_ERROR
        estado["message"] = "No se pudo iniciar el proceso: {}".format(exc)
        estado["finished_at"] = storage.now()
        estado["failed_candidate"] = selection["dataset"]
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "error",
            rid=rid,
            user=user,
            detail=str(exc),
        )
        raise


def _age_seconds(value: Any) -> Optional[float]:
    try:
        started = datetime.fromisoformat(str(value))
    except Exception:
        return None
    reference = datetime.now(started.tzinfo) if started.tzinfo else datetime.now()
    return (reference - started).total_seconds()


def _mark_error_candidate(estado: Dict[str, Any]) -> None:
    name = estado.get("dataset_gate") or (
        (estado.get("run") or {}).get("dataset")
        if isinstance(estado.get("run"), dict)
        else None
    )
    if not name:
        return
    estado["failed_candidate"] = name
    if not estado.get("observed_candidate"):
        estado["observed_candidate"] = name
    if not estado.get("processed_candidate"):
        estado["processed_candidate"] = name


def refresh_status(rid: str, folder=None, datasets=None) -> Dict[str, Any]:
    """Actualiza estado.json segun el job DSS.

    Al terminar DONE, `rows` toma el conteo del dataset terminal desde la
    metrica DSS records:COUNT_RECORDS; `ingesta.rows` conserva las filas del
    dataset base. Si el terminal difiere del base y la metrica no esta
    disponible, `rows` queda None en lugar de reportar las filas de ingesta.
    """
    panel = storage.get_folder(folder=folder)
    section = get_section(rid, folder=folder)
    estado = _read_estado(panel, rid)
    if not estado:
        return section_status(rid, folder=folder)
    if estado.get("status") != ESTADO_PROCESANDO:
        return estado

    age = _age_seconds(estado.get("started_at") or estado.get("updated_at"))
    if age is not None and age > config.JOB_TIMEOUT_SECONDS:
        estado["status"] = ESTADO_ERROR
        estado["message"] = "Tiempo de espera agotado para {}.".format(rid)
        estado["finished_at"] = storage.now()
        _mark_error_candidate(estado)
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "error",
            rid=rid,
            detail="timeout",
        )
        return estado

    lookup_grace = getattr(config, "JOB_LOOKUP_GRACE_SECONDS", 60)
    job_id = estado.get("job_id")
    if not job_id:
        if age is not None and age > lookup_grace:
            message = (
                "No se pudo asociar un job de Dataiku a {}.".format(rid)
            )
            estado["status"] = ESTADO_ERROR
            estado["message"] = message
            estado["finished_at"] = storage.now()
            _mark_error_candidate(estado)
            _write_estado(panel, rid, estado)
            storage.append_audit(
                panel,
                storage.section_paths(rid)["audit"],
                "error",
                rid=rid,
                detail="missing_job_id",
            )
        return estado

    try:
        import dataiku  # type: ignore

        project = dataiku.api_client().get_default_project()
        job = project.get_job(job_id)
        state = _job_state(job.get_status())
    except Exception:
        if age is not None and age > lookup_grace:
            message = (
                "No se pudo consultar el job {} en Dataiku.".format(job_id)
            )
            estado["status"] = ESTADO_ERROR
            estado["message"] = message
            estado["finished_at"] = storage.now()
            _mark_error_candidate(estado)
            _write_estado(panel, rid, estado)
            storage.append_audit(
                panel,
                storage.section_paths(rid)["audit"],
                "error",
                rid=rid,
                detail="job_lookup_failed",
            )
        return estado

    if state in ("FAILED", "ABORTED"):
        estado["status"] = ESTADO_ERROR
        estado["message"] = (
            "El procesamiento fallo. Revisa el job {} en Dataiku.".format(job_id)
        )
        estado["finished_at"] = storage.now()
        _mark_error_candidate(estado)
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "error",
            rid=rid,
            detail=str(estado["message"]),
        )
        return estado

    if state == "DONE":
        ingesta = estado.get("ingesta") or {}
        estado["status"] = ESTADO_LISTO
        estado["message"] = "Reporte procesado correctamente."
        terminal = estado.get("dataset_terminal")
        base = estado.get("dataset_base")
        terminal_rows = _terminal_row_count(project, terminal)
        if terminal_rows is not None:
            estado["rows"] = terminal_rows
            estado["rows_source"] = "terminal_metric"
        elif terminal and base and str(terminal) != str(base):
            estado["rows"] = None
            estado["rows_source"] = None
        else:
            estado["rows"] = ingesta.get("rows")
            estado["rows_source"] = (
                "ingesta" if estado["rows"] is not None else None
            )
        estado["columns"] = ingesta.get("columns")
        estado["finished_at"] = storage.now()
        estado["processed_candidate"] = (
            estado.get("dataset_gate") or (estado.get("run") or {}).get("dataset")
        )
        estado["failed_candidate"] = None
        active_gate = estado.get("processed_candidate")
        if active_gate:
            if gate.is_base_dataset(rid, active_gate):
                estado["gate_base_sentinel"] = False
            else:
                try:
                    known_datasets = datasets
                    if known_datasets is None:
                        known_datasets = gate.list_gate_datasets()
                    if any(
                        isinstance(item, dict)
                        and gate.is_base_dataset(rid, item.get("name"))
                        for item in known_datasets
                    ):
                        estado["gate_base_sentinel"] = True
                except Exception:
                    pass
        _write_estado(panel, rid, estado)
        storage.append_audit(
            panel,
            storage.section_paths(rid)["audit"],
            "done",
            rid=rid,
            detail=estado.get("dataset_terminal"),
            rows=estado.get("rows"),
        )
        try:
            cleanup_gate_datasets(rid, folder=folder, datasets=datasets)
        except Exception:
            pass
        try:
            from . import presentations

            run_data = estado.get("run")
            requested_by = (
                run_data.get("requested_by")
                if isinstance(run_data, dict)
                else None
            )
            presentations.sync_slides_if_auto(
                user=str(requested_by or "auto"),
                reason="dataset_done",
                folder=folder,
            )
        except Exception as exc:
            try:
                from . import automation

                automation.record_alert(
                    "diapositivas",
                    "Error al generar presentación automática: {}".format(exc),
                    user=str(requested_by or "auto"),
                    reason="dataset_done",
                    folder=folder,
                )
            except Exception:
                pass
        return estado

    return estado


def execution_plan(folder=None) -> List[str]:
    panel = storage.get_folder(folder=folder)
    sections = load_sections(folder=folder)
    plan: List[str] = []
    pending_auto: List[str] = []
    for section in sections:
        if not section.get("activo", True):
            continue
        rid = section["seccion_id"]
        estado = _read_estado(panel, rid)
        status = estado.get("status") or (
            ESTADO_CARGADO
            if _file_exists(section, panel, folder)
            else ESTADO_SIN_ARCHIVO
        )
        if status in (ESTADO_CARGADO, ESTADO_ERROR):
            plan.append(rid)
        elif status == ESTADO_SIN_ARCHIVO:
            pending_auto.append(rid)
    if pending_auto:
        try:
            datasets = gate.list_gate_datasets()
        except gate.GateUnavailableError:
            datasets = []
        for rid in pending_auto:
            estado = _read_estado(panel, rid)
            active = _active_gate_dataset(panel, rid, estado)
            candidates, _meta = _gate_candidates(
                rid,
                estado,
                datasets,
                active=active,
                status=_estado_status(estado),
                folder=folder,
            )
            if candidates:
                plan.append(rid)
    return plan


def rename_section(
    rid: str, nombre: str, folder=None, user: Optional[str] = None
) -> Dict[str, Any]:
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO:
        raise SectionBusyError(
            "La seccion {} esta procesando; no se puede renombrar.".format(rid)
        )
    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre no puede estar vacio.")

    sections = load_sections(folder=folder)
    found = False
    for section in sections:
        if section.get("seccion_id") == rid:
            section["nombre"] = nombre
            found = True
            break
    if not found:
        raise KeyError("Seccion desconocida: {}".format(rid))
    save_sections(sections, folder=folder)

    if _file_exists(get_section(rid, folder=folder), storage.get_folder(folder=folder)):
        _reset(rid, delete_file=True, folder=folder)
    storage.append_audit(
        storage.get_folder(folder=folder),
        storage.section_paths(rid)["audit"],
        "rename",
        rid=rid,
        user=user,
        detail=nombre,
    )
    return get_section(rid, folder=folder)


def reset(
    rid: str,
    folder=None,
    user: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    current = section_status(rid, folder=folder)
    if current.get("status") == ESTADO_PROCESANDO and not force:
        raise SectionBusyError(
            "La seccion {} esta procesando; no se puede reiniciar.".format(rid)
        )
    _reset(rid, delete_file=False, folder=folder)
    storage.append_audit(
        storage.get_folder(folder=folder),
        storage.section_paths(rid)["audit"],
        "force_reset" if force else "reset",
        rid=rid,
        user=user,
        detail="previous={}".format(current.get("status")),
    )
    return section_status(rid, folder=folder)


def reset_all(
    folder=None,
    user: Optional[str] = None,
    force: bool = False,
) -> List[str]:
    rids: List[str] = []
    for section in load_sections(folder=folder):
        rid = section["seccion_id"]
        current = section_status(rid, folder=folder)
        if current.get("status") == ESTADO_PROCESANDO and not force:
            continue
        _reset(rid, delete_file=False, folder=folder)
        storage.append_audit(
            storage.get_folder(folder=folder),
            storage.section_paths(rid)["audit"],
            "force_reset" if force else "reset",
            rid=rid,
            user=user,
            detail="previous={}".format(current.get("status")),
        )
        rids.append(rid)
    return rids


def _reset(rid: str, delete_file: bool, folder=None) -> None:
    panel = storage.get_folder(folder=folder)
    paths = storage.section_paths(rid)
    if delete_file:
        storage.delete_path(panel, paths["latest"])
        storage.delete_path(panel, paths["gate_selection"])
        storage.delete_path(panel, paths["uploads"])
        estado: Dict[str, Any] = {"status": ESTADO_SIN_ARCHIVO}
    else:
        storage.delete_path(panel, paths["latest"])
        storage.delete_path(panel, paths["gate_selection"])
        storage.delete_path(panel, paths["uploads"])
        estado = {"status": ESTADO_PENDIENTE_SELECCION}
    _write_estado(panel, rid, estado)


def _latest_gate_candidate(
    rid: str,
    datasets: Optional[List[Dict[str, Any]]] = None,
    estado: Optional[Dict[str, Any]] = None,
    folder=None,
) -> Optional[Dict[str, Any]]:
    panel = storage.get_folder(folder=folder)
    if estado is None:
        estado = _read_estado(panel, rid)
    if datasets is None:
        datasets = gate.list_gate_datasets()
    active = _active_gate_dataset(panel, rid, estado)
    candidates, _meta = _gate_candidates(
        rid,
        estado,
        datasets,
        active=active,
        status=_estado_status(estado),
        folder=folder,
    )
    return candidates[0] if candidates else None


def _delete_dss_dataset(name: str) -> None:
    import dataiku  # type: ignore

    project = dataiku.api_client().get_default_project()
    dataset = None
    if hasattr(project, "get_dataset"):
        try:
            dataset = project.get_dataset(name)
        except Exception:
            dataset = None
    if dataset is not None and hasattr(dataset, "delete"):
        dataset.delete()
        return
    if hasattr(project, "delete_dataset"):
        project.delete_dataset(name)
        return
    raise RuntimeError(
        "La API de Dataiku no permite eliminar el dataset '{}'.".format(name)
    )


def cleanup_gate_datasets(
    rid: str,
    folder=None,
    keep_versions: Optional[int] = None,
    datasets: Optional[List[Dict[str, Any]]] = None,
) -> List[str]:
    panel = storage.get_folder(folder=folder)
    estado = _read_estado(panel, rid)
    active = _active_gate_dataset(panel, rid, estado)
    if not active:
        return []
    try:
        keep = int(
            keep_versions
            if keep_versions is not None
            else getattr(config, "GATE_KEEP_VERSIONS", 1)
        )
    except (TypeError, ValueError):
        keep = 1
    keep = max(1, keep)
    if datasets is None:
        try:
            datasets = gate.list_gate_datasets()
        except gate.GateUnavailableError:
            return []
    status = _estado_status(estado)
    candidates, meta = _gate_candidates(
        rid,
        estado,
        datasets,
        active=active,
        status=status,
        folder=folder,
    )
    names = [item["name"] for item in candidates]
    if active not in names:
        return []
    active_index = names.index(active)
    older = names[active_index + 1 :]
    protected = set(older[: keep - 1])
    pending: List[str] = []
    for name in older:
        if name in protected:
            continue
        if gate.is_base_dataset(rid, name):
            continue
        pending.append(name)

    known_by_lower = {
        str(item.get("name") or "").lower(): str(item.get("name"))
        for item in datasets
        if isinstance(item, dict) and item.get("name")
    }
    superseded_raw = [
        str(name) for name in (estado.get("gate_superseded") or []) if name
    ]
    superseded: List[str] = []
    for name in superseded_raw:
        actual = known_by_lower.get(name.lower())
        if not actual or actual == active:
            continue
        if gate.is_base_dataset(rid, actual):
            continue
        superseded.append(actual)
        if actual not in pending:
            pending.append(actual)

    deleted: List[str] = []
    for name in pending:
        try:
            _delete_dss_dataset(name)
            deleted.append(name)
            storage.append_audit(
                panel,
                storage.section_paths(rid)["audit"],
                "cleanup_dataset",
                rid=rid,
                detail=name,
            )
        except Exception as exc:
            storage.append_audit(
                panel,
                storage.section_paths(rid)["audit"],
                "cleanup_error",
                rid=rid,
                detail="{}: {}".format(name, exc),
            )

    remaining = [
        name for name in superseded if name not in deleted
    ]
    if remaining != superseded_raw:
        estado["gate_superseded"] = remaining
        _write_estado(panel, rid, estado)
    return deleted


def _record_auto_failure(
    panel,
    rid: str,
    candidate_name: str,
    exc: Exception,
    user: Optional[str],
) -> Dict[str, Any]:
    estado = _read_estado(panel, rid)
    previous = dict(estado)
    if estado.get("status") == ESTADO_ERROR:
        estado["failed_candidate"] = candidate_name
        estado["observed_candidate"] = candidate_name
        estado["processed_candidate"] = candidate_name
        estado["selection_mode"] = "auto"
        if not estado.get("message"):
            estado["message"] = str(exc)
    else:
        now = storage.now()
        estado = {
            "status": ESTADO_ERROR,
            "source": "datagate",
            "dataset_gate": candidate_name,
            "file_name": candidate_name,
            "run": {
                "source": "datagate",
                "dataset": candidate_name,
                "connection": config.GATE_CONNECTION,
                "requested_at": now,
                "requested_by": user,
                "selection_mode": "auto",
            },
            "job_id": None,
            "message": str(exc),
            "started_at": now,
            "finished_at": now,
            "selection_mode": "auto",
            "observed_candidate": candidate_name,
            "processed_candidate": candidate_name,
            "failed_candidate": candidate_name,
            "gate_base_sentinel": bool(previous.get("gate_base_sentinel")),
            "gate_superseded": list(previous.get("gate_superseded") or []),
        }
    _write_estado(panel, rid, estado)
    storage.append_audit(
        panel,
        storage.section_paths(rid)["audit"],
        "error",
        rid=rid,
        user=user,
        detail=str(exc),
    )
    return estado


def requires_auto_process(
    folder=None, datasets: Optional[List[Dict[str, Any]]] = None
) -> bool:
    panel = storage.get_folder(folder=folder)
    if datasets is None:
        datasets = gate.list_gate_datasets()
    for section in load_sections(folder=folder):
        if not section.get("activo", True):
            continue
        rid = section["seccion_id"]
        estado = _read_estado(panel, rid)
        status = _estado_status(estado)
        if status == ESTADO_PENDIENTE_SELECCION:
            continue
        if status == ESTADO_PROCESANDO:
            return True
        candidate = _latest_gate_candidate(
            rid, datasets=datasets, estado=estado, folder=folder
        )
        if not candidate:
            continue
        cand_name = candidate["name"]
        if status == ESTADO_ERROR:
            active = _active_gate_dataset(panel, rid, estado)
            failed = estado.get("failed_candidate") or active
            observed = estado.get("observed_candidate") or active
            if failed == cand_name or observed == cand_name:
                continue
            return True
        if status == ESTADO_LISTO:
            active = _active_gate_dataset(panel, rid, estado)
            if active == cand_name or estado.get("observed_candidate") == cand_name:
                continue
            return True
        return True
    return False


def has_processing(folder=None) -> bool:
    panel = storage.get_folder(folder=folder)
    for section in load_sections(folder=folder):
        if not section.get("activo", True):
            continue
        estado = _read_estado(panel, section["seccion_id"])
        if _estado_status(estado) == ESTADO_PROCESANDO:
            return True
    return False


def auto_process_pending(
    folder=None, user: str = "scenario_auto"
) -> List[Dict[str, Any]]:
    panel = storage.get_folder(folder=folder)
    datasets = gate.list_gate_datasets()
    actions: List[Dict[str, Any]] = []
    for section in load_sections(folder=folder):
        if not section.get("activo", True):
            continue
        rid = section["seccion_id"]
        estado = _read_estado(panel, rid)
        status = _estado_status(estado)
        if status == ESTADO_PENDIENTE_SELECCION:
            continue
        if status == ESTADO_PROCESANDO:
            try:
                estado = refresh_status(rid, folder=folder, datasets=datasets)
                status = _estado_status(estado)
            except Exception:
                continue
            if status in (ESTADO_PROCESANDO, ESTADO_PENDIENTE_SELECCION):
                continue
            if status == ESTADO_ERROR:
                _mark_error_candidate(estado)
                _write_estado(panel, rid, estado)
            elif status == ESTADO_LISTO:
                continue
        if status == ESTADO_ERROR:
            if not estado.get("failed_candidate"):
                _mark_error_candidate(estado)
                _write_estado(panel, rid, estado)
        active = _active_gate_dataset(panel, rid, estado)
        candidate = _latest_gate_candidate(
            rid, datasets=datasets, estado=estado, folder=folder
        )
        if not candidate:
            continue
        cand_name = candidate["name"]
        if status == ESTADO_ERROR and (
            estado.get("failed_candidate") == cand_name
            or estado.get("observed_candidate") == cand_name
        ):
            continue
        if status == ESTADO_LISTO:
            if active == cand_name or estado.get("observed_candidate") == cand_name:
                deleted = cleanup_gate_datasets(
                    rid, folder=folder, datasets=datasets
                )
                if deleted:
                    actions.append(
                        {
                            "seccion_id": rid,
                            "action": "cleanup",
                            "deleted": deleted,
                        }
                    )
                continue
        try:
            base_sentinel, superseded = _selection_gate_fields(
                rid,
                cand_name,
                estado,
                datasets,
                active=active,
                status=status,
                folder=folder,
            )
            _save_gate_selection(
                rid,
                candidate,
                user,
                folder=folder,
                auto=True,
                observed_candidate=cand_name,
                base_sentinel=base_sentinel,
                superseded=superseded,
            )
            execute(rid, folder=folder, user=user)
            actions.append(
                {
                    "seccion_id": rid,
                    "action": "executed",
                    "dataset": cand_name,
                }
            )
        except Exception as exc:
            _record_auto_failure(panel, rid, cand_name, exc, user)
            actions.append(
                {
                    "seccion_id": rid,
                    "action": "error",
                    "dataset": cand_name,
                    "error": str(exc),
                }
            )
    return actions


class TerminalAmbiguousError(ValueError):
    def __init__(self, candidates: Iterable[str], base_dataset: str) -> None:
        self.candidates = sorted(str(item) for item in candidates)
        self.base_dataset = base_dataset
        super().__init__(
            "Se detectaron varios datasets finales para {}: {}. "
            "Elige uno y guarda la seleccion.".format(
                base_dataset, ", ".join(self.candidates)
            )
        )


def _project(project=None):
    if project is not None:
        return project
    import dataiku  # type: ignore

    return dataiku.api_client().get_default_project()


def _graph_nodes(graph) -> Optional[Dict[str, Any]]:
    nodes = getattr(graph, "nodes", None)
    return nodes if isinstance(nodes, dict) else None


def _edges_from_graph(nodes: Dict[str, Any]) -> Dict[str, Set[str]]:
    adjacency: Dict[str, Set[str]] = {}
    for node in nodes.values():
        if not isinstance(node, dict) or node.get("type") != "COMPUTABLE_DATASET":
            continue
        ref = node.get("ref")
        if not ref:
            continue
        downstream: Set[str] = set()
        for recipe_key in node.get("successors") or []:
            recipe = nodes.get(recipe_key)
            if not isinstance(recipe, dict):
                continue
            for child_key in recipe.get("successors") or []:
                child = nodes.get(child_key)
                if not isinstance(child, dict):
                    continue
                if child.get("type") == "COMPUTABLE_DATASET":
                    child_ref = child.get("ref")
                    if child_ref:
                        downstream.add(str(child_ref))
        adjacency[str(ref)] = downstream
    return adjacency


def _recipe_refs(payload: Any) -> Set[str]:
    refs: Set[str] = set()
    if not isinstance(payload, dict):
        return refs
    for role in payload.values():
        if not isinstance(role, dict):
            continue
        for item in role.get("items") or []:
            ref = item.get("ref")
            if ref:
                refs.add(str(ref).split(".")[-1])
    return refs


def _edges_from_recipes(project) -> Dict[str, Set[str]]:
    adjacency: Dict[str, Set[str]] = {}
    try:
        recipes = project.list_recipes()
    except Exception:
        return adjacency
    for item in recipes:
        name = item.get("name") or item.get("ref")
        if not name:
            continue
        try:
            settings = project.get_recipe(name).get_settings()
            inputs = _recipe_refs(settings.get_recipe_inputs())
            outputs = _recipe_refs(settings.get_recipe_outputs())
        except Exception:
            continue
        for source in inputs:
            adjacency.setdefault(source, set()).update(outputs)
        for output in outputs:
            adjacency.setdefault(output, set())
    return adjacency


def _adjacency(project, base_dataset: str) -> Dict[str, Set[str]]:
    try:
        graph = project.get_flow().get_graph()
        nodes = _graph_nodes(graph)
        if nodes:
            adjacency = _edges_from_graph(nodes)
            if base_dataset in adjacency:
                return adjacency
    except Exception:
        pass
    return _edges_from_recipes(project)


def _reachable(adjacency: Dict[str, Set[str]], start: str) -> Set[str]:
    seen: Set[str] = set()
    stack = list(adjacency.get(start) or [])
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(adjacency.get(node) or [])
    return seen


def _candidates(adjacency: Dict[str, Set[str]], base_dataset: str) -> List[str]:
    reachable = _reachable(adjacency, base_dataset)
    return sorted(node for node in reachable if not adjacency.get(node))


def _build_timestamp(info) -> float:
    try:
        value = getattr(info, "last_build_end_time", None)
    except Exception:
        value = None
    if value is None:
        try:
            raw = info.get_raw()
            value = (raw.get("lastBuild") or {}).get("buildEndTime")
        except Exception:
            value = None
    if isinstance(value, datetime):
        try:
            return value.timestamp()
        except Exception:
            return 0.0
    if isinstance(value, (int, float)):
        numeric = float(value)
        return numeric / 1000.0 if numeric > 100000000000 else numeric
    return 0.0


def _tags(info) -> Set[str]:
    try:
        raw = info.get_raw()
    except Exception:
        return set()
    tags = raw.get("tags") or []
    if not tags:
        tags = (raw.get("metadata") or {}).get("tags") or []
    return {str(tag).lower() for tag in tags}


def _dataset_info(project, name: str) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "name": name,
        "build_ts": 0.0,
        "success": None,
        "tags": set(),
    }
    try:
        info = project.get_dataset(name).get_info()
        record["build_ts"] = _build_timestamp(info)
        try:
            record["success"] = getattr(info, "is_last_build_successful", None)
        except Exception:
            record["success"] = None
        record["tags"] = _tags(info)
    except Exception:
        pass
    return record


def _is_marked(record: Dict[str, Any]) -> bool:
    name = str(record.get("name") or "").lower()
    if any(name.endswith(suffix) for suffix in config.TERMINAL_SUFFIXES):
        return True
    return config.TERMINAL_TAG.lower() in record.get("tags", set())


def _select(candidates: List[Dict[str, Any]]):
    if len(candidates) == 1:
        return candidates[0], "auto"
    marked = [item for item in candidates if _is_marked(item)]
    pool = marked or candidates
    successful = [item for item in pool if item.get("success") is not False]
    if successful:
        pool = successful
    built = [item for item in pool if float(item.get("build_ts") or 0) > 0]
    if built:
        latest = max(float(item.get("build_ts") or 0) for item in built)
        newest = [
            item for item in built if float(item.get("build_ts") or 0) == latest
        ]
        if len(newest) == 1:
            return newest[0], "auto"
        pool = newest
    if len(pool) == 1:
        return pool[0], "auto"
    return None, "ambiguous"


def resolve_terminal(
    base_dataset: str, override: Optional[str] = None, project=None
) -> Dict[str, Any]:
    project = _project(project)
    base = str(base_dataset or "").strip()
    if not base:
        raise ValueError("No se indico el dataset base del reporte.")

    override = str(override or "").strip()
    if override:
        try:
            dataset = project.get_dataset(override)
            get_info = getattr(dataset, "get_info", None)
            if callable(get_info):
                get_info()
        except Exception as exc:
            raise ValueError(
                "El dataset terminal configurado no existe: {}".format(override)
            ) from exc
        return {
            "dataset_terminal": override,
            "dataset_candidates": [override],
            "resolution": "override",
        }

    adjacency = _adjacency(project, base)
    candidates = _candidates(adjacency, base)
    if not candidates:
        return {
            "dataset_terminal": base,
            "dataset_candidates": [base],
            "resolution": "fallback",
        }

    infos = [_dataset_info(project, name) for name in candidates]
    chosen, resolution = _select(infos)
    names = sorted(item["name"] for item in infos)
    if chosen is None:
        raise TerminalAmbiguousError(names, base)
    return {
        "dataset_terminal": chosen["name"],
        "dataset_candidates": names,
        "resolution": resolution,
    }
