"""Zielgruppen: Grundkreis, Kriterien, Abteilungsfelder, Termin-Zielgruppen, Vorlagen, gebündelte Berechnung."""

from datetime import date, datetime, time

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from portal.events import schedules, services, targeting
from portal.events.forms import TargetGroupForm
from portal.events.models import Event, Occurrence, OccurrenceTargetGroup, TargetGroup, TargetGroupTemplate
from portal.events.targeting import Match, MatchContext
from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    FieldOption,
    FieldType,
    Person,
)

pytestmark = pytest.mark.django_db

DAY = date(2026, 6, 15)
JOINED = date(2020, 1, 1)


def member(*departments, first="Mia", birth=None, gender="", joined=JOINED, left=None, club=True):
    person = Person.objects.create(first_name=first, last_name="Muster", birth_date=birth, gender=gender)
    if club:
        ClubMembership.objects.create(person=person, joined_on=joined, left_on=left)
    for department in departments:
        DepartmentMembership.objects.create(person=person, department=department, joined_on=joined, left_on=left)
    return person


def occurrence(event, day=DAY):
    return Occurrence.objects.create(
        event=event,
        starts_at=schedules.local_datetime(day, time(18)),
        ends_at=schedules.local_datetime(day, time(19)),
    )


def event_of(department=None, title="Training"):
    return Event.objects.create(department=department, title=title)


def group(event, departments=(), **criteria):
    created = TargetGroup.objects.create(event=event, **criteria)
    created.departments.set(departments)
    return created


def set_value(person, department, key, value):
    profile, _ = DepartmentProfile.objects.get_or_create(person=person, department=department)
    profile.values[key] = value
    profile.save()


def field(department, kind, label="Feld", options=()):
    created = FieldDefinition.objects.create(department=department, label=label, type=kind)
    made = [FieldOption.objects.create(field=created, label=item, position=index) for index, item in enumerate(options)]
    return created, made


# Alter und Geschlecht


def test_age_by_birth_year(turnen):
    event = event_of(turnen)
    group(event, min_age=10, max_age=10)
    before_birthday = member(turnen, birth=date(2016, 12, 31))
    after_birthday = member(turnen, birth=date(2016, 1, 1))
    other_year = member(turnen, birth=date(2015, 12, 31))
    early = occurrence(event, date(2026, 1, 2))
    assert targeting.match(early, before_birthday) == Match.YES
    assert targeting.match(early, after_birthday) == Match.YES
    assert targeting.match(early, other_year) == Match.NO


def test_and_within_or_between_groups(turnen):
    event = event_of(turnen)
    group(event, min_age=10, max_age=12, genders=["w"])
    group(event, min_age=30)
    young_girl = member(turnen, birth=date(2015, 3, 1), gender="w")
    young_boy = member(turnen, birth=date(2015, 3, 1), gender="m")
    adult = member(turnen, birth=date(1980, 3, 1), gender="m")
    teen = member(turnen, birth=date(2010, 3, 1), gender="w")
    occ = occurrence(event)
    assert targeting.match(occ, young_girl) == Match.YES
    assert targeting.match(occ, young_boy) == Match.NO
    assert targeting.match(occ, adult) == Match.YES
    assert targeting.match(occ, teen) == Match.NO


def test_missing_birth_date_with_age_is_maybe(turnen):
    event = event_of(turnen)
    group(event, min_age=10, max_age=12)
    occ = occurrence(event)
    assert targeting.match(occ, member(turnen)) == Match.MAYBE


def test_missing_gender_is_maybe(turnen):
    event = event_of(turnen)
    group(event, genders=["w"])
    assert targeting.match(occurrence(event), member(turnen)) == Match.MAYBE


# Grundkreis


def test_no_groups_means_base_circle(turnen, athletics):
    event = event_of(turnen)
    occ = occurrence(event)
    assert targeting.match(occ, member(turnen)) == Match.YES
    assert targeting.match(occ, member()) == Match.NO
    assert targeting.match(occ, member(athletics)) == Match.NO
    assert targeting.match(occ, member(club=False)) == Match.NO


def test_groups_never_include_other_departments(turnen, athletics):
    event = event_of(turnen)
    group(event, min_age=0)
    occ = occurrence(event)
    assert targeting.match(occ, member(athletics, birth=date(2010, 1, 1))) == Match.NO


def test_base_circle_on_occurrence_day(turnen):
    event = event_of(turnen)
    leaving = member(turnen, left=DAY)
    late = member(turnen, joined=date(2026, 6, 16))
    on_day = occurrence(event, DAY)
    next_day = occurrence(event, date(2026, 6, 16))
    assert targeting.in_base_circle(on_day, leaving, MatchContext.build([leaving], [on_day]))
    assert targeting.match(on_day, leaving) == Match.YES
    assert targeting.match(next_day, leaving) == Match.NO
    assert targeting.match(on_day, late) == Match.NO
    assert targeting.match(next_day, late) == Match.YES


def test_base_circle_uses_local_day(turnen):
    """Ein Termin um 00:30 Ortszeit liegt in UTC noch am Vortag; es zählt der Tag in Ortszeit."""
    event = event_of(turnen)
    leaving = member(turnen, left=date(2026, 6, 14))
    occ = Occurrence.objects.create(
        event=event,
        starts_at=timezone.make_aware(datetime(2026, 6, 15, 0, 30)),
        ends_at=timezone.make_aware(datetime(2026, 6, 15, 1, 30)),
    )
    assert targeting.match(occ, leaving) == Match.NO


def test_club_event_base_circle_and_departments(turnen, athletics):
    event = event_of(None)
    occ = occurrence(event)
    in_turnen, in_athletics, club_only = member(turnen), member(athletics), member()
    former = member(left=date(2025, 12, 31))
    assert targeting.match(occ, in_turnen) == Match.YES
    assert targeting.match(occ, club_only) == Match.YES
    assert targeting.match(occ, former) == Match.NO
    assert targeting.match(occ, member(turnen, club=False)) == Match.NO
    group(event, departments=[athletics])
    assert targeting.match(occ, in_athletics) == Match.YES
    assert targeting.match(occ, in_turnen) == Match.NO
    assert targeting.match(occ, club_only) == Match.NO


def test_club_event_department_membership_on_day(athletics):
    event = event_of(None)
    group(event, departments=[athletics])
    person = member()
    DepartmentMembership.objects.create(person=person, department=athletics, joined_on=JOINED, left_on=date(2026, 1, 1))
    assert targeting.match(occurrence(event), person) == Match.NO


def test_department_event_ignores_departments_criterion(turnen, athletics):
    event = event_of(turnen)
    group(event, departments=[athletics])
    assert targeting.match(occurrence(event), member(turnen)) == Match.YES


# Abteilungsfelder


def test_field_number_range(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": 40.5}})
    occ = occurrence(event)
    results = {}
    for value in ("29.9", "30", "40.5", "40.6"):
        person = member(turnen)
        set_value(person, turnen, weight.key, value)
        results[value] = targeting.match(occ, person)
    assert results == {"29.9": Match.NO, "30": Match.YES, "40.5": Match.YES, "40.6": Match.NO}


def test_field_number_open_range(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": None, "max": 40}})
    person = member(turnen)
    set_value(person, turnen, weight.key, "12")
    assert targeting.match(occurrence(event), person) == Match.YES


def test_field_choice_any(turnen):
    level, (beginner, advanced, pro) = field(turnen, FieldType.CHOICE, "Stufe", ["A", "B", "C"])
    event = event_of(turnen)
    group(event, field_criteria={str(level.pk): {"options": [beginner.pk, advanced.pk]}})
    occ = occurrence(event)
    yes, no = member(turnen), member(turnen)
    set_value(yes, turnen, level.key, advanced.pk)
    set_value(no, turnen, level.key, pro.pk)
    assert targeting.match(occ, yes) == Match.YES
    assert targeting.match(occ, no) == Match.NO


def test_field_multi_choice_any(turnen):
    days, (monday, tuesday, wednesday) = field(turnen, FieldType.MULTI_CHOICE, "Tage", ["Mo", "Di", "Mi"])
    event = event_of(turnen)
    group(event, field_criteria={str(days.pk): {"options": [monday.pk, wednesday.pk]}})
    occ = occurrence(event)
    yes, no = member(turnen), member(turnen)
    set_value(yes, turnen, days.key, [tuesday.pk, wednesday.pk])
    set_value(no, turnen, days.key, [tuesday.pk])
    assert targeting.match(occ, yes) == Match.YES
    assert targeting.match(occ, no) == Match.NO


def test_field_boolean(turnen):
    swims, _ = field(turnen, FieldType.BOOLEAN, "Schwimmer")
    event = event_of(turnen)
    group(event, field_criteria={str(swims.pk): {"value": False}})
    occ = occurrence(event)
    yes, no = member(turnen), member(turnen)
    set_value(yes, turnen, swims.key, False)
    set_value(no, turnen, swims.key, True)
    assert targeting.match(occ, yes) == Match.YES
    assert targeting.match(occ, no) == Match.NO


def test_missing_value_is_maybe(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    level, (beginner,) = field(turnen, FieldType.CHOICE, "Stufe", ["A"])
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}, str(level.pk): {"options": [beginner.pk]}})
    occ = occurrence(event)
    without_profile = member(turnen)
    partly = member(turnen)
    set_value(partly, turnen, weight.key, "35")
    wrong_and_missing = member(turnen)
    set_value(wrong_and_missing, turnen, weight.key, "20")
    assert targeting.match(occ, without_profile) == Match.MAYBE
    assert targeting.match(occ, partly) == Match.MAYBE
    assert targeting.match(occ, wrong_and_missing) == Match.NO


def test_maybe_and_yes_between_groups(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}})
    group(event, min_age=10, max_age=12)
    child = member(turnen, birth=date(2015, 1, 1))
    assert targeting.match(occurrence(event), child) == Match.YES


def test_profile_of_other_department_does_not_count(turnen, athletics):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}})
    person = member(turnen, athletics)
    set_value(person, athletics, weight.key, "35")
    assert targeting.match(occurrence(event), person) == Match.MAYBE


def test_inactive_field_ignored(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}})
    person = member(turnen)
    set_value(person, turnen, weight.key, "20")
    occ = occurrence(event)
    assert targeting.match(occ, person) == Match.NO
    weight.is_active = False
    weight.save()
    assert targeting.match(occ, person) == Match.YES


def test_deleted_field_ignored(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}})
    weight.delete()
    assert targeting.match(occurrence(event), member(turnen)) == Match.YES


def test_field_with_changed_type_ignored(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}})
    weight.type = FieldType.TEXT
    weight.save()
    person = member(turnen)
    set_value(person, turnen, weight.key, "20")
    assert targeting.match(occurrence(event), person) == Match.YES


def test_deleted_option_does_not_count(turnen):
    level, (beginner, advanced) = field(turnen, FieldType.CHOICE, "Stufe", ["A", "B"])
    days, (monday, tuesday, wednesday) = field(turnen, FieldType.MULTI_CHOICE, "Tage", ["Mo", "Di", "Mi"])
    event = event_of(turnen)
    group(event, field_criteria={str(level.pk): {"options": [beginner.pk, advanced.pk]}})
    occ = occurrence(event)
    person = member(turnen)
    set_value(person, turnen, level.key, beginner.pk)
    set_value(person, turnen, days.key, [monday.pk, tuesday.pk])
    assert targeting.match(occ, person) == Match.YES
    beginner.delete()
    # Der gespeicherte Wert ist gelöscht: wie ein fehlender Wert, die Person passt nur vielleicht.
    assert targeting.match(occ, person) == Match.MAYBE
    # Ein gelöschter Wert zählt weder im Profil noch im Kriterium.
    TargetGroup.objects.filter(event=event).update(
        field_criteria={str(days.pk): {"options": [monday.pk, wednesday.pk]}}
    )
    assert targeting.match(occ, person) == Match.YES
    monday.delete()
    assert targeting.match(occ, person) == Match.NO
    # Bleibt im Kriterium kein Wert übrig, wird es ignoriert (wie ein deaktiviertes Feld).
    wednesday.delete()
    assert targeting.match(occ, person) == Match.YES


def test_invalid_stored_values_are_maybe(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    swims, _ = field(turnen, FieldType.BOOLEAN, "Schwimmer")
    event = event_of(turnen)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}, str(swims.pk): {"value": True}})
    person = member(turnen)
    set_value(person, turnen, weight.key, "schwer")
    set_value(person, turnen, swims.key, "vielleicht")
    assert targeting.match(occurrence(event), person) == Match.MAYBE


def test_club_event_ignores_field_criteria(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(None)
    group(event, field_criteria={str(weight.pk): {"min": 30, "max": None}})
    assert targeting.match(occurrence(event), member(turnen)) == Match.YES


# Formular


def test_field_of_other_department_rejected(turnen, athletics):
    own, (own_option,) = field(turnen, FieldType.CHOICE, "Stufe", ["A"])
    foreign, (foreign_option,) = field(athletics, FieldType.CHOICE, "Stufe", ["Fremd"])
    text, _ = field(turnen, FieldType.TEXT, "Notiz")
    inactive, _ = field(turnen, FieldType.BOOLEAN, "Alt")
    inactive.is_active = False
    inactive.save()
    event = event_of(turnen)
    form = TargetGroupForm(department=turnen, instance=TargetGroup(event=event))
    assert f"field_{own.pk}" in form.fields
    for unusable in (foreign, text, inactive):
        assert not any(name.startswith(f"field_{unusable.pk}") for name in form.fields)
    assert "departments" not in form.fields
    data = {f"field_{own.pk}": [str(own_option.pk)], f"field_{foreign.pk}": [str(foreign_option.pk)]}
    form = TargetGroupForm(data, department=turnen, instance=TargetGroup(event=event))
    assert form.is_valid(), form.errors
    assert form.instance.field_criteria == {str(own.pk): {"options": [own_option.pk]}}
    # Auch der Service lässt fremde Felder nicht zu
    with pytest.raises(ValidationError):
        services.save_target_group(
            TargetGroup(event=event, field_criteria={str(foreign.pk): {"options": [foreign_option.pk]}}), by=None
        )
    with pytest.raises(ValidationError):
        services.save_target_group(TargetGroup(event=event, field_criteria={str(own.pk): {"options": [999]}}), by=None)
    assert not TargetGroup.objects.exists()


def test_club_form_has_departments_but_no_fields(turnen, athletics):
    field(turnen, FieldType.NUMBER, "Gewicht")
    athletics.is_active = False
    athletics.save()
    form = TargetGroupForm(department=None, instance=TargetGroup(event=event_of(None)))
    assert list(form.fields["departments"].queryset) == [turnen]
    assert not any(name.startswith("field_") for name in form.fields)


def test_form_validates_ranges(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    event = event_of(turnen)
    data = {"min_age": "12", "max_age": "10", f"field_{weight.pk}_min": "40", f"field_{weight.pk}_max": "30"}
    form = TargetGroupForm(data, department=turnen, instance=TargetGroup(event=event))
    assert not form.is_valid()
    assert "max_age" in form.errors
    assert f"field_{weight.pk}_max" in form.errors


def test_form_number_and_boolean_criteria(turnen):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    swims, _ = field(turnen, FieldType.BOOLEAN, "Schwimmer")
    event = event_of(turnen)
    data = {"name": "Leicht", "genders": ["w"], f"field_{weight.pk}_max": "40,5", f"field_{swims.pk}": "no"}
    form = TargetGroupForm(data, department=turnen, instance=TargetGroup(event=event))
    assert form.is_valid(), form.errors
    assert form.instance.genders == ["w"]
    assert form.instance.field_criteria == {
        str(weight.pk): {"min": None, "max": 40.5},
        str(swims.pk): {"value": False},
    }
    edit = TargetGroupForm(instance=form.instance, department=turnen)
    assert edit.initial[f"field_{weight.pk}_max"] == 40.5
    assert edit.initial[f"field_{swims.pk}"] == "no"


# Termin-Zielgruppen und Vorlagen


def test_occurrence_groups_override_and_reset(turnen):
    event = event_of(turnen)
    group(event, name="Kinder", min_age=6, max_age=10)
    occ = occurrence(event)
    child = member(turnen, birth=date(2018, 1, 1))
    adult = member(turnen, birth=date(1990, 1, 1))
    assert [item.name for item in targeting.target_groups(occ)] == ["Kinder"]
    services.customize_target_groups(occ, by=None)
    occ.refresh_from_db()
    assert occ.custom_target_groups
    copy = occ.target_groups.get()
    assert copy.name == "Kinder" and copy.min_age == 6
    copy.min_age, copy.max_age = 30, None
    copy.save()
    assert targeting.match(occ, adult) == Match.YES
    assert targeting.match(occ, child) == Match.NO
    # Die Veranstaltung bleibt unverändert und gilt für andere Termine weiter
    assert targeting.match(occurrence(event, date(2026, 6, 22)), child) == Match.YES
    assert schedules.is_touched(occ)
    services.reset_target_groups(occ, by=None)
    occ.refresh_from_db()
    assert not occ.custom_target_groups
    assert not OccurrenceTargetGroup.objects.exists()
    assert targeting.match(occ, child) == Match.YES


def test_customized_without_groups_means_base_circle(turnen):
    event = event_of(turnen)
    group(event, min_age=30)
    occ = occurrence(event)
    services.customize_target_groups(occ, by=None)
    occ.target_groups.all().delete()
    assert targeting.target_groups(occ) == []
    assert targeting.match(occ, member(turnen, birth=date(2018, 1, 1))) == Match.YES


def test_customize_copies_departments(turnen, athletics):
    event = event_of(None)
    group(event, departments=[athletics])
    occ = occurrence(event)
    services.customize_target_groups(occ, by=None)
    assert list(occ.target_groups.get().departments.all()) == [athletics]


def test_template_copy_is_independent(turnen, athletics):
    level, (beginner,) = field(turnen, FieldType.CHOICE, "Stufe", ["A"])
    event = event_of(turnen)
    source = group(event, name="Anfänger", min_age=8, field_criteria={str(level.pk): {"options": [beginner.pk]}})
    template = services.save_as_template(source, "Anfänger 8+", by=None)
    assert template.department == turnen
    assert template.min_age == 8 and template.field_criteria == source.field_criteria
    source.min_age = 9
    source.save()
    template.refresh_from_db()
    assert template.min_age == 8
    other = event_of(turnen, title="Kurs")
    copied = services.apply_template(other, template, by=None)
    assert copied.event == other and copied.name == "Anfänger 8+" and copied.min_age == 8
    template.min_age = 12
    template.save()
    copied.refresh_from_db()
    assert copied.min_age == 8
    with pytest.raises(ValidationError):
        services.apply_template(event_of(athletics), template, by=None)


def test_club_template_keeps_departments(turnen):
    event = event_of(None)
    source = group(event, departments=[turnen])
    template = services.save_as_template(source, "Nur Turnen", by=None)
    assert template.department is None
    assert list(template.departments.all()) == [turnen]
    copied = services.apply_template(event_of(None), template, by=None)
    assert list(copied.departments.all()) == [turnen]


def test_target_group_changes_are_logged(turnen):
    from portal.core.models import Area, AuditEntry

    event = event_of(turnen)
    created = services.save_target_group(TargetGroup(event=event, name="Kinder", min_age=6), by=None)
    before = services.criteria_snapshot(created)
    created.max_age = 10
    services.save_target_group(created, before=before, by=None)
    services.delete_target_group(created, by=None)
    occ = occurrence(event)
    services.customize_target_groups(occ, by=None)
    services.reset_target_groups(occ, by=None)
    template = TargetGroupTemplate.objects.create(department=turnen, name="Vorlage")
    services.apply_template(event, template, by=None)
    entries = list(AuditEntry.objects.filter(area=Area.EVENTS).order_by("pk"))
    assert [entry.action for entry in entries] == [
        "target_group_create",
        "target_group_update",
        "target_group_delete",
        "target_groups_customize",
        "target_groups_reset",
        "target_group_create",
    ]
    assert entries[1].changes == {"Alter bis": [None, 10]}


# Gebündelt


def test_match_context_query_count(turnen, athletics, django_assert_max_num_queries, django_assert_num_queries):
    level, options = field(turnen, FieldType.CHOICE, "Stufe", ["A", "B"])
    club_event = event_of(None)
    group(club_event, departments=[athletics])
    department_event = event_of(turnen)
    group(department_event, min_age=6, field_criteria={str(level.pk): {"options": [options[0].pk]}})
    occurrences = [
        occurrence(club_event if index % 2 else department_event, date(2026, 6, 1 + index)) for index in range(20)
    ]
    services.customize_target_groups(occurrences[0], by=None)
    persons = []
    for index in range(50):
        person = member(turnen if index % 2 else athletics, birth=date(2010, 1, 1))
        set_value(person, turnen, level.key, options[index % 2].pk)
        persons.append(person)
    fresh_persons = list(Person.objects.filter(pk__in=[item.pk for item in persons]))
    fresh_occurrences = list(Occurrence.objects.filter(pk__in=[item.pk for item in occurrences]))
    with django_assert_max_num_queries(12):
        ctx = MatchContext.build(fresh_persons, fresh_occurrences)
    with django_assert_num_queries(0):
        results = [targeting.match(occ, person, ctx) for occ in fresh_occurrences for person in fresh_persons]
    assert Match.YES in results and Match.NO in results
    # Gleiches Ergebnis wie ohne Kontext
    assert results[:50] == [targeting.match(fresh_occurrences[0], person) for person in fresh_persons]


def test_matching_persons(turnen, athletics):
    level, (beginner,) = field(turnen, FieldType.CHOICE, "Stufe", ["A"])
    event = event_of(turnen)
    group(event, field_criteria={str(level.pk): {"options": [beginner.pk]}})
    occ = occurrence(event)
    fits = member(turnen, first="Anna")
    set_value(fits, turnen, level.key, beginner.pk)
    maybe = member(turnen, first="Ben")
    member(athletics, first="Cleo")
    member(turnen, first="Dora", left=date(2026, 1, 1))
    assert targeting.matching_persons(occ) == [(fits, Match.YES), (maybe, Match.MAYBE)]


# Nachbesserung


def test_describe_all_query_count(turnen, athletics, django_assert_max_num_queries):
    from portal.events.views import _described

    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    level, (beginner,) = field(turnen, FieldType.CHOICE, "Stufe", ["A"])
    event = event_of(turnen)
    for index in range(3):
        group(
            event,
            departments=[athletics],
            min_age=index,
            field_criteria={str(weight.pk): {"min": 30, "max": None}, str(level.pk): {"options": [beginner.pk]}},
        )
    occ = occurrence(event)
    with django_assert_max_num_queries(4):  # Zielgruppen, Abteilungen, Felder, Auswahlwerte
        described = _described(targeting.target_groups(occ))
    assert len(described) == 3
    assert described[0][1] == [
        "ab 0 Jahren",
        "Abteilung Leichtathletik",
        "Gewicht: ab 30",
        "Stufe: A",
    ]


def test_customize_twice_with_stale_object_copies_once(turnen):
    event = event_of(turnen)
    group(event, name="Kinder")
    occ = occurrence(event)
    stale = Occurrence.objects.get(pk=occ.pk)
    services.customize_target_groups(occ, by=None)
    services.customize_target_groups(stale, by=None)
    assert OccurrenceTargetGroup.objects.filter(occurrence=occ).count() == 1
    from portal.core.models import AuditEntry

    assert AuditEntry.objects.filter(action="target_groups_customize").count() == 1


def test_copy_keeps_only_valid_field_rules(turnen, athletics):
    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    level, (beginner, advanced) = field(turnen, FieldType.CHOICE, "Stufe", ["A", "B"])
    inactive, _ = field(turnen, FieldType.BOOLEAN, "Alt")
    text, _ = field(turnen, FieldType.TEXT, "Notiz")
    foreign, _ = field(athletics, FieldType.NUMBER, "Weite")
    event = event_of(turnen)
    source = group(
        event,
        field_criteria={
            str(weight.pk): {"min": 30, "max": None},
            str(level.pk): {"options": [beginner.pk, advanced.pk]},
            str(inactive.pk): {"value": True},
            str(text.pk): {"value": True},
            str(foreign.pk): {"min": 1, "max": None},
            "999999": {"min": 1, "max": None},
        },
    )
    inactive.is_active = False
    inactive.save()
    beginner.delete()
    expected = {str(weight.pk): {"min": 30, "max": None}, str(level.pk): {"options": [advanced.pk]}}
    template = services.save_as_template(source, "Vorlage", by=None)
    assert template.field_criteria == expected
    template.field_criteria = {**expected, str(foreign.pk): {"min": 1, "max": None}}
    template.save()
    assert services.apply_template(event_of(turnen, "Kurs"), template, by=None).field_criteria == expected
    occ = occurrence(event)
    services.customize_target_groups(occ, by=None)
    assert occ.target_groups.get().field_criteria == expected
    advanced.delete()
    assert services.valid_field_criteria(turnen, expected) == {str(weight.pk): {"min": 30, "max": None}}
    assert services.valid_field_criteria(None, expected) == {}


def test_delete_logs_criteria(turnen):
    from portal.core.models import AuditEntry

    weight, _ = field(turnen, FieldType.NUMBER, "Gewicht")
    created = group(
        event_of(turnen), name="Leicht", max_age=12, field_criteria={str(weight.pk): {"min": None, "max": 40}}
    )
    services.delete_target_group(created, by=None)
    entry = AuditEntry.objects.get(action="target_group_delete")
    assert entry.changes == {
        "Bezeichnung": ["Leicht", None],
        "Alter bis": [12, None],
        "Gewicht": ["bis 40", None],
    }
