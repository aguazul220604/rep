# -*- coding: utf-8 -*-
"""Dataiku PySpark recipe consolidada: muestrea e infiere PII en una sola receta.

Reemplaza el flujo de dos pasos `pyspark_sample_recipe.py` +
`python_inference_recipe.py`. Spark lee y muestrea; la inferencia corre en el
driver con `pii_engine` sobre una muestra acotada. Soporta dos modos con el
switch `MODE`:

- `MODE = "content"`: una fila por columna con el contrato `ColumnResult`.
- `MODE = "metadata"`: una fila por nombre con `MetadataPrediction`.

Requisito de entorno: el code env PySpark debe incluir `pyspark` y las
dependencias del motor (`scikit-learn==1.6.1`, `lightgbm`, `polars`, `joblib`,
`PyYAML`, `cloudpickle`, `numpy`, `scipy`, `pandas`). La version de scikit-learn
debe coincidir con la usada al serializar los `model.pkl`; de lo contrario la
carga en el driver puede terminar en SIGSEGV.

Si Spark falla o la muestra queda vacia, el modo `content` cae automaticamente
al lector por chunks de Dataiku. El modo `metadata` no usa Spark para evitar
shuffles: lee nombres de columna del esquema o, si `NAME_COLUMN` esta definido,
los valores unicos de esa columna con la API de Dataiku.

Variables de configuracion al inicio del archivo.
"""
from __future__ import annotations

import math
import os
import sys
import traceback
from pathlib import Path
from typing import Any, List, Optional

import pandas as pd

import dataiku
from dataiku import spark as dkuspark
from pyspark.sql import SparkSession
from pyspark.sql.types import (
    BooleanType,
    DoubleType,
    LongType,
    StringType,
    StructField,
    StructType,
)

from pii_engine.adapters.dataiku_adapter import DataikuAdapter
from pii_engine.core.schema import ENGINE_VERSION

INPUT_DATASET = "data_test_final_2_copy"
OUTPUT_DATASET = "pii_results_test"

INPUT_DATASET = os.environ.get("DKU_INPUT_0_DATASET_ID", INPUT_DATASET)
OUTPUT_DATASET = os.environ.get("DKU_OUTPUT_0_DATASET_ID", OUTPUT_DATASET)
MODE = os.environ.get("PII_RECIPE_MODE", "content").strip().lower()
ORIGINAL_DATASET = os.environ.get("PII_ORIGINAL_DATASET", INPUT_DATASET)

INPUT_MODE = "dataiku"
PARQUET_PATH = ""

SAMPLING_MODE = "random"
SAMPLING_STRATEGY = "fraction"
COUNT_METHOD = "rdd"
ROW_RATIO = 0.02
ROW_MIN_ROWS: Optional[int] = None
ROW_MAX_ROWS: Optional[int] = 5000
USE_EXACT_ROW_COUNT = False
SAMPLING_SEED = 42

COLUMN_SAMPLE_SIZE = 500
CONVERT_MODE = "collect"
DISABLE_ARROW = True
PREFER_SPARK = True

MODEL_PROJECT_KEY = os.environ.get("PII_MODEL_PROJECT", "")
BINARY_FOLDER = os.environ.get("PII_BINARY_FOLDER", "model_binary_v1")
ENTITY_FOLDER = os.environ.get("PII_ENTITY_FOLDER", "model_entity_v1")
CONTENT_FOLDER = os.environ.get("PII_CONTENT_FOLDER", "model_content_v1")
MODEL_FILENAME = os.environ.get("PII_MODEL_FILENAME", "model.pkl")
STRICT_MODELS = os.environ.get("PII_STRICT_MODELS", "1").strip().lower() not in {
    "0",
    "false",
    "no",
}

NAME_COLUMN = os.environ.get("PII_NAME_COLUMN", "")
TABLE_COLUMN = os.environ.get("PII_TABLE_COLUMN", "dataset")

OUTPUT_WRITER = "pandas"
LOG_SPARK_PLAN = True
LOG_SAMPLE_ROWS = False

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

RESULT_SPARK_SCHEMA = StructType(
    [
        StructField("table", StringType(), True),
        StructField("column", StringType(), True),
        StructField("pii", BooleanType(), True),
        StructField("prob_pii", DoubleType(), True),
        StructField("entity", StringType(), True),
        StructField("prob_entity", DoubleType(), True),
        StructField("evidence", StringType(), True),
        StructField("match_rate", DoubleType(), True),
        StructField("sample_size", LongType(), True),
        StructField("needs_review", BooleanType(), True),
        StructField("classification", LongType(), True),
        StructField("engine_version", StringType(), True),
        StructField("model_version", StringType(), True),
        StructField("config_version", StringType(), True),
        StructField("schema_version", StringType(), True),
    ]
)

_BOOL_RESULT_COLUMNS = {"pii", "needs_review"}
_FLOAT_RESULT_COLUMNS = {"prob_pii", "prob_entity", "match_rate"}
_INT_RESULT_COLUMNS = {"sample_size", "classification"}


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _validate_config() -> None:
    if MODE not in {"content", "metadata"}:
        raise ValueError("MODE debe ser 'content' o 'metadata'")
    if INPUT_MODE not in {"dataiku", "parquet"}:
        raise ValueError("INPUT_MODE debe ser 'dataiku' o 'parquet'")
    if INPUT_MODE == "parquet" and not PARQUET_PATH:
        raise ValueError("PARQUET_PATH es obligatorio cuando INPUT_MODE='parquet'")
    mode = str(SAMPLING_MODE).strip().lower()
    if mode not in {"head", "random"}:
        raise ValueError("SAMPLING_MODE debe ser 'head' o 'random'")
    strategy = str(SAMPLING_STRATEGY).strip().lower()
    if strategy not in {"fraction", "legacy_limit"}:
        raise ValueError(
            "SAMPLING_STRATEGY debe ser 'fraction' o 'legacy_limit'"
        )
    count_method = str(COUNT_METHOD).strip().lower()
    if count_method not in {"rdd", "dataframe"}:
        raise ValueError("COUNT_METHOD debe ser 'rdd' o 'dataframe'")
    if not 0 < float(ROW_RATIO) <= 1:
        raise ValueError("ROW_RATIO debe estar en (0, 1]")
    if str(CONVERT_MODE).strip().lower() not in {"collect", "topandas"}:
        raise ValueError("CONVERT_MODE debe ser 'collect' o 'toPandas'")
    if str(OUTPUT_WRITER).strip().lower() not in {"pandas", "spark", "auto"}:
        raise ValueError("OUTPUT_WRITER debe ser 'pandas', 'spark' o 'auto'")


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
        _log("modelos no resueltos por ruta: %s" % ", ".join(unresolved))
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
        sampling_mode=SAMPLING_MODE,
        sampling_seed=SAMPLING_SEED,
        row_ratio=ROW_RATIO,
        row_min_rows=ROW_MIN_ROWS,
        row_max_rows=ROW_MAX_ROWS,
        strict_models=STRICT_MODELS,
    )


def _target_rows(total_rows: int) -> int:
    total = int(total_rows)
    if total <= 0:
        return 0
    target = max(1, int(math.ceil(total * float(ROW_RATIO))))
    if ROW_MIN_ROWS is not None:
        target = max(target, int(ROW_MIN_ROWS))
    if ROW_MAX_ROWS is not None:
        target = min(target, int(ROW_MAX_ROWS))
    return min(target, total)


def _count_rows(spark_df: Any) -> int:
    method = str(COUNT_METHOD).strip().lower()
    if method == "rdd":
        return int(spark_df.rdd.count())
    if method == "dataframe":
        return int(spark_df.count())
    raise ValueError("COUNT_METHOD debe ser 'rdd' o 'dataframe'")


def _load_spark_dataframe(spark: Any, dataset: Any) -> Any:
    if INPUT_MODE == "parquet":
        return spark.read.parquet(PARQUET_PATH)
    return dkuspark.get_dataframe(spark, dataset)


def _prepare_spark_sample(spark_df: Any) -> Any:
    mode = str(SAMPLING_MODE).strip().lower()
    if mode == "head":
        limit = int(ROW_MAX_ROWS or 50_000)
        return spark_df.coalesce(1).limit(limit)

    strategy = str(SAMPLING_STRATEGY).strip().lower()
    if strategy == "fraction":
        total_rows = _count_rows(spark_df)
        _log("input rows: %d" % total_rows)
        if total_rows <= 0:
            return spark_df.limit(0)
        target_rows = _target_rows(total_rows)
        _log("target rows: %d" % target_rows)
        if target_rows <= 0:
            return spark_df.limit(0)
        if target_rows >= total_rows:
            return spark_df
        fraction = min(1.0, float(target_rows) / float(total_rows))
        return spark_df.sample(
            withReplacement=False,
            fraction=fraction,
            seed=int(SAMPLING_SEED),
        )

    if USE_EXACT_ROW_COUNT:
        total_rows = int(spark_df.count())
        if total_rows <= 0:
            return spark_df.limit(0)
        target_rows = _target_rows(total_rows)
        if target_rows >= total_rows:
            return spark_df
        fraction = min(1.0, (float(target_rows) / float(total_rows)) * 1.10)
        return spark_df.sample(
            withReplacement=False,
            fraction=fraction,
            seed=int(SAMPLING_SEED),
        ).limit(int(target_rows))

    target_rows = int(ROW_MAX_ROWS or 50_000)
    fraction = min(1.0, max(float(ROW_RATIO), 0.0))
    return spark_df.sample(
        withReplacement=False,
        fraction=fraction,
        seed=int(SAMPLING_SEED),
    ).limit(target_rows)


def _to_pandas(spark: Any, spark_df: Any) -> pd.DataFrame:
    if DISABLE_ARROW:
        spark.conf.set("spark.sql.execution.arrow.pyspark.enabled", "false")
    if str(CONVERT_MODE).strip().lower() == "topandas":
        return spark_df.toPandas()
    rows = spark_df.collect()
    if not rows:
        return pd.DataFrame(columns=list(spark_df.columns))
    return pd.DataFrame([row.asDict() for row in rows])


def _log_spark_plan(spark_df: Any) -> None:
    try:
        plan = spark_df._jdf.queryExecution().executedPlan().toString()
    except Exception:
        try:
            plan = spark_df._jdf.queryExecution().toString()
        except Exception as exc:
            _log(
                "no se pudo obtener el plan fisico (%s: %s)"
                % (type(exc).__name__, exc)
            )
            return
    _log("plan fisico:\n%s" % plan)


def _dataset_column_names(dataset: Any) -> List[str]:
    for method_name in ("get_schema", "read_schema"):
        method = getattr(dataset, method_name, None)
        if not callable(method):
            continue
        try:
            payload = method()
        except Exception:
            continue
        columns = payload.get("columns") if isinstance(payload, dict) else None
        if not columns:
            continue
        names = []
        for column in columns:
            name = column.get("name") if isinstance(column, dict) else None
            if name:
                names.append(str(name))
        if names:
            return names

    _log("esquema no disponible; se materializa la tabla para leer columnas")
    try:
        return [str(name) for name in dataset.get_dataframe().columns]
    except Exception as exc:
        _log(
            "no se pudieron leer las columnas (%s: %s)"
            % (type(exc).__name__, exc)
        )
        return []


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


def _normalize_output_dataframe(output_df: pd.DataFrame) -> pd.DataFrame:
    frame = output_df.reindex(columns=RESULT_COLUMNS).copy()
    for col in RESULT_COLUMNS:
        if col in _BOOL_RESULT_COLUMNS:
            frame[col] = frame[col].map(
                lambda value: bool(value)
                if value is not None and not pd.isna(value)
                else False
            ).astype(bool)
        elif col in _FLOAT_RESULT_COLUMNS:
            frame[col] = (
                pd.to_numeric(frame[col], errors="coerce")
                .fillna(0.0)
                .astype(float)
            )
        elif col in _INT_RESULT_COLUMNS:
            frame[col] = (
                pd.to_numeric(frame[col], errors="coerce")
                .fillna(0)
                .astype("int64")
            )
        else:
            frame[col] = frame[col].where(frame[col].notna(), "").astype(str)
    return frame


def _to_spark_output(spark: Any, frame: pd.DataFrame) -> Any:
    rows = []
    for record in frame.to_dict("records"):
        row = []
        for col in RESULT_COLUMNS:
            value = record[col]
            if col in _BOOL_RESULT_COLUMNS:
                row.append(bool(value))
            elif col in _FLOAT_RESULT_COLUMNS:
                row.append(float(value))
            elif col in _INT_RESULT_COLUMNS:
                row.append(int(value))
            else:
                row.append(str(value))
        rows.append(tuple(row))
    return spark.createDataFrame(rows, schema=RESULT_SPARK_SCHEMA)


def _write_output(spark: Any, output_df: pd.DataFrame) -> None:
    writer = str(OUTPUT_WRITER).strip().lower()
    if writer not in {"auto", "spark", "pandas"}:
        raise ValueError("OUTPUT_WRITER debe ser 'auto', 'spark' o 'pandas'")

    output_dataset = dataiku.Dataset(OUTPUT_DATASET)
    if MODE == "content":
        frame = _normalize_output_dataframe(output_df)
    else:
        frame = output_df.reindex(columns=METADATA_COLUMNS)

    if writer == "pandas" or spark is None or frame.empty:
        output_dataset.write_with_schema(frame)
        return

    if MODE != "content":
        _log("OUTPUT_WRITER=%s no aplica a metadata; se usa pandas" % writer)
        output_dataset.write_with_schema(frame)
        return

    try:
        spark_output = _to_spark_output(spark, frame)
        dkuspark.write_with_schema(output_dataset, spark_output)
    except Exception as exc:
        if writer != "auto":
            raise
        _log(
            "escritura Spark fallo (%s: %s); usando pandas"
            % (type(exc).__name__, exc)
        )
        output_dataset.write_with_schema(frame)


def _content_output(sample_df: Optional[pd.DataFrame], adapter: DataikuAdapter) -> pd.DataFrame:
    if sample_df is not None and not sample_df.empty:
        results = adapter.analyze_dataframe(
            sample_df,
            table_name=ORIGINAL_DATASET,
            sample_size=COLUMN_SAMPLE_SIZE,
            seed=SAMPLING_SEED,
            apply_row_sampling=False,
        )
    elif INPUT_MODE != "dataiku":
        _log(
            "sin muestra Spark y INPUT_MODE=%s; no hay fallback Dataiku"
            % INPUT_MODE
        )
        results = []
    else:
        _log("muestra vacia o Spark no disponible; fallback Dataiku")
        results = adapter.analyze_dataset(
            INPUT_DATASET,
            sample_size=COLUMN_SAMPLE_SIZE,
            seed=SAMPLING_SEED,
        )
    _log("results: %d" % len(results))
    return _results_to_dataframe(results)


def main() -> None:
    _validate_config()
    _log("pii_engine pyspark recipe consolidada: inicio (mode=%s)" % MODE)
    _log("python: %s" % sys.version.replace("\n", " "))

    import sklearn

    _log("sklearn: %s" % sklearn.__version__)

    input_dataset = dataiku.Dataset(INPUT_DATASET)
    adapter = _build_adapter()
    spark = None

    if MODE == "metadata":
        analyzer = adapter.build_metadata_analyzer()
        if NAME_COLUMN:
            frame = input_dataset.get_dataframe()
        else:
            frame = pd.DataFrame(columns=_dataset_column_names(input_dataset))
        output_df = _metadata_to_dataframe(frame, analyzer)
    else:
        sample_df = None
        if PREFER_SPARK:
            try:
                spark = SparkSession.builder.getOrCreate()
                _log("spark: %s" % spark.version)
                if DISABLE_ARROW:
                    spark.conf.set(
                        "spark.sql.execution.arrow.pyspark.enabled", "false"
                    )
                spark_df = _load_spark_dataframe(spark, input_dataset)
                _log("spark columns: %d" % len(spark_df.columns))
                sampled = _prepare_spark_sample(spark_df)
                if LOG_SPARK_PLAN:
                    _log_spark_plan(sampled)
                if LOG_SAMPLE_ROWS:
                    _log("sample rows: %d" % int(sampled.rdd.count()))
                sample_df = _to_pandas(spark, sampled)
                _log("sample (spark): %s" % (sample_df.shape,))
            except Exception as exc:
                _log(
                    "Spark fallo (%s: %s); usando fallback Dataiku"
                    % (type(exc).__name__, exc)
                )
                sample_df = None
        output_df = _content_output(sample_df, adapter)

    _log("output shape: %s" % (output_df.shape,))
    _write_output(spark, output_df)
    _log("written: %d" % len(output_df))


try:
    main()
except Exception:
    print(traceback.format_exc(), file=sys.stderr, flush=True)
    raise
