"""Export „SEPA“ (nur Vereinsleiter): Excel mit Mitgliedschaften, Tarifen und Mandaten zum Stichtag, Filter „nur mit
Mandat“, Protokoll, nicht lesbare Bankdaten markiert."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from portal.core.models import AuditEntry
from portal.membership import export, mandates, tariffs
from portal.membership.mandates_validation import BANK_UNREADABLE
from portal.membership.models import Interval, MembershipSettings, Tariff
from portal.people.models import ClubMembership

pytestmark = pytest.mark.django_db

IBAN = "DE89370400440532013000"

COLUMNS = [
    "Mitgliedsnummer",
    "Nachname",
    "Vorname",
    "Geburtsdatum",
    "Mitgliedschaft",
    "Eintritt",
    "Austritt",
    "Tarif",
    "Betrag",
    "Zahlungsrhythmus",
    "Kontoinhaber",
    "IBAN",
    "BIC",
    "Mandatsreferenz",
    "Mandatsdatum",
    "Gläubiger-ID",
    "Hinweis",
]


@pytest.fixture
def setup(users, turnen):
    stored = MembershipSettings.load()
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.save()
    club = Tariff.objects.create(name="Erwachsene", amount=Decimal("60"), interval=Interval.YEARLY)
    gym = Tariff.objects.create(department=turnen, name="Turnen", amount=Decimal("5.5"), interval=Interval.MONTHLY)
    trainer = users["trainer"].person
    tariffs.assign(trainer, None, club, by=None)
    tariffs.assign(trainer, turnen, gym, by=None)
    mandate = mandates.record_paper(
        trainer, "Theo Muster", IBAN, "COBADEFFXXX", date(2020, 1, 1), by=users["club_head"]
    )
    return {"trainer": trainer, "mandate": mandate}


def _rows(content: bytes) -> list[list]:
    sheet = load_workbook(BytesIO(content)).active
    return [[cell.value for cell in row] for row in sheet.iter_rows()]


def test_export_columns_and_rows(setup, users):
    content = export.export_xlsx(timezone.localdate(), only_mandate=False, by=users["club_head"])
    rows = _rows(content)
    assert rows[0] == COLUMNS
    trainer_rows = [row for row in rows[1:] if row[2] == "Theo"]
    assert [row[4] for row in trainer_rows] == ["Verein", "Turnen"]
    club_row, gym_row = trainer_rows
    assert club_row[7] == "Erwachsene" and club_row[8] == 60 and club_row[9] == "jährlich"
    assert gym_row[7] == "Turnen" and float(gym_row[8]) == 5.5 and gym_row[9] == "monatlich"
    assert club_row[10] == "Theo Muster" and club_row[11] == IBAN and club_row[12] == "COBADEFFXXX"
    assert club_row[13] == setup["mandate"].reference and club_row[15] == "DE98ZZZ09999999999"
    assert club_row[16] is None
    # Mitglieder ohne Mandat sind dabei, ohne Bankdaten
    others = [row for row in rows[1:] if row[2] == "Lea"]
    assert others and others[0][11] is None
    entry = AuditEntry.objects.get(action="sepa_export")
    assert IBAN not in entry.summary and entry.actor_id == users["club_head"].pk


def test_export_only_with_mandate_and_reference_day(setup, users):
    rows = _rows(export.export_xlsx(timezone.localdate(), only_mandate=True, by=users["club_head"]))
    assert {row[2] for row in rows[1:]} == {"Theo"}
    # Stichtag vor dem Eintritt bzw. vor dem Mandat
    ClubMembership.objects.filter(person=setup["trainer"]).update(joined_on=timezone.localdate() - timedelta(days=3))
    rows = _rows(
        export.export_xlsx(timezone.localdate() - timedelta(days=10), only_mandate=False, by=users["club_head"])
    )
    assert "Theo" not in {row[2] for row in rows[1:]}
    rows = _rows(export.export_xlsx(date(2019, 12, 31), only_mandate=True, by=users["club_head"]))
    assert rows[1:] == []


def test_export_marks_unreadable_rows(setup, users, settings):
    settings.SECRET_KEY = "ein-anderer-schluessel"
    rows = _rows(export.export_xlsx(timezone.localdate(), only_mandate=True, by=users["club_head"]))
    row = rows[1]
    assert row[11] is None and row[10] is None and row[13] == setup["mandate"].reference
    assert row[16] == BANK_UNREADABLE


def test_export_query_count_fixed(setup, users, turnen):
    def count() -> int:
        with CaptureQueriesContext(connection) as queries:
            export.export_xlsx(timezone.localdate(), only_mandate=False, by=users["club_head"])
        return len(queries)

    small = count()
    for name in ("turnen_head", "turnen_admin", "athletics_member"):
        person = users[name].person
        mandates.record_paper(person, "X Y", IBAN, "", date(2020, 1, 1), by=users["club_head"])
        tariffs.assign(person, None, Tariff.objects.get(name="Erwachsene"), by=None)
    assert count() == small


def test_export_view_rights(setup, users, client_for):
    url = reverse("membership_sepa_export")
    data = {"on": timezone.localdate().isoformat(), "only_mandate": "on"}
    assert client_for("club_admin").post(url, data).status_code == 403
    assert client_for("turnen_head").post(url, data).status_code == 404
    assert client_for("club_head").get(url).status_code == 405
    response = client_for("club_head").post(url, data)
    assert response.status_code == 200
    assert response["Content-Disposition"].startswith('attachment; filename="sepa-')
    assert _rows(response.content)[1][11] == IBAN
    page = client_for("club_head").get(reverse("membership_sepa"))
    assert url in page.text
    assert url not in client_for("club_admin").get(reverse("membership_sepa")).text
