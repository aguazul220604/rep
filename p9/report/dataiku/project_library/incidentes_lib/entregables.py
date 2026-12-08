# -*- coding: utf-8 -*-
"""Generacion de entregables de negocio, incluido el PowerPoint editable."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from . import charts, parsing


ANCHO = Inches(13.333)
ALTO = Inches(7.5)
MARGEN = Inches(0.55)
FUENTE = "Segoe UI"

FONDO = RGBColor(0xF6, 0xFA, 0xFA)
BLANCO = RGBColor(0xFF, 0xFF, 0xFF)
TEAL_DARK = RGBColor(0x00, 0x3B, 0x49)
TEAL = RGBColor(0x00, 0x5A, 0x6E)
RED = RGBColor(0xE1, 0x25, 0x1B)
AMBER = RGBColor(0xF2, 0xA9, 0x00)
MINT = RGBColor(0x4F, 0xB3, 0xA9)
TEXTO = RGBColor(0x1B, 0x2B, 0x30)
MUTED = RGBColor(0x5E, 0x7A, 0x80)
GRID = RGBColor(0xDD, 0xE7, 0xE7)
NARANJA = RGBColor(0xFF, 0x8A, 0x65)

PRIORIDAD_RGB = {
    "1 - Critical": RGBColor(0x8E, 0x1B, 0x16),
    "2 - High": RED,
    "3 - Moderate": AMBER,
    "4 - Low": MINT,
    "No especificada": RGBColor(0x6F, 0x8F, 0x95),
}


def _mix(color_a: RGBColor, color_b: RGBColor, t: float) -> RGBColor:
    t = max(0.0, min(1.0, t))
    return RGBColor(
        int(color_a[0] + (color_b[0] - color_a[0]) * t),
        int(color_a[1] + (color_b[1] - color_a[1]) * t),
        int(color_a[2] + (color_b[2] - color_a[2]) * t),
    )


def _fmt_int(valor: Any) -> str:
    if valor is None:
        return "—"
    return "{:,}".format(int(valor))


def _fmt_hours(valor: Any) -> str:
    if valor is None or pd.isna(valor):
        return "—"
    return "{:.2f}".format(float(valor))


def _fmt_pct(valor: Any) -> str:
    if valor is None or pd.isna(valor):
        return "—"
    return "{:.1f}%".format(float(valor))


def _truncate(valor: Any, limite: int) -> str:
    texto = "" if valor is None or pd.isna(valor) else str(valor)
    texto = texto.replace("\n", " ").strip()
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def _periodo(metadata: Optional[Dict[str, Any]], frame: pd.DataFrame) -> str:
    metadata = metadata or {}
    inicio = metadata.get("min_date")
    fin = metadata.get("max_date")
    if not inicio and "opened_at" in frame.columns and not frame.empty:
        inicio = frame["opened_at"].min().date().isoformat()
    if not fin and "opened_at" in frame.columns and not frame.empty:
        fin = frame["opened_at"].max().date().isoformat()
    if inicio and fin:
        return "{} – {}".format(inicio, fin)
    return "Periodo no disponible"


def _blank_layout(prs: Presentation):
    for layout in prs.slide_layouts:
        if layout.name.strip().lower() in ("blank", "en blanco"):
            return layout
    return prs.slide_layouts[-1]


def _presentacion(plantilla_bytes: Optional[bytes]) -> Presentation:
    if plantilla_bytes:
        try:
            prs = Presentation(io.BytesIO(plantilla_bytes))
        except Exception:
            prs = Presentation()
    else:
        prs = Presentation()
    prs.slide_width = ANCHO
    prs.slide_height = ALTO
    return prs


def _estilo_run(run, size: float, bold: bool = False, color: RGBColor = TEXTO) -> None:
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = FUENTE
    run.font.color.rgb = color


def _textbox(
    slide,
    left,
    top,
    width,
    height,
    text: Any,
    size: float = 13,
    bold: bool = False,
    color: RGBColor = TEXTO,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
):
    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = Inches(0.02)
    frame.margin_right = Inches(0.02)
    frame.margin_top = Inches(0.02)
    frame.margin_bottom = Inches(0.02)
    frame.vertical_anchor = anchor
    frame.text = ""
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    run = paragraph.add_run()
    run.text = "" if text is None else str(text)
    _estilo_run(run, size, bold, color)
    return box


def _rect(
    slide,
    left,
    top,
    width,
    height,
    fill: RGBColor,
    line: Optional[RGBColor] = None,
    shape=MSO_SHAPE.RECTANGLE,
):
    figura = slide.shapes.add_shape(shape, left, top, width, height)
    figura.fill.solid()
    figura.fill.fore_color.rgb = fill
    if line is None:
        figura.line.fill.background()
    else:
        figura.line.color.rgb = line
        figura.line.width = Pt(0.75)
    return figura


def _fondo(slide, color: RGBColor) -> None:
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = color


def _titulo_slide(slide, titulo: str, subtitulo: Optional[str] = None) -> None:
    _rect(slide, 0, 0, ANCHO, Inches(0.10), TEAL_DARK)
    _textbox(
        slide,
        MARGEN,
        Inches(0.28),
        ANCHO - 2 * MARGEN,
        Inches(0.48),
        titulo,
        size=24,
        bold=True,
        color=TEAL_DARK,
    )
    if subtitulo:
        _textbox(
            slide,
            MARGEN,
            Inches(0.74),
            ANCHO - 2 * MARGEN,
            Inches(0.30),
            subtitulo,
            size=11,
            color=MUTED,
        )
    _rect(slide, MARGEN, Inches(1.08), ANCHO - 2 * MARGEN, Inches(0.015), GRID)


def _footer(slide, numero: int) -> None:
    _textbox(
        slide,
        MARGEN,
        ALTO - Inches(0.38),
        Inches(8.0),
        Inches(0.22),
        "Banamex | Reporte de Incidentes",
        size=8,
        color=MUTED,
    )
    _textbox(
        slide,
        ANCHO - MARGEN - Inches(0.8),
        ALTO - Inches(0.38),
        Inches(0.8),
        Inches(0.22),
        str(numero),
        size=8,
        color=MUTED,
        align=PP_ALIGN.RIGHT,
    )


def _nuevo_slide(
    prs: Presentation, titulo: str, subtitulo: Optional[str], numero: int
):
    slide = prs.slides.add_slide(_blank_layout(prs))
    _fondo(slide, FONDO)
    _titulo_slide(slide, titulo, subtitulo)
    _footer(slide, numero)
    return slide


def _kpi_card(
    slide,
    left,
    top,
    width,
    height,
    etiqueta: str,
    valor: str,
    pista: Optional[str] = None,
) -> None:
    card = _rect(
        slide,
        left,
        top,
        width,
        height,
        BLANCO,
        GRID,
        MSO_SHAPE.ROUNDED_RECTANGLE,
    )
    frame = card.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = Inches(0.14)
    frame.margin_right = Inches(0.10)
    frame.margin_top = Inches(0.08)
    frame.margin_bottom = Inches(0.06)
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    p1 = frame.paragraphs[0]
    p1.alignment = PP_ALIGN.LEFT
    r1 = p1.add_run()
    r1.text = etiqueta.upper()
    _estilo_run(r1, 8.5, True, MUTED)
    p2 = frame.add_paragraph()
    p2.alignment = PP_ALIGN.LEFT
    p2.space_before = Pt(2)
    r2 = p2.add_run()
    r2.text = valor
    _estilo_run(r2, 22, True, TEAL_DARK)
    if pista:
        p3 = frame.add_paragraph()
        p3.alignment = PP_ALIGN.LEFT
        r3 = p3.add_run()
        r3.text = pista
        _estilo_run(r3, 8, False, MUTED)


def _bullets(
    slide,
    left,
    top,
    width,
    height,
    items: Sequence[str],
    size: float = 12.5,
    color: RGBColor = TEXTO,
) -> None:
    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = Inches(0.04)
    frame.margin_right = Inches(0.04)
    frame.margin_top = Inches(0.02)
    frame.margin_bottom = Inches(0.02)
    frame.text = ""
    for index, item in enumerate(items):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.space_after = Pt(7)
        paragraph.line_spacing = 1.05
        run = paragraph.add_run()
        run.text = "• " + str(item)
        _estilo_run(run, size, False, color)


def _sin_datos(slide, left, top, width, height, titulo: str) -> None:
    _textbox(
        slide,
        left,
        top,
        width,
        Inches(0.32),
        titulo,
        size=12,
        bold=True,
        color=TEAL_DARK,
    )
    box = _rect(
        slide,
        left,
        top + Inches(0.36),
        width,
        max(height - Inches(0.36), Inches(1.0)),
        BLANCO,
        GRID,
        MSO_SHAPE.ROUNDED_RECTANGLE,
    )
    frame = box.text_frame
    frame.text = "Sin datos para este bloque"
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    for paragraph in frame.paragraphs:
        paragraph.alignment = PP_ALIGN.CENTER
        for run in paragraph.runs:
            _estilo_run(run, 11, False, MUTED)


def _estilo_titulo_chart(chart_title) -> None:
    paragraph = chart_title.text_frame.paragraphs[0]
    for run in paragraph.runs:
        _estilo_run(run, 12, True, TEAL_DARK)


def _chart(
    slide,
    left,
    top,
    width,
    height,
    titulo: str,
    categories: Sequence[Any],
    values: Sequence[Any],
    serie: str,
    tipo,
    color: RGBColor = TEAL,
    numero_formato: str = "#,##0",
    leyenda: bool = False,
    colores_puntos: Optional[Sequence[RGBColor]] = None,
) -> None:
    categorias = [str(value) for value in categories]
    valores = [0.0 if value is None or pd.isna(value) else float(value) for value in values]
    if not categorias or not valores:
        _sin_datos(slide, left, top, width, height, titulo)
        return

    data = CategoryChartData()
    data.categories = categorias
    data.add_series(serie, valores)
    chart_frame = slide.shapes.add_chart(tipo, left, top, width, height, data)
    chart = chart_frame.chart
    chart.font.name = FUENTE
    chart.font.size = Pt(9)
    chart.font.color.rgb = TEXTO
    chart.has_title = True
    chart.chart_title.text_frame.text = titulo
    _estilo_titulo_chart(chart.chart_title)
    chart.has_legend = bool(leyenda)
    if leyenda:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(8)
        chart.legend.font.color.rgb = MUTED

    plot = chart.plots[0]
    es_pie = tipo in (XL_CHART_TYPE.PIE, XL_CHART_TYPE.DOUGHNUT)
    es_linea = tipo == XL_CHART_TYPE.LINE
    if not es_linea and not es_pie:
        plot.gap_width = 45
        plot.overlap = 0

    series = chart.series[0]
    if es_linea:
        series.format.line.color.rgb = color
        series.format.line.width = Pt(2.25)
        series.smooth = False
        plot.has_data_labels = False
    elif es_pie:
        plot.vary_by_categories = not bool(colores_puntos)
        plot.has_data_labels = True
        labels = plot.data_labels
        labels.show_percentage = True
        labels.show_value = False
        labels.show_category_name = False
        labels.font.size = Pt(9)
        labels.font.color.rgb = TEXTO
        if tipo != XL_CHART_TYPE.DOUGHNUT:
            labels.position = XL_LABEL_POSITION.BEST_FIT
        if colores_puntos:
            for index, punto_color in enumerate(colores_puntos):
                if index < len(series.points):
                    point = series.points[index]
                    point.format.fill.solid()
                    point.format.fill.fore_color.rgb = punto_color
    else:
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = color
        plot.has_data_labels = True
        labels = plot.data_labels
        labels.show_value = True
        labels.number_format = numero_formato
        labels.number_format_is_linked = False
        labels.position = XL_LABEL_POSITION.OUTSIDE_END
        labels.font.size = Pt(8)
        labels.font.color.rgb = TEXTO

    if not es_pie:
        try:
            chart.value_axis.has_major_gridlines = True
            chart.value_axis.major_gridlines.format.line.color.rgb = GRID
            chart.value_axis.tick_labels.font.size = Pt(8)
            chart.value_axis.tick_labels.font.color.rgb = MUTED
            chart.value_axis.tick_labels.number_format = numero_formato
            chart.value_axis.tick_labels.number_format_is_linked = False
            chart.category_axis.tick_labels.font.size = Pt(8)
            chart.category_axis.tick_labels.font.color.rgb = MUTED
        except Exception:
            pass


def _set_cell(
    cell,
    text: Any,
    size: float = 9,
    bold: bool = False,
    color: RGBColor = TEXTO,
    fill: RGBColor = BLANCO,
    align=PP_ALIGN.LEFT,
) -> None:
    cell.text = "" if text is None else str(text)
    cell.margin_left = Inches(0.04)
    cell.margin_right = Inches(0.04)
    cell.margin_top = Inches(0.01)
    cell.margin_bottom = Inches(0.01)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.fill.solid()
    cell.fill.fore_color.rgb = fill
    paragraph = cell.text_frame.paragraphs[0]
    paragraph.alignment = align
    for run in paragraph.runs:
        _estilo_run(run, size, bold, color)


def _tabla(
    slide,
    left,
    top,
    width,
    height,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    col_widths: Optional[Sequence[Any]] = None,
    font_size: float = 9,
    header_size: float = 9,
):
    total_rows = len(rows) + 1
    total_cols = len(headers)
    shape = slide.shapes.add_table(
        total_rows, total_cols, left, top, width, height
    )
    table = shape.table
    table.horz_banding = False
    if col_widths:
        for index, ancho in enumerate(col_widths):
            table.columns[index].width = ancho
    for col, header in enumerate(headers):
        _set_cell(
            table.cell(0, col),
            header,
            size=header_size,
            bold=True,
            color=BLANCO,
            fill=TEAL_DARK,
            align=PP_ALIGN.CENTER,
        )
    for row_index, row in enumerate(rows, start=1):
        fill = BLANCO if row_index % 2 else RGBColor(0xF0, 0xF5, 0xF5)
        for col, value in enumerate(row):
            _set_cell(
                table.cell(row_index, col),
                value,
                size=font_size,
                fill=fill,
            )
    return table


def highlights(frame: pd.DataFrame, kpis: Dict[str, Any]) -> List[str]:
    if frame is None or frame.empty:
        return ["Sin datos para el periodo seleccionado."]

    total = int(kpis.get("total") or len(frame))
    items: List[str] = []
    inicio = frame["opened_at"].min().strftime("%d/%m/%Y")
    fin = frame["opened_at"].max().strftime("%d/%m/%Y")
    items.append(
        "{} incidentes entre el {} y el {}.".format(_fmt_int(total), inicio, fin)
    )

    prioridad = frame["priority"].value_counts()
    if not prioridad.empty:
        top_prioridad = str(prioridad.index[0])
        top_total = int(prioridad.iloc[0])
        criticos = int((frame["priority"] == "1 - Critical").sum())
        items.append(
            "Prioridad más frecuente: {} ({} incidentes); {} críticos ({}).".format(
                top_prioridad,
                _fmt_int(top_total),
                _fmt_int(criticos),
                _fmt_pct(criticos / total * 100),
            )
        )

    apps = frame["app"].value_counts()
    if not apps.empty:
        items.append(
            "Aplicación con más incidentes: {} ({}).".format(
                _truncate(apps.index[0], 42), _fmt_int(int(apps.iloc[0]))
            )
        )

    items.append(
        "MTTR mediana {} h; P90 {} h.".format(
            _fmt_hours(kpis.get("mttr_median")),
            _fmt_hours(kpis.get("mttr_p90")),
        )
    )

    items.append(
        "{} de los incidentes están cerrados; TSA activo en {}.".format(
            _fmt_pct(kpis.get("closed_pct")),
            _fmt_pct(
                (frame["tsa"] == "Si").mean() * 100 if "tsa" in frame.columns else None
            ),
        )
    )

    reasignaciones = kpis.get("reassign_avg")
    if reasignaciones is not None and not pd.isna(reasignaciones):
        items.append(
            "Promedio de reasignaciones por incidente: {}.".format(
                _fmt_hours(reasignaciones)
            )
        )
    return items[:6]


def _portada(prs: Presentation, metadata: Dict[str, Any], kpis: Dict[str, Any], frame: pd.DataFrame) -> None:
    slide = prs.slides.add_slide(_blank_layout(prs))
    _fondo(slide, TEAL_DARK)
    _rect(slide, 0, 0, Inches(0.22), ALTO, MINT)
    _textbox(
        slide,
        Inches(0.9),
        Inches(1.25),
        Inches(11.2),
        Inches(0.55),
        "Banamex",
        size=18,
        bold=True,
        color=MINT,
    )
    _textbox(
        slide,
        Inches(0.9),
        Inches(1.95),
        Inches(11.2),
        Inches(1.5),
        "Reporte de Incidentes",
        size=44,
        bold=True,
        color=BLANCO,
    )
    _textbox(
        slide,
        Inches(0.9),
        Inches(3.15),
        Inches(11.2),
        Inches(0.5),
        "Resumen ejecutivo y detalle operativo",
        size=20,
        color=RGBColor(0xBF, 0xD9, 0xDD),
    )
    _textbox(
        slide,
        Inches(0.9),
        Inches(4.05),
        Inches(11.2),
        Inches(0.35),
        _periodo(metadata, frame),
        size=15,
        bold=True,
        color=MINT,
    )
    _textbox(
        slide,
        Inches(0.9),
        Inches(6.55),
        Inches(11.2),
        Inches(0.3),
        "Generado el {} · Fuente: {}".format(
            datetime.now().strftime("%d/%m/%Y %H:%M"),
            (metadata or {}).get("source", "reporte de incidentes"),
        ),
        size=10,
        color=RGBColor(0x9F, 0xC3, 0xC8),
    )
    _textbox(
        slide,
        Inches(0.9),
        Inches(6.15),
        Inches(11.2),
        Inches(0.3),
        "{} incidentes · {} grupos · {} cerrados".format(
            _fmt_int(kpis.get("total")),
            _fmt_int(kpis.get("groups")),
            _fmt_pct(kpis.get("closed_pct")),
        ),
        size=13,
        bold=True,
        color=BLANCO,
    )


def _resumen_ejecutivo(prs: Presentation, frame: pd.DataFrame, kpis: Dict[str, Any], numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Resumen ejecutivo",
        "Indicadores principales y hallazgos del periodo",
        numero,
    )
    ancho_card = Inches(2.42)
    alto_card = Inches(1.05)
    gap = Inches(0.14)
    top = Inches(1.35)
    for index, (etiqueta, valor, pista) in enumerate(
        [
            ("Incidentes", _fmt_int(kpis.get("total")), "Total del periodo"),
            ("MTTR mediana", _fmt_hours(kpis.get("mttr_median")), "Horas"),
            ("MTTR P90", _fmt_hours(kpis.get("mttr_p90")), "Horas"),
            ("% cerrados", _fmt_pct(kpis.get("closed_pct")), "Estado Closed"),
            ("Grupos", _fmt_int(kpis.get("groups")), "Grupos activos"),
            (
                "Reasignaciones",
                _fmt_hours(kpis.get("reassign_avg")),
                "Promedio por incidente",
            ),
        ]
    ):
        fila = index // 3
        columna = index % 3
        _kpi_card(
            slide,
            MARGEN + columna * (ancho_card + gap),
            top + fila * (alto_card + gap),
            ancho_card,
            alto_card,
            etiqueta,
            valor,
            pista,
        )

    panel_left = MARGEN + 3 * (ancho_card + gap) + Inches(0.18)
    panel_top = Inches(1.35)
    panel_width = ANCHO - panel_left - MARGEN
    panel_height = Inches(3.35)
    _rect(
        slide,
        panel_left,
        panel_top,
        panel_width,
        panel_height,
        BLANCO,
        GRID,
        MSO_SHAPE.ROUNDED_RECTANGLE,
    )
    _textbox(
        slide,
        panel_left + Inches(0.18),
        panel_top + Inches(0.14),
        panel_width - Inches(0.36),
        Inches(0.3),
        "Hallazgos",
        size=13,
        bold=True,
        color=TEAL_DARK,
    )
    _bullets(
        slide,
        panel_left + Inches(0.18),
        panel_top + Inches(0.52),
        panel_width - Inches(0.36),
        panel_height - Inches(0.66),
        highlights(frame, kpis),
        size=10.5,
    )
    _textbox(
        slide,
        MARGEN,
        Inches(4.95),
        ANCHO - 2 * MARGEN,
        Inches(0.9),
        "Las cifras se calculan sobre el dataset completo de incidentes. "
        "El detalle y las gráficas de las siguientes diapositivas son editables "
        "directamente en PowerPoint.",
        size=10,
        color=MUTED,
    )


def _tendencia(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Tendencia diaria",
        "Incidentes abiertos por día",
        numero,
    )
    data = charts.daily_data(frame)
    categories = (
        [value.strftime("%d/%m") for value in data["opened_date"]]
        if not data.empty
        else []
    )
    _chart(
        slide,
        Inches(0.65),
        Inches(1.35),
        Inches(12.0),
        Inches(5.45),
        "Incidentes por día",
        categories,
        data["incidentes"].tolist() if not data.empty else [],
        "Incidentes",
        XL_CHART_TYPE.LINE,
        RED,
    )


def _prioridad_estado(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Prioridad y estado",
        "Distribución del volumen por criticidad y estado",
        numero,
    )
    prioridad = charts.priority_data(frame)
    colores = [
        PRIORIDAD_RGB.get(label, RGBColor(0x6F, 0x8F, 0x95))
        for label in prioridad["label"].tolist()
    ]
    _chart(
        slide,
        Inches(0.55),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Incidentes por prioridad",
        prioridad["label"].tolist(),
        prioridad["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.PIE,
        leyenda=True,
        colores_puntos=colores,
    )
    estado = charts.status_data(frame)
    _chart(
        slide,
        Inches(6.8),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Incidentes por estado",
        estado["label"].tolist(),
        estado["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.DOUGHNUT,
        TEAL,
        leyenda=True,
    )


def _canal_criticidad(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Canal y criticidad",
        "Origen del reporte y criticidad de la aplicación",
        numero,
    )
    canal = charts.contact_data(frame)
    _chart(
        slide,
        Inches(0.55),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Incidentes por canal",
        canal["label"].tolist(),
        canal["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.BAR_CLUSTERED,
        TEAL,
    )
    criticidad = charts.criticality_data(frame)
    _chart(
        slide,
        Inches(6.8),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Incidentes por criticidad",
        criticidad["label"].tolist(),
        criticidad["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        AMBER,
    )


def _top_apps(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Top aplicaciones",
        "Aplicaciones con mayor volumen de incidentes",
        numero,
    )
    data = charts.apps_data(frame)
    _chart(
        slide,
        Inches(0.65),
        Inches(1.35),
        Inches(12.0),
        Inches(5.45),
        "Incidentes por aplicación",
        data["label"].tolist(),
        data["incidentes"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.BAR_CLUSTERED,
        TEAL,
    )


def _top_groups(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Top grupos",
        "Grupos de asignación con mayor volumen de incidentes",
        numero,
    )
    data = charts.top_groups_data(frame)
    _chart(
        slide,
        Inches(0.65),
        Inches(1.35),
        Inches(12.0),
        Inches(5.45),
        "Incidentes por grupo de asignación",
        data["label"].tolist(),
        data["incidentes"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.BAR_CLUSTERED,
        MINT,
    )


def _mttr(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Tiempos de resolución",
        "Distribución del MTTR y mediana por grupo",
        numero,
    )
    distribucion = charts.mttr_distribution_data(frame)
    _chart(
        slide,
        Inches(0.55),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Distribución del MTTR",
        distribucion["label"].tolist(),
        distribucion["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        TEAL,
    )
    por_grupo = charts.mttr_by_group_data(frame)
    _chart(
        slide,
        Inches(6.8),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "MTTR mediana por grupo (h)",
        por_grupo["label"].tolist(),
        por_grupo["median"].tolist(),
        "MTTR mediana",
        XL_CHART_TYPE.BAR_CLUSTERED,
        AMBER,
        numero_formato="0.00",
    )


def _tsa_reasignaciones(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "TSA y reasignaciones",
        "Incidentes con TSA activo y número de reasignaciones",
        numero,
    )
    tsa = charts.tsa_data(frame)
    _chart(
        slide,
        Inches(0.55),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Incidentes por TSA",
        tsa["label"].tolist(),
        tsa["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.BAR_CLUSTERED,
        MINT,
    )
    reasignaciones = charts.reassignments_data(frame)
    _chart(
        slide,
        Inches(6.8),
        Inches(1.35),
        Inches(6.0),
        Inches(5.35),
        "Incidentes por número de reasignaciones",
        reasignaciones["label"].tolist(),
        reasignaciones["value"].tolist(),
        "Incidentes",
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        NARANJA,
    )


def _color_heat(valor: float, maximo: float) -> RGBColor:
    if maximo <= 0 or valor <= 0:
        return RGBColor(0xF6, 0xFA, 0xFA)
    ratio = min(max(valor / maximo, 0.0), 1.0)
    if ratio < 0.5:
        return _mix(RGBColor(0xE8, 0xF1, 0xF2), AMBER, ratio / 0.5)
    return _mix(AMBER, RED, (ratio - 0.5) / 0.5)


def _heatmap(prs: Presentation, frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Mapa de calor por horario",
        "Porcentaje de incidentes de cada día según la hora de apertura",
        numero,
    )
    data = charts.heatmap_data(frame)
    if data.empty:
        _sin_datos(slide, Inches(0.55), Inches(1.35), Inches(12.2), Inches(5.3), "Mapa de calor")
        return

    headers = ["Día"] + ["{:02d}".format(hour) for hour in range(24)]
    shape = slide.shapes.add_table(8, 25, Inches(0.4), Inches(1.35), Inches(12.55), Inches(4.55))
    table = shape.table
    table.horz_banding = False
    table.columns[0].width = Inches(1.35)
    for index in range(1, 25):
        table.columns[index].width = Inches(0.46)
    maximo = float(data.values.max()) if data.size else 0.0
    _set_cell(table.cell(0, 0), "Día", size=7, bold=True, color=BLANCO, fill=TEAL_DARK, align=PP_ALIGN.CENTER)
    for hour in range(24):
        _set_cell(
            table.cell(0, hour + 1),
            "{:02d}".format(hour),
            size=6.5,
            bold=True,
            color=BLANCO,
            fill=TEAL_DARK,
            align=PP_ALIGN.CENTER,
        )
    for day in range(7):
        _set_cell(
            table.cell(day + 1, 0),
            parsing.WEEKDAYS_ES[day],
            size=7,
            bold=True,
            color=TEXTO,
            fill=RGBColor(0xF0, 0xF5, 0xF5),
        )
        for hour in range(24):
            valor = float(data.loc[day, hour]) if day in data.index and hour in data.columns else 0.0
            fill = _color_heat(valor, maximo)
            ratio = min(valor / maximo, 1.0) if maximo > 0 else 0.0
            color = BLANCO if ratio >= 0.55 else TEXTO
            _set_cell(
                table.cell(day + 1, hour + 1),
                "{:.1f}".format(valor) if valor >= 0.05 else "",
                size=6,
                color=color,
                fill=fill,
                align=PP_ALIGN.CENTER,
            )
    _textbox(
        slide,
        Inches(0.55),
        Inches(6.05),
        Inches(12.2),
        Inches(0.3),
        "Cada fila suma 100%: el valor indica la concentración de incidentes de ese día en cada hora.",
        size=8.5,
        color=MUTED,
    )


def _detalle(prs: Presentation, frame: pd.DataFrame, numero: int, max_filas: int = 8) -> None:
    slide = _nuevo_slide(
        prs,
        "Detalle de incidentes",
        "Últimos incidentes del periodo con sus principales atributos",
        numero,
    )
    if frame.empty:
        _sin_datos(slide, Inches(0.55), Inches(1.35), Inches(12.2), Inches(5.2), "Detalle")
        return
    columnas = [
        "number",
        "short_description",
        "app",
        "priority",
        "assignment_group",
        "mttr_hours",
    ]
    vista = frame.sort_values("opened_at", ascending=False).head(max_filas)
    rows = []
    for _, row in vista.iterrows():
        rows.append(
            [
                str(row.get("number", "")),
                _truncate(row.get("short_description"), 52),
                _truncate(row.get("app"), 30),
                str(row.get("priority", "")),
                _truncate(row.get("assignment_group"), 30),
                _fmt_hours(row.get("mttr_hours")),
            ]
        )
    _tabla(
        slide,
        Inches(0.45),
        Inches(1.40),
        Inches(12.4),
        Inches(4.9),
        ["Incidente", "Descripción", "Aplicación", "Prioridad", "Grupo", "MTTR (h)"],
        rows,
        col_widths=[
            Inches(1.10),
            Inches(3.70),
            Inches(2.65),
            Inches(1.25),
            Inches(2.85),
            Inches(0.85),
        ],
        font_size=8,
        header_size=8.5,
    )
    _textbox(
        slide,
        Inches(0.55),
        Inches(6.45),
        Inches(12.2),
        Inches(0.3),
        "Se muestran los {} incidentes más recientes. El Excel adjunto contiene el detalle completo.".format(
            len(rows)
        ),
        size=9,
        color=MUTED,
    )


def _anexo(prs: Presentation, metadata: Dict[str, Any], frame: pd.DataFrame, numero: int) -> None:
    slide = _nuevo_slide(
        prs,
        "Anexo metodológico",
        "Definiciones y trazabilidad del reporte",
        numero,
    )
    items = [
        "MTTR: tiempo transcurrido entre la apertura y la resolución del incidente, en horas.",
        "MTTR P90: valor por debajo del cual se resuelve el 90% de los incidentes.",
        "TSA activo: incidente marcado con TSA activo en el reporte de ServiceNow.",
        "Reasignaciones: número de veces que el incidente cambió de grupo de asignación.",
        "Cerrados: incidentes cuyo estado es Closed.",
        "Fuente: {}.".format((metadata or {}).get("source", "reporte de incidentes")),
        "Periodo: {}.".format(_periodo(metadata, frame)),
        "Generado: {}.".format(datetime.now().strftime("%d/%m/%Y %H:%M")),
        "Las gráficas son nativas de PowerPoint: se pueden editar con clic derecho > Editar datos.",
    ]
    _bullets(
        slide,
        Inches(0.7),
        Inches(1.45),
        Inches(11.9),
        Inches(4.8),
        items,
        size=13,
    )
    _textbox(
        slide,
        Inches(0.7),
        Inches(6.25),
        Inches(11.9),
        Inches(0.4),
        "Este reporte se genera automáticamente desde Dataiku DSS y se distribuye por correo.",
        size=9.5,
        color=MUTED,
    )


_PPT_STYLE_RE = re.compile(
    rb"<p:style\b[^>]*/>|<p:style\b[^>]*>.*?</p:style>", re.DOTALL
)
_PPT_JPG_MIME = (b'ContentType="image/jpg"', b'ContentType="image/jpeg"')
_PPT_DOUGHNUT_RE = re.compile(
    rb"(<c:doughnutChart\b[^>]*>)(.*?)(</c:doughnutChart>)", re.DOTALL
)
_PPT_DLBLPOS_RE = re.compile(
    rb"<c:dLblPos\b[^>]*/>|<c:dLblPos\b[^>]*>\s*</c:dLblPos>"
)


def _strip_doughnut_dlblpos(match) -> bytes:
    return (
        match.group(1)
        + _PPT_DLBLPOS_RE.sub(b"", match.group(2))
        + match.group(3)
    )


def _sanitize_pptx(data: bytes) -> bytes:
    """Quita disparadores de reparacion de PowerPoint.

    - Elimina <p:style> de las diapositivas; python-pptx lo inyecta en cada
      forma con ``effectRef idx="2"`` y PowerPoint pide reparar el archivo.
    - Elimina <c:dLblPos> de los graficos de doughnut; para ese tipo de grafico
      la especificacion (MS-OI29500) prohibe dLblPos y PowerPoint repara.
    - Corrige el MIME ``image/jpg`` (no oficial) a ``image/jpeg``.
    """
    try:
        origen = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return data

    buffer = io.BytesIO()
    try:
        with origen, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as destino:
            for item in origen.infolist():
                contenido = origen.read(item.filename)
                if item.filename == "[Content_Types].xml":
                    contenido = contenido.replace(_PPT_JPG_MIME[0], _PPT_JPG_MIME[1])
                elif (
                    item.filename.startswith("ppt/slides/slide")
                    and item.filename.endswith(".xml")
                ):
                    contenido = _PPT_STYLE_RE.sub(b"", contenido)
                elif (
                    item.filename.startswith("ppt/charts/chart")
                    and item.filename.endswith(".xml")
                ):
                    contenido = _PPT_DOUGHNUT_RE.sub(
                        _strip_doughnut_dlblpos, contenido
                    )
                destino.writestr(item, contenido)
    except Exception:
        return data
    return buffer.getvalue()


def construir_ppt(
    frame: pd.DataFrame,
    metadata: Optional[Dict[str, Any]] = None,
    kpis: Optional[Dict[str, Any]] = None,
    plantilla_bytes: Optional[bytes] = None,
    max_detalle: int = 8,
) -> bytes:
    frame = frame if isinstance(frame, pd.DataFrame) else pd.DataFrame()
    metadata = metadata or {}
    if kpis is None:
        if frame.empty or "mttr_hours" not in frame.columns:
            kpis = {
                "total": int(len(frame)),
                "mttr_median": None,
                "mttr_p90": None,
                "reassign_avg": None,
                "groups": 0,
                "closed_pct": None,
            }
        else:
            kpis = parsing.make_kpis(frame)

    prs = _presentacion(plantilla_bytes)
    _portada(prs, metadata, kpis, frame)

    numero = 2
    _resumen_ejecutivo(prs, frame, kpis, numero)
    numero += 1
    _tendencia(prs, frame, numero)
    numero += 1
    _prioridad_estado(prs, frame, numero)
    numero += 1
    _canal_criticidad(prs, frame, numero)
    numero += 1
    _top_apps(prs, frame, numero)
    numero += 1
    _top_groups(prs, frame, numero)
    numero += 1
    _mttr(prs, frame, numero)
    numero += 1
    _tsa_reasignaciones(prs, frame, numero)
    numero += 1
    _heatmap(prs, frame, numero)
    numero += 1
    _detalle(prs, frame, numero, max_filas=max_detalle)
    numero += 1
    _anexo(prs, metadata, frame, numero)

    buffer = io.BytesIO()
    prs.save(buffer)
    return _sanitize_pptx(buffer.getvalue())


def construir_excel(frame: pd.DataFrame, metadata: Optional[Dict[str, Any]] = None) -> bytes:
    metadata = metadata or {}
    return parsing.export_excel(frame, metadata).getvalue()
