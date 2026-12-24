"""Abrechnungen je Bereich: Vereinsleitung ohne Amt in der Abteilung landet im Verein mit Filter, Start-Adressen
führen in den aktuellen bzw. ersten Bereich (Spec 5.2)."""

from __future__ import annotations

import pytest
from django.urls import reverse

from portal.people.models import RoleKind
from portal.people.services import assign_role

pytestmark = pytest.mark.django_db


def test_club_manager_redirected_to_club_filter(users, turnen, client_for):
    """Alter Mail-Link auf die Abrechnungen von Turnen: „Verein · Abrechnungen“, gefiltert auf Turnen."""
    client = client_for("club_head")
    response = client.get(reverse("billing_claims", args=[turnen.pk]))
    assert response.status_code == 302
    assert response.url == reverse("billing_claims", args=["verein"]) + f"?abteilung={turnen.pk}"
    page = client.get(response.url)
    assert page.status_code == 200
    assert page.context["current_area"].kind == "club"
    assert page.context["department"] == turnen
    assert "Abrechnungen – Turnen" in page.text
    review = reverse("billing_review", args=[turnen.pk, "2026-01"])
    assert client.get(review).url == reverse("billing_review", args=["verein", "2026-01"]) + f"?abteilung={turnen.pk}"
    assert client.get(client.get(review).url).context["department"] == turnen
    rates = client.get(reverse("billing_rates", args=[turnen.pk]), follow=True)
    assert rates.context["current_area"].kind == "club" and rates.context["department"] == turnen
    # Mit Amt in der Abteilung kein Umweg; ohne Recht wie bisher (Vereinsadministrator eine Weiterleitung später)
    assert client_for("turnen_head").get(reverse("billing_claims", args=[turnen.pk])).status_code == 200
    for name in ("club_admin", "trainer", "turnen_admin"):
        response = client_for(name).get(reverse("billing_claims", args=[turnen.pk]), follow=True)
        assert response.status_code == 404, name
    assert client_for("club_admin").get(reverse("billing_rates", args=[turnen.pk]), follow=True).status_code == 403


def test_old_urls_redirect(users, turnen, client_for):
    """Start-Adressen ohne Segment: der aktuelle Bereich (``bereich``), sonst der erste Bereich."""
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    client = client_for("club_head")
    for start, name in (("billing_claims_start", "billing_claims"), ("billing_rates_start", "billing_rates")):
        assert client.get(reverse(start)).url == reverse(name, args=[turnen.pk])
        assert client.get(reverse(start), {"bereich": "verein"}).url == reverse(name, args=["verein"])
        assert client_for("turnen_head").get(reverse(start)).url == reverse(name, args=[turnen.pk])


def test_messages_survive_in_club_filter(users, turnen, client_for):
    """Stundensätze der Vereinsleitung ohne Amt in Turnen: Speichern und Löschen bleiben im Verein, Meldungen kommen
    an."""
    from portal.billing.models import HourlyRate

    from .conftest import billable

    function = billable(turnen)
    trainer = users["trainer"].person
    client = client_for("club_head")
    club = reverse("billing_rates", args=["verein"]) + f"?abteilung={turnen.pk}"
    assert client.get(reverse("billing_rates", args=[turnen.pk])).url == club
    data = {"person": trainer.pk, "function": function.pk, "valid_from": "2026-06-01", "amount": "17,00"}
    response = client.post(club, data)
    assert response.url == club
    assert "angelegt" in client.get(club).text
    # Fehler im Formular erscheinen im Verein
    again = client.post(club, data)
    assert again.status_code == 200 and again.context["current_area"].kind == "club"
    rate = HourlyRate.objects.get()
    delete = reverse("billing_rate_delete", args=["verein", rate.pk]) + f"?abteilung={turnen.pk}"
    assert delete.replace("&", "&amp;") in client.get(club).text
    response = client.post(delete, {"confirmed": "1"})
    assert response.url == club
    assert "gelöscht" in client.get(club).text


def test_club_area_kept_for_personal_union(users, turnen, client_for):
    """Vereinsleiter, der zugleich Abteilungsleiter in Turnen ist: Aus der Prüfansicht im Verein bleibt die Abrechnung
    samt Zurückgeben im Verein, der Zurück-Link führt in die Prüfansicht des Vereins (Filter Turnen)."""
    from datetime import date

    from portal.billing import services
    from portal.events.tests.factories import event_of

    from .conftest import add, billable, held, last_month, worked

    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), "15.00", by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen, title="Turnstunde"), month.replace(day=3)), theo, function, 90)
    claim = services.submit(theo, turnen, month, users["trainer"])
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    client = client_for("club_head")
    origin = "?bereich=verein"
    detail = reverse("billing_claim", args=[claim.pk])
    review = reverse("billing_review", args=["verein", f"{month:%Y-%m}"])
    page = client.get(review, {"abteilung": turnen.pk})
    for name in ("billing_claim", "billing_claim_return", "billing_claim_approve"):
        assert f'"{reverse(name, args=[claim.pk])}{origin}"' in page.text, name
    claim_page = client.get(detail + origin)
    assert claim_page.context["current_area"].kind == "club"
    assert f'href="{review}?abteilung={turnen.pk}"' in claim_page.text
    assert '<input type="hidden" name="bereich" value="verein">' in claim_page.text
    response = client.post(reverse("billing_claim_return", args=[claim.pk]) + origin, {"feedback": "Bitte prüfen"})
    assert response.url == detail + origin
    # Ohne Herkunft wie bisher: Bereich der Abteilung
    assert client.get(detail).context["current_area"].department == turnen
