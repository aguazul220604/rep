# -*- coding: utf-8 -*-
"""Compilacion de specs de grafica a figuras Plotly y payloads."""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go

from .. import config
from . import analytics

CHART_TYPES = {
    "bar",
    "bar_stacked",
    "bar_100",
    "bar_horizontal",
    "line",
    "area",
    "pie",
    "doughnut",
    "scatter",
    "histogram",
    "box",
    "heatmap",
}

AGGREGATIONS = {
    "count",
    "sum",
    "avg",
    "min",
    "max",
    "median",
    "nunique",
}

KPI_TYPES = {"kpi"}
TABLE_TYPES = {"table"}
PIVOT_TYPES = {"pivot"}

COUNT_MEASURE = "__count__"

TEXT = "#E8F1F2"
MUTED = "#9BB8BD"
GRID = "rgba(255,255,255,0.10)"
TEAL_DARK = "#002A34"


def _spec(spec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError("El spec de la grafica debe ser un objeto JSON.")
    return spec


def _type(spec: Dict[str, Any]) -> str:
    value = str(spec.get("tipo") or spec.get("chart") or "bar").strip().lower()
    if value == "barh":
        value = "bar_horizontal"
    if value not in CHART_TYPES | KPI_TYPES | TABLE_TYPES | PIVOT_TYPES:
        raise ValueError("Tipo de grafica no soportado: {}".format(value))
    return value


def _agg(spec: Dict[str, Any]) -> str:
    value = str(spec.get("agg") or "count").strip().lower()
    if value == "mean":
        value = "avg"
    if value not in AGGREGATIONS:
        raise ValueError("Agregacion no soportada: {}".format(value))
    return value


def _column(spec: Dict[str, Any], key: str) -> Optional[str]:
    value = spec.get(key)
    if value in (None, ""):
        return None
    return str(value)


def _flag(spec: Dict[str, Any], key: str) -> Optional[bool]:
    value = spec.get(key)
    if value is None or value == "":
        return None
    return bool(value)


def _base_color(spec: Dict[str, Any]) -> Optional[str]:
    value = str(spec.get("color_base") or "").strip()
    if not value:
        return None
    if (
        len(value) != 7
        or not value.startswith("#")
        or any(char not in "0123456789abcdefABCDEF" for char in value[1:])
    ):
        raise ValueError("El color base debe tener formato #RRGGBB.")
    return value.upper()


def _color(spec: Dict[str, Any], index: int = 0) -> str:
    base = spec.get("color_base")
    if index == 0 and base:
        return base
    return config.CHART_COLORS[index % len(config.CHART_COLORS)]


def _legend(spec: Dict[str, Any], default: bool) -> bool:
    value = spec.get("leyenda")
    return default if value is None else bool(value)


def _labels(spec: Dict[str, Any], default: bool = True) -> bool:
    value = spec.get("etiquetas")
    return default if value is None else bool(value)


def table_fields(spec: Optional[Dict[str, Any]]) -> List[str]:
    """Columnas elegidas por el editor para una tabla, en su orden."""
    raw = spec.get("campos") if isinstance(spec, dict) else None
    if not isinstance(raw, list):
        return []
    names = [str(item) for item in raw if item not in (None, "")]
    return list(dict.fromkeys(names))


def validate_spec(
    spec: Optional[Dict[str, Any]], columns: Optional[List[str]] = None
) -> Dict[str, Any]:
    spec = _spec(spec)
    tipo = _type(spec)
    agg = _agg(spec)
    x = _column(spec, "x")
    y = _column(spec, "y")
    color = _column(spec, "color")
    field = _column(spec, "field") or y
    measure = _column(spec, "measure") or _column(spec, "valor")
    rows = _column(spec, "rows") or _column(spec, "row")
    columns_col = _column(spec, "columns") or _column(spec, "column")
    measures = _normalize_measures(spec.get("measures"), agg)
    campos = table_fields(spec) if tipo in TABLE_TYPES else []

    if columns is not None:
        known = set(str(name) for name in columns)
        unpivot = _unpivot_spec(spec.get("unpivot"))
        if unpivot:
            known.add(unpivot["var"])
            known.add(unpivot["value"])
        for label, value in (
            ("x", x),
            ("y", y),
            ("color", color),
            ("field", field),
            ("measure", measure),
            ("rows", rows),
            ("columns", columns_col),
        ):
            if value and value not in known:
                raise ValueError("Columna desconocida en {}: {}".format(label, value))
        for value in campos:
            if value not in known:
                raise ValueError("Columna desconocida en campos: {}".format(value))
        for item in measures:
            value = item.get("field")
            if value and value not in known:
                raise ValueError(
                    "Columna desconocida en measures: {}".format(value)
                )
        for unpivot_field in (
            _unpivot_spec(spec.get("unpivot")) or {}
        ).get("fields") or []:
            if unpivot_field not in known:
                raise ValueError(
                    "Columna desconocida en unpivot: {}".format(unpivot_field)
                )

    if tipo in ("heatmap",):
        if not x or not y:
            raise ValueError("El heatmap requiere 'x' y 'y'.")
        if agg != "count" and not measure:
            raise ValueError("El heatmap requiere 'measure' para esta agregacion.")
    elif tipo == "histogram":
        if not x:
            raise ValueError("El histograma requiere 'x'.")
    elif tipo == "scatter":
        if not x or not y:
            raise ValueError("La dispersion requiere 'x' y 'y'.")
    elif tipo == "box":
        if not y:
            raise ValueError("La caja requiere 'y'.")
    elif tipo in ("kpi",):
        if agg != "count" and not field:
            raise ValueError("El KPI requiere un campo para esta agregacion.")
    elif tipo in ("table",):
        pass
    elif tipo in PIVOT_TYPES:
        if not rows:
            raise ValueError("La matriz requiere 'rows'.")
        if not measures and agg != "count" and not measure:
            raise ValueError(
                "La matriz requiere 'measures' o 'measure' para esta agregacion."
            )
    else:
        if not x:
            raise ValueError("La grafica requiere 'x'.")
        if agg != "count" and not y:
            raise ValueError("La grafica requiere 'y' para esta agregacion.")

    return {
        "tipo": tipo,
        "agg": agg,
        "x": x,
        "y": y,
        "color": color,
        "field": field,
        "measure": measure,
        "rows": rows,
        "columns": columns_col,
        "campos": campos,
        "measures": measures,
        "include_totals": bool(spec.get("include_totals")),
        "unpivot": _unpivot_spec(spec.get("unpivot")),
        "titulo": str(spec.get("titulo") or spec.get("title") or "").strip(),
        "subtitulo": str(spec.get("subtitulo") or "").strip(),
        "label": str(spec.get("label") or "").strip(),
        "top_n": _top_n(spec),
        "orden": str(spec.get("orden") or "").strip().lower() or None,
        "leyenda": _flag(spec, "leyenda"),
        "etiquetas": _flag(spec, "etiquetas"),
        "color_base": _base_color(spec),
    }


def spec_columns(spec: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(spec, dict):
        return []
    columns = []
    for key in ("x", "y", "color", "field", "measure", "rows", "columns"):
        value = spec.get(key)
        if value not in (None, ""):
            columns.append(str(value))
    if spec.get("tipo") in TABLE_TYPES:
        columns.extend(table_fields(spec))
    for measure in _normalize_measures(spec.get("measures"), "count"):
        value = measure.get("field")
        if value not in (None, ""):
            columns.append(str(value))
    unpivot = _unpivot_spec(spec.get("unpivot"))
    if unpivot:
        columns.extend(unpivot["fields"])
    return list(dict.fromkeys(columns))


def _top_n(spec: Dict[str, Any]) -> Optional[int]:
    raw = spec.get("top_n")
    if raw in (None, "", 0, "0"):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError("Top N debe ser un numero entero.")
    if value < 1:
        return None
    return min(value, config.CHART_MAX_TOP_N)


def _normalize_measures(raw: Any, default_agg: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result: List[Dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            field = item.strip()
            if not field:
                continue
            if field == COUNT_MEASURE:
                result.append(
                    {
                        "field": None,
                        "agg": "count",
                        "label": "Total",
                        "formato": {},
                    }
                )
                continue
            result.append(
                {
                    "field": field,
                    "agg": default_agg,
                    "label": field,
                    "formato": {},
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        field = item.get("field") or item.get("column")
        field = str(field).strip() if field not in (None, "") else None
        if field == COUNT_MEASURE:
            field = None
            agg = "count"
        else:
            agg = str(item.get("agg") or default_agg).strip().lower()
            if agg == "mean":
                agg = "avg"
            if agg not in AGGREGATIONS:
                raise ValueError("Agregacion no soportada: {}".format(agg))
        label = str(item.get("label") or field or "Total").strip()
        formato = item.get("formato")
        result.append(
            {
                "field": field,
                "agg": agg,
                "label": label,
                "formato": formato if isinstance(formato, dict) else {},
            }
        )
    return result


def _unpivot_spec(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    fields = [
        str(item).strip()
        for item in (raw.get("fields") or [])
        if str(item).strip()
    ]
    if not fields:
        return None
    labels = raw.get("labels") if isinstance(raw.get("labels"), dict) else {}
    return {
        "fields": list(dict.fromkeys(fields)),
        "var": str(raw.get("var") or "medida").strip() or "medida",
        "value": str(raw.get("value") or "valor").strip() or "valor",
        "labels": {str(key): str(value) for key, value in labels.items()},
    }


def _apply_unpivot(
    frame: pd.DataFrame, unpivot: Optional[Dict[str, Any]]
) -> pd.DataFrame:
    if not unpivot or frame is None or frame.empty:
        return frame
    fields = [field for field in unpivot["fields"] if field in frame.columns]
    if not fields:
        return frame
    keep = [column for column in frame.columns if column not in fields]
    melted = frame.melt(
        id_vars=keep,
        value_vars=fields,
        var_name=unpivot["var"],
        value_name=unpivot["value"],
    )
    labels = unpivot.get("labels") or {}
    melted[unpivot["var"]] = melted[unpivot["var"]].map(
        lambda value: labels.get(str(value), str(value))
    )
    return melted


def _empty(message: str = "Sin datos para visualizar") -> go.Figure:
    figure = go.Figure()
    figure.add_annotation(
        text=message,
        x=0.5,
        y=0.5,
        xref="paper",
        yref="paper",
        showarrow=False,
        font=dict(color="#8FAEB4", size=13),
    )
    _theme(figure, cartesian=False)
    return figure


def _theme(
    figure: go.Figure,
    cartesian: bool = True,
    showlegend: Optional[bool] = None,
    legend_top: bool = False,
    title: str = "",
    subtitle: str = "",
) -> go.Figure:
    top_margin = 48 if title and subtitle else (34 if title else 12)
    figure.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Segoe UI, Arial, sans-serif", color=TEXT, size=11),
        margin=dict(l=12, r=14, t=top_margin, b=12),
        colorway=config.CHART_COLORS,
        showlegend=False if showlegend is None else bool(showlegend),
        legend=dict(
            orientation="h",
            yanchor="bottom" if not legend_top else "top",
            y=-0.2 if not legend_top else 1.02,
            x=0,
            font=dict(color=MUTED, size=10),
            bgcolor="rgba(0,0,0,0)",
        ),
        hoverlabel=dict(
            bgcolor="#002630",
            bordercolor="rgba(255,255,255,0.25)",
            font=dict(color="#FFFFFF", size=11),
        ),
    )
    if title:
        title_text = title
        if subtitle:
            title_text = (
                "{}<br><span style='font-size:11px;color:{}'>{}</span>".format(
                    title, MUTED, subtitle
                )
            )
        figure.update_layout(
            title=dict(text=title_text, x=0.01, font=dict(color=TEXT, size=14))
        )
    if cartesian:
        figure.update_xaxes(
            showgrid=False,
            zeroline=False,
            linecolor=GRID,
            tickfont=dict(color=MUTED, size=10),
            title_font=dict(color=MUTED, size=10),
            automargin=True,
        )
        figure.update_yaxes(
            showgrid=True,
            gridcolor=GRID,
            zeroline=False,
            linecolor=GRID,
            tickfont=dict(color=MUTED, size=10),
            title_font=dict(color=MUTED, size=10),
            automargin=True,
        )
    return figure


def _category_order(frame: pd.DataFrame, column: str) -> List[Any]:
    if column == "priority":
        present = set(frame[column].dropna().astype(str))
        order = [value for value in config.PRIORITY_ORDER if value in present]
        order += [value for value in present if value not in order]
        return order
    if column == "weekday":
        present = set(frame[column].dropna().astype(str))
        order = [value for value in config.WEEKDAYS_ES if value in present]
        order += [value for value in present if value not in order]
        return order
    return list(frame[column].dropna().unique())


def _aggregate(
    frame: pd.DataFrame,
    x: Optional[str],
    y: Optional[str],
    color: Optional[str],
    agg: str,
) -> pd.DataFrame:
    group_columns: List[str] = []
    if x:
        group_columns.append(x)
    if color and color != x:
        group_columns.append(color)

    if agg == "count":
        if group_columns:
            grouped = (
                frame.groupby(group_columns, dropna=False)
                .size()
                .reset_index(name="valor")
            )
        else:
            grouped = pd.DataFrame({"valor": [int(len(frame))]})
        return grouped

    if not y:
        raise ValueError("La agregacion {} requiere un campo.".format(agg))
    values = frame[y]
    if agg != "nunique":
        if str(values.dtype) == "boolean":
            values = values.astype("Int64")
        values = pd.to_numeric(values, errors="coerce")
    if group_columns:
        temp = frame[group_columns].copy()
        temp["valor"] = values
        if agg == "nunique":
            grouped = (
                temp.groupby(group_columns, dropna=False)["valor"]
                .nunique()
                .reset_index()
            )
        else:
            series = temp.groupby(group_columns, dropna=False)["valor"]
            grouped = getattr(series, _pandas_agg(agg))().reset_index()
        return grouped
    if agg == "nunique":
        return pd.DataFrame({"valor": [int(values.nunique(dropna=True))]})
    return pd.DataFrame(
        {"valor": [getattr(values, _pandas_agg(agg))()]}
    )


def _pandas_agg(agg: str) -> str:
    return "mean" if agg == "avg" else agg


def _sort_values(
    grouped: pd.DataFrame, spec: Dict[str, Any], default_desc: bool = True
) -> pd.DataFrame:
    if grouped.empty:
        return grouped
    top_n = spec.get("top_n")
    if top_n and spec.get("x") in grouped.columns:
        totals = (
            grouped.groupby(spec["x"], dropna=False)["valor"]
            .sum()
            .sort_values(ascending=False)
            .head(top_n)
        )
        grouped = grouped[grouped[spec["x"]].isin(totals.index)]
    order = spec.get("orden")
    if order in ("asc", "desc"):
        grouped = grouped.sort_values("valor", ascending=order == "asc")
    elif default_desc:
        grouped = grouped.sort_values("valor", ascending=False)
    return grouped


def _ordered_axis(
    grouped: pd.DataFrame, spec: Dict[str, Any]
) -> pd.DataFrame:
    x = spec.get("x")
    if not x or x not in grouped.columns:
        return grouped
    order = _category_order(grouped, x)
    if order and spec.get("orden") not in ("asc", "desc"):
        mapping = {value: index for index, value in enumerate(order)}
        grouped = grouped.copy()
        grouped["_orden"] = grouped[x].astype(str).map(
            lambda value: mapping.get(value, len(mapping))
        )
        grouped = grouped.sort_values("_orden").drop(columns=["_orden"])
    return grouped


def _bar(
    frame: pd.DataFrame, spec: Dict[str, Any]
) -> go.Figure:
    grouped = _aggregate(frame, spec["x"], spec["y"], spec["color"], spec["agg"])
    if grouped.empty:
        return _empty()
    grouped = _sort_values(
        grouped, spec, default_desc=spec["tipo"] != "bar_horizontal"
    )
    grouped = _ordered_axis(grouped, spec)
    x = spec["x"]
    color = spec["color"]
    horizontal = spec["tipo"] == "bar_horizontal"
    figure = go.Figure()

    if color and color != x and color in grouped.columns:
        pivot = grouped.pivot_table(
            index=x, columns=color, values="valor", aggfunc="sum", fill_value=0
        )
        if x == "priority" or x == "weekday":
            order = _category_order(grouped, x)
            pivot = pivot.reindex([value for value in order if value in pivot.index])
        for column in pivot.columns:
            values = pivot[column]
            figure.add_trace(
                go.Bar(
                    name=str(column),
                    x=values.index if not horizontal else values.values,
                    y=values.values if not horizontal else values.index,
                    orientation="h" if horizontal else "v",
                )
            )
        figure.update_layout(barmode="stack" if spec["tipo"] in ("bar_stacked", "bar_100") else "group")
        if spec["tipo"] == "bar_100":
            figure.update_layout(barnorm="percent")
        return _theme(
            figure,
            showlegend=_legend(spec, True),
            title=spec.get("titulo", ""),
            subtitle=spec.get("subtitulo", ""),
        )

    labels = grouped[x].astype(str) if x == "weekday" or x == "priority" else grouped[x]
    values = grouped["valor"]
    show_labels = _labels(spec)
    figure.add_trace(
        go.Bar(
            x=values if horizontal else labels,
            y=labels if horizontal else values,
            orientation="h" if horizontal else "v",
            marker_color=_color(spec),
            text=values if show_labels else None,
            textposition="outside" if show_labels else "none",
            cliponaxis=False,
            hovertemplate="%{y}<br><b>%{x:,}</b><extra></extra>"
            if horizontal
            else "%{x}<br><b>%{y:,}</b><extra></extra>",
        )
    )
    return _theme(
        figure,
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def _line(
    frame: pd.DataFrame, spec: Dict[str, Any], area: bool
) -> go.Figure:
    grouped = _aggregate(frame, spec["x"], spec["y"], spec["color"], spec["agg"])
    if grouped.empty:
        return _empty()
    x = spec["x"]
    color = spec["color"]
    grouped = grouped.sort_values(x, kind="mergesort")
    figure = go.Figure()

    if color and color != x and color in grouped.columns:
        for column, subset in grouped.groupby(color, dropna=False):
            subset = subset.sort_values(x, kind="mergesort")
            figure.add_trace(
                go.Scatter(
                    name=str(column),
                    x=subset[x],
                    y=subset["valor"],
                    mode="lines+markers",
                    fill="tozeroy" if area else None,
                )
            )
        return _theme(
            figure,
            showlegend=_legend(spec, True),
            title=spec.get("titulo", ""),
            subtitle=spec.get("subtitulo", ""),
        )

    figure.add_trace(
        go.Scatter(
            x=grouped[x],
            y=grouped["valor"],
            mode="lines+markers",
            line=dict(color=_color(spec), width=2.5),
            fill="tozeroy" if area else None,
            fillcolor="rgba(225,37,27,0.16)" if area else None,
            hovertemplate="%{x}<br><b>%{y:,}</b><extra></extra>",
        )
    )
    return _theme(
        figure,
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def _pie(frame: pd.DataFrame, spec: Dict[str, Any], hole: float) -> go.Figure:
    grouped = _aggregate(frame, spec["x"], spec["y"], None, spec["agg"])
    if grouped.empty:
        return _empty()
    grouped = _sort_values(grouped, spec)
    grouped = _ordered_axis(grouped, spec)
    labels = grouped[spec["x"]].astype(str)
    figure = go.Figure(
        go.Pie(
            labels=labels,
            values=grouped["valor"],
            hole=hole,
            sort=False,
            marker=dict(
                colors=[
                    _color(spec, index) for index in range(len(grouped))
                ],
                line=dict(color=TEAL_DARK, width=2),
            ),
            textinfo="percent" if _labels(spec) else "none",
            textfont=dict(color="#FFFFFF", size=11),
        )
    )
    return _theme(
        figure,
        cartesian=False,
        showlegend=_legend(spec, True),
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def _scatter(frame: pd.DataFrame, spec: Dict[str, Any]) -> go.Figure:
    plot_frame = frame
    if len(plot_frame) > config.MAX_SCATTER_POINTS:
        plot_frame = plot_frame.sample(
            n=config.MAX_SCATTER_POINTS, random_state=0
        )
    figure = go.Figure()
    color = spec["color"]
    if color and color in plot_frame.columns:
        for column, subset in plot_frame.groupby(color, dropna=False):
            figure.add_trace(
                go.Scatter(
                    name=str(column),
                    x=subset[spec["x"]],
                    y=subset[spec["y"]],
                    mode="markers",
                    marker=dict(size=7),
                )
            )
        return _theme(
            figure,
            showlegend=_legend(spec, True),
            title=spec.get("titulo", ""),
            subtitle=spec.get("subtitulo", ""),
        )
    figure.add_trace(
        go.Scatter(
            x=plot_frame[spec["x"]],
            y=plot_frame[spec["y"]],
            mode="markers",
            marker=dict(size=7, color=_color(spec)),
        )
    )
    return _theme(
        figure,
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def _histogram(frame: pd.DataFrame, spec: Dict[str, Any]) -> go.Figure:
    values = pd.to_numeric(frame[spec["x"]], errors="coerce").dropna()
    if values.empty:
        return _empty("Sin datos numericos para el histograma")
    figure = go.Figure(
        go.Histogram(
            x=values,
            marker_color=_color(spec),
            nbinsx=min(30, max(8, int(math.sqrt(len(values))))),
        )
    )
    return _theme(
        figure,
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def _box(frame: pd.DataFrame, spec: Dict[str, Any]) -> go.Figure:
    values = pd.to_numeric(frame[spec["y"]], errors="coerce")
    figure = go.Figure()
    x = spec.get("x")
    if x:
        for index, (column, subset) in enumerate(
            frame.assign(_valor=values).groupby(x, dropna=False)
        ):
            data = subset["_valor"].dropna()
            if data.empty:
                continue
            figure.add_trace(
                go.Box(
                    y=data,
                    name=str(column),
                    marker_color=_color(spec, index),
                    boxpoints=False,
                    showlegend=False,
                )
            )
    else:
        figure.add_trace(
            go.Box(
                y=values.dropna(),
                name=spec["y"],
                marker_color=_color(spec),
                boxpoints=False,
                showlegend=False,
            )
        )
    return _theme(
        figure,
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def _heatmap(frame: pd.DataFrame, spec: Dict[str, Any]) -> go.Figure:
    x = spec["x"]
    y = spec["y"]
    measure = spec.get("measure") or spec.get("field") or spec.get("y")
    agg = spec["agg"]
    if agg == "count":
        grouped = (
            frame.groupby([y, x], dropna=False)
            .size()
            .reset_index(name="valor")
        )
    else:
        source = frame[[y, x]].copy()
        numeric = pd.to_numeric(frame[measure], errors="coerce")
        source["valor"] = numeric
        series = source.groupby([y, x], dropna=False)["valor"]
        if agg == "nunique":
            grouped = series.nunique().reset_index()
        else:
            grouped = getattr(series, _pandas_agg(agg))().reset_index()
        grouped = grouped.rename(columns={grouped.columns[-1]: "valor"})

    pivot = grouped.pivot_table(
        index=y, columns=x, values="valor", aggfunc="sum", fill_value=0
    )
    if x == "hour":
        if pivot.columns.dtype.kind in "iu":
            desired = list(range(24))
        else:
            desired = [str(hour) for hour in range(24)]
        pivot = pivot.reindex(columns=desired, fill_value=0)
    if y == "weekday":
        order = [value for value in config.WEEKDAYS_ES if value in pivot.index]
        pivot = pivot.reindex(order)
    figure = go.Figure(
        go.Heatmap(
            z=pivot.values,
            x=[str(column) for column in pivot.columns],
            y=[str(index) for index in pivot.index],
            colorscale=[
                [0.0, "#003B49"],
                [0.35, "#0E6B72"],
                [0.70, "#F2A900"],
                [1.0, "#E1251B"],
            ],
            colorbar=dict(
                thickness=8,
                len=0.7,
                tickfont=dict(color=MUTED, size=9),
                outlinewidth=0,
            ),
        )
    )
    return _theme(
        figure,
        title=spec.get("titulo", ""),
        subtitle=spec.get("subtitulo", ""),
    )


def build_figure(frame: pd.DataFrame, spec: Dict[str, Any]) -> go.Figure:
    normalized = validate_spec(spec, [str(name) for name in frame.columns])
    tipo = normalized["tipo"]
    if tipo in KPI_TYPES or tipo in TABLE_TYPES:
        raise ValueError("El tipo {} no produce una figura.".format(tipo))
    if frame is None or frame.empty:
        return _empty()
    if tipo == "bar":
        return _bar(frame, normalized)
    if tipo == "bar_stacked":
        return _bar(frame, normalized)
    if tipo == "bar_100":
        return _bar(frame, normalized)
    if tipo == "bar_horizontal":
        return _bar(frame, normalized)
    if tipo == "line":
        return _line(frame, normalized, area=False)
    if tipo == "area":
        return _line(frame, normalized, area=True)
    if tipo == "pie":
        return _pie(frame, normalized, hole=0.0)
    if tipo == "doughnut":
        return _pie(frame, normalized, hole=0.6)
    if tipo == "scatter":
        return _scatter(frame, normalized)
    if tipo == "histogram":
        return _histogram(frame, normalized)
    if tipo == "box":
        return _box(frame, normalized)
    if tipo == "heatmap":
        return _heatmap(frame, normalized)
    raise ValueError("Tipo de grafica no soportado: {}".format(tipo))


def _numeric_value(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def build_kpi(frame: pd.DataFrame, spec: Dict[str, Any]) -> Dict[str, Any]:
    normalized = validate_spec(spec, [str(name) for name in frame.columns])
    agg = normalized["agg"]
    field = normalized["field"]
    if agg == "count":
        value = int(len(frame))
    else:
        values = frame[field]
        if agg != "nunique":
            if str(values.dtype) == "boolean":
                values = values.astype("Int64")
            values = pd.to_numeric(values, errors="coerce")
            value = getattr(values, _pandas_agg(agg))()
        else:
            value = int(values.nunique(dropna=True))
    return {
        "kind": "kpi",
        "value": _numeric_value(value),
        "label": normalized.get("label") or normalized.get("titulo") or str(field or "Total"),
        "agg": agg,
        "field": field,
    }


def build_table(
    frame: pd.DataFrame, spec: Dict[str, Any], limit: int = 100
) -> Dict[str, Any]:
    normalized = validate_spec(spec, [str(name) for name in frame.columns])
    columns = normalized["campos"] or [str(name) for name in frame.columns]
    subset = frame[columns].head(max(1, int(limit)))
    return {
        "kind": "table",
        "campos": columns,
        "columns": analytics.column_profile(frame[columns]),
        "rows": analytics.json_records(subset),
        "titulo": normalized.get("titulo", ""),
    }


def _unique_label(label: str, used: set) -> str:
    base = str(label or "Valor")
    candidate = base
    index = 2
    while candidate in used:
        candidate = "{} ({})".format(base, index)
        index += 1
    used.add(candidate)
    return candidate


def _measure_total(frame: pd.DataFrame, measure: Dict[str, Any]) -> Any:
    field = measure.get("field")
    agg = measure.get("agg") or "count"
    if agg == "count":
        if field and field in frame.columns:
            return int(frame[field].count())
        return int(len(frame))
    if not field or field not in frame.columns:
        return None
    values = pd.to_numeric(frame[field], errors="coerce")
    if agg == "nunique":
        return int(values.nunique(dropna=True))
    return _numeric_value(getattr(values, _pandas_agg(agg))())


def _subset_by_value(
    frame: pd.DataFrame, column: Optional[str], value: Any
) -> pd.DataFrame:
    if not column or column not in frame.columns:
        return frame
    series = frame[column]
    if pd.isna(value):
        return frame[series.isna()]
    return frame[series.astype(str) == str(value)]


def build_pivot(frame: pd.DataFrame, spec: Dict[str, Any]) -> Dict[str, Any]:
    normalized = validate_spec(spec, [str(name) for name in frame.columns])
    rows = normalized.get("rows")
    columns_col = normalized.get("columns")
    measures = normalized.get("measures") or []
    measure = normalized.get("measure")
    agg = normalized["agg"]
    titulo = normalized.get("titulo", "")

    if frame is None or frame.empty or rows not in frame.columns:
        return {"kind": "table", "columns": [], "rows": [], "titulo": titulo}

    if measures:
        used_labels: set = set()
        labels: List[str] = []
        result: Optional[pd.DataFrame] = None
        formats: Dict[str, Any] = {}
        measure_formats: Dict[str, Any] = {}
        generated: Dict[str, List[Tuple[str, Any]]] = {}
        for item in measures:
            field = item.get("field")
            magg = item.get("agg") or "count"
            label = _unique_label(item.get("label") or field or "Total", used_labels)
            labels.append(label)
            measure_formats[label] = item.get("formato") or {}
            if columns_col and columns_col in frame.columns:
                if magg == "count":
                    if field and field in frame.columns:
                        grouped = (
                            frame.groupby([rows, columns_col], dropna=False)[field]
                            .count()
                            .reset_index(name=label)
                        )
                    else:
                        grouped = (
                            frame.groupby([rows, columns_col], dropna=False)
                            .size()
                            .reset_index(name=label)
                        )
                else:
                    if not field or field not in frame.columns:
                        raise ValueError(
                            "La medida {} requiere una columna.".format(label)
                        )
                    grouped = (
                        frame.groupby([rows, columns_col], dropna=False)[field]
                        .agg(_pandas_agg(magg))
                        .reset_index(name=label)
                    )
                pivot = grouped.pivot_table(
                    index=rows,
                    columns=columns_col,
                    values=label,
                    aggfunc="sum",
                    fill_value=0,
                )
                generated[label] = [
                    ("{} · {}".format(label, column), column)
                    for column in pivot.columns
                ]
                pivot.columns = [header for header, _ in generated[label]]
                grouped = pivot.reset_index()
            else:
                if magg == "count":
                    if field and field in frame.columns:
                        grouped = (
                            frame.groupby(rows, dropna=False)[field]
                            .count()
                            .reset_index(name=label)
                        )
                    else:
                        grouped = (
                            frame.groupby(rows, dropna=False)
                            .size()
                            .reset_index(name=label)
                        )
                else:
                    if not field or field not in frame.columns:
                        raise ValueError(
                            "La medida {} requiere una columna.".format(label)
                        )
                    grouped = (
                        frame.groupby(rows, dropna=False)[field]
                        .agg(_pandas_agg(magg))
                        .reset_index(name=label)
                    )
            if result is None:
                result = grouped
            else:
                result = result.merge(grouped, on=rows, how="outer")

        if normalized.get("include_totals") and result is not None:
            total: Dict[str, Any] = {rows: "Total"}
            if generated:
                for item, label in zip(measures, labels):
                    for header, value in generated.get(label, []):
                        total[header] = _measure_total(
                            _subset_by_value(frame, columns_col, value), item
                        )
            else:
                for item, label in zip(measures, labels):
                    total[label] = _measure_total(frame, item)
            result = pd.concat(
                [result, pd.DataFrame([total])], ignore_index=True
            )

        if result is None:
            return {"kind": "table", "columns": [], "rows": [], "titulo": titulo}
        if generated:
            for label in labels:
                for header, _ in generated.get(label, []):
                    formats[header] = measure_formats.get(label) or {}
        else:
            formats = dict(measure_formats)
        ordered = [rows] + [
            label for label in labels if label in result.columns
        ]
        ordered += [column for column in result.columns if column not in ordered]
        grouped = result[ordered]
    elif columns_col and columns_col in frame.columns:
        if agg == "count":
            grouped = (
                frame.groupby([rows, columns_col], dropna=False)
                .size()
                .reset_index(name="valor")
            )
            pivot = grouped.pivot_table(
                index=rows,
                columns=columns_col,
                values="valor",
                aggfunc="sum",
                fill_value=0,
            )
        else:
            grouped = (
                frame.groupby([rows, columns_col], dropna=False)[measure]
                .agg(_pandas_agg(agg))
                .reset_index()
            )
            pivot = grouped.pivot_table(
                index=rows,
                columns=columns_col,
                values=measure,
                aggfunc=_pandas_agg(agg),
                fill_value=0,
            )
        pivot = pivot.reset_index()
        grouped = pivot
        formats = {}
    else:
        if agg == "count" or not measure:
            grouped = (
                frame.groupby(rows, dropna=False)
                .size()
                .reset_index(name="valor")
            )
        else:
            grouped = (
                frame.groupby(rows, dropna=False)[measure]
                .agg(_pandas_agg(agg))
                .reset_index()
            )
        formats = {}

    records = analytics.json_records(grouped)
    headers = [str(name) for name in grouped.columns]
    payload = {
        "kind": "table",
        "columns": headers,
        "rows": records,
        "titulo": titulo,
    }
    if formats:
        payload["formato"] = formats
    return payload


def prepare_frame(
    frame: pd.DataFrame, spec: Dict[str, Any]
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Aplica unpivot (wide->long) y devuelve el spec sin esa clave.

    Se usa tanto para payloads del dashboard como para los exports PPT/Excel,
    de modo que ambos caminos resuelvan las fases de igual forma.
    """
    if frame is None:
        return frame, spec
    normalized = validate_spec(spec, [str(name) for name in frame.columns])
    unpivot = normalized.get("unpivot")
    if not unpivot:
        return frame, spec
    melted = _apply_unpivot(frame, unpivot)
    normalized = dict(normalized)
    normalized["unpivot"] = None
    return melted, normalized


def build_payload(frame: pd.DataFrame, spec: Dict[str, Any]) -> Dict[str, Any]:
    frame, spec = prepare_frame(frame, spec)
    normalized = validate_spec(spec, [str(name) for name in frame.columns])
    tipo = normalized["tipo"]
    if tipo in KPI_TYPES:
        return build_kpi(frame, normalized)
    if tipo in PIVOT_TYPES:
        return build_pivot(frame, normalized)
    if tipo in TABLE_TYPES:
        return build_table(frame, normalized)
    if frame is None or frame.empty:
        figure = _empty()
    else:
        figure = build_figure(frame, normalized)
    return {"kind": "figure", "figure": json.loads(figure.to_json())}
