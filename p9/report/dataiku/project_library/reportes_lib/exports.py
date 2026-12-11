# -*- coding: utf-8 -*-
"""Generacion de entregables PPTX a partir del deck de presentacion."""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

from . import analytics, charts, config, dashboards, storage

DEFAULT_FONT = "Segoe UI"
DEFAULT_TEXT_COLOR = "#1B2B30"
MUTED_COLOR = "#5F7A83"
TABLE_MAX_ROWS = 10
TABLE_MAX_COLUMNS = 6

EXCEL_MAX_ROWS = 100000
EXCEL_HEADER_COLOR = "002A34"
EXCEL_ACCENT_COLOR = "E1251B"


def _rgb(value: Any, fallback: str = DEFAULT_TEXT_COLOR) -> RGBColor:
    text = str(value or fallback).strip().lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        return RGBColor.from_string(text.upper())
    except (TypeError, ValueError):
        return RGBColor.from_string(str(fallback).lstrip("#").upper())


def _align(value: Any):
    text = str(value or "left").strip().lower()
    if text in ("center", "centro"):
        return PP_ALIGN.CENTER
    if text in ("right", "derecha"):
        return PP_ALIGN.RIGHT
    return PP_ALIGN.LEFT


def _slide_size(deck: Dict[str, Any]) -> Tuple[int, int]:
    size = deck.get("size") if isinstance(deck.get("size"), dict) else {}
    try:
        width = int(size.get("w") or config.SLIDE_W_EMU)
        height = int(size.get("h") or config.SLIDE_H_EMU)
    except (TypeError, ValueError):
        width, height = config.SLIDE_W_EMU, config.SLIDE_H_EMU
    return max(1, width), max(1, height)


def _new_presentation(deck: Dict[str, Any]):
    prs = Presentation()
    width, height = _slide_size(deck)
    prs.slide_width = Emu(width)
    prs.slide_height = Emu(height)
    return prs, prs.slide_layouts[6]


def _set_background(slide, color: str) -> None:
    try:
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(color, fallback="#FFFFFF")
    except Exception:
        pass


def _apply_rotation(shape, element: Dict[str, Any]) -> None:
    try:
        rotation = float(element.get("rot") or 0)
    except (TypeError, ValueError):
        rotation = 0.0
    if rotation:
        try:
            shape.rotation = rotation
        except Exception:
            pass


def _add_text(
    slide,
    left: int,
    top: int,
    width: int,
    height: int,
    text: str,
    size: float = 18,
    color: str = DEFAULT_TEXT_COLOR,
    bold: bool = False,
    align=None,
    anchor=None,
    font: str = DEFAULT_FONT,
):
    box = slide.shapes.add_textbox(Emu(left), Emu(top), Emu(width), Emu(height))
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = Emu(27432)
    frame.margin_right = Emu(27432)
    frame.margin_top = Emu(9144)
    frame.margin_bottom = Emu(9144)
    lines = str(text or "").split("\n")
    frame.text = lines[0] if lines else ""
    for extra in lines[1:]:
        paragraph = frame.add_paragraph()
        paragraph.text = extra
    for paragraph in frame.paragraphs:
        paragraph.alignment = align or PP_ALIGN.LEFT
        for run in paragraph.runs:
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.name = font
            run.font.color.rgb = _rgb(color, fallback="#1B2B30")
    if anchor is not None:
        frame.vertical_anchor = anchor
    return box


def _placeholder(slide, element: Dict[str, Any], message: str) -> None:
    _add_text(
        slide,
        int(element.get("x") or 0),
        int(element.get("y") or 0),
        int(element.get("w") or config.SLIDE_W_EMU // 2),
        int(element.get("h") or 600000),
        message,
        size=12,
        color=MUTED_COLOR,
    )


def _frame_for(rid: Optional[str], folder=None):
    if not rid:
        return None
    try:
        return analytics.load_terminal_frame(rid, folder=folder)
    except Exception:
        return None


def _resolve_widget(
    rid: Optional[str], widget_id: Optional[str], folder=None
) -> Optional[Dict[str, Any]]:
    if not rid or not widget_id:
        return None
    try:
        dashboard = dashboards.load_dashboard(rid, folder=folder)
    except Exception:
        return None
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if isinstance(widget, dict) and widget.get("id") == widget_id:
                return widget
    return None


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    try:
        items = list(value)
    except TypeError:
        items = [value]
    result = []
    for item in items:
        if hasattr(item, "item"):
            try:
                item = item.item()
            except Exception:
                pass
        result.append(item)
    return result


def _extract_categories(
    figure: Dict[str, Any], horizontal: bool
) -> Tuple[List[Any], List[Dict[str, Any]]]:
    traces = [
        trace
        for trace in (figure.get("data") or [])
        if isinstance(trace, dict)
    ]
    categories: List[Any] = []
    series: List[Dict[str, Any]] = []
    for trace in traces:
        if horizontal:
            cats = _as_list(trace.get("y"))
            values = _as_list(trace.get("x"))
        else:
            cats = _as_list(trace.get("x"))
            values = _as_list(trace.get("y"))
        if not categories:
            categories = cats
        series.append(
            {
                "name": str(
                    trace.get("name") or "Serie {}".format(len(series) + 1)
                ),
                "values": values,
            }
        )
    return categories, series


def _native_chart_type(tipo: str, horizontal: bool):
    if tipo == "bar":
        return XL_CHART_TYPE.BAR_CLUSTERED if horizontal else XL_CHART_TYPE.COLUMN_CLUSTERED
    if tipo == "bar_stacked":
        return XL_CHART_TYPE.BAR_STACKED if horizontal else XL_CHART_TYPE.COLUMN_STACKED
    if tipo == "bar_100":
        return (
            XL_CHART_TYPE.BAR_STACKED_100
            if horizontal
            else XL_CHART_TYPE.COLUMN_STACKED_100
        )
    if tipo == "bar_horizontal":
        return XL_CHART_TYPE.BAR_CLUSTERED
    if tipo == "line":
        return XL_CHART_TYPE.LINE
    if tipo == "area":
        return XL_CHART_TYPE.AREA
    if tipo == "pie":
        return XL_CHART_TYPE.PIE
    if tipo == "doughnut":
        return XL_CHART_TYPE.DOUGHNUT
    return None


def _add_table(
    slide,
    element: Dict[str, Any],
    headers: List[str],
    rows: List[List[Any]],
    dark: bool = False,
):
    headers = [str(header) for header in headers][:TABLE_MAX_COLUMNS]
    rows = rows[:TABLE_MAX_ROWS]
    if not headers or not rows:
        _placeholder(slide, element, "Sin datos para la tabla.")
        return
    row_count = len(rows) + 1
    col_count = len(headers)
    shape = slide.shapes.add_table(
        row_count,
        col_count,
        Emu(int(element["x"])),
        Emu(int(element["y"])),
        Emu(int(element["w"])),
        Emu(int(element["h"])),
    )
    table = shape.table
    text_color = "#FFFFFF" if dark else DEFAULT_TEXT_COLOR
    for column, header in enumerate(headers):
        cell = table.cell(0, column)
        cell.text = header
        for paragraph in cell.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(10)
                run.font.bold = True
                run.font.name = DEFAULT_FONT
                run.font.color.rgb = _rgb(text_color)
    for row_index, row in enumerate(rows, start=1):
        for column in range(col_count):
            value = row[column] if column < len(row) else ""
            cell = table.cell(row_index, column)
            cell.text = "" if value is None else str(value)
            for paragraph in cell.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(9)
                    run.font.name = DEFAULT_FONT
                    run.font.color.rgb = _rgb(text_color)


def _add_chart_element(slide, element, rid, deck, folder) -> None:
    widget = _resolve_widget(rid, element.get("widget_id"), folder=folder)
    if not widget:
        _placeholder(slide, element, "Referencia de grafica no disponible.")
        return
    spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
    frame = _frame_for(rid, folder=folder)
    if frame is None:
        _placeholder(slide, element, "Datos del reporte no disponibles.")
        return
    try:
        figure = charts.build_figure(frame, spec).to_plotly_json()
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudo generar la grafica: {}".format(exc))
        return

    tipo = str(spec.get("tipo") or spec.get("chart") or "bar").strip().lower()
    horizontal = tipo == "bar_horizontal"
    chart_type = _native_chart_type(tipo, horizontal)

    if tipo in ("pie", "doughnut") and chart_type is not None:
        traces = [
            trace
            for trace in (figure.get("data") or [])
            if isinstance(trace, dict)
        ]
        if not traces:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        labels = _as_list(traces[0].get("labels"))
        values = _as_list(traces[0].get("values"))
        if not labels or not values:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        from pptx.chart.data import CategoryChartData

        data = CategoryChartData()
        data.categories = labels
        data.add_series(str(traces[0].get("name") or "Serie"), values)
        _insert_chart(slide, element, chart_type, data, spec, show_legend=True)
        return

    if chart_type is not None:
        categories, series = _extract_categories(figure, horizontal)
        if not categories or not series:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        length = min([len(categories)] + [len(item["values"]) for item in series])
        if length <= 0:
            _placeholder(slide, element, "Sin datos para graficar.")
            return
        from pptx.chart.data import CategoryChartData

        data = CategoryChartData()
        data.categories = categories[:length]
        for item in series:
            data.add_series(item["name"], item["values"][:length])
        _insert_chart(
            slide,
            element,
            chart_type,
            data,
            spec,
            show_legend=len(series) > 1,
        )
        return

    categories, series = _extract_categories(figure, horizontal)
    if not categories or not series:
        _placeholder(slide, element, "Vista no soportada en PPT.")
        return
    headers = [spec.get("x") or "Categoria"] + [item["name"] for item in series]
    rows = []
    for index, category in enumerate(categories[:TABLE_MAX_ROWS]):
        line = [category]
        for item in series:
            line.append(item["values"][index] if index < len(item["values"]) else "")
        rows.append(line)
    _add_table(slide, element, headers, rows)


def _insert_chart(slide, element, chart_type, data, spec, show_legend: bool) -> None:
    frame = slide.shapes.add_chart(
        chart_type,
        Emu(int(element["x"])),
        Emu(int(element["y"])),
        Emu(int(element["w"])),
        Emu(int(element["h"])),
        data,
    )
    chart = frame.chart
    title = spec.get("titulo") or spec.get("title")
    if title:
        chart.has_title = True
        chart.chart_title.text_frame.text = str(title)
    chart.font.size = Pt(10)
    chart.font.name = DEFAULT_FONT
    chart.has_legend = bool(show_legend)
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    _apply_rotation(frame, element)


def _add_kpi_element(slide, element, rid, deck, folder, dark: bool) -> None:
    spec = element.get("spec") if isinstance(element.get("spec"), dict) else {}
    spec = dict(spec)
    spec.setdefault("tipo", "kpi")
    frame = _frame_for(rid, folder=folder)
    if frame is None:
        _placeholder(slide, element, "Datos del reporte no disponibles.")
        return
    try:
        payload = charts.build_kpi(frame, spec)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudo generar el KPI: {}".format(exc))
        return
    value = payload.get("value")
    text_value = "—" if value is None else "{:,}".format(value) if isinstance(value, int) else str(value)
    x = int(element["x"])
    y = int(element["y"])
    w = int(element["w"])
    h = int(element["h"])
    estilo = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    color = estilo.get("color") or ("#FFFFFF" if dark else "#002A34")
    _add_text(
        slide,
        x,
        y,
        w,
        int(h * 0.62),
        text_value,
        size=float(estilo.get("size") or 40),
        color=color,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
    )
    _add_text(
        slide,
        x,
        y + int(h * 0.62),
        w,
        int(h * 0.38),
        str(payload.get("label") or ""),
        size=12,
        color="#9BB8BD" if dark else MUTED_COLOR,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.TOP,
    )


def _add_table_element(slide, element, rid, deck, folder, dark: bool) -> None:
    widget = _resolve_widget(rid, element.get("widget_id"), folder=folder)
    if not widget:
        _placeholder(slide, element, "Referencia de tabla no disponible.")
        return
    spec = widget.get("spec") if isinstance(widget.get("spec"), dict) else {}
    spec = dict(spec)
    spec["tipo"] = "table"
    frame = _frame_for(rid, folder=folder)
    if frame is None:
        _placeholder(slide, element, "Datos del reporte no disponibles.")
        return
    try:
        payload = charts.build_table(frame, spec, limit=TABLE_MAX_ROWS)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "No se pudo generar la tabla: {}".format(exc))
        return
    rows = payload.get("rows") or []
    if not rows:
        _placeholder(slide, element, "Sin datos para la tabla.")
        return
    headers = list(rows[0].keys())[:TABLE_MAX_COLUMNS]
    matrix = [[record.get(header) for header in headers] for record in rows]
    _add_table(slide, element, headers, matrix, dark=dark)


def _add_image_element(slide, element, deck, folder) -> None:
    asset = str(element.get("asset") or "")
    name = asset.rsplit("/", 1)[-1]
    try:
        content = storage.read_bytes(storage.get_folder(folder=folder), asset)
    except Exception:
        _placeholder(slide, element, "Imagen no disponible.")
        return
    try:
        picture = slide.shapes.add_picture(
            io.BytesIO(content),
            Emu(int(element["x"])),
            Emu(int(element["y"])),
            width=Emu(int(element["w"])),
            height=Emu(int(element["h"])),
        )
        _apply_rotation(picture, element)
    except Exception as exc:  # noqa: BLE001
        _placeholder(slide, element, "Imagen no soportada: {}".format(name))


def _add_shape_element(slide, element, deck, dark: bool) -> None:
    forma = str(element.get("forma") or "rect").strip().lower()
    shape_type = MSO_SHAPE.OVAL if forma == "oval" else MSO_SHAPE.RECTANGLE
    style = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    shape = slide.shapes.add_shape(
        shape_type,
        Emu(int(element["x"])),
        Emu(int(element["y"])),
        Emu(int(element["w"])),
        Emu(int(element["h"])),
    )
    color = style.get("color") or deck.get("theme", {}).get("acento") or "#E1251B"
    try:
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(color)
    except Exception:
        pass
    try:
        shape.line.color.rgb = _rgb(color)
    except Exception:
        pass
    try:
        shape.shadow.inherit = False
    except Exception:
        pass
    text = str(element.get("texto") or "")
    if text:
        frame = shape.text_frame
        frame.text = text
        for paragraph in frame.paragraphs:
            paragraph.alignment = PP_ALIGN.CENTER
            for run in paragraph.runs:
                run.font.size = Pt(float(style.get("size") or 18))
                run.font.name = DEFAULT_FONT
                run.font.bold = bool(style.get("bold"))
                run.font.color.rgb = _rgb("#FFFFFF" if dark else DEFAULT_TEXT_COLOR)
    _apply_rotation(shape, element)


def _render_element(slide, element: Dict[str, Any], rid, deck, folder, dark: bool) -> None:
    tipo = element.get("tipo")
    estilo = element.get("estilo") if isinstance(element.get("estilo"), dict) else {}
    if tipo in ("texto", "titulo"):
        default_color = "#FFFFFF" if dark else DEFAULT_TEXT_COLOR
        size = float(estilo.get("size") or (32 if tipo == "titulo" else 18))
        _add_text(
            slide,
            int(element["x"]),
            int(element["y"]),
            int(element["w"]),
            int(element["h"]),
            str(element.get("texto") or ""),
            size=size,
            color=estilo.get("color") or default_color,
            bold=bool(estilo.get("bold")) or tipo == "titulo",
            align=_align(estilo.get("align")),
            font=str(deck.get("theme", {}).get("fuente") or DEFAULT_FONT),
        )
    elif tipo == "kpi":
        _add_kpi_element(slide, element, rid, deck, folder, dark)
    elif tipo == "chart":
        _add_chart_element(slide, element, rid, deck, folder)
    elif tipo == "tabla":
        _add_table_element(slide, element, rid, deck, folder, dark)
    elif tipo == "imagen":
        _add_image_element(slide, element, deck, folder)
    elif tipo == "forma":
        _add_shape_element(slide, element, deck, dark)


def _render_surface(
    slide,
    surface: Dict[str, Any],
    title: Optional[str],
    subtitle: Optional[str],
    rid,
    deck,
    folder,
    dark: bool,
) -> None:
    width, height = _slide_size(deck)
    elements = surface.get("elementos") or []
    has_title_element = any(
        isinstance(element, dict) and element.get("tipo") == "titulo"
        for element in elements
    )
    if title and not has_title_element:
        _add_text(
            slide,
            int(width * 0.05),
            int(height * 0.08),
            int(width * 0.9),
            int(height * 0.16),
            title,
            size=32,
            color="#FFFFFF" if dark else "#002A34",
            bold=True,
            anchor=MSO_ANCHOR.MIDDLE,
            font=str(deck.get("theme", {}).get("fuente") or DEFAULT_FONT),
        )
    if subtitle:
        _add_text(
            slide,
            int(width * 0.05),
            int(height * 0.26),
            int(width * 0.9),
            int(height * 0.10),
            subtitle,
            size=18,
            color="#9BB8BD" if dark else MUTED_COLOR,
            font=str(deck.get("theme", {}).get("fuente") or DEFAULT_FONT),
        )
    for element in sorted(
        [item for item in elements if isinstance(item, dict)],
        key=lambda item: item.get("z") or 0,
    ):
        _render_element(slide, element, rid, deck, folder, dark)


def _to_bytes(prs) -> bytes:
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def _build(
    deck: Dict[str, Any],
    sections: List[Dict[str, Any]],
    folder=None,
    include_portada: bool = False,
) -> bytes:
    prs, blank = _new_presentation(deck)
    theme = deck.get("theme") if isinstance(deck.get("theme"), dict) else {}
    background = theme.get("fondo") or "#FFFFFF"
    dark = theme.get("titulo") or "#002A34"

    if include_portada:
        portada = deck.get("portada") if isinstance(deck.get("portada"), dict) else {}
        cover = prs.slides.add_slide(blank)
        _set_background(cover, dark)
        _render_surface(
            cover,
            portada,
            portada.get("titulo") or "Reporte de Incidentes",
            portada.get("subtitulo") or "",
            None,
            deck,
            folder,
            dark=True,
        )
        if portada.get("periodo"):
            width, height = _slide_size(deck)
            _add_text(
                cover,
                int(width * 0.05),
                int(height * 0.82),
                int(width * 0.9),
                int(height * 0.1),
                str(portada.get("periodo")),
                size=14,
                color="#9BB8BD",
            )

    for section in sections:
        if not isinstance(section, dict):
            continue
        divider = section.get("divider") if isinstance(section.get("divider"), dict) else {}
        slide = prs.slides.add_slide(blank)
        _set_background(slide, dark)
        _render_surface(
            slide,
            divider,
            divider.get("titulo") or section.get("nombre"),
            divider.get("subtitulo") or "",
            section.get("seccion_id"),
            deck,
            folder,
            dark=True,
        )
        for item in section.get("slides") or []:
            if not isinstance(item, dict):
                continue
            content = prs.slides.add_slide(blank)
            _set_background(content, background)
            _render_surface(
                content,
                {"elementos": item.get("elementos") or []},
                item.get("titulo") or None,
                None,
                section.get("seccion_id"),
                deck,
                folder,
                dark=False,
            )
            if item.get("notas"):
                try:
                    content.notes_slide.notes_text_frame.text = str(item["notas"])
                except Exception:
                    pass
    return _to_bytes(prs)


def build_deck_pptx(deck: Dict[str, Any], folder=None) -> bytes:
    sections = [
        item for item in (deck.get("secciones") or []) if isinstance(item, dict)
    ]
    return _build(deck, sections, folder=folder, include_portada=True)


def build_section_pptx(deck: Dict[str, Any], rid: str, folder=None) -> bytes:
    section = None
    for item in deck.get("secciones") or []:
        if isinstance(item, dict) and item.get("seccion_id") == rid:
            section = item
            break
    if section is None:
        raise KeyError("Seccion desconocida: {}".format(rid))
    return _build(deck, [section], folder=folder)


def _sheet_name(value: Any, used: set) -> str:
    text = re.sub(r"[\[\]\*\?/\\:]", " ", str(value or "Reporte"))
    text = " ".join(text.split())[:31] or "Reporte"
    base = text
    suffix = 2
    while text in used:
        tail = "_{}".format(suffix)
        text = base[: 31 - len(tail)] + tail
        suffix += 1
    used.add(text)
    return text


def _cell_value(value: Any) -> Any:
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
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.replace(tzinfo=None)
    if isinstance(value, (datetime, date, int, float, bool, str)):
        return value
    return str(value)


def _style_header(cell) -> None:
    cell.font = Font(bold=True, color="FFFFFF", name=DEFAULT_FONT)
    cell.fill = PatternFill("solid", fgColor=EXCEL_HEADER_COLOR)
    cell.alignment = Alignment(horizontal="center", vertical="center")


def _write_title(ws, row: int, text: str) -> int:
    cell = ws.cell(row=row, column=1, value=str(text or ""))
    cell.font = Font(bold=True, size=14, color=EXCEL_HEADER_COLOR, name=DEFAULT_FONT)
    return row + 1


def _write_frame_table(
    ws, frame, start_row: int = 1, max_rows: int = EXCEL_MAX_ROWS
) -> int:
    headers = [str(name) for name in (frame.columns if frame is not None else [])]
    if not headers:
        ws.cell(row=start_row, column=1, value="Sin datos")
        return start_row + 1
    for column, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=column, value=header)
        _style_header(cell)
    if frame is None or frame.empty:
        ws.cell(row=start_row + 1, column=1, value="Sin datos")
        return start_row + 1
    subset = frame.head(max_rows)
    row_number = start_row
    for offset, record in enumerate(subset.itertuples(index=False, name=None), start=1):
        row_number = start_row + offset
        for column, value in enumerate(record, start=1):
            ws.cell(row=row_number, column=column, value=_cell_value(value))
    for column, header in enumerate(headers, start=1):
        letter = get_column_letter(column)
        ws.column_dimensions[letter].width = min(42, max(10, len(header) + 2))
    return row_number + 1


def _kpis_for(rid: str, frame, folder=None) -> List[Dict[str, Any]]:
    try:
        dashboard = dashboards.load_dashboard(rid, folder=folder)
    except Exception:
        return []
    result: List[Dict[str, Any]] = []
    for page in dashboard.get("pages") or []:
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict) or widget.get("tipo") != "kpi":
                continue
            spec = dict(widget.get("spec") or {})
            spec.setdefault("tipo", "kpi")
            try:
                result.append(charts.build_kpi(frame, spec))
            except Exception:
                continue
    return result


def _write_kpi_block(
    ws, rid: str, frame, start_row: int, folder=None
) -> int:
    kpis = _kpis_for(rid, frame, folder=folder)
    if not kpis:
        return start_row
    ws.cell(row=start_row, column=1, value="KPIs").font = Font(
        bold=True, color=EXCEL_ACCENT_COLOR, name=DEFAULT_FONT
    )
    header_row = start_row + 1
    for column, label in enumerate(("Indicador", "Valor", "Agregación", "Campo"), 1):
        _style_header(ws.cell(row=header_row, column=column, value=label))
    row_number = header_row
    for offset, kpi in enumerate(kpis, start=1):
        row_number = header_row + offset
        ws.cell(row=row_number, column=1, value=kpi.get("label"))
        ws.cell(row=row_number, column=2, value=_cell_value(kpi.get("value")))
        ws.cell(row=row_number, column=3, value=kpi.get("agg"))
        ws.cell(row=row_number, column=4, value=kpi.get("field"))
    return row_number + 2


def _workbook_bytes(workbook) -> bytes:
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_excel_seccion(rid: str, folder=None) -> bytes:
    frame = analytics.load_terminal_frame(rid, folder=folder)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Resumen"
    section = {"nombre": rid}
    try:
        section = config.get_report(rid)
    except Exception:
        pass
    row = _write_title(summary, 1, section.get("nombre") or rid)
    row = _write_kpi_block(summary, rid, frame, row, folder=folder)
    if row > 2:
        row += 1
    summary.cell(row=row, column=1, value="Generado").font = Font(
        bold=True, name=DEFAULT_FONT
    )
    summary.cell(row=row, column=2, value=datetime.now().strftime("%Y-%m-%d %H:%M"))

    data_sheet = workbook.create_sheet("Datos")
    _write_frame_table(data_sheet, frame, start_row=1)
    return _workbook_bytes(workbook)


def build_excel_consolidado(
    deck: Optional[Dict[str, Any]] = None, folder=None
) -> bytes:
    deck = deck if isinstance(deck, dict) else {}
    workbook = Workbook()
    cover = workbook.active
    cover.title = "Portada"
    portada = deck.get("portada") if isinstance(deck.get("portada"), dict) else {}
    title = portada.get("titulo") or "Reporte de Incidentes"
    row = _write_title(cover, 1, title)
    subtitle = portada.get("subtitulo")
    if subtitle:
        cover.cell(row=row, column=1, value=subtitle)
        row += 1
    periodo = portada.get("periodo")
    if periodo:
        cover.cell(row=row, column=1, value="Periodo: {}".format(periodo))
        row += 1
    cover.cell(row=row, column=1, value="Generado")
    cover.cell(row=row, column=2, value=datetime.now().strftime("%Y-%m-%d %H:%M"))

    sections = [
        item for item in (deck.get("secciones") or []) if isinstance(item, dict)
    ]
    if not sections:
        sections = config.default_sections()

    used_names: set = {"Portada"}
    for section in sections:
        rid = section.get("seccion_id")
        if not rid:
            continue
        nombre = section.get("nombre") or rid
        sheet = workbook.create_sheet(_sheet_name(nombre, used_names))
        frame = _frame_for(rid, folder=folder)
        row = _write_title(sheet, 1, nombre)
        if frame is None:
            sheet.cell(row=row, column=1, value="Sin datos para este reporte.")
            continue
        row = _write_kpi_block(sheet, rid, frame, row, folder=folder)
        if row > 2:
            row += 1
        _write_frame_table(sheet, frame, start_row=row)
    return _workbook_bytes(workbook)
