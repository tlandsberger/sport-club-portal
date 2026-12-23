"""Nachweise einreichen, Anhänge und Stand (Spec 5.5)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from portal.compliance import catalog, proofs, status
from portal.compliance.models import Audience, Feature, Kind, Proof, ProofStatus, TemplateVersion
from portal.core.models import AuditEntry
from portal.events import services as event_services
from portal.events.tests import factories as f
from portal.people.models import RoleKind

from .test_declarations import adult, leader, minor, state_of, trainer

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def proof_template(
    department=None,
    name="Erste-Hilfe-Kurs",
    validity=24,
    attachment=True,
    four_eyes=False,
    feature=Feature.NONE,
    reminder_days=30,
):
    data = {
        "kind": Kind.PROOF,
        "name": name,
        "audience": [Audience.TRAINERS],
        "validity_months": validity,
        "allows_attachment": attachment,
        "four_eyes": four_eyes,
        "feature": feature,
        "reminder_days": reminder_days,
    }
    made = catalog.create_template(department, data, None)
    catalog.add_version(made, "Kurs mit mindestens neun Unterrichtseinheiten.", True, None)
    return made


def user_of(person):
    """Benutzer der Person, beim ersten Aufruf angelegt."""
    existing = getattr(person, "user", None)
    return existing if existing is not None else f.user_of(person)


def upload(name="kurs.pdf", content=b"%PDF-1.4 test", size=None):
    return SimpleUploadedFile(name, content if size is None else b"x" * size, content_type="application/octet-stream")


def files(media):
    return sorted(path for path in media.rglob("*") if path.is_file())


def body(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


@pytest.mark.parametrize(
    ("name", "size", "problem"),
    [
        ("kurs.pdf", None, None),
        ("Kurs.JPG", None, None),
        ("kurs.jpeg", None, None),
        ("kurs.png", None, None),
        ("kurs.pdf", 10 * 1024 * 1024, None),
        ("kurs.pdf", 10 * 1024 * 1024 + 1, "zu groß"),
        ("kurs.docx", None, "nur PDF, JPG und PNG"),
        ("kurs.exe", None, "nur PDF, JPG und PNG"),
        ("kurs", None, "nur PDF, JPG und PNG"),
        ("kurs.pdf", 0, "leer"),
    ],
)
def test_proof_upload_rules(turnen, media, name, size, problem):
    made = proof_template(turnen)
    person = trainer(turnen)
    user = user_of(person)
    if problem is None:
        proof = proofs.submit(person, made, date(2026, 3, 15), upload(name, size=size), user)
        stored = files(media)
        assert len(stored) == 1 and stored[0].parent == media / "nachweise" / str(person.pk)
        assert stored[0].suffix == Path(name).suffix.lower() and stored[0].stem != Path(name).stem
        assert proof.filename == name
        return
    with pytest.raises(proofs.ProofError, match=problem):
        proofs.submit(person, made, date(2026, 3, 15), upload(name, size=size), user)
    assert not Proof.objects.exists() and not files(media)


def test_upload_only_when_allowed(turnen, media):
    made = proof_template(turnen, attachment=False)
    person = trainer(turnen)
    with pytest.raises(proofs.ProofError, match="keine Datei"):
        proofs.submit(person, made, date(2026, 3, 15), upload(), user_of(person))
    assert not Proof.objects.exists() and not files(media)
    assert proofs.submit(person, made, date(2026, 3, 15), None, user_of(person)).filename == ""


def test_valid_until(turnen):
    assert proofs.valid_until(proof_template(turnen, validity=24), date(2026, 3, 15)) == date(2028, 3, 15)
    assert proofs.valid_until(proof_template(turnen, "Unbefristet", validity=None), date(2026, 3, 15)) is None
    assert proofs.valid_until(proof_template(turnen, "Kurz", validity=1), date(2026, 1, 31)) == date(2026, 2, 28)
    person = trainer(turnen)
    proof = proofs.submit(person, proof_template(turnen, "Lang", validity=12), date(2026, 3, 15), None, user_of(person))
    assert proof.valid_until == date(2027, 3, 15)


def test_who_submits(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    child = trainer(turnen, birth=minor(), first="Kim")
    parent = f.member(turnen, first="Petra", birth=adult())
    f.represent(parent, child)
    stranger = user_of(f.member(turnen, first="Fremd", birth=adult()))
    day = timezone.localdate()
    with pytest.raises(PermissionDenied):
        proofs.submit(person, made, day, None, stranger)
    with pytest.raises(PermissionDenied):
        proofs.submit(child, made, day, None, user_of(child))
    assert proofs.submit(child, made, day, None, user_of(parent)).submitted_by_name == str(parent)
    assert proofs.submit(person, made, day, None, user_of(person)).status == ProofStatus.SUBMITTED


def test_submit_rules(turnen, athletics):
    made = proof_template(turnen)
    person = trainer(turnen)
    user = user_of(person)
    with pytest.raises(proofs.ProofError, match="Zukunft"):
        proofs.submit(person, made, timezone.localdate() + timedelta(days=1), None, user)
    with pytest.raises(proofs.ProofError, match="nicht verlangt"):
        proofs.submit(person, proof_template(athletics, "Fremd"), timezone.localdate(), None, user)
    proofs.submit(person, made, timezone.localdate(), None, user)
    with pytest.raises(proofs.ProofError, match="schon ein eingereichter"):
        proofs.submit(person, made, timezone.localdate(), None, user)
    assert Proof.objects.count() == 1


def test_reject_requires_reason(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    proof = proofs.submit(person, made, timezone.localdate(), None, user_of(person))
    head = leader(turnen)
    with pytest.raises(proofs.ProofError, match="Begründung"):
        proofs.reject(proof, head, "  ")
    proof.refresh_from_db()
    assert proof.status == ProofStatus.SUBMITTED
    proofs.reject(proof, head, "Der Kurs ist zu kurz.")
    proof.refresh_from_db()
    assert (proof.status, proof.reject_reason) == (ProofStatus.REJECTED, "Der Kurs ist zu kurz.")
    entry = AuditEntry.objects.get(action="proof_reject")
    assert entry.person_id == person.pk and "zu kurz" not in entry.summary
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.reject(proof, head, "Noch einmal.")
    with pytest.raises(proofs.ProofError, match="schon geprüft"):
        proofs.accept(proof, head)


def test_reject_via_page(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    proof = proofs.submit(person, made, timezone.localdate(), None, user_of(person))
    head = f.client_of(leader(turnen))
    reject = reverse("compliance_proof_reject", args=[proof.pk])
    assert head.post(reject, {"reason": ""}).url == reverse("compliance_proof_detail", args=[proof.pk])
    assert head.post(reject, {"reason": "Unleserlich."}).url == reverse("compliance_review", args=[turnen.pk])
    content = f.client_of(user_of(person)).get(reverse("compliance_my_records")).content.decode()
    assert "abgelehnt" in content and "Unleserlich." in content


def test_attachment_access(turnen, athletics):
    made = proof_template(turnen)
    person = trainer(turnen)
    child = trainer(turnen, birth=minor(), first="Kim")
    parent = f.member(turnen, first="Petra", birth=adult())
    f.represent(parent, child)
    own = proofs.submit(person, made, timezone.localdate(), upload("kurs.pdf"), user_of(person))
    image = proofs.submit(child, made, timezone.localdate(), upload("bild.png", b"\x89PNG"), user_of(parent))
    admin = f.member(first="Ada", birth=adult())
    f.role(admin, RoleKind.CLUB_ADMIN)
    dep_admin = f.member(turnen, first="Dora", birth=adult())
    f.role(dep_admin, RoleKind.DEPARTMENT_ADMIN, turnen)
    colleague = trainer(turnen, first="Kai")

    pdf_url = reverse("compliance_proof_file", args=[own.pk])
    allowed = f.client_of(user_of(person)).get(pdf_url)
    assert allowed.status_code == 200 and body(allowed) == b"%PDF-1.4 test"
    assert allowed["Content-Type"] == "application/pdf"
    assert allowed["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" not in allowed["Content-Security-Policy"]
    assert allowed["Content-Disposition"].startswith("inline") and "kurs.pdf" in allowed["Content-Disposition"]
    assert f.client_of(leader(turnen)).get(pdf_url).status_code == 200
    for user in (user_of(admin), user_of(dep_admin), user_of(colleague), leader(athletics)):
        assert f.client_of(user).get(pdf_url).status_code == 404
        assert f.client_of(user).get(reverse("compliance_proof_detail", args=[own.pk])).status_code == 404

    png_url = reverse("compliance_proof_file", args=[image.pk])
    picture = f.client_of(user_of(parent)).get(png_url)
    assert picture.status_code == 200 and picture["Content-Type"] == "image/png"
    assert "sandbox" in picture["Content-Security-Policy"]
    assert f.client_of(user_of(child)).get(png_url).status_code == 404  # minderjährig: antwortet nicht selbst
    assert f.client_of(user_of(person)).get(png_url).status_code == 404


def test_file_removed_with_proof(turnen, media, django_capture_on_commit_callbacks):
    made = proof_template(turnen)
    person = trainer(turnen)
    proof = proofs.submit(person, made, timezone.localdate(), upload(), user_of(person))
    assert len(files(media)) == 1
    with django_capture_on_commit_callbacks(execute=True):
        proof.delete()
    assert not files(media)
    proofs.submit(person, made, timezone.localdate(), upload(), user_of(person))
    person.user.delete()
    with django_capture_on_commit_callbacks(execute=True):
        person.delete()
    assert not files(media)


def test_status_states(turnen):
    made = proof_template(turnen, validity=12, reminder_days=30)
    person = trainer(turnen)
    user, head = user_of(person), leader(turnen)
    today = timezone.localdate()
    assert state_of(person, made) == status.State.OPEN
    proof = proofs.submit(person, made, today - timedelta(days=100), None, user)
    assert state_of(person, made) == status.State.PENDING
    proofs.reject(proof, head, "Falsches Dokument.")
    assert state_of(person, made) == status.State.REJECTED
    proof = proofs.submit(person, made, today - timedelta(days=100), None, user)
    proofs.accept(proof, head)
    entry = next(e for e in status.for_person(person) if e.template.pk == made.pk)
    assert (entry.state, entry.valid_until, entry.answer) == (status.State.VALID, proof.valid_until, proof)
    # Im Vorlauf: läuft ab; am letzten Tag noch gültig, danach offen.
    expiring = proof.valid_until - timedelta(days=30)
    assert state_of(person, made, expiring - timedelta(days=1)) == status.State.VALID
    assert state_of(person, made, expiring) == status.State.EXPIRING
    assert state_of(person, made, proof.valid_until) == status.State.EXPIRING
    assert state_of(person, made, proof.valid_until + timedelta(days=1)) == status.State.OPEN


def test_status_renewal_pending_and_unlimited(turnen):
    made = proof_template(turnen, validity=12, reminder_days=30)
    person = trainer(turnen)
    user, head = user_of(person), leader(turnen)
    today = timezone.localdate()
    old = proofs.submit(person, made, today - timedelta(days=350), None, user)
    proofs.accept(old, head)
    assert state_of(person, made) == status.State.EXPIRING
    proofs.submit(person, made, today, None, user)
    assert state_of(person, made) == status.State.PENDING
    unlimited = proof_template(turnen, "Unbefristet", validity=None)
    proofs.accept(proofs.submit(person, unlimited, today - timedelta(days=4000), None, user), head)
    entry = next(e for e in status.for_person(person) if e.template.pk == unlimited.pk)
    assert (entry.state, entry.valid_until) == (status.State.VALID, None)


def test_content_change_keeps_proof(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    proofs.accept(proofs.submit(person, made, timezone.localdate(), None, user_of(person)), leader(turnen))
    version = catalog.add_version(made, "Neuer Text.", False, None)
    # Selbst ein gesetztes Kennzeichen (Altbestand) ändert am Nachweis nichts.
    TemplateVersion.objects.filter(pk=version.pk).update(content_changed=True)
    assert state_of(person, made) == status.State.VALID


def test_version_usage_registered(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    version = catalog.current_version(made)
    assert not catalog.has_answers(version)
    proofs.submit(person, made, timezone.localdate(), None, user_of(person))
    assert catalog.has_answers(version)


def test_submit_page(turnen, media):
    made = proof_template(turnen)
    person = trainer(turnen)
    client = f.client_of(user_of(person))
    page = reverse("compliance_proof", args=[made.pk, person.pk])
    content = client.get(page).content.decode()
    assert 'enctype="multipart/form-data"' in content and "Ausgestellt am" in content
    response = client.post(page, {"issued_on": "2026-03-15", "attachment": upload("kurs.docx")})
    assert response.status_code == 200 and "nur PDF, JPG und PNG" in response.content.decode()
    assert not Proof.objects.exists() and not files(media)
    response = client.post(page, {"issued_on": "2026-03-15", "attachment": upload()})
    assert response.url == page
    proof = Proof.objects.get()
    assert proof.filename == "kurs.pdf" and proof.status == ProofStatus.SUBMITTED
    content = client.get(page).content.decode()
    assert "wird gerade geprüft" in content and 'id="proof-form"' not in content
    assert reverse("compliance_proof_detail", args=[proof.pk]) in content
    detail = client.get(reverse("compliance_proof_detail", args=[proof.pk])).content.decode()
    assert reverse("compliance_proof_file", args=[proof.pk]) in detail and 'id="accept-form"' not in detail
    assert client.post(reverse("compliance_proof_accept", args=[proof.pk])).status_code == 403
    assert client.post(reverse("compliance_proof_reject", args=[proof.pk]), {"reason": "x"}).status_code == 403


def test_submit_page_rights(turnen, athletics):
    made = proof_template(turnen)
    person = trainer(turnen)
    page = reverse("compliance_proof", args=[made.pk, person.pk])
    stranger = f.client_of(user_of(f.member(athletics, first="Fremd", birth=adult())))
    assert stranger.get(page).status_code == 404
    admin = f.member(first="Ada", birth=adult())
    f.role(admin, RoleKind.CLUB_ADMIN)
    assert f.client_of(user_of(admin)).get(page).status_code == 403
    other = trainer(athletics, first="Otto")
    assert f.client_of(user_of(other)).get(reverse("compliance_proof", args=[made.pk, other.pk])).status_code == 404


def test_my_records_lists_proofs(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    content = f.client_of(user_of(person)).get(reverse("compliance_my_records")).content.decode()
    assert "Nachweise" in content and "Erste-Hilfe-Kurs" in content
    assert reverse("compliance_proof", args=[made.pk, person.pk]) in content and "Einreichen" in content


def test_proofs_audited_and_exported(turnen):
    made = proof_template(turnen)
    person = trainer(turnen)
    proof = proofs.submit(person, made, date(2026, 3, 15), upload(), user_of(person))
    proofs.accept(proof, leader(turnen))
    actions = list(AuditEntry.objects.filter(person_id=person.pk).order_by("pk").values_list("action", flat=True))
    assert actions == ["proof_submit", "proof_accept"]
    exported = event_services.export_person(person)["Erklärungen, Nachweise und Einwilligungen"]["Nachweise"]
    assert exported[0]["Ausgestellt am"] == "2026-03-15" and exported[0]["Datei"] == "kurs.pdf"
    assert exported[0]["Prüfungen"][0]["Von"] == "Lea Muster"


@pytest.mark.parametrize("way", ["submit", "record"])
def test_only_one_pending_even_if_precheck_passed(turnen, media, monkeypatch, way):
    """Nur ein ungeprüfter Nachweis, auch wenn zwischen Vorprüfung und Speichern ein anderer eingereicht wurde."""
    made = proof_template(turnen, four_eyes=True)
    person = trainer(turnen)
    by = user_of(person) if way == "submit" else leader(turnen)
    prepare = proofs._prepare

    def racing(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        Proof.objects.create(
            person=person,
            version=prepared.version,
            issued_on=prepared.issued_on,
            status=ProofStatus.SUBMITTED,
            submitted_at=prepared.submitted_at,
        )
        return prepared

    monkeypatch.setattr(proofs, "_prepare", racing)
    call = proofs.submit if way == "submit" else proofs.record
    with pytest.raises(proofs.ProofError, match="schon ein eingereichter Nachweis"):
        call(person, made, timezone.localdate(), upload(), by)
    assert Proof.objects.count() == 1
    assert not files(media)
