from datetime import date

import pytest
from django.core.exceptions import ValidationError

from portal.core.models import AuditEntry
from portal.people.fields import clean_value, display_values, form_for, set_values
from portal.people.models import DepartmentProfile, FieldDefinition, FieldOption, FieldType
from portal.people.services import join_department, leave_department


def test_number_with_unit_roundtrip(turnen_profile, weight_field):
    set_values(turnen_profile, {"gewicht": "42,5"}, by=None)
    assert display_values(turnen_profile) == [("Gewicht", "42,5 kg")]


def test_number_accepts_dot_and_rejects_text(weight_field):
    assert clean_value(weight_field, "42.5") == "42.5"
    with pytest.raises(ValidationError):
        clean_value(weight_field, "viel")


def test_choice_rejects_foreign_option(level_field, other_option):
    with pytest.raises(ValidationError):
        clean_value(level_field, other_option.pk)


def test_deleted_option_shows_placeholder(turnen_profile, level_field, weight_field):
    opt = level_field.options.first()
    set_values(turnen_profile, {"stufe": opt.pk}, by=None)
    opt.delete()
    assert display_values(turnen_profile) == [("Stufe", "(gelöschter Wert)")]
    set_values(turnen_profile, {"gewicht": "40"}, by=None)
    assert dict(display_values(turnen_profile))["Gewicht"] == "40 kg"


def test_self_service_ignores_locked_fields(turnen_profile, level_field):
    level_field.self_editable = False
    level_field.save()
    set_values(turnen_profile, {"stufe": level_field.options.first().pk}, by=None, self_service=True)
    assert "stufe" not in turnen_profile.values


def test_required_enforced_only_for_staff(turnen_profile, weight_field):
    weight_field.required = True
    weight_field.save()
    with pytest.raises(ValidationError):
        set_values(turnen_profile, {"gewicht": ""}, by=None)
    set_values(turnen_profile, {"gewicht": ""}, by=None, self_service=True)


def test_multi_choice_and_boolean_and_date(turnen, turnen_profile, level_field):
    multi = FieldDefinition.objects.create(
        department=turnen, key="geraete", label="Geräte", type=FieldType.MULTI_CHOICE
    )
    a = FieldOption.objects.create(field=multi, label="Reck", position=1)
    b = FieldOption.objects.create(field=multi, label="Barren", position=2)
    flag = FieldDefinition.objects.create(department=turnen, key="foto", label="Fotoerlaubnis", type=FieldType.BOOLEAN)
    day = FieldDefinition.objects.create(department=turnen, key="attest", label="Attest", type=FieldType.DATE)
    set_values(turnen_profile, {"geraete": [a.pk, b.pk], "foto": True, "attest": "2026-03-01"}, by=None)
    shown = dict(display_values(turnen_profile))
    assert shown["Geräte"] == "Reck, Barren"
    assert shown["Fotoerlaubnis"] == "Ja"
    assert shown["Attest"] == "01.03.2026"
    with pytest.raises(ValidationError):
        clean_value(multi, [level_field.options.first().pk])
    assert day.key == "attest" and flag.key == "foto"


def test_set_values_is_audited(turnen_profile, weight_field):
    set_values(turnen_profile, {"gewicht": "40"}, by=None)
    entry = AuditEntry.objects.get(action="profile_update")
    assert entry.person_id == turnen_profile.person_id


def test_values_survive_rejoin(member_in_turnen, turnen, weight_field):
    profile = DepartmentProfile.objects.get(person=member_in_turnen, department=turnen)
    set_values(profile, {"gewicht": "40"}, by=None)
    leave_department(member_in_turnen.department_memberships.get(), date(2026, 1, 31), by=None)
    join_department(member_in_turnen, turnen, date(2026, 6, 1), by=None)
    assert DepartmentProfile.objects.get(person=member_in_turnen, department=turnen).values == {"gewicht": "40"}


def test_form_for_builds_fields_and_skips_locked(turnen, weight_field, level_field):
    level_field.self_editable = False
    level_field.save()
    assert set(form_for(turnen, self_service=False).base_fields) == {"gewicht", "stufe"}
    assert set(form_for(turnen, self_service=True).base_fields) == {"gewicht"}
    form = form_for(turnen, self_service=False)(data={"gewicht": "42,5", "stufe": level_field.options.first().pk})
    assert form.is_valid(), form.errors


def test_key_is_generated_and_immutable(turnen):
    field = FieldDefinition.objects.create(department=turnen, label="Schuhgröße", type=FieldType.NUMBER)
    assert field.key == "schuhgroesse"
    field.label = "Anders"
    field.save()
    assert field.key == "schuhgroesse"


def test_set_values_rolls_back_when_audit_fails(turnen_profile, weight_field, monkeypatch):
    from portal.core import audit

    def fail(*args, **kwargs):
        raise RuntimeError("Protokoll nicht erreichbar")

    monkeypatch.setattr(audit, "log", fail)
    with pytest.raises(RuntimeError):
        set_values(turnen_profile, {"gewicht": "40"}, by=None)
    assert DepartmentProfile.objects.get(pk=turnen_profile.pk).values == {}
