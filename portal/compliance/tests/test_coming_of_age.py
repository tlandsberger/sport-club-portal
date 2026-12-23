"""Hinweis „Prüfe deine Einwilligungen“ am 18. Geburtstag (Spec 5.4)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from django.utils import timezone

from portal.compliance import catalog, notices
from portal.compliance.models import Audience, Kind
from portal.core import scheduler
from portal.events.tests import factories as f
from portal.notifications.models import SentNotification

pytestmark = pytest.mark.django_db

TODAY = date(2027, 3, 10)


def consent(audiences=(Audience.CLUB_MEMBERS,), **data):
    values = {"kind": Kind.CONSENT, "name": "Fotos", "audience": list(audiences), "is_active": True} | data
    made = catalog.create_template(None, values, None)
    catalog.add_version(made, "Text", True, None)
    return made


def adult_today(first="Kira", birth=date(2009, 3, 10), user=True):
    person = f.member(first=first, birth=birth)
    return person, f.user_of(person) if user else None


def keys():
    return list(SentNotification.objects.values_list("key", flat=True))


def test_coming_of_age_notice_once(mailoutbox, django_capture_on_commit_callbacks):
    consent()
    person, user = adult_today()
    adult_today("Morgen", date(2009, 3, 11))
    adult_today("Lange her", date(2009, 3, 2))
    adult_today("Ohne", user=False)
    with django_capture_on_commit_callbacks(execute=True):
        notices.coming_of_age(TODAY)
        notices.coming_of_age(TODAY)
    assert keys() == [f"compliance-adult-{person.pk}-2027"]
    assert len(mailoutbox) == 1
    assert mailoutbox[0].to == [user.email]
    assert "Prüfe deine Einwilligungen" in mailoutbox[0].subject
    assert "/meine-daten/" in mailoutbox[0].body


@pytest.mark.parametrize(("born", "sent"), [(date(2009, 3, 3), True), (date(2009, 3, 2), False)])
def test_notice_is_caught_up_for_seven_days(born, sent):
    consent()
    adult_today(birth=born)
    notices.coming_of_age(TODAY)
    assert bool(keys()) is sent


def test_caught_up_over_new_year_only_once():
    """Der Schlüssel trägt das Jahr des Geburtstags, nicht das des Laufs."""
    consent()
    person, _ = adult_today(birth=date(2008, 12, 28))
    notices.coming_of_age(date(2026, 12, 28))
    notices.coming_of_age(date(2027, 1, 2))
    assert keys() == [f"compliance-adult-{person.pk}-2026"]


def test_born_on_leap_day_on_first_of_march():
    consent()
    person, _ = adult_today(birth=date(2008, 2, 29))
    notices.coming_of_age(date(2026, 2, 28))
    assert keys() == []
    notices.coming_of_age(date(2026, 3, 1))
    assert keys() == [f"compliance-adult-{person.pk}-2026"]


def test_no_notice_without_affecting_template():
    adult_today()
    consent(audiences=[Audience.GUESTS])
    consent(name="Alt", is_active=False)
    notices.coming_of_age(TODAY)
    assert keys() == []


def test_inactive_user_gets_no_notice():
    consent()
    _, user = adult_today()
    user.is_active = False
    user.save()
    notices.coming_of_age(TODAY)
    assert keys() == []


@pytest.mark.parametrize(("hour", "sent"), [(8, False), (9, True), (19, True), (20, False)])
def test_runs_only_during_the_day(monkeypatch, hour, sent):
    consent()
    adult_today()
    moment = timezone.make_aware(datetime(2027, 3, 10, hour, 0))
    monkeypatch.setattr(timezone, "now", lambda: moment)
    notices.coming_of_age()
    assert bool(keys()) is sent


def test_job_is_registered():
    assert notices.coming_of_age in scheduler._periodic
