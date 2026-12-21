"""Technische Verwaltung: jedes Modell erreichbar, Änderungen protokolliert, Geheimnisse verborgen."""

from __future__ import annotations

from datetime import date

import pytest
from django import forms
from django.apps import apps
from django.contrib import admin
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import EmailChange, Invitation, KnownDevice
from portal.accounts.tests.factories import make_user
from portal.club.models import Club, Department
from portal.core.admin import PortalAdmin
from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role, join_club, join_department, link_representative

# Modelle, die bewusst nicht in der technischen Verwaltung stehen (mit Grund)
NOT_IN_ADMIN: dict[str, str] = {}


def portal_models() -> list[type]:
    return [m for m in apps.get_models() if m.__module__.startswith("portal.")]


def test_every_model_reachable_and_audited() -> None:
    inline_models = {inline.model for model_admin in admin.site._registry.values() for inline in model_admin.inlines}
    missing = [
        m._meta.label
        for m in portal_models()
        if m not in admin.site._registry and m not in inline_models and m._meta.label not in NOT_IN_ADMIN
    ]
    assert not missing, f"In der technischen Verwaltung fehlen: {missing} (registrieren oder NOT_IN_ADMIN)"
    unaudited = [
        m._meta.label
        for m, model_admin in admin.site._registry.items()
        if m in portal_models() and m is not AuditEntry and not isinstance(model_admin, PortalAdmin)
    ]
    assert not unaudited, f"Nicht von PortalAdmin abgeleitet, Änderungen würden nicht protokolliert: {unaudited}"


@pytest.fixture
def tech(client, db):
    user = make_user("technik@example.org", RoleKind.CLUB_ADMIN)
    client.force_login(user)
    return user


def sample_data(user) -> None:
    """Mindestens ein Datensatz für die meisten Modelle, damit auch die Änderungsseiten geöffnet werden."""
    Club.load()
    turnen = Department.objects.create(name="Turnen")
    child = Person.objects.create(first_name="Mia", last_name="Muster", birth_date=date(2015, 5, 1))
    join_club(child, date(2020, 1, 1), by=None)
    join_department(child, turnen, date(2020, 1, 1), by=None)
    assign_role(user.person, RoleKind.TRAINER, turnen, by=None)
    link_representative(user.person, child, by=None)
    Invitation.objects.create(person=child, email="mia@example.org")
    KnownDevice.objects.create(user=user, fingerprint="f" * 32, description="Firefox auf Linux")
    EmailChange.objects.create(user=user, email="neu@example.org")


def test_all_pages_open(client, tech) -> None:
    sample_data(tech)
    for model, model_admin in admin.site._registry.items():
        if model not in portal_models():
            continue
        info = model._meta.app_label, model._meta.model_name
        assert client.get(reverse("admin:{}_{}_changelist".format(*info))).status_code == 200, model
        if model_admin.has_add_permission(type("R", (), {"user": tech})()):
            assert client.get(reverse("admin:{}_{}_add".format(*info))).status_code == 200, model
        if (obj := model._default_manager.first()) is not None:
            assert client.get(reverse("admin:{}_{}_change".format(*info), args=[obj.pk])).status_code == 200, model


def form_values(form) -> dict:
    data = {}
    for name, field in form.fields.items():
        value = form.initial.get(name, field.initial)
        if hasattr(value, "pk"):
            value = value.pk
        if isinstance(field, forms.SplitDateTimeField) and value:
            value = timezone.localtime(value)
            data[form.add_prefix(f"{name}_0")], data[form.add_prefix(f"{name}_1")] = value.date(), value.time()
        elif value is not None:
            data[form.add_prefix(name)] = value
    return data


def change_data(client, url: str) -> dict:
    """Formulardaten der Änderungsseite samt Unterlisten, wie der Browser sie schicken würde."""
    context = client.get(url).context
    data = form_values(context["adminform"].form)
    for inline in context["inline_admin_formsets"]:
        formset = inline.formset
        data.update(form_values(formset.management_form))
        data[f"{formset.prefix}-TOTAL_FORMS"] = len(formset.initial_forms)
        for form in formset.initial_forms:
            data.update(form_values(form))
    return data


def test_change_add_delete_logged_with_person_reference(client, tech) -> None:
    person = Person.objects.create(first_name="Mia", last_name="Muster", phone="0410 1")
    url = reverse("admin:people_person_change", args=[person.pk])
    data = change_data(client, url)
    data["phone"] = "0410 2"
    response = client.post(url, data)
    assert response.status_code == 302, response.context["adminform"].form.errors if response.context else ""
    entry = AuditEntry.objects.get(action="admin_change")
    assert entry.area == "admin" and entry.person_id == person.pk and entry.actor_id == tech.pk
    assert entry.changes == {"Telefon": ["0410 1", "0410 2"]}

    client.post(reverse("admin:people_person_delete", args=[person.pk]), {"post": "yes"})
    assert not Person.objects.filter(pk=person.pk).exists()
    assert AuditEntry.objects.filter(action="admin_delete", person_id=person.pk, actor=tech).exists()

    entry = AuditEntry.objects.first()
    assert client.post(reverse("admin:core_auditentry_delete", args=[entry.pk]), {"post": "yes"}).status_code == 403


def test_user_change_logged_with_user_reference(client, tech) -> None:
    mia = make_user("mia@example.org")
    url = reverse("admin:accounts_user_change", args=[mia.pk])
    data = change_data(client, url)
    data["is_active"] = ""
    assert client.post(url, data).status_code == 302
    mia.refresh_from_db()
    assert not mia.is_active
    assert AuditEntry.objects.get(action="admin_change").user_id == mia.pk


def test_secrets_hidden(client, tech) -> None:
    invitation = Invitation.objects.create(person=tech.person, email="x@example.org")
    page = client.get(reverse("admin:accounts_invitation_change", args=[invitation.pk])).content.decode()
    assert invitation.token not in page and f"{invitation.token[:4]}…" in page
    url = reverse("admin:accounts_invitation_change", args=[invitation.pk])
    data = change_data(client, url)
    data["email"] = "y@example.org"
    assert client.post(url, data).status_code == 302
    token = invitation.token
    invitation.refresh_from_db()
    assert invitation.token == token  # bleibt beim Speichern erhalten
    assert token not in str(list(AuditEntry.objects.values_list("changes", "summary")))
    change = EmailChange.objects.create(user=tech, email="neu@example.org")
    page = client.get(reverse("admin:accounts_emailchange_change", args=[change.pk])).content.decode()
    assert change.token not in page
    assert client.get(reverse("admin:accounts_knowndevice_add")).status_code == 403


def test_user_admin_cannot_change_staff_flags_or_person(client, tech) -> None:
    mia = make_user("mia@example.org")
    other = Person.objects.create(first_name="Ole", last_name="Muster")
    url = reverse("admin:accounts_user_change", args=[mia.pk])
    form = client.get(url).context["adminform"].form
    assert not {"is_staff", "is_superuser", "person", "email"} & set(form.fields)
    data = change_data(client, url)
    data.update(is_staff="on", is_superuser="on", person=other.pk, email="neu@example.org")
    assert client.post(url, data).status_code == 302
    mia.refresh_from_db()
    assert not mia.is_staff and not mia.is_superuser and mia.person_id != other.pk
    assert mia.email == "mia@example.org"
    assert client.get(reverse("admin:accounts_user_add")).status_code == 403


def test_role_assignment_admin_syncs_staff(client, tech) -> None:
    from portal.people.models import RoleAssignment

    mia = make_user("mia@example.org")
    ole = make_user("ole@example.org")
    add_url = reverse("admin:people_roleassignment_add")
    data = {"person": mia.person_id, "kind": RoleKind.CLUB_ADMIN}
    assert client.post(add_url, data).status_code == 302
    mia.refresh_from_db()
    assert mia.is_staff and mia.is_superuser

    role = RoleAssignment.objects.get(person=mia.person, kind=RoleKind.CLUB_ADMIN)
    change_url = reverse("admin:people_roleassignment_change", args=[role.pk])
    data = change_data(client, change_url)
    data["person"] = ole.person_id
    assert client.post(change_url, data).status_code == 302
    mia.refresh_from_db()
    ole.refresh_from_db()
    assert not mia.is_staff and not mia.is_superuser
    assert ole.is_staff and ole.is_superuser

    client.post(reverse("admin:people_roleassignment_delete", args=[role.pk]), {"post": "yes"})
    ole.refresh_from_db()
    assert not ole.is_staff and not ole.is_superuser


def test_role_assignment_bulk_delete_syncs_staff(client, tech) -> None:
    from portal.people.models import RoleAssignment

    mia = make_user("mia@example.org", RoleKind.CLUB_ADMIN)
    assert mia.is_staff
    role = RoleAssignment.objects.get(person=mia.person)
    response = client.post(
        reverse("admin:people_roleassignment_changelist"),
        {"action": "delete_selected", "_selected_action": [role.pk], "post": "yes"},
    )
    assert response.status_code == 302
    mia.refresh_from_db()
    assert not mia.is_staff and not mia.is_superuser


def test_person_delete_forgets_audit_entries(client, tech) -> None:
    from portal.core import audit

    mia = make_user("mia@example.org")
    person = mia.person
    audit.log("people", "x", "über die Person", actor=None, person_id=person.pk)
    audit.log("accounts", "y", "über den Benutzer", actor=None, user_id=mia.pk)
    audit.log("accounts", "z", "vom Benutzer", actor=mia, person_id=tech.person_id)
    client.post(reverse("admin:people_person_delete", args=[person.pk]), {"post": "yes"})
    assert not Person.objects.filter(pk=person.pk).exists()
    assert not AuditEntry.objects.filter(action__in=["x", "y"]).exists()
    assert AuditEntry.objects.get(action="z").actor_name == audit.DELETED_USER
    assert AuditEntry.objects.filter(action="admin_delete", person_id=person.pk, actor=tech).exists()


def test_last_club_admin_cannot_be_deleted(client, tech) -> None:
    person = tech.person
    response = client.post(reverse("admin:people_person_delete", args=[person.pk]), {"post": "yes"}, follow=True)
    assert Person.objects.filter(pk=person.pk).exists()
    assert "letzte aktive Vereinsadministrator" in response.content.decode()
    response = client.post(
        reverse("admin:people_person_changelist"),
        {"action": "delete_selected", "_selected_action": [person.pk], "post": "yes"},
    )
    assert Person.objects.filter(pk=person.pk).exists()


def test_club_admin_may_be_deleted_while_another_remains(client, tech) -> None:
    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    client.post(reverse("admin:people_person_delete", args=[other.person_id]), {"post": "yes"})
    assert not Person.objects.filter(pk=other.person_id).exists()


def test_club_cannot_be_deleted(client, tech) -> None:
    club = Club.load()
    assert client.post(reverse("admin:club_club_delete", args=[club.pk]), {"post": "yes"}).status_code == 403
    assert Club.objects.filter(pk=club.pk).exists()


def test_bulk_delete_of_all_remaining_admins_refused(client, tech) -> None:
    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    ids = [tech.person_id, other.person_id]
    response = client.post(
        reverse("admin:people_person_changelist"),
        {"action": "delete_selected", "_selected_action": ids, "post": "yes"},
        follow=True,
    )
    assert response.status_code == 200
    assert "alle aktiven Vereinsadministratoren" in response.content.decode()
    assert Person.objects.filter(pk__in=ids).count() == 2


def test_bulk_delete_with_one_admin_left_works(client, tech) -> None:
    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    mia = Person.objects.create(first_name="Mia", last_name="Muster")
    response = client.post(
        reverse("admin:people_person_changelist"),
        {"action": "delete_selected", "_selected_action": [other.person_id, mia.pk], "post": "yes"},
    )
    assert response.status_code == 302
    assert not Person.objects.filter(pk__in=[other.person_id, mia.pk]).exists()


def test_person_delete_queryset_rolls_back_instead_of_error(rf, tech) -> None:
    """Sicherheitsnetz: Wird die Prüfung der Aktion umgangen, rollt das Löschen zurück und meldet einen Fehler."""
    from django.contrib.messages.storage.fallback import FallbackStorage

    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    request = rf.post("/")
    request.user = tech
    request.session = {}
    request._messages = FallbackStorage(request)
    model_admin = admin.site._registry[Person]
    model_admin.delete_queryset(request, Person.objects.filter(pk__in=[tech.person_id, other.person_id]))
    assert Person.objects.filter(pk__in=[tech.person_id, other.person_id]).count() == 2
    assert any("letzte aktive Vereinsadministrator" in str(m) for m in request._messages)
