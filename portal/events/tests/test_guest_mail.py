"""Mails an Gäste mit Kalenderdatei: Eintragen, Absage, Änderung, Nachrücken, Ferien (Spec 6.11)."""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone
from icalendar import Calendar

from portal.club.models import Club
from portal.events import calendar, guest_mail, guests, notices, registration, services
from portal.events.models import Participation, ParticipationStatus

from .factories import event_of, member, occurrence, participation, user_of

pytestmark = pytest.mark.django_db

BIRTH = date(2014, 4, 1)


@pytest.fixture(autouse=True)
def _registered(_isolated_hooks):
    notices.register_hooks()


@pytest.fixture(autouse=True)
def privacy_text(db):
    club = Club.load()
    club.guest_privacy_text = "Datenschutz für Gäste."
    club.save()


def welcome(department=None, **fields):
    event = event_of(department, title="Schnuppertraining")
    event.guests_welcome = True
    for name, value in fields.items():
        setattr(event, name, value)
    event.save()
    return event


def confirmed_guest(event, occurrences, **extra):
    values = {
        "first_name": "Gina",
        "last_name": "Gast",
        "birth_date": BIRTH,
        "email": "gina@example.org",
        "consent": True,
    }
    values.update(extra)
    person = guests.signup(event, {**values, "occurrences": occurrences}, ip="203.0.113.5")
    guests.confirm(person.guest_profile)
    mail.outbox.clear()
    return person


def ics_of(message):
    _name, content, mimetype = message.attachments[0]
    assert mimetype.startswith("text/calendar")
    return Calendar.from_ical(content)


def test_guest_ics_uid_and_cancelled(turnen):
    event = welcome(turnen, location="Halle 1")
    occ = occurrence(event)
    gone = occurrence(event, days=8)
    gone.cancelled_at = timezone.now()
    gone.save()
    person = confirmed_guest(event, [occ])
    data = calendar.guest_ics(person, [occ, gone])
    parsed = Calendar.from_ical(data)
    assert str(parsed["METHOD"]) == "PUBLISH"
    events = {str(item["UID"]): item for item in parsed.walk("VEVENT")}
    assert set(events) == {f"termin-{occ.pk}-gast-{person.pk}", f"termin-{gone.pk}-gast-{person.pk}"}
    first = events[f"termin-{occ.pk}-gast-{person.pk}"]
    assert first["DTSTART"].dt == occ.starts_at and first["DTSTART"].dt.utcoffset() == timedelta(0)
    assert first["DTEND"].dt == occ.ends_at
    assert str(first["LOCATION"]) == "Halle 1"
    assert str(first["SUMMARY"]) == "Schnuppertraining"
    assert reverse("guest_page", args=[person.guest_profile.token]) in str(first["URL"])
    cancelled = events[f"termin-{gone.pk}-gast-{person.pk}"]
    assert str(cancelled["STATUS"]) == "CANCELLED"
    assert str(first.get("STATUS", "CONFIRMED")) == "CONFIRMED"


def test_send_uses_organizer_branding_and_page_link(turnen, django_capture_on_commit_callbacks):
    turnen.display_name = "Turnabteilung Musterstadt"
    turnen.save()
    event = welcome(turnen)
    occ = occurrence(event)
    person = confirmed_guest(event, [occ])
    guest_mail.send(person, "Hallo", "Text der Mail.", department=turnen, ics=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    message = mail.outbox[0]
    assert message.to == [person.email]
    assert "Turnabteilung Musterstadt" in message.alternatives[0][0]
    assert reverse("guest_page", args=[person.guest_profile.token]) in message.body
    assert message.attachments


def test_guest_added_sends_mail_with_ics(turnen, users, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    data = {
        "first_name": "Erik",
        "last_name": "Gast",
        "birth_date": BIRTH,
        "email": "erik@example.org",
        "consent": True,
    }
    with django_capture_on_commit_callbacks(execute=True):
        found = guests.add_guest(occ, data, users["turnen_head"])
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["erik@example.org"]
    assert reverse("guest_page", args=[found.person.guest_profile.token]) in message.body
    uids = {str(item["UID"]) for item in ics_of(message).walk("VEVENT")}
    assert uids == {f"termin-{occ.pk}-gast-{found.person_id}"}


def test_guest_added_without_email_sends_nothing(turnen, users, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    with django_capture_on_commit_callbacks(execute=True):
        guests.add_guest(
            occ, {"first_name": "Erik", "last_name": "Gast", "birth_date": BIRTH, "consent": True}, users["turnen_head"]
        )
    assert mail.outbox == []


def test_guest_notices_cancel_change_promote_by_mail(turnen, users, django_capture_on_commit_callbacks):
    head = users["turnen_head"]
    event = welcome(turnen, capacity=1)
    occ = occurrence(event)
    confirmed_guest(event, [occ])

    with django_capture_on_commit_callbacks(execute=True):
        services.update_occurrence(occ, {"location": "Halle 2"}, head)
    assert len(mail.outbox) == 1
    assert "Geändert" in mail.outbox[0].subject
    assert mail.outbox[0].to == ["gina@example.org"]
    assert str(next(iter(ics_of(mail.outbox[0]).walk("VEVENT")))["LOCATION"]) == "Halle 2"

    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occ, head, reason="Halle gesperrt")
    assert len(mail.outbox) == 1
    assert "Abgesagt" in mail.outbox[0].subject and "Halle gesperrt" in mail.outbox[0].body
    assert str(next(iter(ics_of(mail.outbox[0]).walk("VEVENT")))["STATUS"]) == "CANCELLED"

    # Nachrücken
    later = occurrence(event, days=8)
    taker = member(turnen, first="Ben")
    taker_user = user_of(taker)
    first = registration.register(later, taker, taker_user, answers={})
    values = {
        "first_name": "Wanda",
        "last_name": "Gast",
        "birth_date": BIRTH,
        "email": "w@example.org",
        "consent": True,
    }
    waiting = guests.signup(event, {**values, "occurrences": [later]}, ip="198.51.100.1")
    guests.confirm(waiting.guest_profile)
    assert Participation.objects.get(person=waiting, occurrence=later).status == ParticipationStatus.WAITLIST
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        registration.unregister(first, taker_user)
    promoted = [message for message in mail.outbox if message.to == ["w@example.org"]]
    assert len(promoted) == 1 and "Nachgerückt" in promoted[0].subject
    assert promoted[0].attachments


def test_guest_closure_notice_per_occurrence(turnen, users, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    other = occurrence(event, days=8)
    person = confirmed_guest(event, [occ, other])
    with django_capture_on_commit_callbacks(execute=True):
        notices.closures_changed([(occ, "Herbstferien", "Herbstferien"), (other, "Herbstferien", "Herbstferien")], [])
    guest_messages = [message for message in mail.outbox if message.to == [person.email]]
    assert len(guest_messages) == 2
    assert all(message.attachments for message in guest_messages)


def test_pending_guest_gets_no_notices(turnen, users, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    guests.signup(
        event,
        {
            "first_name": "Gina",
            "last_name": "Gast",
            "birth_date": BIRTH,
            "email": "gina@example.org",
            "consent": True,
            "occurrences": [occ],
        },
        ip="203.0.113.5",
    )
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occ, users["turnen_head"])
    assert mail.outbox == []


def test_member_notices_unchanged(turnen, users, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    person = member(turnen, first="Ben")
    user_of(person)
    participation(occ, person)
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occ, users["turnen_head"])
    assert [message.to for message in mail.outbox] == [[person.user.email]]
    assert not mail.outbox[0].attachments


def test_mail_failure_does_not_break_signup(turnen, monkeypatch, django_capture_on_commit_callbacks):
    from django.core.mail import EmailMultiAlternatives

    def broken(self, fail_silently=False):
        raise OSError("Mail-Server nicht erreichbar")

    monkeypatch.setattr(EmailMultiAlternatives, "send", broken)
    event = welcome(turnen)
    occ = occurrence(event)
    values = {"first_name": "Gina", "last_name": "Gast", "birth_date": BIRTH, "email": "g@example.org"}
    with django_capture_on_commit_callbacks(execute=True):
        person = guests.signup(event, {**values, "consent": True, "occurrences": [occ]}, ip="203.0.113.5")
    assert person.pk and Participation.objects.filter(person=person).exists()
