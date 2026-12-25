"""Technische Verwaltung: Ein geändertes Austrittsdatum läuft über ``people.services``."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people import services
from portal.people.models import ClubMembership, DepartmentMembership

pytestmark = pytest.mark.django_db


@pytest.fixture
def post(client_for):
    client = client_for("club_admin")

    def send(membership, *, left_on, **over):
        data = {"person": membership.person_id, "joined_on": membership.joined_on.isoformat(), "_save": "1"}
        if isinstance(membership, DepartmentMembership):
            data["department"] = membership.department_id
        else:
            data["member_number"] = membership.member_number or ""
        data["left_on"] = left_on.isoformat() if left_on else ""
        data.update(over)
        name = f"admin:people_{type(membership)._meta.model_name}_change"
        return client.post(reverse(name, args=[membership.pk]), data)

    return send


@pytest.fixture
def seen():
    saved = services.snapshot_membership_changes()
    calls: list[tuple] = []
    services.register_membership_change(
        lambda membership, old, new, by, *, kind: calls.append((kind, old, new, by.email))
    )
    yield calls
    services.restore_membership_changes(saved)


def _club(person):
    return ClubMembership.objects.get(person=person)


def test_club_leave_change_and_undo_use_services(users, post, seen):
    person = users["athletics_member"].person
    today = timezone.localdate()
    first, second = today + timedelta(days=10), today + timedelta(days=20)

    assert post(_club(person), left_on=first, member_number="77").status_code == 302
    assert (_club(person).left_on, _club(person).member_number) == (first, "77")
    assert DepartmentMembership.objects.get(person=person).left_on == first  # wie ``leave_club``
    assert post(_club(person), left_on=second).status_code == 302
    assert post(_club(person), left_on=None).status_code == 302

    assert _club(person).left_on is None
    by = "club-admin@example.org"
    assert seen == [("leave", None, first, by), ("change", first, second, by), ("undo", second, None, by)]
    actions = set(AuditEntry.objects.filter(person_id=person.pk).values_list("action", flat=True))
    assert {"club_leave", "club_left_on_change", "club_leave_undo"} <= actions


def test_department_leave_change_and_undo_use_services(users, post, seen, athletics):
    person = users["athletics_member"].person
    period = DepartmentMembership.objects.get(person=person, department=athletics)
    today = timezone.localdate()
    first, second = today + timedelta(days=10), today + timedelta(days=20)

    for day in (first, second, None):
        period.refresh_from_db()
        assert post(period, left_on=day).status_code == 302
        period.refresh_from_db()
        assert period.left_on == day

    assert [call[0] for call in seen] == ["leave", "change", "undo"]


def test_other_fields_without_left_on_stay_direct(users, post, seen):
    person = users["athletics_member"].person
    assert post(_club(person), left_on=None, member_number="12").status_code == 302
    assert _club(person).member_number == "12" and seen == []


def test_service_error_is_shown_and_nothing_saved(users, post, seen):
    person = users["athletics_member"].person
    past = date(2021, 12, 31)
    ClubMembership.objects.filter(person=person).update(left_on=past)

    response = post(_club(person), left_on=None, member_number="99")  # Rücknahme nur bis zum Austrittsdatum

    assert response.status_code == 302
    assert any("nur bis zum Austrittsdatum" in str(m) for m in get_messages(response.wsgi_request))
    assert (_club(person).left_on, _club(person).member_number) == (past, None)
    assert seen == []


def test_entry_after_old_leave_date_is_refused(users, post):
    person = users["athletics_member"].person
    ClubMembership.objects.filter(person=person).update(left_on=date(2021, 12, 31))
    membership = _club(person)

    response = post(membership, left_on=date(2030, 12, 31), joined_on="2023-01-01")

    assert response.status_code == 302
    assert any("nacheinander" in str(m) for m in get_messages(response.wsgi_request))
    assert _club(person).joined_on == date(2020, 1, 1)
