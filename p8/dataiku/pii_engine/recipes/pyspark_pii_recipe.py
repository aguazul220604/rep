# -*- coding: utf-8 -*-
"""Dataiku recipe consolidada de muestreo e inferencia de PII.

Puede ejecutarse como receta Python estandar (sin Spark) o como receta PySpark.
Si Spark esta disponible, lee y muestrea con Spark y el analisis corre en el
driver sobre una muestra acotada. Si Spark no esta disponible (`PREFER_SPARK`
desactivado o `pyspark` no instalado), el modo `content` usa el lector por chunks
de Dataiku (`iter_dataframes` + reservoir). El modo `metadata` nunca usa Spark:
lee nombres de columna del esquema o, si `NAME_COLUMN` esta definido, los valores
unicos de esa columna con la API de Dataiku.

No usa `DataikuAdapter`: resuelve los `model.pkl` con rutas explicitas y llama
directamente a `PIIAnalyzer` o `MetadataNameAnalyzer`.

- `MODE = "content"`: una fila por columna con el contrato `ColumnResult`.
- `MODE = "metadata"`: una fila por nombre con el contrato `MetadataPrediction`.

Requisito de entorno: el code env que ejecuta la inferencia debe incluir las
dependencias del motor (`scikit-learn==1.6.1`, `lightgbm`, `joblib`, `PyYAML`,
`cloudpickle`, `numpy`, `scipy`, `pandas`) y ejecutarse con la misma version de
Python usada al serializar los `model.pkl` (cloudpickle por valor no es portable
entre versiones menores de Python). En DSS 14.3.x Spark 3.5.3 solo corre en
Python 3.9, por lo que en ese caso se usa esta receta como Python 3.12 sin Spark.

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
import yaml

import dataiku

# Spark es opcional: la receta puede correr como Python recipe sin `pyspark`.
try:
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
    _SPARK_AVAILABLE = True
except ImportError:  # pragma: no cover - depende del code env
    dkuspark = None
    SparkSession = None
    BooleanType = DoubleType = LongType = StringType = None
    StructField = StructType = None
    _SPARK_AVAILABLE = False

from pii_engine.core.analyzer import PIIAnalyzer
from pii_engine.core.metadata import MetadataNameAnalyzer
from pii_engine.core.name_models import NameModelPredictor
from pii_engine.core.row_sampling import reservoir_sample, sample_dataframe
from pii_engine.core.schema import ENGINE_VERSION
from pii_engine.recognizers.registry import DEFAULT_CONFIG_DIR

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
CHUNK_SIZE = 50_000

COLUMN_SAMPLE_SIZE = 500
CONVERT_MODE = "collect"
DISABLE_ARROW = True
_PREFER_SPARK_ENV = os.environ.get("PII_PREFER_SPARK", "").strip().lower()
PREFER_SPARK = _SPARK_AVAILABLE and _PREFER_SPARK_ENV not in {"0", "false", "no"}

BINARY_MODEL_PATH = os.environ.get(
    "PII_BINARY_MODEL_PATH",
    "/dataiku/dss_data/managed_folders/DSS_PII/sv35BzIv/model.pkl",
)
ENTITY_MODEL_PATH = os.environ.get(
    "PII_ENTITY_MODEL_PATH",
    "/dataiku/dss_data/managed_folders/DSS_PII/26orYG1j/model.pkl",
)
CONTENT_MODEL_PATH = os.environ.get(
    "PII_CONTENT_MODEL_PATH",
    "/dataiku/dss_data/managed_folders/DSS_PII/2TvdM00q/model.pkl",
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

RESULT_SPARK_SCHEMA = None
if _SPARK_AVAILABLE:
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
_MODEL_FILENAMES = ("model.pkl", "model.joblib")


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return int(default)
    return int(str(value).strip())


COLUMN_SAMPLE_SIZE = _env_int("PII_COLUMN_SAMPLE_SIZE", COLUMN_SAMPLE_SIZE)
SAMPLING_SEED = _env_int("PII_SAMPLE_SEED", SAMPLING_SEED)
CHUNK_SIZE = _env_int("PII_CHUNK_SIZE", CHUNK_SIZE)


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
    _log("modelos metadata: binary=%s entity=%s" % (binary, entity))
    return MetadataNameAnalyzer(predictor)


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


def _extract_record_count(payload: Any) -> Optional[int]:
    if not isinstance(payload, dict):
        return None
    for key in ("recordCount", "record_count", "recordsCount", "nbRecords", "rows"):
        value = payload.get(key)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                pass
    return None


def _dataset_total_rows(dataset: Any) -> Optional[int]:
    for method_name in ("get_info", "get_metadata"):
        method = getattr(dataset, method_name, None)
        if not callable(method):
            continue
        try:
            count = _extract_record_count(method())
        except Exception:
            count = None
        if count is not None:
            return count
    return None


def _read_dataiku_sample(dataset: Any) -> pd.DataFrame:
    total_rows = _dataset_total_rows(dataset)
    if total_rows is not None:
        target_rows = _target_rows(total_rows)
    else:
        target_rows = int(ROW_MAX_ROWS or 50_000)

    if target_rows <= 0:
        return pd.DataFrame()

    iterator = getattr(dataset, "iter_dataframes", None)
    if callable(iterator):
        try:
            chunks = iterator(chunksize=int(CHUNK_SIZE))
        except TypeError:
            try:
                chunks = iterator()
            except TypeError:
                chunks = None
        if chunks is not None:
            return reservoir_sample(chunks, target_rows, seed=int(SAMPLING_SEED))

    frame = dataset.get_dataframe()
    return sample_dataframe(
        frame,
        max_rows=target_rows,
        mode="random",
        seed=int(SAMPLING_SEED),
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


def _content_output(
    sample_df: Optional[pd.DataFrame],
    analyzer: PIIAnalyzer,
    dataset: Any,
) -> pd.DataFrame:
    data = sample_df
    if data is None or data.empty:
        if INPUT_MODE != "dataiku":
            _log(
                "sin muestra Spark y INPUT_MODE=%s; no hay fallback Dataiku"
                % INPUT_MODE
            )
            return _results_to_dataframe([])
        _log("muestra vacia o Spark no disponible; fallback Dataiku")
        data = _read_dataiku_sample(dataset)

    if data is None or data.empty:
        _log("muestra vacia; se escribira salida vacia")
        return _results_to_dataframe([])

    results = analyzer.analyze(
        data=data,
        table_meta=ORIGINAL_DATASET,
        sample_size=COLUMN_SAMPLE_SIZE,
        seed=SAMPLING_SEED,
    )
    _log("results: %d" % len(results))
    return _results_to_dataframe(results)


def main() -> None:
    _validate_config()
    _log("pii_engine recipe consolidada: inicio (mode=%s)" % MODE)
    _log("python: %s" % sys.version.replace("\n", " "))
    _log("spark disponible: %s (PREFER_SPARK=%s)" % (_SPARK_AVAILABLE, PREFER_SPARK))

    import sklearn

    _log("sklearn: %s" % sklearn.__version__)

    input_dataset = dataiku.Dataset(INPUT_DATASET)
    spark = None

    if MODE == "metadata":
        analyzer = _build_metadata_analyzer()
        if NAME_COLUMN:
            frame = input_dataset.get_dataframe()
            _log("metadata (dataiku): %s" % (frame.shape,))
        else:
            frame = pd.DataFrame(columns=_dataset_column_names(input_dataset))
            _log("metadata columns: %d" % len(frame.columns))
        output_df = _metadata_to_dataframe(frame, analyzer)
    else:
        analyzer = _build_content_analyzer()
        sample_df = None
        if PREFER_SPARK and _SPARK_AVAILABLE:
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
        else:
            _log("Spark deshabilitado o no disponible; usando lector Dataiku")
        output_df = _content_output(sample_df, analyzer, input_dataset)

    _log("output shape: %s" % (output_df.shape,))
    _write_output(spark, output_df)
    _log("written: %d" % len(output_df))


try:
    main()
except Exception:
    print(traceback.format_exc(), file=sys.stderr, flush=True)
    raise
