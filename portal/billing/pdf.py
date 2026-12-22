"""PDF je freigegebener Abrechnung (Spec 5.4, Gesamtentwurf 9.1): Hochformat A4, „Tätigkeitsnachweis Übungsleiter“.

Kopf, Angaben und Übersicht stehen nur auf Seite 1, der Tabellenkopf der Einsätze wiederholt sich, keine
Stundenspalte bei den Einsätzen, keine Unterschriftsfelder. Gezeichnet wird mit der eingebauten Helvetica, deshalb
macht ``_clean`` jeden Text in Windows-1252 darstellbar. Rechte prüft der Aufrufer (``rights.can_view_claim``).
"""

from __future__ import annotations

import unicodedata
from datetime import date, datetime
from io import BytesIO
from typing import Any

from django.utils import dateformat, timezone, translation
from django.utils.text import slugify
from fpdf import FPDF
from fpdf.enums import TableBordersLayout, XPos, YPos
from fpdf.fonts import FontFace
from PIL import Image

from portal.club import branding
from portal.club.models import Club
from portal.core import audit
from portal.core.models import Area

from . import services
from .formats import hours_text, member_number, month_text
from .models import Claim, SubmittedAs
from .templatetags.billing import euro

CONTENT_TYPE = "application/pdf"
TITLE = "Tätigkeitsnachweis Übungsleiter"
FONT = "Helvetica"
GRAY = 90
LOGO_WIDTH, LOGO_HEIGHT, LOGO_GAP = 32, 16, 5  # mm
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
    def __init__(self, footer_text: str, contact: str) -> None:
        super().__init__(orientation="portrait", unit="mm", format="A4")
        self.core_fonts_encoding = "cp1252"
        self.footer_text = footer_text
        self.contact = contact
        self.set_margins(15, 15, 15)
        self.set_auto_page_break(True, margin=22)

    def footer(self) -> None:
        self.set_y(-16)
        self.set_font(FONT, size=8)
        self.set_text_color(GRAY)
        self.line_text(f"{self.footer_text} · Seite {self.page_no()} von {{nb}}", 4)
        if self.contact:
            self.line_text(self.contact, 4)
        self.set_text_color(0)

    def line_text(self, text: str, height: float = 5.5) -> None:
        """Ein Absatz über die volle Breite, bei Bedarf umbrochen."""
        self.multi_cell(0, height, text, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def rule(self) -> None:
        self.ln(2)
        self.set_draw_color(180)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.set_draw_color(0)
        self.ln(3)


def _organizer_lines(claim: Claim, club: Club) -> list[str]:
    """Name aus dem Branding des Veranstalters. Weicht der Anzeigename der Abteilung von „Verein · Abteilung“ ab,
    steht diese Zeile darunter, damit Verein und Abteilung immer genannt sind."""
    club_name = club.display_name or club.name
    department = claim.department
    if department is None:
        return [club_name]
    plain = f"{club_name} · {department.name}"
    name = club.allow_department_branding and department.display_name
    return [name, plain] if name and name != plain else [plain]


def _logo(claim: Claim, club: Club) -> BytesIO | None:
    file = branding.print_logo(claim.department, club=club)
    if file is None:
        return None
    try:
        with file.storage.open(file.name, "rb") as handle:
            return BytesIO(handle.read())
    except OSError:
        return None


def _day(value: datetime | date) -> str:
    if isinstance(value, datetime):
        value = timezone.localtime(value)
    return f"{value:%d.%m.%Y}"


def _head(pdf: _Document, claim: Claim, club: Club) -> None:
    left = pdf.l_margin
    top = pdf.get_y()
    logo = _logo(claim, club)
    if logo is not None:
        # Selbst einpassen: ``keep_aspect_ratio`` würde schmale Logos in der Box zentrieren.
        with Image.open(logo) as picture:
            pixels_wide, pixels_high = picture.size
        scale = min(LOGO_WIDTH / pixels_wide, LOGO_HEIGHT / pixels_high)
        logo.seek(0)
        pdf.image(logo, x=left, y=top, w=pixels_wide * scale, h=pixels_high * scale)
        pdf.set_left_margin(left + LOGO_WIDTH + LOGO_GAP)
    pdf.set_xy(pdf.l_margin, top)
    pdf.set_font(FONT, "B", 16)
    pdf.line_text(TITLE, 8)
    pdf.set_font(FONT, size=11)
    for name in _organizer_lines(claim, club):
        pdf.line_text(_clean(name))
    pdf.line_text(month_text(claim.month))
    pdf.set_left_margin(left)
    pdf.set_xy(left, max(pdf.get_y(), top + LOGO_HEIGHT if logo is not None else 0))
    if claim.corrected_from:
        pdf.ln(2)
        pdf.set_font(FONT, "B", 11)
        pdf.set_line_width(0.6)
        pdf.multi_cell(
            0,
            8,
            f"Korrigierte Abrechnung – ersetzt die Freigabe vom {_day(claim.corrected_from)}",
            border=1,
            align="C",
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )
        pdf.set_line_width(0.2)
    pdf.rule()


def _details(pdf: _Document, claim: Claim) -> None:
    person = claim.person
    found = member_number(person)
    number = f" · Mitgl.-Nr. {found}" if found else ""
    pdf.set_font(FONT, "B", 11)
    pdf.line_text(_clean(f"{person.display_name}{number}"))
    pdf.set_font(FONT, size=10)
    submitted = f"Eingereicht am {_day(claim.submitted_at)}"
    if claim.submitted_as == SubmittedAs.REPRESENTATIVE:
        by = f" von {claim.submitted_by_name}" if claim.submitted_by_name else ""
        submitted += f"{by} (Vertreter)"
    pdf.line_text(_clean(submitted))
    if claim.decided_at is not None:
        approved = f"Freigegeben am {_day(claim.decided_at)}"
        if claim.decided_by_name:
            approved += f" von {claim.decided_by_name}"
        if claim.self_approved:
            approved += " · eigene Freigabe"
        pdf.line_text(_clean(approved))
    if claim.is_late:
        pdf.line_text("verspätet eingereicht")
    pdf.rule()


def _overview(pdf: _Document, view: services.MonthView) -> None:
    pdf.set_font(FONT, size=10)
    bold = FontFace(emphasis="BOLD")
    with pdf.table(
        col_widths=(90, 25, 30, 35),
        text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT"),
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        headings_style=bold,
        line_height=6,
    ) as table:
        table.row(["Funktion", "Std.", "Satz", "Betrag"])
        for item in view.overview:
            table.row([_clean(item.function_name), hours_text(item.minutes), euro(item.rate), euro(item.amount)])
        table.row(["Summe", hours_text(view.total_minutes), "", euro(view.total_amount)], style=bold)
    pdf.rule()


def _assignments(pdf: _Document, view: services.MonthView) -> None:
    pdf.set_font(FONT, size=9)
    with pdf.table(
        col_widths=(24, 26, 85, 45),
        text_align="LEFT",
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        headings_style=FontFace(emphasis="BOLD"),
        line_height=5,
        padding=(0.5, 1),
    ) as table:
        table.row(["Datum", "Zeit", "Veranstaltung", "Funktion"])
        for line in view.lines:
            starts, ends = timezone.localtime(line.starts_at), timezone.localtime(line.ends_at)
            table.row(
                [
                    dateformat.format(starts, "D d.m."),
                    f"{starts:%H:%M}–{ends:%H:%M}",
                    _clean(line.event_title),
                    _clean(line.function_name),
                ]
            )


def claim_pdf(claim: Claim, *, compress: bool = True) -> bytes:
    """Das PDF einer freigegebenen Abrechnung (am besten aus ``services.claim_queryset`` geladen). ``compress=False``
    nur für Tests, damit der Text lesbar bleibt."""
    club = Club.load()
    view = services.claim_view(claim)
    with translation.override("de"):
        pdf = _Document(f"Erstellt {_day(timezone.localdate())}", _clean(club.contact_email))
        pdf.set_compression(compress)
        pdf.set_title(_clean(f"{TITLE} {month_text(claim.month)} – {claim.person.display_name}"))
        pdf.add_page()
        _head(pdf, claim, club)
        _details(pdf, claim)
        _overview(pdf, view)
        _assignments(pdf, view)
        return bytes(pdf.output())


def filename(claim: Claim) -> str:
    parts = ["abrechnung", f"{claim.month:%Y-%m}", slugify(claim.person.last_name), slugify(claim.person.first_name)]
    return "-".join(part for part in parts if part) + ".pdf"


def log_download(claim: Claim, by: Any) -> None:
    text = f"PDF der Abrechnung von {claim.person} für {claim.month:%m/%Y} heruntergeladen"
    audit.log(Area.BILLING, "claim_pdf", text, actor=by, person_id=claim.person_id)
