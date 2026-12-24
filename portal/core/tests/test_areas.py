"""Bereiche eines Benutzers (Ich, Abteilung, Verein) und das Menü je Bereich (Spec 5.1, 5.3, 5.4)."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse

from portal.accounts.models import User
from portal.billing import rights as billing_rights
from portal.compliance import rights as compliance_rights
from portal.core import areas
from portal.events.tests import factories as f
from portal.membership import rights as membership_rights
from portal.people import rights
from portal.people.models import RoleKind
from portal.people.services import assign_role
from portal.shop import catalog as shop_catalog
from portal.shop import rights as shop_rights

pytestmark = pytest.mark.django_db


def kinds(found: list[areas.Area]) -> list[tuple[str, str]]:
    return [(area.kind, area.label) for area in found]


def labels(area: areas.Area, user) -> list[str]:
    return [item.label for item in areas.menu(area, user)]


def area_of(user, kind: str, department=None) -> areas.Area:
    return next(a for a in areas.areas_for(user) if a.kind == kind and a.department == department)


def test_member_has_only_personal_area(users):
    member = users["athletics_member"]
    found = areas.areas_for(member)
    assert kinds(found) == [("personal", "Ich")]
    assert found[0].scope is None and found[0].icon == "bi-person"
    assert labels(found[0], member) == ["Übersicht", "Termine", "Mitgliedschaft", "Daten", "Zugang"]


def test_parent_without_membership_menu(users):
    parent = users["parent"]
    found = areas.areas_for(parent)
    assert kinds(found) == [("personal", "Ich")]
    menu = areas.menu(found[0], parent)
    # „Mitgliedschaft“ wegen des vertretenen Kindes
    assert [item.label for item in menu] == ["Übersicht", "Termine", "Mitgliedschaft", "Daten", "Zugang"]
    assert [item.url for item in menu] == [
        reverse("home"),
        reverse("agenda"),
        reverse("my_membership"),
        reverse("people:my_data"),
        reverse("security"),
    ]


def test_trainer_personal_menu_like_today(users):
    trainer = users["trainer"]
    assert kinds(areas.areas_for(trainer)) == [("personal", "Ich")]
    assert labels(areas.areas_for(trainer)[0], trainer) == [
        "Übersicht",
        "Termine",
        "Tagesplan",
        "Abrechnung",
        "Mitgliedschaft",
        "Daten",
        "Zugang",
    ]


def test_department_head_areas(users, turnen, athletics):
    head = users["turnen_head"]
    assert kinds(areas.areas_for(head)) == [("personal", "Ich"), ("department", "Turnen")]
    # Reihenfolge des Vereins, nicht der Anlage
    athletics.position = 0
    athletics.save()
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    found = areas.areas_for(head)
    assert kinds(found) == [("personal", "Ich"), ("department", "Leichtathletik"), ("department", "Turnen")]
    area = area_of(head, "department", turnen)
    assert area.scope == str(turnen.pk)
    menu = areas.menu(area, head)
    assert [item.label for item in menu] == [
        "Übersicht",
        "Personen",
        "Veranstaltungen",
        "Abrechnungen",
        "Shop",
        "Nachweise",
    ]
    assert [item.url for item in menu] == [
        reverse("area_overview", args=[turnen.pk]),
        reverse("people:list", args=[turnen.pk]),
        reverse("event_list", args=[turnen.pk]),
        reverse("billing_claims", args=[turnen.pk]),
        reverse("shop_manage", args=[turnen.pk]),
        reverse("compliance_overview", args=[turnen.pk]),
    ]


def test_admin_areas_without_approval(users, turnen, athletics):
    admin = users["turnen_admin"]
    assign_role(admin.person, RoleKind.DEPARTMENT_ADMIN, athletics, by=None)
    found = areas.areas_for(admin)
    assert kinds(found) == [("personal", "Ich"), ("department", "Turnen"), ("department", "Leichtathletik")]
    for area in found[1:]:
        menu = areas.menu(area, admin)
        assert [item.label for item in menu] == [
            "Übersicht",
            "Personen",
            "Veranstaltungen",
            "Shop",
            "Nachweise",
            "Einstellungen",
        ]
        assert menu[-1].url == reverse("club_department_branding", args=[area.department.pk])


def test_club_manager_department_only_with_role(users, turnen):
    head = users["club_head"]
    assert kinds(areas.areas_for(head)) == [("personal", "Ich"), ("club", "Verein")]
    club = area_of(head, "club")
    assert club.scope == "verein" and club.icon == "bi-building"
    assert labels(club, head) == [
        "Übersicht",
        "Personen",
        "Mitgliedschaft",
        "Veranstaltungen",
        "Abrechnungen",
        "Shop",
        "Nachweise",
        "Abteilungen",
        "Einstellungen",
    ]
    admin = users["club_admin"]
    assert labels(area_of(admin, "club"), admin) == [
        "Übersicht",
        "Personen",
        "Mitgliedschaft",
        "Veranstaltungen",
        "Shop",
        "Nachweise",
        "Abteilungen",
        "Einstellungen",
        "Bausteine",
        "Technische Verwaltung",
    ]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assert kinds(areas.areas_for(head)) == [("personal", "Ich"), ("department", "Turnen"), ("club", "Verein")]


def test_inactive_department_no_area(users, turnen, client_for):
    turnen.is_active = False
    turnen.save()
    assert kinds(areas.areas_for(users["turnen_head"])) == [("personal", "Ich")]
    assert kinds(areas.areas_for(users["turnen_admin"])) == [("personal", "Ich")]
    client = client_for("turnen_head")
    assert client.get(reverse("billing_claims", args=[turnen.pk])).status_code == 404


def test_menu_items_follow_rights(users, turnen, athletics):
    """Rechte je Veranstalter: Abrechnungen nur, wo freigegeben werden darf; Einstellungen nur, wo administriert
    wird."""
    head = users["turnen_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_ADMIN, athletics, by=None)
    turnen_menu = {item.label: item.url for item in areas.menu(area_of(head, "department", turnen), head)}
    athletics_menu = {item.label: item.url for item in areas.menu(area_of(head, "department", athletics), head)}
    assert turnen_menu["Abrechnungen"] == reverse("billing_claims", args=[turnen.pk])
    assert "Einstellungen" not in turnen_menu
    assert "Abrechnungen" not in athletics_menu
    assert athletics_menu["Einstellungen"] == reverse("club_department_branding", args=[athletics.pk])
    assert athletics_menu["Veranstaltungen"] == reverse("event_list", args=[athletics.pk])
    # Ein fremder Bereich ergibt keine Punkte
    foreign = areas.Area("department", athletics, athletics.name, "bi-people", str(athletics.pk))
    assert areas.menu(foreign, users["trainer"]) == []
    assert areas.menu(foreign, users["turnen_admin"]) == []
    club = areas.Area("club", None, "Verein", "bi-building", "verein")
    assert areas.menu(club, users["turnen_admin"]) == []


def test_areas_query_count(users, turnen, athletics):
    def count(user: User) -> int:
        fresh = User.objects.get(pk=user.pk)
        with CaptureQueriesContext(connection) as queries:
            areas.areas_for(fresh)
        return len(queries)

    head = users["turnen_head"]
    single = count(head)
    assign_role(head.person, RoleKind.DEPARTMENT_ADMIN, athletics, by=None)
    assign_role(head.person, RoleKind.CLUB_HEAD, None, by=None)
    assert count(head) == single <= 2


def test_current_area_from_address(users, turnen, client_for):
    response = client_for("turnen_head").get(reverse("billing_claims", args=[turnen.pk]))
    assert response.context["current_area"].kind == "department"
    assert response.context["current_area"].department == turnen
    assert [item.label for item in response.context["area_menu"]][:3] == ["Übersicht", "Personen", "Veranstaltungen"]
    assert kinds(list(response.context["areas"])) == [("personal", "Ich"), ("department", "Turnen")]
    home = client_for("turnen_head").get(reverse("home"))
    assert home.context["current_area"].kind == "personal"
    settings_page = client_for("club_admin").get(reverse("club_settings"))
    assert settings_page.context["current_area"].kind == "club"
    # Abteilung ohne Amt dort (Vereinsleiter): dieselbe Seite im Verein mit Filter
    club_head = client_for("club_head").get(reverse("billing_claims", args=[turnen.pk]), follow=True)
    assert club_head.status_code == 200
    assert club_head.context["current_area"].kind == "club"


def test_current_area_for_department_pages_by_pk(users, turnen, client_for):
    page = reverse("club_department_branding", args=[turnen.pk])
    assert client_for("turnen_admin").get(page).context["current_area"].department == turnen
    # Vereinsadministrator ohne Amt in der Abteilung: Seite gehört zum Verein
    assert client_for("club_admin").get(page).context["current_area"].kind == "club"


def area_at(user, url: str) -> areas.Area:
    request = RequestFactory().get(url)
    request.user = user
    request.resolver_match = resolve(url.split("?")[0])
    return areas.current_area(request)


def test_area_from_origin_parameter(users, turnen, athletics):
    """Seiten ohne Segment (Person, Termin …) bleiben im Bereich, aus dem der Link kommt (``?bereich=``), aber nur in
    einem eigenen; die frühere Auswertung von ``abteilung``/``veranstalter`` gibt es nicht mehr."""
    head = users["turnen_head"]
    person = reverse("people:detail", args=[head.person.pk])
    assert area_at(head, f"{person}?bereich={turnen.pk}").department == turnen
    assert area_at(head, f"{person}?bereich={athletics.pk}").kind == "personal"
    assert area_at(head, f"{person}?bereich=verein").kind == "personal"
    assert area_at(head, person).kind == "personal"
    assert area_at(users["club_head"], f"{person}?bereich=verein").kind == "club"
    assert area_at(head, f"{reverse('agenda')}?abteilung={turnen.pk}").kind == "personal"
    # Das Segment geht vor
    assert area_at(head, f"{reverse('billing_claims', args=[turnen.pk])}?bereich=verein").department == turnen


def redirect_for(user, url: str, method: str = "get") -> str | None:
    request = getattr(RequestFactory(), method)(url)
    request.user = user
    request.resolver_match = resolve(url.split("?")[0])
    return areas.require_area(request, request.resolver_match.kwargs["scope"])


def test_require_area(users, turnen):
    """Vereinsleitung ohne Amt in der Abteilung → dieselbe Seite im Verein mit Filter; alle anderen wie bisher."""
    url = reverse("billing_review", args=[turnen.pk, "2026-01"])
    club = reverse("billing_review", args=["verein", "2026-01"])
    assert redirect_for(users["club_head"], f"{url}?x=1") == f"{club}?x=1&abteilung={turnen.pk}"
    assert redirect_for(users["club_admin"], url) == f"{club}?abteilung={turnen.pk}"
    assert redirect_for(users["club_head"], url, "post") is None
    assert redirect_for(users["club_head"], club) is None
    for name in ("turnen_head", "turnen_admin", "trainer", "parent"):
        assert redirect_for(users[name], url) is None, name
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assert redirect_for(User.objects.get(pk=users["club_head"].pk), url) is None
    # Unbekannte Abteilung: die Seite antwortet selbst (404)
    assert redirect_for(users["club_admin"], reverse("billing_claims", args=[999])) is None


def test_menu_targets_carry_the_area(users, turnen):
    """Alle Menüziele von Abteilung und Verein tragen den Bereich im Segment (oder sind Seiten des Vereins bzw. der
    Abteilung), keine Filter-Parameter mehr."""
    head = users["club_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_ADMIN, turnen, by=None)
    head = User.objects.get(pk=head.pk)
    for area in areas.areas_for(head):
        if area.is_personal:
            continue
        for item in areas.menu(area, head):
            if item.url_name.startswith("admin:"):  # Technische Verwaltung: eigener Rahmen
                continue
            assert "?" not in item.url, item
            request = RequestFactory().get(item.url)
            request.user = head
            request.resolver_match = resolve(item.url)
            assert areas.current_area(request) == area, (area.label, item.label)


def test_offices_in_one_query(users, turnen, athletics):
    head = User.objects.get(pk=users["turnen_head"].pk)
    assert rights.person_of(head) is not None  # Person laden
    assign_role(head.person, RoleKind.DEPARTMENT_ADMIN, athletics, by=None)
    with CaptureQueriesContext(connection) as queries:
        offices = rights.offices(head)
    assert len(queries) == 1
    assert [department.name for department in offices.departments] == ["Turnen", "Leichtathletik"]
    assert offices.leads(turnen) and not offices.leads(athletics) and not offices.leads(None)
    assert offices.administers(athletics) and not offices.administers(turnen)
    assert offices.manages(turnen) and offices.manages(athletics) and not offices.manages(None)
    assert not offices.club_head and not offices.club_admin


@pytest.fixture
def closed(db):
    """Deaktivierte Abteilung, in der noch Ämter bestehen."""
    from portal.club.models import Department

    return Department.objects.create(name="Schwimmen", position=3, is_active=False)


def _matrix_users(users, turnen, athletics, closed):
    """Matrix aus ``conftest.users`` plus kombinierte Rollen und ein inaktiver Benutzer."""
    found = dict(users)
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_ADMIN, turnen, by=None)
    assign_role(users["turnen_head"].person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    for name in ("turnen_head", "turnen_admin"):
        kind = RoleKind.DEPARTMENT_HEAD if name == "turnen_head" else RoleKind.DEPARTMENT_ADMIN
        assign_role(users[name].person, kind, closed, by=None)
    inactive = f.user_of(f.member(turnen, first="Ina"))
    assign_role(inactive.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    inactive.is_active = False
    inactive.save()
    found["inactive"] = inactive
    return {name: User.objects.get(pk=user.pk) for name, user in found.items()}


def _expected(user, department) -> set[str]:
    """Punkte nach den Rechten der Apps; „Übersicht“ in eigenen Bereichen, sobald es dort einen weiteren Punkt gibt."""
    expected = {
        "Personen": rights.is_club_manager(user)
        if department is None
        else rights.managed_departments(user).filter(pk=department.pk).exists(),
        "Veranstaltungen": rights.can_manage_events(user, department),
        "Abrechnungen": billing_rights.can_review(user, department),
        "Mitgliedschaft": department is None and membership_rights.can_view_requests(user),
        "Shop": shop_rights.can_manage_shop(user, department),
        "Nachweise": compliance_rights.can_manage_templates(user, department),
        "Abteilungen": department is None and rights.can_manage_departments(user),
        "Einstellungen": rights.is_club_manager(user)
        if department is None
        else rights.can_configure_department(user, department),
        "Bausteine": department is None and rights.is_club_admin(user),
        "Technische Verwaltung": department is None and rights.is_club_admin(user),
    }
    found = {label for label, allowed in expected.items() if allowed}
    scope = "verein" if department is None else str(department.pk)
    if found and scope in {area.scope for area in areas.areas_for(user)}:
        found.add("Übersicht")
    return found


def test_menu_matches_app_rights(users, turnen, athletics, closed):
    """Das Menü folgt denselben Regeln wie die Rechte-Funktionen der Apps, für jeden Veranstalter, auch bei
    kombinierten Rollen und für inaktive Benutzer."""
    organizers = [areas.CLUB, areas.department_area(turnen), areas.department_area(athletics)]
    for name, user in _matrix_users(users, turnen, athletics, closed).items():
        for area in organizers:
            found = {item.label for item in areas.menu(area, user)}
            assert found == _expected(user, area.department), (name, area.label)


def test_personal_shop_matches_app_rights(users, turnen, athletics, closed):
    """„Shop“ in „Ich“ genau bei sichtbaren Produkten (``shop.catalog.products_for``) oder eigenen Bestellungen bzw.
    denen vertretener Personen."""
    from portal.shop.tests.factories import order_with_line, product

    product(turnen, name="Turnanzug")
    product(closed, name="Badekappe")
    order_with_line(product(athletics, name="Spikes", is_active=False), users["athletics_member"].person)
    matrix = _matrix_users(users, turnen, athletics, closed)
    for name, user in matrix.items():
        found = "Shop" in labels(areas.PERSONAL, user)
        own = shop_rights.visible_orders(user).exists()
        assert found == (shop_catalog.products_for(user).exists() or own), name
    assert "Shop" in labels(areas.PERSONAL, matrix["parent"])
    assert "Shop" in labels(areas.PERSONAL, matrix["athletics_member"])
    assert "Shop" not in labels(areas.PERSONAL, matrix["club_head"])


def test_personal_membership_matches_app_rights(users, turnen, athletics, closed):
    """„Mitgliedschaft“ in „Ich“ genau dann, wenn die eigene oder eine vertretene Person Vereinsmitglied ist oder war,
    es Mitgliedsanträge gibt oder Anträge angenommen werden (``membership.rights.has_membership_page``)."""
    matrix = _matrix_users(users, turnen, athletics, closed)
    for name, user in matrix.items():
        found = "Mitgliedschaft" in labels(areas.PERSONAL, user)
        assert found == membership_rights.has_membership_page(user), name
    assert "Mitgliedschaft" in labels(areas.PERSONAL, matrix["parent"])
    assert "Mitgliedschaft" in labels(areas.PERSONAL, matrix["athletics_member"])
    assert "Mitgliedschaft" not in labels(areas.PERSONAL, matrix["club_head"])


def test_inactive_department_unreachable_through_menu(users, turnen, athletics, closed):
    """Deaktivierte Abteilungen haben keinen Bereich, auch nicht mit Amt dort; das Menü erreicht sie also nie. Ihre
    Seiten (z. B. Vorlagen und Abrechnungen aus der Zeit davor) erreicht die Vereinsleitung weiter über den Verein.
    Deshalb weicht ``menu`` hier bewusst von ``compliance.rights.can_manage_templates`` ab (Vereinsleitung darf
    Vorlagen deaktivierter Abteilungen pflegen), ohne dass das sichtbar wird; ebenso von
    ``shop.rights.can_manage_orders`` (Vereinsleitung bearbeitet Bestellungen deaktivierter Abteilungen über den
    Shop des Vereins mit Filter „Abteilung“)."""
    matrix = _matrix_users(users, turnen, athletics, closed)
    for name, user in matrix.items():
        assert all(area.department != closed for area in areas.areas_for(user)), name
    area = areas.department_area(closed)
    for name, user in matrix.items():
        found = {item.label for item in areas.menu(area, user)}
        assert found == _expected(user, closed) - {"Nachweise"}, name
    assert compliance_rights.can_manage_templates(matrix["club_head"], closed)
    assert shop_rights.can_manage_orders(matrix["club_head"], closed)
    assert not shop_rights.can_manage_shop(matrix["club_head"], closed)
    assert not shop_rights.can_manage_orders(matrix["turnen_head"], closed)


def test_menu_query_count_per_area(users, turnen, athletics):
    head = users["club_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assign_role(users["trainer"].person, RoleKind.DEPARTMENT_ADMIN, athletics, by=None)
    for name in users:
        user = User.objects.get(pk=users[name].pk)
        assert rights.person_of(user) is not None  # Person laden
        for area in areas.areas_for(user):
            with CaptureQueriesContext(connection) as queries:
                areas.menu(area, user)
            limit = 4 if area.is_personal else 1
            assert len(queries) <= limit, (name, area.label, [q["sql"] for q in queries])


def test_club_settings_description_follows_rights(users):
    def settings_of(name: str):
        user = users[name]
        return next(item for item in areas.menu(areas.CLUB, user) if item.label == "Einstellungen")

    assert "Erscheinungsbild" in settings_of("club_admin").description
    head = settings_of("club_head").description
    assert "Erscheinungsbild" not in head and "E-Mail-Versand" not in head


def test_records_in_personal_menu_when_demanded(turnen):
    from portal.compliance.tests.test_declarations import template, trainer

    user = f.user_of(trainer(turnen))
    assert "Nachweise" not in labels(areas.PERSONAL, user)
    template(turnen)
    user = User.objects.get(pk=user.pk)
    menu = areas.menu(areas.PERSONAL, user)
    records = next(item for item in menu if item.label == "Nachweise")
    assert records.url == reverse("compliance_my_records")


def test_agenda_filter_keeps_personal_area(users, turnen):
    """„Termine“ filtert nach Veranstalter, ohne den Bereich zu wechseln (Spec 5.3)."""
    agenda = reverse("agenda")
    assert area_at(users["turnen_head"], f"{agenda}?veranstalter={turnen.pk}").kind == "personal"
    assert area_at(users["club_head"], f"{agenda}?veranstalter=verein").kind == "personal"
    assert area_at(users["turnen_head"], reverse("event_create", args=[turnen.pk])).department == turnen


def test_assign_area_strict_with_more_does_not_loop(users, turnen, athletics):
    """``strict`` mit ``more``: Die Weiterleitung führt in den Bereich aus ``more``; dort bleibt die Seite stehen statt
    erneut weiterzuleiten."""
    head = users["turnen_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)

    def assign(query: str) -> str | None:
        request = RequestFactory().get(f"/x/{query}")
        request.user = head
        try:
            areas.assign_area(request, None, turnen, strict=True)
        except areas.WrongArea as moved:
            return moved.url
        return None

    assert assign(f"?bereich={athletics.pk}") == f"/x/?bereich={turnen.pk}"
    assert assign(f"?bereich={turnen.pk}") is None


def test_offices_loaded_once_per_request(users, turnen, client_for, monkeypatch):
    """Bereiche, Menü und Umschalter einer Seite laden die Ämter (``people.rights.offices``) nur einmal."""
    calls: list[object] = []
    original = rights.offices

    def counting(user):
        calls.append(user)
        return original(user)

    monkeypatch.setattr(rights, "offices", counting)
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    client = client_for("club_head")
    page = client.get(reverse("event_list", args=["verein"]))
    assert page.status_code == 200 and page.context["area_switcher"] and page.context["area_menu"]
    assert len(calls) == 1
