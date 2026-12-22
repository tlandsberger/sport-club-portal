"""Anhänge an Veranstaltungen (Spec 6.12): Uploadregeln, Speicherort, Auslieferung, Rechte, Löschen, Protokoll."""

from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import Client
from django.urls import reverse

from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events import attachments, guests, services
from portal.events.models import EventAttachment, GuestProfile, ParticipationStatus
from portal.people.models import Person, RoleKind

from .factories import client_of, event_of, member, occurrence, participation, role, user_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


@pytest.fixture(autouse=True)
def privacy_text(db):
    club = Club.load()
    club.guest_privacy_text = "Datenschutz für Gäste."
    club.save()


def upload(name="info.pdf", content=b"%PDF-1.4 test", content_type="application/pdf"):
    return SimpleUploadedFile(name, content, content_type=content_type)


def head_of(department):
    person = member(department, first="Lea")
    role(person, RoleKind.DEPARTMENT_HEAD, department)
    return user_of(person)


def welcome(department):
    event = event_of(department)
    event.guests_welcome = True
    event.save()
    return event


def guest(occ, status=ParticipationStatus.REGISTERED):
    """Gast mit Rolle Gast beim Veranstalter (ohne sie zeigt die Gast-Seite nichts, Ruling R18)."""
    person = Person.objects.create(first_name="Gina", last_name="Gast")
    profile = GuestProfile.objects.create(person=person)
    role(person, RoleKind.GUEST, occ.event.department)
    participation(occ, person, status=status)
    return profile


def add(event, name="info.pdf", public=False, by=None, **kwargs):
    return attachments.add(event, upload(name, **kwargs), "", public, by)


def files(media):
    return sorted(path for path in media.rglob("*") if path.is_file())


def url(attachment):
    return reverse("attachment_download", args=[attachment.event_id, attachment.pk])


def extern(token, attachment):
    return reverse("guest_attachment", args=[token, attachment.pk])


def body(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


# Uploadregeln


@pytest.mark.parametrize("name", ["virus.exe", "seite.html", "bild.svg", "info.pdf.js", "ohne-endung", ".pdf"])
def test_upload_rules_extension(turnen, media, name):
    event = event_of(turnen)
    with pytest.raises(ValidationError):
        add(event, name)
    assert not EventAttachment.objects.exists()
    assert files(media) == []


@pytest.mark.parametrize("name", ["a.pdf", "a.JPG", "a.jpeg", "a.png", "a.docx", "a.xlsx", "a.odt"])
def test_upload_rules_allowed_extensions(turnen, name):
    assert add(event_of(turnen), name).pk


def test_upload_rules_size(turnen, media):
    event = event_of(turnen)
    assert add(event, content=b"x" * attachments.MAX_BYTES).size == attachments.MAX_BYTES
    with pytest.raises(ValidationError):
        add(event, "gross.pdf", content=b"x" * (attachments.MAX_BYTES + 1))
    assert EventAttachment.objects.count() == 1
    assert len(files(media)) == 1


def test_upload_view_shows_errors_without_500(turnen, media):
    event = event_of(turnen)
    client = client_of(head_of(turnen))
    page = reverse("attachment_create", args=[event.pk])
    assert b'enctype="multipart/form-data"' in client.get(page).content
    for bad in (upload("x.exe"), upload("x.pdf", b"x" * (attachments.MAX_BYTES + 1)), upload("x.pdf", b"")):
        response = client.post(page, {"file": bad, "title": ""})
        assert response.status_code == 200
        assert response.context["form"].errors
    assert files(media) == []
    response = client.post(page, {"file": upload("Plan.pdf"), "title": "Hallenplan", "public": "on"})
    assert response.status_code == 302
    row = EventAttachment.objects.get()
    assert (row.title, row.filename, row.public) == ("Hallenplan", "Plan.pdf", True)
    assert row.uploaded_by == Person.objects.get(first_name="Lea").user


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("../../etc/passwd.pdf", "passwd.pdf"),
        ("C:\\Users\\x\\Liste.pdf", "Liste.pdf"),
        ("a\r\nb\x00.pdf", "ab.pdf"),
        ("...versteckt.pdf", "versteckt.pdf"),
        ("x" * 400 + ".pdf", "x" * 146 + ".pdf"),
        ("Übersicht \u202efdp.pdf", "Übersicht fdp.pdf"),
    ],
)
def test_filename_sanitized(given, expected):
    assert attachments.clean_filename(given) == expected


def test_filename_sanitized_and_stored_inside_media(turnen, media):
    event = event_of(turnen)
    file = upload("x.pdf")
    file._name = "../../../Geheimer Plan.PDF"  # am Namens-Setter vorbei, wie ein böswilliger Client
    row = attachments.add(event, file, "", False, None)
    assert row.filename == "Geheimer Plan.PDF"
    assert row.title == "Geheimer Plan"
    stored = Path(row.file.path).resolve()
    assert stored.parent == (media / "anhaenge" / str(event.pk)).resolve()
    assert stored.suffix == ".pdf"
    assert "Geheim" not in stored.name
    assert files(media) == [media / "anhaenge" / str(event.pk) / stored.name]


# Auslieferung


def test_delivery_headers(turnen):
    event = event_of(turnen)
    client = client_of(head_of(turnen))
    pdf = add(event, "Übersicht.pdf", content_type="text/html")
    response = client.get(url(pdf))
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == "inline; filename*=utf-8''%C3%9Cbersicht.pdf"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"].startswith("default-src 'none'")
    assert "script" not in response["Content-Security-Policy"]
    assert "no-store" in response["Cache-Control"]
    assert body(response) == b"%PDF-1.4 test"

    image = client.get(url(add(event, "foto.jpg")))
    assert image["Content-Type"] == "image/jpeg"
    assert image["Content-Disposition"].startswith("inline")
    assert "sandbox" in image["Content-Security-Policy"]

    doc = client.get(url(add(event, "brief.docx")))
    assert doc["Content-Disposition"] == 'attachment; filename="brief.docx"'
    assert doc["Content-Type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert "sandbox" in doc["Content-Security-Policy"]


def test_missing_file_is_404(turnen):
    row = add(event_of(turnen))
    Path(row.file.path).unlink()
    assert client_of(head_of(turnen)).get(url(row)).status_code == 404


# Rechte


def test_access_rights_members_guests_public_only(turnen, athletics):
    event = welcome(turnen)
    occ = occurrence(event)
    hidden = add(event, "intern.pdf")
    shown = add(event, "gaeste.pdf", public=True)

    for attachment in (hidden, shown):
        assert client_of(user_of(member(turnen))).get(url(attachment)).status_code == 200
        assert client_of(head_of(turnen)).get(url(attachment)).status_code == 200
        assert client_of(user_of(member(athletics))).get(url(attachment)).status_code == 404
        anonymous = Client().get(url(attachment))
        assert anonymous.status_code == 302 and "login" in anonymous["Location"]

    signup_token = guests.signup_link(event).rstrip("/").rsplit("/", 1)[-1]
    for status in (ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST, ParticipationStatus.PENDING):
        token = guest(occ, status).token
        assert Client().get(extern(token, shown)).status_code == 200
        assert Client().get(extern(token, hidden)).status_code == 404
    assert Client().get(extern(signup_token, shown)).status_code == 200
    assert Client().get(extern(signup_token, hidden)).status_code == 404

    token = guest(occ).token
    cancelled = guest(occ, ParticipationStatus.CANCELLED).token
    other = guest(occurrence(welcome(turnen))).token
    for wrong in (cancelled, other, "falsch"):
        assert Client().get(extern(wrong, shown)).status_code == 404

    event.guests_welcome = False
    event.save()
    assert Client().get(extern(token, shown)).status_code == 404
    assert Client().get(extern(signup_token, shown)).status_code == 404


def test_signup_link_must_be_usable(turnen):
    event = welcome(turnen)
    shown = add(event, public=True)
    old = guests.signup_link(event).rstrip("/").rsplit("/", 1)[-1]
    new = guests.renew_signup_link(event, None).rstrip("/").rsplit("/", 1)[-1]
    assert Client().get(extern(old, shown)).status_code == 404
    assert Client().get(extern(new, shown)).status_code == 200
    turnen.is_active = False
    turnen.save()
    assert Client().get(extern(new, shown)).status_code == 404


def test_attachment_only_via_its_event(turnen, athletics):
    foreign = add(event_of(athletics), public=True)
    own = event_of(turnen)
    occurrence(own)
    client = client_of(head_of(turnen))
    for name in ("attachment_download", "attachment_public", "attachment_delete"):
        address = reverse(name, args=[own.pk, foreign.pk])
        response = client.get(address) if name == "attachment_download" else client.post(address, {"confirmed": "1"})
        assert response.status_code == 404
    assert EventAttachment.objects.filter(pk=foreign.pk).exists()


def test_only_managers_maintain(turnen, athletics):
    event = event_of(turnen)
    occurrence(event)
    row = add(event)
    addresses = [
        reverse("attachment_create", args=[event.pk]),
        reverse("attachment_public", args=[event.pk, row.pk]),
        reverse("attachment_delete", args=[event.pk, row.pk]),
    ]
    viewer = client_of(user_of(member(turnen)))
    stranger = client_of(user_of(member(athletics)))
    for address in addresses:
        data = {"confirmed": "1", "public": "1"}
        assert viewer.post(address, data).status_code == 403
        assert stranger.post(address, data).status_code == 404
    row.refresh_from_db()
    assert row.public is False


def test_get_changes_nothing(turnen):
    event = event_of(turnen)
    row = add(event)
    client = client_of(head_of(turnen))
    assert client.get(reverse("attachment_public", args=[event.pk, row.pk])).status_code == 405
    response = client.get(reverse("attachment_delete", args=[event.pk, row.pk]))
    assert response["Location"].endswith(f"?loeschen=anhang-{row.pk}")
    assert EventAttachment.objects.filter(pk=row.pk).exists()


# Anzeige


def test_sections_on_pages(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    hidden = add(event, "intern.pdf")
    shown = add(event, "gaeste.pdf", public=True)
    detail = client_of(head_of(turnen)).get(reverse("event_detail", args=[event.pk])).content.decode()
    assert url(hidden) in detail and url(shown) in detail
    assert reverse("attachment_create", args=[event.pk]) in detail
    term = client_of(user_of(member(turnen))).get(reverse("occurrence_detail", args=[occ.pk])).content.decode()
    assert url(hidden) in term and url(shown) in term
    assert reverse("attachment_delete", args=[event.pk, shown.pk]) not in term

    profile = guest(occ)
    signup_token = guests.signup_link(event).rstrip("/").rsplit("/", 1)[-1]
    for page, token in (("guest_page", profile.token), ("guest_signup", signup_token)):
        content = Client().get(reverse(page, args=[token])).content.decode()
        assert extern(token, shown) in content
        assert extern(token, hidden) not in content


# Löschen und Protokoll


def test_file_removed_with_attachment_and_event(turnen, media, django_capture_on_commit_callbacks):
    event = event_of(turnen)
    first, second = add(event), add(event)
    keep = add(event_of(turnen))
    with django_capture_on_commit_callbacks(execute=True):
        attachments.delete(first, None)
    assert not Path(first.file.path).exists()
    with django_capture_on_commit_callbacks(execute=True):
        services.delete_event(event, None)
    assert not Path(second.file.path).exists()
    assert files(media) == [Path(keep.file.path)]


def test_file_removed_when_deleted_in_admin(turnen, media, admin_client, django_capture_on_commit_callbacks):
    row = add(event_of(turnen))
    address = reverse("admin:events_eventattachment_delete", args=[row.pk])
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.post(address, {"post": "yes"}).status_code == 302
    assert files(media) == []
    assert AuditEntry.objects.filter(action="attachment_delete").exists()


def test_audit_upload_delete(turnen):
    event = event_of(turnen)
    user = head_of(turnen)
    client = client_of(user)
    client.post(reverse("attachment_create", args=[event.pk]), {"file": upload(), "title": "Plan"})
    row = EventAttachment.objects.get()
    client.post(reverse("attachment_public", args=[event.pk, row.pk]), {"public": "1"})
    row.refresh_from_db()
    assert row.public is True
    client.post(reverse("attachment_delete", args=[event.pk, row.pk]), {"confirmed": "1"})
    entries = AuditEntry.objects.filter(action__startswith="attachment_").order_by("pk")
    assert [entry.action for entry in entries] == ["attachment_add", "attachment_change", "attachment_delete"]
    assert all(entry.actor == user and "Plan" in entry.summary for entry in entries)


def test_file_response_helper(turnen, media):
    """Eine Stelle für Content-Type, Richtlinie und Header (auch für Nachweise genutzt)."""
    attachment = add(event_of(turnen), "plan.png", content=b"\x89PNG", content_type="image/png")
    result = attachments.file_response(attachment.file, "plan.png", extra_headers={"X-Robots-Tag": "noindex"})
    assert result["Content-Type"] == "image/png" and "sandbox" in result["Content-Security-Policy"]
    assert result["X-Content-Type-Options"] == "nosniff" and result["Cache-Control"] == "private, no-store"
    assert result["X-Robots-Tag"] == "noindex"
    word = attachments.file_response(attachment.file, "plan.docx")
    assert word["Content-Disposition"].startswith("attachment")
    attachment.file.delete(save=False)
    with pytest.raises(Http404):
        attachments.file_response(attachment.file, "plan.png")
