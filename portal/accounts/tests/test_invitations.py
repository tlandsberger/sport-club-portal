"""Einladungen sind sicher gegen Mail-Scanner, die Links öffnen und Buttons klicken."""

import time
from datetime import timedelta

import pytest
from allauth.mfa.models import Authenticator
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.accounts import services
from portal.accounts.models import Invitation, User
from portal.accounts.tests.factories import make_user
from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role

pytestmark = pytest.mark.django_db


def new_person(first_name: str = "Mia", *kinds: RoleKind) -> Person:
    person = Person.objects.create(first_name=first_name, last_name="Muster")
    for kind in kinds:
        assign_role(person, kind, None, by=None)
    return person


def invite(email: str, *kinds: RoleKind, send: bool = True) -> Invitation:
    return services.invite(new_person(email.split("@")[0].title(), *kinds), email, None, send=send)


def accept(client: Client, invitation: Invitation):
    return client.post(reverse("accept_invitation", args=[invitation.token]))


def set_password(client: Client) -> None:
    response = client.post(
        reverse("account_set_password"), {"password1": "Sicher-12345!", "password2": "Sicher-12345!"}
    )
    assert response.status_code == 302, response.content.decode()[:500]


def make_staff(email: str = "alex@example.org") -> User:
    return make_user(email, RoleKind.CLUB_HEAD)


class TestSetupSession:
    def test_setup_session_only_reaches_setup_pages(self, client) -> None:
        invitation = invite("chef@example.org", RoleKind.CLUB_ADMIN)
        accept(client, invitation)
        for name in ["home", "security", "components"]:
            response = client.get(reverse(name))
            assert response.status_code == 302 and response.url == reverse("setup_login"), name
        assert client.get("/technik/").url == reverse("setup_login")
        assert client.get(reverse("setup_login")).status_code == 200
        assert client.get(reverse("account_set_password")).status_code == 200
        assert client.get(reverse("mfa_add_webauthn")).status_code == 200

    def test_setup_session_ends_with_browser_and_expires(self, client, monkeypatch) -> None:
        invitation = invite("mia@example.org")
        accept(client, invitation)
        assert client.session.get_expire_at_browser_close()
        later = time.time() + (services.SETUP_MINUTES + 1) * 60
        monkeypatch.setattr(
            "django.utils.timezone.now", lambda: timezone.datetime.fromtimestamp(later, tz=timezone.UTC)
        )
        response = client.get(reverse("setup_login"))
        assert response.status_code == 302 and response.url == reverse("account_login")

    def test_scanner_then_person(self) -> None:
        invitation = invite("chef@example.org", RoleKind.CLUB_ADMIN)
        scanner, person = Client(), Client()
        accept(scanner, invitation)
        accept(scanner, invitation)  # Doppelklick des Scanners
        assert accept(person, invitation).url == reverse("setup_login")
        set_password(person)
        assert person.get(reverse("components")).status_code == 200  # volle Sitzung (Vereinsadministrator)
        invitation.refresh_from_db()
        assert invitation.accepted_at is not None
        assert User.objects.filter(email="chef@example.org").count() == 1
        # Die Scanner-Sitzung wird abgemeldet, statt freigeschaltet zu werden.
        response = scanner.get(reverse("home"))
        assert response.status_code == 302 and response.url.startswith(reverse("account_login"))
        assert scanner.get(reverse("components")).url.startswith(reverse("account_login"))

    def test_passkey_completes_setup(self, client) -> None:
        invitation = invite("mia@example.org")
        accept(client, invitation)
        user = User.objects.get(email="mia@example.org")
        # Was der allauth-Ablauf „Passkey hinzufügen“ am Ende tut: Authenticator speichern und Signal senden.
        from allauth.mfa.signals import authenticator_added

        authenticator = Authenticator.objects.create(user=user, type=Authenticator.Type.WEBAUTHN, data={})
        request = type("R", (), {"session": client.session})()
        authenticator_added.send(sender=Authenticator, request=request, user=user, authenticator=authenticator)
        request.session.save()
        assert client.get(reverse("home")).status_code == 200

    def test_login_by_code_instead(self, client) -> None:
        invitation = invite("mia@example.org")
        accept(client, invitation)
        response = client.post(reverse("setup_login_by_code"))
        assert response.url == reverse("account_request_login_code")
        assert client.get(reverse("home")).status_code == 302  # abgemeldet, Zugang erst mit Code

    def test_regular_login_completes_open_invitation(self, client) -> None:
        invitation = invite("mia@example.org")
        accept(Client(), invitation)
        user = User.objects.get(email="mia@example.org")
        user.set_password("Sicher-12345!")
        user.save()
        client.post(reverse("account_login"), {"login": "mia@example.org", "password": "Sicher-12345!"})
        invitation.refresh_from_db()
        assert invitation.accepted_at is not None

    def test_reinvited_deactivated_user_with_login_method_is_not_logged_in(self, client) -> None:
        user = make_user("mia@example.org")
        services.set_active(user, False, None)
        invitation = services.invite(user.person, "mia@example.org", None)
        response = accept(client, invitation)
        assert "Dein Zugang ist bereit" in response.content.decode()
        user.refresh_from_db()
        assert user.is_active and user.deactivated_at is None
        assert client.get(reverse("home")).status_code == 302

    def test_reinvite_to_other_address_notifies_old_address(self, client, django_capture_on_commit_callbacks) -> None:
        user = make_user("mia@example.org")
        services.set_active(user, False, None)
        invitation = services.invite(user.person, "mia.neu@example.org", None, send=False)
        with django_capture_on_commit_callbacks(execute=True):
            accept(client, invitation)
        user.refresh_from_db()
        assert user.email == "mia.neu@example.org"
        [notice] = mail.outbox
        assert notice.to == ["mia@example.org"] and "mia.neu@example.org" in notice.body
        entry = AuditEntry.objects.get(action="email_changed", user_id=user.pk)
        assert entry.changes == {"E-Mail": ["mia@example.org", "mia.neu@example.org"]}

    def test_reinvite_to_same_address_sends_no_notice(self, client, django_capture_on_commit_callbacks) -> None:
        user = make_user("mia@example.org")
        services.set_active(user, False, None)
        invitation = services.invite(user.person, "mia@example.org", None, send=False)
        with django_capture_on_commit_callbacks(execute=True):
            accept(client, invitation)
        assert not mail.outbox


class TestInvitationPage:
    def test_states(self, client) -> None:
        assert "gibt es nicht" in client.get(reverse("accept_invitation", args=["unbekannt"])).content.decode()
        expired = invite("alt@example.org")
        Invitation.objects.filter(pk=expired.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        assert "abgelaufen" in client.get(reverse("accept_invitation", args=[expired.token])).content.decode()
        done = invite("fertig@example.org")
        Invitation.objects.filter(pk=done.pk).update(accepted_at=timezone.now())
        assert "Zugang ist bereit" in client.get(reverse("accept_invitation", args=[done.token])).content.decode()

    def test_head_has_no_body_and_page_is_not_indexed(self, client) -> None:
        invitation = invite("mia@example.org")
        head = client.head(reverse("accept_invitation", args=[invitation.token]))
        assert head.status_code == 200 and head.content == b""
        page = client.get(reverse("accept_invitation", args=[invitation.token]))
        assert page["X-Robots-Tag"].startswith("noindex")
        assert "no-store" in page["Cache-Control"] or "no-cache" in page["Cache-Control"]
        assert "Willkommen, Mia!" in page.content.decode()

    def test_address_taken_meanwhile_shows_error(self, client) -> None:
        invitation = invite("mia@example.org")
        make_user("ben@example.org")
        Invitation.objects.filter(pk=invitation.pk).update(email="ben@example.org")
        response = accept(client, invitation)
        assert response.status_code == 410 and "anderen Benutzer" in response.content.decode()
        assert not User.objects.filter(person=invitation.person).exists()


class TestLinkWithoutMail:
    def test_invite_link_only_sends_no_mail(self, django_capture_on_commit_callbacks) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            invite("mia@example.org", send=False)
        assert len(mail.outbox) == 0

    def test_copy_link_renews_token(self, client) -> None:
        client.force_login(make_staff())
        invitation = invite("mia@example.org", send=False)
        old = invitation.token
        response = client.post(reverse("invitation_link", args=[invitation.pk]), {"weiter": "/personen/1/"})
        invitation.refresh_from_db()
        assert invitation.token != old
        page = response.content.decode()
        assert services.invitation_url(invitation) in page and 'href="/personen/1/"' in page
        assert response["Cache-Control"] == "no-store"
        assert len(mail.outbox) == 0

    def test_only_club_management_may_create_links(self, client) -> None:
        client.force_login(make_user("tom@example.org", RoleKind.TRAINER))
        invitation = invite("mia@example.org", send=False)
        assert client.post(reverse("invitation_link", args=[invitation.pk])).status_code == 404  # außerhalb der Sicht

    def test_reinvite_user_not_set_up(self, client, django_capture_on_commit_callbacks) -> None:
        client.force_login(make_staff())
        accept(Client(), invite("mia@example.org"))
        account = User.objects.get(email="mia@example.org")
        assert not services.is_set_up(account)
        with django_capture_on_commit_callbacks(execute=True):
            client.post(reverse("reinvite_user", args=[account.pk]), {"action": "send"})
        assert len(mail.outbox) == 1
        response = client.post(reverse("reinvite_user", args=[account.pk]), {"action": "link"})
        assert "/einladung/" in response.content.decode()

    def test_reinvite_set_up_user_is_refused(self, client) -> None:
        client.force_login(make_staff())
        mia = make_user("mia@example.org")
        response = client.post(reverse("reinvite_user", args=[mia.pk]), {"weiter": reverse("security")}, follow=True)
        assert "bereits einen Zugang" in response.content.decode()
        assert not Invitation.objects.exists()


class TestManagement:
    def test_resend_renews_link(self, client) -> None:
        client.force_login(make_staff())
        invitation = invite("mia@example.org")
        old_token = invitation.token
        response = client.post(reverse("resend_invitation", args=[invitation.pk]))
        assert response.url == reverse("home")  # ohne „weiter“ zur Startseite
        invitation.refresh_from_db()
        assert invitation.token != old_token
        assert len(mail.outbox) == 1

    def test_withdraw(self, client) -> None:
        client.force_login(make_staff())
        invitation = invite("mia@example.org")
        response = client.post(reverse("delete_invitation", args=[invitation.pk]), {"weiter": "https://evil.example"})
        assert response.url == reverse("home")  # nur Ziele im Portal
        assert not Invitation.objects.exists()

    def test_anonymous_users_are_sent_to_login(self, client) -> None:
        invitation = invite("mia@example.org")
        response = client.post(reverse("resend_invitation", args=[invitation.pk]))
        assert response.status_code == 302 and reverse("account_login") in response.url

    def test_club_head_cannot_change_club_admins(self, client) -> None:
        client.force_login(make_staff())
        admin = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        client.post(reverse("toggle_active", args=[admin.pk]))
        admin.refresh_from_db()
        assert admin.is_active

    def test_nobody_deactivates_themselves(self, client) -> None:
        admin = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        client.force_login(admin)
        client.post(reverse("toggle_active", args=[admin.pk]))
        admin.refresh_from_db()
        assert admin.is_active

    def test_deactivate_and_reactivate(self, client) -> None:
        client.force_login(make_staff())
        mia = make_user("mia@example.org")
        client.post(reverse("toggle_active", args=[mia.pk]))
        mia.refresh_from_db()
        assert not mia.is_active and mia.deactivated_at is not None
        client.post(reverse("toggle_active", args=[mia.pk]))
        mia.refresh_from_db()
        assert mia.is_active and mia.deactivated_at is None

    def test_deactivated_user_is_logged_out(self, client) -> None:
        user = make_user("mia@example.org")
        client.force_login(user)
        User.objects.filter(pk=user.pk).update(is_active=False)
        assert client.get(reverse("home")).status_code == 302


class TestRecovery:
    def test_invite_command_prints_link(self, capsys, django_capture_on_commit_callbacks) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            call_command("invite", "Chef@Example.org", "--admin", "--no-mail")
        invitation = Invitation.objects.get(email="chef@example.org")
        assert invitation.person.first_name == "Vereinsadministrator"
        assert invitation.person.role_assignments.get().kind == RoleKind.CLUB_ADMIN
        assert AuditEntry.objects.filter(action="person_create", person_id=invitation.person_id).exists()
        assert services.invitation_url(invitation) in capsys.readouterr().out
        assert len(mail.outbox) == 0

    def test_invite_command_uses_existing_person(self, capsys) -> None:
        person = Person.objects.create(first_name="Anna", email="anna@example.org")
        call_command("invite", "anna@example.org", "--no-mail")
        assert Invitation.objects.get().person == person
        make_user("ben@example.org")
        with pytest.raises(CommandError, match="bereits einen Zugang"):
            call_command("invite", "ben@example.org", "--no-mail")

    def test_setup_code_prints_code(self, capsys) -> None:
        from portal.accounts import setup

        call_command("setup_code")
        assert setup.check_code(capsys.readouterr().out.strip())

    def test_initial_admin_reinvited_after_lost_setup_session(self, django_capture_on_commit_callbacks) -> None:
        """Ist die Einrichtungs-Sitzung nach „Portal einrichten“ verloren (Browser zu, ohne Passkey oder Passwort),
        lädt der Befehl ``invite`` denselben Vereinsadministrator neu ein; die Person bleibt eine."""
        from portal.accounts import setup

        lost = Client()
        lost.post(reverse("initial_setup"), {"code": setup.new_code()})
        lost.post(
            reverse("initial_setup"),
            {
                "club_name": "TSV Musterstadt",
                "club_short_name": "TSV",
                "first_name": "Ada",
                "last_name": "Admin",
                "email": "chef@example.org",
            },
        )
        first = Invitation.objects.get()
        with django_capture_on_commit_callbacks(execute=True):
            call_command("invite", "chef@example.org", "--admin", "--no-mail")
        again = Invitation.objects.exclude(pk=first.pk).get()
        assert again.person == first.person and Person.objects.count() == 1
        person = Client()
        assert accept(person, again).url == reverse("setup_login")
        set_password(person)
        assert services.is_set_up(User.objects.get())


class TestPasswordRedirect:
    def test_after_setting_password_in_setup_back_to_overview(self, client) -> None:
        accept(client, invite("mia@example.org"))
        response = client.post(
            reverse("account_set_password"), {"password1": "Sicher-12345!", "password2": "Sicher-12345!"}
        )
        assert response.url == reverse("setup_login")

    def test_after_changing_password_back_to_security(self, client) -> None:
        client.force_login(make_staff())
        response = client.post(
            reverse("account_change_password"),
            {"oldpassword": "Sicher-12345!", "password1": "Neu-Sicher-678!", "password2": "Neu-Sicher-678!"},
        )
        assert response.url == reverse("security")


class TestClubAdminTargets:
    """Zugang und Einladungen eines Vereinsadministrators ändert nur ein Vereinsadministrator – auch solange er seinen
    Zugang noch nicht eingerichtet hat. Sonst könnte ein Vereinsleiter sich einen Link erzeugen und ihn selbst
    annehmen."""

    @pytest.fixture
    def admin_invitation(self) -> Invitation:
        return invite("chef@example.org", RoleKind.CLUB_ADMIN, send=False)

    @pytest.mark.parametrize("name", ["invitation_link", "resend_invitation", "delete_invitation"])
    def test_club_head_gets_403_for_admin_invitation(self, client, admin_invitation, name) -> None:
        client.force_login(make_staff())
        token = admin_invitation.token
        assert client.post(reverse(name, args=[admin_invitation.pk])).status_code == 403
        admin_invitation.refresh_from_db()
        assert admin_invitation.token == token
        assert len(mail.outbox) == 0

    @pytest.mark.parametrize("name", ["invitation_link", "resend_invitation", "delete_invitation"])
    def test_club_admin_may_manage_admin_invitation(self, client, admin_invitation, name) -> None:
        client.force_login(make_user("ada@example.org", RoleKind.CLUB_ADMIN))
        assert client.post(reverse(name, args=[admin_invitation.pk])).status_code in (200, 302)

    def test_club_head_cannot_reinvite_admin_not_set_up_or_deactivated(self, client, admin_invitation) -> None:
        accept(Client(), admin_invitation)  # Scanner: Benutzer entsteht, nicht eingerichtet
        target = User.objects.get(email="chef@example.org")
        client.force_login(make_staff())
        for action in ("link", "send"):
            assert client.post(reverse("reinvite_user", args=[target.pk]), {"action": action}).status_code == 403
        services.set_active(make_user("ada@example.org", RoleKind.CLUB_ADMIN), True, None)
        target.is_active = False
        target.save()
        assert client.post(reverse("reinvite_user", args=[target.pk]), {"action": "link"}).status_code == 403
        assert Invitation.objects.filter(person=target.person).count() == 1  # keine neue Einladung

    def test_club_admin_may_reinvite_admin(self, client, admin_invitation) -> None:
        accept(Client(), admin_invitation)
        target = User.objects.get(email="chef@example.org")
        client.force_login(make_user("ada@example.org", RoleKind.CLUB_ADMIN))
        response = client.post(reverse("reinvite_user", args=[target.pk]), {"action": "link"})
        assert response.status_code == 200 and "/einladung/" in response.content.decode()

    def test_club_head_gets_403_for_admin_email_and_active(self, client) -> None:
        admin = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        make_user("bob@example.org", RoleKind.CLUB_ADMIN)
        client.force_login(make_staff())
        assert client.post(reverse("toggle_active", args=[admin.pk])).status_code == 403
        response = client.post(reverse("user_email_change", args=[admin.pk]), {"email": "x@example.org"})
        assert response.status_code == 403


class TestLastClubAdmin:
    def test_service_refuses_last_admin(self) -> None:
        ada = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        with pytest.raises(services.AccessError, match="letzte aktive Vereinsadministrator"):
            services.set_active(ada, False, None)
        ada.refresh_from_db()
        assert ada.is_active

    def test_admin_without_login_method_does_not_count(self) -> None:
        ada = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        accept(Client(), invite("chef@example.org", RoleKind.CLUB_ADMIN))  # nur Scanner-Klick, nicht eingerichtet
        with pytest.raises(services.AccessError):
            services.set_active(ada, False, None)

    def test_other_admin_may_be_deactivated_while_one_remains(self, client) -> None:
        ada = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        bob = make_user("bob@example.org", RoleKind.CLUB_ADMIN)
        client.force_login(ada)
        client.post(reverse("toggle_active", args=[bob.pk]))
        bob.refresh_from_db()
        assert not bob.is_active
        client.post(reverse("toggle_active", args=[bob.pk]))  # Reaktivieren geht immer
        bob.refresh_from_db()
        assert bob.is_active

    def test_view_shows_error_for_last_admin(self, client) -> None:
        ada = make_user("ada@example.org", RoleKind.CLUB_ADMIN)
        # Handelnder Vereinsadministrator, der seinen Zugang selbst noch nicht eingerichtet hat
        eva = make_user("eva@example.org", RoleKind.CLUB_ADMIN, password=None)
        Invitation.objects.create(person=eva.person, email=eva.email, user=eva)
        client.force_login(eva)
        response = client.post(reverse("toggle_active", args=[ada.pk]), {"weiter": reverse("home")}, follow=True)
        ada.refresh_from_db()
        assert ada.is_active
        assert "letzte aktive Vereinsadministrator" in response.content.decode()


class TestAcceptService:
    def test_expired_or_accepted_invitation_raises(self, rf) -> None:
        from portal.accounts.tests.test_person_invitations import request_with_session

        expired = invite("alt@example.org")
        Invitation.objects.filter(pk=expired.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        with pytest.raises(services.InvitationError, match="abgelaufen"):
            services.accept(expired, request_with_session(rf))
        done = invite("fertig@example.org")
        Invitation.objects.filter(pk=done.pk).update(accepted_at=timezone.now())
        with pytest.raises(services.InvitationError):
            services.accept(done, request_with_session(rf))
        assert not User.objects.exists()
