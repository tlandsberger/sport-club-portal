"""Seite „Meine Abrechnung“ (Spec 5.5): eigene und vertretene Personen, Weiterleitung von „Meine Stunden“."""

from datetime import date

import pytest
from django.urls import reverse

from portal.billing import services
from portal.billing.models import Claim, ClaimStatus
from portal.events.organizers import scope_of
from portal.events.tests.factories import event_of, trainer

from .conftest import add, billable, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db


def test_my_claims_lists_own_and_represented(turnen, users, child, client_for):
    theo = users["trainer"].person
    make_trainer(child, turnen)
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    add(child, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen, title="Theos Stunde"), month.replace(day=2)), theo, function, 90)
    worked(held(event_of(turnen, title="Kims Stunde"), month.replace(day=3)), child, function, 60)
    worked(held(event_of(turnen, title="Offen"), month.replace(day=4)), child, function, None)
    stranger = trainer(turnen, first="Ole")
    add(stranger.person, function, date(2020, 1, 1), by=users["club_head"])
    worked(held(event_of(turnen, title="Fremd"), month.replace(day=5)), stranger.person, function, 60)

    response = client_for("trainer").get(reverse("my_claims"))
    assert response.status_code == 200
    page = response.text
    assert "Meine Abrechnung" in page and "Theos Stunde" in page and "Kims Stunde" not in page
    assert "Fremd" not in page and "Einreichen" in page and "1:30" in page and "22,50 €" in page

    response = client_for("parent").get(reverse("my_claims"))
    page = response.text
    assert "Kims Stunde" in page and "Theos Stunde" not in page
    assert "Noch bestätigen" in page and "Offen" in page
    assert "Bestätige zuerst" in page
    assert [entry.person for entry in response.context["persons"]] == [child]

    # Eingereicht: Status statt Knopf
    services.submit(theo, turnen, month, users["trainer"])
    page = client_for("trainer").get(reverse("my_claims")).text
    assert "eingereicht" in page and 'name="monat"' not in page

    # Zurückgegeben: Rückmeldung und wieder einreichbar
    Claim.objects.filter(person=theo).update(status=ClaimStatus.RETURNED, feedback="Bitte Minuten prüfen")
    page = client_for("trainer").get(reverse("my_claims")).text
    assert "zurückgegeben" in page and "Bitte Minuten prüfen" in page and 'name="monat"' in page


def test_my_claims_empty_and_login(users, client_for, client):
    response = client_for("athletics_member").get(reverse("my_claims"))
    assert response.status_code == 200 and "Keine Abrechnungen" in response.text
    assert client.get(reverse("my_claims")).status_code == 302


def test_submit_from_page(turnen, users, client_for):
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen), month.replace(day=2)), theo, function, 60)
    data = {"person": theo.pk, "scope": scope_of(turnen), "monat": f"{month:%Y-%m}"}
    response = client_for("trainer").post(reverse("billing_claim_submit"), data, follow=True)
    assert "Abrechnung für" in response.text and "eingereicht" in response.text
    assert Claim.objects.get().status == ClaimStatus.SUBMITTED


def test_submit_error_shown_as_alert(turnen, users, client_for):
    theo = users["trainer"].person
    month = last_month()
    data = {"person": theo.pk, "scope": scope_of(turnen), "monat": f"{month:%Y-%m}"}
    response = client_for("trainer").post(reverse("billing_claim_submit"), data, follow=True)
    assert 'class="alert alert-soft alert-error"' in response.text
    assert "keine Stunden bestätigt" in response.text


def test_old_hours_url_redirects(turnen, users, client_for):
    client = client_for("trainer")
    response = client.get(reverse("my_hours"))
    assert response.status_code == 302 and response.url == reverse("my_claims")
    assert client.get(f"{reverse('my_hours')}?monat=2026-01").url == reverse("my_claims")
    # Bestätigen ohne Rücksprungadresse führt nach „Meine Abrechnung“.
    occurrence = held(event_of(turnen), last_month().replace(day=2))
    response = client.post(reverse("occurrence_hours", args=[occurrence.pk]), {"person": 0})
    assert response.status_code == 404
    function = billable(turnen)
    add(users["trainer"].person, function, date(2020, 1, 1), by=users["club_head"])
    worked(occurrence, users["trainer"].person, function, None)
    response = client.post(
        reverse("occurrence_hours", args=[occurrence.pk]), {"person": users["trainer"].person.pk, "minutes": "60"}
    )
    assert response.status_code == 302 and response.url == reverse("my_claims")


def test_menu_shows_my_claims(users, client_for):
    page = client_for("trainer").get(reverse("home")).text
    item = f'<li><a href="{reverse("my_claims")}"><i class="bi bi-receipt" aria-hidden="true"></i> Abrechnung</a></li>'
    assert item in page
    assert "Meine Stunden" not in page
    assert reverse("my_claims") not in client_for("athletics_member").get(reverse("home")).text
