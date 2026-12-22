"""Stand je Person und Vorlage: Gerüst; die Stände der Antworten melden Erklärungen und Nachweise an."""

from __future__ import annotations

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from portal.compliance import catalog, status
from portal.compliance.models import Audience, Cycle, Kind
from portal.events.tests import factories as f
from portal.people.models import RoleKind

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _no_answer_sources(_answer_sources):
    """Ohne die angemeldeten Antwortarten; ``_answer_sources`` stellt sie danach wieder her."""
    status.restore_answers({})


def template(department=None, name="Ehrenkodex", kind=Kind.DECLARATION, version=True, active=True):
    data = {"kind": kind, "name": name, "audience": [Audience.TRAINERS], "is_active": active}
    if kind == Kind.DECLARATION:
        data["cycle"] = Cycle.ONCE
    made = catalog.create_template(department, data, None)
    if version:
        catalog.add_version(made, "Text", True, None)
    return made


def trainer(department):
    person = f.member(department)
    f.role(person, RoleKind.TRAINER, department)
    return person


def test_open_without_answers(turnen, athletics):
    club = template()
    own = template(turnen, "Regeln")
    template(athletics, "Fremd")
    template(turnen, "Ohne Version", version=False)
    template(turnen, "Inaktiv", active=False)
    person = trainer(turnen)
    entries = status.for_person(person)
    assert {(entry.template, entry.state) for entry in entries} == {
        (club, status.State.OPEN),
        (own, status.State.OPEN),
    }
    assert all(entry.person == person and entry.answer is None and entry.valid_until is None for entry in entries)


def test_not_asked_without_trainer(turnen):
    made = template()
    person = f.member(turnen)
    assert status.for_person(person) == []
    assert status.for_template(made) == []


def test_nothing_demanded_by_inactive_or_empty_template(turnen):
    trainer(turnen)
    assert status.for_template(template(name="Ohne Version", version=False)) == []
    assert status.for_template(template(name="Inaktiv", active=False)) == []
    own = template(turnen, "Regeln")
    turnen.is_active = False
    turnen.save()
    own.refresh_from_db()
    assert status.for_template(own) == []


def test_registered_answers(turnen):
    declaration = template()
    proof = template(name="Kurs", kind=Kind.PROOF)
    person, other = trainer(turnen), trainer(turnen)
    calls = []

    def answers(templates, person_ids, today):
        calls.append((list(templates), set(person_ids), today))
        return {(declaration.pk, person.pk): status.Answer(status.State.VALID, date(2027, 1, 1), "Abgabe")}

    status.register_answers(Kind.DECLARATION, answers)
    day = f.today()
    entries = {(e.template.pk, e.person.pk): e for e in status.for_template(declaration, day)}
    assert calls == [([declaration], {person.pk, other.pk}, day)]
    mine = entries[declaration.pk, person.pk]
    assert (mine.state, mine.valid_until, mine.answer) == (status.State.VALID, date(2027, 1, 1), "Abgabe")
    assert entries[declaration.pk, other.pk].state == status.State.OPEN
    states = {entry.template.pk: entry.state for entry in status.for_person(person, day)}
    assert states == {declaration.pk: status.State.VALID, proof.pk: status.State.OPEN}


def queries(func) -> int:
    with CaptureQueriesContext(connection) as captured:
        func()
    return len(captured)


def test_status_query_count(turnen, athletics):
    made = template()
    people = [trainer(turnen), trainer(turnen)]
    few = queries(lambda: status.for_template(made))
    for_one = queries(lambda: status.for_person(people[0]))
    people += [trainer(turnen) for _ in range(18)]
    template(turnen, "Regeln")
    template(athletics, "Fremd")
    f.role(people[0], RoleKind.TRAINER, athletics)
    assert len(status.for_template(made)) == 20
    assert queries(lambda: status.for_template(made)) == few
    assert queries(lambda: status.for_person(people[0])) == for_one
