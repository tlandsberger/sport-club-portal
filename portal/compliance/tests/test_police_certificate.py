"""Führungszeugnis: nur der Vermerk, nie eine Datei (Spec 5.5)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from portal.compliance import catalog, proofs, status
from portal.compliance.models import Feature, Proof, ProofStatus
from portal.core.models import AuditEntry
from portal.events.tests import factories as f
from portal.notifications.models import SentNotification
from portal.people.models import RoleKind

from .test_declarations import adult, minor, state_of, trainer
from .test_proofs import files, proof_template, upload, user_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def police():
    return proof_template(
        name="Erweitertes Führungszeugnis", validity=60, attachment=False, feature=Feature.POLICE_CERTIFICATE
    )


def club_head():
    person = f.member(first="Vera", birth=adult())
    f.role(person, RoleKind.CLUB_HEAD)
    return user_of(person)


def test_police_certificate_rejects_attachment(turnen, media):
    made = police()
    person = trainer(turnen)
    day = timezone.localdate() - timedelta(days=10)
    with pytest.raises(proofs.ProofError, match="Führungszeugnis wird keine Datei"):
        proofs.submit(person, made, day, upload(), user_of(person))
    with pytest.raises(proofs.ProofError, match="Führungszeugnis wird keine Datei"):
        proofs.record(person, made, day, upload(), club_head(), seen_on=day)
    assert not Proof.objects.exists() and not files(media)
    # Auch über die Seite: Eine mitgeschickte Datei wird abgelehnt.
    client = f.client_of(user_of(person))
    page = reverse("compliance_proof", args=[made.pk, person.pk])
    content = client.get(page).content.decode()
    assert 'type="file"' not in content and "zur Einsicht" in content
    response = client.post(page, {"issued_on": day.isoformat(), "attachment": upload()})
    assert response.status_code == 200 and "Führungszeugnis wird keine Datei" in response.content.decode()
    assert not Proof.objects.exists() and not files(media)
    # Die Vorlage selbst kann keinen Anhang erlauben.
    with pytest.raises(catalog.CatalogError, match="ohne Anhang"):
        catalog.update_template(made, {"allows_attachment": True}, None)


def test_police_submit_and_confirm(turnen):
    made = police()
    person = trainer(turnen)
    head = club_head()
    day = timezone.localdate() - timedelta(days=10)
    proof = proofs.submit(person, made, day, None, user_of(person))
    assert AuditEntry.objects.get(action="proof_submit").summary.endswith("zur Einsicht vorgelegt")
    with pytest.raises(proofs.ProofError, match="eingesehen"):
        proofs.accept(proof, head, no_entry=True)
    with pytest.raises(proofs.ProofError, match="nicht abgelehnt"):
        proofs.reject(proof, head, "Grund")
    proofs.accept(proof, head, seen_on=timezone.localdate(), no_entry=True)
    proof.refresh_from_db()
    assert (proof.status, proof.police_seen_on) == (ProofStatus.ACCEPTED, timezone.localdate())
    assert state_of(person, made) == status.State.VALID


def test_police_accept_page_needs_confirmation(turnen):
    made = police()
    person = trainer(turnen)
    proof = proofs.submit(person, made, timezone.localdate(), None, user_of(person))
    client = f.client_of(club_head())
    detail = reverse("compliance_proof_detail", args=[proof.pk])
    content = client.get(detail).content.decode()
    assert "Kein einschlägiger Eintrag" in content and "Nicht bestätigen" in content and "Begründung" not in content
    accept = reverse("compliance_proof_accept", args=[proof.pk])
    today = timezone.localdate().isoformat()
    assert client.post(accept, {"seen_on": today}).url == detail
    proof.refresh_from_db()
    assert proof.status == ProofStatus.SUBMITTED
    assert client.post(accept, {"seen_on": today, "no_entry": "on"}).url == reverse(
        "compliance_review", args=["verein"]
    )
    proof.refresh_from_db()
    assert proof.status == ProofStatus.ACCEPTED
    content = f.client_of(user_of(person)).get(detail).content.decode()
    assert "kein einschlägiger Eintrag" in content


def test_police_note_single_and_replaces(turnen):
    made = police()
    person = trainer(turnen)
    head = club_head()
    today = timezone.localdate()
    first = proofs.record(
        person, made, today - timedelta(days=400), None, head, seen_on=today - timedelta(days=390), no_entry=True
    )
    assert first.status == ProofStatus.ACCEPTED and first.reviews.count() == 1
    other = trainer(turnen, first="Tina")
    kept = proofs.record(other, made, today, None, head, seen_on=today, no_entry=True)
    second = proofs.submit(person, made, today - timedelta(days=5), None, user_of(person))
    assert Proof.objects.filter(person=person).count() == 2  # die Meldung ersetzt erst mit der Bestätigung
    proofs.accept(second, head, seen_on=today, no_entry=True)
    assert list(Proof.objects.filter(person=person)) == [second]
    assert Proof.objects.filter(pk=kept.pk).exists()
    assert AuditEntry.objects.filter(action="proof_delete", person_id=person.pk).exists()


def test_police_record_needs_seen_on(turnen):
    made = police()
    person = trainer(turnen)
    head = club_head()
    today = timezone.localdate()
    with pytest.raises(proofs.ProofError, match="eingesehen"):
        proofs.record(person, made, today, None, head, no_entry=True)
    with pytest.raises(proofs.ProofError, match="vor seiner Ausstellung"):
        proofs.record(person, made, today, None, head, seen_on=today - timedelta(days=1), no_entry=True)
    page = reverse("compliance_proof", args=[made.pk, person.pk])
    client = f.client_of(head)
    response = client.post(page, {"issued_on": today.isoformat(), "seen_on": today.isoformat()})
    assert response.status_code == 200 and not Proof.objects.exists()
    data = {"issued_on": today.isoformat(), "seen_on": today.isoformat(), "no_entry": "on"}
    assert client.post(page, data).url == page
    assert Proof.objects.get().status == ProofStatus.ACCEPTED


def test_police_decline_stores_no_reason(turnen, django_capture_on_commit_callbacks):
    made = police()
    child = trainer(turnen, birth=minor(), first="Kim")
    parent = f.member(turnen, first="Petra", birth=adult())
    f.represent(parent, child)
    parent_user, child_user = user_of(parent), user_of(child)
    proof = proofs.submit(child, made, timezone.localdate(), None, parent_user)
    head = club_head()
    with django_capture_on_commit_callbacks(execute=True):
        response = f.client_of(head).post(reverse("compliance_proof_reject", args=[proof.pk]), {"reason": "Eintrag XY"})
    assert response.url == reverse("compliance_review", args=["verein"])
    assert not Proof.objects.filter(pk=proof.pk).exists()
    entry = AuditEntry.objects.get(action="police_decline")
    assert entry.person_id == child.pk and entry.summary.endswith("nicht bestätigt") and "XY" not in entry.summary
    sent = SentNotification.objects.filter(user=parent_user)
    assert sent.count() == 1 and not SentNotification.objects.filter(user=child_user).exists()
    assert [message.to for message in mail.outbox] == [[parent_user.email]]
    assert proofs.POLICE_DECLINED in mail.outbox[0].body and "XY" not in mail.outbox[0].body
    assert proofs.POLICE_DECLINED == "Dein Führungszeugnis konnte nicht bestätigt werden. Bitte sprich die Leitung an."
    assert state_of(child, made) == status.State.OPEN


def test_decline_only_for_police(turnen):
    person = trainer(turnen)
    proof = proofs.submit(person, proof_template(turnen), timezone.localdate(), None, user_of(person))
    with pytest.raises(proofs.ProofError, match="lehnst du ab"):
        proofs.police_decline(proof, club_head())
    assert Proof.objects.filter(pk=proof.pk).exists()


def test_police_only_club_template(turnen):
    with pytest.raises(catalog.CatalogError, match="nur als Nachweis des Vereins"):
        proof_template(turnen, attachment=False, feature=Feature.POLICE_CERTIFICATE)


def test_police_needs_no_entry_confirmation(turnen):
    made = police()
    person = trainer(turnen)
    head = club_head()
    today = timezone.localdate()
    proof = proofs.submit(person, made, today, None, user_of(person))
    for confirmed in ({}, {"no_entry": False}):
        with pytest.raises(proofs.ProofError, match="kein einschlägiger Eintrag"):
            proofs.accept(proof, head, seen_on=today, **confirmed)
        with pytest.raises(proofs.ProofError, match="kein einschlägiger Eintrag"):
            proofs.record(trainer(turnen, first="Tina"), made, today, None, head, seen_on=today, **confirmed)
    proof.refresh_from_db()
    assert proof.status == ProofStatus.SUBMITTED and not proof.reviews.exists()
    assert Proof.objects.count() == 1
    proofs.accept(proof, head, seen_on=today, no_entry=True)
    proof.refresh_from_db()
    assert proof.status == ProofStatus.ACCEPTED


def test_no_police_decline_after_own_first_review(turnen):
    made = proof_template(
        name="Erweitertes Führungszeugnis", attachment=False, four_eyes=True, feature=Feature.POLICE_CERTIFICATE
    )
    person = trainer(turnen)
    head = club_head()
    today = timezone.localdate()
    proof = proofs.submit(person, made, today, None, user_of(person))
    proofs.accept(proof, head, seen_on=today, no_entry=True)
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.police_decline(proof, head)
    assert Proof.objects.filter(pk=proof.pk).exists()


def test_accept_page_shows_all_errors(turnen):
    made = police()
    person = trainer(turnen)
    proof = proofs.submit(person, made, timezone.localdate(), None, user_of(person))
    client = f.client_of(club_head())
    response = client.post(reverse("compliance_proof_accept", args=[proof.pk]), {}, follow=True)
    content = response.content.decode()
    assert "Bestätige, dass kein einschlägiger Eintrag vorliegt." in content
    assert "Gib an, wann du das Führungszeugnis eingesehen hast." in content
