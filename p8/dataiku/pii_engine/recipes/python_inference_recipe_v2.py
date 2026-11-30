# -*- coding: utf-8 -*-
"""Dataiku Python recipe: infiere PII sin `DataikuAdapter` (version 2).

Alternativa a `python_inference_recipe.py` que resuelve los tres `model.pkl` con
rutas explicitas (constantes al inicio o variables de entorno) y llama
directamente a `PIIAnalyzer` y `MetadataNameAnalyzer`.

- `MODE = "content"`: analiza el contenido de cada columna con `PIIAnalyzer` y
  escribe el contrato `ColumnResult`.
- `MODE = "metadata"`: analiza nombres de columna/elemento con
  `MetadataNameAnalyzer` y escribe el contrato `MetadataPrediction`.

Consume la misma muestra que la receta original (`INPUT_SAMPLE_DATASET`); no
usa Spark ni el adaptador de Dataiku. El muestreo de filas lo prepara la receta
PySpark de muestreo; aqui solo se muestrean valores unicos por columna.
Debe ejecutarse en un code env compatible con los `model.pkl`
(scikit-learn 1.6.1).
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path
from typing import Any, List, Optional

import pandas as pd
import yaml

import dataiku

from pii_engine.core.analyzer import PIIAnalyzer
from pii_engine.core.metadata import MetadataNameAnalyzer
from pii_engine.core.name_models import NameModelPredictor
from pii_engine.core.schema import ENGINE_VERSION
from pii_engine.recognizers.registry import DEFAULT_CONFIG_DIR

INPUT_SAMPLE_DATASET = "pii_sample_data_test_final_2_copy"
ORIGINAL_DATASET = "data_test_final_2_copy"
OUTPUT_DATASET = "pii_results_test"

INPUT_SAMPLE_DATASET = os.environ.get(
    "DKU_INPUT_0_DATASET_ID", INPUT_SAMPLE_DATASET
)
OUTPUT_DATASET = os.environ.get("DKU_OUTPUT_0_DATASET_ID", OUTPUT_DATASET)
MODE = os.environ.get("PII_RECIPE_MODE", "content").strip().lower()
ORIGINAL_DATASET = os.environ.get("PII_ORIGINAL_DATASET", ORIGINAL_DATASET)

BINARY_MODEL_PATH = os.environ.get(
    "PII_BINARY_MODEL_PATH",
    "/dataiku/dss_data/managed_folders/DSS_PII/sv35BzIv/model.pkl",
)
ENTITY_MODEL_PATH = os.environ.get(
    "PII_ENTITY_MODEL_PATH",
    "/dataiku/dss_data/managed_folders/DSS_PII/26orYGij/model.pkl",
)
CONTENT_MODEL_PATH = os.environ.get(
    "PII_CONTENT_MODEL_PATH",
    "/dataiku/dss_data/managed_folders/DSS_PII/2TvdM80q/model.pkl",
)
STRICT_MODELS = os.environ.get("PII_STRICT_MODELS", "1").strip().lower() not in {
    "0",
    "false",
    "no",
}

NAME_COLUMN = os.environ.get("PII_NAME_COLUMN", "")
TABLE_COLUMN = os.environ.get("PII_TABLE_COLUMN", "dataset")
METADATA_USE_ENTITY_MODEL = os.environ.get(
    "PII_METADATA_USE_ENTITY_MODEL", "1"
).strip().lower() not in {"0", "false", "no"}
METADATA_ALLOW_REGEX_FALLBACK = os.environ.get(
    "PII_METADATA_ALLOW_REGEX_FALLBACK", "1"
).strip().lower() not in {"0", "false", "no"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return int(default)
    return int(str(value).strip())


COLUMN_SAMPLE_SIZE = _env_int("PII_COLUMN_SAMPLE_SIZE", 500)
SAMPLING_SEED = _env_int("PII_SAMPLE_SEED", 42)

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

_MODEL_FILENAMES = ("model.pkl", "model.joblib")


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _resolve_model_path(
    raw_path: str,
    label: str,
    strict: Optional[bool] = None,
) -> Optional[Path]:
    enforce = STRICT_MODELS if strict is None else bool(strict)
    text = str(raw_path or "").strip()
    if not text:
        if enforce:
            raise FileNotFoundError("%s esta vacio; configure la ruta del modelo" % label)
        _log("%s vacio; se omite" % label)
        return None

    candidate = Path(text).expanduser()
    if candidate.is_dir():
        for name in _MODEL_FILENAMES:
            model_file = candidate / name
            if model_file.is_file():
                return model_file
        candidate = candidate / _MODEL_FILENAMES[0]

    if candidate.is_file():
        return candidate

    if enforce:
        raise FileNotFoundError(
            "%s no existe o no contiene %s: %r"
            % (label, _MODEL_FILENAMES[0], text)
        )
    _log("%s no encontrado (%r); se omite" % (label, text))
    return None


def _load_thresholds_config() -> dict:
    path = DEFAULT_CONFIG_DIR / "thresholds.yaml"
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        _log(
            "no se pudo cargar thresholds.yaml (%s: %s)"
            % (type(exc).__name__, exc)
        )
        return {}


def _build_content_analyzer() -> PIIAnalyzer:
    binary = _resolve_model_path(BINARY_MODEL_PATH, "BINARY_MODEL_PATH")
    entity = _resolve_model_path(ENTITY_MODEL_PATH, "ENTITY_MODEL_PATH")
    content = _resolve_model_path(CONTENT_MODEL_PATH, "CONTENT_MODEL_PATH")
    _log(
        "modelos content: binary=%s entity=%s content=%s"
        % (binary, entity, content)
    )
    return PIIAnalyzer(
        binary_model_bundle=binary,
        entity_model_bundle=entity,
        content_model_path=content,
    )


def _build_metadata_analyzer() -> MetadataNameAnalyzer:
    binary = _resolve_model_path(
        BINARY_MODEL_PATH, "BINARY_MODEL_PATH", strict=False
    )
    entity = _resolve_model_path(
        ENTITY_MODEL_PATH, "ENTITY_MODEL_PATH", strict=False
    )
    if not METADATA_USE_ENTITY_MODEL:
        entity = None

    if binary is None and entity is None and not METADATA_ALLOW_REGEX_FALLBACK:
        raise FileNotFoundError(
            "No se encontraron modelos de nombre (binario/entidad) y "
            "PII_METADATA_ALLOW_REGEX_FALLBACK esta deshabilitado"
        )

    cfg = _load_thresholds_config()
    name_cfg = cfg.get("name_models", {}) or {}
    name_resolution_cfg = cfg.get("name_resolution", {}) or {}

    predictor = NameModelPredictor(
        binary_bundle=binary,
        entity_bundle=entity,
        binary_threshold=float(name_cfg.get("binary_threshold", 0.409)),
        entity_min_confidence=float(name_cfg.get("entity_min_confidence", 0.45)),
        name_resolution_cfg=name_resolution_cfg,
    )
    _log(
        "modelos metadata: binary=%s entity=%s" % (binary, entity)
    )
    return MetadataNameAnalyzer(predictor)


def _results_to_dataframe(results: List[Any]) -> pd.DataFrame:
    rows = [result.to_dict() for result in results]
    if not rows:
        return pd.DataFrame(columns=RESULT_COLUMNS)
    return pd.DataFrame(rows).reindex(columns=RESULT_COLUMNS)


def _metadata_row(prediction: Any, analyzer: Any, table: str) -> dict:
    item = prediction.to_dict()
    item["table"] = table
    item["column"] = item.pop("element")
    item["pii"] = item.pop("is_pii")
    item["engine_version"] = ENGINE_VERSION
    item["model_version"] = analyzer.model_version_tag
    return item


def _metadata_from_names(
    source: pd.DataFrame,
    column: str,
    analyzer: Any,
) -> pd.DataFrame:
    if TABLE_COLUMN and TABLE_COLUMN in source.columns:
        unique = source[[TABLE_COLUMN, column]].dropna().drop_duplicates()
    else:
        unique = source[[column]].dropna().drop_duplicates()
        unique[TABLE_COLUMN or "table"] = ORIGINAL_DATASET

    names = [str(value).strip() for value in unique[column].tolist()]
    predictions = analyzer.predict(names)
    rows = []
    for _, record in unique.iterrows():
        name = str(record[column]).strip()
        prediction = predictions.get(name)
        if prediction is None:
            continue
        if TABLE_COLUMN and TABLE_COLUMN in unique.columns:
            table = str(record[TABLE_COLUMN])
        else:
            table = ORIGINAL_DATASET
        rows.append(_metadata_row(prediction, analyzer, table))

    if not rows:
        return pd.DataFrame(columns=METADATA_COLUMNS)
    return pd.DataFrame(rows).reindex(columns=METADATA_COLUMNS)


def _metadata_to_dataframe(frame: pd.DataFrame, analyzer: Any) -> pd.DataFrame:
    if frame is None:
        return pd.DataFrame(columns=METADATA_COLUMNS)
    if NAME_COLUMN and NAME_COLUMN in frame.columns:
        return _metadata_from_names(frame, NAME_COLUMN, analyzer)

    rows = []
    for column in [str(name) for name in frame.columns]:
        prediction = analyzer.predict([column]).get(column)
        if prediction is None:
            continue
        rows.append(_metadata_row(prediction, analyzer, ORIGINAL_DATASET))
    if not rows:
        return pd.DataFrame(columns=METADATA_COLUMNS)
    return pd.DataFrame(rows).reindex(columns=METADATA_COLUMNS)


def main() -> None:
    if MODE not in {"content", "metadata"}:
        raise ValueError("MODE debe ser 'content' o 'metadata'")

    _log("pii_engine python inference v2 recipe: inicio (mode=%s)" % MODE)
    _log("python: %s" % sys.version.replace("\n", " "))

    import sklearn

    _log("sklearn: %s" % sklearn.__version__)

    sample_df = dataiku.Dataset(INPUT_SAMPLE_DATASET).get_dataframe()
    _log("sample: %s" % (sample_df.shape,))

    if MODE == "metadata":
        analyzer = _build_metadata_analyzer()
        output_df = _metadata_to_dataframe(sample_df, analyzer)
    else:
        analyzer = _build_content_analyzer()
        if sample_df.empty:
            _log("muestra vacia; se escribira salida vacia")
            output_df = pd.DataFrame(columns=RESULT_COLUMNS)
        else:
            results = analyzer.analyze(
                data=sample_df,
                table_meta=ORIGINAL_DATASET,
                sample_size=COLUMN_SAMPLE_SIZE,
                seed=SAMPLING_SEED,
            )
            _log("results: %d" % len(results))
            output_df = _results_to_dataframe(results)

    dataiku.Dataset(OUTPUT_DATASET).write_with_schema(output_df)
    _log("written: %d" % len(output_df))


try:
    main()
except Exception:
    print(traceback.format_exc(), file=sys.stderr, flush=True)
    raise
