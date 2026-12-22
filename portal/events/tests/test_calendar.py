"""Kalender-Abo (Spec 6.12): Inhalt, Zugang bei jedem Abruf, neuer Link, Hinweis und Auskunft."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from icalendar import Calendar

from portal.core.models import AuditEntry
from portal.events import calendar, services
from portal.events.models import CalendarFeed, CalendarHint, EventFavorite, ParticipationStatus
from portal.people.models import Representation

from .factories import client_of, event_of, function_of, member, occurrence, participation, represent, user_of

pytestmark = pytest.mark.django_db

CHILD_BIRTH = date(timezone.localdate().year - 10, 1, 1)


def url_of(feed: CalendarFeed) -> str:
    return reverse("calendar_feed", args=[feed.token])


def feed_of(user, person) -> CalendarFeed:
    return CalendarFeed.objects.get_or_create(user=user, person=person)[0]


def entries(content: bytes) -> dict[str, object]:
    found = Calendar.from_ical(content).walk("VEVENT")
    return {str(item["summary"]): item for item in found}


def family(department):
    parent = member(department, first="Pia")
    child = member(department, first="Kim", birth=CHILD_BIRTH)
    represent(parent, child)
    return user_of(parent), parent, child


def test_feeds_for_own_and_represented_persons(turnen):
    user, parent, child = family(turnen)
    feeds = calendar.feeds_for(user)
    assert [feed.person for feed in feeds] == [parent, child]
    assert len({feed.token for feed in feeds}) == 2 and all(len(feed.token) >= 40 for feed in feeds)
    assert [feed.token for feed in calendar.feeds_for(user)] == [feed.token for feed in feeds]


def test_feed_content_and_window_180_days(turnen):
    person = member(turnen, first="Kim")
    user = user_of(person)
    old = occurrence(event_of(turnen, title="Zu alt"), days=-181)
    past = occurrence(event_of(turnen, title="Früher"), days=-179)
    coming = occurrence(event_of(turnen, title="Training"), days=7)
    coming.note, coming.location = "Bitte Schuhe mitbringen", "Halle 1"
    coming.save()
    waiting = occurrence(event_of(turnen, title="Lehrgang"), days=8)
    helping = occurrence(event_of(turnen, title="Kindergruppe"), days=9)
    cancelled = occurrence(event_of(turnen, title="Lauf"), days=10)
    cancelled.cancelled_at, cancelled.cancel_reason = timezone.now(), "Sturm"
    cancelled.save()
    for item in (old, past, coming, cancelled):
        participation(item, person)
    participation(waiting, person, status=ParticipationStatus.WAITLIST)
    participation(helping, person, function=function_of(turnen, "Betreuer"))
    favorite = event_of(turnen, title="Sommerfest")
    occurrence(favorite, days=-3)
    maybe = occurrence(favorite, days=20)
    EventFavorite.objects.create(person=person, event=favorite)

    content = calendar.feed_ics(feed_of(user, person))
    found = entries(content)

    assert set(found) == {
        "Früher",
        "Training",
        "Lehrgang (Warteliste)",
        "Kindergruppe (Betreuer)",
        "Abgesagt: Lauf",
        "Sommerfest (unter Vorbehalt)",
    }
    training = found["Training"]
    assert str(training["uid"]) == f"termin-{coming.pk}-person-{person.pk}"
    assert str(training["location"]) == "Halle 1" and str(training["status"]) == "CONFIRMED"
    assert str(training["url"]).endswith(reverse("occurrence_detail", args=[coming.pk]))
    text = str(training["description"])
    assert "Bitte Schuhe mitbringen" in text and "Abmelden bis " in text
    assert "Abmelden bis" not in str(found["Kindergruppe (Betreuer)"].get("description", ""))
    assert "Abmelden bis" not in str(found["Früher"].get("description", ""))
    assert str(found["Abgesagt: Lauf"]["status"]) == "CANCELLED"
    assert "Sturm" in str(found["Abgesagt: Lauf"]["description"])
    tentative = found["Sommerfest (unter Vorbehalt)"]
    assert str(tentative["status"]) == "TENTATIVE" and str(tentative["transp"]) == "TRANSPARENT"
    assert str(tentative["uid"]) == f"termin-{maybe.pk}-person-{person.pk}"
    assert b"REFRESH-INTERVAL;VALUE=DURATION:PT1H" in content
    assert b"X-PUBLISHED-TTL:PT1H" in content


def test_cancelled_and_pending_participations_do_not_count(turnen):
    person = member(turnen)
    user = user_of(person)
    for days, status in ((3, ParticipationStatus.CANCELLED), (4, ParticipationStatus.PENDING)):
        participation(occurrence(event_of(turnen), days=days), person, status=status)
    assert entries(calendar.feed_ics(feed_of(user, person))) == {}


def test_favorite_only_where_person_sees_it(turnen, athletics):
    person = member(turnen)
    user = user_of(person)
    foreign = event_of(athletics, title="Fremd")
    occurrence(foreign)
    EventFavorite.objects.create(person=person, event=foreign)
    assert entries(calendar.feed_ics(feed_of(user, person))) == {}


def test_inactive_department_is_left_out(turnen):
    person = member(turnen)
    user = user_of(person)
    participation(occurrence(event_of(turnen)), person)
    turnen.is_active = False
    turnen.save()
    assert entries(calendar.feed_ics(feed_of(user, person))) == {}


def test_feed_no_other_persons(turnen):
    user, parent, child = family(turnen)
    other = member(turnen, first="Ottilie")
    leader = member(turnen, first="Theobald")
    item = occurrence(event_of(turnen))
    participation(item, parent)
    participation(item, child)
    participation(item, other, note="Geheim")
    participation(item, leader, function=function_of(turnen))
    content = calendar.feed_ics(feed_of(user, parent)).decode()
    for text in ("Ottilie", "Theobald", "Kim", "Geheim", "ATTENDEE", "ORGANIZER"):
        assert text not in content


def test_feed_view_without_login(turnen):
    person = member(turnen)
    feed = feed_of(user_of(person), person)
    participation(occurrence(event_of(turnen)), person)
    response = Client().get(url_of(feed))
    assert response.status_code == 200
    assert response["Content-Type"] == "text/calendar; charset=utf-8"
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    assert response["Cache-Control"] == "private"
    assert b"BEGIN:VEVENT" in response.content
    assert Client().get(reverse("calendar_feed", args=["x" * 43])).status_code == 404
    assert Client().post(url_of(feed)).status_code == 405


@pytest.mark.parametrize("ending", ["unlinked", "adult", "user_inactive"])
def test_feed_404_after_representation_ends_or_user_inactive(turnen, ending):
    user, _parent, child = family(turnen)
    feed = feed_of(user, child)
    assert Client().get(url_of(feed)).status_code == 200
    if ending == "unlinked":
        Representation.objects.all().delete()
    elif ending == "adult":
        child.birth_date = date(timezone.localdate().year - 19, 1, 1)
        child.save()
    else:
        user.is_active = False
        user.save()
    assert Client().get(url_of(feed)).status_code == 404


def test_adult_represented_person_gets_no_feed(turnen):
    user, parent, child = family(turnen)
    child.birth_date = date(timezone.localdate().year - 19, 1, 1)
    child.save()
    assert [feed.person for feed in calendar.feeds_for(user)] == [parent]


def test_renew_keeps_other_user_feed(turnen):
    user, parent, child = family(turnen)
    second = member(turnen, first="Paul")
    represent(second, child)
    other = feed_of(user_of(second), child)
    mine, own = feed_of(user, child), feed_of(user, parent)
    old, other_token, own_token = mine.token, other.token, own.token
    response = client_of(user).post(reverse("calendar_renew", args=[mine.pk]), {"confirmed": "1"})
    assert response.status_code == 302
    mine.refresh_from_db()
    other.refresh_from_db()
    own.refresh_from_db()
    assert mine.token != old and other.token == other_token and own.token == own_token
    assert Client().get(reverse("calendar_feed", args=[old])).status_code == 404
    assert Client().get(url_of(mine)).status_code == 200
    entry = AuditEntry.objects.get(action="calendar_feed_renew")
    assert entry.person_id == child.pk and entry.user_id == user.pk and entry.actor == user
    assert old not in entry.summary and mine.token not in entry.summary


def test_renew_needs_confirmation_post_and_own_feed(turnen):
    user, parent, _child = family(turnen)
    feed = feed_of(user, parent)
    token = feed.token
    url = reverse("calendar_renew", args=[feed.pk])
    client = client_of(user)
    assert client.get(url).status_code == 405
    asked = client.post(url, follow=True)
    assert f'id="neu-{feed.pk}" class="modal"' in asked.text and " open>" in asked.text
    stranger = client_of(user_of(member(turnen)))
    assert stranger.post(url, {"confirmed": "1"}).status_code == 404
    feed.refresh_from_db()
    assert feed.token == token


def test_last_fetched_written_hourly(turnen):
    person = member(turnen)
    feed = feed_of(user_of(person), person)
    Client().get(url_of(feed))
    feed.refresh_from_db()
    assert feed.last_fetched_at is not None
    recent = timezone.now() - timedelta(minutes=30)
    CalendarFeed.objects.update(last_fetched_at=recent)
    Client().get(url_of(feed))
    feed.refresh_from_db()
    assert feed.last_fetched_at == recent
    CalendarFeed.objects.update(last_fetched_at=timezone.now() - timedelta(minutes=61))
    Client().get(url_of(feed))
    feed.refresh_from_db()
    assert feed.last_fetched_at > recent
    assert not AuditEntry.objects.exists()


def test_subscribe_page(turnen, settings):
    settings.BASE_URL = "https://portal.example.org"
    user, parent, child = family(turnen)
    client = client_of(user)
    response = client.get(reverse("calendar_subscribe"))
    text = response.text
    for person in (parent, child):
        feed = CalendarFeed.objects.get(user=user, person=person)
        assert f"webcal://portal.example.org{url_of(feed)}" in text
        assert f'value="https://portal.example.org{url_of(feed)}"' in text
    assert "btn btn-outline join-item" in text
    assert "no-cache" in response["Cache-Control"]
    assert Client().get(reverse("calendar_subscribe")).status_code == 302
    assert f'href="{reverse("calendar_subscribe")}"' in client.get(reverse("agenda")).text


def test_hint_dismiss(turnen):
    person = member(turnen)
    user = user_of(person)
    client = client_of(user)
    dismiss = reverse("calendar_hint_dismiss")
    assert "Nicht mehr anzeigen" in client.get(reverse("agenda")).text
    assert client.get(dismiss).status_code == 405
    assert client.post(dismiss).url == reverse("agenda")
    client.post(dismiss)
    assert "Nicht mehr anzeigen" not in client.get(reverse("agenda")).text
    assert CalendarHint.objects.filter(user=user).count() == 1


def test_hint_gone_after_first_fetch_and_stays_gone(turnen):
    person = member(turnen)
    user = user_of(person)
    feed = feed_of(user, person)
    assert calendar.show_hint(user)
    Client().get(url_of(feed))
    assert not calendar.show_hint(user)
    calendar.renew(feed, user)
    assert not calendar.show_hint(user)


def test_export_person_contains_feeds_without_token(turnen):
    user, parent, child = family(turnen)
    feed = feed_of(user, child)
    CalendarFeed.objects.update(last_fetched_at=timezone.now())
    [entry] = services.export_person(child)["Kalender-Abos"]
    assert set(entry) == {"Für", "Erzeugt am", "Zuletzt abgerufen"}
    assert entry["Für"] == str(child) and entry["Zuletzt abgerufen"]
    assert feed.token not in str(services.export_person(child))
    assert [item["Für"] for item in services.export_person(parent)["Kalender-Abos"]] == [str(child)]
    assert services.export_person(member(turnen))["Kalender-Abos"] == []


def test_admin_hides_token(turnen, client):
    from portal.accounts.tests.factories import make_user
    from portal.people.models import RoleKind

    client.force_login(make_user("technik@example.org", RoleKind.CLUB_ADMIN))
    person = member(turnen)
    feed = feed_of(user_of(person), person)
    for name, args in (("changelist", []), ("change", [feed.pk])):
        response = client.get(reverse(f"admin:events_calendarfeed_{name}", args=args))
        assert response.status_code == 200 and feed.token not in response.text
    assert f"{feed.token[:4]}…" in response.text
    assert client.get(reverse("admin:events_calendarfeed_add")).status_code == 403
