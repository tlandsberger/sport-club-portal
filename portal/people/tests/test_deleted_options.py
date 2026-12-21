"""Gelöschte Auswahlwerte: Beim Speichern eines Formulars bleibt der gespeicherte Wert erhalten, solange niemand das
Feld ändert; ein Pflichtfeld mit gelöschtem Wert blockiert das Speichern der übrigen Felder nicht."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from portal.people.fields import DELETED, KEEP_DELETED, form_for, initial_values, set_values
from portal.people.models import FieldDefinition, FieldOption, FieldType

pytestmark = pytest.mark.django_db


@pytest.fixture
def deleted_level(turnen_profile, level_field):
    """Profil mit Stufe = gelöschter Auswahlwert; Stufe ist Pflichtfeld."""
    option = level_field.options.first()
    set_values(turnen_profile, {"stufe": option.pk}, by=None)
    stored = option.pk
    option.delete()
    level_field.required = True
    level_field.save()
    turnen_profile.refresh_from_db()
    return stored


def test_form_offers_deleted_value_preselected(turnen, turnen_profile, level_field, deleted_level):
    form = form_for(turnen, self_service=False, profile=turnen_profile)(initial=initial_values(turnen_profile))
    choices = dict(form.fields["stufe"].choices)
    assert choices[KEEP_DELETED] == DELETED
    assert form.initial["stufe"] == KEEP_DELETED
    html = str(form["stufe"])
    assert f'value="{KEEP_DELETED}" selected' in html


def test_form_without_deleted_value_has_no_extra_choice(turnen, turnen_profile, level_field):
    form = form_for(turnen, self_service=False, profile=turnen_profile)()
    assert KEEP_DELETED not in dict(form.fields["stufe"].choices)


def test_saving_other_field_keeps_deleted_value(
    client_for, member_in_turnen, turnen, turnen_profile, weight_field, level_field, deleted_level
):
    url = reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk])
    r = client_for("club_admin").post(url, {"gewicht": "42", "stufe": KEEP_DELETED})
    assert r.status_code == 302
    turnen_profile.refresh_from_db()
    assert turnen_profile.values == {"stufe": deleted_level, "gewicht": "42"}


def test_required_deleted_value_changed_to_empty_shows_error(
    client_for, member_in_turnen, turnen, turnen_profile, level_field, deleted_level
):
    url = reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk])
    r = client_for("club_admin").post(url, {"stufe": ""})
    assert r.status_code == 200 and r.context["form"].errors.get("stufe")
    turnen_profile.refresh_from_db()
    assert turnen_profile.values == {"stufe": deleted_level}


def test_changing_deleted_value_to_existing_option(turnen_profile, level_field, deleted_level):
    option = level_field.options.first()
    set_values(turnen_profile, {"stufe": str(option.pk)}, by=None)
    assert turnen_profile.values == {"stufe": option.pk}


def test_self_service_keeps_deleted_value(client_for, users, turnen, level_field):
    from portal.people.models import DepartmentProfile

    me = users["trainer"].person
    profile, _ = DepartmentProfile.objects.get_or_create(person=me, department=turnen)
    option = level_field.options.first()
    set_values(profile, {"stufe": option.pk}, by=None)
    stored = option.pk
    option.delete()
    key = f"d{turnen.pk}"
    r = client_for("trainer").get(reverse("people:my_data"))
    assert DELETED in r.text
    client_for("trainer").post(
        reverse("people:my_data"), {"person": me.pk, "section": f"fields-{turnen.pk}", f"{key}-stufe": KEEP_DELETED}
    )
    profile.refresh_from_db()
    assert profile.values == {"stufe": stored}


def test_multi_choice_keeps_deleted_ids_unless_unchecked(turnen, turnen_profile):
    field = FieldDefinition.objects.create(department=turnen, key="kurse", label="Kurse", type=FieldType.MULTI_CHOICE)
    a, b = (FieldOption.objects.create(field=field, label=label, position=i) for i, label in enumerate("AB"))
    set_values(turnen_profile, {"kurse": [a.pk, b.pk]}, by=None)
    b_pk = b.pk
    b.delete()
    turnen_profile.refresh_from_db()
    initial = initial_values(turnen_profile)
    assert initial["kurse"] == [str(a.pk), KEEP_DELETED]
    form = form_for(turnen, self_service=False, profile=turnen_profile)
    assert KEEP_DELETED in dict(form().fields["kurse"].choices)
    set_values(turnen_profile, {"kurse": [KEEP_DELETED]}, by=None)
    assert turnen_profile.values["kurse"] == [b_pk]
    set_values(turnen_profile, {"kurse": [str(a.pk)]}, by=None)
    assert turnen_profile.values["kurse"] == [a.pk]


def test_value_from_former_type_kept(turnen, turnen_profile):
    field = FieldDefinition.objects.create(department=turnen, key="notiz", label="Notiz", type=FieldType.TEXT)
    set_values(turnen_profile, {"notiz": "frei"}, by=None)
    field.type = FieldType.CHOICE
    field.save()
    FieldOption.objects.create(field=field, label="X", position=1)
    turnen_profile.refresh_from_db()
    assert initial_values(turnen_profile)["notiz"] == KEEP_DELETED
    set_values(turnen_profile, {"notiz": KEEP_DELETED}, by=None)
    assert turnen_profile.values["notiz"] == "frei"


@pytest.fixture
def required_courses(turnen, turnen_profile):
    """Pflicht-Mehrfachauswahl, die nur einen gelöschten Wert hält."""
    field = FieldDefinition.objects.create(
        department=turnen, key="kurse", label="Kurse", type=FieldType.MULTI_CHOICE, required=True, position=5
    )
    option = FieldOption.objects.create(field=field, label="A", position=1)
    FieldOption.objects.create(field=field, label="B", position=2)
    set_values(turnen_profile, {"kurse": [option.pk]}, by=None)
    stored = option.pk
    option.delete()
    turnen_profile.refresh_from_db()
    return field, stored


def test_required_multi_choice_with_only_deleted_value_keeps_it(turnen_profile, weight_field, required_courses):
    _, stored = required_courses
    set_values(turnen_profile, {"kurse": [KEEP_DELETED], "gewicht": "40"}, by=None)
    assert turnen_profile.values == {"kurse": [stored], "gewicht": "40"}


def test_required_multi_choice_view_saves_other_fields(
    client_for, member_in_turnen, turnen, turnen_profile, weight_field, required_courses
):
    _, stored = required_courses
    url = reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk])
    r = client_for("club_admin").post(url, {"gewicht": "40", "kurse": [KEEP_DELETED]})
    assert r.status_code == 302
    turnen_profile.refresh_from_db()
    assert turnen_profile.values == {"kurse": [stored], "gewicht": "40"}


def test_former_type_value_with_new_option_is_refused(client_for, member_in_turnen, turnen, turnen_profile):
    field = FieldDefinition.objects.create(department=turnen, key="notiz", label="Notiz", type=FieldType.TEXT)
    set_values(turnen_profile, {"notiz": "frei"}, by=None)
    field.type = FieldType.MULTI_CHOICE
    field.save()
    option = FieldOption.objects.create(field=field, label="X", position=1)
    with pytest.raises(ValidationError, match="passt nicht mehr zum Feldtyp"):
        set_values(turnen_profile, {"notiz": [KEEP_DELETED, str(option.pk)]}, by=None)
    url = reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk])
    r = client_for("club_admin").post(url, {"notiz": [KEEP_DELETED, str(option.pk)]})
    assert r.status_code == 200 and "passt nicht mehr zum Feldtyp" in r.text
    turnen_profile.refresh_from_db()
    assert turnen_profile.values["notiz"] == "frei"


def test_stale_keep_deleted_without_deleted_ids_counts_as_empty(turnen, turnen_profile):
    """Veraltetes Formular: „(gelöschter Wert)“ allein, gespeichert ist aber nichts Gelöschtes → wie leer."""
    field = FieldDefinition.objects.create(
        department=turnen, key="kurse", label="Kurse", type=FieldType.MULTI_CHOICE, required=True
    )
    option = FieldOption.objects.create(field=field, label="A", position=1)
    set_values(turnen_profile, {"kurse": [option.pk]}, by=None)
    with pytest.raises(ValidationError, match="Pflichtfeld"):
        set_values(turnen_profile, {"kurse": [KEEP_DELETED]}, by=None)
    assert turnen_profile.values == {"kurse": [option.pk]}
    field.required = False
    field.save()
    set_values(turnen_profile, {"kurse": [KEEP_DELETED]}, by=None)
    assert "kurse" not in turnen_profile.values
