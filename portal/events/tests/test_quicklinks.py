"""Schnellzugang per Code und QR-Code (Spec 6.12)."""

from datetime import date

import pytest
from django.contrib.messages import get_messages
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from portal.events import quicklinks
from portal.events.models import QuickLink

from .factories import (
    client_of,
    event_of,
    function_of,
    group,
    member,
    occurrence,
    participation,
    trainer,
    user_of,
)

pytestmark = pytest.mark.django_db

NOT_FOUND = "Code nicht gefunden."


def messages_of(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


def test_code_alphabet_length(turnen):
    assert quicklinks.ALPHABET == "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    event = event_of(turnen)
    own = occurrence(event)
    codes = [quicklinks.code_for(event), quicklinks.code_for(own)]
    for code in codes:
        assert len(code) == 6 and set(code) <= set(quicklinks.ALPHABET)
    assert codes[0] != codes[1]
    assert quicklinks.code_for(event) == codes[0] and quicklinks.code_for(own) == codes[1]
    assert QuickLink.objects.count() == 2


def test_code_collision_rolls_again(turnen, monkeypatch):
    first, second = event_of(turnen), event_of(turnen, title="Turnfest")
    drawn = iter(["AAAAAA", "AAAAAA", "BBBBBB"])
    monkeypatch.setattr(quicklinks, "new_code", lambda: next(drawn))
    assert quicklinks.code_for(first) == "AAAAAA"
    assert quicklinks.code_for(second) == "BBBBBB"


def test_exactly_one_target(turnen):
    event = event_of(turnen)
    for fields in ({}, {"event": event, "occurrence": occurrence(event)}):
        with pytest.raises(IntegrityError), transaction.atomic():
            QuickLink.objects.create(code="ABCDEF", **fields)


def test_normalize_case_spaces_dashes():
    assert quicklinks.normalize(" ab2 3-cd ") == "AB23CD"
    assert quicklinks.normalize("ab2–3cd") == "AB23CD"


def test_resolve_visible_targets(turnen):
    event = event_of(turnen)
    own = occurrence(event)
    user = user_of(member(turnen))
    code = quicklinks.code_for(own)
    assert quicklinks.resolve(user, f" {code[:3].lower()}-{code[3:]} ") == reverse("occurrence_detail", args=[own.pk])
    assert quicklinks.resolve(user, quicklinks.code_for(event)) == f"{reverse('agenda')}?veranstaltung={event.pk}"


def test_unknown_or_invisible_code_not_found(turnen, athletics):
    event = event_of(turnen)
    own = occurrence(event)
    stranger = user_of(member(athletics))
    client = client_of(stranger)
    codes = [quicklinks.code_for(own), quicklinks.code_for(event), "222222", "x", "ö" * 6]
    for code in codes:
        assert quicklinks.resolve(stranger, code) is None
        for url in (reverse("quick_link", args=[code]), f"{reverse('quick_code')}?code={code}"):
            response = client.get(url)
            assert response.status_code == 302 and response.url == reverse("agenda")
            assert messages_of(response)[-1] == NOT_FOUND


def test_login_required_then_redirect(turnen):
    own = occurrence(event_of(turnen))
    url = reverse("quick_link", args=[quicklinks.code_for(own)])
    response = Client().get(url)
    assert response.status_code == 302
    assert response.url == f"{reverse('account_login')}?next={url}"
    response = client_of(user_of(member(turnen))).get(url)
    assert response.status_code == 302 and response.url == reverse("occurrence_detail", args=[own.pk])


def test_agenda_form_and_event_target_opens_more(turnen):
    event = event_of(turnen)
    occurrence(event)
    client = client_of(user_of(member(turnen)))
    text = client.get(reverse("agenda")).text
    assert f'action="{reverse("quick_code")}"' in text and 'name="code"' in text
    response = client.get(f"{reverse('quick_code')}?code={quicklinks.code_for(event)}", follow=True)
    assert response.redirect_chain == [(f"{reverse('agenda')}?veranstaltung={event.pk}", 302)]
    assert client.get(reverse("quick_code")).url == reverse("agenda")


def test_more_is_open_for_event_filter(turnen):
    """Wer als Übungsleiter nicht zur Zielgruppe passt, sieht den Termin unter „Weitere Termine“."""
    event = event_of(turnen)
    group(event, min_age=90)
    occurrence(event)
    user = trainer(turnen)
    user.person.birth_date = date(2000, 1, 1)
    user.person.save()
    client = client_of(user)
    closed = client.get(reverse("agenda")).text
    assert "Weitere Termine (1)" in closed and 'shadow-sm" open>' not in closed
    opened = client.get(f"{reverse('agenda')}?veranstaltung={event.pk}").text
    assert 'shadow-sm" open>' in opened


def test_qr_contains_base_url(turnen, users, client_for, settings, monkeypatch):
    settings.BASE_URL = "https://portal.example.org"
    event = event_of(turnen)
    own = occurrence(event)
    contents = []
    make = quicklinks.segno.make

    def spy(content, **kwargs):
        contents.append(content)
        return make(content, **kwargs)

    monkeypatch.setattr(quicklinks.segno, "make", spy)
    client = client_for("turnen_head")
    for name, target in (("occurrence_qr", own), ("event_qr", event)):
        code = quicklinks.code_for(target)
        svg = client.get(reverse(name, args=[target.pk, "svg"]))
        assert svg.status_code == 200 and svg["Content-Type"] == "image/svg+xml"
        assert "Content-Disposition" not in svg
        assert b"<svg" in svg.content and b'"#000"' in svg.content and b'"#fff"' in svg.content
        assert contents[-1] == f"https://portal.example.org/q/{code}/"
        for kind, start in (("svg", b"<?xml"), ("png", b"\x89PNG")):
            download = client.get(reverse(name, args=[target.pk, kind]) + "?download=1")
            assert download["Content-Disposition"] == f'attachment; filename="qr-{code}.{kind}"'
            assert download.content.startswith(start)
        assert client.get(reverse(name, args=[target.pk, "gif"])).status_code == 404


def test_qr_views_rights(turnen, users, client_for):
    event = event_of(turnen)
    own = occurrence(event)
    occurrence_url = reverse("occurrence_qr", args=[own.pk, "svg"])
    event_url = reverse("event_qr", args=[event.pk, "svg"])
    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        assert client_for(name).get(occurrence_url).status_code == 200, name
        assert client_for(name).get(event_url).status_code == 200, name
    leader = user_of(member(turnen, first="Lou"))
    participation(own, leader.person, function=function_of(turnen))
    assert client_of(leader).get(occurrence_url).status_code == 200
    assert client_of(leader).get(event_url).status_code == 404
    plain = client_of(user_of(member(turnen)))
    assert plain.get(occurrence_url).status_code == 403
    assert plain.get(event_url).status_code == 404
    assert client_for("athletics_member").get(occurrence_url).status_code == 404
    assert client_for("athletics_member").get(event_url).status_code == 404
    assert Client().get(occurrence_url).status_code == 302
    assert Client().get(event_url).status_code == 302


def test_quick_link_shown_to_lead_only(turnen, users, client_for):
    event = event_of(turnen)
    own = occurrence(event)
    plain = client_of(user_of(member(turnen)))
    page = plain.get(reverse("occurrence_detail", args=[own.pk])).text
    assert "Schnellzugang" not in page
    assert not QuickLink.objects.exists()  # ohne Anzeige kein Code
    head = client_for("turnen_head")
    for url, target in (
        (reverse("occurrence_detail", args=[own.pk]), own),
        (reverse("event_detail", args=[event.pk]), event),
    ):
        text = head.get(url).text
        code = quicklinks.code_for(target)
        assert "Schnellzugang" in text and code in text and f"/q/{code}/" in text
