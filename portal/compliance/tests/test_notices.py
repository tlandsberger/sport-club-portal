"""Erinnerungen und Sammelnachricht (Spec 5.6), Ablehnung eines Nachweises (sofort an die
Antwortberechtigten)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.club import branding
from portal.compliance import catalog, declarations, notices, proofs
from portal.compliance.models import Cycle, TemplateVersion
from portal.core import scheduler
from portal.events.tests import factories as f
from portal.notifications import services as notifications
from portal.notifications.models import SentNotification
from portal.people.models import RoleKind

from .test_declarations import adult, leader, minor, template, trainer
from .test_proofs import proof_template, user_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def at(hour=10, day=None):
    day = day or timezone.localdate()
    return timezone.make_aware(datetime(day.year, day.month, day.day, hour))


def next_monday():
    today = timezone.localdate()
    return today + timedelta(days=7 - today.weekday())


def rerun(now):
    """Lauf ohne den Merker „heute erledigt“ (wie nach einem Neustart): Jetzt schützen nur die Schlüssel."""
    cache.clear()
    notices.daily(now)


def keys(prefix="compliance-"):
    return sorted(SentNotification.objects.filter(key__startswith=prefix).values_list("key", flat=True))


def test_daily_window(turnen):
    template(turnen)
    user_of(trainer(turnen))
    notices.daily(at(8))
    notices.daily(at(20))
    assert keys() == []
    notices.daily(at(19))
    assert len(keys()) == 1


def test_daily_reminders_once(turnen, django_capture_on_commit_callbacks, mailoutbox):
    made = template(turnen)
    course = proof_template(turnen)
    person = trainer(turnen)
    user = user_of(person)
    child = trainer(turnen, birth=minor(), first="Kim")
    parent = f.user_of(f.member(turnen, first="Paula", birth=adult()))
    f.represent(parent.person, child)
    month = f"{timezone.localdate():%Y-%m}"

    with django_capture_on_commit_callbacks(execute=True):
        notices.daily(at())
    expected = sorted(
        f"compliance-open-{item.pk}-{who.pk}-{month}:{to.pk}"
        for item in (made, course)
        for who, to in ((person, user), (child, parent))
    )
    assert keys() == expected
    assert len(mailoutbox) == 4
    assert any("Kim" in message.body for message in mailoutbox)

    with CaptureQueriesContext(connection) as again:
        rerun(at(11))
    assert keys() == expected
    for n in range(3):
        user_of(trainer(turnen, first=f"N{n}"))
    rerun(at(12))
    with CaptureQueriesContext(connection) as more:
        rerun(at(13))
    assert len(more) == len(again)


def test_pending_and_valid_get_no_reminder(turnen):
    made = template(turnen)
    course = proof_template(turnen)
    person = trainer(turnen)
    declarations.give(person, made, user_of(person))
    proofs.submit(person, course, timezone.localdate(), None, user_of(person))
    notices.daily(at())
    assert keys() == []


def test_expiring_reminder_uses_lead_days(turnen):
    person = trainer(turnen)
    user_of(person)
    head = leader(turnen)
    soon = proof_template(turnen, "Bald", validity=1, reminder_days=40)
    later = proof_template(turnen, "Später", validity=12, reminder_days=40)
    record = proofs.record(person, soon, timezone.localdate(), None, head)
    proofs.record(person, later, timezone.localdate(), None, head)
    notices.daily(at())
    rerun(at(11))
    assert keys() == [f"compliance-expiring-{record.pk}-{record.valid_until}:{person.user.pk}"]


def test_new_content_version_reminds_once(turnen):
    made = template(turnen)
    person = trainer(turnen)
    user = user_of(person)
    declarations.give(person, made, user)
    version = catalog.add_version(made, "Neu", True, None)
    notices.daily(at())
    rerun(at(11))
    # Im selben Monat keine zweite Nachricht „fehlt“.
    assert keys() == [f"compliance-version-{version.pk}-{person.pk}:{user.pk}"]


def test_yearly_declaration_reminds_as_open(turnen):
    made = template(turnen, cycle=Cycle.YEARLY)
    person = trainer(turnen)
    user = user_of(person)
    declarations.give(person, made, user)
    day = date(timezone.localdate().year + 1, 1, 5)
    notices.daily(at(day=day))
    assert keys() == [f"compliance-open-{made.pk}-{person.pk}-{day:%Y-%m}:{user.pk}"]


def test_weekly_summary_monday_only(turnen, athletics, django_capture_on_commit_callbacks, mailoutbox):
    course = proof_template(turnen)
    person = trainer(turnen)
    other = trainer(turnen, first="Otto")
    proofs.submit(person, course, timezone.localdate(), None, user_of(person))
    assert other
    head = leader(turnen)
    leader(athletics)
    admin = trainer(turnen, first="Ada")
    f.role(admin, RoleKind.DEPARTMENT_ADMIN, turnen)
    user_of(admin)
    monday = next_monday()

    notices.weekly(at(8, monday))
    notices.weekly(at(10, monday + timedelta(days=1)))
    notices.weekly(at(20, monday))
    assert keys("compliance-weekly-") == []
    with django_capture_on_commit_callbacks(execute=True):
        notices.weekly(at(9, monday))
        notices.weekly(at(15, monday))
    year, week, _ = monday.isocalendar()
    assert keys("compliance-weekly-") == [f"compliance-weekly-{head.pk}-{year}-{week:02d}"]
    assert len(mailoutbox) == 1
    assert "Zu prüfen: 1. Fehlende Nachweise: 2." in mailoutbox[0].body
    assert reverse("compliance_review_start") in mailoutbox[0].body
    assert mailoutbox[0].subject.endswith(f"{branding.effective(None).name}: Nachweise: Stand der Woche")


def test_weekly_nothing_to_report(turnen):
    proof_template(turnen)
    leader(turnen)
    notices.weekly(at(10, next_monday()))
    assert keys() == []


def test_rejection_notifies_answerers(turnen, django_capture_on_commit_callbacks, mailoutbox):
    course = proof_template(turnen)
    child = trainer(turnen, birth=minor(), first="Kim")
    parent = f.user_of(f.member(turnen, first="Paula", birth=adult()))
    f.represent(parent.person, child)
    proof = proofs.submit(child, course, timezone.localdate(), None, parent)
    with django_capture_on_commit_callbacks(execute=True):
        proofs.reject(proof, leader(turnen), "Unleserlich-Geheim")
    assert keys() == [f"compliance-rejected-{proof.pk}:{parent.pk}"]
    sent = SentNotification.objects.get()
    assert sent.title == f"Nachweis von {child} abgelehnt: Erste-Hilfe-Kurs"
    assert len(mailoutbox) == 1
    assert "Bitte sieh dir die Rückmeldung unter „Meine Nachweise“ an." in mailoutbox[0].body
    assert "Geheim" not in mailoutbox[0].body


def test_jobs_registered():
    assert notices.daily in scheduler._periodic
    assert notices.weekly in scheduler._periodic


def test_weekly_without_pending_links_overview(turnen, django_capture_on_commit_callbacks, mailoutbox):
    proof_template(turnen)
    trainer(turnen)
    leader(turnen)
    with django_capture_on_commit_callbacks(execute=True):
        notices.weekly(at(10, next_monday()))
    assert reverse("compliance_overview_start") in mailoutbox[0].body
    assert reverse("compliance_review_start") not in mailoutbox[0].body


def age_sent(days):
    """Versandprotokoll altern lassen und wie nachts aufräumen."""
    SentNotification.objects.update(created_at=timezone.now() - timedelta(days=days))
    notifications.cleanup()


def age_version(version, days):
    TemplateVersion.objects.filter(pk=version.pk).update(created_at=timezone.now() - timedelta(days=days))


def test_expiring_not_repeated_after_cleanup(turnen):
    person = trainer(turnen)
    user_of(person)
    course = proof_template(turnen, "Bald", validity=1, reminder_days=60)
    proofs.record(person, course, timezone.localdate(), None, leader(turnen))
    notices.daily(at())
    before = keys()
    age_sent(60)
    rerun(at(11))
    assert keys() == before and len(before) == 1


def test_version_not_repeated_after_cleanup(turnen):
    made = template(turnen)
    person = trainer(turnen)
    user = user_of(person)
    declarations.give(person, made, user)
    version = catalog.add_version(made, "Neu", True, None)
    age_version(version, 59)
    notices.daily(at())
    assert keys() == [f"compliance-version-{version.pk}-{person.pk}:{user.pk}"]
    age_sent(59)
    later = timezone.localdate() + timedelta(days=2)
    notices.daily(at(day=later))
    assert keys("compliance-version-") == [f"compliance-version-{version.pk}-{person.pk}:{user.pk}"]


def test_old_version_reminds_only_monthly(turnen):
    made = template(turnen)
    person = trainer(turnen)
    user = user_of(person)
    declarations.give(person, made, user)
    age_version(catalog.add_version(made, "Neu", True, None), 61)
    notices.daily(at())
    assert keys() == [f"compliance-open-{made.pk}-{person.pk}-{timezone.localdate():%Y-%m}:{user.pk}"]


def test_yearly_answered_current_content_is_no_new_version(turnen):
    year = timezone.localdate().year
    made = template(turnen, cycle=Cycle.YEARLY)
    person = trainer(turnen)
    user = user_of(person)
    declarations.give(person, made, user, date(year - 1, 6, 1))
    version = catalog.add_version(made, "Neu", True, None)
    declarations.give(person, made, user)
    day = date(year + 1, 1, 5)
    TemplateVersion.objects.filter(pk=version.pk).update(created_at=at(day=day - timedelta(days=10)))
    notices.daily(at(day=day))
    assert keys() == [f"compliance-open-{made.pk}-{person.pk}-{day:%Y-%m}:{user.pk}"]


def test_daily_computes_only_once_per_day(turnen):
    template(turnen)
    user_of(trainer(turnen))
    notices.daily(at())
    for n in range(3):
        user_of(trainer(turnen, first=f"N{n}"))
    with CaptureQueriesContext(connection) as again:
        notices.daily(at(11))
    assert len(again) == 0 and len(keys()) == 1
    notices.daily(at(day=timezone.localdate() + timedelta(days=1)))
    assert len(keys()) == 4
