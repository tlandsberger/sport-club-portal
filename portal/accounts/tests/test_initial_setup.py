"""Einrichtung beim ersten Start: Code aus dem Log, danach Verein und erster Vereinsadministrator."""

from __future__ import annotations

import logging
import re
from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.http import HttpResponse
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts import services, setup
from portal.accounts.models import SetupCode, User
from portal.accounts.tests.factories import make_user
from portal.club.models import Club
from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind
from portal.people.rights import holds_role

pytestmark = pytest.mark.django_db

CODE_RE = r"^[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}$"
DATA = {
    "club_name": "TSV Musterstadt",
    "club_short_name": "TSV",
    "first_name": "Ada",
    "last_name": "Admin",
    "email": "Ada@Example.org",
}


@pytest.fixture(autouse=True)
def _redirect_on(settings):
    settings.INITIAL_SETUP_REDIRECT = True


def request_with_session(rf):
    request = rf.post("/", HTTP_USER_AGENT="pytest")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.user = AnonymousUser()
    return request


def complete_directly(rf) -> User:
    request = request_with_session(rf)
    assert setup.accept_code(request, setup.new_code())
    return setup.complete(request, **DATA)


def run_setup(client: Client) -> HttpResponse:
    code = setup.new_code()
    response = client.post(reverse("initial_setup"), {"code": code})
    assert response.status_code == 302 and response.url == reverse("initial_setup")
    return client.post(reverse("initial_setup"), DATA)


def set_password(client: Client) -> None:
    response = client.post(
        reverse("account_set_password"), {"password1": "Sicher-12345!", "password2": "Sicher-12345!"}
    )
    assert response.status_code == 302, response.content.decode()[:500]


# Umleitung


def test_redirects_everything_while_no_user(client) -> None:
    for path in ["/", "/personen/", reverse("account_login"), "/technik/", "/gibt-es-nicht/"]:
        response = client.get(path)
        assert response.status_code == 302 and response.url == reverse("initial_setup"), path
    assert client.get("/healthz").status_code == 200
    assert client.get(reverse("manifest")).status_code == 200
    assert client.get(reverse("initial_setup")).status_code == 200


def test_no_redirect_when_switched_off(client, settings) -> None:
    settings.INITIAL_SETUP_REDIRECT = False
    assert client.get("/").url.startswith(reverse("account_login"))
    assert client.get(reverse("initial_setup")).status_code == 200


def test_page_gone_after_setup(client) -> None:
    make_user("chef@example.org", RoleKind.CLUB_ADMIN)
    assert client.get(reverse("initial_setup")).status_code == 404
    assert client.post(reverse("initial_setup"), {"code": "AAAA-AAAA-AAAA"}).status_code == 404
    response = client.get("/")
    assert response.status_code == 302 and response.url.startswith(reverse("account_login"))


def test_middleware_checks_only_whether_users_exist(client, settings) -> None:
    """Je Anfrage höchstens eine zusätzliche Abfrage; sobald ein Benutzer existiert, gar keine mehr."""

    def queries() -> int:
        with CaptureQueriesContext(connection) as captured:
            assert client.get("/healthz").status_code == 200
        return len(captured)

    settings.INITIAL_SETUP_REDIRECT = False
    baseline = queries()
    settings.INITIAL_SETUP_REDIRECT = True
    assert queries() == baseline + 1
    make_user("chef@example.org", RoleKind.CLUB_ADMIN)
    client.get("/healthz")
    assert queries() == baseline
    User.objects.all().delete()  # Der Prozess merkt sich, dass das Portal eingerichtet ist.
    assert queries() == baseline


def test_page_creates_and_logs_code_on_first_need(client, caplog) -> None:
    assert not SetupCode.objects.exists()
    with caplog.at_level(logging.WARNING, logger="portal.accounts.setup"):
        client.get(reverse("initial_setup"))
        client.get(reverse("initial_setup"))
    assert SetupCode.objects.count() == 1
    messages = [r.getMessage() for r in caplog.records if "Einrichtungscode für das Portal" in r.getMessage()]
    assert len(messages) == 1
    code = re.search(r"[2-9A-Z]{4}-[2-9A-Z]{4}-[2-9A-Z]{4}", messages[0])
    assert code is not None and setup.check_code(code.group())


# Code


def test_code_format_and_hash() -> None:
    code = setup.new_code()
    assert re.match(CODE_RE, code)
    stored = SetupCode.objects.get()
    assert code not in stored.code_hash and code.replace("-", "") not in stored.code_hash
    assert len(stored.code_hash) == 64


def test_code_normalised() -> None:
    code = setup.new_code()
    assert setup.check_code(code.lower().replace("-", " "))
    assert setup.check_code(f"  {code.replace('-', '')} ")


def test_new_code_invalidates_old() -> None:
    a = setup.new_code()
    setup.new_code()
    assert setup.check_code(a) is False
    assert SetupCode.objects.count() == 1


def test_no_code_no_access() -> None:
    assert setup.check_code("") is False
    assert setup.check_code("AAAA-AAAA-AAAA") is False


def test_lock_after_five_failures(monkeypatch) -> None:
    code = setup.new_code()
    for _ in range(setup.MAX_ATTEMPTS):
        assert setup.check_code("2222-2222-2222") is False
    assert setup.is_locked()
    assert setup.check_code(code) is False
    start = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: start + timedelta(minutes=14))
    assert setup.check_code(code) is False
    monkeypatch.setattr("django.utils.timezone.now", lambda: start + timedelta(minutes=16))
    assert not setup.is_locked()
    assert setup.check_code(code) is True


def test_five_more_attempts_after_lock(monkeypatch) -> None:
    code = setup.new_code()
    for _ in range(setup.MAX_ATTEMPTS):
        setup.check_code("2222-2222-2222")
    start = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: start + timedelta(minutes=16))
    for _ in range(setup.MAX_ATTEMPTS - 1):
        assert setup.check_code("2222-2222-2222") is False
    assert not setup.is_locked()
    assert setup.check_code("2222-2222-2222") is False
    assert setup.is_locked() and setup.check_code(code) is False


def test_attempts_never_exceed_limit() -> None:
    """Parallele Versuche: Steht der Zähler schon an der Grenze, ohne dass die Sperre gesetzt ist, zählt kein weiterer
    Versuch mehr – auch nicht der richtige Code – und die Sperre wird gesetzt."""
    code = setup.new_code()
    SetupCode.objects.update(failed_attempts=setup.MAX_ATTEMPTS)
    assert setup.check_code(code) is False
    stored = SetupCode.objects.get()
    assert stored.failed_attempts == setup.MAX_ATTEMPTS and setup.is_locked()


def test_invitation_hint_not_shown_after_normal_invitation(client) -> None:
    from portal.accounts.services import invite

    person = Person.objects.create(first_name="Mia", last_name="Muster")
    invitation = invite(person, "mia@example.org", None, send=False)
    client.post(reverse("accept_invitation", args=[invitation.token]))
    page = client.get(reverse("setup_login")).content.decode()
    assert "Lieber per Code anmelden" in page and "Der Mail-Versand ist noch nicht eingerichtet" not in page


def test_wrong_code_on_page_shows_error(client) -> None:
    setup.new_code()
    response = client.post(reverse("initial_setup"), {"code": "2222-2222-2222"})
    assert response.status_code == 200
    assert "Der Code stimmt nicht" in response.content.decode()
    assert "Name des Vereins" not in response.content.decode()


def test_locked_page_says_so(client) -> None:
    code = setup.new_code()
    for _ in range(setup.MAX_ATTEMPTS):
        client.post(reverse("initial_setup"), {"code": "2222-2222-2222"})
    response = client.post(reverse("initial_setup"), {"code": code})
    assert "Zu viele Fehlversuche" in response.content.decode()


def test_replaced_code_voids_accepted_step(client) -> None:
    """Neustart des Containers zwischen Code- und Daten-Schritt: Der alte Code gilt nicht mehr."""
    client.post(reverse("initial_setup"), {"code": setup.new_code()})
    setup.new_code()
    response = client.post(reverse("initial_setup"), DATA)
    assert response.status_code == 200 and "Einrichtungscode" in response.content.decode()
    assert not User.objects.exists()


# Abschluss


def test_complete_creates_admin(client) -> None:
    response = run_setup(client)
    assert response.status_code == 302 and response.url == reverse("setup_login")
    user = User.objects.get()
    assert user.email == "ada@example.org" and user.is_staff and user.is_superuser
    assert holds_role(user.person, RoleKind.CLUB_ADMIN)
    assert (user.person.first_name, user.person.last_name) == ("Ada", "Admin")
    club = Club.load()
    assert (club.name, club.short_name) == ("TSV Musterstadt", "TSV")
    entry = AuditEntry.objects.get(action="initial_setup")
    assert entry.user_id == user.pk and entry.person_id == user.person_id
    assert not SetupCode.objects.exists()
    assert len(mail.outbox) == 0
    # Einrichtungs-Sitzung wie nach einer Einladung: nur die Einrichtungsseiten
    assert client.session.get(services.SETUP_SESSION_KEY)
    assert client.get(reverse("home")).url == reverse("setup_login")
    assert Client().get(reverse("initial_setup")).status_code == 404


def test_data_step_prefilled_from_club(client) -> None:
    client.post(reverse("initial_setup"), {"code": setup.new_code()})
    page = client.get(reverse("initial_setup")).content.decode()
    assert 'value="Mein Verein"' in page and "Vorname" in page


def test_data_step_requires_code(client) -> None:
    setup.new_code()
    response = client.post(reverse("initial_setup"), DATA)
    assert response.status_code == 200
    assert not User.objects.exists() and not Person.objects.exists()


def test_complete_without_code_fails(rf) -> None:
    setup.new_code()
    with pytest.raises(setup.SetupError, match="gilt nicht mehr"):
        setup.complete(request_with_session(rf), **DATA)
    assert not User.objects.exists() and not Person.objects.exists()
    assert SetupCode.objects.exists()


def test_second_completion_fails(rf) -> None:
    complete_directly(rf)
    request = request_with_session(rf)
    SetupCode.objects.create(code_hash="x")
    request.session[setup.CODE_OK_SESSION_KEY] = SetupCode.objects.get().pk
    with pytest.raises(setup.SetupError, match="bereits eingerichtet"):
        setup.complete(request, **{**DATA, "email": "zwei@example.org"})
    assert User.objects.count() == 1 and Person.objects.count() == 1


def test_second_browser_fails_cleanly(client) -> None:
    """Zwei Browser haben den Code eingegeben; nur der erste Abschluss gilt, der zweite bekommt einen Hinweis."""
    code = setup.new_code()
    other = Client()
    client.post(reverse("initial_setup"), {"code": code})
    other.post(reverse("initial_setup"), {"code": code})
    run_first = client.post(reverse("initial_setup"), DATA)
    assert run_first.url == reverse("setup_login")
    response = other.post(reverse("initial_setup"), {**DATA, "email": "zwei@example.org"}, follow=True)
    assert response.redirect_chain[0] == (reverse("account_login"), 302)
    assert "bereits eingerichtet" in response.content.decode()
    assert User.objects.count() == 1
    assert other.get(reverse("initial_setup")).status_code == 404


def test_consumed_code_blocks_concurrent_completion(rf) -> None:
    """Zwischen Code-Schritt und Abschluss hat ein anderer Abschluss den Code verbraucht (vor seinem Commit): Der
    zweite löscht keine Zeile mehr und macht nicht weiter."""
    request = request_with_session(rf)
    assert setup.accept_code(request, setup.new_code())
    SetupCode.objects.all().delete()
    with pytest.raises(setup.SetupError):
        setup.complete(request, **DATA)
    assert not User.objects.exists() and not Person.objects.exists()


def test_failed_completion_keeps_code(rf, monkeypatch) -> None:
    request = request_with_session(rf)
    assert setup.accept_code(request, setup.new_code())

    def fail(*args, **kwargs):
        raise services.InvitationError("kaputt")

    monkeypatch.setattr(services, "invite", fail)
    with pytest.raises(setup.SetupError, match="kaputt"):
        setup.complete(request, **DATA)
    assert SetupCode.objects.count() == 1 and not Person.objects.exists()
    assert Club.load().name == "Mein Verein"


# Anmeldewege nach dem Abschluss


def test_setup_login_without_code_option(client) -> None:
    run_setup(client)
    page = client.get(reverse("setup_login")).content.decode()
    assert "Lieber per Code anmelden" not in page
    assert (
        "Richte jetzt einen Passkey oder ein Passwort ein. Der Mail-Versand ist noch nicht eingerichtet, eine "
        "Anmeldung per Code ist deshalb nicht möglich."
    ) in page
    response = client.post(reverse("setup_login_by_code"))
    assert response.url == reverse("setup_login")
    assert client.session.get(services.SETUP_SESSION_KEY)
    set_password(client)
    page = client.get(reverse("setup_login")).content.decode()
    assert f'href="{reverse("club_mail")}"' in page and ">Weiter</a>" in page


def test_password_after_setup_gives_full_access(client) -> None:
    run_setup(client)
    set_password(client)
    assert client.get(reverse("home")).status_code == 200
    assert client.get(reverse("club_mail")).status_code == 200
    assert services.is_set_up(User.objects.get())


def test_passkey_page_reachable_after_setup(client) -> None:
    """Wie nach einer angenommenen Einladung: Passkey anlegen ohne erneute Anmeldung."""
    run_setup(client)
    assert client.get(reverse("mfa_add_webauthn")).status_code == 200


def test_lost_setup_session_recovers_with_invite_command(client, capsys) -> None:
    """Schließt der erste Vereinsadministrator den Browser vor Passkey/Passwort, holt ihn der Befehl ``invite`` zurück
    (Mail-Versand ist da noch nicht eingerichtet)."""
    run_setup(client)
    call_command("invite", "ada@example.org", "--admin", "--no-mail")
    assert Person.objects.count() == 1 and User.objects.count() == 1
    assert "/einladung/" in capsys.readouterr().out


# Befehl


def test_command_prints_code(capsys, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="portal.accounts.setup"):
        call_command("setup_code")
    out = capsys.readouterr().out.strip()
    assert re.match(CODE_RE, out)
    assert setup.check_code(out)
    assert f"Einrichtungscode für das Portal: {out} (gültig bis zum ersten Benutzer)" in caplog.text


def test_command_replaces_code(capsys) -> None:
    call_command("setup_code")
    first = capsys.readouterr().out.strip()
    call_command("setup_code")
    second = capsys.readouterr().out.strip()
    assert first != second and not setup.check_code(first) and setup.check_code(second)


def test_command_after_setup(capsys) -> None:
    make_user("chef@example.org", RoleKind.CLUB_ADMIN)
    call_command("setup_code")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Das Portal ist bereits eingerichtet." in captured.err
    assert not SetupCode.objects.exists()


def test_done_flag_removed_after_continue_is_shown(client) -> None:
    run_setup(client)
    set_password(client)
    assert setup.DONE_SESSION_KEY in client.session
    page = client.get(reverse("setup_login")).content.decode()
    assert ">Weiter</a>" in page
    assert setup.DONE_SESSION_KEY not in client.session
    page = client.get(reverse("setup_login")).content.decode()
    assert "Weiter zum Portal" in page
