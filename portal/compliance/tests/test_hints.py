"""Hinweise beim Einteilen und Einreichen (Spec 5.6)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.billing.models import HourlyRate
from portal.compliance import declarations, hints, proofs
from portal.compliance.models import Feature
from portal.events import trainers
from portal.events.tests import factories as f
from portal.people.models import RoleKind

from .test_declarations import adult, leader, template, trainer
from .test_proofs import proof_template, user_of

pytestmark = pytest.mark.django_db


def police(department=None):
    return proof_template(department, "Führungszeugnis", attachment=False, feature=Feature.POLICE_CERTIFICATE)


def test_missing_names(turnen, athletics):
    police()
    own = template(turnen)
    template(athletics, "Fremd")
    course = proof_template(turnen)
    person = trainer(turnen)
    assert hints.missing(person, turnen) == ["Ehrenkodex", "Erste-Hilfe-Kurs", "Führungszeugnis"]
    assert hints.missing(person, None) == ["Führungszeugnis"]
    declarations.give(person, own, user_of(person))
    # Eingereicht fehlt nicht mehr, abgelaufen fehlt.
    proofs.submit(person, course, timezone.localdate(), None, user_of(person))
    assert hints.missing(person, turnen) == ["Führungszeugnis"]


def test_expired_proof_is_missing(turnen):
    course = proof_template(turnen, validity=1)
    person = trainer(turnen)
    head = leader(turnen)
    proofs.record(person, course, timezone.localdate() - timedelta(days=90), None, head)
    assert hints.missing(person, turnen) == ["Erste-Hilfe-Kurs"]


def occurrence_with_trainers(turnen):
    event = f.event_of(turnen)
    occurrence = f.occurrence(event)
    function = f.function_of(turnen)
    assigned = trainer(turnen, first="Anna")
    f.participation(occurrence, assigned, function=function)
    return occurrence, assigned


def test_assign_hint_only_for_managers(turnen):
    police()
    occurrence, assigned = occurrence_with_trainers(turnen)
    path = reverse("occurrence_detail", args=[occurrence.pk])
    head = leader(turnen)
    admin = trainer(turnen, first="Ada")
    f.role(admin, RoleKind.DEPARTMENT_ADMIN, turnen)

    for user in (head, user_of(admin)):
        content = f.client_of(user).get(path).content.decode()
        assert "Es fehlt: Führungszeugnis" in content
    # Die mitleitende Übungsleiterin am Termin erfährt den Stand der anderen nicht.
    content = f.client_of(user_of(assigned)).get(path).content.decode()
    assert "Übungsleiter" in content
    assert "Es fehlt" not in content


def test_assign_hint_covers_candidates(turnen):
    police()
    occurrence, _ = occurrence_with_trainers(turnen)
    candidate = trainer(turnen, first="Kai")
    f.user_of(candidate).set_password("x")
    candidate.user.save()
    content = f.client_of(leader(turnen)).get(reverse("occurrence_detail", args=[occurrence.pk])).content.decode()
    assert f"{candidate.display_name}: Es fehlt: Führungszeugnis" in content


def confirmed_month(turnen, person):
    event = f.event_of(turnen)
    function = f.function_of(turnen)
    function.is_billable = True
    function.save()
    HourlyRate.objects.create(
        person=person, function=function, amount=Decimal("10.00"), valid_from=f.today() - timedelta(days=400)
    )
    day = f.today().replace(day=1) - timedelta(days=10)
    f.participation(f.occurrence(event, day=day), person, function=function, confirmed_at=timezone.now(), minutes=60)


def test_submit_hint_for_person_only(turnen):
    police()
    person = trainer(turnen)
    confirmed_month(turnen, person)
    text = "Hinweis: Es fehlt noch: Führungszeugnis."
    content = f.client_of(user_of(person)).get(reverse("my_claims")).content.decode()
    assert text in content
    assert "Einreichen" in content  # kein Hindernis

    parent = f.member(turnen, first="Paula", birth=adult())
    f.represent(parent, person)
    assert text in f.client_of(user_of(parent)).get(reverse("my_claims")).content.decode()
    # Die Leitung sieht den Hinweis auf der Abrechnung der Person nicht.
    assert text not in f.client_of(leader(turnen)).get(reverse("my_claims")).content.decode()


def test_no_hint_without_active_templates(turnen):
    made = police()
    made.is_active = False
    made.save()
    occurrence, assigned = occurrence_with_trainers(turnen)
    confirmed_month(turnen, assigned)
    assert hints.missing(assigned, turnen) == []
    content = f.client_of(leader(turnen)).get(reverse("occurrence_detail", args=[occurrence.pk])).content.decode()
    assert "Es fehlt" not in content
    assert "Es fehlt" not in f.client_of(user_of(assigned)).get(reverse("my_claims")).content.decode()


def test_occurrence_query_count(turnen):
    police()
    occurrence, _ = occurrence_with_trainers(turnen)
    client = f.client_of(leader(turnen))
    path = reverse("occurrence_detail", args=[occurrence.pk])

    def page():
        with CaptureQueriesContext(connection) as queries:
            assert client.get(path).status_code == 200
        return len(queries)

    client.get(path)
    few = page()
    function = f.function_of(turnen, "Betreuung")
    for n in range(4):
        f.participation(occurrence, trainer(turnen, first=f"Q{n}"), function=function)
    assert page() == few


def test_day_plan_collects_hints_once(turnen, monkeypatch):
    police()
    head = trainer(turnen, first="Lea")
    f.role(head, RoleKind.DEPARTMENT_HEAD, turnen)
    function = f.function_of(turnen)
    calls = []
    registered = list(trainers._assign_hints)

    def spy(batch):
        def run(pairs):
            calls.append(len(pairs))
            return batch(pairs)

        return run

    monkeypatch.setattr(trainers, "_assign_hints", [(func, spy(batch)) for func, batch in registered])
    client = f.client_of(user_of(head))

    def add(number):
        occurrence = f.occurrence(f.event_of(turnen, f"Kurs {number}"), day=f.today())
        f.participation(occurrence, trainer(turnen, first=f"D{number}"), function=function)

    def page():
        calls.clear()
        with CaptureQueriesContext(connection) as queries:
            response = client.get(reverse("day_plan"))
        assert "D0 Muster: Es fehlt: Führungszeugnis" in response.content.decode()
        return len([q for q in queries.captured_queries if "compliance_" in q["sql"]]), len(calls)

    add(0)
    page()
    few = page()
    for n in range(1, 4):
        add(n)
    assert page() == few
    assert few[1] == 1
