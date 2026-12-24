"""Veranstaltungen externer Ausrichter: Felder „Ausrichter“ und „Link zur Veranstaltung“."""

from __future__ import annotations

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.core.models import AuditEntry
from portal.events import calendar
from portal.events.models import CalendarFeed, Event, GuestProfile

from .factories import client_of, event_of, member, occurrence, participation, trainer, user_of

pytestmark = pytest.mark.django_db

HOST = "SV Nachbarstadt"
LINK = "https://example.org/meisterschaft"


def external(department, title="Meisterschaft", host=HOST, host_url=LINK):
    event = event_of(department, title=title)
    event.host, event.host_url = host, host_url
    event.save()
    return event


def edit(client, event, **changes):
    url = reverse("event_edit", args=[event.pk])
    form = client.get(url).context["form"]
    data = {name: form[name].value() for name in form.fields}
    data = {name: value for name, value in data.items() if value not in (None, False)}
    return client.post(url, {**data, **changes})


def test_form_saves_host_and_link(client_for, turnen):
    event = event_of(turnen, title="Meisterschaft")
    response = edit(client_for("turnen_head"), event, host=HOST, host_url=LINK)
    assert response.status_code == 302
    event.refresh_from_db()
    assert (event.host, event.host_url, event.is_external) == (HOST, LINK, True)
    changes = AuditEntry.objects.get(action="event_update").changes
    assert "Ausrichter" in str(changes) and "Link zur Veranstaltung" in str(changes)


def test_create_form_offers_host_and_link(client_for, turnen):
    page = client_for("turnen_head").get(reverse("event_create", args=[turnen.pk])).content.decode()
    assert 'name="host"' in page and 'name="host_url"' in page
    assert "Leer, wenn ihr selbst ausrichtet." in page


def test_create_saves_host_and_link(client_for, turnen):
    data = {"title": "Meisterschaft", "target_mode": "recommended", "dates_mode": "later"}
    response = client_for("turnen_head").post(
        reverse("event_create", args=[turnen.pk]), {**data, "host": HOST, "host_url": LINK}
    )
    assert response.status_code == 302
    event = Event.objects.get(title="Meisterschaft")
    assert (event.host, event.host_url) == (HOST, LINK)


def test_invalid_link_rejected(client_for, turnen):
    event = event_of(turnen)
    response = edit(client_for("turnen_head"), event, host=HOST, host_url="kein-link")
    assert response.status_code == 200
    assert response.context["form"].errors.keys() == {"host_url"}
    event.refresh_from_db()
    assert (event.host, event.host_url) == ("", "")


def test_detail_pages_show_host(client_for, turnen):
    event = external(turnen)
    item = occurrence(event)
    client = client_for("turnen_head")
    for url in (reverse("event_detail", args=[event.pk]), reverse("occurrence_detail", args=[item.pk])):
        page = client.get(url).content.decode()
        assert "Ausrichter" in page and HOST in page
        assert f'href="{LINK}"' in page
        assert "Zur Veranstaltung" not in page


def test_host_without_link(client_for, turnen):
    item = occurrence(external(turnen, host_url=""))
    page = client_for("turnen_head").get(reverse("occurrence_detail", args=[item.pk])).content.decode()
    assert "Ausrichter" in page and HOST in page
    assert "Zur Veranstaltung" not in page


def test_link_without_host(client_for, turnen):
    event = external(turnen, host="")
    item = occurrence(event)
    client = client_for("turnen_head")
    for url in (reverse("event_detail", args=[event.pk]), reverse("occurrence_detail", args=[item.pk])):
        page = client.get(url).content.decode()
        assert "Zur Veranstaltung" in page and f'href="{LINK}"' in page
        assert "Ausrichter" not in page and ">extern<" not in page


def test_lists_mark_external(client_for, turnen):
    user = trainer(turnen)
    items = [occurrence(external(turnen)), occurrence(event_of(turnen, title="Training"))]
    for item in items:
        participation(item, user.person)
    day = timezone.localtime(items[0].starts_at).date().isoformat()
    client = client_of(user)
    pages = [
        client.get(reverse("agenda")),
        client.get(reverse("home")),
        client.get(reverse("day_plan"), {"tag": day}),
        client_for("turnen_head").get(reverse("event_list", args=[turnen.pk])),
    ]
    for response in pages:
        page = response.content.decode()
        assert "Meisterschaft" in page and "Training" in page
        assert page.count(">extern<") == 1


@pytest.mark.parametrize("cancelled", [False, True])
def test_feed_description_names_host(turnen, cancelled):
    person = member(turnen)
    item = occurrence(external(turnen))
    if cancelled:
        item.cancelled_at = timezone.now()
        item.save()
    participation(item, person)
    feed = CalendarFeed.objects.create(user=user_of(person), person=person)
    (entry,) = calendar.Calendar.from_ical(calendar.feed_ics(feed)).walk("VEVENT")
    text = str(entry["description"])
    assert f"Ausrichter: {HOST}" in text and LINK in text
    assert str(entry["summary"]).startswith("Abgesagt: ") is cancelled


def test_guest_ics_names_host_and_link(turnen):
    item = occurrence(external(turnen))
    guest = member(turnen)
    GuestProfile.objects.create(person=guest)
    (entry,) = calendar.Calendar.from_ical(calendar.guest_ics(guest, [item])).walk("VEVENT")
    text = str(entry["description"])
    assert f"Ausrichter: {HOST}" in text and LINK in text


def test_external_still_hidden_for_other_department(turnen, athletics):
    item = occurrence(external(athletics))
    client = client_of(user_of(member(turnen)))
    assert client.get(reverse("occurrence_detail", args=[item.pk])).status_code == 404
