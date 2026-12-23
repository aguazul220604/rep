# -*- coding: utf-8 -*-
"""Plantilla HTML neutral de los correos de ENVIOS.

Solo tablas y estilos inline: Outlook de escritorio no soporta flex, grid ni
SVG. No debe mencionar marcas ni el nombre del grupo (es una etiqueta interna).
"""

from __future__ import annotations

import os
from html import escape
from typing import Sequence, Tuple

INK = "#003746"
INK_DARK = "#001E22"
INK_SOFT = "#426C78"
WHITE = "#FFFFFF"
PAPER = "#EDF6F7"
WELL = "#DAE9EE"
RULE = "#AFC4C9"
RULE_STRONG = "#6B8D96"
ACCENT = "#009CC6"
STRIP_TEXT = "#CCD2D3"
BUTTON = INK

FONT = "'Helvetica Neue', Helvetica, Arial, sans-serif"
MONO = "Consolas, 'Courier New', Courier, monospace"

TABLE = 'role="presentation" cellpadding="0" cellspacing="0" border="0"'

FILE_TYPES = {".pptx": "PowerPoint", ".xlsx": "Excel"}


def _size(size: int) -> str:
    if size < 1024 * 1024:
        return "{} KB".format(max(1, round(size / 1024)))
    return "{:.1f} MB".format(size / (1024 * 1024))


def _message(text: str) -> str:
    if not text:
        return ""
    content = (
        escape(text).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")
    )
    return (
        '<table {table} width="100%"><tr>'
        '<td bgcolor="{well}" style="background-color:{well}; '
        "border-left:3px solid {accent}; padding:14px 16px; "
        'font-family:{font}; font-size:14px; line-height:1.6; color:{ink};">'
        "{content}</td></tr>"
        '<tr><td height="24" style="height:24px; font-size:0; line-height:0;">'
        "&nbsp;</td></tr></table>"
    ).format(
        table=TABLE, well=WELL, accent=ACCENT, font=FONT, ink=INK, content=content
    )


def _files(attachments: Sequence[Tuple[str, int]]) -> str:
    rows = []
    for name, size in attachments:
        extension = os.path.splitext(name)[1].lower()
        rows.append(
            '<tr><td style="border-top:1px solid {rule}; padding:10px 12px 10px 0; '
            "font-family:{font}; font-size:14px; line-height:1.4; color:{ink}; "
            'word-break:break-word;">{name}</td>'
            '<td align="right" valign="top" style="border-top:1px solid {rule}; '
            "padding:10px 0; font-family:{mono}; font-size:12px; line-height:1.6; "
            'color:{soft}; white-space:nowrap;">{kind} &#183; {size}</td></tr>'.format(
                rule=RULE,
                font=FONT,
                mono=MONO,
                ink=INK,
                soft=INK_SOFT,
                name=escape(name),
                kind=FILE_TYPES.get(extension, "Archivo"),
                size=_size(size),
            )
        )
    return (
        '<div style="font-family:{font}; font-size:14px; line-height:1.6; '
        'color:{ink}; padding-bottom:10px;">'
        "Se adjunta la siguiente información:</div>"
        '<table {table} width="100%">{rows}</table>'
    ).format(font=FONT, ink=INK, table=TABLE, rows="".join(rows))


def _button(url: str) -> str:
    if not url:
        return ""
    # Word ignora el padding de <a>; mso-padding-alt lo aplica a la celda.
    return (
        '<table {table} align="center" style="margin:24px auto 0;"><tr>'
        '<td align="center" bgcolor="{button}" style="background-color:{button}; '
        'mso-padding-alt:12px 26px;">'
        '<a href="{url}" style="display:inline-block; padding:12px 26px; '
        "font-family:{font}; font-size:14px; font-weight:bold; color:{white}; "
        'text-decoration:none;">Ver el reporte en el panel</a>'
        "</td></tr></table>"
    ).format(
        table=TABLE,
        button=BUTTON,
        url=escape(url, quote=True),
        font=FONT,
        white=WHITE,
    )


def render(
    title: str,
    message: str = "",
    attachments: Sequence[Tuple[str, int]] = (),
    viewer_url: str = "",
) -> str:
    """Arma el correo; attachments son pares (nombre, bytes)."""
    return """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>{title}</title>
</head>
<body style="margin:0; padding:0; background-color:{paper};">
<table {table} width="100%" bgcolor="{paper}" style="background-color:{paper};">
<tr><td align="center" style="padding:24px 12px;">
<!--[if mso]><table {table} width="600" align="center"><tr><td><![endif]-->
<table {table} width="100%" style="width:100%; max-width:600px;">
<tr><td bgcolor="{ink_dark}" style="background-color:{ink_dark}; padding:8px 24px; font-family:{mono}; font-size:11px; letter-spacing:1px; color:{strip};">ENV&Iacute;O DE REPORTES</td></tr>
<tr><td bgcolor="{ink}" style="background-color:{ink}; padding:22px 24px; font-family:{font}; font-size:22px; font-weight:bold; line-height:1.3; color:{white};">{title}</td></tr>
<tr><td height="16" style="height:16px; font-size:0; line-height:0;">&nbsp;</td></tr>
<tr><td align="left" bgcolor="{white}" style="background-color:{white}; border:1px solid {rule_strong}; padding:24px;">
{message}
{files}
{button}
</td></tr>
<tr><td align="center" style="padding:18px 24px 8px; font-family:{font}; font-size:12px; line-height:1.6; color:{soft};">Mensaje generado autom&aacute;ticamente.</td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr>
</table>
</body>
</html>""".format(
        table=TABLE,
        title=escape(title),
        paper=PAPER,
        ink=INK,
        ink_dark=INK_DARK,
        white=WHITE,
        strip=STRIP_TEXT,
        soft=INK_SOFT,
        rule_strong=RULE_STRONG,
        font=FONT,
        mono=MONO,
        message=_message(message),
        files=_files(attachments),
        button=_button(viewer_url),
    )
