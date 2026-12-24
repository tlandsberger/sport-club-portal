"""Bereich „Verein“ mit allen Abteilungen (Spec 5.4): Personen, Veranstaltungen, Abrechnungen, Übersicht und Prüfliste
der Nachweise zeigen den Verein und alle Abteilungen mit Filter „Abteilung“ und Etikett je Zeile; Seiten je
Veranstalter wählen ihn über denselben Filter statt eines Wechslers; „Neu anlegen“ gilt für den Verein."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.billing.models import Claim
from portal.club.models import Department
from portal.compliance.tests.test_declarations import adult, trainer
from portal.compliance.tests.test_proofs import proof_template
from portal.compliance.tests.test_review import submitted
from portal.events.tests import factories as f
from portal.events.tests.test_events import create
from portal.people.models import RoleKind

pytestmark = pytest.mark.django_db

MONTH = date(2026, 1, 1)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


@pytest.fixture(autouse=True)
def _compliance_registrations():
    """Prüfungen und Stände der Antworten wie in den Tests von ``compliance`` je Test zurücksetzen."""
    from portal.compliance import catalog, status

    saved_usage, saved_answers = catalog.snapshot_usage(), status.snapshot_answers()
    yield
    catalog.restore_usage(saved_usage)
    status.restore_answers(saved_answers)


def organizer_data(department: Department | None, label: str) -> None:
    """Je Veranstalter eine Veranstaltung, eine Abrechnung, eine Vorlage mit eingereichtem Nachweis."""
    if department is None:
        person = f.member(first=f"Pia{label}", birth=adult())
        f.role(person, RoleKind.TRAINER, None)
    else:
        person = trainer(department, first=f"Pia{label}")
    create(department, title=f"Veranstaltung {label}")
    Claim.objects.create(person=person, department=department, month=MONTH, submitted_at=timezone.now())
    submitted(person, proof_template(department, f"Kurs {label}"))


@pytest.fixture
def data(users, turnen, athletics):
    organizer_data(None, "Verein")
    organizer_data(turnen, "Turnen")
    organizer_data(athletics, "Leichtathletik")


LISTS = ("people:list", "event_list", "billing_claims", "compliance_overview", "compliance_review")
PER_ORGANIZER = ("billing_rates", "compliance_templates", "event_types", "closure_list", "target_group_templates")
CONFIGURE = ("event_types", "target_group_templates")


def marker(name: str, label: str) -> str:
    """Erkennungstext eines Eintrags des Veranstalters ``label`` auf der Liste ``name``."""
    return {
        "people:list": f"Pia{label}",
        "event_list": f"Veranstaltung {label}",
        "billing_claims": f"Pia{label}",
        "compliance_overview": f"Kurs {label}",
        "compliance_review": f"Kurs {label}",
    }[name]


def labels(html: str) -> list[str]:
    return re.findall(r'<span class="badge badge-ghost[^"]*"[^>]*>(Verein|Turnen|Leichtathletik)</span>', html)


def options(html: str) -> list[str]:
    select = html.split('name="abteilung"', 1)[1].split("</select>", 1)[0]
    return re.findall(r"<option[^>]*>([^<]+)</option>", select)


def test_club_lists_include_departments(data, client_for):
    client = client_for("club_head")
    for name in LISTS:
        html = client.get(reverse(name, args=["verein"])).content.decode()
        if name == "billing_claims":  # Monate je Veranstalter, die Personen stehen in der Prüfansicht
            assert html.count("Januar 2026</a>") == 3, name
        else:
            for label in ("Verein", "Turnen", "Leichtathletik"):
                assert marker(name, label) in html, (name, label)
        assert {"Verein", "Turnen", "Leichtathletik"} <= set(labels(html)), name
        assert options(html) == ["Alle", "Verein", "Turnen", "Leichtathletik"], name
        assert 'aria-label="Veranstalter wählen"' not in html
    # Seiten je Veranstalter: derselbe Filter ohne „Alle“, ohne Wechsler
    admin = client_for("club_admin")
    for name in PER_ORGANIZER:
        user = admin if name in CONFIGURE else client
        html = user.get(reverse(name, args=["verein"])).content.decode()
        assert options(html) == ["Verein", "Turnen", "Leichtathletik"], name
        assert 'aria-label="Veranstalter wählen"' not in html, name
    # Im Abteilungsbereich kein Filter
    turnen = Department.objects.get(name="Turnen")
    for name in ("event_list", "billing_claims", "compliance_overview", "billing_rates"):
        head = client_for("turnen_head").get(reverse(name, args=[turnen.pk])).content.decode()
        assert 'name="abteilung"' not in head, name


def test_club_filter_by_department(data, turnen, athletics, client_for):
    client = client_for("club_head")
    for name in LISTS:
        url = reverse(name, args=["verein"])
        html = client.get(url, {"abteilung": turnen.pk}).content.decode()
        if name == "billing_claims":
            assert html.count("Januar 2026</a>") == 1 and f"?abteilung={turnen.pk}" in html, name
        else:
            assert marker(name, "Turnen") in html, name
            assert marker(name, "Leichtathletik") not in html, name
            if name not in ("people:list", "compliance_overview"):
                assert marker(name, "Verein") not in html, name
        if name in ("people:list", "compliance_overview"):
            # Personen mit Bezug zu Turnen (auch Vertreter ohne Abteilung); Vereinsvorlagen wie im Bereich Turnen (R8)
            assert "Turnen" in labels(html) and "Leichtathletik" not in labels(html), name
        else:
            assert set(labels(html)) == {"Turnen"}, name
        assert re.search(rf'<option value="{turnen.pk}" selected', html), name
        club = client.get(url, {"abteilung": "verein"}).content.decode()
        assert set(labels(club)) == {"Verein"}, name
        assert re.search(r'<option value="verein" selected', club), name
        if name != "billing_claims":
            assert marker(name, "Verein") in club and marker(name, "Turnen") not in club, name
    # Seite je Veranstalter: die gewählte Abteilung ist ausgewählt
    rates = client.get(reverse("billing_rates", args=["verein"]), {"abteilung": athletics.pk}).content.decode()
    assert re.search(rf'<option value="{athletics.pk}" selected', rates)
    # Deaktivierte Abteilungen nur für die Vereinsleitung und gekennzeichnet, wo die Seite sie zeigt
    athletics.is_active = False
    athletics.save()
    claims = client.get(reverse("billing_claims", args=["verein"])).content.decode()
    assert "Leichtathletik (deaktiviert)" in options(claims)
    events = client.get(reverse("event_list", args=["verein"])).content.decode()
    assert options(events) == ["Alle", "Verein", "Turnen"]


def test_club_list_query_count(data, client_for):
    client = client_for("club_head")

    def counts() -> dict[str, int]:
        found = {}
        for name in LISTS:
            url = reverse(name, args=["verein"])
            client.get(url)
            with CaptureQueriesContext(connection) as queries:
                assert client.get(url).status_code == 200
            found[name] = len(queries)
        return found

    before = counts()
    for index in (3, 4):
        organizer_data(Department.objects.create(name=f"Abteilung {index}", position=index), f"A{index}")
    assert counts() == before


def test_new_in_club_defaults_to_club(data, turnen, client_for):
    client = client_for("club_head")
    page = client.get(reverse("event_create", args=["verein"]))
    assert page.context["current_area"].kind == "club"
    assert page.context["form"]["organizer"].initial == "verein"
    filtered = client.get(reverse("event_create", args=["verein"]), {"abteilung": turnen.pk})
    assert filtered.context["form"]["organizer"].initial == str(turnen.pk)
    # Die Liste gibt den Filter an „Anlegen“ weiter
    create_url = reverse("event_create", args=["verein"])
    listed = client.get(reverse("event_list", args=["verein"]), {"abteilung": turnen.pk}).content.decode()
    assert f'href="{create_url}?abteilung={turnen.pk}"' in listed
    for query in ({}, {"abteilung": "verein"}):
        assert f'href="{create_url}"' in client.get(reverse("event_list", args=["verein"]), query).content.decode()
    # Personen legt nur der Verein an; Vorlagen ohne Filter für den Verein
    people = client.get(reverse("people:list", args=["verein"])).content.decode()
    assert f'href="{reverse("people:create")}"' in people
    templates = client.get(reverse("compliance_templates", args=["verein"])).content.decode()
    assert f'href="{reverse("compliance_template_new", args=["verein"])}"' in templates


def test_club_filter_department_includes_club_templates_of_its_persons(data, turnen, client_for):
    """Ruling R8: Mit Filter auf eine Abteilung zeigen Übersicht und Prüfliste dasselbe wie der Abteilungsbereich, also
    auch Vereinsvorlagen für ihre Personen (Etikett „Verein“); Filter „Verein“ nur Vereinsvorlagen."""
    from portal.compliance.models import Template
    from portal.people.models import Person

    club_template = Template.objects.get(name="Kurs Verein")
    proof = submitted(Person.objects.get(first_name="PiaTurnen"), club_template)
    detail = reverse("compliance_proof_detail", args=[proof.pk])
    client = client_for("club_head")
    review = client.get(reverse("compliance_review", args=["verein"]), {"abteilung": turnen.pk}).content.decode()
    assert detail in review and "Kurs Turnen" in review and "Kurs Leichtathletik" not in review
    assert set(labels(review)) == {"Turnen", "Verein"}
    overview = client.get(reverse("compliance_overview", args=["verein"]), {"abteilung": turnen.pk}).content.decode()
    assert "Kurs Verein" in overview and "Kurs Turnen" in overview and "Kurs Leichtathletik" not in overview
    assert set(labels(overview)) == {"Turnen", "Verein"}
    club = client.get(reverse("compliance_review", args=["verein"]), {"abteilung": "verein"}).content.decode()
    assert detail in club and "Kurs Turnen" not in club


def test_deactivated_department_labelled_in_club_claims(data, athletics, client_for):
    """Abrechnungen im Verein: Monate einer deaktivierten Abteilung tragen wie im Filter „(deaktiviert)“."""
    athletics.is_active = False
    athletics.save()
    html = client_for("club_head").get(reverse("billing_claims", args=["verein"])).content.decode()
    assert re.search(r'<span class="badge badge-ghost[^"]*">Leichtathletik \(deaktiviert\)</span>', html)
    assert "Turnen" in labels(html) and "Turnen (deaktiviert)" not in html


def test_club_tabs_named_settings(users, client_for):
    """Reiter unter „Verein“ heißen „Einstellungen des Vereins“ (kein Sammelbegriff „Bereiche“ in der Oberfläche)."""
    html = client_for("club_admin").get(reverse("club_departments")).content.decode()
    assert 'aria-label="Einstellungen des Vereins"' in html and "Bereiche des Vereins" not in html
