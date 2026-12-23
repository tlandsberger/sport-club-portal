"""Einwilligungen in der Übersicht für Leiter und Administratoren (Spec 5.4, 5.6)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.compliance import catalog, consents, overview
from portal.compliance.models import Audience
from portal.events.tests import factories as f
from portal.people.models import RoleKind

from .test_consents import consent, grown, guest, queries

pytestmark = pytest.mark.django_db


def url(department=None):
    return reverse("compliance_overview", args=[department.pk if department else "verein"])


def paper(made, person):
    return reverse("compliance_consent_paper", args=[made.pk, person.pk])


def row_of(user, department, made):
    return next(row for row in overview.rows(user, department) if row.template.pk == made.pk)


def numbers(row):
    return row.counts.granted, row.counts.declined, row.counts.open


def test_overview_consent_counts_and_rights(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    yes, yes_user = grown(turnen, "Jana")
    no, no_user = grown(turnen, "Nils")
    back, back_user = grown(turnen, "Wido")
    consents.answer(yes, made, True, yes_user, read_version=1)
    consents.answer(no, made, False, no_user, read_version=1)
    consents.answer(back, made, True, back_user, read_version=1)
    consents.answer(back, made, False, back_user, read_version=1)

    row = row_of(users["turnen_head"], turnen, made)
    total = len(row.persons)
    assert numbers(row) == (1, 2, total - 3)
    lines = {line.entry.person.pk: line for line in row.persons}
    assert (lines[yes.pk].label, lines[no.pk].label, lines[back.pk].label) == (
        "eingewilligt",
        "abgelehnt",
        "widerrufen",
    )
    assert lines[yes.pk].record.channel == "portal"
    assert all(line.may_record for line in row.persons)

    today = f"{timezone.localdate():%d.%m.%Y}"
    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        # Vereinsleitung ohne Amt in Turnen: im Verein mit Filter, der Rückweg behält ihn
        response = f.client_of(users[name]).get(url(turnen), follow=True)
        content = response.content.decode()
        back = url(turnen) if name.startswith("turnen") else f"{url()}%3Fabteilung%3D{turnen.pk}"
        origin = turnen.pk if name.startswith("turnen") else "verein"
        assert made.name in content and f"{today} im Portal" in content
        assert f'href="{paper(made, yes)}?bereich={origin}&amp;next={back}"' in content
    for name in ("trainer", "parent"):
        assert f.client_of(users[name]).get(url(turnen)).status_code in (403, 404)
    assert f.client_of(users["trainer"]).get(url(turnen)).status_code == 403


def test_overview_consent_reopened(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    person, user = grown(turnen, "Jana")
    consents.answer(person, made, True, user, read_version=1)
    catalog.add_version(made, "Neuer Zweck", True, None)
    row = row_of(users["turnen_head"], turnen, made)
    line = next(line for line in row.persons if line.entry.person.pk == person.pk)
    assert line.label == "offen" and line.record is not None and row.counts.granted == 0
    content = f.client_of(users["turnen_head"]).get(url(turnen)).content.decode()
    assert "gilt nicht mehr" in content


def test_club_consent_listed_once_per_person(users, turnen, athletics):
    """Person in zwei Abteilungen: eine Zeile je Übersicht, ein Stand; die Abteilung sieht nur ihre Personen."""
    made = consent(None, [Audience.DEPARTMENT_MEMBERS, Audience.TRAINERS, Audience.GUESTS])
    both = f.member(turnen, athletics, first="Zwei")
    f.role(both, RoleKind.TRAINER, turnen)
    f.role(both, RoleKind.GUEST, athletics)
    foreign = f.member(athletics, first="Fremd")
    visitor = guest(turnen, "Gast")

    for user, department in ((users["club_head"], None), (users["turnen_head"], turnen)):
        found = [line.entry.person.pk for line in row_of(user, department, made).persons]
        assert found.count(both.pk) == 1 and len(found) == len(set(found))
        assert visitor.pk in found
        assert (foreign.pk in found) is (department is None)
    row = row_of(users["turnen_admin"], turnen, made)
    assert sum(numbers(row)) == len(row.persons) and all(line.may_record for line in row.persons)
    content = f.client_of(users["turnen_admin"]).get(url(turnen)).content.decode()
    assert foreign.display_name not in content


def test_overview_query_count(users, turnen, athletics):
    head = users["turnen_head"]
    client = f.client_of(head)

    def page():
        return queries(lambda: client.get(url(turnen)))

    consent(turnen, [Audience.DEPARTMENT_MEMBERS, Audience.GUESTS], "A")
    club = consent(None, [Audience.DEPARTMENT_MEMBERS], "V")
    person, user = grown(turnen, "P0")
    consents.answer(person, club, True, user, read_version=1)
    page()
    few = page()
    for n in range(4):
        made = consent(turnen, [Audience.DEPARTMENT_MEMBERS, Audience.GUESTS], f"A{n}")
        other, other_user = grown(turnen, f"P{n + 1}")
        consents.answer(other, made, True, other_user, read_version=1)
        consents.record_paper(other, club, True, head, timezone.localdate() - timedelta(days=1))
        guest(athletics, f"G{n}")
    assert page() == few


# Nicht mehr abgefragt: die Leitung braucht weiter einen Weg zum Widerruf


def retired_of(user, department, made):
    found = [row for row in overview.rows(user, department) if row.template.pk == made.pk]
    return [line.entry.person.pk for row in found for line in row.retired]


def test_inactive_template_shows_only_standing_consents(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    yes, yes_user = grown(turnen, "Jana")
    no, no_user = grown(turnen, "Nils")
    consents.answer(yes, made, True, yes_user, read_version=1)
    consents.answer(no, made, False, no_user, read_version=1)
    unused = consent(turnen, [Audience.DEPARTMENT_MEMBERS], "Unbenutzt")
    for template in (made, unused):
        template.is_active = False
        template.save()

    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        assert retired_of(users[name], turnen, made) == [yes.pk]
    assert unused.pk not in {row.template.pk for row in overview.rows(users["turnen_head"], turnen)}
    row = row_of(users["turnen_head"], turnen, made)
    assert not row.persons and numbers(row) == (0, 0, 0)
    content = f.client_of(users["turnen_head"]).get(url(turnen)).content.decode()
    assert "Nicht mehr abgefragt" in content and "Unbenutzt" not in content
    assert (
        f'href="{paper(made, yes)}?bereich={turnen.pk}&amp;next={url(turnen)}"' in content
        and paper(made, no) not in content
    )
    assert f.client_of(users["turnen_head"]).get(paper(made, yes)).status_code == 200


def test_left_person_stays_visible_for_withdrawal(users, turnen, athletics):
    """Nach dem Austritt sieht nur, wer heute noch Bezug und Recht hat."""
    club = consent(None, [Audience.DEPARTMENT_MEMBERS], "Verein")
    own = consent(turnen, [Audience.DEPARTMENT_MEMBERS], "Turnfotos")
    person, user = grown(turnen, "Jana")
    for made in (club, own):
        consents.answer(person, made, True, user, read_version=1)
    today = timezone.localdate()
    person.department_memberships.update(left_on=today - timedelta(days=1))

    # Ohne Bezug: die Vereinsvorlage nur noch beim Verein, die Abteilungsvorlage bleibt bei der Abteilung.
    assert retired_of(users["turnen_head"], turnen, club) == []
    assert retired_of(users["club_head"], turnen, club) == []
    assert retired_of(users["club_head"], None, club) == [person.pk]
    assert retired_of(users["turnen_head"], turnen, own) == [person.pk]
    row = row_of(users["turnen_head"], turnen, own)
    assert person.pk not in {line.entry.person.pk for line in row.persons}
    assert row.counts.granted == 0 and row.retired[0].may_record

    # Mit heutigem Bezug (Gast der Abteilung) auch bei der Abteilung.
    f.role(person, RoleKind.GUEST, turnen)
    assert retired_of(users["turnen_head"], turnen, club) == [person.pk]
    consents.record_paper(person, club, False, users["turnen_head"], today)
    assert retired_of(users["turnen_head"], turnen, club) == []


def test_retired_query_count(users, turnen):
    client = f.client_of(users["turnen_head"])
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS], "A")
    club = consent(None, [Audience.DEPARTMENT_MEMBERS], "V")
    today = timezone.localdate()

    def leave(name):
        person, user = grown(turnen, name)
        consents.answer(person, made, True, user, read_version=1)
        consents.answer(person, club, True, user, read_version=1)
        person.department_memberships.update(left_on=today - timedelta(days=1))
        f.role(person, RoleKind.GUEST, turnen)

    def page():
        return queries(lambda: client.get(url(turnen)))

    leave("L0")
    page()
    few = page()
    for n in range(1, 5):
        leave(f"L{n}")
    assert len(retired_of(users["turnen_head"], turnen, club)) == 5
    assert page() == few
