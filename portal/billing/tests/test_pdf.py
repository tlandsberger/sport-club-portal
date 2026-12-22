"""PDF je freigegebener Abrechnung (Spec 5.4, Gesamtentwurf 9.1)."""

import re
from datetime import date, datetime, time
from io import BytesIO

import pytest
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from portal.billing import export, pdf, services
from portal.club import branding
from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events.tests.factories import event_of, represent
from portal.people.models import ClubMembership

from .conftest import add, billable, held, worked

pytestmark = pytest.mark.django_db

NOVEMBER = date(2026, 11, 1)
ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t"}


def texts(data: bytes) -> list[str]:
    """Die gezeichneten Zeichenketten eines unkomprimierten PDF."""
    found = re.findall(rb"\(((?:\\.|[^\\()])*)\)\s*Tj", data, re.DOTALL)
    return [
        re.sub(rb"\\(.)", lambda m: ESCAPES.get(m[1], m[1]), item, flags=re.DOTALL).decode("cp1252") for item in found
    ]


def text_of(claim) -> str:
    return "\n".join(texts(pdf.claim_pdf(claim, compress=False)))


def pages(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", data))


def at(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time(12)))


def submitted(turnen, users, *, count=1, first="Theo", last="Muster", title="Turnstunde"):
    """Theos Abrechnung für November 2026 (Einsätze zu 90 Minuten, 15 €)."""
    theo = users["trainer"].person
    theo.first_name, theo.last_name = first, last
    theo.save()
    ClubMembership.objects.filter(person=theo).update(member_number="1234")
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), "15.00", by=users["club_head"])
    event = event_of(turnen, title=title)
    for number in range(count):
        day = NOVEMBER.replace(day=1 + number % 28)
        worked(held(event, day, time(8 + number // 28 * 2)), theo, function, 90)
    return services.submit(theo, turnen, NOVEMBER, users["trainer"], today=date(2026, 12, 2))


def approve(claim, user, day=date(2026, 12, 5)):
    services.approve(claim, user)
    claim.decided_at = at(day)
    claim.submitted_at = at(date(2026, 12, 2))
    claim.save()
    return services.claim_queryset().get(pk=claim.pk)


def pdf_url(claim):
    return reverse("billing_claim_pdf", args=[claim.pk])


def test_pdf_only_for_approved(turnen, users, client_for):
    claim = submitted(turnen, users)
    assert client_for("trainer").get(pdf_url(claim)).status_code == 404
    assert "PDF" not in client_for("trainer").get(reverse("billing_claim", args=[claim.pk])).text
    assert pdf_url(claim) not in client_for("trainer").get(reverse("my_claims")).text
    services.approve(claim, users["turnen_head"])
    response = client_for("trainer").get(pdf_url(claim))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'attachment; filename="abrechnung-2026-11-muster-theo.pdf"'
    assert response["Cache-Control"] == "private, no-store"
    assert response.content.startswith(b"%PDF")
    assert pdf_url(claim) in client_for("trainer").get(reverse("billing_claim", args=[claim.pk])).text
    assert pdf_url(claim) in client_for("trainer").get(reverse("my_claims")).text
    services.send_back(claim, users["turnen_head"], "Bitte prüfen.")
    assert client_for("trainer").get(pdf_url(claim)).status_code == 404


def test_pdf_access(turnen, users, client_for):
    claim = submitted(turnen, users)
    services.approve(claim, users["turnen_head"])
    represent(users["parent"].person, claim.person)
    for name in ("trainer", "parent", "turnen_head", "club_head"):
        assert client_for(name).get(pdf_url(claim)).status_code == 200, name
    for name in ("club_admin", "turnen_admin", "athletics_member"):
        assert client_for(name).get(pdf_url(claim)).status_code == 404, name


def test_pdf_contents(turnen, users):
    club = Club.load()
    club.contact_email = "kontakt@example.org"
    club.save()
    claim = submitted(turnen, users)
    approve(claim, users["turnen_head"])
    claim = services.claim_queryset().get(pk=claim.pk)
    claim.self_approved, claim.is_late, claim.corrected_from = True, True, date(2026, 12, 5)
    claim.save()
    data = pdf.claim_pdf(claim, compress=False)
    found = texts(data)
    text = "\n".join(found)
    for expected in (
        "Tätigkeitsnachweis Übungsleiter",
        "Turnen",
        "November 2026",
        "Theo Muster · Mitgl.-Nr. 1234",
        "Eingereicht am 02.12.2026",
        f"Freigegeben am 05.12.2026 von {claim.decided_by_name} · eigene Freigabe",
        "verspätet eingereicht",
        "Korrigierte Abrechnung – ersetzt die Freigabe vom 05.12.2026",
        "Summe",
        "22,50 €",
        "15,00 €",
        "1,50",
        "So 01.11.",
        "08:00–09:00",
        "Seite 1 von \n1",
        "kontakt@example.org",
        f"Erstellt {timezone.localdate():%d.%m.%Y}",
    ):
        assert expected in text, expected
    assert "(Vertreter)" not in text and " von " not in next(t for t in found if t.startswith("Eingereicht am"))
    head = found.index("Datum")
    assert found[head : head + 4] == ["Datum", "Zeit", "Veranstaltung", "Funktion"]
    assert not any("Std." in item for item in found[head:])


def test_pdf_submitted_by_representative(turnen, users):
    claim = submitted(turnen, users)
    approve(claim, users["turnen_head"])
    claim.submitted_as, claim.submitted_by_name = "representative", "Max Muster"
    assert "Eingereicht am 02.12.2026 von Max Muster (Vertreter)" in text_of(claim)
    assert "eigene Freigabe" not in text_of(claim) and "Korrigierte" not in text_of(claim)


def test_hours_with_two_decimals(turnen, users):
    claim = submitted(turnen, users)
    claim = approve(claim, users["turnen_head"])
    claim.lines.update(minutes=45, amount="11.25")
    claim.total_minutes, claim.total_amount = 45, "11.25"
    claim.save()
    found = texts(pdf.claim_pdf(services.claim_queryset().get(pk=claim.pk), compress=False))
    assert found.count("0,75") == 2  # Zeile der Übersicht und Summe
    assert export.claims_csv(turnen, NOVEMBER).splitlines()[1].split(";")[3] == "0,75"


def test_pdf_umlauts_and_euro(turnen, users):
    claim = submitted(turnen, users, first="Jürgen", last="Öztürk", title="Üben für Łukasz (Halle 1) 💪")
    claim = approve(claim, users["turnen_head"])
    text = text_of(claim)
    assert "Jürgen Öztürk" in text and "€" in text and "Üben für Lukasz (Halle 1) ?" in text
    assert pdf.filename(claim) == "abrechnung-2026-11-ozturk-jurgen.pdf"


def test_pdf_many_lines_pages(turnen, users):
    claim = submitted(turnen, users, count=60)
    claim = approve(claim, users["turnen_head"])
    data = pdf.claim_pdf(claim, compress=False)
    total = pages(data)
    found = texts(data)
    assert total >= 2
    assert found.count("Datum") == total
    assert found.count("Summe") == 1 and found.count("Tätigkeitsnachweis Übungsleiter") == 1
    footer = "\n".join(found)
    assert f"Seite 1 von \n{total}" in footer and f"Seite {total} von \n{total}" in footer


def test_pdf_logo_of_organizer(turnen, users):
    claim = submitted(turnen, users)
    claim = approve(claim, users["turnen_head"])
    assert b"/Subtype /Image" not in pdf.claim_pdf(claim, compress=False)
    out = BytesIO()
    Image.new("RGB", (60, 20), "#1d4ed8").save(out, "PNG")
    branding.set_image(turnen, "logo_light", ContentFile(out.getvalue()))
    claim = services.claim_queryset().get(pk=claim.pk)
    assert b"/Subtype /Image" in pdf.claim_pdf(claim, compress=False)


@pytest.mark.parametrize("size", [(200, 200), (100, 300), (600, 100)])
def test_pdf_text_right_of_logo(turnen, users, size):
    claim = submitted(turnen, users)
    claim = approve(claim, users["turnen_head"])
    out = BytesIO()
    Image.new("RGB", size, "#1d4ed8").save(out, "PNG")
    branding.set_image(turnen, "logo_light", ContentFile(out.getvalue()))
    data = pdf.claim_pdf(services.claim_queryset().get(pk=claim.pk), compress=False)
    width, height, left = map(
        float, re.search(rb"q ([\d.]+) 0 0 ([\d.]+) ([\d.]+) [\d.]+ cm /I\d+ Do Q", data).groups()
    )
    margin = 15 * 72 / 25.4
    assert left == pytest.approx(margin, abs=0.1)  # linksbündig
    assert width <= 32 * 72 / 25.4 + 0.1 and height <= 16 * 72 / 25.4 + 0.1
    title = re.search(rb"BT ([\d.]+) [\d.]+ Td \(T\xe4tigkeitsnachweis", data)
    assert float(title[1]) >= left + width


def test_pdf_organizer_display_name(turnen, users):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    turnen.display_name = "Turnerschaft Musterstadt"
    turnen.save()
    claim = submitted(turnen, users)
    claim = approve(claim, users["turnen_head"])
    found = texts(pdf.claim_pdf(claim, compress=False))
    start = found.index("Turnerschaft Musterstadt")
    assert found[start + 1] == "TSV Musterstadt · Turnen"
    turnen.display_name = "TSV Musterstadt · Turnen"
    turnen.save()
    claim = services.claim_queryset().get(pk=claim.pk)
    assert texts(pdf.claim_pdf(claim, compress=False)).count("TSV Musterstadt · Turnen") == 1


def test_downloads_audited(turnen, users, client_for):
    claim = submitted(turnen, users)
    services.approve(claim, users["turnen_head"])
    assert client_for("trainer").get(pdf_url(claim)).status_code == 200
    entry = AuditEntry.objects.get(action="claim_pdf")
    assert entry.person_id == claim.person_id and entry.actor == users["trainer"]
    assert "11/2026" in entry.summary
    assert not any(amount in entry.summary for amount in ("€", "22,50", "22.50"))
    url = reverse("billing_csv", args=[str(turnen.pk), "2026-11"])
    assert client_for("turnen_head").get(url).status_code == 200
    assert client_for("club_head").get(reverse("billing_csv_all", args=["2026-11"])).status_code == 200
    entries = list(AuditEntry.objects.filter(action="claims_csv").order_by("pk"))
    assert len(entries) == 2
    assert all("11/2026" in item.summary and "€" not in item.summary for item in entries)
