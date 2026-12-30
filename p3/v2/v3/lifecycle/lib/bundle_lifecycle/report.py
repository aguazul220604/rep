"""Reporte en Excel: el mismo formato en el correo de resultado y en la webapp."""
import io


def excel_bytes(rows, columns, sheet_name="Reporte"):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    def clean(value):
        # Un mensaje de error puede traer caracteres que Excel no admite.
        return ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value

    book = Workbook()
    ws = book.active
    ws.title = sheet_name
    ws.append(list(columns))
    for row in rows:
        ws.append([clean(row.get(column)) for column in columns])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="7A0A12")
        cell.fill = PatternFill("solid", fgColor="F2D5D7")
        cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for idx, column in enumerate(columns, start=1):
        width = max([len(str(column))] + [len(str(r.get(column, ""))) for r in rows])
        ws.column_dimensions[get_column_letter(idx)].width = min(max(12, width + 2), 60)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
