"""Hilfe: Kapitel je Rolle, öffentliche Kapitel, Kontext-Links und Screenshots."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.template import Context, Template
from django.urls import reverse

from portal.help import chapters

pytestmark = pytest.mark.django_db
HELP_DIR = Path(chapters.__file__).parent
ADMIN_CHAPTERS = {
    "fuer-abteilungen",
    "fuer-den-verein",
    "personen",
    "veranstaltungen",
    "abteilungen",
    "verein",
    "uebungsleiter",
    "abrechnung",
    "nachweise",
}


def slugs(user) -> set[str]:
    return {chapter.slug for chapter in chapters.visible(user)}


def test_chapters_by_role(users):
    everyone = {"erste-schritte", "zugang", "meine-daten", "datenschutz", "benachrichtigungen", "termine", "fragen"}
    everyone |= {"ich-und-meine-familie", "shop", "mitgliedschaft"}
    leader = {"fuer-abteilungen", "personen", "veranstaltungen", "uebungsleiter", "abrechnung", "nachweise"}
    assert slugs(users["parent"]) == everyone
    assert slugs(users["trainer"]) == everyone | {"uebungsleiter", "abrechnung", "nachweise"}
    assert slugs(users["athletics_member"]) == everyone
    assert slugs(users["turnen_head"]) == everyone | leader
    assert slugs(users["turnen_admin"]) == everyone | leader | {"abteilungen"}
    assert slugs(users["club_head"]) == everyone | leader | {"fuer-den-verein", "verein"}
    assert slugs(users["club_admin"]) == everyone | ADMIN_CHAPTERS


def test_every_chapter_names_its_audience():
    assert all(chapter.audience for chapter in chapters.CHAPTERS)
    assert {chapter.group for chapter in chapters.CHAPTERS} <= set(chapters.GROUPS)


def test_groups_follow_areas(users):
    groups = {name: [chapter.slug for chapter in items] for name, items in chapters.grouped(users["club_admin"])}
    assert list(groups) == list(chapters.GROUPS)
    assert groups["Ich und meine Familie"] == [
        "ich-und-meine-familie",
        "termine",
        "shop",
        "mitgliedschaft",
        "meine-daten",
    ]
    assert groups["Für Übungsleiter"] == ["uebungsleiter", "abrechnung", "nachweise"]
    assert groups["Datenschutz"] == ["datenschutz"]


def test_groups_without_visible_chapter_are_hidden(users):
    names = [name for name, _ in chapters.grouped(users["parent"])]
    assert names == ["Erste Schritte", "Ich und meine Familie", "Datenschutz"]


def test_family_chapter_needs_person(client, client_for):
    url = reverse("help_chapter", args=["ich-und-meine-familie"])
    assert client.get(url).status_code == 404
    assert client_for("parent").get(url).status_code == 200


def test_public_chapters_without_login(client):
    assert client.get(reverse("help_index")).status_code == 200
    assert client.get(reverse("help_chapter", args=["erste-schritte"])).status_code == 200
    assert client.get(reverse("help_chapter", args=["fragen"])).status_code == 200
    assert client.get(reverse("help_chapter", args=["zugang"])).status_code == 404
    assert client.get(reverse("help_chapter", args=["personen"])).status_code == 404
    assert "Hilfe zur Anmeldung" in client.get(reverse("account_login")).content.decode()


def test_foreign_chapter_is_404(client_for):
    client = client_for("parent")
    assert client.get(reverse("help_chapter", args=["verein"])).status_code == 404
    assert client.get(reverse("help_chapter", args=["personen"])).status_code == 404
    assert client.get(reverse("help_chapter", args=["meine-daten"])).status_code == 200


def test_unknown_chapter_is_404(client):
    assert client.get(reverse("help_chapter", args=["gibt-es-nicht"])).status_code == 404


def test_every_chapter_renders_for_club_admin(client_for, users):
    client = client_for("club_admin")
    page = client.get(reverse("help_index")).content.decode()
    for chapter in chapters.CHAPTERS:
        assert chapter.title in page
        response = client.get(reverse("help_chapter", args=[chapter.slug]))
        assert response.status_code == 200
        assert f"Betrifft: {chapter.audience}" in response.content.decode()


def test_chapter_navigation_follows_visible_chapters(client_for):
    page = client_for("parent").get(reverse("help_chapter", args=["meine-daten"])).content.decode()
    assert reverse("help_chapter", args=["mitgliedschaft"]) in page
    assert reverse("help_chapter", args=["datenschutz"]) in page


def test_sidebar_links_to_help(client_for):
    page = client_for("parent").get(reverse("home")).content.decode()
    assert f'href="{reverse("help_index")}"' in page


def test_help_link_only_for_visible_chapter(client_for):
    page = client_for("club_admin").get(reverse("people:list", args=["verein"])).content.decode()
    assert 'aria-label="Hilfe: Personen verwalten"' in page
    own = client_for("parent").get(reverse("people:my_data")).content.decode()
    assert 'aria-label="Hilfe: Meine Daten"' in own
    assert "Hilfe: Personen verwalten" not in own


def test_help_link_tag_hides_invisible_chapter(rf, users):
    request = rf.get("/")
    request.user = users["parent"]
    template = Template('{% load help %}{% help_link "verein" %}|{% help_link "zugang" %}')
    rendered = template.render(Context({"request": request}))
    hidden, shown = rendered.split("|")
    assert hidden == ""
    assert reverse("help_chapter", args=["zugang"]) in shown


def test_screenshot_tag_offers_both_themes():
    rendered = Template('{% load help %}{% screenshot "anmelden" "Anmeldeseite" %}').render(Context())
    assert 'class="help-shot-light"' in rendered and "help/img/anmelden-desktop.jpg" in rendered
    assert 'class="help-shot-dark"' in rendered and "help/img/anmelden-desktop-dunkel.jpg" in rendered
    assert "help/img/anmelden-handy.jpg" in rendered


def test_all_screenshots_exist():
    """Fehlt ein Bild, scheitert in Produktion das Rendern (Manifest der statischen Dateien)."""
    names = set()
    for template in (HELP_DIR / "templates" / "help" / "chapters").glob("*.html"):
        names.update(re.findall(r"""\{% screenshot ["']([\w-]+)["']""", template.read_text()))
    images = HELP_DIR / "static" / "help" / "img"
    missing = [
        f"{n}-{v}{t}.jpg"
        for n in sorted(names)
        for v in ("desktop", "handy")
        for t in ("", "-dunkel")
        if not (images / f"{n}-{v}{t}.jpg").exists()
    ]
    assert not missing, f"Screenshots fehlen, bitte `npm run help:screenshots`: {missing}"


def test_every_chapter_has_a_template():
    for chapter in chapters.CHAPTERS:
        assert (HELP_DIR / "templates" / chapter.template).exists(), chapter.slug
