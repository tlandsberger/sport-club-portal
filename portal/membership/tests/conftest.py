"""Gemeinsame Bausteine der Tests der Mitgliedschaft."""

from __future__ import annotations

from decimal import Decimal

import pytest

from portal.club.models import Club, MailSettings
from portal.membership.models import Interval, MembershipSettings, NoticePeriod, NoticeRule, Tariff


@pytest.fixture
def open_club(turnen):
    """Antragsformular an: Gläubiger-ID, Datenschutzerklärung, Kündigungsregeln, Mail-Versand, Tarife für Verein und
    Turnen."""
    stored = MembershipSettings.load()
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.accepting = True
    stored.save()
    club = Club.load()
    club.privacy_url = "https://example.org/datenschutz"
    club.contact_email = "verein@example.org"
    club.save()
    mail_settings = MailSettings.load()
    mail_settings.host, mail_settings.from_address = "smtp.example.org", "verein@example.org"
    mail_settings.save()
    NoticeRule.objects.create(department=None, months=3, period=NoticePeriod.QUARTER, text="Kündigung zum Quartal.")
    return {
        "adult": Tariff.objects.create(name="Erwachsene", amount=Decimal("60"), interval=Interval.YEARLY, min_age=18),
        "youth": Tariff.objects.create(name="Jugend", amount=Decimal("30"), interval=Interval.YEARLY, max_age=17),
        "turnen": Tariff.objects.create(department=turnen, name="Turnen", amount=Decimal("5"), interval="monthly"),
    }
