import smtplib

import pytest
from django.core import mail

from portal.club.mail import PortalEmailBackend, smtp_backend
from portal.club.models import Club, MailSecurity, MailSettings
from portal.club.services import mail_sender

pytestmark = pytest.mark.django_db


def _configured() -> MailSettings:
    cfg = MailSettings.load()
    cfg.host, cfg.from_address = "smtp.example.org", "portal@musterstadt.example"
    cfg.save()
    return cfg


def _message() -> mail.EmailMessage:
    return mail.EmailMessage("Hallo", "Geheimer Text", "portal@musterstadt.example", ["mia@example.org"])


def test_password_round_trip():
    cfg = MailSettings.load()
    cfg.set_password("geheim")
    cfg.save()
    assert "geheim" not in cfg.password_encrypted
    assert MailSettings.load().get_password() == "geheim"


def test_password_unreadable_after_secret_key_change(settings):
    cfg = _configured()
    cfg.set_password("geheim")
    cfg.save()
    assert cfg.is_configured
    settings.SECRET_KEY = "anders"
    assert cfg.get_password() is None
    assert cfg.is_configured is False


def test_is_configured_needs_host_and_sender():
    assert MailSettings.load().is_configured is False
    assert _configured().is_configured is True


@pytest.mark.parametrize(
    ("security", "tls", "ssl"),
    [(MailSecurity.STARTTLS, True, False), (MailSecurity.SSL, False, True), (MailSecurity.NONE, False, False)],
)
def test_smtp_backend_options(security, tls, ssl):
    cfg = _configured()
    cfg.security, cfg.port, cfg.username = security, 465, "benutzer"
    cfg.set_password("geheim")
    backend = smtp_backend(cfg)
    assert (backend.use_tls, backend.use_ssl) == (tls, ssl)
    assert (backend.host, backend.port, backend.username, backend.password) == (
        "smtp.example.org",
        465,
        "benutzer",
        "geheim",
    )
    assert backend.timeout == 20


def test_test_mail_dir_wins(settings, tmp_path, monkeypatch):
    settings.TEST_MAIL_DIR = tmp_path
    _configured()
    monkeypatch.setattr(smtplib.SMTP, "__init__", lambda *a, **k: pytest.fail("SMTP benutzt"))
    assert PortalEmailBackend().send_messages([_message()]) == 1
    assert len(list(tmp_path.iterdir())) == 1


def test_configured_uses_smtp(monkeypatch):
    _configured()
    sent = []
    monkeypatch.setattr(
        "django.core.mail.backends.smtp.EmailBackend.send_messages", lambda self, msgs: sent.append(self.host) or 1
    )
    assert PortalEmailBackend().send_messages([_message()]) == 1
    assert sent == ["smtp.example.org"]


def test_unconfigured_drops_with_warning(settings, caplog):
    settings.DEBUG = False
    settings.TEST_MAIL_DIR = None
    with caplog.at_level("WARNING"):
        assert PortalEmailBackend().send_messages([_message()]) == 0
    assert "Hallo" in caplog.text
    assert "mia@example.org" in caplog.text
    assert "Geheimer Text" not in caplog.text


def test_debug_without_settings_uses_console(settings, capsys):
    settings.DEBUG = True
    settings.TEST_MAIL_DIR = None
    PortalEmailBackend().send_messages([_message()])
    assert "Geheimer Text" in capsys.readouterr().out


@pytest.mark.parametrize("error", [OSError("Server nicht erreichbar"), smtplib.SMTPException("Abgelehnt")])
@pytest.mark.parametrize("fail_silently", [False, True])
def test_transport_error_is_logged_not_raised(monkeypatch, caplog, error, fail_silently):
    _configured()

    def boom(*args, **kwargs):
        raise error

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    with caplog.at_level("ERROR"):
        assert PortalEmailBackend(fail_silently=fail_silently).send_messages([_message()]) == 0
    assert "Hallo" in caplog.text
    assert "mia@example.org" in caplog.text
    assert "Geheimer Text" not in caplog.text


def test_mail_sender_uses_from_address():
    club = Club.load()
    club.mail_sender_name = "TSV Musterstadt"
    club.save()
    cfg = MailSettings.load()
    cfg.from_address = "portal@musterstadt.example"
    cfg.save()
    assert mail_sender() == "TSV Musterstadt <portal@musterstadt.example>"


def test_mail_sender_fallback():
    assert mail_sender().endswith("<portal@localhost>")


def test_backend_swallows_non_ascii_credentials(monkeypatch, caplog):
    cfg = _configured()
    cfg.username = "portal"
    cfg.set_password("Passwört-2026")
    cfg.save()

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def login(self, user, password):
            password.encode("ascii")  # wie smtplib bei AUTH

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    monkeypatch.setattr("django.core.mail.backends.smtp.smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("django.core.mail.backends.smtp.smtplib.SMTP_SSL", FakeSMTP)
    assert PortalEmailBackend().send_messages([_message()]) == 0
    assert "Mail-Versand fehlgeschlagen" in caplog.text


def test_backend_swallows_invalid_hostname(monkeypatch, caplog):
    _configured()

    def failing(self, email_messages):
        raise UnicodeError("label empty or too long")

    monkeypatch.setattr("django.core.mail.backends.smtp.EmailBackend.send_messages", failing)
    assert PortalEmailBackend().send_messages([_message()]) == 0
    assert "Mail-Versand fehlgeschlagen" in caplog.text
