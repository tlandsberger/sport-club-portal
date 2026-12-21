"""Der letzte aktive, eingerichtete Vereinsadministrator lässt sich auch in der technischen Verwaltung nicht
entfernen: weder Rolle löschen oder ändern noch Benutzer löschen oder deaktivieren."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.accounts import services
from portal.accounts.models import User
from portal.accounts.tests.factories import make_user
from portal.core.tests.test_admin import change_data
from portal.people.models import Person, RoleAssignment, RoleKind


@pytest.fixture
def tech(client, db):
    user = make_user("technik@example.org", RoleKind.CLUB_ADMIN)
    client.force_login(user)
    return user


def admin_role(user: User) -> RoleAssignment:
    return RoleAssignment.objects.get(person=user.person, kind=RoleKind.CLUB_ADMIN)


def test_role_delete_of_last_admin_refused(client, tech) -> None:
    role = admin_role(tech)
    response = client.post(reverse("admin:people_roleassignment_delete", args=[role.pk]), {"post": "yes"}, follow=True)
    assert response.status_code == 200
    assert RoleAssignment.objects.filter(pk=role.pk).exists()
    assert "letzte aktive Vereinsadministrator" in response.content.decode()


def test_role_bulk_delete_of_last_admin_refused(client, tech) -> None:
    role = admin_role(tech)
    response = client.post(
        reverse("admin:people_roleassignment_changelist"),
        {"action": "delete_selected", "_selected_action": [role.pk], "post": "yes"},
        follow=True,
    )
    assert response.status_code == 200
    assert RoleAssignment.objects.filter(pk=role.pk).exists()
    assert "alle aktiven Vereinsadministratoren" in response.content.decode()


def test_role_delete_allowed_while_another_admin_remains(client, tech) -> None:
    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    role = admin_role(other)
    client.post(reverse("admin:people_roleassignment_delete", args=[role.pk]), {"post": "yes"})
    assert not RoleAssignment.objects.filter(pk=role.pk).exists()


@pytest.mark.parametrize("change", ["kind", "person"])
def test_role_change_of_last_admin_refused(client, tech, change) -> None:
    ole = Person.objects.create(first_name="Ole", last_name="Muster")
    role = admin_role(tech)
    url = reverse("admin:people_roleassignment_change", args=[role.pk])
    data = change_data(client, url)
    if change == "kind":
        data["kind"] = RoleKind.CLUB_HEAD
    else:
        data["person"] = ole.pk
    response = client.post(url, data)
    assert response.status_code == 200
    assert "letzte aktive Vereinsadministrator" in response.content.decode()
    role.refresh_from_db()
    assert role.kind == RoleKind.CLUB_ADMIN and role.person_id == tech.person_id


def test_role_safety_net_rolls_back(rf, tech) -> None:
    from django.contrib import admin
    from django.contrib.messages.storage.fallback import FallbackStorage

    request = rf.post("/")
    request.user = tech
    request.session = {}
    request._messages = FallbackStorage(request)
    admin.site._registry[RoleAssignment].delete_queryset(request, RoleAssignment.objects.all())
    assert RoleAssignment.objects.filter(pk=admin_role(tech).pk).exists()
    assert any("letzte aktive Vereinsadministrator" in str(m) for m in request._messages)


def test_user_delete_of_last_admin_refused(client, tech) -> None:
    response = client.post(reverse("admin:accounts_user_delete", args=[tech.pk]), {"post": "yes"}, follow=True)
    assert response.status_code == 200
    assert User.objects.filter(pk=tech.pk).exists()
    assert "letzte aktive Vereinsadministrator" in response.content.decode()
    response = client.post(
        reverse("admin:accounts_user_changelist"),
        {"action": "delete_selected", "_selected_action": [tech.pk], "post": "yes"},
        follow=True,
    )
    assert response.status_code == 200
    assert User.objects.filter(pk=tech.pk).exists()


def test_user_delete_allowed_while_another_admin_remains(client, tech) -> None:
    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    client.post(reverse("admin:accounts_user_delete", args=[other.pk]), {"post": "yes"})
    assert not User.objects.filter(pk=other.pk).exists()


def test_user_deactivation_of_last_admin_refused(client, tech) -> None:
    url = reverse("admin:accounts_user_change", args=[tech.pk])
    data = change_data(client, url)
    data["is_active"] = ""
    response = client.post(url, data)
    assert response.status_code == 200
    assert "letzte aktive Vereinsadministrator" in response.content.decode()
    tech.refresh_from_db()
    assert tech.is_active


def test_user_deactivation_allowed_while_another_admin_remains(client, tech) -> None:
    other = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    url = reverse("admin:accounts_user_change", args=[other.pk])
    data = change_data(client, url)
    data["is_active"] = ""
    assert client.post(url, data).status_code == 302
    other.refresh_from_db()
    assert not other.is_active


# Eine Abfrage statt einer je Benutzer


def test_set_up_users_matches_is_set_up(db) -> None:
    from django.utils import timezone

    from portal.accounts.models import Invitation

    with_password = make_user("a@example.org")
    without = make_user("b@example.org", password=None)
    logged_in = make_user("c@example.org", password=None)
    logged_in.last_login = timezone.now()
    logged_in.save()
    open_invite = make_user("d@example.org", password=None)
    open_invite.last_login = timezone.now()
    open_invite.save()
    Invitation.objects.create(person=open_invite.person, email=open_invite.email, user=open_invite)
    set_up = set(services.set_up_users().values_list("pk", flat=True))
    for user in (with_password, without, logged_in, open_invite):
        assert (user.pk in set_up) == services.is_set_up(user), user


def test_has_other_active_admin_single_query(db) -> None:
    admins = [make_user(f"admin{i}@example.org", RoleKind.CLUB_ADMIN, password=None) for i in range(4)]
    with CaptureQueriesContext(connection) as queries:
        assert not services.has_other_active_admin(admins[0])
    assert len(queries) == 1


def test_ensure_initial_admin_queries_do_not_grow(db, settings) -> None:
    settings.INITIAL_ADMIN_EMAIL = "start@example.org"
    for i in range(5):
        make_user(f"admin{i}@example.org", RoleKind.CLUB_ADMIN, password=None)
    with CaptureQueriesContext(connection) as few:
        services.ensure_initial_admin()
    for i in range(5, 15):
        make_user(f"admin{i}@example.org", RoleKind.CLUB_ADMIN, password=None)
    from portal.accounts.models import Invitation

    Invitation.objects.all().delete()
    with CaptureQueriesContext(connection) as many:
        services.ensure_initial_admin()
    assert len(many) == len(few)


# Wettlauf: Die Vorprüfung im Löschdialog lässt durch, das Löschen selbst verweigert (Rollback, Meldung statt 500)


def _first_check_passes(real, passes: int = 1):
    """Die ersten ``passes`` Aufrufe (Vorprüfungen vor dem Löschen) lassen durch, alle weiteren prüfen wirklich."""
    calls: list[bool] = []

    def check(person):
        result = False if len(calls) < passes else real(person)
        calls.append(result)
        return result

    return check, calls


def test_user_delete_race_shows_message(client, tech, monkeypatch) -> None:
    from portal.accounts import admin as accounts_admin

    check, calls = _first_check_passes(services.is_last_admin)
    monkeypatch.setattr(accounts_admin.services, "is_last_admin", check)
    response = client.post(reverse("admin:accounts_user_delete", args=[tech.pk]), {"post": "yes"}, follow=True)
    assert response.status_code == 200
    # Vorprüfung ließ durch, ``remove`` hat verweigert → der neue ``except``-Zweig lief
    assert calls[0] is False and True in calls[1:]
    assert response.redirect_chain[-1][0] == reverse("admin:accounts_user_change", args=[tech.pk])
    assert User.objects.filter(pk=tech.pk).exists()
    assert "letzte aktive Vereinsadministrator" in response.content.decode()


def test_person_delete_race_shows_message(client, tech, monkeypatch) -> None:
    from portal.people import admin as people_admin

    # Vorprüfungen: ``delete_view``, ``has_delete_permission`` und die Liste der mitgelöschten Objekte
    check, calls = _first_check_passes(people_admin.is_last_admin, passes=3)
    monkeypatch.setattr(people_admin, "is_last_admin", check)
    response = client.post(reverse("admin:people_person_delete", args=[tech.person_id]), {"post": "yes"}, follow=True)
    assert response.status_code == 200
    assert calls[:3] == [False, False, False] and True in calls[3:]
    assert response.redirect_chain[-1][0] == reverse("admin:people_person_change", args=[tech.person_id])
    assert Person.objects.filter(pk=tech.person_id).exists()
    assert "letzte aktive Vereinsadministrator" in response.content.decode()


def test_role_delete_race_shows_message(client, tech, monkeypatch) -> None:
    from django.contrib import admin

    model_admin = admin.site._registry[RoleAssignment]
    monkeypatch.setattr(type(model_admin), "_removes_last_admin", staticmethod(lambda assignments: False))
    role = admin_role(tech)
    response = client.post(reverse("admin:people_roleassignment_delete", args=[role.pk]), {"post": "yes"}, follow=True)
    assert response.status_code == 200
    assert RoleAssignment.objects.filter(pk=role.pk).exists()
    assert "letzte aktive Vereinsadministrator" in response.content.decode()
