"""Einwilligungen (Etappe 4b, Spec 5.1, 5.2, 5.4): Vorlagen, Zielgruppen, Einträge und Stand."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http import Http404
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.compliance import audience, catalog, consents, hints, rights, status
from portal.compliance.models import Audience, Channel, ConsentRecord, Kind, Template
from portal.core.models import AuditEntry
from portal.events.tests import factories as f
from portal.people.models import Person, RoleKind

pytestmark = pytest.mark.django_db

TEXT = "Geheimer Vorlagentext über Fotos"


def consent(department=None, audiences=(Audience.CLUB_MEMBERS,), name="Fotos"):
    data = {"kind": Kind.CONSENT, "name": name, "audience": list(audiences), "is_active": True}
    made = catalog.create_template(department, data, None)
    catalog.add_version(made, TEXT, True, None)
    return made


def adult():
    return date(timezone.localdate().year - 30, 1, 1)


def minor():
    return date(timezone.localdate().year - 15, 1, 1)


def grown(department=None, first="Ada"):
    """Volljähriges Vereinsmitglied (optional der Abteilung) mit eigenem Benutzer."""
    person = f.member(*([department] if department else []), first=first, birth=adult())
    return person, f.user_of(person)


def guest(department=None, first="Gina"):
    person = Person.objects.create(first_name=first, last_name="Gast")
    f.role(person, RoleKind.GUEST, department)
    return person


def state(person, made):
    return consents.current([person.pk], [made])[(person.pk, made.pk)]


def stand(person, made):
    return next(e.state for e in status.for_person(person) if e.template.pk == made.pk)


def queries(func) -> int:
    with CaptureQueriesContext(connection) as captured:
        func()
    return len(captured)


# Vorlagen und Zielgruppen


def test_consent_template_audiences(turnen, athletics, client_for):
    """Vereinsmitglieder nur beim Verein; Gäste und Übungsleiter sind erlaubt; das Formular bietet die Art an."""
    with pytest.raises(catalog.CatalogError, match="nur bei Vorlagen des Vereins"):
        consent(turnen, [Audience.CLUB_MEMBERS])
    made = consent(turnen, [Audience.GUESTS, Audience.TRAINERS, Audience.DEPARTMENT_MEMBERS])
    assert made.audience == ["trainers", "department_members", "guests"]
    assert consent(None, [Audience.CLUB_MEMBERS, Audience.GUESTS], "Verein").audience == ["club_members", "guests"]

    client = client_for("turnen_head")
    page = client.get(reverse("compliance_template_new", args=[turnen.pk]))
    choices = dict(page.context["form"].fields["kind"].choices)
    assert Kind.CONSENT in choices
    assert "club_members" not in dict(page.context["form"].fields["audience"].choices)
    response = client.post(
        reverse("compliance_template_new", args=[turnen.pk]),
        {"kind": "consent", "name": "Video", "audience": ["guests", "department_members"], "reminder_days": "30"},
    )
    assert response.status_code == 302
    created = Template.objects.get(name="Video")
    assert (created.kind, created.audience) == (Kind.CONSENT, ["department_members", "guests"])
    # Erklärungen fragen weiter nur die Übungsleiter, egal was mitgeschickt wird.
    client.post(
        reverse("compliance_template_new", args=[turnen.pk]),
        {"kind": "declaration", "name": "Kodex", "cycle": "once", "audience": ["guests"], "reminder_days": "30"},
    )
    assert Template.objects.get(name="Kodex").audience == ["trainers"]

    club = client_for("club_head")
    page = club.get(reverse("compliance_template_new", args=["verein"]))
    assert "club_members" in dict(page.context["form"].fields["audience"].choices)
    response = club.post(reverse("compliance_template", args=[made.pk]), {"name": "Fotos", "reminder_days": "30"})
    assert response.status_code == 200 and "audience" in response.context["form"].errors
    response = club.post(
        reverse("compliance_template", args=[made.pk]),
        {"name": "Fotos", "audience": ["guests"], "reminder_days": "30", "is_active": "on"},
    )
    assert response.status_code == 302
    made.refresh_from_db()
    assert made.audience == ["guests"]


def test_content_changed_offered_for_consents(client_for, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    client = client_for("turnen_head")
    url = reverse("compliance_version_new", args=[made.pk])
    assert 'name="content_changed"' in client.get(url).content.decode()
    client.post(url, {"text": "Neuer Zweck", "content_changed": "on"})
    assert made.versions.get(number=2).content_changed
    assert catalog.add_version(made, "Noch einer", True, None).content_changed


def test_audience_groups(turnen, athletics):
    today = timezone.localdate()
    member, _ = grown(turnen, "Mitglied")
    left = f.member(turnen, first="Weg", left=today - timedelta(days=1))
    only_club = f.member(first="Verein")
    other = f.member(athletics, first="Fremd")
    turnen_guest, club_guest, athletics_guest = guest(turnen, "G1"), guest(None, "G2"), guest(athletics, "G3")
    trainer = f.member(first="Theo")
    f.role(trainer, RoleKind.TRAINER, turnen)

    club_members = consent(None, [Audience.CLUB_MEMBERS], "A")
    assert audience.persons_for_consent(club_members, today) == {member.pk, only_club.pk, other.pk, trainer.pk}
    club_dep = consent(None, [Audience.DEPARTMENT_MEMBERS], "B")
    assert audience.persons_for_consent(club_dep, today) == {member.pk, other.pk}
    dep = consent(turnen, [Audience.DEPARTMENT_MEMBERS], "C")
    assert audience.persons_for_consent(dep, today) == {member.pk}
    club_guests = consent(None, [Audience.GUESTS], "D")
    assert audience.persons_for_consent(club_guests, today) == {turnen_guest.pk, club_guest.pk, athletics_guest.pk}
    dep_guests = consent(turnen, [Audience.GUESTS, Audience.TRAINERS], "E")
    assert audience.persons_for_consent(dep_guests, today) == {turnen_guest.pk, trainer.pk}
    assert left.pk not in audience.persons_for_consent(club_members, today)

    # Deaktivierte Abteilungen zählen nicht.
    athletics.is_active = False
    athletics.save()
    assert audience.persons_for_consent(club_dep, today) == {member.pk}
    assert audience.persons_for_consent(club_guests, today) == {turnen_guest.pk, club_guest.pk}

    # ``status`` nutzt dieselbe Auflösung.
    assert {e.person.pk for e in status.for_template(dep_guests)} == {turnen_guest.pk, trainer.pk}
    assert {e.template.pk for e in status.for_person(turnen_guest)} == {club_guests.pk, dep_guests.pk}


def test_audience_query_count(turnen, athletics):
    made = consent(
        None, [Audience.TRAINERS, Audience.CLUB_MEMBERS, Audience.DEPARTMENT_MEMBERS, Audience.GUESTS], "Alle"
    )
    today = timezone.localdate()
    people = [grown(turnen, "P0")[0], guest(turnen, "G0")]
    few = queries(lambda: audience.persons_for_consent(made, today))
    for_template = queries(lambda: status.for_template(made))
    for_one = queries(lambda: status.for_person(people[0]))
    for index in range(10):
        person = f.member(turnen, athletics, first=f"M{index}")
        f.role(person, RoleKind.TRAINER, athletics)
        guest(athletics, f"G{index + 1}")
    consent(turnen, [Audience.GUESTS, Audience.DEPARTMENT_MEMBERS], "Abteilung")
    consents.answer(people[0], made, True, people[0].user, read_version=1)
    assert len(audience.persons_for_consent(made, today)) == 22
    assert queries(lambda: audience.persons_for_consent(made, today)) == few
    assert queries(lambda: status.for_template(made)) == for_template
    assert queries(lambda: status.for_person(people[0])) == for_one


# Einträge und Stand


def test_open_without_record(turnen):
    made = consent()
    person, _ = grown(turnen)
    assert state(person, made) is None
    assert stand(person, made) == status.State.OPEN
    # Eine Vorlage ohne Version verlangt nichts.
    empty = catalog.create_template(
        None, {"kind": Kind.CONSENT, "name": "Leer", "audience": [Audience.CLUB_MEMBERS]}, None
    )
    assert empty.pk not in {e.template.pk for e in status.for_person(person)}


def test_history_and_current_state(turnen):
    """Ja → Nein → Ja ergibt drei Einträge; der jüngste ist der Stand."""
    made = consent()
    person, user = grown(turnen)
    first = consents.answer(person, made, True, user, read_version=1)
    assert (first.channel, first.recorded_by, first.recorded_by_name) == (Channel.PORTAL, user, person.display_name)
    assert (first.granted, first.version.number, first.guardian_name) == (True, 1, "")
    assert stand(person, made) == status.State.GRANTED
    consents.answer(person, made, False, user, read_version=1)
    assert stand(person, made) == status.State.DECLINED
    last = consents.answer(person, made, True, user, read_version=1)
    assert ConsentRecord.objects.filter(person=person).count() == 3
    assert state(person, made) == last
    entry = status.for_person(person)[0]
    assert (entry.state, entry.answer) == (status.State.GRANTED, last)


def test_content_change_reopens_consent(turnen):
    """Ohne „Inhalt geändert“ gilt die bisherige Einwilligung weiter; mit: offen, Nein und Ja der alten Version
    zählen nicht mehr."""
    made = consent()
    person, user = grown(turnen)
    declined, _ = grown(turnen, "Nein")
    consents.answer(person, made, True, user, read_version=1)
    consents.answer(declined, made, False, declined.user, read_version=1)
    catalog.add_version(made, "Tippfehler behoben", False, None)
    assert stand(person, made) == status.State.GRANTED
    assert stand(declined, made) == status.State.DECLINED
    catalog.add_version(made, "Neuer Zweck", True, None)
    assert stand(person, made) == stand(declined, made) == status.State.OPEN
    assert state(person, made) is None
    again = consents.answer(person, made, False, user, read_version=3)
    assert stand(person, made) == status.State.DECLINED and state(person, made) == again
    # Eine weitere Version ohne geänderten Inhalt lässt den Stand auf Version 3 stehen.
    catalog.add_version(made, "Komma", False, None)
    assert state(person, made) == again


def test_answer_requires_current_version(turnen):
    made = consent()
    person, user = grown(turnen)
    catalog.add_version(made, "Komma", False, None)
    with pytest.raises(consents.ConsentError, match="neue Version"):
        consents.answer(person, made, True, user, read_version=1)
    assert not ConsentRecord.objects.exists()
    assert consents.answer(person, made, True, user, read_version=2).version.number == 2


def test_answer_only_when_asked(turnen, athletics):
    made = consent(athletics, [Audience.DEPARTMENT_MEMBERS])
    person, user = grown(turnen)
    with pytest.raises(consents.ConsentError):
        consents.answer(person, made, True, user, read_version=1)
    made.is_active = False
    made.save()
    insider, insider_user = grown(athletics, "Innen")
    with pytest.raises(consents.ConsentError):
        consents.answer(insider, made, True, insider_user, read_version=1)
    declaration = catalog.create_template(
        athletics, {"kind": Kind.DECLARATION, "name": "Kodex", "audience": ["trainers"], "cycle": "once"}, None
    )
    catalog.add_version(declaration, "Text", True, None)
    with pytest.raises(consents.ConsentError):
        consents.answer(insider, declaration, True, insider_user, read_version=1)
    assert not ConsentRecord.objects.exists()


def test_who_may_answer(users, child, turnen):
    """Wie bei Erklärungen: volljährig mit eigenem Benutzer selbst, sonst die Vertreter. Leiter sehen die Person,
    dürfen aber nicht (403); Fremde sehen sie nicht (404)."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    assert consents.can_answer(users["parent"], child)
    assert not consents.can_answer(users["turnen_head"], child)
    record = consents.answer(child, made, True, users["parent"], read_version=1)
    assert record.recorded_by_name == users["parent"].person.display_name
    with pytest.raises(PermissionDenied):
        consents.answer(child, made, False, users["turnen_head"], read_version=1)
    with pytest.raises(PermissionDenied):
        consents.answer(child, made, False, users["club_admin"], read_version=1)
    with pytest.raises(Http404):
        consents.answer(child, made, False, users["athletics_member"], read_version=1)

    teen = f.member(turnen, first="Teo", birth=minor())
    teen_user = f.user_of(teen)
    f.represent(users["parent"].person, teen)
    assert not consents.can_answer(teen_user, teen) and consents.can_answer(users["parent"], teen)
    grownup, grownup_user = grown(turnen, "Erik")
    f.represent(users["parent"].person, grownup)
    assert consents.can_answer(grownup_user, grownup) and not consents.can_answer(users["parent"], grownup)
    with pytest.raises(PermissionDenied):
        consents.answer(grownup, made, True, users["parent"], read_version=1)
    assert ConsentRecord.objects.count() == 1


def test_records_audited(users, child, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    parent = users["parent"]
    consents.answer(child, made, True, parent, read_version=1)
    consents.answer(child, made, False, parent, read_version=1)
    consents.answer(child, made, False, parent, read_version=1)
    consents.record_paper(child, made, True, users["turnen_head"], timezone.localdate())
    rows = AuditEntry.objects.filter(action__startswith="consent_").order_by("pk")
    assert [(row.action, row.person_id) for row in rows] == [
        ("consent_grant", child.pk),
        ("consent_decline", child.pk),
        ("consent_decline", child.pk),
        ("consent_grant", child.pk),
    ]
    summaries = [row.summary for row in rows]
    assert "erteilt" in summaries[0] and "widerrufen" in summaries[1] and "abgelehnt" in summaries[2]
    assert "Papier" in summaries[3] and "„Fotos“" in summaries[0]
    assert not any(TEXT in row.summary or TEXT in str(row.changes) for row in rows)


def test_version_locked_after_record(turnen):
    made = consent()
    person, user = grown(turnen)
    version = catalog.current_version(made)
    assert not catalog.has_answers(version)
    consents.answer(person, made, False, user, read_version=1)
    assert catalog.has_answers(version)
    with pytest.raises(catalog.CatalogError):
        catalog.edit_version(version, "Anders", None)
    with pytest.raises(catalog.CatalogError):
        catalog.delete_version(version, None)


def test_record_paper(users, child, turnen, athletics):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    today = timezone.localdate()
    record = consents.record_paper(child, made, True, users["turnen_admin"], today - timedelta(days=3))
    assert (record.channel, record.recorded_by, record.granted) == (Channel.PAPER, users["turnen_admin"], True)
    assert record.recorded_by_name == users["turnen_admin"].person.display_name
    assert timezone.localtime(record.recorded_at).date() == today - timedelta(days=3)
    assert stand(child, made) == status.State.GRANTED
    consents.record_paper(child, made, False, users["club_admin"], today)
    assert stand(child, made) == status.State.DECLINED
    with pytest.raises(consents.ConsentError, match="Zukunft"):
        consents.record_paper(child, made, True, users["turnen_head"], today + timedelta(days=1))
    for name in ("trainer", "parent", "athletics_member"):
        with pytest.raises(PermissionDenied):
            consents.record_paper(child, made, True, users[name], today)

    # Vereinsvorlage: Leiter und Administratoren einer Abteilung nur für deren Personen.
    club = consent(None, [Audience.DEPARTMENT_MEMBERS], "Verein")
    assert rights.can_record_consent(users["turnen_admin"], club, child)
    assert not rights.can_record_consent(users["turnen_admin"], club, users["athletics_member"].person)
    assert rights.can_record_consent(users["club_head"], club, users["athletics_member"].person)
    stranger = Person.objects.create(first_name="Nie")
    with pytest.raises(consents.ConsentError):
        consents.record_paper(stranger, club, True, users["club_head"], today)


def test_paper_uses_version_of_that_day(turnen):
    made = consent()
    person, _ = grown(turnen)
    head = f.member(turnen, first="Lea", birth=adult())
    f.role(head, RoleKind.DEPARTMENT_HEAD, turnen)
    head_user = f.user_of(head)
    club_head = f.member(first="Clara", birth=adult())
    f.role(club_head, RoleKind.CLUB_HEAD)
    by = f.user_of(club_head)
    first = catalog.current_version(made)
    first.created_at = timezone.now() - timedelta(days=30)
    first.save()
    catalog.add_version(made, "Neuer Zweck", True, None)
    old = consents.record_paper(person, made, True, by, timezone.localdate() - timedelta(days=10))
    assert old.version == first
    assert stand(person, made) == status.State.OPEN  # vor dem geänderten Zweck unterschrieben
    assert rights.can_record_consent(head_user, made, person)  # Mitglied seiner Abteilung


def test_consents_cascade_with_person(turnen):
    made = consent()
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    person.delete()
    assert not ConsentRecord.objects.exists()


def test_consents_not_in_trainer_hints(turnen):
    """Einwilligungen fehlen nie als Hinweis beim Einteilen oder Einreichen."""
    consent(turnen, [Audience.TRAINERS])
    trainer = f.member(turnen, first="Theo")
    f.role(trainer, RoleKind.TRAINER, turnen)
    assert hints.missing(trainer, turnen) == []


def test_consents_not_in_trainer_views(client_for, users, turnen, child):
    """Bis zur eigenen Darstellung erscheinen Einwilligungen nicht in der Übersicht; Erinnerungen und Hinweise
    fragen nur die Arten für Übungsleiter ab."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS, Audience.TRAINERS])
    response = client_for("turnen_head").get(reverse("compliance_overview", args=[turnen.pk]))
    assert response.status_code == 200 and made.name not in response.content.decode()
    assert not [e for e in status.for_templates(kinds=status.TRAINER_KINDS) if e.template.pk == made.pk]
    assert {e.template.pk for e in status.for_templates()} == {made.pk}
