"""Stundensätze: gültiger Satz, Pflege nur durch Leiter, eigener Satz, Protokoll und Seite (Spec 5.1, 5.7)."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from portal.billing import rates
from portal.billing.models import HourlyRate
from portal.billing.rates import BillingError
from portal.billing.rights import can_edit_rate, can_manage_rates, rate_editors_exist
from portal.core.models import AuditEntry
from portal.events.organizers import scope_of
from portal.events.tests.factories import client_of, function_of, member, represent, user_of
from portal.people.models import RoleAssignment, RoleKind

from .conftest import add, billable, head_of, make_trainer

pytestmark = pytest.mark.django_db


def page(department):
    return reverse("billing_rates", args=[scope_of(department)])


def delete_url(department, rate):
    return reverse("billing_rate_delete", args=[scope_of(department), rate.pk])


def test_rate_for_latest_valid_from(turnen, users):
    theo = users["trainer"].person
    function = billable(turnen)
    first = add(theo, function, date(2026, 1, 1), "15.00", users["club_head"])
    second = add(theo, function, date(2026, 3, 15), "18.00", users["club_head"])
    assert rates.rate_for(theo.pk, function.pk, date(2026, 3, 14)).amount == Decimal("15.00")
    assert rates.rate_for(theo.pk, function.pk, date(2026, 3, 15)).amount == Decimal("18.00")
    assert rates.rate_for(theo.pk, function.pk, date(2025, 12, 31)) is None
    assert rates.rates_for([theo.pk], [function.pk], date(2026, 3, 14)) == {(theo.pk, function.pk): [first]}
    assert rates.rates_for([theo.pk], [function.pk], date(2026, 12, 31)) == {(theo.pk, function.pk): [second, first]}
    assert rates.rates_for([theo.pk], [function.pk], date(2025, 12, 31)) == {}


def test_rate_only_for_billable_function(turnen, users):
    helper = function_of(turnen, name="Betreuer")
    with pytest.raises(BillingError, match="abrechnungsrelevante"):
        add(users["trainer"].person, helper, by=users["club_head"])
    assert not HourlyRate.objects.exists()


@pytest.mark.parametrize("amount", ["0", "-1.00", "1.005", "100000.00"])
def test_amount_must_be_positive(turnen, users, amount):
    with pytest.raises(BillingError):
        add(users["trainer"].person, billable(turnen), amount=amount, by=users["club_head"])
    assert not HourlyRate.objects.exists()


def test_duplicate_valid_from_rejected(turnen, users):
    theo, function = users["trainer"].person, billable(turnen)
    add(theo, function, by=users["club_head"])
    with pytest.raises(BillingError, match="schon einen Satz"):
        add(theo, function, amount="20.00", by=users["club_head"])


def test_only_leaders_manage_rates(turnen, athletics, users):
    turnen_head, club_head = users["turnen_head"], users["club_head"]
    athletics_admin = member(athletics, first="Anja")
    RoleAssignment.objects.create(person=athletics_admin, kind=RoleKind.DEPARTMENT_ADMIN, department=athletics)
    athletics_admin_user = user_of(athletics_admin)

    assert can_manage_rates(turnen_head, turnen)
    assert not can_manage_rates(turnen_head, athletics)
    assert not can_manage_rates(turnen_head, None)
    assert all(can_manage_rates(club_head, organizer) for organizer in (turnen, athletics, None))
    for name in ("turnen_admin", "club_admin", "trainer", "parent"):
        assert not any(can_manage_rates(users[name], organizer) for organizer in (turnen, athletics, None))
    assert not can_manage_rates(athletics_admin_user, athletics)

    theo, function = users["trainer"].person, billable(turnen)
    for name in ("turnen_admin", "club_admin"):
        with pytest.raises(PermissionDenied):
            add(theo, function, by=users[name])
    assert not HourlyRate.objects.exists()

    assert client_of(turnen_head).get(page(turnen)).status_code == 200
    assert client_of(club_head).get(page(None)).status_code == 200
    assert client_of(athletics_admin_user).get(page(turnen)).status_code == 404
    assert client_of(users["trainer"]).get(page(turnen)).status_code == 404
    assert client_of(turnen_head).get(page(athletics)).status_code == 404
    assert client_of(users["turnen_admin"]).get(page(turnen)).status_code == 403
    # ohne Amt in Turnen: eine Weiterleitung in den Verein später
    assert client_of(users["club_admin"]).get(page(turnen), follow=True).status_code == 403
    assert client_of(users["club_admin"]).get(page(None)).status_code == 403
    data = {"person": theo.pk, "function": function.pk, "valid_from": "2026-01-01", "amount": "15.00"}
    assert client_of(users["turnen_admin"]).post(page(turnen), data).status_code == 403
    assert not HourlyRate.objects.exists()


def test_own_rate_needs_self_approval(turnen, users):
    head = users["turnen_head"]
    own = head.person
    make_trainer(own, turnen)
    function = billable(turnen)
    assert not can_edit_rate(head, turnen, own)
    with pytest.raises(PermissionDenied):
        add(own, function, by=head)

    RoleAssignment.objects.filter(person=own, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert can_edit_rate(head, turnen, own)
    rate = add(own, function, by=head)
    entry = AuditEntry.objects.get(action="rate_add")
    assert entry.person_id == own.pk and "eigener Satz" in entry.summary
    assert rate.created_by == head

    club_head = users["club_head"]
    make_trainer(club_head.person, turnen)
    make_trainer(club_head.person, None)
    assert not can_edit_rate(club_head, turnen, club_head.person)
    assert not can_edit_rate(club_head, None, club_head.person)
    with pytest.raises(PermissionDenied):
        add(club_head.person, function, by=club_head)
    # Für andere bleibt es beim normalen Vermerk.
    add(users["trainer"].person, function, by=head)
    assert "eigener Satz" not in AuditEntry.objects.filter(action="rate_add").latest("pk").summary


def test_rate_for_represented_person_needs_self_approval(turnen, users):
    head = users["turnen_head"]
    youth = member(turnen, first="Jana")
    make_trainer(youth, turnen)
    user_of(youth)
    represent(head.person, youth)
    function = billable(turnen)
    assert not can_edit_rate(head, turnen, youth)
    with pytest.raises(PermissionDenied):
        add(youth, function, by=head)
    assert can_edit_rate(head_of(turnen, first="Nina"), turnen, youth)
    assert can_edit_rate(users["club_head"], turnen, youth)

    RoleAssignment.objects.filter(person=head.person, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert can_edit_rate(head, turnen, youth)
    add(youth, function, by=head)
    entry = AuditEntry.objects.get(action="rate_add")
    assert entry.person_id == youth.pk and "eigener Satz" in entry.summary


def test_rate_page_hint_when_nobody_can_edit(turnen, users):
    # Ohne Vereinsleiter: Der einzige Abteilungsleiter ist selbst Übungsleiter und darf nichts Eigenes.
    users["club_head"].person.role_assignments.all().delete()
    head = users["turnen_head"]
    make_trainer(head.person, turnen)
    billable(turnen)
    assert not rate_editors_exist(turnen, head.person)
    assert rate_editors_exist(turnen, users["trainer"].person)
    response = client_of(head).get(page(turnen))
    assert response.status_code == 200
    hints = response.context["rows"]
    assert [row.person for row in hints if row.nobody_can_edit] == [head.person]
    assert "Niemand darf die Stundensätze von" in response.content.decode()

    RoleAssignment.objects.filter(person=head.person, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert rate_editors_exist(turnen, head.person)


def test_rate_change_audited_with_person_id(turnen, users):
    theo, function = users["trainer"].person, billable(turnen)
    head = users["turnen_head"]
    client = client_of(head)
    data = {"person": theo.pk, "function": function.pk, "valid_from": "2026-03-01", "amount": "15,50"}
    response = client.post(page(turnen), data)
    assert response.status_code == 302
    rate = HourlyRate.objects.get()
    assert (rate.person, rate.function, rate.valid_from, rate.amount) == (
        theo,
        function,
        date(2026, 3, 1),
        Decimal("15.50"),
    )
    added = AuditEntry.objects.get(action="rate_add")
    assert added.area == "billing" and added.person_id == theo.pk
    assert added.changes["Betrag"] == [None, "15.50"]
    assert added.changes["Gültig ab"] == [None, "01.03.2026"]

    response = client.post(delete_url(turnen, rate), {"confirmed": "1"})
    assert response.status_code == 302
    assert not HourlyRate.objects.exists()
    deleted = AuditEntry.objects.get(action="rate_delete")
    assert deleted.person_id == theo.pk and deleted.changes["Betrag"] == ["15.50", None]


def test_rate_page_lists_current_future_and_history(turnen, users):
    from datetime import timedelta

    from django.utils import timezone

    today = timezone.localdate()
    theo, function = users["trainer"].person, billable(turnen)
    old = add(theo, function, today - timedelta(days=60), "12.00", users["club_head"])
    current = add(theo, function, today - timedelta(days=10), "15.00", users["club_head"])
    future = add(theo, function, today + timedelta(days=10), "18.00", users["club_head"])
    response = client_of(users["turnen_head"]).get(page(turnen))
    [row] = [row for row in response.context["rows"] if row.person == theo]
    [entry] = row.functions
    assert (entry.current, entry.future, entry.history) == (current, future, [future, current, old])
    assert row.can_edit


def test_delete_needs_right_and_confirmation(turnen, athletics, users):
    theo, function = users["trainer"].person, billable(turnen)
    rate = add(theo, function, by=users["club_head"])
    other_head = head_of(athletics, first="Lukas")
    # Satz eines anderen Veranstalters: über die eigene Seite nicht erreichbar.
    assert client_of(other_head).post(delete_url(athletics, rate), {"confirmed": "1"}).status_code == 404
    with pytest.raises(PermissionDenied):
        rates.delete_rate(rate, other_head)
    response = client_of(users["turnen_head"]).post(delete_url(turnen, rate))
    assert response.status_code == 302 and response.url.endswith(f"?loeschen={rate.pk}")
    assert HourlyRate.objects.filter(pk=rate.pk).exists()
    assert client_of(users["turnen_admin"]).post(delete_url(turnen, rate), {"confirmed": "1"}).status_code == 403
    assert HourlyRate.objects.filter(pk=rate.pk).exists()
    assert not rates.rate_in_use(rate)


def test_rates_only_for_trainers_of_the_organizer(turnen, athletics, users):
    stranger = member(athletics, first="Sven")
    user_of(stranger)
    with pytest.raises(BillingError, match="Übungsleiter"):
        add(stranger, billable(turnen), by=users["club_head"])


def test_menu_item_for_leaders_only(turnen, athletics, users):
    start = reverse("billing_rates_start")
    for name, department in (("turnen_head", turnen), ("club_head", None)):
        claims = reverse("billing_claims", args=["verein" if department is None else department.pk])
        assert f'href="{page(department)}"' in client_of(users[name]).get(claims).text
    for name in ("turnen_admin", "club_admin", "trainer"):
        for scope in (turnen.pk, "verein"):
            url = reverse("billing_claims", args=[scope])
            assert client_of(users[name]).get(url, follow=True).status_code == 404
        assert client_of(users[name]).get(start).status_code == 404
    assert client_of(users["turnen_head"]).get(start).url == page(turnen)
    assert client_of(users["club_head"]).get(start).url == page(None)
    response = client_of(users["club_head"]).get(page(turnen), follow=True)
    # Filter „Abteilung“ im Verein statt eines Wechslers; die Abteilung ist gewählt
    assert response.redirect_chain[-1][0] == f"{page(None)}?abteilung={turnen.pk}"
    assert f'<option value="{turnen.pk}" selected>' in response.text
    assert f'<option value="{athletics.pk}">' in response.text


def test_rate_page_has_bounded_queries(turnen, users, django_assert_max_num_queries):
    """Feste Zahl Abfragen, unabhängig von der Zahl der Übungsleiter (keine Abfrage je Person)."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    function = billable(turnen)
    billable(turnen, name="Co-Trainer")
    client = client_of(users["turnen_head"])

    def trainers(count, start):
        for index in range(start, start + count):
            person = member(turnen, first=f"Ute{index}")
            make_trainer(person, turnen)
            if index % 2:
                represent(users["parent"].person, person)
            add(person, function, by=users["club_head"])

    trainers(2, 0)
    client.get(page(turnen))  # Sitzung und Caches warm
    with CaptureQueriesContext(connection) as few:
        client.get(page(turnen))
    trainers(18, 2)
    with django_assert_max_num_queries(len(few.captured_queries)):
        response = client.get(page(turnen))
    assert response.status_code == 200 and len(response.context["rows"]) == 21
    assert len(few.captured_queries) <= 46


def test_former_billable_function_with_rates_still_listed(turnen, users):
    theo, function = users["trainer"].person, billable(turnen)
    rate = add(theo, function, by=users["club_head"])
    function.is_billable = False
    function.save()
    assert function in rates.billable_functions(turnen)
    response = client_of(users["turnen_head"]).get(page(turnen))
    [row] = [row for row in response.context["rows"] if row.person == theo]
    assert [entry.function for entry in row.functions] == [function]
    text = response.content.decode()
    assert "nicht mehr abrechnungsrelevant" in text
    assert reverse("billing_rate_delete", args=[scope_of(turnen), rate.pk]) in text
    # Neue Sätze dafür bietet das Formular nicht an.
    assert function not in response.context["form"].fields["function"].queryset


def test_delete_dialog_title(turnen, users):
    theo, function = users["trainer"].person, billable(turnen)
    rate = add(theo, function, date(2026, 3, 1), by=users["club_head"])
    response = client_of(users["turnen_head"]).get(f"{page(turnen)}?loeschen={rate.pk}")
    text = response.content.decode()
    assert "Stundensatz vom 01.03.2026 löschen?" in text
    assert "Stundensatz „" not in text


def test_club_head_maintains_rates_of_deactivated_department(turnen, users):
    function = billable(turnen)
    trainer = users["trainer"].person
    add(trainer, function, by=users["club_head"])
    turnen.is_active = False
    turnen.save(update_fields=["is_active"])
    url = reverse("billing_rates", args=[scope_of(turnen)])
    client = client_of(users["club_head"])
    assert client.get(url, follow=True).status_code == 200
    data = {"person": trainer.pk, "function": function.pk, "valid_from": "2026-06-01", "amount": "17,00"}
    assert client.post(url, data).status_code == 302
    assert HourlyRate.objects.filter(person=trainer, valid_from=date(2026, 6, 1), amount=Decimal("17.00")).exists()
    for name in ("turnen_head", "turnen_admin"):
        assert client_of(users[name]).get(url).status_code == 404
        assert client_of(users[name]).post(url, data).status_code == 404


def test_leader_pages_link_the_billing_help(turnen, users):
    client = client_of(users["turnen_head"])
    scope = scope_of(turnen)
    for url in (
        reverse("billing_rates", args=[scope]),
        reverse("billing_claims", args=[scope]),
        reverse("billing_review", args=[scope, "2026-01"]),
    ):
        assert reverse("help_chapter", args=["abrechnung"]) in client.get(url).content.decode(), url
