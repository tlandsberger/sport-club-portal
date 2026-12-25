"""Demo-Daten der Mitgliedschaft (``manage.py seed_demo``)."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command

from portal.accounts.models import User
from portal.core import areas
from portal.membership import mandates, services, tariffs, todo
from portal.membership.models import (
    Mandate,
    MembershipRequest,
    NoticeRule,
    RequestStatus,
    Resignation,
    Tariff,
    TariffAssignment,
)
from portal.notifications.models import SentNotification
from portal.people.models import ClubMembership, Person

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture(autouse=True)
def mail_ready(db):
    """Mail-Versand eingerichtet (Voraussetzung für „Mitgliedsanträge annehmen“ in den Demodaten); verschickt wird in
    den Tests weiter in den Speicher."""
    from portal.club.models import MailSettings

    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "verein@example.org"
    cfg.save()


def seed() -> None:
    call_command("seed_demo", force=True, stdout=StringIO())


def test_demo_data(mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        seed()

    assert services.accepting()
    assert set(Tariff.objects.values_list("department__name", flat=True)) == {None, "Leichtathletik", "Turnen"}
    assert NoticeRule.objects.count() == 2
    assert tariffs.review() == []
    assert TariffAssignment.objects.filter(person__first_name="Emil", tariff__name="Kinder und Jugendliche").exists()
    for mandate in Mandate.objects.all():
        assert mandate.bank()[1].startswith("DE")
    assert not mandates.active_of(Person.objects.get(first_name="Mia"))

    open_requests = MembershipRequest.objects.filter(status=RequestStatus.SUBMITTED)
    requests = open_requests.order_by("applicant__first_name")
    assert [r.display_name for r in requests] == ["Hanna Hartmann", "Lotta Meyer"]
    assert {r.status for r in requests} == {RequestStatus.SUBMITTED}
    assert requests[1].guardian["first_name"] == "Petra"

    resigned = Resignation.objects.get()
    assert resigned.person.first_name == "Karl" and resigned.acknowledged_at
    assert ClubMembership.objects.get(person=resigned.person).left_on == resigned.left_on
    assert Mandate.objects.get(person=resigned.person).ended_on == resigned.left_on

    assert not SentNotification.objects.filter(kind="membership").exists()
    assert not [mail for mail in mailoutbox if "Mitglied" in mail.subject or "Austritt" in mail.subject]


def test_demo_leaves_only_the_open_requests_to_do_for_the_club_head():
    seed()
    viewer = areas.Viewer(User.objects.get(email="vera.vogt@musterstadt.example"))
    assert [item.text for item in todo.requests(viewer)] == ["2 Mitgliedsanträge entscheiden"]
    for source in (todo.resignations, todo.tariff_review, todo.new_bank_accounts):
        assert not list(source(viewer))


def test_demo_has_a_second_page_of_rejected_requests(mailoutbox):
    seed()
    rejected = MembershipRequest.objects.filter(status=RequestStatus.REJECTED)
    assert rejected.count() == 51
    assert len({found.display_name for found in rejected}) == 51
    assert not rejected.filter(person__isnull=False).exists() and not rejected.filter(submitted_by__isnull=False)
    assert all(found.email.endswith("@example.org") and found.decided_by is None for found in rejected)
    assert not {found.email for found in rejected} & set(Person.objects.values_list("email", flat=True))
    assert Resignation.objects.count() == 1
    assert not [mail for mail in mailoutbox if mail.to[0].endswith("@example.org")]


def test_second_run_changes_nothing():
    seed()
    seed()
    assert MembershipRequest.objects.count() == 53
    assert Tariff.objects.count() == 5
