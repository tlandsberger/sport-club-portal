"""Prüfansicht und Seite „Abrechnungen“ (Spec 5.3, 5.5)."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.billing import review, services
from portal.billing.models import ClaimStatus
from portal.core.navigation import groups
from portal.events.tests.factories import client_of, event_of, member, trainer

from .conftest import add, billable, head_of, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db


def review_url(department, month):
    scope = "verein" if department is None else str(department.pk)
    return reverse("billing_review", args=[scope, f"{month:%Y-%m}"])


def test_review_groups_and_flags(turnen, users):
    theo = users["trainer"].person
    uwe = member(turnen, first="Uwe")
    make_trainer(uwe, turnen)
    coach, helper = billable(turnen), billable(turnen, name="Helfer")
    for person in (theo, uwe):
        add(person, coach, date(2020, 1, 1), by=users["club_head"])
        add(person, helper, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen, title="Turnstunde")
    cancelled = held(event, month.replace(day=2), minutes=90)
    worked(cancelled, theo, coach, 90)
    cancelled.cancelled_at = cancelled.starts_at
    cancelled.save()
    too_long = held(event, month.replace(day=3), minutes=90)
    worked(too_long, theo, coach, 130)
    duplicate = held(event, month.replace(day=4), minutes=90)
    worked(duplicate, theo, coach, 90)
    worked(duplicate, uwe, coach, 90)
    different = held(event, month.replace(day=5), minutes=90)
    worked(different, theo, coach, 90)
    worked(different, uwe, helper, 60)
    services.submit(theo, turnen, month, users["trainer"])
    uwe_claim = services.submit(uwe, turnen, month, _user(uwe))
    services.approve(uwe_claim, users["turnen_head"])  # freigegebene Zeilen zählen mit

    found = review.review(turnen, month)
    assert [group.occurrence for group in found] == [cancelled, too_long, duplicate, different]
    assert [group.flags for group in found] == [
        {"cancelled"},
        {"too_long"},
        {"duplicate_function"},
        {"different_minutes"},
    ]
    assert [len(group.lines) for group in found] == [1, 1, 2, 2]
    assert found[1].lines[0].too_long and not found[2].lines[0].too_long
    assert {line.claim.person for line in found[3].lines} == {theo, uwe}

    # Zurückgegebene Abrechnungen fehlen in der Prüfansicht.
    services.send_back(uwe_claim, users["turnen_head"], "Bitte prüfen")
    assert [group.flags for group in review.review(turnen, month)] == [{"cancelled"}, {"too_long"}, set(), set()]
    # Andere Veranstalter und Monate nicht
    assert review.review(None, month) == []
    assert review.review(turnen, (month - timedelta(days=1)).replace(day=1)) == []


def _user(person):
    from portal.events.tests.factories import user_of

    return user_of(person)


def _month_with(department, users, month, persons, lines_each):
    """``persons`` Übungsleiter mit je ``lines_each`` bestätigten Einsätzen im Monat, eingereicht."""
    function = billable(department, name=f"Trainer {month:%m}")
    event = event_of(department, title=f"Stunde {month:%m}")
    for index in range(persons):
        account = trainer(department, first=f"T{month:%m}{index}")
        add(account.person, function, date(2020, 1, 1), by=users["club_head"])
        for day in range(1, lines_each + 1):
            worked(held(event, month.replace(day=day)), account.person, function, 60)
        services.submit(account.person, department, month, account)


def test_review_query_count(turnen, users, client_for, django_assert_num_queries):
    month_b = last_month()
    month_a = (month_b - timedelta(days=1)).replace(day=1)
    _month_with(turnen, users, month_a, persons=1, lines_each=2)
    _month_with(turnen, users, month_b, persons=4, lines_each=5)
    with django_assert_num_queries(1):
        groups_b = review.review(turnen, month_b)
    assert sum(len(group.lines) for group in groups_b) == 20

    client = client_for("turnen_head")
    client.get(review_url(turnen, month_a))  # Sitzung und Caches vorab
    counts = []
    for month in (month_a, month_b):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(review_url(turnen, month))
        assert response.status_code == 200
        counts.append(len(queries))
    assert counts[0] == counts[1], counts
    assert counts[1] <= 40  # davon gut 20 für Rahmen und Menü, 3 für den Hilfe-Link


def test_review_page_rights_and_links(turnen, athletics, users, client_for):
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen, title="Turnstunde"), month.replace(day=3)), theo, function, 90)
    claim = services.submit(theo, turnen, month, users["trainer"])
    url = review_url(turnen, month)
    page = client_for("turnen_head").get(url).text
    assert "Turnstunde" in page and reverse("billing_claim", args=[claim.pk]) in page
    assert reverse("billing_claim_approve", args=[claim.pk]) in page
    assert reverse("billing_claim_return", args=[claim.pk]) in page
    assert client_for("club_head").get(url).status_code == 200
    for name in ("club_admin", "turnen_admin", "trainer", "athletics_member"):
        assert client_for(name).get(url).status_code == 404, name
    assert client_of(head_of(athletics, first="Lena")).get(url).status_code == 404
    assert client_for("turnen_head").get(reverse("billing_review", args=[turnen.pk, "kaputt"])).status_code == 404
    # Freigeben aus der Prüfansicht führt dorthin zurück.
    response = client_for("turnen_head").post(reverse("billing_claim_approve", args=[claim.pk]), {"next": url})
    assert response.status_code == 302 and response.url == url
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED
    response = client_for("turnen_head").post(
        reverse("billing_claim_approve", args=[claim.pk]), {"next": "https://example.com/"}
    )
    assert response.url == reverse("billing_claim", args=[claim.pk])


def test_claims_page_counts_and_navigation(turnen, athletics, users, client_for):
    theo = users["trainer"].person
    uwe = member(turnen, first="Uwe")
    make_trainer(uwe, turnen)
    ida = member(turnen, first="Ida")
    make_trainer(ida, turnen)
    function = billable(turnen)
    for person in (theo, uwe, ida):
        add(person, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    earlier = (month - timedelta(days=1)).replace(day=1)
    event = event_of(turnen)
    worked(held(event, month.replace(day=3)), theo, function, 60)
    worked(held(event, month.replace(day=4)), uwe, function, 60)
    worked(held(event, month.replace(day=5)), ida, function, 60)  # offen, ohne Abrechnung
    worked(held(event, earlier.replace(day=5)), ida, function, 60)
    services.submit(theo, turnen, month, users["trainer"])
    uwe_claim = services.submit(uwe, turnen, month, _user(uwe))
    services.send_back(uwe_claim, users["turnen_head"], "Bitte prüfen")

    rows = services.organizer_months(turnen)
    assert [(row.month, row.submitted, row.approved, row.returned, row.open) for row in rows] == [
        (month, 1, 0, 1, 1),
        (earlier, 0, 0, 0, 1),
    ]
    url = reverse("billing_claims", args=[turnen.pk])
    response = client_for("turnen_head").get(url)
    assert response.status_code == 200
    assert review_url(turnen, month) in response.text
    assert client_for("club_head").get(reverse("billing_claims", args=["verein"])).status_code == 200
    for name in ("club_admin", "turnen_admin", "trainer"):
        assert client_for(name).get(url).status_code == 404, name

    # Menüpunkt „Abrechnungen“ nur für Leiter, führt zum ersten Veranstalter
    start = reverse("billing_claims_start")
    assert client_for("turnen_head").get(start).url == url
    assert client_for("club_head").get(start).url == reverse("billing_claims", args=["verein"])
    assert client_for("club_admin").get(start).status_code == 404
    page = client_for("turnen_head").get(reverse("home")).text
    assert start in page and "bi-clipboard-check" in page
    assert start not in client_for("club_admin").get(reverse("home")).text
    labels = [item.label for group in groups({"can_review_claims": True}) for item in group.items]
    assert "Abrechnungen" in labels

    # Deaktivierte Abteilung: Vereinsleiter sieht die Abrechnungen weiter, der Abteilungsleiter nicht mehr.
    turnen.is_active = False
    turnen.save()
    assert client_for("club_head").get(url).status_code == 200
    assert client_for("turnen_head").get(url).status_code == 404
