"""``changes.own_changes``: Was die Mitgliedschaft selbst über ``people.services`` ändert, gilt nicht als Änderung von
außen (``sync.on_membership_change``)."""

from __future__ import annotations

import pytest
from django.utils import timezone

from portal.membership import changes, mandates, resignation
from portal.people import services as people
from portal.people.models import DepartmentMembership

from .test_apply import _adult
from .test_decide import _decide, _public
from .test_resignation_views import _rule

pytestmark = pytest.mark.django_db


@pytest.fixture
def spy():
    """Aufrufe der Nachführung und ``is_own()`` bei jeder gemeldeten Änderung einer Mitgliedschaft."""
    calls: dict[str, list] = {"external": [], "own": []}
    saved = people.snapshot_membership_changes()

    def record(membership, old_left_on, new_left_on, by, *, kind):
        calls["own"].append(changes.is_own())

    people.register_membership_change(record)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mandates, "revive_ended_automatically", lambda *a, **k: calls["external"].append("revive"))
        patch.setattr(resignation, "follow_department_change", lambda *a, **k: calls["external"].append("follow"))
        yield calls
    people.restore_membership_changes(saved)


def test_own_changes_are_not_followed_up(users, athletics_member, athletics, spy):
    _rule()
    head = users["club_head"]
    member = _adult(athletics_member)
    by = users["athletics_member"]

    resignation.declare(member, athletics, by=by)
    found = resignation.declare(member, None, by=by)
    resignation.change_date(found, found.left_on.replace(year=found.left_on.year + 1), by=head)
    resignation.withdraw(found, by=head)

    assert spy["own"] and all(spy["own"])
    assert spy["external"] == []


def test_deciding_is_an_own_change(open_club, users, spy):
    _decide(_public(open_club), users["club_head"])
    assert spy["own"] and all(spy["own"])
    assert spy["external"] == []


def test_spy_sees_changes_from_outside(users, athletics_member, athletics, spy):
    membership = DepartmentMembership.objects.get(person=athletics_member, department=athletics)
    people.leave_department(membership, timezone.localdate(), users["club_head"])
    assert spy["own"] == [False] and spy["external"] == ["follow"]


def test_flag_is_reset_after_an_exception():
    with pytest.raises(RuntimeError), changes.own_changes():
        assert changes.is_own()
        raise RuntimeError
    assert not changes.is_own()

    @changes.own_changes()
    def failing():
        raise RuntimeError

    with pytest.raises(RuntimeError):
        failing()
    assert not changes.is_own()
