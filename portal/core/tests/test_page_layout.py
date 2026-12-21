"""Seitenlayout: einheitlicher Kopf, eine Hauptaktion in der Aktionsleiste, Menü „Weitere Aktionen“."""

from __future__ import annotations

import pytest
from django.template import Context, Template
from django.urls import reverse

from portal.accounts.tests.factories import make_user
from portal.people.models import RoleKind

pytestmark = pytest.mark.django_db


def render(source: str, **context: object) -> str:
    return Template("{% load page %}" + source).render(Context(context))


def test_capture_sets_variable_and_ignores_whitespace():
    assert render("{% capture as x %}  \n {% endcapture %}[{{ x }}]") == "[]"
    assert render("{% capture as x %} <b>{{ name }}</b> {% endcapture %}[{{ x }}]", name="A&B") == "[<b>A&amp;B</b>]"


def test_header_shows_primary_action_and_menu(client):
    client.force_login(make_user("admin@example.org", RoleKind.CLUB_ADMIN, password="x"))
    page = client.get(reverse("components")).content.decode()
    assert 'class="action-bar"' in page
    assert "Weitere Aktionen" in page
    assert page.count("<h1") == 1


def test_forms_for_the_primary_action_render_without_menu(client):
    """„Abmelden“ ist die Hauptaktion auf „Meine Anmeldung“ und sendet ein Formular aus ``more_forms`` ab – auch
    wenn die Seite kein Menü „Weitere Aktionen“ hat."""
    client.force_login(make_user("mia@example.org", password="x"))
    page = client.get(reverse("security")).content.decode()
    assert 'form="abmelden"' in page
    assert f'<form id="abmelden" method="post" action="{reverse("account_logout")}"' in page
    assert "Weitere Aktionen" not in page


def test_warnings_use_the_red_alert() -> None:
    """Warnungen und Fehler im roten Hinweis, alles andere grün (Bausteine)."""
    from django.contrib.messages import constants
    from django.contrib.messages.storage.base import Message
    from django.template.loader import render_to_string

    html = render_to_string(
        "partials/messages.html",
        {"messages": [Message(constants.WARNING, "Achtung"), Message(constants.SUCCESS, "Gespeichert")]},
    )
    warning, success = html.split("Achtung")
    assert "alert-error" in warning and "alert-success" in success and "alert-warning" not in html
