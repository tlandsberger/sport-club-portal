"""Nachweise prüfen je Bereich: Prüfliste unter dem Segment des Bereichs, alte Adresse leitet weiter, Prüfseiten im
Bereich des Veranstalters (Spec 5.2, 5.4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.urls import reverse

from portal.events.tests import factories as f
from portal.people.models import RoleKind

from .test_declarations import trainer
from .test_proofs import proof_template
from .test_review import submitted, with_role

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


@pytest.fixture
def pending(turnen, athletics):
    """Eingereichte Nachweise: Vorlage von Turnen, von Leichtathletik und des Vereins (Übungsleiter in Turnen)."""
    turnen_trainer = trainer(turnen, first="Theo")
    return {
        "turnen": submitted(turnen_trainer, proof_template(turnen, "Turnkurs")),
        "athletics": submitted(trainer(athletics, first="Ali"), proof_template(athletics, "Laufkurs")),
        "club": submitted(turnen_trainer, proof_template(None, "Erste Hilfe")),
    }


def detail(proof) -> str:
    return reverse("compliance_proof_detail", args=[proof.pk])


def test_old_urls_redirect(turnen, pending):
    head = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    assert reverse("compliance_review_start") == "/nachweise/pruefen/"
    assert head.get("/nachweise/pruefen/").url == reverse("compliance_review", args=[turnen.pk])
    club = f.client_of(with_role(RoleKind.CLUB_HEAD, first="Vera"))
    assert club.get("/nachweise/pruefen/").url == reverse("compliance_review", args=["verein"])
    # Ohne Prüfrecht wie bisher
    admin = f.client_of(with_role(RoleKind.CLUB_ADMIN, first="Ada"))
    assert admin.get("/nachweise/pruefen/").status_code == 404


def test_department_scope_shows_department_only(turnen, athletics, pending):
    user = with_role(RoleKind.CLUB_HEAD, first="Vera")
    f.role(user.person, RoleKind.DEPARTMENT_HEAD, turnen)
    client = f.client_of(user)
    page = client.get(reverse("compliance_review", args=[turnen.pk]))
    assert page.context["current_area"].department == turnen
    text = page.content.decode()
    # Vorlagen der Abteilung und Vereinsvorlagen ihrer Übungsleiter
    assert detail(pending["turnen"]) in text and detail(pending["club"]) in text
    assert detail(pending["athletics"]) not in text
    assert f"{detail(pending['turnen'])}?bereich={turnen.pk}" in text
    club = client.get(reverse("compliance_review", args=["verein"]))
    assert club.context["current_area"].kind == "club"
    assert all(detail(proof) in club.content.decode() for proof in pending.values())
    # Ohne Recht auf den Bereich: 404
    head = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen, first="Hans"))
    assert head.get(reverse("compliance_review", args=[athletics.pk])).status_code == 404
    assert head.get(reverse("compliance_review", args=["verein"])).status_code == 404


def test_club_manager_redirected_to_club_filter(turnen, pending):
    client = f.client_of(with_role(RoleKind.CLUB_HEAD, first="Vera"))
    response = client.get(reverse("compliance_review", args=[turnen.pk]))
    assert response.url == reverse("compliance_review", args=["verein"]) + f"?abteilung={turnen.pk}"
    page = client.get(response.url)
    assert page.context["current_area"].kind == "club"
    text = page.content.decode()
    assert detail(pending["turnen"]) in text and detail(pending["athletics"]) not in text


def test_club_proof_reviewed_in_department_area(turnen, pending):
    """Abteilungsleiter prüfen Nachweise zu Vereinsvorlagen ihrer Übungsleiter im Bereich ihrer Abteilung."""
    client = f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, turnen))
    page = client.get(detail(pending["club"]))
    assert page.context["current_area"].department == turnen
    assert f'href="{reverse("compliance_review", args=[turnen.pk])}"' in page.content.decode()
    response = client.post(reverse("compliance_proof_accept", args=[pending["club"].pk]))
    assert response.url == reverse("compliance_review", args=[turnen.pk])


def test_template_page_with_foreign_origin_moves_to_its_area(turnen, athletics):
    """Vorlage mit festem Veranstalter (``strict``): Herkunft aus einer fremden Abteilung führt in den Bereich der
    Vorlage."""
    from .test_proofs import proof_template as make

    made = make(turnen, "Turnkurs")
    user = with_role(RoleKind.DEPARTMENT_HEAD, turnen)
    f.role(user.person, RoleKind.DEPARTMENT_HEAD, athletics)
    client = f.client_of(user)
    url = reverse("compliance_template", args=[made.pk])
    assert client.get(url, {"bereich": athletics.pk}).url == f"{url}?bereich={turnen.pk}"
    page = client.get(url, {"bereich": turnen.pk})
    assert page.status_code == 200 and page.context["current_area"].department == turnen
