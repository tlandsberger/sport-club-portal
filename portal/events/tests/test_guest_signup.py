"""Öffentlicher Anmeldelink für Gäste: neue Person je Anmeldung, Double-Opt-in, Spam-Schutz (Spec 6.11)."""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events import guests, participants, registration, services, visibility
from portal.events.models import (
    GuestProfile,
    GuestSignupLog,
    Participation,
    ParticipationStatus,
    TargetMode,
)
from portal.people.models import Person, RoleAssignment, RoleKind

from .factories import client_of, event_of, group, member, occurrence, participation, user_of

pytestmark = pytest.mark.django_db

BIRTH = date(2014, 4, 1)

PRIVACY = "Wir speichern deine Angaben nur für die Teilnahme."


@pytest.fixture(autouse=True)
def privacy_text(db):
    club = Club.load()
    club.guest_privacy_text = PRIVACY
    club.save()
    return club


def welcome(department=None, **fields):
    event = event_of(department)
    event.guests_welcome = True
    for name, value in fields.items():
        setattr(event, name, value)
    event.save()
    return event


def form(occurrences, **extra):
    values = {
        "first_name": "Gina",
        "last_name": "Gast",
        "birth_date": "2014-04-01",
        "gender": "w",
        "email": "gina@example.org",
        "phone": "0170 111",
        "home_club": "SV Nachbarort",
        "emergency_contact": "Mutter, 0170 222",
        "guardians": "Gerda Gast",
        "consent": "on",
        "occurrences": [str(item.pk) for item in occurrences],
        "website": "",
    }
    values.update(extra)
    return values


def signup_url(event):
    guests.signup_link(event)
    event.refresh_from_db()
    return reverse("guest_signup", args=[event.guest_token])


def post(event, occurrences, client=None, ip="203.0.113.5", **extra):
    client = client or Client()
    return client.post(signup_url(event), form(occurrences, **extra), REMOTE_ADDR=ip)


def test_signup_creates_new_person_each_time(turnen, django_capture_on_commit_callbacks):
    existing = member(turnen, first="Gina")
    existing.last_name, existing.email = "Gast", "gina@example.org"
    existing.save()
    event = welcome(turnen)
    occ = occurrence(event)
    with django_capture_on_commit_callbacks(execute=True):
        first = post(event, [occ])
        second = post(event, [occ])
    assert first.status_code == 200 and second.status_code == 200
    assert "Bitte bestätige" in first.content.decode()
    guests_found = Person.objects.filter(guest_profile__isnull=False).order_by("pk")
    assert guests_found.count() == 2
    assert existing.pk not in {person.pk for person in guests_found}
    assert not GuestProfile.objects.filter(person=existing).exists()
    for person in guests_found:
        assert person.email == "gina@example.org"
        assert RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST, department=turnen).exists()
        profile = person.guest_profile
        assert profile.consent_at is not None and profile.confirmed_at is None
        assert profile.home_club == "SV Nachbarort"
        found = Participation.objects.get(person=person, occurrence=occ)
        assert found.status == ParticipationStatus.PENDING
    assert len(mail.outbox) == 2
    message = mail.outbox[0]
    assert message.to == ["gina@example.org"]
    assert "bitte bestätige" in message.subject.lower()
    assert reverse("guest_page", args=[guests_found[0].guest_profile.token]) in message.body
    assert not message.attachments
    # Mitglied mit derselben Adresse bleibt unberührt
    assert not Participation.objects.filter(person=existing).exists()


def test_signup_requires_consent_and_open_occurrence(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    closed = occurrence(event, days=8)
    closed.registration_closes_at = timezone.now() - timedelta(hours=1)
    closed.save()
    cancelled = occurrence(event, days=9)
    cancelled.cancelled_at = timezone.now()
    cancelled.save()
    other = occurrence(welcome(turnen), days=10)

    page = Client().get(signup_url(event))
    assert page.status_code == 200
    choices = page.context["form"].fields["occurrences"].choices
    offered = {int(value) for value, _label in choices}
    assert offered == {occ.pk}

    response = post(event, [occ], consent="")
    assert response.status_code == 200 and response.context["form"].errors
    for wrong in (closed, cancelled, other):
        response = post(event, [wrong])
        assert response.status_code == 200 and response.context["form"].errors
    response = post(event, [])
    assert response.context["form"].errors
    assert not Person.objects.filter(guest_profile__isnull=False).exists()
    assert not GuestSignupLog.objects.exists()


def test_signup_respects_required_target_groups(turnen):
    event = welcome(turnen, target_mode=TargetMode.REQUIRED)
    group(event, min_age=30)
    occ = occurrence(event)
    response = post(event, [occ])
    assert response.status_code == 200
    assert "Zielgruppe" in str(response.context["form"].errors)
    assert not Person.objects.filter(guest_profile__isnull=False).exists()
    response = post(event, [occ], birth_date="1980-01-01")
    assert Person.objects.filter(guest_profile__isnull=False).count() == 1


def test_honeypot_saves_nothing(turnen, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    with django_capture_on_commit_callbacks(execute=True):
        response = post(event, [occ], website="https://spam.example")
    assert response.status_code == 200
    assert "Bitte bestätige" in response.content.decode()
    assert not Person.objects.filter(guest_profile__isnull=False).exists()
    assert not GuestSignupLog.objects.exists()
    assert mail.outbox == []


def test_honeypot_field_hidden_by_css_class(turnen):
    event = welcome(turnen)
    occurrence(event)
    html = Client().get(signup_url(event)).content.decode()
    assert 'name="website"' in html
    assert "style=" not in html


def test_rate_limit_ten_per_hour(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    for _ in range(10):
        assert post(event, [occ]).context.get("done")
    response = post(event, [occ])
    assert not response.context.get("done")
    assert "zu viele" in str(response.context["form"].errors).lower()
    assert Person.objects.filter(guest_profile__isnull=False).count() == 10
    # Eine andere Adresse ist nicht betroffen.
    assert post(event, [occ], ip="198.51.100.7").context.get("done")
    # Die Adresse steht nicht im Klartext in der Datenbank.
    assert not GuestSignupLog.objects.filter(ip_hash__contains="203.0.113.5").exists()
    # Nach einer Stunde geht es wieder.
    GuestSignupLog.objects.update(created_at=timezone.now() - timedelta(minutes=61))
    assert post(event, [occ]).context.get("done")


def test_renewed_signup_link_old_token_page(turnen, users):
    event = welcome(turnen)
    occurrence(event)
    old = signup_url(event)
    new_link = guests.renew_signup_link(event, users["turnen_head"])
    event.refresh_from_db()
    assert event.guest_token in new_link
    response = Client().get(old)
    assert response.status_code == 404
    assert "Dieser Anmeldelink ist nicht mehr gültig." in response.content.decode()
    assert Client().post(old, form([])).status_code == 404
    assert Client().get(reverse("guest_signup", args=[event.guest_token])).status_code == 200
    assert AuditEntry.objects.filter(action="guest_link_renew").exists()


def test_renew_signup_link_only_for_managers(turnen, users, client_for):
    event = welcome(turnen)
    occurrence(event)
    guests.signup_link(event)
    event.refresh_from_db()
    before = event.guest_token
    url = reverse("event_guest_link", args=[event.pk])
    assert client_for("trainer").post(url).status_code in (403, 404)
    event.refresh_from_db()
    assert event.guest_token == before
    assert client_for("turnen_head").post(url).status_code == 302
    event.refresh_from_db()
    assert event.guest_token != before


def test_event_detail_shows_signup_link_for_managers(turnen, users, client_for, privacy_text):
    event = welcome(turnen)
    html = client_for("turnen_head").get(reverse("event_detail", args=[event.pk])).content.decode()
    event.refresh_from_db()
    assert event.guest_token and event.guest_token in html
    assert "Anmeldelink" in html
    privacy_text.guest_privacy_text = ""
    privacy_text.save()
    html = client_for("turnen_head").get(reverse("event_detail", args=[event.pk])).content.decode()
    assert "Datenschutzhinweis" in html


def test_guest_privacy_text_on_signup(turnen, privacy_text):
    event = welcome(turnen)
    occ = occurrence(event)
    response = Client().get(signup_url(event))
    assert PRIVACY in response.content.decode()
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    privacy_text.guest_privacy_text = ""
    privacy_text.save()
    response = Client().get(signup_url(event))
    assert "Anmeldung derzeit nicht möglich" in response.content.decode()
    post(event, [occ])
    assert not Person.objects.filter(guest_profile__isnull=False).exists()


def test_signup_not_possible_without_guests_welcome(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    url = signup_url(event)
    event.guests_welcome = False
    event.save()
    assert "Anmeldung derzeit nicht möglich" in Client().get(url).content.decode()
    Client().post(url, form([occ]))
    assert not Person.objects.filter(guest_profile__isnull=False).exists()


def test_privacy_text_editable_by_club_admin_only(users, client_for):
    url = reverse("club_settings")
    club = Club.load()
    data = {"name": club.name, "short_name": club.short_name, "guest_privacy_text": "Neuer Text"}
    assert client_for("club_head").post(url, data).status_code == 403
    assert client_for("club_admin").post(url, data).status_code == 302
    assert Club.load().guest_privacy_text == "Neuer Text"


def test_pending_not_counted_not_visible(turnen, users):
    event = welcome(turnen, capacity=1)
    occ = occurrence(event)
    post(event, [occ])
    guest = Person.objects.get(guest_profile__isnull=False)
    assert registration.taken(occ) == 0 and registration.waiting(occ) == 0
    first = member(turnen, first="Ben")
    found = registration.register(occ, first, user_of(first), answers={})
    assert found.status == ParticipationStatus.REGISTERED
    assert guest.pk not in {item.person.pk for item in participants.participants(occ)}
    # Eine unbestätigte Teilnahme macht den Termin nicht sichtbar und zählt nicht als Anmeldung.
    outsider = member(first="Olga")
    participation(occ, outsider, status=ParticipationStatus.PENDING)
    assert not visibility.person_occurrences(outsider).filter(pk=occ.pk).exists()
    assert not visibility.can_view_occurrence(user_of(outsider), occ)
    found.delete()
    assert not services.has_registrations(event)
    assert not Participation(status=ParticipationStatus.PENDING).is_active
    html = client_of(users["turnen_head"]).get(reverse("occurrence_participants", args=[occ.pk])).content.decode()
    assert "Gina" not in html


def test_unconfirmed_deleted_after_24h(turnen, users):
    event = welcome(turnen)
    occ = occurrence(event)
    post(event, [occ])
    post(event, [occ], first_name="Frida")
    post(event, [occ], first_name="Bea")
    old, fresh, confirmed = Person.objects.filter(guest_profile__isnull=False).order_by("pk")
    guests.confirm(confirmed.guest_profile)
    GuestProfile.objects.filter(person__in=[old, confirmed]).update(created_at=timezone.now() - timedelta(hours=25))
    added = guests.add_guest(
        occ, {"first_name": "Erik", "last_name": "Gast", "birth_date": BIRTH, "consent": True}, users["turnen_head"]
    )
    GuestProfile.objects.filter(person=added.person).update(created_at=timezone.now() - timedelta(days=3))
    GuestSignupLog.objects.create(ip_hash="x", created_at=timezone.now() - timedelta(days=2))
    old_pk = old.pk
    assert AuditEntry.objects.filter(person_id=old_pk).exists()

    guests.cleanup_unconfirmed()

    assert not Person.objects.filter(pk=old_pk).exists()
    assert not Participation.objects.filter(person_id=old_pk).exists()
    assert not RoleAssignment.objects.filter(person_id=old_pk).exists()
    # Nur der neutrale Eintrag über das Löschen bleibt (Ruling R11).
    assert list(AuditEntry.objects.filter(person_id=old_pk).values_list("action", flat=True)) == [
        "guest_unconfirmed_delete"
    ]
    assert Person.objects.filter(pk__in=[fresh.pk, confirmed.pk, added.person.pk]).count() == 3
    assert GuestSignupLog.objects.filter(ip_hash="x").count() == 0
    assert GuestSignupLog.objects.count() == 3


def test_cleanup_job_registered():
    from portal.core import scheduler

    assert guests.cleanup_unconfirmed_job in scheduler._periodic


def test_signup_birth_date_and_answers_stored(turnen):
    from portal.events.models import EventQuestion

    event = welcome(turnen)
    question = EventQuestion.objects.create(event=event, label="T-Shirt-Größe", required=True)
    occ = occurrence(event)
    response = post(event, [occ])
    assert response.context["form"].errors or response.context["answers"].errors
    post(event, [occ], **{f"q{question.pk}": "M", "note": "komme später"})
    found = Participation.objects.get(occurrence=occ)
    assert found.answers == {f"q{question.pk}": "M"} and found.note == "komme später"
    assert found.person.birth_date == date(2014, 4, 1)


def test_pending_treated_like_cancelled_in_agenda_and_schedules(turnen):
    from datetime import time as clock

    from portal.events import agenda, schedules
    from portal.events.models import Schedule

    event = welcome(turnen)
    occ = occurrence(event)
    person = member(turnen, first="Ben")
    user = user_of(person)
    participation(occ, person, status=ParticipationStatus.PENDING)
    (row,) = agenda.occurrence_rows(user, occ)
    assert row.status == "" and row.action == "register"
    # Ein Termin aus einem Zeitplan mit nur einer unbestätigten Teilnahme gilt als unberührt.
    schedule = Schedule.objects.create(
        event=event, weekday=0, start_time=clock(18), end_time=clock(19), valid_from=date(2026, 1, 1)
    )
    occ.schedule = schedule
    occ.save()
    assert not schedules.is_touched(occ)


def test_signup_requires_birth_date(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    response = post(event, [occ], birth_date="")
    assert "birth_date" in response.context["form"].errors
    data = {"first_name": "Gina", "last_name": "Gast", "email": "g@example.org", "consent": True, "occurrences": [occ]}
    with pytest.raises(ValidationError, match="Geburtsdatum"):
        guests.signup(event, data, ip="203.0.113.9")
    assert not Person.objects.filter(guest_profile__isnull=False).exists()


def test_add_guest_requires_birth_date(turnen, users, client_for):
    event = welcome(turnen)
    occ = occurrence(event)
    with pytest.raises(ValidationError, match="Geburtsdatum"):
        guests.add_guest(occ, {"first_name": "Erik", "last_name": "Gast", "consent": True}, users["turnen_head"])
    response = client_for("turnen_head").post(
        reverse("occurrence_guest_add", args=[occ.pk]), {"first_name": "Erik", "last_name": "Gast", "consent": "on"}
    )
    assert response.status_code == 200 and "birth_date" in response.context["form"].errors
    assert not Person.objects.filter(guest_profile__isnull=False).exists()


def _age(profile, hours=25):
    GuestProfile.objects.filter(pk=profile.pk).update(created_at=timezone.now() - timedelta(hours=hours))


def test_cleanup_deletes_link_guest_after_cancel_or_event_deletion(turnen, users):
    event = welcome(turnen)
    occ = occurrence(event)
    post(event, [occ])
    cancelled = Person.objects.get(guest_profile__isnull=False)
    guests.cancel(cancelled.guest_profile, Participation.objects.get(person=cancelled).pk)
    assert Participation.objects.get(person=cancelled).status == ParticipationStatus.CANCELLED
    other_event = welcome(turnen)
    post(other_event, [occurrence(other_event)], first_name="Frida")
    orphan = Person.objects.get(first_name="Frida")
    services.delete_event(other_event, users["turnen_head"])
    assert not Participation.objects.filter(person=orphan).exists()
    added = guests.add_guest(
        occ, {"first_name": "Erik", "last_name": "Gast", "birth_date": BIRTH, "consent": True}, users["turnen_head"]
    )
    registration.unregister(added, users["turnen_head"], force=True)
    for person in (cancelled, orphan, added.person):
        _age(person.guest_profile)

    guests.cleanup_unconfirmed()

    assert not Person.objects.filter(pk__in=[cancelled.pk, orphan.pk]).exists()
    assert Person.objects.filter(pk=added.person.pk).exists()


def test_pending_guest_not_editable_by_leaders(turnen, users, client_for):
    event = welcome(turnen)
    occ = occurrence(event)
    post(event, [occ])
    guest = Person.objects.get(guest_profile__isnull=False)
    assert not guests.can_edit_guest(users["turnen_head"], guest)
    url = reverse("occurrence_guest_edit", args=[occ.pk, guest.pk])
    assert client_for("turnen_head").get(url).status_code == 404
    guests.confirm(guest.guest_profile)
    assert guests.can_edit_guest(users["turnen_head"], guest)
    assert client_for("turnen_head").get(url).status_code == 200
