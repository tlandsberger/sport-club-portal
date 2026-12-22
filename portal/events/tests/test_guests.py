"""Gäste als Personen: Eintragen durch Übungsleiter und Leitung, Zielgruppen, Rechte, Daten (Spec 6.11)."""

from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from portal.core.models import Area, AuditEntry
from portal.events import guests, hooks, participants, registration, targeting
from portal.events.models import GuestProfile, ParticipationStatus, TargetMode
from portal.events.registration import RegistrationError
from portal.people import rights
from portal.people.models import (
    ClubMembership,
    DepartmentProfile,
    FieldDefinition,
    FieldOption,
    FieldType,
    Person,
    RoleAssignment,
    RoleKind,
)
from portal.people.services import MembershipError, assign_role

from .factories import client_of, event_of, function_of, group, member, occurrence, participation, user_of

pytestmark = pytest.mark.django_db


def welcome(department=None, **fields):
    event = event_of(department)
    event.guests_welcome = True
    for name, value in fields.items():
        setattr(event, name, value)
    event.save()
    return event


def data(**extra):
    values = {
        "first_name": "Gina",
        "last_name": "Gast",
        "birth_date": date(2014, 4, 1),
        "gender": "w",
        "email": "gina@example.org",
        "phone": "0170 111",
        "home_club": "SV Nachbarort",
        "emergency_contact": "Mutter, 0170 222",
        "guardians": "Gerda Gast",
        "consent": True,
    }
    values.update(extra)
    return values


def lead_trainer(occ, department):
    """Benutzer eines Übungsleiters mit Funktion am Termin."""
    person = member(department, first="Tara")
    RoleAssignment.objects.create(person=person, kind=RoleKind.TRAINER, department=department)
    participation(occ, person, function=function_of(department))
    return user_of(person)


def test_add_guest_creates_person_role_profile_participation(turnen, users, django_capture_on_commit_callbacks):
    occ = occurrence(welcome(turnen))
    head = users["turnen_head"]
    calls = []
    hooks.connect("guest_added", lambda **kwargs: calls.append(kwargs))
    with django_capture_on_commit_callbacks(execute=True):
        found = guests.add_guest(occ, data(note="kommt mit Vater"), head)
    person = found.person
    assert (person.first_name, person.last_name, person.birth_date, person.gender) == (
        "Gina",
        "Gast",
        date(2014, 4, 1),
        "w",
    )
    assert (person.email, person.phone) == ("gina@example.org", "0170 111")
    assert RoleAssignment.objects.filter(person=person, kind=RoleKind.GUEST, department=turnen).exists()
    profile = GuestProfile.objects.get(person=person)
    assert (profile.home_club, profile.emergency_contact, profile.guardians) == (
        "SV Nachbarort",
        "Mutter, 0170 222",
        "Gerda Gast",
    )
    assert profile.consent_at is not None and profile.confirmed_at is None
    assert len(profile.token) >= 24
    assert found.status == ParticipationStatus.REGISTERED
    assert found.exception_by == head and found.note == "kommt mit Vater"
    assert guests.is_guest(person) and not hasattr(person, "user")
    assert not guests.is_guest(users["trainer"].person)
    assert calls == [{"participation": found, "by": head}]
    # Zweiter Gast: eigener Schlüssel
    other = guests.add_guest(occ, data(first_name="Gero", email=""), head)
    assert other.person.pk != person.pk
    assert GuestProfile.objects.get(person=other.person).token != profile.token


def test_add_guest_requires_consent_and_name(turnen, users):
    occ = occurrence(welcome(turnen))
    before = Person.objects.count()
    with pytest.raises(ValidationError):
        guests.add_guest(occ, data(consent=False), users["turnen_head"])
    with pytest.raises(ValidationError):
        guests.add_guest(occ, data(last_name=" "), users["turnen_head"])
    assert Person.objects.count() == before


def test_add_guest_only_when_welcome(turnen, users, client_for):
    occ = occurrence(event_of(turnen))
    before = Person.objects.count()
    with pytest.raises(RegistrationError):
        guests.add_guest(occ, data(), users["turnen_head"])
    assert Person.objects.count() == before
    detail = client_for("turnen_head").get(reverse("occurrence_detail", args=[occ.pk])).text
    assert "Gast eintragen" not in detail
    assert client_for("turnen_head").get(reverse("occurrence_guest_add", args=[occ.pk])).status_code == 403
    occ.event.guests_welcome = True
    occ.event.save()
    detail = client_for("turnen_head").get(reverse("occurrence_detail", args=[occ.pk])).text
    assert "Gast eintragen" in detail and reverse("occurrence_guest_add", args=[occ.pk]) in detail
    # Abgesagter Termin: kein Eintragen
    occ.cancelled_at = occ.starts_at
    occ.save()
    with pytest.raises(RegistrationError):
        guests.add_guest(occ, data(), users["turnen_head"])


def test_add_guest_rights(turnen, athletics, users, client_for):
    occ = occurrence(welcome(turnen))
    url = reverse("occurrence_guest_add", args=[occ.pk])
    post = {key: value for key, value in data().items() if key != "birth_date"} | {"birth_date": "2014-04-01"}
    trainer = lead_trainer(occ, turnen)
    page = client_of(trainer).get(url)
    assert page.status_code == 200
    assert "Der Gast ist mit dem Datenschutzhinweis einverstanden" in page.text
    response = client_of(trainer).post(url, post)
    assert response.status_code == 302
    assert Person.objects.filter(first_name="Gina", last_name="Gast").count() == 1
    assert client_for("turnen_head").post(url, post | {"first_name": "Gesa"}).status_code == 302
    assert Person.objects.filter(first_name="Gesa").exists()
    # Ohne Haken: Formular mit Fehler, nichts angelegt
    response = client_for("turnen_head").post(url, post | {"first_name": "Gunda", "consent": ""})
    assert response.status_code == 200 and not Person.objects.filter(first_name="Gunda").exists()
    # Mitglied ohne Funktion: sieht den Termin, darf nicht eintragen
    plain = user_of(member(turnen, first="Mira"))
    assert client_of(plain).get(url).status_code == 403
    assert client_of(plain).post(url, post).status_code == 403
    with pytest.raises(PermissionDenied):
        guests.add_guest(occ, data(), plain)
    # Außerhalb der Sicht
    assert client_for("athletics_member").get(url).status_code == 404
    # Übungsleiter ohne Funktion an diesem Termin
    assert client_for("trainer").get(url).status_code == 403
    detail = client_of(plain).get(reverse("occurrence_detail", args=[occ.pk])).text
    assert "Gast eintragen" not in detail


def test_add_guest_as_exception_after_close_over_capacity_and_off_target(turnen, users):
    event = welcome(turnen, capacity=1, target_mode=TargetMode.REQUIRED)
    group(event, min_age=30)
    occ = occurrence(event, days=-1)  # Anmeldung geschlossen
    participation(occ, member(turnen))
    found = guests.add_guest(occ, data(), users["turnen_head"])
    assert found.status == ParticipationStatus.REGISTERED and found.off_target
    assert registration.taken(occ) == 2


def test_guest_matching_ignores_base_circle_but_age_gender_fields(turnen, athletics, users):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.CHOICE)
    low = FieldOption.objects.create(field=level, label="Anfänger", position=1)
    high = FieldOption.objects.create(field=level, label="Profi", position=2)
    event = welcome(turnen)
    event.registration_fields.add(level)
    group(event, min_age=10, max_age=14, genders=["w"], field_criteria={str(level.pk): {"options": [low.pk]}})
    occ = occurrence(event, day=date(2026, 6, 1))
    guest = guests.add_guest(occ, data(birth_date=date(2014, 1, 1)), users["turnen_head"]).person
    assert targeting.match(occ, guest) == targeting.Match.MAYBE  # Feldwert fehlt
    DepartmentProfile.objects.update_or_create(
        person=guest, department=turnen, defaults={"values": {level.key: low.pk}}
    )
    assert targeting.match(occ, guest) == targeting.Match.YES
    DepartmentProfile.objects.filter(person=guest).update(values={level.key: high.pk})
    assert targeting.match(occ, guest) == targeting.Match.NO
    DepartmentProfile.objects.filter(person=guest).update(values={level.key: low.pk})
    guest.gender = "m"
    guest.save()
    assert targeting.match(occ, guest) == targeting.Match.NO
    guest.gender = "w"
    guest.birth_date = date(2000, 1, 1)
    guest.save()
    assert targeting.match(occ, guest) == targeting.Match.NO
    guest.birth_date = date(2014, 1, 1)
    guest.save()
    # Ohne „Gäste willkommen“ passt der Gast nicht
    event.guests_welcome = False
    event.save()
    assert targeting.match(occ, guest) == targeting.Match.NO
    event.guests_welcome = True
    event.save()
    # Nur Gäste des Veranstalters; Fremde ohne Mitgliedschaft passen nie
    stranger = Person.objects.create(first_name="Sven", birth_date=date(2014, 1, 1), gender="w")
    assert targeting.match(occ, stranger) == targeting.Match.NO
    assign_role_guest = RoleAssignment.objects.create(person=stranger, kind=RoleKind.GUEST, department=athletics)
    assert targeting.match(occ, stranger) == targeting.Match.NO
    assign_role_guest.delete()
    # Vereinsveranstaltung: Abteilungs-Kriterium gilt für Gäste nicht
    club_event = welcome(None)
    group(club_event, max_age=14).departments.set([athletics])
    club_occ = occurrence(club_event, day=date(2026, 6, 1))
    club_guest = guests.add_guest(club_occ, data(birth_date=date(2014, 1, 1)), users["club_head"]).person
    assert targeting.match(club_occ, club_guest) == targeting.Match.YES
    # Fragt die Veranstaltung Felder ab, landen sie im Abteilungsprofil des Veranstalters
    answered = guests.add_guest(occ, data(answers={f"f{level.pk}": str(low.pk)}), users["turnen_head"])
    assert DepartmentProfile.objects.get(person=answered.person, department=turnen).values == {level.key: low.pk}
    assert not answered.off_target


def test_guest_counts_to_capacity(turnen, users):
    event = welcome(turnen, capacity=1)
    occ = occurrence(event)
    guests.add_guest(occ, data(), users["turnen_head"])
    assert registration.taken(occ) == 1
    person = member(turnen)
    found = registration.register(occ, person, user_of(person), answers={})
    assert found.status == ParticipationStatus.WAITLIST


def test_department_persons_include_guests_of_own_events_only(turnen, athletics, users):
    turnen_guest = guests.add_guest(occurrence(welcome(turnen)), data(), users["turnen_head"]).person
    club_guest = guests.add_guest(occurrence(welcome(None)), data(first_name="Clara"), users["club_head"]).person
    turnen_persons = set(rights.department_persons(turnen).values_list("pk", flat=True))
    athletics_persons = set(rights.department_persons(athletics).values_list("pk", flat=True))
    assert turnen_guest.pk in turnen_persons and turnen_guest.pk not in athletics_persons
    assert club_guest.pk not in turnen_persons and club_guest.pk not in athletics_persons
    assert rights.can_view_person(users["turnen_head"], turnen_guest)
    assert not rights.can_view_person(users["turnen_head"], club_guest)
    # Eine Rolle Gast allein (ohne Teilnahme an einer Veranstaltung der Abteilung) zählt nicht
    lonely = Person.objects.create(first_name="Lone")
    RoleAssignment.objects.create(person=lonely, kind=RoleKind.GUEST, department=athletics)
    assert not rights.department_persons(athletics).filter(pk=lonely.pk).exists()


def test_guest_role_not_assignable(turnen, users):
    guest = guests.add_guest(occurrence(welcome(turnen)), data(), users["turnen_head"]).person
    for name in ("club_admin", "turnen_head"):
        kinds = {kind for kind, _department in rights.assignable_roles(users[name], guest)}
        assert RoleKind.GUEST not in kinds, name
    with pytest.raises(MembershipError):
        assign_role(member(turnen), RoleKind.GUEST, turnen, by=None)
    role = RoleAssignment.objects.get(person=guest, kind=RoleKind.GUEST)
    assert not rights.can_remove_role(users["club_admin"], role)
    assert str(RoleKind.GUEST.label) == "Gast"


def test_trainer_may_edit_guest_core_data_not_member(turnen, users, client_for):
    occ = occurrence(welcome(turnen))
    trainer = lead_trainer(occ, turnen)
    guest = guests.add_guest(occ, data(), users["turnen_head"]).person
    regular = member(turnen, first="Mona")
    participation(occ, regular)
    assert guests.can_edit_guest(trainer, guest)
    assert guests.can_edit_guest(users["turnen_head"], guest)
    assert not guests.can_edit_guest(trainer, regular)
    assert not guests.can_edit_guest(users["trainer"], guest)  # ohne Funktion am Termin
    assert not guests.can_edit_guest(users["athletics_member"], guest)
    guests.update_guest(guest, {"last_name": "Neu", "home_club": "TV Anderswo", "email": "neu@example.org"}, trainer)
    guest.refresh_from_db()
    assert guest.last_name == "Neu" and guest.email == "neu@example.org"
    assert GuestProfile.objects.get(person=guest).home_club == "TV Anderswo"
    with pytest.raises(PermissionDenied):
        guests.update_guest(regular, {"last_name": "Nein"}, trainer)
    regular.refresh_from_db()
    assert regular.last_name == "Muster"
    # Über die Oberfläche
    url = reverse("occurrence_guest_edit", args=[occ.pk, guest.pk])
    page = client_of(trainer).get(url)
    assert page.status_code == 200 and "TV Anderswo" in page.text
    response = client_of(trainer).post(
        url,
        {
            "first_name": "Gina",
            "last_name": "Neuer",
            "birth_date": "2014-04-01",
            "gender": "w",
            "email": "neu@example.org",
            "phone": "",
            "home_club": "TV Anderswo",
            "emergency_contact": "Vater",
            "guardians": "",
        },
    )
    assert response.status_code == 302
    guest.refresh_from_db()
    assert guest.last_name == "Neuer" and GuestProfile.objects.get(person=guest).emergency_contact == "Vater"
    assert client_of(trainer).get(reverse("occurrence_guest_edit", args=[occ.pk, regular.pk])).status_code == 403
    assert client_for("trainer").get(url).status_code == 403
    assert client_for("athletics_member").get(url).status_code == 404
    other = member(turnen, first="Otto")
    assert client_of(trainer).get(reverse("occurrence_guest_edit", args=[occ.pk, other.pk])).status_code == 404
    # Ist der Gast eingetreten, pflegt der Verein die Daten
    ClubMembership.objects.create(person=guest, joined_on=date(2026, 1, 1))
    assert not guests.can_edit_guest(trainer, guest)


def test_trainer_edit_window_ends(turnen, users):
    occ = occurrence(welcome(turnen), days=-20)
    trainer = lead_trainer(occ, turnen)
    guest = guests.add_guest(occ, data(), users["turnen_head"]).person
    assert not guests.can_edit_guest(trainer, guest)  # 14 Tage nach dem Termin vorbei
    assert guests.can_edit_guest(users["turnen_head"], guest)


def test_participants_show_guest_emergency_and_guardians(turnen, users, client_for):
    occ = occurrence(welcome(turnen))
    guest = guests.add_guest(occ, data(), users["turnen_head"]).person
    participation(occ, member(turnen, first="Mona"))
    found = {entry.person.pk: entry for entry in participants.participants(occ)}
    entry = found[guest.pk]
    assert entry.guest and entry.guest_editable
    assert entry.home_club == "SV Nachbarort"
    assert entry.emergency_contact == "Mutter, 0170 222"
    assert entry.guardians == "Gerda Gast"
    assert not any(item.guest for pk, item in found.items() if pk != guest.pk)
    text = client_for("turnen_head").get(reverse("occurrence_participants", args=[occ.pk])).text
    assert "Mutter, 0170 222" in text and "Gerda Gast" in text and "SV Nachbarort" in text
    assert reverse("occurrence_guest_edit", args=[occ.pk, guest.pk]) in text
    assert reverse("occurrence_guest_add", args=[occ.pk]) in text


def test_audit_guest_created_updated(turnen, users):
    occ = occurrence(welcome(turnen))
    head = users["turnen_head"]
    guest = guests.add_guest(occ, data(), head).person
    actions = set(AuditEntry.objects.filter(person_id=guest.pk).values_list("action", flat=True))
    assert {"person_create", "role_assign", "guest_create", "participation_exception"} <= actions
    created = AuditEntry.objects.get(person_id=guest.pk, action="guest_create")
    assert created.area == Area.EVENTS and created.actor == head
    assert created.changes["Heimatverein"] == [None, "SV Nachbarort"]
    assert "token" not in str(created.changes).lower()
    guests.update_guest(guest, {"phone": "0170 999", "guardians": "Gerd Gast"}, head)
    person_update = AuditEntry.objects.get(person_id=guest.pk, action="person_update")
    assert person_update.changes["Telefon"] == ["0170 111", "0170 999"]
    guest_update = AuditEntry.objects.get(person_id=guest.pk, action="guest_update")
    assert guest_update.changes["Erziehungsberechtigte"] == ["Gerda Gast", "Gerd Gast"]
    # Ohne Änderung kein Eintrag
    guests.update_guest(guest, {"phone": "0170 999"}, head)
    assert AuditEntry.objects.filter(person_id=guest.pk, action__in=["person_update", "guest_update"]).count() == 2


def test_event_form_guests_welcome(turnen, users, client_for):
    page = client_for("turnen_head").get(reverse("event_create") + f"?veranstalter={turnen.pk}").text
    assert 'name="guests_welcome"' in page and "Gäste willkommen" in page
    event = event_of(turnen)
    edit = reverse("event_edit", args=[event.pk])
    assert 'name="guests_welcome"' in client_for("turnen_head").get(edit).text
    response = client_for("turnen_head").post(
        edit, {"title": "Training", "target_mode": "required", "guests_welcome": "on"}
    )
    assert response.status_code == 302
    event.refresh_from_db()
    assert event.guests_welcome
    assert AuditEntry.objects.filter(action="event_update", changes__has_key="Gäste willkommen").exists()


# Fix-Runde 1: Gäste zählen für Abteilungen nur zur Sicht (Ruling R3)


def test_department_cannot_invite_pure_guest(turnen, users, client_for):
    guest = guests.add_guest(occurrence(welcome(turnen)), data(), users["turnen_head"]).person
    invite = reverse("people:invite", args=[guest.pk])
    detail = reverse("people:detail", args=[guest.pk])
    assert rights.can_view_person(users["turnen_head"], guest)
    assert not rights.is_within_scope(users["turnen_head"], guest)
    assert not rights.can_invite(users["turnen_head"], guest)
    assert not rights.can_manage_access(users["turnen_head"], guest)
    page = client_for("turnen_head").get(detail)
    assert page.status_code == 200 and invite not in page.text
    assert client_for("turnen_head").get(invite).status_code == 403
    assert rights.can_invite(users["club_head"], guest)
    assert invite in client_for("club_head").get(detail).text
    assert client_for("club_head").get(invite).status_code == 200


def test_department_cannot_assign_roles_or_link_pure_guest(turnen, users, child):
    guest = guests.add_guest(occurrence(welcome(turnen)), data(), users["turnen_head"]).person
    assert rights.assignable_roles(users["turnen_head"], guest) == []
    assert (RoleKind.TRAINER, turnen) in rights.assignable_roles(users["club_admin"], guest)
    assert not rights.linkable_representatives(users["turnen_head"], child).filter(pk=guest.pk).exists()
    assert not rights.can_link_representation(users["turnen_head"], guest, child)
    assert rights.can_link_representation(users["club_head"], guest, child)
    # Ein Abteilungsmitglied bleibt für die Abteilung erreichbar
    regular = member(turnen, first="Mona")
    assert (RoleKind.TRAINER, turnen) in rights.assignable_roles(users["turnen_head"], regular)


def test_guest_with_other_ties_is_not_edited_as_guest(turnen, users, child):
    from portal.accounts.models import Invitation
    from portal.people.models import DepartmentMembership, Representation

    occ = occurrence(welcome(turnen))
    head = users["turnen_head"]

    def fresh(first):
        return guests.add_guest(occ, data(first_name=first), head).person

    plain = fresh("Paula")
    assert guests.can_edit_guest(head, plain)
    representative = fresh("Rita")
    Representation.objects.create(representative=representative, represented=child)
    with_role = fresh("Rolf")
    RoleAssignment.objects.create(person=with_role, kind=RoleKind.TRAINER, department=turnen)
    in_department = fresh("Dora")
    DepartmentMembership.objects.create(person=in_department, department=turnen, joined_on=date(2026, 1, 1))
    invited = fresh("Ines")
    Invitation.objects.create(person=invited, email="ines@example.org")
    for person in (representative, with_role, in_department, invited):
        assert not guests.can_edit_guest(head, person), person.first_name
        with pytest.raises(PermissionDenied):
            guests.update_guest(person, {"last_name": "Nein"}, head)
    assert guests.editable_ids([plain.pk, representative.pk, with_role.pk, in_department.pk, invited.pk]) == {plain.pk}


def test_role_admin_rejects_guest(turnen, users):
    from portal.people.admin import RoleAssignmentForm

    person = member(turnen)
    form = RoleAssignmentForm({"person": person.pk, "kind": RoleKind.GUEST, "department": turnen.pk})
    assert not form.is_valid() and "kind" in form.errors
    guest = guests.add_guest(occurrence(welcome(turnen)), data(), users["turnen_head"]).person
    role = RoleAssignment.objects.get(person=guest, kind=RoleKind.GUEST)
    unchanged = RoleAssignmentForm({"person": guest.pk, "kind": RoleKind.GUEST, "department": turnen.pk}, instance=role)
    assert unchanged.is_valid(), unchanged.errors


def test_fields_of_former_guest_follow_normal_rules(turnen, users):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.CHOICE)
    low = FieldOption.objects.create(field=level, label="Anfänger", position=1)
    event = welcome(turnen)
    event.registration_fields.add(level)
    head = users["turnen_head"]
    guest = guests.add_guest(occurrence(event), data(), head).person
    ClubMembership.objects.create(person=guest, joined_on=date(2026, 1, 1))  # eingetreten, aber nicht in Turnen
    registration.register(occurrence(event, days=8), guest, head, answers={f"f{level.pk}": str(low.pk)}, exception=True)
    assert not DepartmentProfile.objects.filter(person=guest, department=turnen).exists()


def test_department_guests_only_active_participations(turnen, users):
    occ = occurrence(welcome(turnen))
    found = guests.add_guest(occ, data(), users["turnen_head"])
    assert rights.department_persons(turnen).filter(pk=found.person_id).exists()
    registration.unregister(found, users["turnen_head"], force=True)
    assert not rights.department_persons(turnen).filter(pk=found.person_id).exists()
