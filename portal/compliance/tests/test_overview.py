"""Übersicht für Leiter und Administratoren (Spec 5.6)."""

from __future__ import annotations

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.compliance import declarations, overview, proofs
from portal.compliance.models import Declaration
from portal.events.tests import factories as f
from portal.people.models import RoleKind

from .test_declarations import adult, leader, template, trainer
from .test_proofs import proof_template, user_of

pytestmark = pytest.mark.django_db

PAGE = "compliance_overview"


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def with_role(kind, department=None, first="Ada"):
    person = f.member(*([department] if department else []), first=first, birth=adult())
    f.role(person, kind, department)
    return user_of(person)


def url(department=None):
    return reverse(PAGE, args=[department.pk if department else "verein"])


def test_overview_rights_and_counts(turnen, athletics):
    declaration = template(turnen)
    course = proof_template(turnen)
    open_person = trainer(turnen, first="Otto")
    done = trainer(turnen, first="Dora")
    waiting = trainer(turnen, first="Wim")
    declarations.give(done, declaration, user_of(done))
    pending = proofs.submit(waiting, course, timezone.localdate(), None, user_of(waiting))

    head = leader(turnen)
    admin = with_role(RoleKind.DEPARTMENT_ADMIN, turnen)
    paper = reverse("compliance_declaration_paper", args=[declaration.pk, open_person.pk])
    record = reverse("compliance_proof", args=[course.pk, open_person.pk])
    check = reverse("compliance_proof_detail", args=[pending.pk])

    found = {row.template.pk: row for row in overview.rows(head, turnen)}
    counts = found[declaration.pk].counts
    assert (counts.open, counts.pending, counts.expiring, counts.valid, counts.rejected) == (2, 0, 0, 1, 0)
    counts = found[course.pk].counts
    assert (counts.open, counts.pending, counts.expiring, counts.valid, counts.rejected) == (2, 1, 0, 0, 0)

    content = f.client_of(head).get(url(turnen)).content.decode()
    origin = f"?bereich={turnen.pk}"
    for link in (f"{paper}{origin}&amp;next={url(turnen)}", record + origin, check + origin):
        assert f'href="{link}"' in content
    assert "Auf Papier erfassen" in content and "Nachweis erfassen" in content

    content = f.client_of(admin).get(url(turnen)).content.decode()
    assert "Otto" in content and "Dora" in content
    for link in (paper, record, check):
        assert f'href="{link}' not in content

    assert f.client_of(user_of(open_person)).get(url(turnen)).status_code == 403
    assert f.client_of(with_role(RoleKind.DEPARTMENT_HEAD, athletics)).get(url(turnen)).status_code == 404
    # Der Verein als Veranstalter: nur Vereinsleiter und -administratoren.
    assert f.client_of(head).get(url()).status_code == 404
    assert f.client_of(with_role(RoleKind.CLUB_ADMIN, first="Vik")).get(url()).status_code == 200


def test_overview_start_and_navigation(turnen):
    head = leader(turnen)
    client = f.client_of(head)
    response = client.get(reverse("compliance_overview_start"))
    assert response.url == url(turnen)
    content = client.get(url(turnen)).content.decode()
    assert re.search(rf'href="{url(turnen)}" class="menu-active"', content) and "Übersicht Nachweise" in content
    other = f.client_of(user_of(f.member(turnen, birth=adult())))
    assert other.get(reverse("compliance_overview_start")).status_code == 404


def test_overview_query_count(turnen):
    def page():
        with CaptureQueriesContext(connection) as queries:
            assert client.get(url(turnen)).status_code == 200
        return len(queries)

    head = leader(turnen)
    client = f.client_of(head)
    template(turnen)
    proof_template(turnen)
    trainer(turnen, first="T0")
    page()
    few = page()
    for n in range(1, 5):
        person = trainer(turnen, first=f"T{n}")
        made = proof_template(turnen, f"Kurs {n}")
        proofs.submit(person, made, timezone.localdate(), None, user_of(person))
        template(turnen, f"Regel {n}")
    assert page() == few


def test_department_overview_includes_club_templates(turnen, athletics):
    club = proof_template(name="Vereinskurs")
    inactive = proof_template(name="Altkurs")
    inactive.is_active = False
    inactive.save()
    mine = trainer(turnen, first="Otto")
    foreign = trainer(athletics, first="Fremd")
    head = leader(turnen)
    record = reverse("compliance_proof", args=[club.pk, mine.pk])

    found = {row.template.pk: row for row in overview.rows(head, turnen)}
    assert inactive.pk not in found
    assert [line.entry.person for line in found[club.pk].persons] == [mine]
    assert found[club.pk].counts.open == 1
    client = f.client_of(head)
    content = client.get(url(turnen)).content.decode()
    assert f'href="{record}?bereich={turnen.pk}"' in content and "Fremd" not in content
    assert reverse("compliance_proof", args=[club.pk, foreign.pk]) not in content
    assert client.get(record).status_code == 200

    admin = with_role(RoleKind.DEPARTMENT_ADMIN, turnen)
    content = f.client_of(admin).get(url(turnen)).content.decode()
    assert "Vereinskurs" in content and f'href="{record}' not in content


def test_paper_page_leads_back_to_overview(turnen):
    made = template(turnen)
    person = trainer(turnen)
    client = f.client_of(leader(turnen))
    paper = reverse("compliance_declaration_paper", args=[made.pk, person.pk])
    back = url(turnen)
    link = f"{paper}?next={back}"
    assert f'href="{paper}?bereich={turnen.pk}&amp;next={back}"' in client.get(back).content.decode()

    response = client.get(link)
    assert response.context["overview_url"] == back
    assert f'href="{back}"' in response.content.decode()
    posted = client.post(link, {"given_on": timezone.localdate().isoformat()})
    assert posted.url == link
    row = Declaration.objects.get()
    delete = reverse("compliance_declaration_delete", args=[row.pk])
    assert f'action="{delete}?next={back}"' in client.get(link).content.decode()
    assert client.post(f"{delete}?next={back}").url == f"{link}&loeschen={row.pk}"
    assert client.post(f"{delete}?next={back}", {"confirmed": "1"}).url == link

    for foreign in ("https://boese.example/", "//boese.example/nachweise/uebersicht/", "/vorlagen/"):
        response = client.get(paper, {"next": foreign})
        assert response.context["overview_url"] == ""
        assert "boese.example" not in response.content.decode()
