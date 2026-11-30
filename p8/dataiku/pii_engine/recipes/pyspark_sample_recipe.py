# -*- coding: utf-8 -*-
"""Dataiku PySpark recipe: muestrea un dataset para el motor PII.

Spark solo lee y muestrea. La muestra se escribe en un dataset intermedio que
consumen las recetas Python de inferencia (modo `content` y modo `metadata`).
Esta receta no importa `pii_engine` ni carga modelos, por lo que evita el
conflicto entre el driver Spark y sklearn.

`SAMPLING_STRATEGY="fraction"` calcula el total con `COUNT_METHOD="rdd"`
(`spark_df.rdd.count()`, map-only, sin shuffle) y muestrea con `sample(fraction)`,
sin `limit()` global, para evitar el shuffle de una sola particion que introduce
`CollectLimitExec`. `COUNT_METHOD="dataframe"` usa `spark_df.count()`, que
requiere un `Exchange SinglePartition`. `legacy_limit` conserva el comportamiento
anterior (`sample().limit()`) para clusters con shuffle funcional.

Variables de configuracion al inicio del archivo.
"""
from __future__ import annotations

import math
import os
import sys
import traceback
from typing import Any, Dict, Optional

import dataiku
from dataiku import spark as dkuspark
from pyspark.sql import SparkSession

INPUT_DATASET = "data_test_final_2_copy"
OUTPUT_SAMPLE_DATASET = "pii_sample_data_test_final_2_copy"

INPUT_DATASET = os.environ.get("DKU_INPUT_0_DATASET_ID", INPUT_DATASET)
OUTPUT_SAMPLE_DATASET = os.environ.get(
    "DKU_OUTPUT_0_DATASET_ID", OUTPUT_SAMPLE_DATASET
)

INPUT_MODE = "dataiku"
PARQUET_PATH = ""

SAMPLING_MODE = "random"
SAMPLING_STRATEGY = "fraction"
ROW_RATIO = 0.02
ROW_MIN_ROWS: Optional[int] = None
ROW_MAX_ROWS: Optional[int] = 5000
USE_EXACT_ROW_COUNT = False
COUNT_METHOD = "rdd"
SAMPLING_SEED = 42

LOG_SAMPLE_ROWS = False
LOG_SPARK_PLAN = True


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _validate_config() -> None:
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
    if INPUT_MODE not in {"dataiku", "parquet"}:
        raise ValueError("INPUT_MODE debe ser 'dataiku' o 'parquet'")
    if INPUT_MODE == "parquet" and not PARQUET_PATH:
        raise ValueError("PARQUET_PATH es obligatorio cuando INPUT_MODE='parquet'")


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


def _dataset_info(dataset: Any) -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    for method_name in ("get_info", "get_summary"):
        method = getattr(dataset, method_name, None)
        if not callable(method):
            continue
        try:
            payload = method()
        except Exception as exc:
            info[method_name + "_error"] = "%s: %s" % (
                type(exc).__name__,
                exc,
            )
            continue
        if not isinstance(payload, dict):
            continue
        selected = {}
        for key in (
            "type",
            "formatType",
            "format",
            "locationInfo",
            "partitioning",
        ):
            if key in payload:
                selected[key] = payload[key]
        if selected:
            return selected
        info["keys"] = sorted(payload.keys())
        return info
    return info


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


def main() -> None:
    _validate_config()
    _log("pii_engine spark sample recipe: inicio")
    _log("python: %s" % sys.version.replace("\n", " "))
    _log(
        "config: input_mode=%s sampling_mode=%s strategy=%s count_method=%s "
        "ratio=%s min=%s max=%s seed=%s"
        % (
            INPUT_MODE,
            SAMPLING_MODE,
            SAMPLING_STRATEGY,
            COUNT_METHOD,
            ROW_RATIO,
            ROW_MIN_ROWS,
            ROW_MAX_ROWS,
            SAMPLING_SEED,
        )
    )

    input_dataset = dataiku.Dataset(INPUT_DATASET)
    _log("dataset info: %s" % _dataset_info(input_dataset))

    spark = SparkSession.builder.getOrCreate()
    _log("spark: %s" % spark.version)
    try:
        _log(
            "spark.sql.shuffle.partitions: %s"
            % spark.conf.get("spark.sql.shuffle.partitions")
        )
    except Exception:
        pass

    spark_df = _load_spark_dataframe(spark, input_dataset)
    _log("spark columns: %d" % len(spark_df.columns))
    _log("spark partitions: %d" % spark_df.rdd.getNumPartitions())

    sampled = _prepare_spark_sample(spark_df)
    _log("sample partitions: %d" % sampled.rdd.getNumPartitions())
    if LOG_SPARK_PLAN:
        _log_spark_plan(sampled)
    if LOG_SAMPLE_ROWS:
        _log("sample rows: %d" % int(sampled.rdd.count()))

    output_dataset = dataiku.Dataset(OUTPUT_SAMPLE_DATASET)
    dkuspark.write_with_schema(output_dataset, sampled)
    _log("sample written")


try:
    main()
except Exception:
    print(traceback.format_exc(), file=sys.stderr, flush=True)
    raise
