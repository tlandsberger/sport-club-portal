"""Einstellungen der Mitgliedschaft: Gläubiger-ID, Mandatstext, „Mitgliedsanträge annehmen“ (``membership.config``)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from portal.club.models import Club, MailSettings
from portal.core.models import AuditEntry
from portal.membership import config
from portal.membership.models import AgeMode, Interval, MembershipSettings, NoticePeriod, NoticeRule, Tariff

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("raw", ["DE98ZZZ09999999999", "de98 zzz0 9999 9999 99", " DE98ZZZ09999999999 "])
def test_creditor_id_validation_accepts(raw):
    assert config.normalize_creditor_id(raw) == "DE98ZZZ09999999999"


@pytest.mark.parametrize(
    "raw",
    [
        "DE97ZZZ09999999999",  # falsche Prüfziffer
        "DE98ZZZ0999999999",  # zu kurz
        "AT98ZZZ09999999999",  # kein deutsches Format
        "DE98ZZZ0999999999X",  # Buchstabe in der Kennung
        "irgendwas",
    ],
)
def test_creditor_id_validation(raw):
    with pytest.raises(ValidationError):
        config.normalize_creditor_id(raw)


def test_save_sepa_normalizes_and_logs(users):
    config.save_sepa(
        creditor_id="de98 zzz0 9999 9999 99", mandate_text=config.DEFAULT_MANDATE_TEXT, by=users["club_head"]
    )
    stored = MembershipSettings.load()
    assert stored.creditor_id == "DE98ZZZ09999999999"
    entry = AuditEntry.objects.filter(area="membership", action="settings_change").get()
    assert entry.changes["Gläubiger-ID"] == ["", "DE98ZZZ09999999999"]
    with pytest.raises(ValidationError):
        config.save_sepa(creditor_id="DE98ZZZ09999999999", mandate_text="Gläubiger {Unbekannt}", by=None)


def test_render_mandate_text():
    text = config.render_mandate_text(
        "Ich ermächtige {Verein} ({Gläubiger-ID}), Mandat {Mandatsreferenz}.",
        creditor_id="DE98ZZZ09999999999",
        club_name="TSV Musterstadt",
        reference="M-2027-00001",
    )
    assert text == "Ich ermächtige TSV Musterstadt (DE98ZZZ09999999999), Mandat M-2027-00001."
    rendered = config.render_mandate_text(
        config.DEFAULT_MANDATE_TEXT, creditor_id="DE98ZZZ09999999999", club_name="TSV Musterstadt", reference="R"
    )
    assert "{" not in rendered and "TSV Musterstadt" in rendered and "DE98ZZZ09999999999" in rendered


def test_defaults_after_update():
    stored = MembershipSettings.load()
    assert stored.accepting is False
    assert stored.age_mode == AgeMode.YEAR
    assert stored.mandate_text == config.DEFAULT_MANDATE_TEXT
    assert stored.creditor_id == ""


def test_accepting_requires_prerequisites(users, turnen):
    head = users["club_head"]
    with pytest.raises(ValidationError) as problem:
        config.save_settings(accepting=True, age_mode=AgeMode.YEAR, by=head)
    assert problem.value.messages == [
        config.MISSING_CREDITOR_ID,
        config.MISSING_CLUB_TARIFF,
        config.MISSING_PRIVACY_URL,
        config.MISSING_NOTICE_RULE,
        config.MISSING_MAIL,
    ]
    assert not MembershipSettings.load().accepting
    mail_settings = MailSettings.load()
    mail_settings.host, mail_settings.from_address = "smtp.example.org", "verein@example.org"
    mail_settings.save()
    stored = MembershipSettings.load()
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.save()
    club = Club.load()
    club.privacy_url = "https://example.org/datenschutz"
    club.save()
    # Ein inaktiver Vereinstarif und ein Abteilungstarif reichen nicht.
    Tariff.objects.create(name="Alt", amount=Decimal("10"), interval=Interval.YEARLY, is_active=False)
    Tariff.objects.create(department=turnen, name="Turnen", amount=Decimal("1"))
    # Abweichende Kündigungsregeln einer Abteilung ersetzen die des Vereins nicht.
    NoticeRule.objects.create(department=turnen, months=1, period=NoticePeriod.MONTH)
    assert config.missing_prerequisites() == [config.MISSING_CLUB_TARIFF, config.MISSING_NOTICE_RULE]
    Tariff.objects.create(name="Erwachsene", amount=Decimal("60"), interval=Interval.YEARLY)
    assert config.missing_prerequisites() == [config.MISSING_NOTICE_RULE]
    NoticeRule.objects.create(department=None, months=3, period=NoticePeriod.QUARTER)
    assert config.missing_prerequisites() == []
    config.save_settings(accepting=True, age_mode=AgeMode.BIRTHDATE, by=head)
    stored = MembershipSettings.load()
    assert stored.accepting and stored.age_mode == AgeMode.BIRTHDATE
    entry = AuditEntry.objects.filter(area="membership", action="settings_change").get()
    assert entry.changes["Mitgliedsanträge annehmen"] == [False, True]
    # Ausschalten geht immer.
    stored.creditor_id = ""
    stored.save()
    config.save_settings(accepting=False, age_mode=AgeMode.YEAR, by=head)
    assert not MembershipSettings.load().accepting
