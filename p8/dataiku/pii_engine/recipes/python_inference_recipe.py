# -*- coding: utf-8 -*-
"""Dataiku Python recipe: infiere PII por contenido o por nombre de columna.

Lee el dataset intermedio generado por `pyspark_sample_recipe.py`, resuelve los
modelos desde managed folders con `DataikuAdapter` y escribe los resultados.
Soporta dos modos:

- `MODE = "content"`: analiza el contenido de cada columna y escribe el
  contrato `ColumnResult` (una fila por columna).
- `MODE = "metadata"`: analiza los nombres de columna/elemento y escribe el
  contrato `MetadataPrediction` (una fila por nombre).

Ambos modos consumen la misma muestra generada por Spark; en `metadata` los
nombres de columna se conservan aunque la muestra tenga pocas filas. Por
defecto se analizan los nombres de columna; para una tabla de metadata con una
columna de nombres, definir `PII_NAME_COLUMN` (por ejemplo `name`). Debe
ejecutarse en un code env compatible con los `model.pkl` (scikit-learn 1.6.1).
No usa Spark.
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path
from typing import Any, List

import pandas as pd

import dataiku

from pii_engine.adapters.dataiku_adapter import DataikuAdapter
from pii_engine.core.schema import ENGINE_VERSION

INPUT_SAMPLE_DATASET = "pii_sample_data_test_final_2_copy"
ORIGINAL_DATASET = "data_test_final_2_copy"
OUTPUT_DATASET = "pii_results_test"

INPUT_SAMPLE_DATASET = os.environ.get(
    "DKU_INPUT_0_DATASET_ID", INPUT_SAMPLE_DATASET
)
OUTPUT_DATASET = os.environ.get("DKU_OUTPUT_0_DATASET_ID", OUTPUT_DATASET)
MODE = os.environ.get("PII_RECIPE_MODE", "content").strip().lower()
ORIGINAL_DATASET = os.environ.get("PII_ORIGINAL_DATASET", ORIGINAL_DATASET)

MODEL_PROJECT_KEY = os.environ.get("PII_MODEL_PROJECT", "")
BINARY_FOLDER = os.environ.get("PII_BINARY_FOLDER", "model_binary_v1")
ENTITY_FOLDER = os.environ.get("PII_ENTITY_FOLDER", "model_entity_v1")
CONTENT_FOLDER = os.environ.get("PII_CONTENT_FOLDER", "model_content_v1")
MODEL_FILENAME = os.environ.get("PII_MODEL_FILENAME", "model.pkl")
STRICT_MODELS = True


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return int(default)
    return int(str(value).strip())


COLUMN_SAMPLE_SIZE = _env_int("PII_COLUMN_SAMPLE_SIZE", 500)
SAMPLING_SEED = _env_int("PII_SAMPLE_SEED", 42)

NAME_COLUMN = os.environ.get("PII_NAME_COLUMN", "")
TABLE_COLUMN = os.environ.get("PII_TABLE_COLUMN", "dataset")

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


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _managed_folders(project_key: str) -> List[dict]:
    try:
        client = dataiku.api_client()
        project = (
            client.get_project(project_key)
            if project_key
            else client.get_default_project()
        )
        return list(project.list_managed_folders() or [])
    except Exception as exc:
        _log(
            "no se pudieron listar managed folders (%s: %s)"
            % (type(exc).__name__, exc)
        )
        return []


def _folder_id_for(ref: str, folders: List[dict]) -> str:
    for item in folders:
        folder_id = str(item.get("id") or "")
        folder_name = str(item.get("name") or "")
        if ref in {folder_id, folder_name}:
            return folder_id
    return ""


def _resolve_folder(ref: str, folders: List[dict]) -> tuple:
    project_prefix = "%s." % MODEL_PROJECT_KEY if MODEL_PROJECT_KEY else ""
    candidates = [ref]
    folder_id = _folder_id_for(ref, folders)
    if folder_id and folder_id != ref:
        candidates.append(folder_id)

    last_ref = ""
    for candidate in candidates:
        qualified = project_prefix + candidate
        try:
            folder = dataiku.Folder(qualified)
            last_ref = qualified
            get_path = getattr(folder, "get_path", None)
            if callable(get_path):
                root = Path(get_path())
                model_file = root if root.is_file() else root / MODEL_FILENAME
                if model_file.is_file():
                    return str(model_file), qualified
        except Exception as exc:
            _log(
                "folder %r no se pudo abrir (%s: %s)"
                % (qualified, type(exc).__name__, exc)
            )
    return None, last_ref or (project_prefix + ref)


def _resolve_model_refs() -> dict:
    folders = _managed_folders(MODEL_PROJECT_KEY)
    candidates = {
        "binary": BINARY_FOLDER,
        "entity": ENTITY_FOLDER,
        "content": CONTENT_FOLDER,
    }
    resolved = {}
    unresolved = []
    for label, ref in candidates.items():
        path, folder_ref = _resolve_folder(ref, folders)
        if path is not None:
            resolved[label] = path
            _log("modelo %s resuelto: %s" % (label, path))
        else:
            resolved[label] = folder_ref
            unresolved.append("%s=%r" % (label, folder_ref))

    if unresolved:
        _log(
            "modelos no resueltos por ruta: %s" % ", ".join(unresolved)
        )
        available = [
            "%s(%s)" % (item.get("name"), item.get("id"))
            for item in folders
        ]
        if available:
            _log("managed folders disponibles: %s" % ", ".join(available))
    return resolved


def _build_adapter() -> DataikuAdapter:
    refs = _resolve_model_refs()
    return DataikuAdapter(
        binary_folder=refs["binary"],
        entity_folder=refs["entity"],
        content_folder=refs["content"],
        model_filename=MODEL_FILENAME,
        strict_models=STRICT_MODELS,
    )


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


def _content_to_dataframe(sample_df: pd.DataFrame, adapter: DataikuAdapter) -> pd.DataFrame:
    if sample_df.empty:
        _log("muestra vacia; se escribira salida vacia")
        return pd.DataFrame(columns=RESULT_COLUMNS)

    results = adapter.analyze_dataframe(
        sample_df,
        table_name=ORIGINAL_DATASET,
        sample_size=COLUMN_SAMPLE_SIZE,
        seed=SAMPLING_SEED,
        apply_row_sampling=False,
    )
    _log("results: %d" % len(results))
    return _results_to_dataframe(results)


def main() -> None:
    if MODE not in {"content", "metadata"}:
        raise ValueError("MODE debe ser 'content' o 'metadata'")

    _log("pii_engine python inference recipe: inicio (mode=%s)" % MODE)
    _log("python: %s" % sys.version.replace("\n", " "))

    import sklearn

    _log("sklearn: %s" % sklearn.__version__)

    sample_df = dataiku.Dataset(INPUT_SAMPLE_DATASET).get_dataframe()
    _log("sample: %s" % (sample_df.shape,))
    _log(
        "model folders: project=%r binary=%r entity=%r content=%r file=%r"
        % (
            MODEL_PROJECT_KEY,
            BINARY_FOLDER,
            ENTITY_FOLDER,
            CONTENT_FOLDER,
            MODEL_FILENAME,
        )
    )

    adapter = _build_adapter()
    if MODE == "metadata":
        analyzer = adapter.build_metadata_analyzer()
        output_df = _metadata_to_dataframe(sample_df, analyzer)
    else:
        output_df = _content_to_dataframe(sample_df, adapter)

    dataiku.Dataset(OUTPUT_DATASET).write_with_schema(output_df)
    _log("written: %d" % len(output_df))


try:
    main()
except Exception:
    print(traceback.format_exc(), file=sys.stderr, flush=True)
    raise
