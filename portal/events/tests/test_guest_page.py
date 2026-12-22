"""Persönliche Gast-Seite: bestätigen nur per POST, absagen, weitere Termine, eigene Daten (Spec 6.11)."""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.events import guests
from portal.events.models import GuestProfile, Participation, ParticipationStatus
from portal.people.models import DepartmentProfile, FieldDefinition, FieldType

from .factories import event_of, member, occurrence, participation

pytestmark = pytest.mark.django_db

BIRTH = date(2014, 4, 1)


@pytest.fixture(autouse=True)
def privacy_text(db):
    club = Club.load()
    club.guest_privacy_text = "Datenschutz für Gäste."
    club.save()


def welcome(department=None, **fields):
    event = event_of(department)
    event.guests_welcome = True
    for name, value in fields.items():
        setattr(event, name, value)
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


def test_get_on_guest_page_confirms_nothing(turnen, django_capture_on_commit_callbacks):
    event = welcome(turnen)
    occ = occurrence(event)
    profile = signup(event, [occ])
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        response = Client().get(page(profile))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Anmeldung bestätigen" in html and 'method="post"' in html
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    profile.refresh_from_db()
    assert profile.confirmed_at is None
    assert Participation.objects.get(person=profile.person).status == ParticipationStatus.PENDING
    assert mail.outbox == []


def test_post_confirm_registers_and_sends_ics(turnen, django_capture_on_commit_callbacks):
    event = welcome(turnen, capacity=1)
    occ = occurrence(event)
    full = occurrence(event, days=8)
    participation(full, member(turnen, first="Ben"))
    profile = signup(event, [occ, full])
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        response = Client().post(page(profile), {"action": "confirm"})
    assert response.status_code == 302
    profile.refresh_from_db()
    assert profile.confirmed_at is not None
    rows = {row.occurrence_id: row.status for row in Participation.objects.filter(person=profile.person)}
    assert rows == {occ.pk: ParticipationStatus.REGISTERED, full.pk: ParticipationStatus.WAITLIST}
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["gina@example.org"]
    assert page(profile) in message.body
    name, content, mimetype = message.attachments[0]
    assert mimetype.startswith("text/calendar") and name.endswith(".ics")
    text = content.decode() if isinstance(content, bytes) else content
    assert f"termin-{occ.pk}-gast-{profile.person_id}" in text
    # Ein zweites Bestätigen ändert nichts und schickt nichts.
    with django_capture_on_commit_callbacks(execute=True):
        Client().post(page(profile), {"action": "confirm"})
    assert len(mail.outbox) == 1


def test_confirm_skips_occurrences_no_longer_open(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    later = occurrence(event, days=8)
    profile = signup(event, [occ, later])
    later.cancelled_at = timezone.now()
    later.save()
    guests.confirm(profile)
    rows = {row.occurrence_id: row.status for row in Participation.objects.filter(person=profile.person)}
    assert rows == {occ.pk: ParticipationStatus.REGISTERED, later.pk: ParticipationStatus.CANCELLED}


def test_guest_cancel_until_deadline(turnen):
    event = welcome(turnen, capacity=1)
    occ = occurrence(event)
    profile = signup(event, [occ])
    guests.confirm(profile)
    waiting = member(turnen, first="Ben")
    queued = participation(occ, waiting, status=ParticipationStatus.WAITLIST)
    own = Participation.objects.get(person=profile.person, occurrence=occ)

    response = Client().post(page(profile), {"action": "cancel", "participation": own.pk})
    assert response.status_code == 302
    own.refresh_from_db()
    queued.refresh_from_db()
    assert own.status == ParticipationStatus.CANCELLED
    assert queued.status == ParticipationStatus.REGISTERED

    # Nach dem Anmeldeschluss nicht mehr
    later = occurrence(event, days=8)
    other = signup(event, [later], first_name="Frida")
    guests.confirm(other)
    later.registration_closes_at = timezone.now() - timedelta(minutes=5)
    later.save()
    row = Participation.objects.get(person=other.person, occurrence=later)
    response = Client().post(page(other), {"action": "cancel", "participation": row.pk}, follow=True)
    row.refresh_from_db()
    assert row.status == ParticipationStatus.REGISTERED
    assert "Anmeldeschluss" in response.content.decode()


def test_guest_cannot_cancel_foreign_participation(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    profile = signup(event, [occ])
    foreign = participation(occ, member(turnen, first="Ben"))
    response = Client().post(page(profile), {"action": "cancel", "participation": foreign.pk})
    assert response.status_code == 404
    foreign.refresh_from_db()
    assert foreign.status == ParticipationStatus.REGISTERED


def test_guest_registers_further_occurrence(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    further = occurrence(event, days=14)
    foreign = occurrence(welcome(turnen), days=15)
    profile = signup(event, [occ])

    # Erst nach der Bestätigung
    response = Client().post(page(profile), {"action": "register", "occurrence": further.pk})
    assert not Participation.objects.filter(person=profile.person, occurrence=further).exists()

    guests.confirm(profile)
    html = Client().get(page(profile)).content.decode()
    assert "Weitere Termine" in html
    response = Client().post(page(profile), {"action": "register", "occurrence": further.pk})
    assert response.status_code == 302
    row = Participation.objects.get(person=profile.person, occurrence=further)
    assert row.status == ParticipationStatus.REGISTERED
    response = Client().post(page(profile), {"action": "register", "occurrence": foreign.pk})
    assert response.status_code == 404
    assert not Participation.objects.filter(person=profile.person, occurrence=foreign).exists()


def test_guest_edits_own_data(turnen):
    level = FieldDefinition.objects.create(
        department=turnen, key="stufe", label="Stufe", type=FieldType.NUMBER, self_editable=True
    )
    hidden = FieldDefinition.objects.create(
        department=turnen, key="intern", label="Intern", type=FieldType.TEXT, self_editable=False
    )
    event = welcome(turnen)
    occ = occurrence(event)
    profile = signup(event, [occ])
    url = reverse("guest_data", args=[profile.token])
    response = Client().get(url)
    assert response.status_code == 200
    assert f"f{level.pk}" in response.context["form"].fields
    assert f"f{hidden.pk}" not in response.context["form"].fields
    response = Client().post(
        url,
        {
            "first_name": "Gina",
            "last_name": "Neu",
            "birth_date": "2014-04-01",
            "email": "neu@example.org",
            "phone": "0170 999",
            "home_club": "TSV Musterstadt",
            "emergency_contact": "Vater",
            "guardians": "",
            f"f{level.pk}": "3",
        },
    )
    assert response.status_code == 302
    person = profile.person
    person.refresh_from_db()
    profile.refresh_from_db()
    assert (person.last_name, person.email, person.phone) == ("Neu", "neu@example.org", "0170 999")
    assert (profile.home_club, profile.emergency_contact) == ("TSV Musterstadt", "Vater")
    assert DepartmentProfile.objects.get(person=person, department=turnen).values["stufe"] == "3"
    entries = AuditEntry.objects.filter(person_id=person.pk, actor__isnull=True)
    assert entries.filter(summary__contains="Gast-Seite").count() >= 2


def test_guest_token_survives_link_renewal(turnen, users):
    event = welcome(turnen)
    occ = occurrence(event)
    profile = signup(event, [occ])
    guests.renew_signup_link(event, users["turnen_head"])
    assert Client().get(page(profile)).status_code == 200


def test_unknown_guest_token_404():
    response = Client().get(reverse("guest_page", args=["gibt-es-nicht"]))
    assert response.status_code == 404
    assert Client().post(reverse("guest_page", args=["gibt-es-nicht"]), {"action": "confirm"}).status_code == 404


def test_further_occurrence_after_own_cancel_while_others_registered(turnen):
    event = welcome(turnen)
    occ = occurrence(event)
    later = occurrence(event, days=8)
    profile = signup(event, [occ, later])
    guests.confirm(profile)
    own = Participation.objects.get(person=profile.person, occurrence=later)
    guests.cancel(profile, own.pk)
    participation(later, member(turnen, first="Ben"))
    assert later in guests.further_occurrences(profile)
    response = Client().post(page(profile), {"action": "register", "occurrence": later.pk})
    assert response.status_code == 302
    own.refresh_from_db()
    assert own.status == ParticipationStatus.REGISTERED


def test_register_further_keeps_current_profile_values(turnen):
    from portal.events.models import EventQuestion

    level = FieldDefinition.objects.create(
        department=turnen, key="stufe", label="Stufe", type=FieldType.NUMBER, self_editable=True
    )
    event = welcome(turnen)
    event.registration_fields.add(level)
    question = EventQuestion.objects.create(event=event, label="Größe")
    occ = occurrence(event)
    later = occurrence(event, days=8)
    profile = signup(event, [occ], answers={f"f{level.pk}": "3", f"q{question.pk}": "M"})
    guests.confirm(profile)
    assert DepartmentProfile.objects.get(person=profile.person, department=turnen).values["stufe"] == "3"
    guests.update_own(profile, {f"f{level.pk}": "5"})
    row = guests.register_further(profile, later.pk)
    assert DepartmentProfile.objects.get(person=profile.person, department=turnen).values["stufe"] == "5"
    assert row.answers == {f"f{level.pk}": "5", f"q{question.pk}": "M"}


def test_self_edit_requires_birth_date(turnen):
    event = welcome(turnen)
    profile = signup(event, [occurrence(event)])
    url = reverse("guest_data", args=[profile.token])
    response = Client().post(url, {"first_name": "Gina", "last_name": "Gast", "email": "gina@example.org"})
    assert response.status_code == 200 and "birth_date" in response.context["form"].errors
    with pytest.raises(ValidationError):
        guests.update_own(profile, {"birth_date": None})
    profile.person.refresh_from_db()
    assert profile.person.birth_date == BIRTH
