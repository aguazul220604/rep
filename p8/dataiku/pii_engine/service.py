# -*- coding: utf-8 -*-
"""Núcleo de servicio compartido por el CLI y la API REST.

Resuelve los modelos desde rutas locales (sin depender de Dataiku) o desde
managed folders (cuando se ejecuta dentro de DSS) y expone operaciones de alto
nivel para analizar contenido, metadata y estado del motor.
"""
from __future__ import annotations

import importlib.metadata as importlib_metadata
import os
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Optional

import pandas as pd

from pii_engine.adapters.dataiku_adapter import (
    DEFAULT_CHUNK_SIZE,
    LocalModelProvider,
    LocalSourceReader,
    PIIAdapter,
)
from pii_engine.core.schema import ENGINE_VERSION

RESULT_COLUMNS = [
    "table",
    "column",
    "pii",
    "prob_pii",
    "entity",
    "prob_entity",
    "evidence",
    "match_rate",
    "sample_size",
    "needs_review",
    "classification",
    "engine_version",
    "model_version",
    "config_version",
    "schema_version",
]

METADATA_COLUMNS = [
    "table",
    "column",
    "pii",
    "prob_pii",
    "entity",
    "prob_entity",
    "needs_review",
    "source",
    "score_binary",
    "regex_entity",
    "entity_top1",
    "abstained",
    "classification",
    "evaluable",
    "normalized_name",
    "engine_version",
    "model_version",
]

_BOOL_RESULT_COLUMNS = {"pii", "needs_review"}
_FLOAT_RESULT_COLUMNS = {"prob_pii", "prob_entity", "match_rate"}
_INT_RESULT_COLUMNS = {"sample_size", "classification"}
_MODEL_FILENAMES = ("model.pkl", "model.joblib")
_VALID_BACKENDS = {"auto", "local", "dataiku"}
_UNLIMITED_TOKENS = {
    "",
    "0",
    "none",
    "null",
    "unlimited",
    "sin_limite",
    "sin límite",
    "sin limite",
}


def _clean_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _env(name: str, default: str = "") -> str:
    return _clean_str(os.environ.get(name), default)


def _env_bool(name: str, default: bool = True) -> bool:
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return bool(default)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "y", "si", "sí"}:
        return True
    if text in {"0", "false", "no", "off", "n"}:
        return False
    return bool(default)


def _optional_int(value: Any, default: Optional[int]) -> Optional[int]:
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in _UNLIMITED_TOKENS:
        return None
    try:
        parsed = int(float(text))
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else None


def _optional_float(value: Any, default: Optional[float]) -> Optional[float]:
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in _UNLIMITED_TOKENS:
        return None
    try:
        parsed = float(text)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else None


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return int(default)
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return int(default)


def _env_optional_int(name: str, default: Optional[int]) -> Optional[int]:
    if name not in os.environ:
        return default
    return _optional_int(os.environ.get(name), default)


def _env_optional_float(name: str, default: Optional[float]) -> Optional[float]:
    if name not in os.environ:
        return default
    return _optional_float(os.environ.get(name), default)


@dataclass
class EngineSettings:
    backend: str = "auto"
    binary_model_path: Optional[str] = None
    entity_model_path: Optional[str] = None
    content_model_path: Optional[str] = None
    binary_folder: str = "model_binary_v1"
    entity_folder: str = "model_entity_v1"
    content_folder: str = "model_content_v1"
    model_filename: str = "model.pkl"
    strict_models: bool = True
    sampling_mode: str = "random"
    sampling_seed: int = 42
    row_ratio: Optional[float] = 0.02
    row_min_rows: Optional[int] = None
    row_max_rows: Optional[int] = 5000
    chunk_size: int = DEFAULT_CHUNK_SIZE

    @classmethod
    def from_env(cls) -> "EngineSettings":
        return cls(
            backend=_env("PII_MODEL_BACKEND", "auto").lower(),
            binary_model_path=_env("PII_BINARY_MODEL_PATH") or None,
            entity_model_path=_env("PII_ENTITY_MODEL_PATH") or None,
            content_model_path=_env("PII_CONTENT_MODEL_PATH") or None,
            binary_folder=_env("PII_BINARY_FOLDER", "model_binary_v1"),
            entity_folder=_env("PII_ENTITY_FOLDER", "model_entity_v1"),
            content_folder=_env("PII_CONTENT_FOLDER", "model_content_v1"),
            model_filename=_env("PII_MODEL_FILENAME", "model.pkl"),
            strict_models=_env_bool("PII_STRICT_MODELS", True),
            sampling_mode=_env("PII_SAMPLING_MODE", "random").lower(),
            sampling_seed=_env_int("PII_SAMPLE_SEED", 42),
            row_ratio=_env_optional_float("PII_SAMPLE_RATIO", 0.02),
            row_min_rows=_env_optional_int("PII_SAMPLE_MIN_ROWS", None),
            row_max_rows=_env_optional_int("PII_MAX_READ_ROWS", 5000),
            chunk_size=_env_int("PII_CHUNK_SIZE", DEFAULT_CHUNK_SIZE),
        )


def _has_local_models(settings: EngineSettings) -> bool:
    return any(
        (
            settings.binary_model_path,
            settings.entity_model_path,
            settings.content_model_path,
        )
    )


def _resolve_model_file(
    raw_path: Any,
    model_filename: str,
) -> Optional[str]:
    text = _clean_str(raw_path)
    if not text:
        return None
    candidate = Path(text).expanduser()
    if candidate.is_dir():
        for name in _MODEL_FILENAMES:
            model_file = candidate / name
            if model_file.is_file():
                return str(model_file)
        candidate = candidate / model_filename
    if not candidate.is_file():
        raise FileNotFoundError("Modelo no encontrado: %r" % text)
    return str(candidate)


def build_adapter(settings: Optional[EngineSettings] = None) -> PIIAdapter:
    settings = settings or EngineSettings.from_env()
    backend = _clean_str(settings.backend, "auto").lower()
    if backend not in _VALID_BACKENDS:
        raise ValueError(
            "backend debe ser 'auto', 'local' o 'dataiku', recibido %r" % backend
        )

    use_local = backend == "local" or (
        backend == "auto" and _has_local_models(settings)
    )

    source_reader = LocalSourceReader(
        max_read_rows=settings.row_max_rows,
        sampling_mode=settings.sampling_mode,
        sampling_seed=settings.sampling_seed,
        chunk_size=settings.chunk_size,
        row_ratio=settings.row_ratio,
        row_min_rows=settings.row_min_rows,
        row_max_rows=settings.row_max_rows,
    )

    if use_local:
        provider = LocalModelProvider(
            binary_bundle=_resolve_model_file(
                settings.binary_model_path, settings.model_filename
            ),
            entity_bundle=_resolve_model_file(
                settings.entity_model_path, settings.model_filename
            ),
            content_model_path=_resolve_model_file(
                settings.content_model_path, settings.model_filename
            ),
        )
        return PIIAdapter(model_provider=provider, source_reader=source_reader)

    from pii_engine.adapters.dataiku_adapter import DataikuAdapter

    return DataikuAdapter(
        binary_folder=settings.binary_folder,
        entity_folder=settings.entity_folder,
        content_folder=settings.content_folder,
        model_filename=settings.model_filename,
        max_read_rows=settings.row_max_rows,
        sampling_mode=settings.sampling_mode,
        sampling_seed=settings.sampling_seed,
        row_ratio=settings.row_ratio,
        row_min_rows=settings.row_min_rows,
        row_max_rows=settings.row_max_rows,
        strict_models=settings.strict_models,
    )


def runtime_versions() -> dict:
    versions = {"python": platform.python_version()}
    for dist in (
        "scikit-learn",
        "lightgbm",
        "numpy",
        "scipy",
        "pandas",
        "joblib",
        "pyarrow",
        "cloudpickle",
    ):
        try:
            versions[dist] = importlib_metadata.version(dist)
        except Exception:
            versions[dist] = None
    return versions


def _normalize_result_frame(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.reindex(columns=RESULT_COLUMNS).copy()
    for column in RESULT_COLUMNS:
        if column in _BOOL_RESULT_COLUMNS:
            out[column] = out[column].map(
                lambda value: bool(value)
                if value is not None and not pd.isna(value)
                else False
            ).astype(bool)
        elif column in _FLOAT_RESULT_COLUMNS:
            out[column] = (
                pd.to_numeric(out[column], errors="coerce")
                .fillna(0.0)
                .astype(float)
            )
        elif column in _INT_RESULT_COLUMNS:
            out[column] = (
                pd.to_numeric(out[column], errors="coerce")
                .fillna(0)
                .astype("int64")
            )
        else:
            out[column] = out[column].where(out[column].notna(), "").astype(str)
    return out


def content_results_to_dataframe(results: Iterable[Any]) -> pd.DataFrame:
    rows = [result.to_dict() for result in results or []]
    if not rows:
        return pd.DataFrame(columns=RESULT_COLUMNS)
    return _normalize_result_frame(pd.DataFrame(rows))


def metadata_predictions_to_dataframe(
    predictions: Mapping[str, Any],
    analyzer: Any,
    table_name: str = "metadata",
) -> pd.DataFrame:
    model_version = getattr(analyzer, "model_version_tag", "metadata")
    rows: List[dict] = []
    for name, prediction in (predictions or {}).items():
        if prediction is None:
            continue
        item = prediction.to_dict()
        item["table"] = table_name
        item["column"] = item.pop("element", name)
        item["pii"] = item.pop("is_pii", False)
        item["engine_version"] = ENGINE_VERSION
        item["model_version"] = model_version
        rows.append(item)
    if not rows:
        return pd.DataFrame(columns=METADATA_COLUMNS)
    return pd.DataFrame(rows).reindex(columns=METADATA_COLUMNS)


def run_content_dataframe(
    adapter: PIIAdapter,
    data: Any,
    table_name: str = "dataframe",
    sample_size: Optional[int] = None,
    seed: Optional[int] = None,
    apply_row_sampling: bool = False,
) -> pd.DataFrame:
    results = adapter.analyze_dataframe(
        data,
        table_name=table_name or "dataframe",
        sample_size=sample_size,
        seed=seed,
        apply_row_sampling=apply_row_sampling,
    )
    return content_results_to_dataframe(results)


def run_content_file(
    adapter: PIIAdapter,
    file_obj: Any,
    filename: str,
    sample_size: Optional[int] = None,
    seed: Optional[int] = None,
    sheet: Optional[Any] = None,
) -> pd.DataFrame:
    results = adapter.analyze_file(
        file_obj,
        filename,
        sample_size=sample_size,
        seed=seed,
        sheet=sheet,
    )
    return content_results_to_dataframe(results)


def run_metadata(
    adapter: PIIAdapter,
    names: Iterable[Any],
    table_name: str = "metadata",
) -> pd.DataFrame:
    analyzer = adapter.build_metadata_analyzer()
    unique: List[str] = []
    seen = set()
    for raw in names or []:
        text = "" if raw is None else str(raw).strip()
        if text and text not in seen:
            seen.add(text)
            unique.append(text)
    predictions = analyzer.predict(unique) if unique else {}
    return metadata_predictions_to_dataframe(predictions, analyzer, table_name)


def read_file_dataframe(
    adapter: PIIAdapter,
    file_obj: Any,
    filename: str,
    sheet: Optional[Any] = None,
) -> pd.DataFrame:
    reader = getattr(adapter, "source_reader", None)
    loader = getattr(reader, "load_file", None)
    if not callable(loader):
        raise RuntimeError("El adaptador actual no soporta lectura de archivos")
    return loader(file_obj, filename, sheet=sheet)


def health(adapter: PIIAdapter) -> dict:
    try:
        info = adapter.health()
    except Exception as exc:
        return {
            "status": "error",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "versions": runtime_versions(),
        }
    info = dict(info or {})
    info.setdefault("engine_version", ENGINE_VERSION)
    info["versions"] = runtime_versions()
    return info


__all__ = [
    "EngineSettings",
    "RESULT_COLUMNS",
    "METADATA_COLUMNS",
    "build_adapter",
    "runtime_versions",
    "content_results_to_dataframe",
    "metadata_predictions_to_dataframe",
    "run_content_dataframe",
    "run_content_file",
    "run_metadata",
    "read_file_dataframe",
    "health",
]
