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


def _club_head():
    club = f.user_of(f.member(first="Clara"))
    f.role(club.person, RoleKind.CLUB_HEAD)
    return club


def _listed(user, url) -> int:
    """Zahl der Nachweise, die die verlinkte Prüfliste zeigt (ohne die schon selbst geprüften)."""
    response = f.client_of(user).get(url, follow=True)
    assert response.status_code == 200
    return len([item for item in response.context["items"] if not item.reviewed_by_me])


def test_reviews_of_deactivated_department_stay_findable(turnen, athletics):
    """Fix-Welle B M2: Offene Nachweise einer deaktivierten Abteilung: Die Vereinsleitung findet sie über „Zu tun“
    in der Prüfliste mit Filter auf die Abteilung „(deaktiviert)“, und die Zahl passt."""
    proof_template(None, "Vereinskurs")  # Prüfliste gibt es, sobald eine aktive Vorlage im Prüfbereich ist
    made = proof_template(athletics, "Kampfrichterkurs")
    submitted(trainer(athletics), made)
    athletics.is_active = False
    athletics.save()
    club = _club_head()
    found = [row for row in rows(club) if "prüfen" in row[0]]
    review = reverse("compliance_review", args=["verein"])
    assert found == [("Nachweis prüfen", "Leichtathletik", "verein", f"{review}?abteilung={athletics.pk}")]
    page = f.client_of(club).get(found[0][3])
    choices = {choice.value: choice for choice in page.context["department_filter"].choices}
    assert choices[str(athletics.pk)].selected and choices[str(athletics.pk)].label == "Leichtathletik (deaktiviert)"
    assert _listed(club, found[0][3]) == 1
    # Ohne offene Nachweise erscheint die deaktivierte Abteilung nicht im Filter
    Proof.objects.update(status=ProofStatus.ACCEPTED)
    page = f.client_of(club).get(review)
    assert str(athletics.pk) not in {choice.value for choice in page.context["department_filter"].choices}


def test_reviews_of_deactivated_department_without_other_templates(turnen, athletics):
    """Offene Nachweise nur noch einer deaktivierten Abteilung, keine aktive Vorlage sonst im Prüfbereich: Die
    Vereinsleitung findet sie trotzdem (Prüfliste und „Zu tun“); Abteilungsleiter einer anderen Abteilung nicht."""
    made = proof_template(athletics, "Kampfrichterkurs")
    submitted(trainer(athletics), made)
    athletics.is_active = False
    athletics.save()
    club = _club_head()
    found = [row for row in rows(club) if "prüfen" in row[0]]
    review = reverse("compliance_review", args=["verein"])
    assert found == [("Nachweis prüfen", "Leichtathletik", "verein", f"{review}?abteilung={athletics.pk}")]
    assert _listed(club, found[0][3]) == 1
    # Gegenproben: Leitung einer anderen und der deaktivierten Abteilung, Vereinsadministrator (prüft nie)
    admin = f.user_of(f.member(first="Achim"))
    f.role(admin.person, RoleKind.CLUB_ADMIN)
    for other in (leader(turnen), leader(athletics), admin):
        assert [row for row in rows(other) if "prüfen" in row[0]] == []
        assert f.client_of(other).get(review).status_code == 404
    # Ohne offene Nachweise gibt es nichts mehr zu prüfen und keine Prüfliste
    Proof.objects.update(status=ProofStatus.ACCEPTED)
    assert f.client_of(club).get(review).status_code == 404


def test_review_counts_match_filtered_lists(turnen, athletics):
    """Fix-Welle B T6-1: Der Eintrag einer Abteilung zählt, was ihre Prüfliste zeigt – auch Vereinsvorlagen ihrer
    Übungsleiter; der Eintrag „Verein“ alle Vereinsvorlagen (Überschneidung gewollt)."""
    club_made = proof_template(None, "Vereinskurs")
    own_made = proof_template(turnen)
    theo = trainer(turnen)
    submitted(theo, club_made)
    submitted(theo, own_made)
    both = trainer(turnen, first="Bea")
    f.role(both, RoleKind.TRAINER, athletics)
    submitted(both, club_made)
    submitted(trainer(athletics, first="Ali"), proof_template(athletics, "Kampfrichterkurs"))

    club = _club_head()
    found = {row[1]: row for row in rows(club) if "prüfen" in row[0]}
    assert set(found) == {"Verein", "Turnen", "Leichtathletik"}
    for label, row in found.items():
        count = int(row[0].split()[0]) if row[0][0].isdigit() else 1
        assert count == _listed(club, row[3]), label
    assert found["Verein"][0] == "2 Nachweise prüfen"
    assert found["Turnen"][0] == "3 Nachweise prüfen"  # eigener und zwei Vereinsvorlagen
    assert found["Leichtathletik"][0] == "2 Nachweise prüfen"  # eigener und Beas Vereinsvorlage

    # Abteilungsleiter ohne Verein: Vereinsvorlagen in jeder geleiteten Abteilung, in der die Person Übungsleiter ist
    head = leader(turnen)
    f.role(head.person, RoleKind.DEPARTMENT_HEAD, athletics)
    found = {row[1]: row for row in rows(head) if "prüfen" in row[0]}
    assert set(found) == {"Turnen", "Leichtathletik"}
    for label, row in found.items():
        count = int(row[0].split()[0]) if row[0][0].isdigit() else 1
        assert count == _listed(head, row[3]), label
