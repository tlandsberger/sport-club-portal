"""Fix-Welle nach der Gesamtprüfung von Etappe 3: Satz nach dem Zurückgeben korrigieren (Ruling R14), zurückgegebene
Abrechnung zurückziehen (Ruling R15) und Abfragezahlen."""

from datetime import date, time, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.billing import rates, review, services
from portal.billing.models import Claim, ClaimLine, ClaimStatus
from portal.billing.rates import BillingError
from portal.core.models import AuditEntry
from portal.events import locks, schedules, trainers
from portal.events import services as event_services
from portal.events.models import Event, Participation, Schedule, ScheduleTrainer
from portal.events.tests.factories import client_of, event_of, member, occurrence, today, trainer, user_of

from .conftest import add, billable, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db

JANUARY = date(2026, 1, 1)
FEBRUARY = date(2026, 2, 1)


# Fund 1 (Ruling R14): Satz nach dem Zurückgeben löschen und ersetzen


def test_rate_replaced_after_return(turnen, users):
    """Satz 15 € ab 05.01., Termin 05.01., einreichen, zurückgeben, Satz löschen, 18 € ab 05.01., erneut einreichen."""
    theo = users["trainer"].person
    function = billable(turnen)
    rate = add(theo, function, date(2026, 1, 5), "15.00", by=users["club_head"])
    row = worked(held(event_of(turnen, title="Turnstunde"), date(2026, 1, 5)), theo, function, 60)
    claim = services.submit(theo, turnen, JANUARY, users["trainer"], today=FEBRUARY)
    assert claim.total_amount == Decimal("15.00")
    assert rates.rate_in_use(rate)
    with pytest.raises(BillingError, match="nutzt diesen Satz"):
        rates.delete_rate(rate, users["club_head"])

    services.send_back(claim, users["turnen_head"], "Der Satz stimmt nicht.")
    assert not rates.rate_in_use(rate)
    rates.delete_rate(rate, users["club_head"])
    # Der Schnappschuss bleibt bis zum erneuten Einreichen.
    line = ClaimLine.objects.get(claim=claim)
    # Zurückgeben löst den Verweis auf die Teilnahme (Ruling R17), Löschen den auf den Satz.
    assert line.rate_ref is None and line.participation is None
    assert (line.rate, line.amount, line.minutes, line.event_title) == (
        Decimal("15.00"),
        Decimal("15.00"),
        60,
        "Turnstunde",
    )
    page = client_of(users["turnen_head"]).get(reverse("billing_claim", args=[claim.pk]))
    assert page.status_code == 200 and "15,00 €" in page.text

    replacement = add(theo, function, date(2026, 1, 5), "18.00", by=users["club_head"])
    claim = services.submit(theo, turnen, JANUARY, users["trainer"], today=FEBRUARY)
    assert claim.total_amount == Decimal("18.00")
    line = claim.lines.get()
    assert line.rate_ref == replacement and line.rate == Decimal("18.00") and line.amount == Decimal("18.00")
    assert line.participation == row
    assert rates.rate_in_use(replacement)


def test_event_with_returned_claim_lines_can_be_deleted(turnen, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    row = worked(held(event, month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, theo_user)
    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    trainers.unconfirm(row, theo_user)
    assert not event_services.has_registrations(event)
    event_services.delete_event(event, users["turnen_head"])
    assert not Event.objects.filter(pk=event.pk).exists()
    line = ClaimLine.objects.get(claim=claim)
    assert line.participation is None and line.minutes == 60
    # Seiten mit Zeilen ohne Teilnahme
    assert client_of(theo_user).get(reverse("billing_claim", args=[claim.pk])).status_code == 200
    assert client_of(theo_user).get(reverse("my_claims")).status_code == 200


def test_review_copes_with_line_without_participation(turnen, users):
    """Sicherheitsnetz: Die Prüfansicht gruppiert eine Zeile ohne Teilnahme nach dem Schnappschuss. Regulär haben nur
    Zeilen zurückgegebener Abrechnungen keine Teilnahme (Ruling R17), und die zeigt die Prüfansicht nicht."""
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen, title="Turnstunde"), month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, users["trainer"])
    ClaimLine.objects.filter(claim=claim).update(participation=None)
    [group] = review.review(turnen, month)
    assert group.occurrence is None and group.title == "Turnstunde" and len(group.lines) == 1
    url = reverse("billing_review", args=[str(turnen.pk), f"{month:%Y-%m}"])
    response = client_of(users["turnen_head"]).get(url)
    assert response.status_code == 200 and "Turnstunde" in response.text


def test_returned_claim_does_not_block_event_deletion_but_submitted_does(turnen, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    worked(held(event, month.replace(day=3)), theo, function, 60)
    services.submit(theo, turnen, month, theo_user)
    rows = Participation.objects.filter(occurrence__event=event)
    assert services.participations_referenced(rows)
    Claim.objects.update(status=ClaimStatus.RETURNED)
    assert not services.participations_referenced(rows)


# Fund 2 (Ruling R15): zurückgegebene Abrechnung zurückziehen


@pytest.fixture
def returned(turnen, users):
    """Theos zurückgegebene Abrechnung, deren einzige Bestätigung zurückgenommen ist: nichts mehr einzureichen."""
    theo_user = users["trainer"]
    theo = theo_user.person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    row = worked(held(event_of(turnen), month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, theo_user)
    services.send_back(claim, users["turnen_head"], "Der Termin hat nicht stattgefunden.")
    trainers.unconfirm(row, theo_user)
    return claim


def withdraw_url(claim):
    return reverse("billing_claim_withdraw", args=[claim.pk])


def test_withdraw_returned_claim(returned, users):
    client = client_of(users["trainer"])
    page = client.get(reverse("my_claims")).text
    assert withdraw_url(returned) in page and "Zurückziehen" in page
    # Ohne Bestätigung (ohne JavaScript): zurück mit offener Rückfrage
    response = client.post(withdraw_url(returned))
    assert response.status_code == 302 and response.url == f"{reverse('my_claims')}?zurueckziehen={returned.pk}"
    assert Claim.objects.filter(pk=returned.pk).exists()
    assert 'id="zurueckziehen-' in client.get(response.url).text
    response = client.post(withdraw_url(returned), {"confirmed": "1"}, follow=True)
    assert response.status_code == 200 and "zurückgezogen" in response.text
    assert not Claim.objects.filter(pk=returned.pk).exists()
    assert not ClaimLine.objects.exists()
    entry = AuditEntry.objects.get(action="claim_withdraw")
    assert entry.person_id == returned.person_id and entry.actor == users["trainer"]


def test_withdraw_by_representative(turnen, users, child):
    make_trainer(child, turnen)
    function = billable(turnen)
    add(child, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    row = worked(held(event_of(turnen), month.replace(day=3)), child, function, 60)
    claim = services.submit(child, turnen, month, users["parent"])
    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    trainers.unconfirm(row, users["parent"])
    services.withdraw(claim, users["parent"])
    assert not Claim.objects.filter(pk=claim.pk).exists()


def test_withdraw_rights(returned, users, athletics):
    assert client_of(users["turnen_head"]).post(withdraw_url(returned), {"confirmed": "1"}).status_code == 403
    assert client_of(users["athletics_member"]).post(withdraw_url(returned), {"confirmed": "1"}).status_code == 404
    assert client_of(users["turnen_admin"]).post(withdraw_url(returned), {"confirmed": "1"}).status_code == 404
    with pytest.raises(PermissionDenied):
        services.withdraw(returned, users["turnen_head"])
    assert Claim.objects.filter(pk=returned.pk).exists()
    assert client_of(users["trainer"]).get(withdraw_url(returned)).status_code == 405


def test_withdraw_only_when_returned_and_nothing_to_submit(turnen, users):
    theo_user = users["trainer"]
    theo = theo_user.person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen), month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, theo_user)
    with pytest.raises(BillingError, match="zurückgegeben"):
        services.withdraw(claim, theo_user)
    response = client_of(theo_user).post(withdraw_url(claim), {"confirmed": "1"}, follow=True)
    assert 'class="alert alert-soft alert-error"' in response.text
    services.approve(claim, users["turnen_head"])
    with pytest.raises(BillingError, match="zurückgegeben"):
        services.withdraw(claim, theo_user)
    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    # Noch bestätigte Stunden: einreichen statt zurückziehen
    with pytest.raises(BillingError, match="bestätigte Stunden"):
        services.withdraw(claim, theo_user)
    assert withdraw_url(claim) not in client_of(theo_user).get(reverse("my_claims")).text
    assert Claim.objects.filter(pk=claim.pk).exists()


# Fund 4: Abfragezahlen auf „Meine Abrechnung“ und im Abschnitt „Übungsleiter“


def test_lock_reasons_match_single_checks(turnen, athletics, users):
    theo = users["trainer"].person
    make_trainer(theo, athletics)
    function, other = billable(turnen), billable(athletics, name="Leichtathletik-Trainer")
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    add(theo, other, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    submitted = worked(held(event_of(turnen), month.replace(day=3)), theo, function, 60)
    services.submit(theo, turnen, month, users["trainer"])
    rows = [
        submitted,
        worked(held(event_of(turnen), month.replace(day=4)), theo, function, None),  # Monat gesperrt
        worked(held(event_of(athletics), month.replace(day=4)), theo, other, None),  # anderer Veranstalter
        Participation(occurrence=held(event_of(turnen), month.replace(day=5)), person=theo, function=function),
        Participation(occurrence=held(event_of(turnen), month.replace(day=6)), person=theo),
    ]
    expected = [locks.locked_reason(row) for row in rows]
    assert expected == [services.LOCKED, services.LOCKED, None, services.LOCKED, None]
    assert locks.locked_reasons(rows) == expected
    assert services.lock_reasons(rows) == expected


def _pending_page_queries(client) -> int:
    with CaptureQueriesContext(connection) as queries:
        assert client.get(reverse("my_claims")).status_code == 200
    return len(queries)


def test_my_claims_query_count(turnen, users):
    function = billable(turnen, name="Zähltrainer")
    event = event_of(turnen)
    month = last_month()
    counts = []
    for index, rows in enumerate((2, 20)):
        person = member(turnen, first=f"Zara{index}")
        make_trainer(person, turnen)
        add(person, function, date(2020, 1, 1), by=users["club_head"])
        for day in range(1, rows + 1):
            worked(held(event, month.replace(day=day), time(8 + index)), person, function, None)
        client = client_of(user_of(person))
        client.get(reverse("my_claims"))  # Sitzung und Caches vorab
        counts.append(_pending_page_queries(client))
    assert counts[0] == counts[1], counts


def test_my_claims_shows_locked_pending_row(turnen, users):
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen), month.replace(day=3)), theo, function, 60)
    services.submit(theo, turnen, month, users["trainer"])
    worked(held(event_of(turnen, title="Nachzügler"), month.replace(day=4)), theo, function, None)
    page = client_of(users["trainer"]).get(reverse("my_claims")).text
    assert "Nachzügler" in page and "gesperrt" in page


def test_trainer_section_query_count(turnen, users):
    counts = []
    for index, size in enumerate((2, 20)):
        own = trainer(turnen, first=f"Ina{index}")
        event = event_of(turnen, title=f"Kurs {index}")
        upcoming = occurrence(event, days=7 + index)
        for number in range(size):
            function = billable(turnen, name=f"Funktion {index}-{number}")
            add(own.person, function, date(2020, 1, 1), by=users["club_head"])
            person = member(turnen, first=f"Uli{index}-{number}")
            Participation.objects.create(occurrence=upcoming, person=person, function=function)
        upcoming = type(upcoming).objects.select_related("event__department").get(pk=upcoming.pk)
        trainers.section(own, upcoming)
        with CaptureQueriesContext(connection) as queries:
            result = trainers.section(own, upcoming)
        assert len(result.rows) == size and len(result.functions) == 0
        counts.append(len(queries))
    assert counts[0] == counts[1], counts


# Fund 5: Erzeugen eines Zeitplans prüft die Sätze gebündelt


def _generate_queries(turnen, users, weeks: int, index: int) -> tuple[int, int]:
    event = event_of(turnen, title=f"Kurs {index}")
    start = today() + timedelta(days=1)
    schedule = Schedule.objects.create(
        event=event,
        weekday=start.weekday(),
        start_time=time(18),
        end_time=time(19),
        valid_from=start,
        valid_until=start + timedelta(weeks=weeks),
    )
    function = billable(turnen, name=f"Trainer {index}")
    for number in range(3):
        person = trainer(turnen, first=f"Fix{index}-{number}").person
        add(person, function, date(2020, 1, 1), by=users["club_head"])
        ScheduleTrainer.objects.create(schedule=schedule, person=person, function=function)
    with CaptureQueriesContext(connection) as queries:
        created = schedules.generate(schedule)
    assert Participation.objects.filter(occurrence__schedule=schedule).count() == 3 * created
    return created, len(queries)


def test_schedule_generation_query_count(turnen, users):
    few, short = _generate_queries(turnen, users, 2, 0)
    many, long = _generate_queries(turnen, users, 52, 1)
    assert many > 40 > few
    assert long <= short + 5, (short, long)
    assert long <= 40, long


# Fix-Runde 2 (Ruling R17): Teilnahmen sperrender Abrechnungen bleiben geschützt, Zurückgeben löst den Verweis


@pytest.fixture
def approved(turnen, users):
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    row = worked(held(event_of(turnen, title="Turnstunde"), month.replace(day=3)), theo, function, 60)
    claim = services.submit(theo, turnen, month, users["trainer"])
    services.approve(claim, users["turnen_head"])
    return claim, row


def _admin_remove(model, obj, user):
    """``remove`` der technischen Verwaltung wie bei der Sammellöschung (Meldungen statt Fehler 500)."""
    from django.contrib import admin
    from django.contrib.messages.storage.fallback import FallbackStorage
    from django.test import RequestFactory

    request = RequestFactory().post("/")
    request.user = user
    request.session = {}
    request._messages = FallbackStorage(request)
    admin.site._registry[model].delete_queryset(request, model.objects.filter(pk=obj.pk))
    return [str(message) for message in request._messages]


def test_admin_cannot_delete_participation_or_occurrence_of_approved_claim(approved, users, client_for):
    from django.core.exceptions import ValidationError

    from portal.events import registration
    from portal.events.models import Occurrence

    claim, row = approved
    with pytest.raises(ValidationError, match="Abrechnung"):
        registration.delete_participation(row, users["club_admin"])
    found = _admin_remove(Participation, row, users["club_admin"])
    assert any("Abrechnung" in text for text in found), found
    found = _admin_remove(Occurrence, row.occurrence, users["club_admin"])
    assert any("Abrechnung" in text for text in found), found
    client = client_for("club_admin")
    response = client.post(reverse("admin:events_participation_delete", args=[row.pk]), {"post": "yes"})
    assert response.status_code < 500
    response = client.post(reverse("admin:events_occurrence_delete", args=[row.occurrence_id]), {"post": "yes"})
    assert response.status_code < 500
    assert Participation.objects.filter(pk=row.pk).exists()
    assert ClaimLine.objects.get(claim=claim).participation_id == row.pk
    # Sicherheitsnetz beim Löschen der Veranstaltung auch ohne angemeldeten Verweis
    from django.core.exceptions import ValidationError as Invalid

    saved = list(event_services._participation_references)
    event_services._participation_references.clear()
    try:
        Participation.objects.filter(pk=row.pk).update(confirmed_at=None)
        with pytest.raises(Invalid):
            event_services.delete_event(row.occurrence.event, users["turnen_head"])
    finally:
        event_services._participation_references.extend(saved)
    assert Participation.objects.filter(pk=row.pk).exists()


def test_send_back_releases_participation_and_allows_deletion(approved, users):
    from portal.events import registration
    from portal.events.models import Occurrence

    claim, row = approved
    services.send_back(claim, users["turnen_head"], "Termin war doppelt.")
    line = ClaimLine.objects.get(claim=claim)
    assert line.participation is None and (line.minutes, line.event_title) == (60, "Turnstunde")
    # Erneutes Einreichen setzt den Verweis wieder
    claim = services.submit(claim.person, claim.department, claim.month, users["trainer"])
    assert claim.lines.get().participation_id == row.pk
    services.send_back(claim, users["turnen_head"], "Doch löschen.")
    registration.delete_participation(row, users["club_admin"])
    assert not Participation.objects.filter(pk=row.pk).exists()
    assert ClaimLine.objects.filter(claim=claim).count() == 1
    other = held(event_of(claim.department), claim.month.replace(day=4))
    assert not _admin_remove(Occurrence, other, users["club_admin"])
