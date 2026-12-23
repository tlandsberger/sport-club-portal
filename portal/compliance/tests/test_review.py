"""Prüfen: wer, Vier-Augen-Prinzip, direkte Erfassung, Prüfliste (Spec 5.5)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Department
from portal.compliance import audience, proofs, rights
from portal.compliance.models import Proof, ProofReview, ProofStatus, Template
from portal.core.models import AuditEntry
from portal.events.tests import factories as f
from portal.people import rights as people_rights
from portal.people.models import RoleAssignment, RoleKind

from .test_declarations import adult, minor, trainer
from .test_proofs import proof_template, user_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def with_role(kind, department=None, first="Lea"):
    person = f.member(*([department] if department else []), first=first, birth=adult())
    f.role(person, kind, department)
    return user_of(person)


def _allowed_as_leader(user, made, person):
    """Wie die Sammelnachricht (``notices.weekly``): Prüfbereich aus ``ReviewScope.of_leaders``."""
    scope = rights.ReviewScope.of_leaders().get(user.person.pk)
    found = audience.organizers_of(timezone.localdate(), [person.pk])
    return scope is not None and scope.allows(made, person.pk, rights.organizers_in(found, person.pk))


def submitted(person, made, by=None):
    return proofs.submit(person, made, timezone.localdate(), None, by or user_of(person))


def test_who_reviews(turnen, athletics):
    club = proof_template()
    own = proof_template(turnen, "Abteilungskurs")
    person = trainer(turnen)
    club_head = with_role(RoleKind.CLUB_HEAD, first="Vera")
    club_admin = with_role(RoleKind.CLUB_ADMIN, first="Volker")
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    admin = with_role(RoleKind.DEPARTMENT_ADMIN, turnen, first="Dora")
    other = with_role(RoleKind.DEPARTMENT_HEAD, athletics, first="Olga")
    for made in (club, own):
        proof = submitted(person, made)
        assert rights.can_review(club_head, proof)
        assert rights.can_review(head, proof)
        assert not rights.can_review(other, proof)
        assert not rights.can_review(club_admin, proof)
        assert not rights.can_review(admin, proof)
        with pytest.raises(PermissionDenied):
            proofs.accept(proof, club_admin)
        with pytest.raises(PermissionDenied):
            proofs.reject(proof, other, "Nein.")
    # Ein Abteilungsleiter prüft Vereinsnachweise nur von Übungsleitern seiner Abteilung.
    athlete = trainer(athletics, first="Ali")
    assert not rights.can_review(head, submitted(athlete, club))
    assert rights.can_review(other, Proof.objects.get(person=athlete))


def test_self_review_rule(turnen):
    club = proof_template()
    own = proof_template(turnen, "Abteilungskurs")
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    f.role(head.person, RoleKind.TRAINER, turnen)
    child = trainer(turnen, birth=minor(), first="Kim")
    f.represent(head.person, child)
    for person in (head.person, child):
        proof = submitted(person, own, head)
        assert not rights.can_review(head, proof)
        with pytest.raises(PermissionDenied):
            proofs.record(person, own, timezone.localdate(), None, head)
        RoleAssignment.objects.filter(person=head.person, kind=RoleKind.DEPARTMENT_HEAD).update(
            allows_self_approval=True
        )
        assert rights.can_review(head, proof)
        assert not rights.can_review(head, submitted(person, club, head))
        proofs.accept(proof, head)
        assert proof.reviews.get().self_review
        RoleAssignment.objects.filter(person=head.person).update(allows_self_approval=False)


def test_four_eyes_needs_second_person(turnen):
    made = proof_template(turnen, four_eyes=True)
    person = trainer(turnen)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    proof = submitted(person, made)
    proofs.accept(proof, head)
    proof.refresh_from_db()
    assert proof.status == ProofStatus.SUBMITTED and proof.reviews.count() == 1
    assert AuditEntry.objects.filter(action="proof_review", person_id=person.pk).exists()
    with pytest.raises(proofs.ProofError, match=re.escape(proofs.SECOND_PERSON)):
        proofs.accept(proof, head)
    assert proof.reviews.count() == 1

    client = f.client_of(head)
    detail = client.get(reverse("compliance_proof_detail", args=[proof.pk])).content.decode()
    assert "1 von 2 Prüfungen" in detail and "Es braucht eine zweite Person." in detail
    assert 'id="accept-form"' not in detail
    listed = client.get(reverse("compliance_review", args=[turnen.pk])).content.decode()
    assert "1 von 2 Prüfungen" in listed and "Es braucht eine zweite Person." in listed

    club_head = with_role(RoleKind.CLUB_HEAD, first="Vera")
    proofs.accept(proof, club_head)
    proof.refresh_from_db()
    assert proof.status == ProofStatus.ACCEPTED and proof.reviews.count() == 2


def test_own_review_never_counts_as_second(turnen):
    made = proof_template(turnen, four_eyes=True)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    RoleAssignment.objects.filter(person=head.person).update(allows_self_approval=True)
    f.role(head.person, RoleKind.TRAINER, turnen)
    proof = submitted(head.person, made)
    proofs.accept(proof, with_role(RoleKind.CLUB_HEAD, first="Vera"))
    with pytest.raises(proofs.ProofError, match="eigene Prüfung zählt nicht als zweite"):
        proofs.accept(proof, head)
    proof.refresh_from_db()
    assert proof.status == ProofStatus.SUBMITTED


def test_direct_record_counts_as_first_review(turnen):
    simple = proof_template(turnen)
    four = proof_template(turnen, "Lizenz", four_eyes=True)
    person = trainer(turnen)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    day = timezone.localdate()
    done = proofs.record(person, simple, day, None, head)
    assert done.status == ProofStatus.ACCEPTED and done.reviews.get().reviewer == head
    assert AuditEntry.objects.filter(action="proof_record", person_id=person.pk).exists()
    half = proofs.record(person, four, day, None, head)
    assert half.status == ProofStatus.SUBMITTED and half.reviews.count() == 1
    with pytest.raises(proofs.ProofError, match="zweite Person"):
        proofs.accept(half, head)
    proofs.accept(half, with_role(RoleKind.CLUB_HEAD, first="Vera"))
    half.refresh_from_db()
    assert half.status == ProofStatus.ACCEPTED
    admin = with_role(RoleKind.CLUB_ADMIN, first="Volker")
    with pytest.raises(PermissionDenied):
        proofs.record(person, simple, day, None, admin)


def test_record_page_for_reviewer(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    client = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    page = reverse("compliance_proof", args=[made.pk, person.pk])
    content = client.get(page).content.decode()
    assert "Direkt erfassen" in content and "zählt als deine Prüfung" in content
    assert client.post(page, {"issued_on": timezone.localdate().isoformat()}).url == page
    assert Proof.objects.get().status == ProofStatus.ACCEPTED


def test_double_click_accepts_once(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    proof = submitted(person, made)
    proofs.accept(proof, head)
    stale = Proof.objects.get(pk=proof.pk)
    stale.status = ProofStatus.SUBMITTED
    other = with_role(RoleKind.CLUB_HEAD, first="Vera")
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.accept(stale, other)
    assert ProofReview.objects.count() == 1
    client = f.client_of(head)
    response = client.post(reverse("compliance_proof_accept", args=[proof.pk]))
    assert response.url == reverse("compliance_proof_detail", args=[proof.pk])


def test_review_list_query_count(turnen, athletics):
    club = proof_template()
    own = proof_template(turnen, "Abteilungskurs", four_eyes=True)
    foreign = proof_template(athletics, "Fremdkurs")
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    submitted(trainer(turnen, first="T0"), club)
    submitted(trainer(athletics, first="A0"), foreign)
    submitted(trainer(athletics, first="A1"), club)
    proofs.review_list(head)  # lädt die Person des Benutzers
    with CaptureQueriesContext(connection) as few:
        items = proofs.review_list(head)
    assert [item.proof.person.first_name for item in items] == ["T0"]
    for n in range(1, 5):
        person = trainer(turnen, first=f"T{n}")
        submitted(person, club)
        proofs.accept(submitted(person, own), head)
    with CaptureQueriesContext(connection) as many:
        items = proofs.review_list(head)
    assert len(items) == 9 and len(many) == len(few)
    assert sum(item.reviewed_by_me for item in items) == 4


def test_review_list_page_and_navigation(turnen):
    link = f'href="{reverse("compliance_review", args=[turnen.pk])}"'
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    client = f.client_of(head)
    overview = reverse("compliance_overview", args=[turnen.pk])
    assert link not in client.get(overview).content.decode()
    assert client.get(reverse("compliance_review", args=[turnen.pk])).status_code == 404
    assert client.get(reverse("compliance_review_start")).status_code == 404
    made = proof_template(turnen)
    assert link in client.get(overview).content.decode()
    assert "nichts zu prüfen" in client.get(reverse("compliance_review", args=[turnen.pk])).content.decode()
    proof = submitted(trainer(turnen), made)
    content = client.get(reverse("compliance_review", args=[turnen.pk])).content.decode()
    assert reverse("compliance_proof_detail", args=[proof.pk]) in content and "Prüfen" in content
    for kind, department in (
        (RoleKind.CLUB_ADMIN, None),
        (RoleKind.DEPARTMENT_ADMIN, turnen),
        (RoleKind.TRAINER, turnen),
    ):
        other = f.client_of(with_role(kind, department, first="Ada"))
        page = overview if department else reverse("compliance_overview", args=["verein"])
        assert link not in other.get(page).content.decode()
        assert other.get(reverse("compliance_review_start")).status_code == 404
        assert other.get(reverse("compliance_review", args=[turnen.pk]), follow=True).status_code == 404


def test_accept_page(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    proof = submitted(person, made)
    client = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    detail = client.get(reverse("compliance_proof_detail", args=[proof.pk])).content.decode()
    assert 'id="accept-form"' in detail and "Begründung" in detail
    assert client.get(reverse("compliance_proof_accept", args=[proof.pk])).status_code == 405
    assert client.post(reverse("compliance_proof_accept", args=[proof.pk])).url == reverse(
        "compliance_review", args=[turnen.pk]
    )
    proof.refresh_from_db()
    assert proof.status == ProofStatus.ACCEPTED


def test_admin_cannot_change_or_delete_proof_but_person(turnen, client):
    made = proof_template(turnen)
    person = trainer(turnen)
    proof = proofs.record(person, made, timezone.localdate(), None, with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    root = with_role(RoleKind.CLUB_ADMIN, first="Root")
    root.is_staff = root.is_superuser = True
    root.save()
    client.force_login(root)
    assert client.get(reverse("admin:compliance_proof_change", args=[proof.pk])).status_code == 200
    assert client.post(reverse("admin:compliance_proof_delete", args=[proof.pk]), {"post": "yes"}).status_code == 403
    review = proof.reviews.get()
    assert (
        client.post(reverse("admin:compliance_proofreview_delete", args=[review.pk]), {"post": "yes"}).status_code
        == 403
    )
    assert Proof.objects.exists() and ProofReview.objects.exists()
    # Die Person verschwindet samt Nachweisen und Prüfungen (im Portal über ``privacy.deletion.delete_person``).
    person.delete()
    assert not Proof.objects.exists() and not ProofReview.objects.exists()


def test_review_rule_matches_can_approve(turnen, athletics):
    """Paritätsmatrix: Prüfen folgt ``people.rights.can_approve`` (Vereinsvorlagen: Leiter einer Abteilung, in der die
    Person Übungsleiter ist)."""
    idle = Department.objects.create(name="Ruhend", position=3)
    own = proof_template(turnen, "Abteilungskurs")
    club = proof_template()
    resting = proof_template(idle, "Ruhekurs")
    idle.is_active = False
    idle.save()
    stranger = trainer(turnen, first="Fremd")
    reviewers = [
        with_role(RoleKind.CLUB_HEAD, first="Vera"),
        with_role(RoleKind.CLUB_ADMIN, first="Volker"),
        with_role(RoleKind.DEPARTMENT_HEAD, turnen, first="Lea"),
        with_role(RoleKind.DEPARTMENT_HEAD, athletics, first="Olga"),
        with_role(RoleKind.DEPARTMENT_HEAD, idle, first="Ina"),
        with_role(RoleKind.DEPARTMENT_ADMIN, turnen, first="Dora"),
    ]
    subjects = {}
    for user in reviewers:
        f.role(user.person, RoleKind.TRAINER, turnen)
        child = trainer(turnen, birth=minor(), first=f"Kind {user.person.first_name}")
        f.represent(user.person, child)
        subjects[user.pk] = (stranger, user.person, child)
    checked = 0
    for self_allowed in (False, True):
        RoleAssignment.objects.filter(kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=self_allowed)
        for user in reviewers:
            for person in subjects[user.pk]:
                for made in (own, resting):
                    expected = people_rights.can_approve(user, made.department, person)
                    assert rights.can_review(user, Proof(person=person, version=made.versions.get())) == expected
                    checked += 1
                expected = people_rights.can_approve(user, None, person) or (
                    not people_rights.is_self_approval(user, person) and people_rights.can_approve(user, turnen, person)
                )
                assert rights.can_review(user, Proof(person=person, version=club.versions.get())) == expected
                assert _allowed_as_leader(user, club, person) == expected
                checked += 1
    assert checked == 2 * 6 * 3 * 3


def test_leader_scopes_query_count(turnen):
    """Die Sammelnachricht lädt die Prüfbereiche aller Leiter in fester Zahl Abfragen."""
    with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    with_role(RoleKind.CLUB_HEAD, first="Vera")
    with CaptureQueriesContext(connection) as few:
        assert len(rights.ReviewScope.of_leaders()) == 2
    for n in range(5):
        leader = with_role(RoleKind.DEPARTMENT_HEAD, turnen, first=f"L{n}")
        f.represent(leader.person, trainer(turnen, birth=minor(), first=f"K{n}"))
    with CaptureQueriesContext(connection) as many:
        assert len(rights.ReviewScope.of_leaders()) == 7
    assert len(many) == len(few)


def test_navigation_only_with_proof_in_own_area(turnen, athletics):
    def link(department):
        return f'href="{reverse("compliance_review", args=[department.pk])}"'

    foreign = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, athletics, first="Olga"))
    head = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    proof_template(turnen)
    own = reverse("compliance_overview", args=[turnen.pk])
    other = reverse("compliance_overview", args=[athletics.pk])
    assert link(turnen) in head.get(own).content.decode()
    assert link(athletics) not in foreign.get(other).content.decode()
    assert foreign.get(reverse("compliance_review_start")).status_code == 404
    proof_template(name="Vereinskurs")
    assert link(athletics) in foreign.get(other).content.decode()


def test_no_reject_after_own_first_review(turnen):
    made = proof_template(turnen, four_eyes=True)
    person = trainer(turnen)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    proof = submitted(person, made)
    proofs.accept(proof, head)
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.reject(proof, head, "Doch nicht.")
    response = f.client_of(head).post(reverse("compliance_proof_reject", args=[proof.pk]), {"reason": "Doch nicht."})
    assert response.url == reverse("compliance_proof_detail", args=[proof.pk])
    proof.refresh_from_db()
    assert proof.status == ProofStatus.SUBMITTED


def test_review_menu_active_on_detail(turnen):
    made = proof_template(turnen)
    proof = submitted(trainer(turnen), made)
    client = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    content = client.get(reverse("compliance_proof_detail", args=[proof.pk])).content.decode()
    menu_item = reverse("compliance_overview", args=[turnen.pk])  # „Nachweise“ der Abteilung
    assert re.search(rf'href="{menu_item}"[^>]*aria-current="page"', content)


def test_first_reviewer_finishes_after_four_eyes_switched_off(turnen):
    made = proof_template(turnen, four_eyes=True)
    person = trainer(turnen)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    proof = submitted(person, made)
    proofs.accept(proof, head)
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.accept(proof, head)

    Template.objects.filter(pk=made.pk).update(four_eyes=False)
    proof = Proof.objects.get(pk=proof.pk)
    client = f.client_of(head)
    listed = client.get(reverse("compliance_review", args=[turnen.pk])).content.decode()
    assert "Du hast schon geprüft." not in listed
    detail = client.get(reverse("compliance_proof_detail", args=[proof.pk])).content.decode()
    assert 'id="accept-form"' in detail
    assert reverse("compliance_proof_reject", args=[proof.pk]) not in detail  # Ablehnen braucht keine zweite Person
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.reject(proof, head, "Doch nicht.")
    proofs.accept(proof, head)
    proof.refresh_from_db()
    assert proof.status == ProofStatus.ACCEPTED and proof.reviews.count() == 1


@pytest.mark.parametrize("who", ["own", "reviewer"])
def test_proof_page_marks_one_menu_item(turnen, who):
    """Wer für die Person einreicht und prüft, sieht beide Menüpunkte; markiert ist genau einer."""
    made = proof_template(turnen)
    head = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    f.role(head.person, RoleKind.TRAINER, turnen)
    RoleAssignment.objects.filter(person=head.person, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    person = head.person if who == "own" else trainer(turnen)
    content = f.client_of(head).get(reverse("compliance_proof", args=[made.pk, person.pk])).content.decode()
    current = re.findall(r'href="([^"]+)"[^>]*aria-current="page"', content)
    expected = reverse("compliance_my_records") if who == "own" else reverse("compliance_overview", args=[turnen.pk])
    assert current == [expected]
