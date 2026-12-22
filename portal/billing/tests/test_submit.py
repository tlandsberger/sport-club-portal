"""Einreichen: Voraussetzungen, Schnappschuss, Vertreter, Frist, doppeltes Einreichen, Auskunft (Spec 5.2, 5.7)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from portal.billing import rates, services
from portal.billing.models import Claim, ClaimLine, ClaimStatus, SubmittedAs
from portal.billing.rates import BillingError
from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events import services as event_services
from portal.events.organizers import scope_of
from portal.events.tests.factories import event_of

from .conftest import add, billable, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(turnen, users):
    """Theo (Übungsleiter Turnen) mit Satz 15 € und einem bestätigten Einsatz (90 Minuten) im Vormonat."""
    theo = users["trainer"].person
    function = billable(turnen)
    rate = add(theo, function, date(2020, 1, 1), "15.00", by=users["club_head"])
    month = last_month()
    event = event_of(turnen, title="Turnstunde")
    row = worked(held(event, month.replace(day=3)), theo, function, 90)
    return {"theo": theo, "function": function, "rate": rate, "month": month, "event": event, "row": row}


def submit_url():
    return reverse("billing_claim_submit")


def post_data(person, department, month):
    return {"person": person.pk, "scope": scope_of(department), "monat": f"{month:%Y-%m}"}


def test_submit_snapshot_survives_changes(setup, turnen, users):
    theo, month = setup["theo"], setup["month"]
    claim = services.submit(theo, turnen, month, users["trainer"])
    assert claim.status == ClaimStatus.SUBMITTED and claim.month == month and claim.department == turnen
    assert claim.total_minutes == 90 and claim.total_amount == Decimal("22.50")
    assert claim.submitted_by == users["trainer"] and claim.submitted_as == SubmittedAs.SELF
    line = claim.lines.get()
    assert (line.event_title, line.function_name, line.minutes, line.rate, line.amount) == (
        "Turnstunde",
        "Trainer",
        90,
        Decimal("15.00"),
        Decimal("22.50"),
    )
    assert line.participation == setup["row"] and line.rate_ref == setup["rate"]
    assert line.starts_at == setup["row"].occurrence.starts_at

    add(theo, setup["function"], month.replace(day=1), "30.00", by=users["club_head"])
    setup["function"].name = "Cheftrainer"
    setup["function"].save()
    setup["event"].title = "Neuer Titel"
    setup["event"].save()
    line.refresh_from_db()
    assert (line.event_title, line.function_name, line.rate, line.amount) == (
        "Turnstunde",
        "Trainer",
        Decimal("15.00"),
        Decimal("22.50"),
    )
    view = services.months_for(theo)[0]
    assert view.claim == claim and view.total_amount == Decimal("22.50")
    assert [item.function_name for item in view.lines] == ["Trainer"]
    entry = AuditEntry.objects.get(action="claim_submit")
    assert entry.person_id == theo.pk and entry.actor == users["trainer"]
    # Ein genutzter Satz lässt sich nicht mehr löschen.
    assert rates.rate_in_use(setup["rate"])
    with pytest.raises(BillingError, match="nutzt diesen Satz"):
        rates.delete_rate(setup["rate"], users["club_head"])


def test_submit_requires_next_month(setup, turnen, users):
    month = setup["month"]
    with pytest.raises(BillingError, match=f"ab dem {(month + timedelta(days=32)).replace(day=1):%d.%m.%Y}"):
        services.submit(setup["theo"], turnen, month, users["trainer"], today=month.replace(day=28))
    assert not Claim.objects.exists()
    assert services.submit(
        setup["theo"], turnen, month, users["trainer"], today=(month + timedelta(days=32)).replace(day=1)
    )


def test_submit_requires_rates(turnen, users):
    theo = users["trainer"].person
    function = billable(turnen, name="Kampfrichter")
    month = last_month()
    occurrence = held(event_of(turnen), month.replace(day=4))
    worked(occurrence, theo, function, 60)  # ohne Satz (z. B. vor Etappe 3 eingetragen)
    with pytest.raises(BillingError) as problem:
        services.submit(theo, turnen, month, users["trainer"])
    assert f"„Kampfrichter“ am {month.replace(day=4):%d.%m.%Y}" in str(problem.value)
    assert "Stundensätze" in str(problem.value)
    assert not Claim.objects.exists()
    view = services.months_for(theo)[0]
    assert view.missing_rates == [f"„Kampfrichter“ am {month.replace(day=4):%d.%m.%Y}"]
    assert view.total_amount == Decimal("0.00") and not view.can_submit


def test_submit_requires_at_least_one_line(turnen, users):
    with pytest.raises(BillingError, match="keine Stunden bestätigt"):
        services.submit(users["trainer"].person, turnen, last_month(), users["trainer"])


def test_submit_requires_all_confirmed(setup, turnen, athletics, users):
    theo, month = setup["theo"], setup["month"]
    pending = worked(held(setup["event"], month.replace(day=5)), theo, setup["function"], None)
    # Unbestätigt bei einem anderen Veranstalter stört nicht.
    make_trainer(theo, athletics)
    worked(held(event_of(athletics), month.replace(day=6)), theo, billable(athletics, "LA"), None)
    with pytest.raises(BillingError, match="Bestätige zuerst"):
        services.submit(theo, turnen, month, users["trainer"])
    from portal.events import trainers

    trainers.confirm(pending, 60, users["trainer"])
    claim = services.submit(theo, turnen, month, users["trainer"])
    assert claim.total_minutes == 150 and claim.lines.count() == 2


def test_submit_by_representative_marks_it(turnen, users, child):
    make_trainer(child, turnen)
    function = billable(turnen)
    add(child, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen), month.replace(day=2)), child, function, 60)
    claim = services.submit(child, turnen, month, users["parent"])
    assert claim.submitted_as == SubmittedAs.REPRESENTATIVE
    assert claim.submitted_by == users["parent"] and claim.submitted_by_name == users["parent"].display_name
    entry = AuditEntry.objects.get(action="claim_submit")
    assert entry.person_id == child.pk and "als Vertreter" in entry.summary


def test_submit_by_others_forbidden(setup, turnen, users, client_for):
    theo, month = setup["theo"], setup["month"]
    for name in ("turnen_head", "club_head", "parent"):
        with pytest.raises(PermissionDenied):
            services.submit(theo, turnen, month, users[name])
    data = post_data(theo, turnen, month)
    assert client_for("turnen_head").post(submit_url(), data).status_code == 403
    assert client_for("club_head").post(submit_url(), data).status_code == 403
    assert client_for("athletics_member").post(submit_url(), data).status_code == 404
    assert client_for("parent").post(submit_url(), data).status_code == 404
    assert client_for("trainer").get(submit_url()).status_code == 405
    assert not Claim.objects.exists()
    response = client_for("trainer").post(submit_url(), data)
    assert response.status_code == 302 and response.url == reverse("my_claims")
    assert Claim.objects.get().submitted_by == users["trainer"]


def test_submit_view_rejects_bad_input(setup, turnen, client_for):
    client = client_for("trainer")
    data = post_data(setup["theo"], turnen, setup["month"])
    assert client.post(submit_url(), {**data, "monat": "kaputt"}).status_code == 404
    assert client.post(submit_url(), {**data, "scope": "999"}).status_code == 404
    assert client.post(submit_url(), {**data, "person": "x"}).status_code == 404


def test_submit_twice_one_claim(setup, turnen, users, client_for, monkeypatch):
    theo, month = setup["theo"], setup["month"]
    services.submit(theo, turnen, month, users["trainer"])
    with pytest.raises(BillingError, match=r"Die Abrechnung ist schon eingereicht\."):
        services.submit(theo, turnen, month, users["trainer"])
    response = client_for("trainer").post(submit_url(), post_data(theo, turnen, month), follow=True)
    assert response.status_code == 200
    assert "Die Abrechnung ist schon eingereicht." in response.text
    assert Claim.objects.count() == 1 and ClaimLine.objects.count() == 1

    # Gleichzeitig: Der zweite Versuch hat den Monat noch offen gesehen, die Datenbank lehnt die zweite Abrechnung ab.
    stale = services.month_view(theo, turnen, month)
    stale.claim = None
    stale.can_submit, stale.reason = True, ""
    monkeypatch.setattr(services, "month_view", lambda *args, **kwargs: stale)
    with pytest.raises(BillingError, match=r"Die Abrechnung ist schon eingereicht\."):
        services.submit(theo, turnen, month, users["trainer"])
    assert Claim.objects.count() == 1 and ClaimLine.objects.count() == 1


def test_resubmit_returned_replaces_lines(setup, turnen, users):
    theo, month = setup["theo"], setup["month"]
    claim = services.submit(theo, turnen, month, users["trainer"])
    Claim.objects.filter(pk=claim.pk).update(status=ClaimStatus.RETURNED, feedback="Bitte prüfen")
    from portal.events import trainers

    trainers.adjust_minutes(setup["row"], 60, users["trainer"])
    again = services.submit(theo, turnen, month, users["trainer"])
    assert again.pk == claim.pk and again.status == ClaimStatus.SUBMITTED
    assert again.total_minutes == 60 and again.total_amount == Decimal("15.00")
    assert [line.minutes for line in again.lines.all()] == [60]
    # Zwei Versuche zugleich: Der zweite findet sie nicht mehr zurückgegeben.
    with pytest.raises(BillingError, match="schon eingereicht"):
        services.submit(theo, turnen, month, users["trainer"])


def test_late_marked_on_first_submit_and_kept(setup, turnen, users):
    theo, month, function = setup["theo"], setup["month"], setup["function"]
    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 5, 1
    club.save()
    due = services.deadline(month)
    assert due == (month + timedelta(days=32)).replace(day=5)
    on_time = services.submit(theo, turnen, month, users["trainer"], today=due)
    assert not on_time.is_late
    Claim.objects.filter(pk=on_time.pk).update(status=ClaimStatus.RETURNED)
    again = services.submit(theo, turnen, month, users["trainer"], today=due + timedelta(days=30))
    assert not again.is_late

    earlier = (month - timedelta(days=1)).replace(day=1)
    worked(held(setup["event"], earlier.replace(day=3)), theo, function, 60)
    late = services.submit(
        theo, turnen, earlier, users["trainer"], today=services.deadline(earlier) + timedelta(days=1)
    )
    assert late.is_late
    Claim.objects.filter(pk=late.pk).update(status=ClaimStatus.RETURNED)
    assert services.submit(theo, turnen, earlier, users["trainer"]).is_late
    assert AuditEntry.objects.filter(action="claim_submit", person_id=theo.pk, summary__contains="verspätet").exists()


def test_export_person_lists_claims(setup, turnen, users):
    theo, month = setup["theo"], setup["month"]
    services.submit(theo, turnen, month, users["trainer"])
    exported = event_services.export_person(theo)["Abrechnungen"]
    assert len(exported) == 1
    entry = exported[0]
    assert entry["Monat"] == f"{month:%Y-%m}" and entry["Veranstalter"] == "Abteilung Turnen"
    assert entry["Status"] == "eingereicht" and entry["Minuten"] == 90 and entry["Betrag"] == "22.50"
    assert entry["Zeilen"][0]["Veranstaltung"] == "Turnstunde" and entry["Zeilen"][0]["Satz"] == "15.00"
    assert event_services.export_person(users["turnen_head"].person)["Abrechnungen"] == []


def test_submit_rechecks_lines_in_transaction(setup, turnen, users, monkeypatch):
    """Zwischen Berechnen und Schreiben zurückgenommene Stunden landen nicht im Schnappschuss."""
    theo, month = setup["theo"], setup["month"]
    stale = services.month_view(theo, turnen, month)
    assert stale.can_submit
    from portal.events import trainers

    trainers.unconfirm(setup["row"], users["trainer"])
    monkeypatch.setattr(services, "month_view", lambda *args, **kwargs: stale)
    with pytest.raises(BillingError, match="gerade geändert"):
        services.submit(theo, turnen, month, users["trainer"])
    assert not Claim.objects.exists() and not ClaimLine.objects.exists()
    assert not AuditEntry.objects.filter(action="claim_submit").exists()


def test_submit_view_404_for_leader_who_does_not_see_person(turnen, athletics, users, client_for):
    """Ein Leiter, der die Person nicht sieht, bekommt 404 statt 403."""
    lea = users["athletics_member"].person
    make_trainer(lea, athletics)
    data = post_data(lea, turnen, last_month())
    assert client_for("turnen_head").post(submit_url(), data).status_code == 404
    assert client_for("club_head").post(submit_url(), data).status_code == 403


def test_submit_for_deactivated_department(setup, turnen, client_for):
    turnen.is_active = False
    turnen.save()
    response = client_for("trainer").post(submit_url(), post_data(setup["theo"], turnen, setup["month"]))
    assert response.status_code == 302
    claim = Claim.objects.get()
    assert claim.department == turnen and claim.total_minutes == 90
    assert (
        client_for("trainer")
        .post(submit_url(), {**post_data(setup["theo"], turnen, setup["month"]), "scope": "999"})
        .status_code
        == 404
    )
