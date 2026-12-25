"""Seiten zum Austritt: „Ich“ → „Mitgliedschaft“ und „Verein“ → „Mitgliedschaft“ → „Austritte“, „Zu tun“ und
Menü."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.core import areas, todo
from portal.membership import resignation
from portal.membership import rights as membership_rights
from portal.membership.models import NoticePeriod, NoticeRule, Resignation
from portal.people.models import ClubMembership, DepartmentMembership

pytestmark = pytest.mark.django_db

# Feste Tage in der Zukunft, relativ zu heute (Austritte lassen sich nur bis zum Austrittsdatum zurücknehmen).
Y = timezone.localdate().year + 4

ADULT = date(1990, 4, 1)


def _rule(text: str = "Kündigung bis drei Monate vor Quartalsende.") -> NoticeRule:
    return NoticeRule.objects.create(department=None, months=3, period=NoticePeriod.QUARTER, text=text)


def _adult(person):
    person.birth_date = ADULT
    person.save()
    return person


def _resign_url(person, department=None) -> str:
    if department is None:
        return reverse("my_membership_resign", args=[person.pk])
    return reverse("my_membership_resign_department", args=[person.pk, department.pk])


def test_my_membership_lists_own_and_family(users, client_for, child):
    _rule()
    parent = client_for("parent").get(reverse("my_membership"))
    assert parent.status_code == 200
    assert child.display_name in parent.text and "Turnen" in parent.text
    assert _resign_url(child) in parent.text
    member = client_for("athletics_member").get(reverse("my_membership"))
    assert "Leichtathletik" in member.text
    assert child.display_name not in member.text


def test_resign_page_shows_preview_and_hint(users, client_for, child):
    _rule()
    page = client_for("parent").get(_resign_url(child))
    assert page.status_code == 200
    expected = resignation.leave_date(None, timezone.localdate())
    assert expected.strftime("%d.%m.%Y") in page.text
    assert "Kündigung bis drei Monate vor Quartalsende." in page.text
    assert "Turnen" in page.text  # endet mit


def test_minor_cannot_declare_self(users, client_for, child):
    from django.test import Client

    from portal.accounts.tests.factories import make_user

    _rule()
    client = Client()
    client.force_login(make_user("kim@example.org", person=child))
    assert client.get(reverse("my_membership")).status_code == 200
    assert _resign_url(child) not in client.get(reverse("my_membership")).text
    assert client.get(_resign_url(child)).status_code == 403
    assert client.post(_resign_url(child)).status_code == 403
    assert ClubMembership.objects.get(person=child).left_on is None
    response = client_for("parent").post(_resign_url(child))
    assert response.status_code == 302 and response.url == reverse("my_membership")
    assert ClubMembership.objects.get(person=child).left_on is not None


def test_adult_declares_department(users, client_for, athletics):
    _rule()
    member = _adult(users["athletics_member"].person)
    client = client_for("athletics_member")
    response = client.post(_resign_url(member, athletics), follow=True)
    assert "Austritt erklärt" in response.text
    assert DepartmentMembership.objects.get(person=member).left_on is not None
    again = client.post(_resign_url(member, athletics), follow=True)
    assert "Der Austritt ist bereits erklärt." in again.text
    assert Resignation.objects.count() == 1


def test_foreign_person_404(users, client_for, child, athletics):
    _rule()
    member = users["athletics_member"].person
    for name in ("athletics_member", "trainer", "club_admin", "club_head"):
        assert client_for(name).get(_resign_url(child)).status_code == 404, name
    assert client_for("parent").get(_resign_url(member)).status_code == 404
    assert client_for("parent").get(_resign_url(child, athletics)).status_code == 404


def test_without_rules_no_declaration(users, client_for, child):
    page = client_for("parent").get(_resign_url(child))
    assert page.status_code == 200
    assert resignation.NO_RULE in page.text
    response = client_for("parent").post(_resign_url(child), follow=True)
    assert resignation.NO_RULE in response.text
    assert ClubMembership.objects.get(person=child).left_on is None


def _declared(users, child):
    _rule()
    return resignation.declare(child, None, by=users["parent"])


def test_admin_sees_not_acts(users, client_for, child):
    found = _declared(users, child)
    page = client_for("club_admin").get(reverse("membership_resignations"))
    assert page.status_code == 200 and child.display_name in page.text
    assert reverse("membership_resignation_withdraw", args=[found.pk]) not in page.text
    assert reverse("membership_resignation_new") not in page.text
    posts = [
        (reverse("membership_resignation_acknowledge", args=[found.pk]), {}),
        (reverse("membership_resignation_withdraw", args=[found.pk]), {}),
        (reverse("membership_resignation_date", args=[found.pk]), {"left_on": f"{Y + 1}-03-31"}),
        (reverse("membership_resignation_new"), {"person": child.pk, "department": "", "received_on": f"{Y}-01-15"}),
    ]
    for url, data in posts:
        assert client_for("club_admin").post(url, data).status_code == 403, url
        assert client_for("turnen_head").post(url, data).status_code == 404, url
        assert client_for("parent").post(url, data).status_code == 404, url
    assert client_for("club_admin").get(reverse("membership_resignation_new")).status_code == 403
    assert client_for("club_admin").get(reverse("membership_resignation_date", args=[found.pk])).status_code == 403
    found.refresh_from_db()
    assert found.acknowledged_at is None and not found.is_withdrawn
    assert Resignation.objects.count() == 1


def test_head_acknowledges_changes_withdraws(users, client_for, child):
    found = _declared(users, child)
    head = client_for("club_head")
    page = head.get(reverse("membership_resignations"))
    assert reverse("membership_resignation_withdraw", args=[found.pk]) in page.text
    assert reverse("membership_resignation_new") in page.text
    assert head.post(reverse("membership_resignation_acknowledge", args=[found.pk])).status_code == 302
    found.refresh_from_db()
    assert found.acknowledged_at is not None
    new_date = found.left_on + timedelta(days=92)
    assert head.get(reverse("membership_resignation_date", args=[found.pk])).status_code == 200
    response = head.post(reverse("membership_resignation_date", args=[found.pk]), {"left_on": new_date.isoformat()})
    assert response.status_code == 302
    assert ClubMembership.objects.get(person=child).left_on == new_date
    bad = head.post(reverse("membership_resignation_date", args=[found.pk]), {"left_on": "2001-01-01"})
    assert bad.status_code == 200 and "vor dem Eintritt" in bad.text
    head.post(reverse("membership_resignation_withdraw", args=[found.pk]))
    found.refresh_from_db()
    assert found.is_withdrawn and ClubMembership.objects.get(person=child).left_on is None


def test_head_enters_resignation(users, client_for, child, turnen):
    _rule()
    head = client_for("club_head")
    assert head.get(reverse("membership_resignation_new")).status_code == 200
    data = {"person": child.pk, "department": turnen.pk, "received_on": f"{Y}-01-15"}
    response = head.post(reverse("membership_resignation_new"), data)
    assert response.status_code == 302
    found = Resignation.objects.get()
    assert found.by_head and found.received_on == date(Y, 1, 15) and found.left_on == date(Y, 6, 30)
    assert found.department == turnen
    again = head.post(reverse("membership_resignation_new"), data)
    assert again.status_code == 200 and "Der Austritt ist bereits erklärt." in again.text


def test_todo_resignations_to_acknowledge(users, child, athletics):
    _rule()
    member = _adult(users["athletics_member"].person)
    resignation.declare(child, None, by=users["parent"])

    def texts(name):
        user = User.objects.get(pk=users[name].pk)
        return [item.text for item in todo.collect(user)]

    assert "Austritt zur Kenntnis nehmen" in texts("club_head")
    resignation.declare(member, athletics, by=users["athletics_member"])
    assert "2 Austritte zur Kenntnis nehmen" in texts("club_head")
    for name in ("club_admin", "turnen_head", "parent"):
        assert not any("Austritt" in text for text in texts(name)), name
    head = User.objects.get(pk=users["club_head"].pk)
    entry = next(item for item in todo.collect(head) if "Austritte" in item.text)
    assert entry.url == reverse("membership_resignations") and entry.area_scope == "verein"
    for found in Resignation.objects.all():
        resignation.acknowledge(found, by=users["club_head"])
    assert not any("Austritt" in text for text in texts("club_head"))


def test_todo_query_count_fixed(users, child, athletics, turnen):
    _rule()
    resignation.declare(child, None, by=users["parent"])

    def count() -> int:
        head = User.objects.get(pk=users["club_head"].pk)
        with CaptureQueriesContext(connection) as queries:
            todo.collect(head)
        return len(queries)

    small = count()
    member = _adult(users["athletics_member"].person)
    resignation.declare(member, None, by=users["athletics_member"])
    assert count() == small


def test_resignations_page_query_count_fixed(users, client_for, child):
    _rule()
    resignation.declare(child, None, by=users["parent"])
    head = client_for("club_head")
    head.get(reverse("membership_resignations"))  # Sitzung und Zwischenspeicher
    with CaptureQueriesContext(connection) as small:
        head.get(reverse("membership_resignations"))
    member = _adult(users["athletics_member"].person)
    resignation.declare(member, None, by=users["athletics_member"])
    with CaptureQueriesContext(connection) as large:
        head.get(reverse("membership_resignations"))
    assert len(large) == len(small)


def test_personal_menu_item(users, child):
    def personal(name):
        user = User.objects.get(pk=users[name].pk)
        return [item.label for item in areas.menu(areas.PERSONAL, user)]

    assert "Mitgliedschaft" in personal("parent")  # vertretenes Kind
    assert "Mitgliedschaft" in personal("athletics_member")
    assert "Mitgliedschaft" not in personal("club_head")  # ohne Vereinsmitgliedschaft
    for name in users:
        user = User.objects.get(pk=users[name].pk)
        assert ("Mitgliedschaft" in personal(name)) == membership_rights.has_membership_page(user), name


def test_my_membership_without_membership_404(users, client_for):
    assert client_for("club_head").get(reverse("my_membership")).status_code == 404


def test_resignations_page_404_outside_club(users, client_for):
    for name in ("turnen_head", "turnen_admin", "parent", "athletics_member"):
        assert client_for(name).get(reverse("membership_resignations")).status_code == 404, name


def test_resign_page_lists_only_departments_ending_with_club(users, client_for, athletics, turnen):
    """Abteilungen, die schon früher enden, stehen nicht unter „enden zum selben Datum“."""
    _rule()
    NoticeRule.objects.create(department=athletics, months=0, period=NoticePeriod.MONTH)
    member = _adult(users["athletics_member"].person)
    DepartmentMembership.objects.create(person=member, department=turnen, joined_on=date(2020, 1, 1))
    resignation.declare(member, athletics, by=users["athletics_member"])
    page = client_for("athletics_member").get(_resign_url(member))
    ending = page.context["ending"]
    assert [department.name for department in ending] == ["Turnen"]


def test_department_ending_with_club_can_still_be_declared(users, client_for, athletics):
    _rule()
    member = _adult(users["athletics_member"].person)
    resignation.declare(member, None, by=users["athletics_member"])
    page = client_for("athletics_member").get(reverse("my_membership"))
    assert _resign_url(member, athletics) in page.text
    assert "endet mit dem Verein" in page.text
    resignation.declare(member, athletics, by=users["athletics_member"])
    page = client_for("athletics_member").get(reverse("my_membership"))
    assert _resign_url(member, athletics) not in page.text


def test_head_entry_not_in_todo(users, client_for, child):
    _rule()
    client_for("club_head").post(
        reverse("membership_resignation_new"),
        {"person": child.pk, "department": "", "received_on": timezone.localdate().isoformat()},
    )
    assert Resignation.objects.get().acknowledged_at is not None
    head = User.objects.get(pk=users["club_head"].pk)
    assert not any("Austritt" in item.text for item in todo.collect(head))
