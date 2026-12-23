"""Erklärungen, Nachweise und Einwilligungen in „Zu tun“ (``compliance.todo``, Spec 5.5)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.compliance import consents
from portal.compliance.models import Proof, ProofStatus
from portal.compliance.tests.test_consents import consent, grown
from portal.compliance.tests.test_declarations import leader, trainer
from portal.compliance.tests.test_proofs import proof_template
from portal.core import todo
from portal.events.tests import factories as f
from portal.people.models import RoleKind

pytestmark = pytest.mark.django_db


def fresh(user) -> User:
    return User.objects.select_related("person").get(pk=user.pk)


def rows(user) -> list[tuple[str, str, str | None, str]]:
    return [(item.text, item.label, item.area_scope, item.url) for item in todo.collect(fresh(user))]


def submitted(person, made, **fields) -> Proof:
    data = {"issued_on": f.today(), "status": ProofStatus.SUBMITTED, "submitted_at": timezone.now(), **fields}
    return Proof.objects.create(person=person, version=made.versions.get(), **data)


def test_consent_to_decide(turnen):
    """Offene Einwilligung: eine Zeile mit Link zur Einwilligung; nach der Antwort keine mehr."""
    made = consent()
    person, user = grown()
    url = reverse("compliance_consent", args=[person.pk, made.pk])
    assert rows(user) == [("Einwilligung „Fotos“ entscheiden", "", None, url)]
    consent(name="Vereinszeitung")
    many = f"{reverse('people:my_data')}?person={person.pk}"
    assert rows(user) == [("Über 2 Einwilligungen entscheiden", "", None, many)]
    consents.answer(person, made, False, user, read_version=1)
    assert [row[0] for row in rows(user)] == ["Einwilligung „Vereinszeitung“ entscheiden"]


def test_proof_missing_and_expiring(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    user = f.user_of(person)
    proof_url = reverse("compliance_proof", args=[made.pk, person.pk])
    assert rows(user) == [("Nachweis „Erste-Hilfe-Kurs“ fehlt", "", None, proof_url)]
    until = f.today() + timedelta(days=10)
    submitted(person, made, status=ProofStatus.ACCEPTED, valid_until=until)
    assert rows(user) == [(f"Nachweis „Erste-Hilfe-Kurs“ läuft am {until:%d.%m.%Y} ab", "", None, proof_url)]


def test_only_for_persons_one_answers_for(turnen):
    """Volljährige mit eigenem Benutzer antworten selbst: Ihr Vertreter bekommt keine Aufgabe für sie."""
    consent()
    person, _ = grown()
    parent = f.user_of(f.member(first="Petra"))
    f.represent(parent.person, person)
    assert [row[1] for row in rows(parent)] == ["Petra"]


def test_reviews_for_club_templates(turnen, athletics):
    """Vereinsvorlagen prüft ein Abteilungsleiter ohne Verein dort, wo die Person Übungsleiter ist; die
    Vereinsleitung im Verein (Filter „Verein“)."""
    made = proof_template(None, "Vereinskurs")
    submitted(trainer(turnen), made)
    head = leader(turnen)
    assert [row[:3] for row in rows(head) if "prüfen" in row[0]] == [("Nachweis prüfen", "Turnen", str(turnen.pk))]
    assert [row for row in rows(leader(athletics)) if "prüfen" in row[0]] == []
    club = f.user_of(f.member(first="Clara"))
    f.role(club.person, RoleKind.CLUB_HEAD)
    review = reverse("compliance_review", args=["verein"])
    assert rows(club) == [("Nachweis prüfen", "Verein", "verein", f"{review}?abteilung=verein")]
    # Administratoren prüfen nie
    admin = f.user_of(f.member(first="Ada"))
    f.role(admin.person, RoleKind.CLUB_ADMIN)
    assert rows(admin) == []
