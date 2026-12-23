"""Veranstaltungen je Bereich: Liste und Anlegen unter dem Segment des Bereichs, alte Adressen leiten weiter,
Veranstaltung und Termin im Bereich ihres Veranstalters bzw. der Herkunft (Spec 5.2, 5.4, 5.6)."""

from __future__ import annotations

import pytest
from django.urls import reverse

from portal.people.models import RoleKind
from portal.people.services import assign_role

from . import factories as f
from .test_events import create

pytestmark = pytest.mark.django_db


@pytest.fixture
def events(turnen, athletics):
    return {
        "turnen": create(turnen, title="Turnstunde"),
        "athletics": create(athletics, title="Waldlauf"),
        "club": create(None, title="Sommerfest"),
    }


def test_old_urls_redirect(users, turnen, client_for):
    head = client_for("turnen_head")
    assert reverse("event_list_start") == "/veranstaltungen/"
    assert head.get("/veranstaltungen/").url == reverse("event_list", args=[turnen.pk])
    assert head.get(f"/veranstaltungen/?veranstalter={turnen.pk}").url == reverse("event_list", args=[turnen.pk])
    assert client_for("club_head").get("/veranstaltungen/?veranstalter=verein").url == reverse(
        "event_list", args=["verein"]
    )
    assert client_for("club_head").get("/veranstaltungen/").url == reverse("event_list", args=["verein"])
    assert head.get(f"/veranstaltungen/neu/?veranstalter={turnen.pk}").url == reverse("event_create", args=[turnen.pk])
    assert head.get("/veranstaltungen/neu/").url == reverse("event_create", args=[turnen.pk])
    # Ohne Recht wie bisher
    assert client_for("trainer").get("/veranstaltungen/").status_code == 403
    assert client_for("trainer").get("/veranstaltungen/neu/").status_code == 403


def test_department_scope_shows_department_only(users, turnen, athletics, events, client_for):
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    client = client_for("club_head")
    page = client.get(reverse("event_list", args=[turnen.pk]))
    assert page.context["current_area"].department == turnen
    assert "Turnstunde" in page.text and "Waldlauf" not in page.text and "Sommerfest" not in page.text
    assert 'aria-label="Nach Veranstalter filtern"' not in page.text
    # Weitere Aktionen nur der Abteilung
    assert reverse("closure_list", args=[turnen.pk]) in page.text
    assert reverse("closure_list", args=["verein"]) not in page.text
    assert f'href="{reverse("event_create", args=[turnen.pk])}"' in page.text
    club = client.get(reverse("event_list", args=["verein"]))
    assert club.context["current_area"].kind == "club"
    assert all(title in club.text for title in ("Turnstunde", "Waldlauf", "Sommerfest"))
    # Ohne Recht auf den Veranstalter wie bisher
    head = client_for("turnen_head")
    assert head.get(reverse("event_list", args=[athletics.pk])).status_code == 404
    assert head.get(reverse("event_list", args=["verein"])).status_code == 403
    assert client_for("trainer").get(reverse("event_list", args=[turnen.pk])).status_code == 403


def test_club_manager_redirected_to_club_filter(users, turnen, events, client_for):
    client = client_for("club_head")
    response = client.get(reverse("event_list", args=[turnen.pk]))
    assert response.url == reverse("event_list", args=["verein"]) + f"?abteilung={turnen.pk}"
    page = client.get(response.url)
    assert page.context["current_area"].kind == "club"
    assert "Turnstunde" in page.text and "Waldlauf" not in page.text
    # Anlegen: im Verein mit der Abteilung vorgewählt, die Auswahl bleibt
    create_page = client.get(reverse("event_create", args=[turnen.pk]), follow=True)
    assert create_page.context["current_area"].kind == "club"
    assert create_page.context["form"]["organizer"].initial == str(turnen.pk)


def test_create_in_department_area_only_for_department(users, turnen, athletics, client_for):
    assign_role(users["turnen_head"].person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    page = client_for("turnen_head").get(reverse("event_create", args=[turnen.pk]))
    assert page.context["current_area"].department == turnen
    assert "organizer" not in page.context["form"].fields
    club = client_for("club_head").get(reverse("event_create", args=["verein"]))
    assert club.context["form"]["organizer"].initial == "verein"


def test_event_pages_belong_to_the_organizer(users, turnen, events, client_for):
    event = events["turnen"]
    detail = reverse("event_detail", args=[event.pk])
    head = client_for("turnen_head").get(detail)
    assert head.context["current_area"].department == turnen
    assert f'href="{reverse("event_list", args=[turnen.pk])}"' in head.text
    club = client_for("club_head").get(detail)
    assert club.context["current_area"].kind == "club"
    assert f'href="{reverse("event_list", args=["verein"])}?abteilung={turnen.pk}"' in club.text
    edit = client_for("club_head").get(reverse("event_edit", args=[event.pk]))
    assert edit.context["current_area"].kind == "club"


def test_occurrence_page_opens_in_area_of_origin(users, turnen, events, client_for):
    occurrence = f.occurrence(events["turnen"])
    url = reverse("occurrence_detail", args=[occurrence.pk])
    client = client_for("turnen_head")
    assert client.get(url).context["current_area"].is_personal
    assert client.get(url, {"bereich": turnen.pk}).context["current_area"].department == turnen
    detail = client.get(reverse("event_detail", args=[events["turnen"].pk])).text
    assert f"{url}?bereich={turnen.pk}" in detail


def test_messages_survive_in_club_filter(users, turnen, client_for):
    """Vereinsleitung ohne Amt in Turnen arbeitet im Verein mit Filter: Formular-Ziele und Weiterleitungen nach dem
    Speichern bleiben dort, Meldungen (auch Fehler) kommen an."""
    from portal.events.models import EventType

    client = client_for("club_head")
    page = client.get(reverse("closure_list", args=[turnen.pk]), follow=True)
    club = reverse("closure_list", args=["verein"]) + f"?abteilung={turnen.pk}"
    assert page.redirect_chain == [(club, 302)]
    assert f'href="{reverse("closure_import", args=["verein"])}?abteilung={turnen.pk}"' in page.text
    data = {"closure_name": "Sommerferien", "name": "Sommer", "first": "2027-07-01", "last": "2027-07-20"}
    response = client.post(club, data)
    assert response.url == club
    assert "„Sommer“ angelegt" in client.get(response.url).text
    used = EventType.objects.create(department=turnen, name="Kurs")
    create(turnen, title="Turnstunde", event_type=used)
    # Arten pflegt die Administration: Fehlermeldung beim Löschen einer verwendeten Art
    admin = client_for("club_admin")
    types = reverse("event_types", args=["verein"]) + f"?abteilung={turnen.pk}"
    delete = reverse("event_type_delete", args=["verein", used.pk]) + f"?abteilung={turnen.pk}"
    edit = reverse("event_type_edit", args=["verein", used.pk]) + f"?abteilung={turnen.pk}"
    assert f'href="{edit}"' in admin.get(types).text
    response = admin.post(delete, {"confirmed": "1"})
    assert response.url == types
    assert "wird verwendet" in admin.get(types).text


def test_bad_scope_in_old_urls_is_404(users, client_for):
    client = client_for("club_head")
    for url in ("/veranstaltungen/", "/veranstaltungen/neu/"):
        assert client.get(url, {"veranstalter": "a/b"}).status_code == 404, url
        assert client.get(url, {"veranstalter": "x"}).status_code == 404, url


def test_foreign_organizer_ignored_in_department_area(users, turnen, athletics, client_for):
    assign_role(users["turnen_head"].person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    from portal.events.models import Event

    from .test_events import form_data

    response = client_for("turnen_head").post(
        reverse("event_create", args=[turnen.pk]), form_data(organizer=str(athletics.pk))
    )
    assert response.status_code == 302
    assert Event.objects.get().department == turnen


def test_old_urls_keep_method(users, turnen, client_for):
    response = client_for("turnen_head").post("/veranstaltungen/neu/", {"title": "x"})
    assert response.status_code == 307 and response.url == reverse("event_create", args=[turnen.pk])
    assert client_for("turnen_head").get("/veranstaltungen/neu/").status_code == 302


def test_entry_pages_follow_their_organizer(users, turnen, athletics, events, client_for):
    """Veranstaltung und ihre Seiten nehmen als Herkunft nur den Verein oder die eigene Abteilung an; sonst geht es in
    den richtigen Bereich (Spec 5.6)."""
    head = users["club_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    client = client_for("club_head")
    event = events["turnen"]
    for name in ("event_detail", "event_edit", "schedule_create"):
        url = reverse(name, args=[event.pk])
        response = client.get(url, {"bereich": athletics.pk, "x": "1"})
        assert response.status_code == 302 and response.url == f"{url}?bereich={turnen.pk}&x=1", name
        assert client.get(url, {"bereich": "verein"}).context["current_area"].kind == "club", name
        assert client.get(url, {"bereich": turnen.pk}).context["current_area"].department == turnen, name
    # Ohne Bereich der Abteilung: Herkunft entfällt bzw. wird Verein
    url = reverse("event_detail", args=[events["athletics"].pk])
    other = client_for("turnen_head").get(url, {"bereich": turnen.pk})
    assert other.status_code == 404  # keine Rechte an Leichtathletik: wie bisher
    # Termin-Seite bleibt bei der Herkunft
    occurrence = f.occurrence(event)
    page = client.get(reverse("occurrence_detail", args=[occurrence.pk]), {"bereich": athletics.pk})
    assert page.status_code == 200 and page.context["current_area"].department == athletics


def test_club_filter_kept_after_sorting_and_on_trainer_page(users, turnen, client_for):
    """Vereinsleitung ohne Amt in Turnen: Sortieren ohne JavaScript führt zurück in den Verein mit Filter; der Link
    „Funktionen anlegen“ auf „Fest eingeteilt“ bleibt im Verein."""
    from portal.events.models import EventFunction

    first = EventFunction.objects.create(department=turnen, name="Trainer")
    EventFunction.objects.create(department=turnen, name="Betreuer")
    client = client_for("club_admin")
    sort = reverse("event_function_sort", args=["verein"]) + f"?abteilung={turnen.pk}"
    response = client.post(sort, {"down": first.pk})
    assert response.url == reverse("event_functions", args=["verein"]) + f"?abteilung={turnen.pk}#sort-{first.pk}"
    EventFunction.objects.all().delete()
    event = create(turnen, mode="weekly", title="Turnstunde")
    schedule = event.schedules.first()
    page = client.get(reverse("schedule_trainers", args=[event.pk, schedule.pk])).content.decode()
    assert f'href="{reverse("event_functions", args=["verein"])}?abteilung={turnen.pk}"' in page


def test_club_area_kept_on_event_pages_for_personal_union(users, turnen, client_for):
    """Vereinsleiter, der zugleich Abteilungsleiter in Turnen ist: Aus Verein · Veranstaltungen (Filter Turnen) über
    die Veranstaltung, „Bearbeiten“, Speichern und zurück bleibt er im Verein (Herkunft ``bereich`` in Folge-Links,
    Formular-Zielen und Weiterleitungen)."""
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    client = client_for("club_head")
    event = create(turnen, mode="weekly", title="Turnstunde")
    schedule = event.schedules.first()
    origin = "?bereich=verein"
    detail = reverse("event_detail", args=[event.pk]) + origin
    listing = client.get(reverse("event_list", args=["verein"]), {"abteilung": turnen.pk})
    assert f'href="{detail}"' in listing.text
    page = client.get(detail)
    assert page.context["current_area"].kind == "club"
    for name, args in (
        ("event_edit", [event.pk]),
        ("occurrence_create", [event.pk]),
        ("schedule_create", [event.pk]),
        ("schedule_edit", [event.pk, schedule.pk]),
        ("schedule_trainers", [event.pk, schedule.pk]),
        ("event_questions", [event.pk]),
        ("event_cancel_range", [event.pk]),
        ("event_export", [event.pk]),
        ("target_group_create", [event.pk]),
        ("attachment_create", [event.pk]),
    ):
        assert f'href="{reverse(name, args=args)}{origin}"' in page.text, name
    for name in ("event_delete", "schedule_delete"):
        args = [event.pk] if name == "event_delete" else [event.pk, schedule.pk]
        assert f'action="{reverse(name, args=args)}{origin}"' in page.text, name
    # Zurück-Links der Unterseiten führen zur Veranstaltung im Verein
    for name, args in (
        ("event_edit", [event.pk]),
        ("schedule_create", [event.pk]),
        ("schedule_trainers", [event.pk, schedule.pk]),
        ("event_export", [event.pk]),
        ("attachment_create", [event.pk]),
        ("event_questions", [event.pk]),
        ("event_cancel_range", [event.pk]),
        ("target_group_create", [event.pk]),
    ):
        sub = client.get(reverse(name, args=args) + origin)
        assert sub.context["current_area"].kind == "club", name
        assert f'href="{detail}"' in sub.text, name
    # Bearbeiten → Speichern → zurück: weiter im Verein
    response = client.post(reverse("event_edit", args=[event.pk]) + origin, {"title": "Neu", "target_mode": "required"})
    assert response.url == detail
    back = client.get(response.url)
    assert back.context["current_area"].kind == "club"
    assert f'href="{reverse("event_list", args=["verein"])}?abteilung={turnen.pk}"' in back.text
    # Weitere Weiterleitungen zur Veranstaltung behalten die Herkunft
    cancel = {"first": "2030-01-01", "last": "2030-01-02"}
    assert client.post(reverse("event_cancel_range", args=[event.pk]) + origin, cancel).url == detail
    trainers = reverse("schedule_trainers", args=[event.pk, schedule.pk])
    from portal.events.models import EventFunction

    function = EventFunction.objects.create(department=turnen, name="Trainer")
    data = {"person": users["club_head"].person.pk, "function": function.pk}
    assert client.post(trainers + origin, data).url == trainers + origin
    delete = reverse("schedule_delete", args=[event.pk, schedule.pk]) + origin
    assert client.post(delete).url == f"{detail}&loeschen={schedule.pk}"
    assert client.post(delete, {"confirmed": "1"}).url == detail
    # Ohne Herkunft wie bisher (Bereich des Veranstalters)
    plain = reverse("event_detail", args=[event.pk])
    assert client.post(reverse("event_edit", args=[event.pk]), {"title": "X", "target_mode": "required"}).url == plain
    assert client.get(plain).context["current_area"].department == turnen


def test_non_ascii_digits_in_parameters_are_harmless(users, turnen, client_for):
    """Unicode-Ziffern („²“) in ``loeschen`` oder beim Sortieren ohne JavaScript: ignoriert bzw. 404 statt
    Fehler 500."""
    from portal.events.models import EventFunction

    event = create(turnen, title="Turnstunde")
    client = client_for("turnen_head")
    for url in (reverse("event_detail", args=[event.pk]), reverse("event_questions", args=[event.pk])):
        assert client.get(url, {"loeschen": "²"}).status_code == 200, url
    admin = client_for("turnen_admin")
    assert admin.get(reverse("event_types", args=[turnen.pk]), {"loeschen": "²"}).status_code == 200
    EventFunction.objects.create(department=turnen, name="Trainer")
    sort = reverse("event_function_sort", args=[turnen.pk])
    assert admin.post(sort, {"down": "²"}).status_code == 404
    assert admin.post(sort, {"order": ["²"]}).status_code == 204
    apply = reverse("target_group_apply_template", args=[event.pk])
    assert client.post(apply, {"template": "²"}).status_code == 404
