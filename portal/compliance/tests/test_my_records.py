"""Seite „Meine Nachweise“ und Menüpunkt (Spec 5.6)."""

from __future__ import annotations

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portal.compliance import declarations
from portal.events.tests import factories as f

from .test_declarations import adult, minor, template, trainer

pytestmark = pytest.mark.django_db

PAGE = "compliance_my_records"


def test_my_records_lists_own_and_represented(turnen, athletics):
    made = template(turnen)
    template(athletics, "Fremd")
    own = trainer(turnen)
    user = f.user_of(own)
    child = trainer(turnen, birth=minor(), first="Kim")
    grown = trainer(turnen, birth=date(1990, 1, 1), first="Gina")
    f.user_of(grown)
    idle = f.member(turnen, first="Ida", birth=adult())
    other = trainer(turnen, first="Otto")
    f.represent(own, child, grown, idle)
    declarations.give(own, made, user)

    content = f.client_of(user).get(reverse(PAGE)).content.decode()
    for person in (own, child, grown):
        assert f'id="h-person-{person.pk}"' in content
    for person in (idle, other):
        assert f'id="h-person-{person.pk}"' not in content
    assert "Fremd" not in content
    assert reverse("compliance_declaration", args=[made.pk, child.pk]) in content
    assert reverse("compliance_declaration", args=[made.pk, own.pk]) in content
    assert reverse("compliance_declaration", args=[made.pk, grown.pk]) not in content
    assert "offen" in content and "gültig" in content


def test_my_records_queries_do_not_grow(turnen):
    template(turnen)
    parent = trainer(turnen)
    user = f.user_of(parent)
    f.represent(parent, trainer(turnen, birth=minor(), first="K0"))
    declarations.my_records(user)  # lädt die Person des Benutzers
    with CaptureQueriesContext(connection) as few:
        assert len(declarations.my_records(user)) == 2
    f.represent(parent, *[trainer(turnen, birth=minor(), first=f"K{n}") for n in range(1, 4)])
    with CaptureQueriesContext(connection) as many:
        assert len(declarations.my_records(user)) == 5
    assert len(many) == len(few)


def test_minor_sees_status_without_action(turnen):
    made = template(turnen)
    child = trainer(turnen, birth=minor(), first="Kim")
    content = f.client_of(f.user_of(child)).get(reverse(PAGE)).content.decode()
    assert "Ehrenkodex" in content
    assert reverse("compliance_declaration", args=[made.pk, child.pk]) not in content
    assert "vertritt" in content and "minderjährig" in content
    assert "Geburtsdatum" not in content


def test_empty_page(turnen):
    user = f.user_of(f.member(turnen, birth=adult()))
    content = f.client_of(user).get(reverse(PAGE)).content.decode()
    assert "Zurzeit wird nichts von dir verlangt." in content


def test_navigation(turnen):
    link = f'href="{reverse(PAGE)}"'
    person = trainer(turnen)
    user = f.user_of(person)
    client = f.client_of(user)
    assert link not in client.get(reverse("home")).content.decode()
    template(turnen)
    assert link in client.get(reverse("home")).content.decode()

    parent = f.member(turnen, first="Petra", birth=adult())
    parent_client = f.client_of(f.user_of(parent))
    assert link not in parent_client.get(reverse("home")).content.decode()
    f.represent(parent, trainer(turnen, birth=minor(), first="Kim"))
    assert link in parent_client.get(reverse("home")).content.decode()


def test_navigation_check_is_bundled(turnen):
    template(turnen)
    parent = f.member(turnen, first="Petra", birth=adult())
    user = f.user_of(parent)
    f.represent(parent, trainer(turnen, birth=minor()))
    assert declarations.has_records(user)  # lädt die Person des Benutzers
    with CaptureQueriesContext(connection) as few:
        assert declarations.has_records(user)
    f.represent(parent, *[trainer(turnen, birth=minor(), first=f"K{n}") for n in range(5)])
    with CaptureQueriesContext(connection) as many:
        assert declarations.has_records(user)
    assert len(many) == len(few)
