"""Rahmen: Umschalter in Seitenleiste und Kopfleiste, Menü des Bereichs, Seitenkopf je Bereich (Spec 5.1, 5.2)."""

from __future__ import annotations

import re

import pytest
from django.urls import reverse

from portal.club.models import Pictogram
from portal.people.models import RoleKind
from portal.people.services import assign_role

pytestmark = pytest.mark.django_db


def part(html: str, tag: str) -> str:
    return html.split(f"<{tag}", 1)[1].split(f"</{tag}>", 1)[0]


def switchers(html: str) -> list[str]:
    return re.findall(r"<details[^>]*data-area-switcher[^>]*>.*?</details>", html, re.S)


def entries(switcher: str) -> list[tuple[str, str, bool]]:
    """Ziel, Name und „aktuell“ je Eintrag des Umschalters."""
    found = re.findall(r"<a ([^>]*)>(.*?)</a>", switcher, re.S)
    return [
        (
            re.search(r'href="([^"]+)"', attrs)[1],
            re.sub(r"<[^>]+>", "", body).strip(),
            'aria-current="true"' in attrs,
        )
        for attrs, body in found
    ]


def title(html: str) -> str:
    return " ".join(re.search(r"<title>(.*?)</title>", html, re.S)[1].split())


def area_label(html: str) -> str:
    found = re.search(r"<p[^>]*data-area-label[^>]*>(.*?)</p>", html, re.S)
    return " ".join(re.sub(r"<[^>]+>", "", found[1]).split()) if found else ""


def h1(html: str) -> str:
    return re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)[1].strip()


def nav(html: str) -> str:
    return html.split('aria-label="Hauptnavigation"', 1)[1].split("</nav>", 1)[0]


def test_no_switcher_without_office(users, client_for):
    for name in ("athletics_member", "parent", "trainer"):
        html = client_for(name).get(reverse("home")).content.decode()
        assert switchers(html) == [], name
        assert "data-area-label" not in html
        assert not re.search(r">\s*Ich\s*<", html), name
        assert "menu-title" not in nav(html)


def test_switcher_lists_areas(users, turnen, client_for):
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    html = client_for("club_head").get(reverse("billing_claims", args=[turnen.pk])).content.decode()
    found = switchers(html)
    assert len(found) == 2  # Seitenleiste und Kopfleiste am Handy
    assert (
        entries(found[0])
        == entries(found[1])
        == [
            (reverse("home"), "Ich", False),
            (reverse("people:list", args=[turnen.pk]), "Turnen", True),
            (reverse("people:list", args=["verein"]), "Verein", False),
        ]
    )
    assert found[0].count("<summary") == 1
    # Menü des Bereichs ohne Gruppenüberschrift
    menu = nav(html)
    assert reverse("billing_claims", args=[turnen.pk]) in menu
    assert reverse("agenda") not in menu and "menu-title" not in menu


def test_switcher_on_home_marks_personal_area(users, turnen, client_for):
    html = client_for("turnen_head").get(reverse("home")).content.decode()
    assert [(label, current) for _, label, current in entries(switchers(html)[0])] == [("Ich", True), ("Turnen", False)]


def test_switcher_shows_department_pictogram(users, turnen, client_for):
    turnen.pictogram = Pictogram.objects.create(name="Ball", image="branding/pictograms/ball.png")
    turnen.save()
    html = client_for("turnen_head").get(reverse("home")).content.decode()
    assert f"pikto-{turnen.pictogram.pk}" in switchers(html)[0]


def test_technical_section_in_club_menu(users, client_for):
    html = client_for("club_admin").get(reverse("club_settings")).content.decode()
    menu = nav(html)
    assert re.findall(r"menu-title[^>]*>\s*(\w+)", menu) == ["Technik"]
    assert menu.index("Technik") < menu.index(reverse("components")) < menu.index(reverse("admin:index"))
    head = client_for("club_head").get(reverse("club_settings")).content.decode()
    assert reverse("components") not in head and "menu-title" not in nav(head)


def test_page_title_prefixed(users, turnen, client_for):
    client = client_for("turnen_head")
    page = client.get(reverse("billing_claims", args=[turnen.pk])).content.decode()
    assert title(page).startswith("Turnen · Abrechnungen – ")
    assert area_label(page) == "Turnen"
    assert h1(page) == '<span class="sr-only">Turnen · </span>Abrechnungen'
    # Sichtbar steht der Bereich als Badge darüber; vorgelesen wird er nur mit der Überschrift
    assert re.search(r'<p class="badge badge-outline [^"]*" data-area-label aria-hidden="true">', page)
    home = client.get(reverse("home")).content.decode()
    assert "·" not in title(home) and area_label(home) == ""
    club = client_for("club_head").get(reverse("billing_rates", args=["verein"])).content.decode()
    assert title(club).startswith("Verein · Stundensätze – ")
    assert h1(club) == '<span class="sr-only">Verein · </span>Stundensätze'
    # Die Titelzeile nennt „Verein“ nicht doppelt
    settings_page = client_for("club_admin").get(reverse("club_settings")).content.decode()
    assert title(settings_page).startswith("Verein · Einstellungen – ")
    assert h1(settings_page) == "Verein"
    assert "sr-only" not in h1(home)


def test_heading_keeps_department_without_own_area(users, turnen, client_for):
    """Vereinsleiter ohne Amt in der Abteilung: die Seite im Verein mit Filter, die Abteilung bleibt im Titel."""
    page = client_for("club_head").get(reverse("billing_claims", args=[turnen.pk]), follow=True).content.decode()
    assert h1(page) == '<span class="sr-only">Verein · </span>Abrechnungen – Turnen'
    assert area_label(page) == "Verein"


SWITCHER = 'aria-label="Veranstalter wählen"'


def scoped_pages(scope) -> list[str]:
    names = ("billing_claims", "billing_rates", "compliance_overview", "compliance_templates")
    return [reverse(name, args=[scope]) for name in names]


def test_no_organizer_switcher_in_headers(users, turnen, athletics, client_for):
    head = users["turnen_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    for url in [*scoped_pages(turnen.pk), *scoped_pages(athletics.pk)]:
        response = client_for("turnen_head").get(url)
        assert response.status_code == 200, url
        assert SWITCHER not in response.content.decode(), url
    # Vereinsleiter im Bereich seiner Abteilung: keine Wechsler, der Verein ist über den Umschalter erreichbar
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    for url in scoped_pages(turnen.pk):
        assert SWITCHER not in client_for("club_head").get(url).content.decode(), url


def test_organizer_switcher_only_for_organizers_without_area(users, turnen, athletics, client_for):
    """Übergang bis zum Filter „Abteilung“ im Verein: Abteilungen ohne eigenen Bereich (auch deaktivierte) bleiben
    über die Seiten des Vereins erreichbar."""
    assign_role(users["club_head"].person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    for url in scoped_pages("verein"):
        html = client_for("club_head").get(url).content.decode()
        chooser = html.split(SWITCHER, 1)[1].split("</nav>", 1)[0]
        # Links bleiben im Verein (Filter), keine Umwege über die Abteilungsadresse
        assert f'href="{url}?abteilung={athletics.pk}"' in chooser and f'href="{url}"' in chooser, url
        assert f"?abteilung={turnen.pk}" not in chooser


def test_department_pages_reachable_from_claims_and_records(users, turnen, client_for):
    """Stundensätze, Prüfen und Vorlagen haben keinen eigenen Menüpunkt, die Seiten des Bereichs verlinken sie."""
    client = client_for("turnen_head")
    claims = client.get(reverse("billing_claims", args=[turnen.pk])).content.decode()
    assert f'href="{reverse("billing_rates", args=[turnen.pk])}"' in part(claims, "main")
    rates = client.get(reverse("billing_rates", args=[turnen.pk])).content.decode()
    assert f'href="{reverse("billing_claims", args=[turnen.pk])}"' in part(rates, "main")
    overview = part(client.get(reverse("compliance_overview", args=[turnen.pk])).content.decode(), "main")
    assert f'href="{reverse("compliance_templates", args=[turnen.pk])}"' in overview
    admin = part(
        client_for("turnen_admin").get(reverse("compliance_overview", args=[turnen.pk])).content.decode(), "main"
    )
    assert "/nachweise/pruefen/" not in admin  # Administratoren prüfen nie


def test_review_link_on_overview_when_proofs_exist(users, turnen, client_for):
    from portal.compliance.tests.test_proofs import proof_template

    proof_template(turnen)
    overview = client_for("turnen_head").get(reverse("compliance_overview", args=[turnen.pk])).content.decode()
    assert f'href="{reverse("compliance_review", args=[turnen.pk])}"' in part(overview, "main")


def test_home_tiles_come_from_personal_menu(users, turnen, client_for):
    html = client_for("turnen_head").get(reverse("home")).content.decode()
    main = part(html, "main")
    for name in ("agenda", "people:my_data", "security"):
        assert f'href="{reverse(name)}"' in main
    assert reverse("billing_claims", args=[turnen.pk]) not in main


def test_review_detail_pages_belong_to_the_organizer(users, turnen, client_for):
    """Nachweis und Abrechnung prüfen: Seiten ohne Segment zeigen den Bereich des Veranstalters."""
    from datetime import date

    from django.utils import timezone

    from portal.billing.models import Claim, ClaimStatus

    claim = Claim.objects.create(
        person=users["trainer"].person,
        department=turnen,
        month=date(2026, 1, 1),
        status=ClaimStatus.SUBMITTED,
        submitted_at=timezone.now(),
    )
    url = reverse("billing_claim", args=[claim.pk])
    head = client_for("turnen_head").get(url).content.decode()
    assert area_label(head) == "Turnen"
    assert f'href="{reverse("billing_claims", args=[turnen.pk])}" class="menu-active"' in nav(head)
    # Vereinsleiter ohne Amt dort: über den Verein; die eigene Abrechnung bleibt bei „Ich“
    assert area_label(client_for("club_head").get(url).content.decode()) == "Verein"
    assert area_label(client_for("trainer").get(url).content.decode()) == ""


def test_department_name_not_repeated_in_titles(users, turnen, athletics, client_for):
    """Seiten der Abteilung nennen sie nicht noch einmal, wenn der Bereich davor steht."""
    pages = {"club_department_branding": "Erscheinungsbild", "people:department_fields": "Eigene Felder"}
    for name, heading in pages.items():
        url = reverse(name, args=[turnen.pk])
        own = client_for("turnen_admin").get(url).content.decode()
        assert h1(own) == f'<span class="sr-only">Turnen · </span>{heading}', name
        assert title(own).startswith(f"Turnen · {heading} – "), name
        # Über den Verein bleibt die Abteilung im Titel
        club = client_for("club_admin").get(url).content.decode()
        assert h1(club) == f'<span class="sr-only">Verein · </span>{heading} – Turnen', name
