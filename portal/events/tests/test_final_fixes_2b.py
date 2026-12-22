"""Fix-Welle nach der Gesamtprüfung von Etappe 2b: Gast-Seite nach Vereinseintritt (Ruling R18), Abfragezahl der
weiteren Termine, Meldung nach dem Bestätigen, Anhänge bei deaktivierter Abteilung, Rolle Gast in der technischen
Verwaltung, Aufräumen unbestätigter Gäste, Schnellzugang ohne Termin, Kalender-Abos (Ruling R19)."""

from datetime import date, timedelta
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events import attachments, calendar, guests, registration
from portal.events.models import CalendarFeed, GuestProfile, Participation, ParticipationStatus
from portal.people.models import ClubMembership, Person, Representation, RoleAssignment, RoleKind

from .factories import client_of, event_of, member, occurrence, participation, represent, user_of

pytestmark = pytest.mark.django_db

BIRTH = date(2014, 4, 1)
CHILD_BIRTH = date(timezone.localdate().year - 10, 1, 1)


@pytest.fixture(autouse=True)
def privacy_text(db):
    club = Club.load()
    club.guest_privacy_text = "Datenschutz für Gäste."
    club.save()


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def welcome(department=None, title="Training"):
    event = event_of(department, title=title)
    event.guests_welcome = True
    event.save()
    return event


def signup(event, occurrences, **extra) -> GuestProfile:
    values = {
        "first_name": "Gina",
        "last_name": "Gast",
        "birth_date": BIRTH,
        "email": "gina@example.org",
        "consent": True,
        "occurrences": occurrences,
    }
    values.update(extra)
    return guests.signup(event, values, ip="203.0.113.5").guest_profile


def page(profile):
    return reverse("guest_page", args=[profile.token])


def upload(event, public=True):
    return attachments.add(
        event, SimpleUploadedFile("info.pdf", b"%PDF-1.4 test", content_type="application/pdf"), "", public, None
    )


# 1. Gast-Seite nach Vereinseintritt (Ruling R18)


def test_guest_page_after_joining_club_shows_only_hint(turnen, media):
    event = welcome(turnen, title="Sommerfest")
    occ = occurrence(event)
    later = occurrence(event, days=14)
    profile = signup(event, [occ])
    guests.confirm(profile)
    upload(event)
    own = Participation.objects.get(person=profile.person, occurrence=occ)
    ClubMembership.objects.create(person=profile.person, joined_on=date(2026, 1, 1))

    response = Client().get(page(profile))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Bitte melde dich im Portal an." in html
    for hidden in ("Sommerfest", "Gina", "gina@example.org", 'name="action"', "info.pdf"):
        assert hidden not in html
    assert guests.page_participations(profile) == []
    assert guests.further_occurrences(profile) == []
    assert not attachments.guest_attachments(profile).exists()

    for data in (
        {"action": "cancel", "participation": own.pk},
        {"action": "register", "occurrence": later.pk},
        {"action": "confirm"},
    ):
        assert Client().post(page(profile), data).status_code == 404
    with pytest.raises(Http404):
        guests.cancel(profile, own.pk)
    with pytest.raises(Http404):
        guests.register_further(profile, later.pk)
    with pytest.raises(registration.RegistrationError):
        registration.unregister_guest(own)
    own.refresh_from_db()
    assert own.status == ParticipationStatus.REGISTERED
    assert not Participation.objects.filter(person=profile.person, occurrence=later).exists()


def test_confirm_after_getting_user_is_404(turnen):
    event = welcome(turnen)
    profile = signup(event, [occurrence(event)])
    user_of(profile.person)
    profile.person.refresh_from_db()
    assert Client().post(page(profile), {"action": "confirm"}).status_code == 404
    with pytest.raises(Http404):
        guests.confirm(profile)
    assert Participation.objects.get(person=profile.person).status == ParticipationStatus.PENDING


def test_guest_page_only_for_organizers_where_person_is_guest(turnen, athletics):
    event = welcome(turnen, title="Turnfest")
    occ = occurrence(event)
    profile = signup(event, [occ])
    guests.confirm(profile)
    foreign = participation(occurrence(welcome(athletics, title="Sportfest")), profile.person)

    assert [row.occurrence_id for row in guests.page_participations(profile)] == [occ.pk]
    html = Client().get(page(profile)).content.decode()
    assert "Turnfest" in html and "Sportfest" not in html
    assert Client().post(page(profile), {"action": "cancel", "participation": foreign.pk}).status_code == 404
    with pytest.raises(registration.RegistrationError):
        registration.unregister_guest(foreign)
    foreign.refresh_from_db()
    assert foreign.status == ParticipationStatus.REGISTERED


# 2. Weitere Termine mit fester Zahl Abfragen


def test_further_occurrences_fixed_number_of_queries(turnen, django_assert_max_num_queries):
    event = welcome(turnen)
    first = occurrence(event, days=1)
    profile = signup(event, [first])
    guests.confirm(profile)
    candidates = [occurrence(event, days=2 + index) for index in range(50)]
    profile = GuestProfile.objects.select_related("person").get(pk=profile.pk)
    with django_assert_max_num_queries(15):
        found = guests.further_occurrences(profile)
    assert [item.pk for item in found] == [item.pk for item in candidates]
    with django_assert_max_num_queries(40):
        row = guests.register_further(profile, candidates[-1].pk)
    assert row.status == ParticipationStatus.REGISTERED


def test_register_further_checks_chosen_occurrence(turnen):
    event = welcome(turnen)
    profile = signup(event, [occurrence(event)])
    guests.confirm(profile)
    closed = occurrence(event, days=9)
    closed.registration_closes_at = timezone.now() - timedelta(minutes=1)
    closed.save()
    with pytest.raises(Http404):
        guests.register_further(profile, closed.pk)


# 3. Meldung nach dem Bestätigen


def test_confirm_message_when_nothing_is_open_anymore(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    profile = signup(event, [occ])
    occ.cancelled_at = timezone.now()
    occ.save()
    response = Client().post(page(profile), {"action": "confirm"}, follow=True)
    html = response.content.decode()
    assert "keiner der gewählten Termine ist mehr offen" in html
    assert "Mail mit der Kalenderdatei" not in html
    assert Participation.objects.get(person=profile.person).status == ParticipationStatus.CANCELLED


# 4. Anhänge bei deaktivierter Abteilung


def test_club_manager_downloads_attachment_of_inactive_department(turnen, users, media):
    event = welcome(turnen)  # ohne Termin: die Vereinsleitung sieht die Veranstaltung nur über Spec 6.1
    attachment = upload(event, public=False)
    turnen.is_active = False
    turnen.save()
    url = reverse("attachment_download", args=[event.pk, attachment.pk])
    client = client_of(users["club_head"])
    assert url in client.get(reverse("event_detail", args=[event.pk])).content.decode()
    assert client.get(url).status_code == 200
    assert client_of(users["athletics_member"]).get(url).status_code == 404


# 5. Rolle Gast in der technischen Verwaltung


def test_role_admin_keeps_guest_role_on_person_and_department(turnen, athletics):
    from portal.people.admin import RoleAssignmentForm

    event = welcome(turnen)
    profile = signup(event, [occurrence(event)])
    role = RoleAssignment.objects.get(person=profile.person, kind=RoleKind.GUEST)
    other = member(turnen, first="Ole")
    moved = RoleAssignmentForm({"person": other.pk, "kind": RoleKind.GUEST, "department": turnen.pk}, instance=role)
    assert not moved.is_valid()
    elsewhere = RoleAssignmentForm(
        {"person": profile.person.pk, "kind": RoleKind.GUEST, "department": athletics.pk}, instance=role
    )
    assert not elsewhere.is_valid()
    club = RoleAssignmentForm({"person": profile.person.pk, "kind": RoleKind.GUEST, "department": ""}, instance=role)
    assert not club.is_valid()
    promoted = RoleAssignmentForm(
        {"person": profile.person.pk, "kind": RoleKind.DEPARTMENT_ADMIN, "department": turnen.pk}, instance=role
    )
    assert not promoted.is_valid()


# 6. Aufräumen unbestätigter Gäste prüft in der Transaktion erneut


def test_cleanup_unconfirmed_rechecks_in_transaction(turnen, monkeypatch):
    event = welcome(turnen)
    profile = signup(event, [occurrence(event)])
    GuestProfile.objects.filter(pk=profile.pk).update(created_at=timezone.now() - timedelta(hours=25))
    original = guests.editable_ids
    calls = []

    def confirm_meanwhile(ids):
        result = original(ids)
        if not calls:
            GuestProfile.objects.filter(pk=profile.pk).update(confirmed_at=timezone.now())
        calls.append(ids)
        return result

    monkeypatch.setattr(guests, "editable_ids", confirm_meanwhile)
    assert guests.cleanup_unconfirmed() == 0
    assert Person.objects.filter(pk=profile.person_id).exists()


# 7./8. Schnellzugang erst ab dem ersten Termin, Kopieren-Knöpfe einheitlich


def test_quick_access_only_with_occurrence(turnen, users):
    event = welcome(turnen)
    client = client_of(users["turnen_head"])
    response = client.get(reverse("event_detail", args=[event.pk]))
    assert response.context["quick"] is None
    occurrence(event)
    response = client.get(reverse("event_detail", args=[event.pk]))
    assert response.context["quick"] is not None
    html = response.content.decode()
    assert 'class="btn btn-outline join-item" type="button" data-copy-target="#schnellzugang-link"' in html
    assert 'class="btn btn-outline join-item" type="button" data-copy-target="#anmeldelink"' in html


# 9. Kalender-Abos (Ruling R19)


def test_feed_without_right_is_deleted_on_fetch(turnen):
    parent = member(turnen, first="Pia")
    child = member(turnen, first="Kim", birth=CHILD_BIRTH)
    represent(parent, child)
    user = user_of(parent)
    feed = next(item for item in calendar.feeds_for(user) if item.person_id == child.pk)
    url = reverse("calendar_feed", args=[feed.token])
    assert Client().get(url).status_code == 200

    Representation.objects.filter(representative=parent, represented=child).delete()
    assert Client().get(url).status_code == 404
    assert not CalendarFeed.objects.filter(pk=feed.pk).exists()
    entry = AuditEntry.objects.get(action="calendar_feed_delete")
    assert entry.person_id == child.pk and feed.token not in str(entry.summary) + str(entry.changes)

    represent(parent, child)  # Berechtigung zurück: alter Link bleibt tot, neues Abo mit neuem Schlüssel
    assert Client().get(url).status_code == 404
    renewed = next(item for item in calendar.feeds_for(user) if item.person_id == child.pk)
    assert renewed.token != feed.token


def test_feed_creation_is_logged_without_token(turnen):
    person = member(turnen)
    user = user_of(person)
    feeds = calendar.feeds_for(user)
    calendar.feeds_for(user)
    entries = AuditEntry.objects.filter(action="calendar_feed_create")
    assert entries.count() == 1
    entry = entries.get()
    assert (entry.person_id, entry.user_id) == (person.pk, user.pk)
    assert feeds[0].token not in entry.summary + str(entry.changes)


# 10. Anhänge für Gäste nur bei aktiver Abteilung


def test_guest_attachments_only_with_active_department(turnen, media):
    event = welcome(turnen)
    profile = signup(event, [occurrence(event)])
    attachment = upload(event)
    assert list(attachments.guest_attachments(profile)) == [attachment]
    turnen.is_active = False
    turnen.save()
    assert not attachments.guest_attachments(profile).exists()
    response = Client().get(reverse("guest_attachment", args=[profile.token, attachment.pk]))
    assert response.status_code == 404


# Ruling R20: übrige unbestätigte Teilnahmen nach 24 Stunden löschen


def test_cleanup_unconfirmed_drops_stale_pending_of_remaining_person(turnen):
    event = welcome(turnen)
    old_occ, new_occ = occurrence(event), occurrence(event, days=9)
    profile = signup(event, [old_occ, new_occ])
    ClubMembership.objects.create(person=profile.person, joined_on=date(2026, 1, 1))  # bleibt bestehen
    GuestProfile.objects.filter(pk=profile.pk).update(created_at=timezone.now() - timedelta(hours=25))
    Participation.objects.filter(person=profile.person, occurrence=old_occ).update(
        registered_at=timezone.now() - timedelta(hours=25)
    )
    assert guests.cleanup_unconfirmed() == 0
    assert Person.objects.filter(pk=profile.person_id).exists()
    remaining = Participation.objects.filter(person=profile.person)
    assert [row.occurrence_id for row in remaining] == [new_occ.pk]
    entry = AuditEntry.objects.get(action="participation_pending_delete")
    assert entry.person_id == profile.person_id and entry.actor is None
    assert "Gina" not in entry.summary and "Gast" not in entry.summary
