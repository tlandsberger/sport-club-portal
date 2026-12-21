from datetime import timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from portal.accounts import services
from portal.accounts.adapter import PortalAccountAdapter
from portal.accounts.models import Invitation, User
from portal.accounts.permissions import rights_required
from portal.accounts.tests.factories import make_user
from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind
from portal.people.rights import is_club_admin, is_club_head

pytestmark = pytest.mark.django_db


def new_person(first_name: str = "", last_name: str = "") -> Person:
    return Person.objects.create(first_name=first_name, last_name=last_name)


class TestRoles:
    def test_club_admin_role_grants_technical_admin(self) -> None:
        user = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        assert user.is_staff and user.is_superuser

    def test_inactive_users_have_no_club_roles(self, rf) -> None:
        user = make_user("tom@example.org", RoleKind.CLUB_HEAD)
        assert is_club_head(user)
        assert not is_club_admin(user)
        user.is_active = False
        assert not is_club_head(user)

    def test_rights_required(self, rf) -> None:
        from django.contrib.auth.models import AnonymousUser
        from django.core.exceptions import PermissionDenied
        from django.http import HttpResponse

        view = rights_required(is_club_head)(lambda request: HttpResponse("ok"))
        request = rf.get("/")
        request.user = AnonymousUser()
        assert view(request).status_code == 302
        request.user = make_user("tom@example.org", RoleKind.TRAINER)
        with pytest.raises(PermissionDenied):
            view(request)
        request.user = make_user("eva@example.org", RoleKind.CLUB_HEAD)
        assert view(request).status_code == 200


class TestInvitation:
    def test_invite_sends_mail_with_link(self, django_capture_on_commit_callbacks) -> None:
        club = Club.load()
        club.name, club.mail_sender_name, club.mail_footer = (
            "TSV Musterstadt",
            "TSV Musterstadt",
            "Vorstand · Musterweg 1",
        )
        club.save()
        with django_capture_on_commit_callbacks(execute=True):
            invitation = services.invite(new_person("Mia"), " Mia@Example.org ", None)
        assert invitation.email == "mia@example.org"
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert services.invitation_url(invitation) in message.body
        assert "Hallo Mia" in message.body and "von TSV Musterstadt" in message.body
        assert "Vorstand · Musterweg 1" in message.body and "Vorstand · Musterweg 1" in message.alternatives[0][0]
        assert message.from_email == "TSV Musterstadt <portal@localhost>"

    def test_greeting_without_first_name(self, django_capture_on_commit_callbacks) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            services.invite(new_person(), "x@example.org", None)
        assert mail.outbox[0].body.startswith("Hallo,")

    def test_new_invitation_replaces_open_one(self, django_capture_on_commit_callbacks) -> None:
        person = new_person("Mia")
        with django_capture_on_commit_callbacks(execute=True):
            services.invite(person, "mia@example.org", None)
            services.invite(person, "mia.neu@example.org", None)
        assert list(Invitation.objects.values_list("email", flat=True)) == ["mia.neu@example.org"]

    def test_invite_is_audited_with_person(self) -> None:
        person = new_person("Mia")
        by = make_user("alex@example.org", RoleKind.CLUB_HEAD)
        services.invite(person, "mia@example.org", by, send=False)
        entry = AuditEntry.objects.get(action="invite")
        assert entry.person_id == person.pk and entry.actor == by and entry.area == "accounts"

    def test_get_does_not_consume_invitation(self, client) -> None:
        invitation = services.invite(new_person("Mia"), "mia@example.org", None)
        response = client.get(reverse("accept_invitation", args=[invitation.token]))
        assert response.status_code == 200
        invitation.refresh_from_db()
        assert invitation.accepted_at is None

    def test_accept_creates_user_with_setup_session(self, client) -> None:
        person = new_person("Mia", "Muster")
        invitation = services.invite(person, "mia@example.org", None)
        response = client.post(reverse("accept_invitation", args=[invitation.token]))
        assert response.status_code == 302 and response.url == reverse("setup_login")
        user = User.objects.get(email="mia@example.org")
        assert user.person == person and user.display_name == "Mia Muster"
        assert not user.is_staff
        assert not user.has_usable_password()
        assert client.get(reverse("setup_login")).status_code == 200
        invitation.refresh_from_db()
        assert invitation.accepted_at is None  # erst mit Anmeldeweg eingelöst
        assert AuditEntry.objects.filter(action="invite_accept", person_id=person.pk, user_id=user.pk).exists()

    def test_expired_invitation_is_rejected(self, client) -> None:
        invitation = services.invite(new_person("Mia"), "mia@example.org", None)
        Invitation.objects.filter(pk=invitation.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        assert client.get(reverse("accept_invitation", args=[invitation.token])).status_code == 410

    def test_adding_a_passkey_right_after_accepting_needs_no_reauthentication(self, client) -> None:
        invitation = services.invite(new_person("Mia"), "mia@example.org", None)
        client.post(reverse("accept_invitation", args=[invitation.token]))
        response = client.get(reverse("mfa_add_webauthn"))
        assert response.status_code == 200
        assert "Passkey anlegen" in response.content.decode()


class TestInitialAdmin:
    def test_sets_up_once_until_a_user_exists(self, client, django_capture_on_commit_callbacks) -> None:
        from portal.accounts import setup

        data = {
            "club_name": "TSV Musterstadt",
            "club_short_name": "TSV",
            "first_name": "Ada",
            "last_name": "Admin",
            "email": "Chef@Example.org",
        }
        from django.test import Client

        other = Client()  # zweiter Browser mit demselben Code
        code = setup.new_code()
        with django_capture_on_commit_callbacks(execute=True):
            client.post(reverse("initial_setup"), {"code": code})
            other.post(reverse("initial_setup"), {"code": code})
            first = client.post(reverse("initial_setup"), data)
            second = other.post(reverse("initial_setup"), {**data, "email": "zwei@example.org"})
        assert first.url == reverse("setup_login")
        user = User.objects.get()
        assert user.email == "chef@example.org" and user.person.first_name == "Ada"
        assert is_club_admin(user)
        assert second.status_code == 302 and second.url == reverse("account_login")
        assert User.objects.count() == 1
        assert len(mail.outbox) == 0  # Der Mail-Versand ist da noch nicht eingerichtet.

    def test_does_nothing_without_code(self, client) -> None:
        from portal.accounts import setup

        setup.new_code()
        data = {"club_name": "X", "club_short_name": "X", "first_name": "A", "last_name": "B", "email": "a@b.de"}
        client.post(reverse("initial_setup"), data)
        assert not Person.objects.exists() and not User.objects.exists()


class TestLogin:
    def test_signup_is_closed(self, client) -> None:
        response = client.get(reverse("account_signup"))
        assert "Registrierung geschlossen" in response.content.decode() or response.status_code in (302, 403)

    def test_passkey_is_not_forced_as_second_factor(self) -> None:
        stages = PortalAccountAdapter().get_login_stages()
        assert not any(stage.startswith("allauth.mfa.stages.") for stage in stages)

    def test_login_page_offers_all_methods(self, client) -> None:
        page = client.get(reverse("account_login")).content.decode()
        assert "Mit Passkey anmelden" in page
        assert "Anmeldecode per E-Mail" in page
        assert "Mit Passwort anmelden" in page

    def test_password_login(self, client) -> None:
        make_user("mia@example.org")
        response = client.post(
            reverse("account_login"), {"login": "mia@example.org", "password": "Sicher-12345!"}, follow=True
        )
        assert response.wsgi_request.user.is_authenticated

    def test_login_url_points_to_allauth(self, client) -> None:
        response = client.get(reverse("home"))
        assert response.status_code == 302 and response.url.startswith(reverse("account_login"))

    def test_sliding_session_is_extended(self, client, settings) -> None:
        client.force_login(make_user("mia@example.org"))
        session = client.session
        session.set_expiry(settings.SESSION_COOKIE_AGE - 3 * 24 * 3600)
        session.save()
        client.get(reverse("home"))
        assert client.session.get_expiry_age() > settings.SESSION_COOKIE_AGE - 60


def test_security_page_offers_add_or_manage_passkey(client) -> None:
    """Ohne Passkey: „Hinzufügen“; mit Passkey nur „Verwalten“."""
    from allauth.mfa.models import Authenticator

    user = make_user("mia@example.org")
    client.force_login(user)
    page = client.get(reverse("security")).content.decode()
    assert ">Hinzufügen<" in page and ">Verwalten<" not in page
    assert "In die Kontaktdaten der Person übernehmen" in page
    Authenticator.objects.create(user=user, type=Authenticator.Type.WEBAUTHN, data={"name": "Handy"})
    page = client.get(reverse("security")).content.decode()
    assert ">Verwalten<" in page and ">Hinzufügen<" not in page


def test_sidebar_shows_user_name_from_person(client) -> None:
    client.force_login(make_user("mia@example.org", first_name="Mia"))
    page = client.get(reverse("security")).content.decode()
    assert "Mia Muster" in page and reverse("security") in page


def test_admin_delete_keeps_person(client) -> None:
    admin = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
    mia = make_user("mia@example.org")
    person_id = mia.person_id
    client.force_login(admin)
    response = client.post(reverse("admin:accounts_user_delete", args=[mia.pk]), {"post": "yes"})
    assert response.status_code == 302
    assert not User.objects.filter(pk=mia.pk).exists() and Person.objects.filter(pk=person_id).exists()
    assert AuditEntry.objects.filter(action="admin_delete", person_id=person_id, actor=admin).exists()
