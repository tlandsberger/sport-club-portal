"""Seitenleiste und Kacheln der Startseite zeigen dieselben Punkte mit denselben Icons."""

from __future__ import annotations

import re

import pytest
from django.urls import reverse

from portal.accounts.tests.factories import make_user
from portal.core.areas import Item
from portal.people.models import RoleKind

pytestmark = pytest.mark.django_db


def links(part: str) -> dict[str, str]:
    """Ziel-URL → Icon in einem Teil der Seite (Seitenleiste bzw. Hauptinhalt)."""
    return dict(re.findall(r'<a href="([^"]+)"[^>]*><i class="bi (bi-[\w-]+)"', part)) | {
        url: icon
        for url, icon in re.findall(r'href="([^"]+)">\s*<div class="card-body[^>]*>\s*<i class="bi (bi-[\w-]+)', part)
    }


def test_normal_user_sees_only_start_without_group_titles(client):
    client.force_login(make_user("mia@example.org", password="x"))
    html = client.get(reverse("home")).content.decode()
    rest = html.split("<aside", 1)[1]
    sidebar = rest.split("</aside>", 1)[0]
    assert "menu-title" not in sidebar
    assert links(sidebar)[reverse("home")] == "bi-house"
    assert reverse("admin:index") not in html


def test_staff_sees_technical_group_in_club_menu_only(client):
    client.force_login(make_user("admin@example.org", RoleKind.CLUB_ADMIN, password="x"))
    html = client.get(reverse("home")).content.decode()
    sidebar = html.split("<aside", 1)[1].split("</aside>", 1)[0]
    assert "menu-title" not in sidebar  # die Startseite gehört zu „Ich“
    club = client.get(reverse("club_settings")).content.decode()
    sidebar = club.split("<aside", 1)[1].split("</aside>", 1)[0]
    assert "Technik" in re.findall(r"menu-title[^>]*>(\w+)<", sidebar)
    assert reverse("admin:index") in links(sidebar)


def test_item_is_active_for_own_and_related_url_names():
    item = Item("Liste", "bi-list", "home", active=("detail",))
    assert item.is_active("home") and item.is_active("detail")
    assert not item.is_active("other") and not item.is_active(None)


def test_item_url_with_scope_and_filter():
    item = Item("Abrechnungen", "bi-list", "billing_claims", args=("verein",), query="monat=1")
    assert item.url == reverse("billing_claims", args=["verein"]) + "?monat=1"
    assert Item("Start", "bi-house", "home").url == reverse("home")
