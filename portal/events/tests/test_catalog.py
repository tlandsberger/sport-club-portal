"""Arten und Funktionen je Veranstalter."""

import pytest
from django.urls import reverse

from portal.core.models import Area, AuditEntry
from portal.events import organizers, services
from portal.events.models import EventFunction, EventType

PAGES = {"type": ("event_type", EventType), "function": ("event_function", EventFunction)}


def url(kind, suffix, scope, *args):
    name = PAGES[kind][0]
    name = f"{name}s" if not suffix else f"{name}_{suffix}"
    return reverse(name, args=[scope, *args])


def make(kind, department=None, name="Eins", **kwargs):
    return PAGES[kind][1].objects.create(department=department, name=name, **kwargs)


def test_scope(turnen):
    assert organizers.scope_of(None) == "verein"
    assert organizers.scope_of(turnen) == str(turnen.pk)
    assert organizers.parse_scope("verein") is None
    assert organizers.parse_scope(str(turnen.pk)) == turnen


@pytest.mark.parametrize("kind", PAGES)
def test_catalog_pages_rights(client_for, users, turnen, athletics, kind):
    entry = make(kind, turnen)
    for suffix, args in (("", ()), ("create", ()), ("edit", (entry.pk,))):
        own = url(kind, suffix, turnen.pk, *args)
        assert client_for("turnen_head").get(own).status_code == 403
        assert client_for("turnen_admin").get(own).status_code == 200
        # ohne Amt in Turnen: über den Verein mit Filter
        assert client_for("club_admin").get(own, follow=True).status_code == 200
        assert client_for("trainer").get(own).status_code == 404
    head = client_for("turnen_head")
    assert head.get(url(kind, "", athletics.pk)).status_code == 404
    assert client_for("turnen_admin").get(url(kind, "", "verein")).status_code == 404
    assert client_for("club_head").get(url(kind, "", "verein")).status_code == 403
    assert client_for("club_admin").get(url(kind, "", "verein")).status_code == 200
    assert client_for("club_admin").get(url(kind, "", 9999)).status_code == 404
    assert client_for("club_admin").get(url(kind, "", "quatsch")).status_code == 404


@pytest.mark.parametrize("kind", PAGES)
def test_post_needs_right(client_for, turnen, kind):
    entry = make(kind, turnen)
    head = client_for("turnen_head")
    assert head.post(url(kind, "create", turnen.pk), {"name": "Neu"}).status_code == 403
    assert head.post(url(kind, "delete", turnen.pk, entry.pk), {"confirmed": "1"}).status_code == 403
    assert head.post(url(kind, "sort", turnen.pk), {"order": [entry.pk]}).status_code == 403
    assert PAGES[kind][1].objects.count() == 1


@pytest.mark.parametrize("kind", PAGES)
def test_entry_of_other_organizer_is_404(client_for, turnen, athletics, kind):
    foreign = make(kind, athletics)
    client = client_for("turnen_admin")
    assert client.get(url(kind, "edit", turnen.pk, foreign.pk)).status_code == 404
    assert client.post(url(kind, "delete", turnen.pk, foreign.pk), {"confirmed": "1"}).status_code == 404
    assert PAGES[kind][1].objects.filter(pk=foreign.pk).exists()


@pytest.mark.parametrize("kind", PAGES)
def test_create_change_deactivate_are_logged(client_for, turnen, kind):
    client = client_for("turnen_admin")
    prefix, model = PAGES[kind]
    assert client.post(url(kind, "create", turnen.pk), {"name": "Neu", "is_active": "on"}).status_code == 302
    entry = model.objects.get(department=turnen)
    assert entry.position == 1
    client.post(url(kind, "edit", turnen.pk, entry.pk), {"name": "Anders", "is_active": "on"})
    client.post(url(kind, "edit", turnen.pk, entry.pk), {"name": "Anders"})
    entry.refresh_from_db()
    assert (entry.name, entry.is_active) == ("Anders", False)
    log = AuditEntry.objects.filter(area=Area.EVENTS).order_by("pk")
    assert [row.action for row in log] == [f"{prefix}_create", f"{prefix}_update", f"{prefix}_deactivate"]
    assert log[1].changes == {"Name": ["Neu", "Anders"]}


def test_function_types_only_of_same_organizer(client_for, turnen, athletics):
    own = make("type", turnen, "Kurs")
    foreign = make("type", athletics, "Lauf")
    client = client_for("turnen_admin")
    data = {"name": "Leitung", "is_active": "on", "is_billable": "on"}
    response = client.post(url("function", "create", turnen.pk), {**data, "event_types": [foreign.pk]})
    assert response.status_code == 200 and not EventFunction.objects.exists()
    assert client.post(url("function", "create", turnen.pk), {**data, "event_types": [own.pk]}).status_code == 302
    function = EventFunction.objects.get()
    assert list(function.event_types.all()) == [own] and function.is_billable
    assert AuditEntry.objects.get(action="event_function_create").changes["Veranstaltungsarten"] == [None, "Kurs"]


@pytest.mark.parametrize("kind", PAGES)
def test_name_unique_per_organizer(client_for, turnen, athletics, kind):
    client = client_for("club_admin")
    model = PAGES[kind][1]
    data = {"name": "Gleich", "is_active": "on"}
    for scope in (turnen.pk, athletics.pk, "verein"):
        assert client.post(url(kind, "create", scope), data).status_code == 302, scope
    for scope in (turnen.pk, "verein"):
        response = client.post(url(kind, "create", scope), {**data, "name": "gleich"})
        assert response.status_code == 200
        assert "gibt es bereits" in response.content.decode()
    assert model.objects.count() == 3


@pytest.mark.parametrize("kind", PAGES)
def test_unused_entry_is_deleted_and_logged(client_for, turnen, kind):
    entry = make(kind, turnen)
    client = client_for("turnen_admin")
    delete = url(kind, "delete", turnen.pk, entry.pk)
    assert client.get(delete).status_code == 405
    assert client.post(delete).status_code == 302  # ohne JavaScript erst die Rückfrage
    assert PAGES[kind][1].objects.exists()
    assert client.post(delete, {"confirmed": "1"}).status_code == 302
    assert not PAGES[kind][1].objects.exists()
    assert AuditEntry.objects.filter(action=f"{PAGES[kind][0]}_delete", area=Area.EVENTS).count() == 1


@pytest.mark.parametrize("kind", PAGES)
def test_used_entry_only_deactivated(client_for, turnen, monkeypatch, kind):
    monkeypatch.setattr(services, f"{kind}_usage", lambda entry: 2)
    entry = make(kind, turnen)
    monkeypatch.setattr(services, "usage_map", lambda model, entries: {entry.pk: 2})  # Liste: gesammelt
    client = client_for("turnen_admin")
    assert "löschen (nicht möglich)" in client.get(url(kind, "", turnen.pk)).content.decode()
    response = client.post(url(kind, "delete", turnen.pk, entry.pk), {"confirmed": "1"}, follow=True)
    assert "nur deaktivieren" in response.content.decode()
    assert PAGES[kind][1].objects.exists()
    assert not AuditEntry.objects.filter(action=f"{PAGES[kind][0]}_delete").exists()


@pytest.mark.parametrize("kind", PAGES)
def test_sort_within_organizer(client_for, turnen, athletics, kind):
    first = make(kind, turnen, "A")
    foreign = make(kind, athletics, "Fremd")
    second = make(kind, turnen, "B")
    client = client_for("turnen_admin")
    response = client.post(url(kind, "sort", turnen.pk), {"order": [second.pk, first.pk, foreign.pk]})
    assert response.status_code == 204
    assert list(PAGES[kind][1].objects.filter(department=turnen)) == [second, first]
    foreign.refresh_from_db()
    assert foreign.position == 2
    assert client.post(url(kind, "sort", turnen.pk), {"up": first.pk}).url.startswith(url(kind, "", turnen.pk))


def test_event_list(client_for, turnen, athletics):
    page = client_for("turnen_admin").get(reverse("event_list", args=[turnen.pk])).content.decode()
    assert url("type", "", turnen.pk) in page and url("function", "", turnen.pk) in page
    assert url("type", "", athletics.pk) not in page and url("type", "", "verein") not in page
    head = client_for("turnen_head").get(reverse("event_list", args=[turnen.pk])).content.decode()
    assert url("type", "", turnen.pk) not in head and "Turnen" in head
    assert client_for("trainer").get(reverse("event_list", args=[turnen.pk])).status_code == 403
    assert client_for("trainer").get(reverse("event_list_start")).status_code == 403


def test_menu_entry(client_for, turnen):
    link = f'href="{reverse("event_list", args=[turnen.pk])}'
    area = reverse("people:list", args=[turnen.pk])
    assert link in client_for("turnen_head").get(area).content.decode()
    assert link not in client_for("trainer").get(reverse("home")).content.decode()


def test_no_seed_values(db):
    assert not EventType.objects.exists() and not EventFunction.objects.exists()


@pytest.mark.parametrize("kind", PAGES)
def test_admin_keeps_organizer(client_for, turnen, athletics, kind):
    entry = make(kind, turnen)
    client = client_for("club_admin")
    model_name = PAGES[kind][1]._meta.model_name
    change = reverse(f"admin:events_{model_name}_change", args=[entry.pk])
    assert "department" not in client.get(change).context["adminform"].form.fields
    data = {"name": "Neu", "position": 1, "is_active": "on", "department": athletics.pk}
    if kind == "function":
        data["event_types"] = [make("type", turnen, "Kurs").pk]
    assert client.post(change, data).status_code == 302
    entry.refresh_from_db()
    assert (entry.name, entry.department) == ("Neu", turnen)
    add = client.get(reverse(f"admin:events_{model_name}_add"))
    assert "department" in add.context["adminform"].form.fields
