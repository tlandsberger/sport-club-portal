"""Angaben bei der Anmeldung: Abteilungsfelder und eigene Fragen (Spec 6.5)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from portal.core.models import Area, AuditEntry
from portal.events import registration, services
from portal.events.models import EventQuestion, Participation
from portal.people.models import DepartmentProfile, FieldDefinition, FieldOption, FieldType

from .factories import client_of, event_of, member, occurrence, participation, user_of

pytestmark = pytest.mark.django_db


def field(department, label, kind=FieldType.TEXT, *, options=(), **extra):
    definition = FieldDefinition.objects.create(department=department, label=label, type=kind, **extra)
    for position, text in enumerate(options, start=1):
        FieldOption.objects.create(field=definition, label=text, position=position)
    return definition


def question(event, label, kind=FieldType.TEXT, **extra):
    return EventQuestion.objects.create(event=event, label=label, type=kind, **extra)


def profile(person, department):
    found, _created = DepartmentProfile.objects.get_or_create(person=person, department=department)
    return found


def register_url(occ, person):
    return reverse("occurrence_register", args=[occ.pk, person.pk])


def test_no_questions_by_default(turnen):
    event = event_of(turnen)
    person = member(turnen)
    assert list(registration.answers_form(event, person).fields) == ["note"]


def test_answers_required_and_saved(turnen):
    event = event_of(turnen)
    size = question(event, "T-Shirt-Größe", required=True)
    occ = occurrence(event)
    person = member(turnen)
    user = user_of(person)
    client = client_of(user)
    page = client.get(register_url(occ, person))
    assert page.status_code == 200 and "T-Shirt-Größe" in page.text
    response = client.post(register_url(occ, person), {f"q{size.pk}": ""})
    assert response.status_code == 200 and "Pflichtangabe" in response.text
    assert not Participation.objects.exists()
    with pytest.raises(ValidationError):
        registration.register(occ, person, user, answers={})
    response = client.post(register_url(occ, person), {f"q{size.pk}": " M ", "note": "Komme später"})
    assert response.status_code == 302
    found = Participation.objects.get()
    assert found.answers == {f"q{size.pk}": "M"}
    assert found.note == "Komme später"


def test_field_answer_written_to_profile_if_self_editable(turnen):
    weight = field(turnen, "Gewicht", FieldType.NUMBER, unit="kg", self_editable=True)
    event = event_of(turnen)
    event.registration_fields.add(weight)
    occ = occurrence(event)
    person = member(turnen)
    user = user_of(person)
    registration.register(occ, person, user, answers={f"f{weight.pk}": Decimal("31,5".replace(",", "."))})
    assert Participation.objects.get().answers == {f"f{weight.pk}": "31.5"}
    assert profile(person, turnen).values == {weight.key: "31.5"}
    entry = AuditEntry.objects.filter(area=Area.PEOPLE, person_id=person.pk, action="profile_update").get()
    assert entry.actor == user


def test_field_answer_not_written_if_not_self_editable(turnen):
    level = field(turnen, "Stufe", FieldType.CHOICE, options=["A", "B"], self_editable=False)
    event = event_of(turnen)
    event.registration_fields.add(level)
    occ = occurrence(event)
    person = member(turnen)
    option = level.options.get(label="B")
    registration.register(occ, person, user_of(person), answers={f"f{level.pk}": str(option.pk)})
    assert Participation.objects.get().answers == {f"f{level.pk}": option.pk}
    assert profile(person, turnen).values == {}


def test_answers_prefilled_from_profile_and_last_answer(turnen):
    weight = field(turnen, "Gewicht", FieldType.NUMBER)
    event = event_of(turnen)
    event.registration_fields.add(weight)
    size = question(event, "Größe", FieldType.CHOICE, options=["S", "M"])
    person = member(turnen)
    stored = profile(person, turnen)
    stored.values = {weight.key: "30.5"}
    stored.save()
    participation(occurrence(event, days=-7), person, answers={f"q{size.pk}": "M"})
    form = registration.answers_form(event, person)
    assert form.initial[f"f{weight.pk}"] == "30,5"
    assert form.initial[f"q{size.pk}"] == "M"


def test_question_types(turnen):
    event = event_of(turnen)
    text = question(event, "Bemerkung")
    number = question(event, "Anreise in km", FieldType.NUMBER)
    choice = question(event, "Größe", FieldType.CHOICE, options=["S", "M", "L"])
    multi = question(event, "Essen", FieldType.MULTI_CHOICE, options=["Mittag", "Abend"])
    yes_no = question(event, "Übernachtung", FieldType.BOOLEAN, required=True)
    occ = occurrence(event)
    person = member(turnen)
    data = {
        f"q{text.pk}": "Hallo",
        f"q{number.pk}": "12,5",
        f"q{choice.pk}": "M",
        f"q{multi.pk}": ["Mittag", "Abend"],
        f"q{yes_no.pk}": "nein",
    }
    form = registration.answers_form(event, person, data=data)
    assert form.is_valid(), form.errors
    found = registration.register(occ, person, user_of(person), answers=form.answers())
    assert found.answers == {
        f"q{text.pk}": "Hallo",
        f"q{number.pk}": "12.5",
        f"q{choice.pk}": "M",
        f"q{multi.pk}": ["Mittag", "Abend"],
        f"q{yes_no.pk}": False,
    }
    wrong = registration.answers_form(event, person, data={**data, f"q{choice.pk}": "XL", f"q{number.pk}": "1e5"})
    assert not wrong.is_valid()
    assert set(wrong.errors) == {f"q{choice.pk}", f"q{number.pk}"}
    missing = registration.answers_form(
        event, person, data={key: v for key, v in data.items() if key != f"q{yes_no.pk}"}
    )
    assert not missing.is_valid() and f"q{yes_no.pk}" in missing.errors
    with pytest.raises(ValidationError):
        registration.clean_answers(event, {f"q{choice.pk}": "XL"})


def test_exception_may_skip_required(turnen):
    event = event_of(turnen)
    required = question(event, "Notfallnummer", required=True)
    occ = occurrence(event)
    person = member(turnen)
    form = registration.answers_form(event, person, exception=True, data={})
    assert form.is_valid() and not form.fields[f"q{required.pk}"].required
    leader = user_of(member(turnen, first="Lena"))
    from portal.people.models import RoleKind

    from .factories import role

    role(leader.person, RoleKind.DEPARTMENT_HEAD, turnen)
    found = registration.register(occ, person, leader, answers={}, exception=True)
    assert found.answers == {} and found.exception_by == leader


def test_registration_fields_only_from_organizer(turnen, athletics, users, client_for):
    own = field(turnen, "Gewicht", FieldType.NUMBER)
    inactive = field(turnen, "Alt", is_active=False)
    foreign = field(athletics, "Bestzeit", FieldType.NUMBER)
    event = event_of(turnen)
    with pytest.raises(ValidationError):
        services.set_registration_fields(event, [own, foreign], by=None)
    with pytest.raises(ValidationError):
        services.set_registration_fields(event_of(None), [own], by=None)
    services.set_registration_fields(event, [own], by=users["turnen_head"])
    assert list(event.registration_fields.all()) == [own]
    assert AuditEntry.objects.filter(area=Area.EVENTS, action="event_update").exists()
    event.registration_fields.add(foreign, inactive)  # z. B. über die technische Verwaltung
    form = registration.answers_form(event, member(turnen))
    assert set(form.fields) == {f"f{own.pk}", "note"}
    page = client_for("turnen_head").get(reverse("event_questions", args=[event.pk]))
    assert page.status_code == 200
    assert "Gewicht" in page.text
    assert "Bestzeit" not in page.text and ">Alt<" not in page.text
    response = client_for("turnen_head").post(
        reverse("event_questions", args=[event.pk]), {"action": "fields", "selected": [str(foreign.pk)]}
    )
    assert response.status_code == 200  # ungültige Auswahl
    assert set(event.registration_fields.all()) == {own, foreign, inactive}
    event.registration_fields.remove(foreign)
    response = client_for("turnen_head").post(
        reverse("event_questions", args=[event.pk]), {"action": "fields", "selected": []}
    )
    assert response.status_code == 302
    assert set(event.registration_fields.all()) == {inactive}  # deaktivierte bleiben stehen


def test_club_event_only_questions(users, client_for, turnen):
    field(turnen, "Gewicht", FieldType.NUMBER)
    event = event_of(None)
    page = client_for("club_head").get(reverse("event_questions", args=[event.pk]))
    assert page.status_code == 200 and "Gewicht" not in page.text and "Abteilungsfelder" not in page.text


def test_questions_page_rights_and_crud(turnen, users, client_for):
    event = event_of(turnen)
    url = reverse("event_questions", args=[event.pk])
    assert client_for("athletics_member").get(url).status_code == 404
    assert client_for("trainer").get(url).status_code == 404
    head = client_for("turnen_head")
    response = head.post(
        reverse("event_question_create", args=[event.pk]),
        {"label": "Größe", "type": "choice", "options": "S\nM\n\nL ", "required": "on"},
    )
    assert response.status_code == 302
    created = EventQuestion.objects.get()
    assert created.options == ["S", "M", "L"] and created.required
    assert AuditEntry.objects.filter(action="event_question_create").exists()
    second = question(event, "Bemerkung")
    response = head.post(
        reverse("event_question_edit", args=[event.pk, created.pk]), {"label": "T-Shirt", "type": "text"}
    )
    created.refresh_from_db()
    assert created.label == "T-Shirt" and created.options == []
    head.post(reverse("event_question_sort", args=[event.pk]), {"order": [str(second.pk), str(created.pk)]})
    assert list(event.questions.values_list("pk", flat=True)) == [second.pk, created.pk]
    invalid = head.post(reverse("event_question_create", args=[event.pk]), {"label": "Essen", "type": "choice"})
    assert invalid.status_code == 200 and EventQuestion.objects.count() == 2
    head.post(reverse("event_question_delete", args=[event.pk, created.pk]), {"confirmed": "1"})
    assert list(EventQuestion.objects.all()) == [second]
    assert AuditEntry.objects.filter(action="event_question_delete").exists()
    other = event_of(turnen, title="Anderes")
    assert head.get(reverse("event_question_edit", args=[other.pk, second.pk])).status_code == 404


def test_answers_shown_with_labels(turnen):
    level = field(turnen, "Stufe", FieldType.CHOICE, options=["A", "B"])
    event = event_of(turnen)
    event.registration_fields.add(level)
    size = question(event, "Größe", FieldType.MULTI_CHOICE, options=["S", "M"])
    occ = occurrence(event)
    person = member(turnen)
    found = participation(
        occ, person, answers={f"f{level.pk}": level.options.get(label="B").pk, f"q{size.pk}": ["S", "M"]}
    )
    assert registration.answer_texts(found) == [("Stufe", "B"), ("Größe", "S, M")]


def test_exception_writes_profile_only_with_right(turnen, users):
    from portal.events.models import EventFunction

    weight = field(turnen, "Gewicht", FieldType.NUMBER, self_editable=True)
    event = event_of(turnen)
    event.registration_fields.add(weight)
    person = member(turnen)
    stored = profile(person, turnen)
    stored.values = {weight.key: "30"}
    stored.save()
    occ = occurrence(event)
    trainer = users["trainer"]
    function = EventFunction.objects.create(department=turnen, name="Trainer")
    participation(occ, trainer.person, function=function)
    form = registration.answers_form(event, person, exception=True, by=trainer)
    assert f"f{weight.pk}" not in form.initial  # keine Profilwerte für Übungsleiter
    registration.register(occ, person, trainer, answers={f"f{weight.pk}": "35"}, exception=True)
    stored.refresh_from_db()
    assert stored.values == {weight.key: "30"}
    other = occurrence(event, days=8)
    head = users["turnen_head"]
    assert registration.answers_form(event, person, exception=True, by=head).initial[f"f{weight.pk}"] == "30"
    registration.register(other, person, head, answers={f"f{weight.pk}": "36"}, exception=True)
    stored.refresh_from_db()
    assert stored.values == {weight.key: "36"}


def test_profile_only_for_active_members_on_day(turnen):
    from datetime import timedelta

    from portal.events.models import TargetMode
    from portal.people.models import RoleKind

    from .factories import role, today

    weight = field(turnen, "Gewicht", FieldType.NUMBER, self_editable=True)
    event = event_of(turnen)
    event.target_mode = TargetMode.RECOMMENDED
    event.save()
    event.registration_fields.add(weight)
    person = member(turnen, left=today() + timedelta(days=2))  # Termin in 7 Tagen: dann ausgetreten
    role(person, RoleKind.TRAINER, turnen)  # sieht den Termin als Übungsleiter
    registration.register(occurrence(event), person, user_of(person), answers={f"f{weight.pk}": "40"})
    assert profile(person, turnen).values == {}
