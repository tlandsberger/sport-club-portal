"""„Daten“ in „Ich“ mit Reitern je Person der Familie (Spec 5.3) und Namen in der Familie."""

import re

import pytest
from django.urls import reverse

from portal.people import services
from portal.people.models import Person

pytestmark = pytest.mark.django_db


def tabs(text):
    """(Text, aktiv) der Reiter „Person wählen“ oder ``None`` ohne Reiter."""
    found = re.search(r'<nav[^>]*aria-label="Person wählen"[^>]*>(.*?)</nav>', text, re.S)
    if found is None:
        return None
    return [
        (label.strip(), "aria-current" in attrs)
        for attrs, label in re.findall(r"<a ([^>]*)>([^<]*)</a>", found.group(1))
    ]


def test_family_names():
    eva = Person(pk=1, first_name="Eva", last_name="Muster")
    mia = Person(pk=2, first_name="Mia", last_name="Muster")
    other = Person(pk=3, first_name="Mia", last_name="Anders")
    nameless = Person(pk=4, first_name="", last_name="")
    assert services.family_names([eva, mia]) == {1: "Eva", 2: "Mia"}
    assert services.family_names([eva, mia, other, nameless]) == {
        1: "Eva",
        2: "Mia Muster",
        3: "Mia Anders",
        4: "Person",
    }


def test_data_tabs_per_person(client_for, child):
    client = client_for("parent")
    url = reverse("people:my_data")
    text = client.get(url).text
    assert tabs(text) == [("Parent", True), ("Kim", False)]
    assert 'class="tabs tabs-box"' in text
    assert '<h2 class="card-title" id="h-person">Parent Muster</h2>' in text

    text = client.get(url, {"person": child.pk}).text
    assert tabs(text) == [("Parent", False), ("Kim", True)]
    assert '<h2 class="card-title" id="h-person">Kim Beispiel</h2>' in text
    assert f'name="person" value="{child.pk}"' in text
    assert 'id="kontakt"' in text

    # Einzelperson: keine Reiter; fremde Personen bleiben 404.
    single = client_for("athletics_member")
    assert tabs(single.get(url).text) is None
    assert single.get(url, {"person": child.pk}).status_code == 404
