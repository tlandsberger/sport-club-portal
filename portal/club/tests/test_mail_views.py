import smtplib

import pytest
from django.core import mail
from django.core.mail.backends.locmem import EmailBackend as LocmemBackend
from django.urls import reverse

from portal.club import services
from portal.club.models import MailSettings
from portal.core.models import AuditEntry

pytestmark = pytest.mark.django_db

DATA = {
    "host": "smtp.example.org",
    "port": "587",
    "security": "starttls",
    "username": "portal",
    "password": "",
    "from_address": "portal@musterstadt.example",
}
UNCONFIGURED = "Der Mail-Versand ist noch nicht eingerichtet."


def _post(client, **extra):
    return client.post(reverse("club_mail"), {**DATA, **extra})


def test_only_club_admin(users, client_for):
    for name in ("club_head", "turnen_admin", "trainer"):
        client = client_for(name)
        assert client.get(reverse("club_mail")).status_code == 403
        assert client.post(reverse("club_mail_test")).status_code == 403
    assert client_for("club_admin").get(reverse("club_mail")).status_code == 200


def test_save_keeps_password_when_empty(users, client_for):
    client = client_for("club_admin")
    assert _post(client, password="geheim").status_code == 302
    assert MailSettings.load().get_password() == "geheim"
    assert _post(client, password="").status_code == 302
    assert MailSettings.load().get_password() == "geheim"
    assert MailSettings.load().host == "smtp.example.org"


def test_password_never_rendered(users, client_for):
    client = client_for("club_admin")
    help_text = "Leer lassen, um das gespeicherte Passwort zu behalten."
    assert help_text not in client.get(reverse("club_mail")).text
    _post(client, password="streng-geheim")
    page = client.get(reverse("club_mail"))
    assert "streng-geheim" not in page.text
    assert help_text in page.text
    assert 'name="password" ' in page.text and 'value="' not in page.text.split('name="password"')[1].split(">")[0]


def test_audit_without_password(users, client_for):
    _post(client_for("club_admin"), password="streng-geheim")
    entry = AuditEntry.objects.get(action="mail_settings")
    assert "Passwort geändert" in str(entry.changes) + entry.summary
    assert "streng-geheim" not in str(entry.changes) + entry.summary


def test_no_password_note_when_unchanged(users, client_for):
    _post(client_for("club_admin"))
    entry = AuditEntry.objects.get(action="mail_settings")
    assert "Passwort geändert" not in str(entry.changes) + entry.summary


def test_test_mail_success(users, client_for, monkeypatch):
    monkeypatch.setattr("portal.club.services.smtp_backend", lambda cfg: LocmemBackend())
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    mail.outbox.clear()
    response = client_for("club_admin").post(reverse("club_mail_test"), follow=True)
    assert f"Testmail an {users['club_admin'].email} gesendet." in response.text
    assert [m.to for m in mail.outbox] == [[users["club_admin"].email]]


def test_test_mail_error_shows_server_message(users, client_for, monkeypatch):
    class Failing(LocmemBackend):
        def send_messages(self, email_messages):
            raise smtplib.SMTPAuthenticationError(535, b"Authentication failed")

    monkeypatch.setattr("portal.club.services.smtp_backend", lambda cfg: Failing())
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    response = client_for("club_admin").post(reverse("club_mail_test"), follow=True)
    assert "alert-error" in response.text and "Authentication failed" in response.text


def test_test_mail_unconfigured(users, client_for):
    response = client_for("club_admin").post(reverse("club_mail_test"), follow=True)
    assert UNCONFIGURED in response.text and "alert-error" in response.text


def test_test_mail_requires_post(users, client_for):
    assert client_for("club_admin").get(reverse("club_mail_test")).status_code == 405


def test_hint_for_club_admin_when_unconfigured(users, client_for):
    admin_home = client_for("club_admin").get("/")
    assert UNCONFIGURED in admin_home.text and reverse("club_mail") in admin_home.text
    assert UNCONFIGURED not in client_for("club_head").get("/").text
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    assert UNCONFIGURED not in client_for("club_admin").get("/").text


def test_no_hint_with_test_mail_dir(settings):
    assert services.mail_needs_setup()
    settings.TEST_MAIL_DIR = "mails"
    assert not services.mail_needs_setup()


def test_unreadable_password_hint(users, client_for, settings):
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.set_password("geheim")
    cfg.save()
    settings.SECRET_KEY = "anderer-schluessel"
    page = client_for("club_admin").get(reverse("club_mail"))
    assert "Das gespeicherte Passwort lässt sich nicht mehr lesen. Bitte gib es neu ein." in page.text


def test_test_mail_non_ascii_credentials_gives_message(users, client_for, monkeypatch):
    class Failing(LocmemBackend):
        def send_messages(self, email_messages):
            raise UnicodeEncodeError("ascii", "Passwört", 6, 7, "ordinal not in range(128)")

    monkeypatch.setattr("portal.club.services.smtp_backend", lambda cfg: Failing())
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    response = client_for("club_admin").post(reverse("club_mail_test"), follow=True)
    assert response.status_code == 200
    assert "enthalten Zeichen, die der Mail-Server nicht annimmt (nur ASCII)" in response.text
    assert "ordinal not in range(128)" in response.text


def test_test_mail_value_error_gives_message(monkeypatch):
    class Failing(LocmemBackend):
        def send_messages(self, email_messages):
            raise ValueError("kaputt")

    monkeypatch.setattr("portal.club.services.smtp_backend", lambda cfg: Failing())
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    assert services.send_test_mail("mia@example.org") == "kaputt"


def test_no_audit_entry_without_changes(users, client_for):
    client = client_for("club_admin")
    _post(client)
    _post(client)
    assert AuditEntry.objects.filter(action="mail_settings").count() == 1
    _post(client, password="neu")
    assert AuditEntry.objects.filter(action="mail_settings").count() == 2


def test_test_mail_unreadable_password(settings):
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.set_password("geheim")
    cfg.save()
    settings.SECRET_KEY = "anderer-schluessel"
    assert services.send_test_mail("mia@example.org") == services.MAIL_PASSWORD_UNREADABLE


def test_home_hint_says_unreadable_password(users, client_for, settings):
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.set_password("geheim")
    cfg.save()
    settings.SECRET_KEY = "anderer-schluessel"
    page = client_for("club_admin").get("/").text
    assert services.MAIL_PASSWORD_UNREADABLE in page and UNCONFIGURED not in page
