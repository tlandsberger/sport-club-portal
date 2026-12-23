"""Auskunft als PDF (Spec 5.6): Querformat A4, Kopf mit Vereinsname und Erstellungsdatum, Abschnitte als
Überschriften, Angaben und Listen als Tabellen. Gezeichnet wird wie bei der Abrechnung mit der eingebauten Helvetica,
deshalb macht ``_clean`` jeden Text in Windows-1252 darstellbar (Umlaute bleiben). Rechte prüft der Aufrufer."""

from __future__ import annotations

import unicodedata
from datetime import date
from typing import Any

from fpdf import FPDF
from fpdf.enums import TableBordersLayout, XPos, YPos
from fpdf.fonts import FontFace

from portal.club.models import Club
from portal.people.models import Person

from .export import EMPTY_TEXT, NONE_TEXT, Block, Table, blocks

CONTENT_TYPE = "application/pdf"
FONT = "Helvetica"
GRAY = 90
HEADING_SIZES = {2: 13, 3: 11, 4: 10}
# Breitere Tabellen bzw. Tabellen mit längeren Zellen gehen als Folge von Unterabschnitten mit Paaren aus: Eine Zeile
# wäre sonst höher als eine Seite (fpdf2 bricht ab), und nichts soll gekürzt werden.
MAX_TABLE_COLUMNS = 5
MAX_CELL_LENGTH = 120
# Längere Werte nicht in einer Tabellenzelle, sondern als Absatz, der über Seiten umbrechen darf
MAX_PAIR_LENGTH = 1500
KEEP_WITH_HEADING = 25  # mm, die unter einer Überschrift noch Platz haben müssen
# Zeichen ohne Zerlegung in Grundbuchstabe und Akzent
REPLACEMENTS = str.maketrans({"Ł": "L", "ł": "l", "Đ": "D", "đ": "d", "ı": "i", "Ħ": "H", "ħ": "h"})


def _encodable(char: str) -> bool:
    try:
        char.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def _clean(text: str) -> str:
    """Einzeilig und in Windows-1252 darstellbar: fremde Akzente fallen weg, sonst „?“."""
    result = []
    for char in unicodedata.normalize("NFC", " ".join(text.split())):
        if not _encodable(char):
            base = unicodedata.normalize("NFKD", char.translate(REPLACEMENTS))
            char = "".join(part for part in base if not unicodedata.combining(part))
            if not char or not all(map(_encodable, char)):
                char = "?"
        result.append(char)
    return "".join(result)


class _Document(FPDF):
    def __init__(self, footer_text: str) -> None:
        super().__init__(orientation="landscape", unit="mm", format="A4")
        self.core_fonts_encoding = "cp1252"
        self.footer_text = footer_text
        self.set_margins(15, 15, 15)
        self.set_auto_page_break(True, margin=18)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(FONT, size=8)
        self.set_text_color(GRAY)
        self.line_text(f"{self.footer_text} · Seite {self.page_no()} von {{nb}}", 4)
        self.set_text_color(0)

    def line_text(self, text: str, height: float = 5.5) -> None:
        self.multi_cell(0, height, text, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _pairs(pdf: _Document, pairs: list[tuple[str, str]]) -> None:
    pending: list[tuple[str, str]] = []
    for label, value in pairs:
        if len(_clean(value)) <= MAX_PAIR_LENGTH:
            pending.append((label, value))
            continue
        _pair_table(pdf, pending)
        pending = []
        pdf.set_font(FONT, "B", 9)
        pdf.line_text(_clean(label), 5)
        pdf.set_font(FONT, size=9)
        pdf.line_text(_clean(value), 5)
    _pair_table(pdf, pending)


def _pair_table(pdf: _Document, pairs: list[tuple[str, str]]) -> None:
    if not pairs:
        return
    pdf.set_font(FONT, size=9)
    with pdf.table(
        col_widths=(70, 197),
        text_align="LEFT",
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        first_row_as_headings=False,
        line_height=5,
        padding=(0.5, 1),
    ) as table:
        for label, value in pairs:
            table.row([_clean(label), _clean(value)])


def _table(pdf: _Document, columns: list[str], rows: list[list[str]]) -> None:
    pdf.set_font(FONT, size=8 if len(columns) > 6 else 9)
    with pdf.table(
        text_align="LEFT",
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        headings_style=FontFace(emphasis="BOLD"),
        line_height=4.5,
        padding=(0.5, 1),
    ) as table:
        table.row([_clean(column) for column in columns])
        for row in rows:
            table.row([_clean(cell) for cell in row])


def _too_wide(table: Table) -> bool:
    return len(table.columns) > MAX_TABLE_COLUMNS or any(
        len(cell) > MAX_CELL_LENGTH for row in table.rows for cell in row
    )


def _row_block(columns: list[str], row: list[str], number: int, level: int) -> Block:
    """Eine Tabellenzeile als Unterabschnitt: Titel aus den ersten beiden Werten, alle Werte als Paare."""
    short = [cell for cell in row[:2] if cell != NONE_TEXT and len(cell) <= MAX_CELL_LENGTH]
    title = " · ".join(short) or f"Eintrag {number}"
    return Block(title, level, pairs=list(zip(columns, row, strict=True)))


def _block(pdf: _Document, block: Block) -> None:
    # Keine Überschrift allein unten auf der Seite
    if pdf.get_y() > pdf.h - pdf.b_margin - KEEP_WITH_HEADING:
        pdf.add_page()
    else:
        pdf.ln(3 if block.level > 2 else 5)
    pdf.set_font(FONT, "B", HEADING_SIZES.get(block.level, 9))
    pdf.line_text(_clean(block.title), 6)
    if block.empty:
        pdf.set_font(FONT, size=9)
        pdf.set_text_color(GRAY)
        pdf.line_text(EMPTY_TEXT, 5)
        pdf.set_text_color(0)
        return
    if block.pairs:
        _pairs(pdf, block.pairs)
    if block.table is not None:
        if _too_wide(block.table):
            for number, row in enumerate(block.table.rows, start=1):
                _block(pdf, _row_block(block.table.columns, row, number, block.level + 1))
        else:
            _table(pdf, block.table.columns, block.table.rows)
    for child in block.children:
        _block(pdf, child)


def render(person: Person, data: dict[str, Any], today: date, *, compress: bool = True) -> bytes:
    """PDF der Auskunft aus ``export.collect``. ``compress=False`` nur für Tests, damit der Text lesbar bleibt."""
    club = Club.load()
    name = person.display_name or "Person"
    created = f"Auskunft für {name}, erstellt am {today:%d.%m.%Y}"
    pdf = _Document(_clean(created))
    pdf.set_compression(compress)
    pdf.set_title(_clean(f"Auskunft für {name}"))
    pdf.add_page()
    pdf.set_font(FONT, "B", 16)
    pdf.line_text(_clean(club.display_name or club.name or "Auskunft"), 8)
    pdf.set_font(FONT, size=11)
    pdf.line_text(_clean(created))
    pdf.set_font(FONT, size=9)
    pdf.set_text_color(GRAY)
    pdf.line_text("Alle Daten, die das Portal zu dieser Person speichert.", 5)
    pdf.set_text_color(0)
    for block in blocks(data):
        _block(pdf, block)
    return bytes(pdf.output())
