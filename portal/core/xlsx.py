"""Gemeinsames für Excel-Exporte: Arbeitsmappen entstehen nur im Speicher. Jede Zelle mit Text ist ausdrücklich Text,
damit Eingaben wie ``=…`` nie als Formel gelten."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def write(sheet: Worksheet, rows: Sequence[Sequence[Any]]) -> None:
    """Zeilen schreiben, die erste als Kopfzeile; ``Decimal`` mit zwei Nachkommastellen."""
    for row_number, row in enumerate(rows, start=1):
        for column, value in enumerate(row, start=1):
            if value is None or value == "":
                continue
            cell = sheet.cell(row=row_number, column=column)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                # Nach dem Zuweisen: openpyxl hält „=…“ sonst für eine Formel und „#N/A“ für einen Fehlerwert.
                cell.data_type = "s"
            else:
                cell.value = value
                if isinstance(value, Decimal):
                    cell.number_format = "0.00"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for column in range(1, sheet.max_column + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 22
    sheet.freeze_panes = "B2"


def save(book: Workbook) -> bytes:
    out = BytesIO()
    book.save(out)
    return out.getvalue()
