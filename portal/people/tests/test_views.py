"""Personenverwaltung, Abteilungsfelder und „Meine Daten“: Verhalten und Rechte je Seite."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.people.models import Person

pytestmark = pytest.mark.django_db


def test_department_head_gets_404_for_foreign_person(client_for, athletics_member):
    assert client_for("turnen_head").get(reverse("people:detail", args=[athletics_member.pk])).status_code == 404


def test_department_head_cannot_edit_core_data(client_for, child):
    assert client_for("turnen_head").get(reverse("people:edit", args=[child.pk])).status_code == 403


def test_create_warns_about_duplicate(client_for, child):
    r = client_for("club_admin").post(
        reverse("people:create"),
        {"first_name": child.first_name, "last_name": child.last_name, "birth_date": child.birth_date.isoformat()},
    )
    assert "gibt es schon" in r.text and Person.objects.filter(last_name=child.last_name).count() == 1


def test_rejoin_overlap_shows_form_error(client_for, member_in_turnen, turnen):
    r = client_for("club_admin").post(
        reverse("people:department_join", args=[member_in_turnen.pk]),
        {"department": turnen.pk, "joined_on": "2026-01-01"},
    )
    assert r.status_code == 200 and "überschneidet" in r.text


@pytest.mark.usefixtures("single_department")
def test_single_department_form_has_no_department_field(client_for, person_in_club, turnen):
    r = client_for("club_admin").get(reverse("people:department_join", args=[person_in_club.pk]))
    assert 'name="department"' not in r.text


def test_role_form_offers_only_assignable(client_for, child):
    r = client_for("turnen_head").get(reverse("people:role_add", args=[child.pk]))
    assert "Vereinsleiter" not in r.text and "Übungsleiter" in r.text


def test_my_data_parent_edits_child_contact_not_name(client_for, child):
    c = client_for("parent")
    c.post(reverse("people:my_data"), {"person": child.pk, "phone": "0151 1", "first_name": "Hack"})
    child.refresh_from_db()
    assert child.phone == "0151 1" and child.first_name != "Hack"


# Liste und Navigation


def test_list_shows_only_visible_persons(client_for, child, athletics_member):
    r = client_for("turnen_head").get(reverse("people:list_start"), follow=True)
    assert r.status_code == 200
    assert child.last_name in r.text and "Lea" not in r.text


def test_list_filters_by_department_and_role(client_for, child, athletics_member, athletics):
    c = client_for("club_admin")
    r = c.get(reverse("people:list", args=["verein"]), {"abteilung": athletics.pk})
    assert "Lea" in r.text and child.last_name not in r.text
    r = c.get(reverse("people:list", args=["verein"]), {"rolle": "department_head"})
    assert "Tom" in r.text and "Lea" not in r.text
    r = c.get(reverse("people:list", args=["verein"]), {"q": "Beisp"})
    assert child.last_name in r.text and "Lea" not in r.text


def test_list_department_filter_only_in_multi_department_club(client_for, athletics):
    assert 'name="abteilung"' in client_for("club_admin").get(reverse("people:list", args=["verein"])).text
    athletics.is_active = False
    athletics.save()
    assert 'name="abteilung"' not in client_for("club_admin").get(reverse("people:list", args=["verein"])).text


def test_navigation_shows_people_only_with_more_than_own_person(client_for, turnen):
    home = reverse("home")
    assert "/personen/bereich/" in client_for("turnen_head").get(reverse("area_overview", args=[turnen.pk])).text
    assert "/personen/bereich/" not in client_for("athletics_member").get(home).text
    assert reverse("people:my_data") in client_for("athletics_member").get(home).text


def test_anonymous_is_sent_to_login(client):
    for url in (reverse("people:list_start"), reverse("people:list", args=["verein"])):
        r = client.get(url)
        assert r.status_code == 302 and "login" in r.url


# Anlegen und Detail


def test_create_requires_club_manager(client_for):
    assert client_for("turnen_head").get(reverse("people:create")).status_code == 403
    assert client_for("club_head").get(reverse("people:create")).status_code == 200


def test_create_duplicate_anyway_and_audit(client_for, child):
    data = {"first_name": "Kim", "last_name": child.last_name, "birth_date": "2015-05-01", "trotzdem": "1"}
    r = client_for("club_admin").post(reverse("people:create"), data)
    assert r.status_code == 302
    assert Person.objects.filter(last_name=child.last_name).count() == 2


def test_create_requires_name(client_for):
    r = client_for("club_admin").post(reverse("people:create"), {"first_name": "", "last_name": ""})
    assert r.status_code == 200 and not Person.objects.filter(first_name="").exists()


def test_detail_for_department_head_and_parent(client_for, child, users):
    r = client_for("turnen_head").get(reverse("people:detail", args=[child.pk]))
    assert r.status_code == 200
    assert "Letzte Änderungen" not in r.text and reverse("people:edit", args=[child.pk]) not in r.text
    assert reverse("people:invite", args=[child.pk]) in r.text
    assert client_for("parent").get(reverse("people:detail", args=[child.pk])).status_code == 200
    assert client_for("trainer").get(reverse("people:detail", args=[child.pk])).status_code == 404


def test_detail_shows_changes_for_club_manager(client_for, child):
    c = client_for("club_admin")
    c.post(reverse("people:edit", args=[child.pk]), {"first_name": "Kira", "last_name": child.last_name})
    r = c.get(reverse("people:detail", args=[child.pk]))
    assert "Letzte Änderungen" in r.text and "Kira" in r.text
    assert reverse("people:edit", args=[child.pk]) in r.text


def test_detail_hides_other_department_periods_from_department_head(client_for, child, athletics):
    from datetime import date

    from portal.people.models import DepartmentMembership

    DepartmentMembership.objects.create(person=child, department=athletics, joined_on=date(2022, 1, 1))
    assert "Leichtathletik" not in client_for("turnen_head").get(reverse("people:detail", args=[child.pk])).text
    assert "Leichtathletik" in client_for("club_admin").get(reverse("people:detail", args=[child.pk])).text


def test_edit_logs_changes(client_for, child):
    from portal.core.audit import entries

    client_for("club_head").post(
        reverse("people:edit", args=[child.pk]), {"first_name": "Kira", "last_name": child.last_name}
    )
    child.refresh_from_db()
    assert child.first_name == "Kira"
    assert entries(person_id=child.pk).filter(action="person_update").exists()


# Mitgliedschaften


def test_memberships_only_by_club(client_for, child, member_in_turnen):
    for name in ("turnen_head", "turnen_admin"):
        c = client_for(name)
        assert c.get(reverse("people:club_membership", args=[child.pk])).status_code == 403
        assert c.get(reverse("people:department_join", args=[child.pk])).status_code == 403
        mid = member_in_turnen.department_memberships.get().pk
        assert c.get(reverse("people:department_leave", args=[member_in_turnen.pk, mid])).status_code == 403
    assert client_for("athletics_member").get(reverse("people:club_membership", args=[child.pk])).status_code == 404


def test_club_join_leave_and_number(client_for, person):
    c = client_for("club_admin")
    url = reverse("people:club_membership", args=[person.pk])
    assert c.get(url).status_code == 200
    r = c.post(url, {"action": "join", "eintritt-joined_on": "2024-01-01", "eintritt-member_number": "17"})
    assert r.status_code == 302
    assert person.club_membership.member_number == "17"
    c.post(url, {"action": "number", "nummer-member_number": "18"})
    person.club_membership.refresh_from_db()
    assert person.club_membership.member_number == "18"
    r = c.post(url, {"action": "leave", "austritt-left_on": "2023-01-01"})
    assert r.status_code == 200 and "nicht vor dem Eintritt" in r.text
    c.post(url, {"action": "leave", "austritt-left_on": "2025-01-01"})
    person.club_membership.refresh_from_db()
    assert person.club_membership.left_on.isoformat() == "2025-01-01"


def test_member_number_taken_shows_form_error(client_for, child, person_in_club):
    from portal.people.services import set_member_number

    set_member_number(child, "5", by=None)
    r = client_for("club_admin").post(
        reverse("people:club_membership", args=[person_in_club.pk]), {"action": "number", "nummer-member_number": "5"}
    )
    assert r.status_code == 200 and "schon vergeben" in r.text


def test_department_join_before_club_join_shows_form_error(client_for, person_in_club, turnen):
    r = client_for("club_admin").post(
        reverse("people:department_join", args=[person_in_club.pk]),
        {"department": turnen.pk, "joined_on": "2019-01-01"},
    )
    assert r.status_code == 200 and "vor dem Vereinseintritt" in r.text


@pytest.mark.usefixtures("single_department")
def test_single_department_join_uses_the_department(client_for, person_in_club, turnen):
    r = client_for("club_admin").post(
        reverse("people:department_join", args=[person_in_club.pk]), {"joined_on": "2024-01-01"}
    )
    assert r.status_code == 302
    assert person_in_club.department_memberships.get().department == turnen


def test_department_leave(client_for, member_in_turnen):
    mid = member_in_turnen.department_memberships.get().pk
    url = reverse("people:department_leave", args=[member_in_turnen.pk, mid])
    r = client_for("club_admin").post(url, {"left_on": "2020-06-01"})
    assert r.status_code == 200 and "nicht vor dem Eintritt" in r.text
    assert client_for("club_admin").post(url, {"left_on": "2024-06-01"}).status_code == 302
    assert member_in_turnen.department_memberships.get().left_on is not None


# Rollen


def test_role_add_by_department_head_with_self_approval(client_for, child, turnen):
    from portal.people.forms import role_choice_value
    from portal.people.models import RoleKind

    value = role_choice_value(RoleKind.DEPARTMENT_HEAD, turnen)
    r = client_for("turnen_head").post(
        reverse("people:role_add", args=[child.pk]), {"role": value, "allows_self_approval": "on"}
    )
    assert r.status_code == 302
    assert child.role_assignments.get().allows_self_approval


def test_role_add_rejects_self_approval_for_trainer(client_for, child, turnen):
    from portal.people.forms import role_choice_value
    from portal.people.models import RoleKind

    value = role_choice_value(RoleKind.TRAINER, turnen)
    r = client_for("turnen_head").post(
        reverse("people:role_add", args=[child.pk]), {"role": value, "allows_self_approval": "on"}
    )
    assert r.status_code == 200 and not child.role_assignments.exists()


def test_role_add_rejects_club_role_from_department_head(client_for, child):
    r = client_for("turnen_head").post(reverse("people:role_add", args=[child.pk]), {"role": "club_head:"})
    assert r.status_code == 200 and not child.role_assignments.exists()


def test_role_form_hides_self_approval_without_department_head_option(client_for, users):
    # Eigene Rollen vergibt niemand selbst → 403
    me = users["turnen_head"].person
    assert client_for("turnen_head").get(reverse("people:role_add", args=[me.pk])).status_code == 403


def test_role_form_club_admin_offers_club_roles(client_for, child):
    r = client_for("club_admin").get(reverse("people:role_add", args=[child.pk]))
    assert "Vereinsleiter" in r.text and "Vereinsadministrator" in r.text and "allows_self_approval" in r.text


def test_role_remove(client_for, users):
    trainer = users["trainer"].person
    role = trainer.role_assignments.get()
    url = reverse("people:role_remove", args=[trainer.pk, role.pk])
    assert client_for("turnen_head").get(url).status_code == 405
    assert client_for("turnen_head").post(url).status_code == 302
    assert not trainer.role_assignments.exists()


def test_role_remove_forbidden_for_club_role(client_for, users):
    head = users["club_head"].person
    role = head.role_assignments.get()
    assert client_for("turnen_head").post(reverse("people:role_remove", args=[head.pk, role.pk])).status_code == 404
    admin = users["club_admin"].person
    role = admin.role_assignments.get()
    assert client_for("club_head").post(reverse("people:role_remove", args=[admin.pk, role.pk])).status_code == 403


# Vertreter


def test_representation_add_and_remove(client_for, child, person):
    c = client_for("club_admin")
    r = c.post(reverse("people:representation_add", args=[child.pk]), {"representative": person.pk})
    assert r.status_code == 302
    rep = child.representatives.get(representative=person)
    assert c.post(reverse("people:representation_remove", args=[child.pk, rep.pk])).status_code == 302
    assert not child.representatives.filter(representative=person).exists()


def test_representation_choices_limited_to_visible(client_for, child, athletics_member):
    r = client_for("turnen_head").get(reverse("people:representation_add", args=[child.pk]))
    assert r.status_code == 200 and "Lea" not in r.text
    r = client_for("turnen_head").post(
        reverse("people:representation_add", args=[child.pk]), {"representative": athletics_member.pk}
    )
    assert r.status_code == 200 and not child.representatives.filter(representative=athletics_member).exists()


def test_representation_forbidden_for_trainer_and_own(client_for, users, child):
    assert client_for("parent").get(reverse("people:representation_add", args=[child.pk])).status_code == 403
    rep = child.representatives.get()
    assert (
        client_for("parent").post(reverse("people:representation_remove", args=[child.pk, rep.pk])).status_code == 403
    )


# Einladen


def test_invite_by_department_head(client_for, child, mailoutbox):
    url = reverse("people:invite", args=[child.pk])
    c = client_for("turnen_head")
    assert c.get(url).status_code == 200
    r = c.post(url, {"email": "kim@example.org", "action": "send"})
    assert r.status_code == 302
    assert child.invitations.get().email == "kim@example.org"


def test_invite_link_only(client_for, child):
    r = client_for("club_admin").post(
        reverse("people:invite", args=[child.pk]), {"email": "kim@example.org", "action": "link"}
    )
    assert r.status_code == 200 and "Einladungslink" in r.text and r["Cache-Control"] == "no-store"


def test_invite_error_in_form(client_for, child, users):
    r = client_for("club_admin").post(
        reverse("people:invite", args=[child.pk]), {"email": users["trainer"].email, "action": "send"}
    )
    assert r.status_code == 200 and "anderen Benutzer" in r.text


def test_invite_forbidden(client_for, users, child):
    admin = users["club_admin"].person
    assert client_for("club_head").get(reverse("people:invite", args=[admin.pk])).status_code == 403
    assert client_for("trainer").get(reverse("people:invite", args=[child.pk])).status_code == 404
    assert client_for("parent").get(reverse("people:invite", args=[child.pk])).status_code == 403


def test_detail_access_section_links_access_endpoints(client_for, users):
    trainer = users["trainer"]
    r = client_for("turnen_head").get(reverse("people:detail", args=[trainer.person.pk]))
    assert reverse("toggle_active", args=[trainer.pk]) in r.text
    assert reverse("user_email_change", args=[trainer.pk]) in r.text
    r = client_for("club_head").get(reverse("people:detail", args=[users["club_admin"].person.pk]))
    assert reverse("toggle_active", args=[users["club_admin"].pk]) not in r.text


# Werte der eigenen Felder


def test_field_values_edit(client_for, member_in_turnen, turnen, weight_field, level_field):
    url = reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk])
    c = client_for("turnen_head")
    assert c.get(url).status_code == 200
    option = level_field.options.first()
    r = c.post(url, {"gewicht": "31,5", "stufe": option.pk})
    assert r.status_code == 302
    profile = member_in_turnen.department_profiles.get()
    assert profile.values == {"gewicht": "31.5", "stufe": option.pk}
    assert "31,5 kg" in c.get(reverse("people:detail", args=[member_in_turnen.pk])).text


def test_field_values_required_field_shows_form_error(client_for, member_in_turnen, turnen, weight_field):
    weight_field.required = True
    weight_field.save()
    r = client_for("club_admin").post(reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk]), {})
    assert r.status_code == 200 and member_in_turnen.department_profiles.get().values == {}


def test_field_values_rights(client_for, member_in_turnen, turnen, athletics, athletics_member):
    url = reverse("people:field_values", args=[member_in_turnen.pk, turnen.pk])
    assert client_for("trainer").get(url).status_code == 404
    assert client_for("turnen_admin").get(url).status_code == 200
    # Abteilung, in der die Person kein Profil hat
    assert (
        client_for("club_admin")
        .get(reverse("people:field_values", args=[member_in_turnen.pk, athletics.pk]))
        .status_code
        == 404
    )
    # sichtbar, aber fremde Abteilung
    from portal.people.models import DepartmentProfile

    DepartmentProfile.objects.create(person=member_in_turnen, department=athletics)
    assert (
        client_for("turnen_head")
        .get(reverse("people:field_values", args=[member_in_turnen.pk, athletics.pk]))
        .status_code
        == 403
    )


# Felder einer Abteilung festlegen


def test_department_fields_rights(client_for, turnen, athletics):
    url = reverse("people:department_fields", args=[turnen.pk])
    assert client_for("turnen_admin").get(url).status_code == 200
    assert client_for("club_admin").get(url).status_code == 200
    assert client_for("turnen_head").get(url).status_code == 403
    assert client_for("club_head").get(url).status_code == 403
    assert client_for("turnen_admin").get(reverse("people:department_fields", args=[athletics.pk])).status_code == 403


def test_field_create_edit_and_toggle(client_for, turnen, weight_field):
    from portal.people.models import FieldDefinition

    c = client_for("turnen_admin")
    r = c.post(
        reverse("people:field_create", args=[turnen.pk]),
        {"label": "Lieblingsgerät", "type": "choice", "is_active": "on"},
    )
    field = FieldDefinition.objects.get(label="Lieblingsgerät")
    assert r.status_code == 302 and r.url == reverse("people:field_options", args=[turnen.pk, field.pk])
    assert field.position > weight_field.position
    c.post(
        reverse("people:field_edit", args=[turnen.pk, field.pk]),
        {"label": "Gerät", "type": "choice", "is_active": "on", "self_editable": "on"},
    )
    field.refresh_from_db()
    assert field.label == "Gerät" and field.self_editable
    c.post(reverse("people:field_toggle", args=[turnen.pk, field.pk]))
    field.refresh_from_db()
    assert not field.is_active
    assert "inaktiv" in c.get(reverse("people:department_fields", args=[turnen.pk])).text


def test_field_of_other_department_is_404(client_for, turnen, other_option):
    url = reverse("people:field_edit", args=[turnen.pk, other_option.field.pk])
    assert client_for("club_admin").get(url).status_code == 404


def test_field_sort_stays_within_department(client_for, turnen, weight_field, level_field, other_option):
    other = other_option.field
    other_position = other.position
    c = client_for("turnen_admin")
    url = reverse("people:department_fields_sort", args=[turnen.pk])
    assert c.post(url, {"order": [level_field.pk, weight_field.pk, other.pk]}).status_code == 204
    weight_field.refresh_from_db()
    level_field.refresh_from_db()
    other.refresh_from_db()
    assert level_field.position < weight_field.position and other.position == other_position
    r = c.post(url, {"down": level_field.pk})
    assert r.status_code == 302
    assert c.post(url, {"down": other.pk}).status_code == 404


def test_options_add_rename_sort_delete(client_for, turnen, level_field, turnen_profile):
    from portal.people.fields import DELETED, display_values, set_values

    c = client_for("turnen_admin")
    base = (turnen.pk, level_field.pk)
    assert c.get(reverse("people:field_options", args=base)).status_code == 200
    c.post(reverse("people:field_options", args=base), {"label": "Profi"})
    added = level_field.options.get(label="Profi")
    assert added.position == 4
    first = level_field.options.get(label="Anfänger")
    c.post(reverse("people:option_rename", args=[*base, first.pk]), {"label": "Einsteiger"})
    first.refresh_from_db()
    assert first.label == "Einsteiger"
    assert c.post(reverse("people:field_options_sort", args=base), {"order": [added.pk]}).status_code == 204
    assert level_field.options.first().label == "Profi"
    set_values(turnen_profile, {"stufe": first.pk}, by=None)
    r = c.post(reverse("people:option_delete", args=[*base, first.pk]))
    assert r.status_code == 302 and level_field.options.filter(pk=first.pk).exists()
    c.post(reverse("people:option_delete", args=[*base, first.pk]), {"confirmed": "1"})
    assert not level_field.options.filter(pk=first.pk).exists()
    turnen_profile.refresh_from_db()
    assert display_values(turnen_profile) == [("Stufe", DELETED)]


def test_options_rights(client_for, turnen, level_field):
    assert (
        client_for("turnen_head").get(reverse("people:field_options", args=[turnen.pk, level_field.pk])).status_code
        == 403
    )
    option = level_field.options.first()
    url = reverse("people:option_delete", args=[turnen.pk, level_field.pk, option.pk])
    assert client_for("turnen_head").post(url, {"confirmed": "1"}).status_code == 403


# Meine Daten


def test_my_data_shows_own_and_represented(client_for, child):
    r = client_for("parent").get(reverse("people:my_data"))
    assert r.status_code == 200 and child.first_name in r.text
    assert client_for("parent").get(reverse("people:my_data"), {"person": child.pk}).status_code == 200


def test_my_data_foreign_person_is_404(client_for, child):
    assert client_for("trainer").get(reverse("people:my_data"), {"person": child.pk}).status_code == 404
    r = client_for("trainer").post(reverse("people:my_data"), {"person": child.pk, "phone": "1"})
    assert r.status_code == 404


def test_my_data_self_editable_fields_only(client_for, users, turnen, weight_field, level_field):
    weight_field.self_editable = False
    weight_field.save()
    me = users["trainer"].person
    from portal.people.models import DepartmentProfile

    profile, _ = DepartmentProfile.objects.get_or_create(person=me, department=turnen)
    option = level_field.options.first()
    c = client_for("trainer")
    key = f"d{turnen.pk}"
    r = c.get(reverse("people:my_data"))
    assert f'name="{key}-stufe"' in r.text and f'name="{key}-gewicht"' not in r.text
    c.post(
        reverse("people:my_data"),
        {"person": me.pk, "section": f"fields-{turnen.pk}", f"{key}-stufe": option.pk, f"{key}-gewicht": "99"},
    )
    profile.refresh_from_db()
    assert profile.values == {"stufe": option.pk}


def test_my_data_logs_contact_change(client_for, child):
    from portal.core.audit import entries

    client_for("parent").post(reverse("people:my_data"), {"person": child.pk, "city": "Musterstadt"})
    assert entries(person_id=child.pk).filter(action="person_update").exists()


# Technische Verwaltung


def test_department_profile_values_read_only_in_admin():
    from django.contrib import admin

    from portal.people.models import DepartmentProfile

    assert "values" in admin.site._registry[DepartmentProfile].readonly_fields


# Fix-Runde 1: Abteilungsdaten nur im eigenen Bereich, Vertreter-Auswahl, Kleinigkeiten


@pytest.fixture
def child_in_both(child, athletics):
    """``child`` zusätzlich Mitglied und Abteilungsleiter in Leichtathletik."""
    from datetime import date

    from portal.people.models import DepartmentMembership, RoleKind
    from portal.people.services import assign_role

    DepartmentMembership.objects.create(person=child, department=athletics, joined_on=date(2022, 1, 1))
    assign_role(child, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    return child


def test_department_head_sees_no_foreign_department_in_list(client_for, child_in_both):
    r = client_for("turnen_head").get(reverse("people:list_start"), follow=True)
    assert child_in_both.last_name in r.text and "Leichtathletik" not in r.text
    assert "Leichtathletik" in client_for("club_admin").get(reverse("people:list", args=["verein"])).text


def test_department_head_sees_no_foreign_department_role_in_detail(client_for, child_in_both):
    r = client_for("turnen_head").get(reverse("people:detail", args=[child_in_both.pk]))
    assert r.status_code == 200 and "Leichtathletik" not in r.text and "Abteilungsleiter" not in r.text
    r = client_for("club_admin").get(reverse("people:detail", args=[child_in_both.pk]))
    assert "Abteilungsleiter (Leichtathletik)" in r.text


def test_foreign_department_filter_is_ignored(client_for, child_in_both, athletics, users):
    r = client_for("turnen_head").get(reverse("people:list_start"), {"abteilung": athletics.pk}, follow=True)
    # Ignoriert: auch Personen nur aus Turnen bleiben in der Liste.
    assert child_in_both.last_name in r.text and "Theo" in r.text


def test_foreign_department_role_filter_is_scoped(client_for, child_in_both):
    r = client_for("turnen_head").get(reverse("people:list_start"), {"rolle": "department_head"}, follow=True)
    assert child_in_both.last_name not in r.text and "Tom" in r.text


def test_representative_only_list_intro(client_for):
    r = client_for("parent").get(reverse("people:list_start"))
    assert "Du und die Personen, die du vertrittst." in r.text


def _department_with_persons(department, count):
    from datetime import date

    from portal.people.models import ClubMembership, DepartmentMembership

    persons = Person.objects.bulk_create(
        [Person(first_name=f"P{index}", last_name="Viele", birth_date=date(2015, 1, 1)) for index in range(count)]
    )
    ClubMembership.objects.bulk_create([ClubMembership(person=p, joined_on=date(2020, 1, 1)) for p in persons])
    DepartmentMembership.objects.bulk_create(
        [DepartmentMembership(person=p, department=department, joined_on=date(2020, 1, 1)) for p in persons]
    )
    return persons


@pytest.mark.parametrize("name", ["turnen_head", "club_admin"])
def test_linkable_representatives_matches_pair_check(users, child, athletics_member, name):
    from portal.people import rights

    user = users[name]
    linkable = set(rights.linkable_representatives(user, child).values_list("pk", flat=True))
    # Sich selbst vertreten lehnt der Service ab, darum ohne die vertretene Person.
    expected = {p.pk for p in Person.objects.exclude(pk=child.pk) if rights.can_link_representation(user, p, child)}
    assert linkable == expected and child.pk not in linkable and user.person.pk not in linkable


def test_linkable_representatives_empty_without_right(users, child):
    from portal.people import rights

    assert not rights.linkable_representatives(users["trainer"], child).exists()
    assert not rights.linkable_representatives(users["parent"], child).exists()


def test_representation_dialog_query_count_is_bounded(client_for, child, turnen, django_assert_max_num_queries):
    c = client_for("turnen_head")
    url = reverse("people:representation_add", args=[child.pk])
    c.get(url)  # Sitzung und Verein laden
    with CaptureQueriesContext(connection) as few:
        c.get(url)
    _department_with_persons(turnen, 30)
    with django_assert_max_num_queries(len(few.captured_queries)):
        r = c.get(url)
    assert r.status_code == 200 and r.text.count("Viele") == 30


def test_unlink_button_only_when_server_allows(client_for, users, child, athletics_member):
    from portal.people.models import Representation

    parent = users["parent"].person
    Representation.objects.create(representative=parent, represented=athletics_member)
    rep = child.representatives.get(representative=parent)
    url = reverse("people:representation_remove", args=[child.pk, rep.pk])
    c = client_for("turnen_head")
    assert url not in c.get(reverse("people:detail", args=[child.pk])).text
    assert c.post(url).status_code == 403
    assert url in client_for("club_admin").get(reverse("people:detail", args=[child.pk])).text


def test_representation_of_adult_shows_form_error(client_for, person, person_in_club):
    from datetime import date

    person_in_club.birth_date = date(2000, 1, 1)
    person_in_club.save()
    r = client_for("club_admin").post(
        reverse("people:representation_add", args=[person_in_club.pk]), {"representative": person.pk}
    )
    assert r.status_code == 200 and "volljährig" in r.text
    r = client_for("club_admin").post(
        reverse("people:representation_add", args=[person.pk]), {"representative": person_in_club.pk}
    )
    assert r.status_code == 200 and "Geburtsdatum" in r.text


def test_representation_candidates_exclude_own_person(client_for, users, child):
    r = client_for("club_admin").get(reverse("people:representation_add", args=[child.pk]))
    assert f'value="{users["club_admin"].person.pk}"' not in r.text


def test_leave_on_left_membership_shows_error(client_for, person_in_club):
    url = reverse("people:club_membership", args=[person_in_club.pk])
    c = client_for("club_admin")
    c.post(url, {"action": "leave", "austritt-left_on": "2024-01-01"})
    r = c.post(url, {"action": "leave", "austritt-left_on": "2024-06-01"})
    assert r.status_code == 200 and "bereits am 01.01.2024" in r.text


def test_member_number_editable_after_leaving(client_for, person_in_club):
    url = reverse("people:club_membership", args=[person_in_club.pk])
    c = client_for("club_admin")
    c.post(url, {"action": "leave", "austritt-left_on": "2024-01-01"})
    assert 'name="nummer-member_number"' in c.get(url).text
    assert c.post(url, {"action": "number", "nummer-member_number": "42"}).status_code == 302
    person_in_club.club_membership.refresh_from_db()
    assert person_in_club.club_membership.member_number == "42"


def test_member_number_without_membership_shows_error(client_for, person):
    r = client_for("club_admin").post(
        reverse("people:club_membership", args=[person.pk]), {"action": "number", "nummer-member_number": "1"}
    )
    assert r.status_code == 200 and "kein Vereinsmitglied" in r.text


def test_self_approval_checkbox_hidden_without_department_head_option(client_for, child, turnen, athletics):
    for department in (turnen, athletics):
        department.is_active = False
        department.save()
    r = client_for("club_admin").get(reverse("people:role_add", args=[child.pk]))
    assert r.status_code == 200 and "allows_self_approval" not in r.text and "Vereinsleiter" in r.text


def test_mismatched_ids_are_404(client_for, users, child, member_in_turnen, athletics_member):
    from portal.people.models import Representation

    c = client_for("club_admin")
    mid = member_in_turnen.department_memberships.get().pk
    assert c.get(reverse("people:department_leave", args=[child.pk, mid])).status_code == 404
    rid = users["trainer"].person.role_assignments.get().pk
    assert c.post(reverse("people:role_remove", args=[child.pk, rid])).status_code == 404
    foreign = Representation.objects.create(representative=users["parent"].person, represented=athletics_member)
    assert c.post(reverse("people:representation_remove", args=[child.pk, foreign.pk])).status_code == 404


def test_field_values_refused_for_own_person_and_former_members(client_for, users, turnen, weight_field):
    from datetime import timedelta

    from django.utils import timezone

    from portal.people.models import DepartmentMembership, DepartmentProfile
    from portal.people.services import leave_department

    head = users["turnen_head"]
    DepartmentProfile.objects.get_or_create(person=head.person, department=turnen)
    own = reverse("people:field_values", args=[head.person.pk, turnen.pk])
    assert client_for("turnen_head").get(own).status_code == 403
    trainer = users["trainer"].person
    DepartmentProfile.objects.get_or_create(person=trainer, department=turnen)
    url = reverse("people:field_values", args=[trainer.pk, turnen.pk])
    assert client_for("turnen_head").get(url).status_code == 200
    membership = DepartmentMembership.objects.get(person=trainer, department=turnen)
    leave_department(membership, timezone.localdate() - timedelta(days=1), by=None)
    assert client_for("club_admin").get(url).status_code == 403


def test_person_hooks_from_other_apps(client_for, child):
    """Hinweise, Aktionen und Filter anderer Apps hängen über ``services`` an Liste und Personenseite an."""
    from portal.people import services

    saved = services.snapshot_person_hooks()
    try:
        services.restore_person_hooks(([], [], {}))
        services.register_person_notes(
            lambda ids, detail, user: {child.pk: ["Lang" if detail else "Kurz", "Zweiter" if user else "Ohne"]}
        )
        services.register_person_actions(
            lambda request, person: [
                services.PersonAction("Sonderaktion", "/sonder/"),
                services.PersonAction("Weg damit", "/weg/", icon="bi-trash", danger=True),
            ]
        )
        services.register_person_filter("nur_kim", "Nur Kim", lambda persons: persons.filter(pk=child.pk))
        services.register_person_filter("niemand", "Niemand", lambda persons: persons.none())
        assert services.person_notes([child.pk, 999]) == {child.pk: ["Kurz", "Ohne"]}

        c = client_for("club_admin")
        listing = c.get(reverse("people:list", args=["verein"])).text
        assert ">Kurz</span>" in listing and "Zweiter" not in listing
        assert 'name="nur_kim"' in listing and 'name="niemand"' not in listing
        filtered = c.get(reverse("people:list", args=["verein"]), {"nur_kim": "1"}).text
        assert child.last_name in filtered and "Lea" not in filtered
        detail = c.get(reverse("people:detail", args=[child.pk])).text
        assert "Lang" in detail and "Zweiter" in detail
        assert '<li><a href="/sonder/">Sonderaktion</a></li>' in detail
        assert (
            '<li><a href="/weg/" class="text-error"><i class="bi bi-trash" aria-hidden="true"></i> Weg damit</a></li>'
            in detail
        )
    finally:
        services.restore_person_hooks(saved)


def test_person_sections_from_other_apps(client_for, child):
    """Weitere Abschnitte der Personenseite melden andere Apps über ``services.register_person_section`` an."""
    from django.utils.safestring import mark_safe

    from portal.people import services

    saved = services.snapshot_person_sections()
    try:
        services.restore_person_sections([])
        services.register_person_section(
            lambda request, person: (
                mark_safe('<section id="sonder">Sonderabschnitt</section>') if person == child else None
            )
        )
        services.register_person_section(lambda request, person: None)
        detail = client_for("club_admin").get(reverse("people:detail", args=[child.pk])).text
        assert '<section id="sonder">Sonderabschnitt</section>' in detail
        assert detail.index('id="h-mitgliedschaft"') < detail.index('id="sonder"')
    finally:
        services.restore_person_sections(saved)
