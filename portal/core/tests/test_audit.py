"""Änderungsprotokoll: schreiben, Unterschiede ermitteln, Person bzw. Benutzer vergessen."""

from __future__ import annotations

import pytest

from portal.accounts.tests.factories import make_user
from portal.core import audit
from portal.core.models import Area, AuditEntry
from portal.people.models import Person

pytestmark = pytest.mark.django_db


def test_log_stores_references_and_actor_name() -> None:
    actor = make_user("mia@example.org", password="x")
    entry = audit.log(Area.PEOPLE, "update", "Person geändert", actor=actor, person_id=7, user_id=3, changes={"a": 1})
    entry.refresh_from_db()
    assert (entry.person_id, entry.user_id, entry.area, entry.actor_id) == (7, 3, "people", actor.pk)
    assert entry.actor_name == "Mia Muster" and entry.changes == {"a": 1}


def test_log_without_actor_is_automatic() -> None:
    entry = audit.log(Area.CLUB, "cleanup", "Aufgeräumt", actor=None)
    assert entry.actor is None and entry.who == "automatisch"


def test_snapshot_and_diff_report_only_changed_fields() -> None:
    person = Person.objects.create(first_name="Mia", last_name="Muster")
    before = audit.snapshot(person, ["first_name", "last_name"])
    person.first_name = "Maja"
    after = audit.snapshot(person, ["first_name", "last_name"])
    labels = audit.labels_for(Person, ["first_name", "last_name"])
    assert audit.diff(before, after, labels) == {labels["first_name"]: ["Mia", "Maja"]}


def test_forget_person_deletes_only_their_entries() -> None:
    audit.log(Area.PEOPLE, "update", "A", actor=None, person_id=1)
    audit.log(Area.PEOPLE, "update", "B", actor=None, person_id=1)
    audit.log(Area.PEOPLE, "update", "C", actor=None, person_id=2)
    assert audit.forget_person(1) == 2
    assert list(AuditEntry.objects.values_list("summary", flat=True)) == ["C"]


def test_forget_user_anonymizes_actor_and_drops_entries_about_the_user() -> None:
    user = make_user("mia@example.org", password="x")
    audit.log(Area.ACCOUNTS, "login", "Hat gehandelt", actor=user, person_id=5)
    audit.log(Area.ACCOUNTS, "login", "Nur über den Benutzer", actor=None, user_id=user.pk)
    audit.forget_user(user.pk)
    remaining = AuditEntry.objects.get()
    assert remaining.summary == "Hat gehandelt"
    assert remaining.actor is None and remaining.actor_name == audit.DELETED_USER
