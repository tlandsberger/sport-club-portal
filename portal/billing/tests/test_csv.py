"""CSV je Monat und Veranstalter (Spec 5.4)."""

import csv
import io
from datetime import date

import pytest
from django.urls import reverse

from portal.billing import export, services
from portal.events.tests.factories import event_of
from portal.people.models import ClubMembership

from .conftest import add, billable, held, make_trainer, worked

pytestmark = pytest.mark.django_db

NOVEMBER = date(2026, 11, 1)
COLUMNS = [
    "Person",
    "Mitgliedsnummer",
    "Monat",
    "Stunden",
    "Betrag",
    "Eingereicht am",
    "Eingereicht von",
    "Freigegeben am",
    "Freigegeben von",
    "Eigene Freigabe",
    "Verspätet",
    "Korrigiert",
    "Ersetzt Freigabe vom",
]


def claim_for(person, department, users, by, minutes=750):
    if department is None:
        make_trainer(person, None)
    function = billable(department, name=f"Trainer {person.pk}")
    add(person, function, date(2020, 1, 1), "90.00", by=users["club_head"])
    worked(held(event_of(department), NOVEMBER.replace(day=3)), person, function, minutes)
    return services.submit(person, department, NOVEMBER, by, today=date(2026, 12, 2))


def rows(text):
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text[1:], newline=""), delimiter=";"))


def test_csv_columns_and_bom(turnen, users, client_for):
    theo = users["trainer"].person
    ClubMembership.objects.filter(person=theo).update(member_number="1234")
    claim = claim_for(theo, turnen, users, users["trainer"])
    services.approve(claim, users["turnen_head"])
    claim.refresh_from_db()
    header, row = rows(export.claims_csv(turnen, NOVEMBER))
    assert header == COLUMNS
    values = dict(zip(header, row, strict=True))
    assert values["Person"] == theo.display_name and values["Mitgliedsnummer"] == "1234"
    assert values["Monat"] == "November 2026" and values["Stunden"] == "12,50" and values["Betrag"] == "1125,00"
    assert values["Freigegeben von"] == claim.decided_by_name
    assert values["Eigene Freigabe"] == "nein" and values["Verspätet"] == "nein" and values["Korrigiert"] == "nein"
    assert values["Ersetzt Freigabe vom"] == ""

    response = client_for("turnen_head").get(reverse("billing_csv", args=[str(turnen.pk), "2026-11"]))
    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == 'attachment; filename="abrechnungen-2026-11-turnen.csv"'
    assert response["Cache-Control"] == "private, no-store"
    assert response.content.startswith(b"\xef\xbb\xbfPerson;")


def test_csv_formula_guard(turnen, users):
    theo = users["trainer"].person
    theo.first_name = "=SUMME(1)"
    theo.save()
    ClubMembership.objects.filter(person=theo).update(member_number="+49")
    claim = claim_for(theo, turnen, users, users["trainer"])
    services.approve(claim, users["turnen_head"])
    row = rows(export.claims_csv(turnen, NOVEMBER))[1]
    assert row[0].startswith("'=SUMME(1)") and row[1] == "'+49"


def test_csv_only_approved_and_rights(turnen, athletics, users, client_for):
    theo = users["trainer"].person
    claim = claim_for(theo, turnen, users, users["trainer"])
    assert len(rows(export.claims_csv(turnen, NOVEMBER))) == 1
    claims_page = reverse("billing_claims", args=[str(turnen.pk)])
    url = reverse("billing_csv", args=[str(turnen.pk), "2026-11"])
    all_url = reverse("billing_csv_all", args=["2026-11"])
    review_page = reverse("billing_review", args=[str(turnen.pk), "2026-11"])
    assert url not in client_for("turnen_head").get(claims_page).text
    services.approve(claim, users["turnen_head"])
    club_claim = claim_for(users["athletics_member"].person, None, users, users["athletics_member"])
    services.approve(club_claim, users["club_head"])

    assert len(rows(export.claims_csv(turnen, NOVEMBER))) == 2
    assert len(rows(export.claims_csv(None, NOVEMBER))) == 2
    header, *found = rows(export.all_claims_csv(NOVEMBER))
    assert header == ["Veranstalter", *COLUMNS]
    assert sorted(row[0] for row in found) == ["Turnen", "Verein"]

    for name in ("turnen_head", "club_head"):
        # Vereinsleiter ohne Amt in Turnen: über den Verein mit Filter
        assert client_for(name).get(url, follow=True).status_code == 200, name
        assert url in client_for(name).get(claims_page, follow=True).text, name
        assert url in client_for(name).get(review_page, follow=True).text, name
    for name in ("trainer", "club_admin", "turnen_admin", "parent"):
        assert client_for(name).get(url).status_code == 404, name
        assert client_for(name).get(all_url).status_code == 404, name
    assert client_for("turnen_head").get(all_url).status_code == 404
    assert all_url not in client_for("turnen_head").get(review_page).text
    assert client_for("club_head").get(all_url).status_code == 200
    assert all_url in client_for("club_head").get(review_page, follow=True).text
    club_url = reverse("billing_csv", args=["verein", "2026-11"])
    assert client_for("turnen_head").get(club_url).status_code == 404
    assert client_for("club_head").get(club_url).status_code == 200
    assert client_for("club_head").get(reverse("billing_csv", args=["verein", "2026-13"])).status_code == 404
