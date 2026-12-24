"""Nachträge zu Personen, Mitgliedschaften und eigenen Feldern: Fehlerpfade, Feldart-Wechsel, Schlüssel, Protokoll,
Blättern in der Personenliste."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.people.fields import clean_value, display_values, form_for, set_values
from portal.people.models import DepartmentMembership, FieldDefinition, FieldType, Person, Representation, RoleKind
from portal.people.services import (
    MembershipError,
    assign_role,
    join_club,
    join_department,
    leave_club,
    update_person,
)

pytestmark = pytest.mark.django_db


# Vereinsaustritt


def test_leave_club_without_membership_fails(person):
    with pytest.raises(MembershipError, match="kein Vereinsmitglied"):
        leave_club(person, date(2026, 1, 1), by=None)


def test_leave_club_before_department_entry_fails(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2024, 1, 1), by=None)
    with pytest.raises(MembershipError, match="vor dem Eintritt in eine Abteilung"):
        leave_club(person, date(2023, 6, 1), by=None)
    assert person.club_membership.left_on is None


def test_leave_club_truncates_later_ending_period(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    period = DepartmentMembership.objects.get(person=person)
    period.left_on = date(2030, 12, 31)
    period.save()
    leave_club(person, date(2025, 6, 30), by=None)
    period.refresh_from_db()
    assert period.left_on == date(2025, 6, 30)


def test_club_level_trainer_survives_leave_club(person, turnen):
    join_club(person, date(2020, 1, 1), by=None)
    join_department(person, turnen, date(2021, 1, 1), by=None)
    assign_role(person, RoleKind.TRAINER, None, by=None)
    assign_role(person, RoleKind.TRAINER, turnen, by=None)
    leave_club(person, timezone.localdate() - timedelta(days=3), by=None)
    remaining = list(person.role_assignments.values_list("kind", "department"))
    assert remaining == [(RoleKind.TRAINER, None)]


# Personendaten


def test_update_person_rejects_other_fields(person):
    with pytest.raises(ValueError, match="pk"):
        update_person(person, {"pk": 99}, by=None, fields=("pk",))
    with pytest.raises(ValueError):
        update_person(person, {"first_name": "X"}, by=None, fields=("first_name", "created_at"))
    person.refresh_from_db()
    assert person.first_name == "Mia"


# Eigene Felder


def test_type_change_after_values_exist_displays_safely(turnen, turnen_profile):
    field = FieldDefinition.objects.create(department=turnen, key="wert", label="Wert", type=FieldType.NUMBER)
    set_values(turnen_profile, {"wert": "30,5"}, by=None)
    expected = {
        FieldType.DATE: "30.5",
        FieldType.BOOLEAN: "Nein",
        FieldType.CHOICE: "(gelöschter Wert)",
        FieldType.MULTI_CHOICE: "",
        FieldType.TEXT: "30.5",
    }
    for kind, shown in expected.items():
        field.type = kind
        field.save()
        assert dict(display_values(turnen_profile))["Wert"] == shown, kind
        form_for(turnen, self_service=False, profile=turnen_profile)()  # baut ohne Fehler


@pytest.mark.parametrize(
    ("stored", "shown"), [(True, "Ja"), ("true", "Ja"), ("1", "Ja"), (False, "Nein"), ("nein", "Nein"), (5, "Nein")]
)
def test_boolean_display_only_true_values_are_yes(turnen, turnen_profile, stored, shown):
    FieldDefinition.objects.create(department=turnen, key="flag", label="Flag", type=FieldType.BOOLEAN)
    turnen_profile.values = {"flag": stored}
    turnen_profile.save()
    assert display_values(turnen_profile) == [("Flag", shown)]


def test_key_suffix_for_equal_labels(turnen):
    first = FieldDefinition.objects.create(department=turnen, label="Größe")
    second = FieldDefinition.objects.create(department=turnen, label="Größe")
    third = FieldDefinition.objects.create(department=turnen, label="Größe")
    assert (first.key, second.key, third.key) == ("groesse", "groesse_2", "groesse_3")


def test_key_truncated_to_60_before_suffix(turnen):
    label = "Sehr langer Feldname " * 4  # 84 Zeichen
    first = FieldDefinition.objects.create(department=turnen, label=label)
    second = FieldDefinition.objects.create(department=turnen, label=label)
    assert len(first.key) <= 60 and len(second.key) <= 60
    assert second.key.endswith("_2") and second.key[:-2] == first.key[: len(second.key) - 2].rstrip("_")
    first.full_clean()
    second.full_clean()


def test_inactive_field_ignored(turnen, turnen_profile, weight_field):
    weight_field.is_active = False
    weight_field.save()
    set_values(turnen_profile, {"gewicht": "50"}, by=None)
    assert turnen_profile.values == {}
    turnen_profile.values = {"gewicht": "40"}
    turnen_profile.save()
    assert display_values(turnen_profile) == []
    assert "gewicht" not in form_for(turnen, self_service=False)().fields


@pytest.mark.parametrize("raw", ["1e5", "1E5", "2,5e3", "Infinity", "NaN", "1.2.3"])
def test_number_rejects_exponent_and_specials(weight_field, raw):
    with pytest.raises(ValidationError):
        clean_value(weight_field, raw)


def test_number_form_rejects_exponent(turnen, weight_field):
    form = form_for(turnen, self_service=False)({"gewicht": "1e5"})
    assert not form.is_valid() and "gewicht" in form.errors
    form = form_for(turnen, self_service=False)({"gewicht": "42,5"})
    assert form.is_valid(), form.errors


def test_audit_diff_content(turnen_profile, weight_field, level_field):
    option = level_field.options.first()
    set_values(turnen_profile, {"gewicht": "40", "stufe": option.pk}, by=None)
    set_values(turnen_profile, {"gewicht": "41,5", "stufe": ""}, by=None)
    entry = AuditEntry.objects.filter(action="profile_update").latest("pk")
    assert entry.changes == {"Gewicht": ["40 kg", "41,5 kg"], "Stufe": ["Anfänger", None]}


def test_audit_diff_with_equal_labels_keeps_both(turnen, turnen_profile):
    FieldDefinition.objects.create(department=turnen, key="notiz", label="Notiz", type=FieldType.TEXT)
    FieldDefinition.objects.create(department=turnen, key="notiz_2", label="Notiz", type=FieldType.TEXT)
    set_values(turnen_profile, {"notiz": "a", "notiz_2": "b"}, by=None)
    entry = AuditEntry.objects.get(action="profile_update")
    assert entry.changes == {"Notiz (notiz)": [None, "a"], "Notiz (notiz_2)": [None, "b"]}


# Personenliste


def _many_persons(count: int) -> None:
    Person.objects.bulk_create(Person(first_name=f"V{i:03}", last_name=f"Nachname{i:03}") for i in range(count))


def test_person_list_paginates_50_per_page(client_for):
    _many_persons(60)
    client = client_for("club_admin")
    first = client.get(reverse("people:list", args=["verein"]))
    total = Person.objects.count()
    assert len(first.context["rows"]) == 50 and f"{total} Personen" in first.text
    assert "seite=2" in first.text
    second = client.get(reverse("people:list", args=["verein"]), {"seite": 2})
    assert len(second.context["rows"]) == total - 50
    names = {row["person"].pk for row in first.context["rows"]} & {row["person"].pk for row in second.context["rows"]}
    assert not names


def test_person_list_pagination_keeps_filters(client_for):
    _many_persons(60)
    text = client_for("club_admin").get(reverse("people:list", args=["verein"]), {"q": "Nachname", "rolle": ""}).text
    assert "?q=Nachname&amp;rolle=&amp;seite=2" in text


def test_person_list_shows_all_departments_of_represented_person(client_for, users, child, athletics):
    """Wie auf der Detailseite: Bei eigenen und vertretenen Personen alle Abteilungen, auch fremde."""
    join_department(child, athletics, date(2021, 1, 1), by=None)
    rows = client_for("parent").get(reverse("people:list_start")).context["rows"]
    row = next(row for row in rows if row["person"] == child)
    assert {d.name for d in row["departments"]} == {"Turnen", "Leichtathletik"}
    assert Representation.objects.filter(represented=child).exists()


def test_person_list_restricts_departments_for_managed_persons(client_for, users, child, athletics):
    join_department(child, athletics, date(2021, 1, 1), by=None)
    rows = client_for("turnen_head").get(reverse("people:list_start"), follow=True).context["rows"]
    row = next(row for row in rows if row["person"] == child)
    assert [d.name for d in row["departments"]] == ["Turnen"]
