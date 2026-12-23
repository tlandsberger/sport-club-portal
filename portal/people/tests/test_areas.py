"""Personen je Bereich: Liste unter dem Segment des Bereichs, alte Adresse leitet weiter, Vereinsaktionen nur im
Verein (Spec 5.2, 5.4)."""

from __future__ import annotations

import pytest
from django.urls import reverse

from portal.accounts.models import User
from portal.people.models import RoleKind
from portal.people.services import assign_role

pytestmark = pytest.mark.django_db


def _club_head_with_turnen(users, turnen) -> User:
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    return User.objects.get(pk=users["club_head"].pk)


def test_old_urls_redirect(users, turnen, child, client_for):
    old = reverse("people:list_start")
    assert old == "/personen/"
    club = client_for("club_admin").get(old, {"q": "Beisp", "loeschung": "1"})
    assert club.status_code == 302
    assert club.url == reverse("people:list", args=["verein"]) + "?q=Beisp&loeschung=1"
    # Abteilungsfilter einer eigenen Abteilung → deren Bereich
    head = client_for("turnen_head")
    assert head.get(old).url == reverse("people:list", args=[turnen.pk])
    assert head.get(old, {"abteilung": turnen.pk, "q": "x"}).url == reverse("people:list", args=[turnen.pk]) + "?q=x"
    # Ohne Amt (Eltern): die Liste wie bisher, eigene und vertretene Personen
    parent = client_for("parent").get(old)
    assert parent.status_code == 200 and child.last_name in parent.text
    assert parent.context["current_area"].is_personal


def test_club_manager_redirected_to_club_filter(users, turnen, child, athletics_member, client_for):
    client = client_for("club_head")
    response = client.get(reverse("people:list", args=[turnen.pk]), {"q": "Beisp"})
    assert response.url == reverse("people:list", args=["verein"]) + f"?q=Beisp&abteilung={turnen.pk}"
    page = client.get(response.url)
    assert page.context["current_area"].kind == "club"
    assert page.context["department"] == turnen
    assert child.last_name in page.text and "Lea" not in page.text


def test_department_scope_shows_department_only(users, turnen, athletics, child, athletics_member, client_for):
    head = _club_head_with_turnen(users, turnen)
    client = client_for("club_head")
    page = client.get(reverse("people:list", args=[turnen.pk]))
    assert page.status_code == 200
    assert page.context["current_area"].department == turnen
    assert child.last_name in page.text and "Lea" not in page.text
    assert 'name="abteilung"' not in page.text
    # Links zur Person bleiben im Bereich
    assert f'{reverse("people:detail", args=[child.pk])}?bereich={turnen.pk}"' in page.text
    club = client.get(reverse("people:list", args=["verein"]))
    assert club.context["current_area"].kind == "club"
    assert child.last_name in club.text and "Lea" in club.text and 'name="abteilung"' in club.text
    assert head.person is not None
    # Ohne Recht auf den Bereich: 404
    other = client_for("turnen_head")
    assert other.get(reverse("people:list", args=[athletics.pk])).status_code == 404
    assert other.get(reverse("people:list", args=["verein"])).status_code == 404
    assert client_for("parent").get(reverse("people:list", args=[turnen.pk])).status_code == 404
    assert client_for("trainer").get(reverse("people:list", args=["verein"])).status_code == 404


def test_club_actions_only_in_club_area(users, turnen, child, client_for):
    _club_head_with_turnen(users, turnen)
    client = client_for("club_head")
    club_only = [
        reverse("people:edit", args=[child.pk]),
        reverse("people:club_membership", args=[child.pk]),
        reverse("privacy:export", args=[child.pk]),
        reverse("privacy:person_delete", args=[child.pk]),
    ]
    detail = reverse("people:detail", args=[child.pk])
    department = client.get(detail, {"bereich": turnen.pk})
    assert department.context["current_area"].department == turnen
    for url in club_only:
        assert f'href="{url}' not in department.text, url
    # Abteilungsaktionen bleiben; Unterseiten bleiben im Bereich
    assert f'href="{reverse("people:role_add", args=[child.pk])}?bereich={turnen.pk}"' in department.text
    assert f'href="{reverse("people:list", args=[turnen.pk])}"' in department.text
    for query in ({"bereich": "verein"}, {}):
        page = client.get(detail, query)
        assert page.context["current_area"].kind == "club"
        for url in club_only:
            assert f'href="{url}' in page.text, (url, query)
        assert f'href="{reverse("people:list", args=["verein"])}"' in page.text
    # Liste: Anlegen und Importieren nur im Verein
    listing = client.get(reverse("people:list", args=[turnen.pk])).text
    assert reverse("people:create") not in listing and reverse("people:import") not in listing
    listing = client.get(reverse("people:list", args=["verein"])).text
    assert reverse("people:create") in listing and reverse("people:import") in listing
    # Die Rechte bleiben: die Vereinsaktion selbst ist weiter erreichbar
    assert client.get(reverse("people:club_membership", args=[child.pk])).status_code == 200


def test_person_page_area_without_origin(users, turnen, child, client_for):
    """Ohne Herkunft: Verein bei Vereinsrecht, sonst „Ich“; ein fremder Bereich im Parameter zählt nicht."""
    detail = reverse("people:detail", args=[child.pk])
    assert client_for("club_admin").get(detail).context["current_area"].kind == "club"
    head = client_for("turnen_head")
    assert head.get(detail).context["current_area"].is_personal
    assert head.get(detail, {"bereich": "verein"}).context["current_area"].is_personal
    assert head.get(detail, {"bereich": turnen.pk}).context["current_area"].department == turnen


def test_access_actions_return_into_area(users, turnen, child, client_for):
    """Zugangsaktionen auf der Personenseite führen zurück in denselben Bereich."""
    from portal.accounts.tests.factories import make_user

    make_user("kim@example.org", person=child)
    _club_head_with_turnen(users, turnen)
    page = client_for("club_head").get(reverse("people:detail", args=[child.pk]), {"bereich": turnen.pk}).text
    back = f"{reverse('people:detail', args=[child.pk])}?bereich={turnen.pk}"
    assert f'name="weiter" value="{back}"' in page


def test_department_fields_stay_in_club_for_personal_union(users, turnen, client_for):
    """Vereinsadministrator, der zugleich Abteilungsadministrator in Turnen ist: „Eigene Felder“ aus dem Verein
    (Personen, Abteilungen) bleibt samt Folgeseiten und Weiterleitungen im Verein (Herkunft ``bereich``)."""
    from portal.people.models import FieldDefinition

    assign_role(users["club_admin"].person, RoleKind.DEPARTMENT_ADMIN, turnen, by=None)
    client = client_for("club_admin")
    origin = "?bereich=verein"
    fields = reverse("people:department_fields", args=[turnen.pk])
    people = client.get(reverse("people:list", args=["verein"]), {"abteilung": turnen.pk})
    assert f'href="{fields}{origin}"' in people.text
    departments = client.get(reverse("club_departments"))
    assert f'href="{fields}{origin}"' in departments.text
    branding = reverse("club_department_branding", args=[turnen.pk])
    assert f'href="{branding}{origin}"' in departments.text
    page = client.get(fields + origin)
    assert page.context["current_area"].kind == "club"
    create = reverse("people:field_create", args=[turnen.pk])
    assert f'href="{create}{origin}"' in page.text
    response = client.post(create + origin, {"label": "Lieblingsgerät", "type": "choice", "is_active": "on"})
    field = FieldDefinition.objects.get(label="Lieblingsgerät")
    options = reverse("people:field_options", args=[turnen.pk, field.pk])
    assert response.url == options + origin
    assert client.get(response.url).context["current_area"].kind == "club"
    assert client.post(reverse("people:field_toggle", args=[turnen.pk, field.pk]) + origin).url == fields + origin
    assert client.get(branding + origin).context["current_area"].kind == "club"
    # Ohne Herkunft wie bisher: Bereich der Abteilung
    assert client.get(fields).context["current_area"].department == turnen


def test_non_ascii_digits_in_scope_and_filter_are_harmless(users, turnen, client_for):
    """Hochgestellte und andere Unicode-Ziffern („²“) im Segment oder Filter: 404 bzw. ignoriert statt Fehler 500."""
    client = client_for("turnen_head")
    assert client.get("/personen/bereich/%C2%B2/").status_code == 404
    assert client.get(reverse("people:list_start"), {"abteilung": "²"}).status_code in (200, 302)
    assert client.get(reverse("people:list", args=[turnen.pk]), {"abteilung": "²"}).status_code == 200
    club = client_for("club_head")
    assert club.get(reverse("people:list", args=["verein"]), {"abteilung": "²"}).status_code == 200
    # Rückfrage ohne JavaScript (``loeschen``) mit Unicode-Ziffer: ignoriert
    from portal.people.models import FieldDefinition, FieldType

    field = FieldDefinition.objects.create(department=turnen, label="Gerät", type=FieldType.CHOICE)
    options = reverse("people:field_options", args=[turnen.pk, field.pk])
    assert client_for("turnen_admin").get(options, {"loeschen": "²"}).status_code == 200
    # Ohne Bereich (eigene und vertretene Personen): Filter ignoriert
    assert client_for("parent").get(reverse("people:list_start"), {"abteilung": "²"}).status_code == 200


def test_club_filter_includes_persons_only_in_deactivated_departments(users, turnen, athletics, client_for):
    """Filter „Verein“: Personen ohne Mitgliedschaft in einer aktiven Abteilung, also auch solche, die nur in einer
    deaktivierten Abteilung sind (Ruling R9)."""
    from portal.club.models import Department
    from portal.events.tests import factories as f

    former = Department.objects.create(name="Ehemalige", position=3, is_active=False)
    f.member(former, first="Dora")
    f.member(turnen, first="Tim")
    f.member(athletics, first="Ali")
    page = client_for("club_head").get(reverse("people:list", args=["verein"]), {"abteilung": "verein"})
    assert "Dora" in page.text and "Tim" not in page.text and "Ali" not in page.text
