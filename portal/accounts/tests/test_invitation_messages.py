"""Meldung nach dem Einladen: Ohne eingerichteten Mail-Versand ist „verschickt“ falsch."""

import pytest
from django.urls import reverse

from portal.accounts import services
from portal.accounts.tests.factories import make_user
from portal.club.services import MAIL_NOT_SENT_WARNING
from portal.people.models import Person, RoleKind

pytestmark = pytest.mark.django_db


def _admin(client):
    client.force_login(make_user("ada@example.org", RoleKind.CLUB_ADMIN))
    return client


def _person() -> Person:
    return Person.objects.create(first_name="Mia", last_name="Muster", email="mia@example.org")


def _text(response) -> str:
    return response.content.decode().replace("&quot;", '"')


def _invite(client):
    person = _person()
    return client.post(
        reverse("people:invite", args=[person.pk]), {"email": "mia@example.org", "action": "send"}, follow=True
    )


def _resend(client):
    invitation = services.invite(_person(), "mia@example.org", None, send=False)
    return client.post(reverse("resend_invitation", args=[invitation.pk]), follow=True)


def _reinvite(client):
    from portal.accounts.models import User

    person = _person()
    services.accept(services.invite(person, "mia@example.org", None, send=False), _request(client))
    user = User.objects.get(email="mia@example.org")
    return client.post(reverse("reinvite_user", args=[user.pk]), {"action": "send"}, follow=True)


def _request(client):
    from django.contrib.sessions.middleware import SessionMiddleware
    from django.http import HttpResponse
    from django.test import RequestFactory

    request = RequestFactory().post("/", HTTP_USER_AGENT="pytest")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    return request


@pytest.mark.parametrize("action", [_invite, _resend, _reinvite])
def test_warning_without_mail_setup(client, action) -> None:
    page = _text(action(_admin(client)))
    assert MAIL_NOT_SENT_WARNING in page
    assert "verschickt." not in page


@pytest.mark.parametrize("action", [_invite, _resend, _reinvite])
def test_success_with_mail_setup(client, settings, tmp_path, action) -> None:
    settings.TEST_MAIL_DIR = tmp_path
    page = _text(action(_admin(client)))
    assert MAIL_NOT_SENT_WARNING not in page
    assert "verschickt." in page
