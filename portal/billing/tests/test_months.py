"""Offene Monate, Beträge, Frist und Freibetrag (Spec 5.2, 5.4)."""

from datetime import UTC, date, time, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.billing import services
from portal.billing.models import Claim, ClaimStatus
from portal.club.forms import ClubBillingForm
from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events.models import ParticipationStatus
from portal.events.tests.factories import event_of, function_of, today

from .conftest import add, billable, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db


def only(views):
    assert len(views) == 1
    return views[0]


def test_month_by_local_start(turnen, users):
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2025, 1, 1), by=users["club_head"])
    event = event_of(turnen, title="Silvester")
    late = held(event, date(2025, 12, 31), time(23, 30))
    early = held(event, date(2026, 1, 1), time(0, 30))
    # 00:30 Ortszeit am 1. Januar ist in UTC noch der 31. Dezember.
    assert early.starts_at.astimezone(UTC).date() == date(2025, 12, 31)
    assert services.month_of(late) == date(2025, 12, 1)
    assert services.month_of(early) == date(2026, 1, 1)
    worked(late, theo, function)
    worked(early, theo, function)
    views = services.months_for(theo)
    assert [(view.month, len(view.lines)) for view in views] == [(date(2026, 1, 1), 1), (date(2025, 12, 1), 1)]
    assert views[1].lines[0].event_title == "Silvester"


def test_open_month_from_confirmed_billable_only(turnen, users):
    theo = users["trainer"].person
    function, helper = billable(turnen), function_of(turnen, name="Betreuer")
    add(theo, function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    counted = worked(held(event, month.replace(day=2)), theo, function, 90)
    open_row = worked(held(event, month.replace(day=3)), theo, function, None)
    worked(held(event, month.replace(day=4)), theo, helper, 60)
    worked(held(event, month.replace(day=5)), theo, function, 60, status=ParticipationStatus.CANCELLED)
    worked(held(event, month.replace(day=6)), theo, function, 60, status=ParticipationStatus.PENDING)
    view = only(services.months_for(theo))
    assert [line.participation for line in view.lines] == [counted]
    assert view.unconfirmed == [open_row]
    assert view.total_minutes == 90 and view.total_amount == Decimal("22.50")
    assert view.claim is None and view.department == turnen and view.month == month
    assert not view.can_submit and "Bestätige zuerst" in view.reason


def test_rate_change_mid_month_two_overview_rows(turnen, users):
    theo = users["trainer"].person
    function = billable(turnen)
    month = last_month()
    add(theo, function, date(2020, 1, 1), "15.00", by=users["club_head"])
    add(theo, function, month.replace(day=15), "18.00", by=users["club_head"])
    event = event_of(turnen)
    worked(held(event, month.replace(day=14)), theo, function, 60)
    worked(held(event, month.replace(day=15)), theo, function, 60)
    worked(held(event, month.replace(day=20)), theo, function, 30)
    view = only(services.months_for(theo))
    assert [line.rate for line in view.lines] == [Decimal("15.00"), Decimal("18.00"), Decimal("18.00")]
    assert [(row.function_name, row.rate, row.minutes, row.amount) for row in view.overview] == [
        ("Trainer", Decimal("15.00"), 60, Decimal("15.00")),
        ("Trainer", Decimal("18.00"), 90, Decimal("27.00")),
    ]
    assert view.total_amount == Decimal("42.00") and view.can_submit


def test_amount_rounding_half_up(turnen, users):
    assert services.amount_for(50, Decimal("12.35")) == Decimal("10.29")
    assert services.amount_for(20, Decimal("10.00")) == Decimal("3.33")
    assert services.amount_for(1, Decimal("0.30")) == Decimal("0.01")  # 0,005 → 0,01
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), "12.35", by=users["club_head"])
    month = last_month()
    event = event_of(turnen)
    worked(held(event, month.replace(day=2)), theo, function, 50)
    worked(held(event, month.replace(day=3)), theo, function, 50)
    view = only(services.months_for(theo))
    # Summe der gerundeten Zeilen, nicht die gerundete Summe (20,58 statt 20,59)
    assert [line.amount for line in view.lines] == [Decimal("10.29"), Decimal("10.29")]
    assert view.total_amount == Decimal("20.58")


def test_months_per_organizer_newest_first(turnen, athletics, users):
    theo = users["trainer"].person
    make_trainer(theo, athletics)
    turnen_function, athletics_function = billable(turnen), billable(athletics, name="Trainer LA")
    add(theo, turnen_function, date(2020, 1, 1), by=users["club_head"])
    add(theo, athletics_function, date(2020, 1, 1), by=users["club_head"])
    month = last_month()
    earlier = (month - timedelta(days=1)).replace(day=1)
    worked(held(event_of(turnen), month.replace(day=2)), theo, turnen_function)
    worked(held(event_of(athletics), month.replace(day=3)), theo, athletics_function)
    worked(held(event_of(turnen), earlier.replace(day=3)), theo, turnen_function)
    views = services.months_for(theo)
    assert [(view.month, view.department) for view in views] == [
        (month, athletics),
        (month, turnen),
        (earlier, turnen),
    ]


def test_deadline_setting(db):
    club = Club.load()
    assert services.deadline(date(2027, 1, 1)) is None
    club.billing_deadline_day, club.billing_deadline_months = 5, 3
    club.save()
    assert services.deadline(date(2027, 1, 1)) == date(2027, 4, 5)
    assert services.deadline(date(2026, 11, 1)) == date(2027, 2, 5)
    assert services.deadline(date(2026, 12, 1)) == date(2027, 3, 5)

    assert ClubBillingForm({}, instance=club).is_valid()
    assert ClubBillingForm({"billing_deadline_day": "28", "billing_deadline_months": "12"}).is_valid()
    form = ClubBillingForm({"billing_deadline_day": "29", "billing_deadline_months": "3"})
    assert not form.is_valid() and "billing_deadline_day" in form.errors
    form = ClubBillingForm({"billing_deadline_day": "5", "billing_deadline_months": "13"})
    assert not form.is_valid() and "billing_deadline_months" in form.errors
    form = ClubBillingForm({"billing_deadline_day": "5"})
    assert not form.is_valid() and "Tag und Folgemonate" in str(form.non_field_errors())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3.000,00", Decimal("3000.00")),
        ("3.000", Decimal("3000.00")),
        ("3000,00", Decimal("3000.00")),
        ("1.234,5", Decimal("1234.50")),
        ("12,5", Decimal("12.50")),
        ("3000,00 €", Decimal("3000.00")),
    ],
)
def test_allowance_accepts_german_amounts(db, text, expected):
    form = ClubBillingForm({"tax_free_allowance": text})
    assert form.is_valid(), form.errors
    assert form.cleaned_data["tax_free_allowance"] == expected


def billing_data(**values):
    return {"abschnitt": "abrechnung", "billing_deadline_day": "", "billing_deadline_months": "", **values}


def test_deadline_saved_by_club_admin_with_audit(users, client_for):
    response = client_for("club_admin").post(
        reverse("club_settings"),
        billing_data(billing_deadline_day="5", billing_deadline_months="3", tax_free_allowance="3.000,00"),
    )
    assert response.status_code == 302
    club = Club.load()
    assert (club.billing_deadline_day, club.billing_deadline_months) == (5, 3)
    assert club.tax_free_allowance == Decimal("3000.00")
    entry = AuditEntry.objects.get(action="club_billing_settings")
    assert entry.area == "club" and entry.actor == users["club_admin"]


def test_club_head_edits_billing_settings_only(users, client_for):
    head = client_for("club_head")
    page = head.get(reverse("club_settings")).text
    assert "Frist und Freibetrag speichern" in page
    response = head.post(reverse("club_settings"), billing_data(billing_deadline_day="10", billing_deadline_months="2"))
    assert response.status_code == 302
    club = Club.load()
    assert (club.billing_deadline_day, club.billing_deadline_months) == (10, 2)
    assert AuditEntry.objects.filter(action="club_billing_settings", actor=users["club_head"]).exists()
    # Die übrigen Vereinseinstellungen bleiben beim Vereinsadministrator.
    assert head.post(reverse("club_settings"), {"name": "Anders", "short_name": "X"}).status_code == 403
    assert Club.load().name != "Anders"
    for name in ("turnen_head", "turnen_admin", "trainer"):
        assert client_for(name).post(reverse("club_settings"), billing_data()).status_code == 403
    # Ungültige Eingabe: Seite mit Fehler, nichts gespeichert
    response = head.post(reverse("club_settings"), billing_data(billing_deadline_day="29", billing_deadline_months="2"))
    assert response.status_code == 200 and Club.load().billing_deadline_day == 10


def claim(person, department, month, status, amount):
    return Claim.objects.create(
        person=person,
        department=department,
        month=month,
        status=status,
        submitted_at=timezone.now(),
        total_amount=Decimal(amount),
    )


def test_year_total_and_allowance_display(turnen, athletics, users, client_for):
    theo = users["trainer"].person
    year = today().year
    claim(theo, turnen, date(year, 1, 1), ClaimStatus.SUBMITTED, "100.00")
    claim(theo, athletics, date(year, 1, 1), ClaimStatus.APPROVED, "125.00")
    claim(theo, turnen, date(year, 2, 1), ClaimStatus.RETURNED, "50.00")
    claim(theo, turnen, date(year - 1, 12, 1), ClaimStatus.APPROVED, "999.00")
    assert services.year_total(theo, year) == Decimal("225.00")
    assert services.year_total(theo, year - 1) == Decimal("999.00")

    page = client_for("trainer").get(reverse("my_claims")).text
    assert "Bisher abgerechnet" not in page
    club = Club.load()
    club.tax_free_allowance = Decimal("3000.00")
    club.save()
    page = client_for("trainer").get(reverse("my_claims")).text
    assert "Bisher abgerechnet 225,00 € von 3.000,00 €" in page
