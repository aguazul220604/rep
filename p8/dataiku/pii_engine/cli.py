# -*- coding: utf-8 -*-
"""CLI del motor PII para ejecutar inferencia desde la terminal.

Uso:
    python -m pii_engine infer --input datos.csv [--output resultados.csv]
    python -m pii_engine metadata --input nombres.csv --name-column DataElem
    python -m pii_engine health
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, List, Optional

import pandas as pd

from pii_engine import service
from pii_engine.core.schema import ENGINE_VERSION

_CSV_SUFFIXES = {".csv", ".txt"}
_EXCEL_SUFFIXES = {".xls", ".xlsx", ".xlsm"}
_PARQUET_SUFFIXES = {".parquet", ".pq"}


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _settings_from_args(args: argparse.Namespace) -> service.EngineSettings:
    settings = service.EngineSettings.from_env()
    if args.backend:
        settings.backend = args.backend
    if args.binary_model:
        settings.binary_model_path = args.binary_model
    if args.entity_model:
        settings.entity_model_path = args.entity_model
    if args.content_model:
        settings.content_model_path = args.content_model
    if args.model_filename:
        settings.model_filename = args.model_filename
    if args.binary_folder:
        settings.binary_folder = args.binary_folder
    if args.entity_folder:
        settings.entity_folder = args.entity_folder
    if args.content_folder:
        settings.content_folder = args.content_folder
    if args.sampling_mode:
        settings.sampling_mode = args.sampling_mode
    if args.seed is not None:
        settings.sampling_seed = args.seed
    if args.row_ratio is not None:
        settings.row_ratio = args.row_ratio if args.row_ratio > 0 else None
    if args.min_rows is not None:
        settings.row_min_rows = args.min_rows if args.min_rows > 0 else None
    if args.max_rows is not None:
        settings.row_max_rows = args.max_rows if args.max_rows > 0 else None
    if args.strict_models is not None:
        settings.strict_models = args.strict_models
    return settings


def _render(frame: pd.DataFrame, output_format: str) -> str:
    if output_format == "json":
        return frame.to_json(orient="records", force_ascii=False)
    if output_format == "csv":
        return frame.to_csv(index=False)
    if frame is None or frame.empty:
        return "(sin resultados)"
    return frame.to_string(index=False)


def _write_output(frame: pd.DataFrame, output_path: str) -> None:
    path = Path(output_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix == ".json":
        path.write_text(
            frame.to_json(orient="records", force_ascii=False, indent=2),
            encoding="utf-8",
        )
    elif suffix in _PARQUET_SUFFIXES:
        frame.to_parquet(path, index=False)
    else:
        frame.to_csv(path, index=False, encoding="utf-8-sig")
    _log("escrito: %s (%d filas)" % (path, len(frame)))


def _display_columns(frame: pd.DataFrame, columns: Optional[str]) -> pd.DataFrame:
    if not columns:
        return frame
    wanted = [name.strip() for name in columns.split(",") if name.strip()]
    if not wanted:
        return frame
    available = [name for name in wanted if name in frame.columns]
    return frame[available] if available else frame


def _emit(
    frame: pd.DataFrame,
    args: argparse.Namespace,
) -> None:
    print(_render(_display_columns(frame, getattr(args, "columns", None)), args.format))
    if getattr(args, "output", None):
        _write_output(frame, args.output)


def _read_table(path: Path, sheet: Optional[Any], encoding: Optional[str]) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix in _CSV_SUFFIXES:
        return pd.read_csv(
            path,
            dtype=str,
            keep_default_na=False,
            encoding=encoding or "utf-8",
        )
    if suffix in _EXCEL_SUFFIXES:
        sheet_name = sheet if sheet not in (None, "") else 0
        return pd.read_excel(
            path,
            dtype=str,
            keep_default_na=False,
            sheet_name=sheet_name,
        )
    if suffix in _PARQUET_SUFFIXES:
        return pd.read_parquet(path)
    raise ValueError(
        "Formato no soportado para '%s': use CSV, Excel o parquet." % path.name
    )


def _cmd_infer(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    adapter = service.build_adapter(settings)
    input_path = Path(args.input)
    if not input_path.is_file():
        raise FileNotFoundError("No existe el archivo de entrada: %s" % input_path)
    table_name = args.table_name or input_path.name
    input_rows: Optional[int] = None

    if args.encoding and input_path.suffix.lower() in _CSV_SUFFIXES:
        frame_input = _read_table(input_path, args.sheet, args.encoding)
        input_rows = int(len(frame_input))
        frame = service.run_content_dataframe(
            adapter,
            frame_input,
            table_name=table_name,
            sample_size=args.sample_size,
            seed=args.seed,
            apply_row_sampling=True,
        )
    else:
        with open(input_path, "rb") as handle:
            frame = service.run_content_file(
                adapter,
                handle,
                input_path.name,
                sample_size=args.sample_size,
                seed=args.seed,
                sheet=args.sheet,
            )

    if not args.quiet:
        rows_text = "?" if input_rows is None else str(input_rows)
        _log(
            "backend=%s table=%s filas_entrada=%s resultados=%d"
            % (settings.backend, table_name, rows_text, len(frame))
        )
    _emit(frame, args)
    return 0


def _metadata_names(
    path: Path,
    args: argparse.Namespace,
) -> List[str]:
    frame = _read_table(path, args.sheet, args.encoding)
    if args.name_column:
        if args.name_column not in frame.columns:
            raise ValueError(
                "La columna %r no existe en %s"
                % (args.name_column, path.name)
            )
        return [str(value) for value in frame[args.name_column].tolist()]
    return [str(column) for column in frame.columns]


def _cmd_metadata(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    adapter = service.build_adapter(settings)
    input_path = Path(args.input)
    if not input_path.is_file():
        raise FileNotFoundError("No existe el archivo de entrada: %s" % input_path)
    table_name = args.table_name or input_path.name
    names = _metadata_names(input_path, args)
    frame = service.run_metadata(adapter, names, table_name=table_name)
    if not args.quiet:
        _log(
            "backend=%s table=%s nombres=%d resultados=%d"
            % (settings.backend, table_name, len(names), len(frame))
        )
    _emit(frame, args)
    return 0


def _cmd_health(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    adapter = service.build_adapter(settings)
    info = service.health(adapter)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info.get("status") == "ok" else 3


def _add_engine_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--backend",
        choices=["auto", "local", "dataiku"],
        default=None,
        help="Origen de los modelos (default: PII_MODEL_BACKEND o 'auto').",
    )
    parser.add_argument("--binary-model", default=None, help="Ruta al model.pkl binario.")
    parser.add_argument("--entity-model", default=None, help="Ruta al model.pkl de entidad.")
    parser.add_argument("--content-model", default=None, help="Ruta al model.pkl de contenido.")
    parser.add_argument("--model-filename", default=None, help="Nombre del archivo de modelo.")
    parser.add_argument("--binary-folder", default=None, help="Managed folder del modelo binario (DSS).")
    parser.add_argument("--entity-folder", default=None, help="Managed folder del modelo de entidad (DSS).")
    parser.add_argument("--content-folder", default=None, help="Managed folder del modelo de contenido (DSS).")
    parser.add_argument("--sampling-mode", choices=["random", "head"], default=None)
    parser.add_argument("--seed", type=int, default=None, help="Semilla de muestreo.")
    parser.add_argument("--row-ratio", type=float, default=None, help="Fracción de filas a muestrear.")
    parser.add_argument("--min-rows", type=int, default=None)
    parser.add_argument("--max-rows", type=int, default=None)
    parser.add_argument(
        "--strict-models",
        dest="strict_models",
        action="store_true",
        default=None,
        help="Falla si falta un modelo.",
    )
    parser.add_argument(
        "--no-strict-models",
        dest="strict_models",
        action="store_false",
        help="Omite modelos faltantes.",
    )


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--format",
        choices=["table", "json", "csv"],
        default="table",
        help="Formato de salida en stdout (default: table).",
    )
    parser.add_argument("--output", default=None, help="Archivo de salida opcional (.csv/.parquet/.json).")
    parser.add_argument("--columns", default=None, help="Lista de columnas a mostrar, separadas por coma.")
    parser.add_argument("--quiet", action="store_true", help="No imprime logs de progreso.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pii-infer",
        description="Inferencia PII por contenido o metadata usando pii_engine.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="pii_engine %s" % ENGINE_VERSION,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    infer = subparsers.add_parser("infer", help="Analiza el contenido de las columnas.")
    _add_engine_options(infer)
    _add_output_options(infer)
    infer.add_argument("--input", required=True, help="Archivo de entrada (CSV/Excel/parquet).")
    infer.add_argument("--table-name", default=None, help="Etiqueta 'table' en los resultados.")
    infer.add_argument("--sheet", default=None, help="Hoja de Excel (nombre o índice).")
    infer.add_argument("--encoding", default=None, help="Encoding del CSV (p. ej. latin-1).")
    infer.add_argument("--sample-size", type=int, default=None, help="Valores únicos por columna.")
    infer.set_defaults(func=_cmd_infer)

    metadata = subparsers.add_parser("metadata", help="Analiza nombres de columna o elementos.")
    _add_engine_options(metadata)
    _add_output_options(metadata)
    metadata.add_argument("--input", required=True, help="Archivo con nombres/elementos o tabla.")
    metadata.add_argument("--table-name", default=None, help="Etiqueta 'table' en los resultados.")
    metadata.add_argument("--name-column", default=None, help="Columna con los nombres a evaluar.")
    metadata.add_argument("--sheet", default=None, help="Hoja de Excel (nombre o índice).")
    metadata.add_argument("--encoding", default=None, help="Encoding del CSV (p. ej. latin-1).")
    metadata.set_defaults(func=_cmd_metadata)

    health = subparsers.add_parser("health", help="Muestra el estado del motor y versiones.")
    _add_engine_options(health)
    health.set_defaults(func=_cmd_health)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except FileNotFoundError as exc:
        _log("error: %s" % exc)
        return 3
    except ValueError as exc:
        _log("error: %s" % exc)
        return 2
    except Exception as exc:
        _log("error: %s: %s" % (type(exc).__name__, exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
