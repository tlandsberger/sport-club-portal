"""Seiten „Verein“ → „Mitgliedschaft“: Reiter, Rechte, Einstellungen, Link und QR-Code zum Antragsformular."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.conf import settings
from django.test import Client
from django.urls import reverse

from portal.club.models import Club, MailSettings
from portal.core.models import AuditEntry
from portal.membership.models import AgeMode, Interval, MembershipSettings, NoticeRule, Tariff

pytestmark = pytest.mark.django_db

TABS = [
    "membership_requests",
    "membership_resignations",
    "membership_tariffs",
    "membership_notice_rules",
    "membership_sepa",
    "membership_settings",
]


def _posts(turnen) -> list[tuple[str, list, dict]]:
    return [
        ("membership_settings", [], {"age_mode": AgeMode.BIRTHDATE}),
        ("membership_sepa", [], {"creditor_id": "DE98ZZZ09999999999", "mandate_text": "Text {Verein}"}),
        ("membership_notice_rules", [], {"months": "3", "period": "quarter", "text": "Zum Quartalsende."}),
        ("membership_notice_rule_department", [turnen.pk], {"months": "1", "period": "month", "text": ""}),
        (
            "membership_tariff_new",
            [],
            {"department": "", "name": "Erwachsene", "amount": "60,00", "interval": "yearly", "is_active": "on"},
        ),
    ]


@pytest.mark.parametrize("url_name", TABS)
def test_tabs_visible_for_club_managers_only(users, client_for, url_name):
    url = reverse(url_name)
    assert client_for("club_head").get(url).status_code == 200
    assert client_for("club_admin").get(url).status_code == 200
    for name in ("turnen_head", "turnen_admin", "trainer", "parent", "athletics_member"):
        assert client_for(name).get(url).status_code == 404, name
    assert Client().get(url).status_code == 302


def test_only_club_head_edits(users, client_for, turnen):
    for url_name, args, data in _posts(turnen):
        url = reverse(url_name, args=args)
        assert client_for("club_admin").post(url, data).status_code == 403, url_name
        assert client_for("turnen_head").post(url, data).status_code == 404, url_name
    assert not NoticeRule.objects.exists() and not Tariff.objects.exists()
    assert MembershipSettings.load().creditor_id == ""
    head = client_for("club_head")
    for url_name, args, data in _posts(turnen):
        response = head.post(reverse(url_name, args=args), data)
        assert response.status_code == 302, (url_name, response.content.decode()[:2000])
    stored = MembershipSettings.load()
    assert stored.creditor_id == "DE98ZZZ09999999999" and stored.age_mode == AgeMode.BIRTHDATE
    assert NoticeRule.objects.get(department=None).months == 3
    assert NoticeRule.objects.get(department=turnen).months == 1
    assert Tariff.objects.get().amount == Decimal("60.00")
    assert AuditEntry.objects.filter(area="membership").count() == 5


def test_admin_sees_forms_read_only(users, client_for):
    page = client_for("club_admin").get(reverse("membership_settings")).content.decode()
    assert "disabled" in page and "Speichern" not in page
    assert client_for("club_admin").get(reverse("membership_tariff_new")).status_code == 403
    assert "Speichern" in client_for("club_head").get(reverse("membership_settings")).content.decode()


def test_tariff_edit_and_department_rule_delete(users, client_for, turnen):
    head = client_for("club_head")
    item = Tariff.objects.create(name="Erwachsene", amount=Decimal("60"), interval=Interval.YEARLY)
    url = reverse("membership_tariff_edit", args=[item.pk])
    assert client_for("club_admin").get(url).status_code == 403
    assert client_for("turnen_head").get(url).status_code == 404
    data = {"department": str(turnen.pk), "name": "Turnen", "amount": "12", "interval": "monthly", "is_active": "on"}
    assert head.post(url, data).status_code == 302
    item.refresh_from_db()
    assert item.department == turnen and item.interval == Interval.MONTHLY and item.amount == Decimal("12")
    assert head.get(reverse("membership_tariff_edit", args=[999])).status_code == 404
    page = head.get(reverse("membership_tariffs")).content.decode()
    assert "Turnen" in page and "12,00" in page
    rule = NoticeRule.objects.create(department=turnen, months=2, period="month")
    delete = reverse("membership_notice_rule_delete", args=[turnen.pk])
    assert client_for("club_admin").post(delete).status_code == 403
    assert head.post(delete).status_code == 302
    assert not NoticeRule.objects.filter(pk=rule.pk).exists()


def test_accepting_requires_prerequisites_on_page(users, client_for):
    head = client_for("club_head")
    response = head.post(reverse("membership_settings"), {"accepting": "on", "age_mode": AgeMode.YEAR})
    assert response.status_code == 200
    page = response.content.decode()
    assert "Gläubiger-ID" in page and "Vereinstarif" in page and "Datenschutzerklärung" in page
    assert "Kündigungsregeln des Vereins" in page
    assert not MembershipSettings.load().accepting
    stored = MembershipSettings.load()
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.save()
    club = Club.load()
    club.privacy_url = "https://example.org/datenschutz"
    club.save()
    Tariff.objects.create(name="Erwachsene", amount=Decimal("60"), interval=Interval.YEARLY)
    NoticeRule.objects.create(department=None, months=3, period="quarter")
    response = head.post(reverse("membership_settings"), {"accepting": "on", "age_mode": AgeMode.YEAR})
    assert response.status_code == 200 and "E-Mail-Versand ist noch nicht eingerichtet" in response.content.decode()
    mail_settings = MailSettings.load()
    mail_settings.host, mail_settings.from_address = "smtp.example.org", "verein@example.org"
    mail_settings.save()
    response = head.post(reverse("membership_settings"), {"accepting": "on", "age_mode": AgeMode.YEAR})
    assert response.status_code == 302
    assert MembershipSettings.load().accepting


def test_invalid_creditor_id_on_page(users, client_for):
    response = client_for("club_head").post(
        reverse("membership_sepa"), {"creditor_id": "DE00ZZZ09999999999", "mandate_text": "Text"}
    )
    assert response.status_code == 200
    assert MembershipSettings.load().creditor_id == ""


def test_apply_link_and_qr(users, client_for):
    page = client_for("club_head").get(reverse("membership_settings")).content.decode()
    assert f"{settings.BASE_URL}{reverse('membership_apply')}" in page
    for kind, mime in (("svg", "image/svg+xml"), ("png", "image/png")):
        response = client_for("club_admin").get(reverse("membership_apply_qr", args=[kind]))
        assert response.status_code == 200 and response["Content-Type"] == mime
    assert client_for("club_head").get(reverse("membership_apply_qr", args=["gif"])).status_code == 404
    assert client_for("turnen_head").get(reverse("membership_apply_qr", args=["svg"])).status_code == 404
    download = client_for("club_head").get(reverse("membership_apply_qr", args=["png"]) + "?download=1")
    assert "attachment" in download["Content-Disposition"]


def test_apply_placeholder_public(db):
    assert reverse("membership_apply") == "/mitglied-werden/"
    response = Client().get(reverse("membership_apply"))
    assert response.status_code == 200
    assert "Zurzeit nehmen wir keine Anträge über das Portal an." in response.content.decode()


def test_concurrent_first_club_rule_is_form_error(users, client_for, monkeypatch):
    """Zwei Vereinsleiter speichern gleichzeitig die ersten Kündigungsregeln: Der zweite bekommt eine Meldung statt
    eines Fehlers 500."""
    from portal.membership import tariffs

    NoticeRule.objects.create(department=None, months=3, period="quarter")
    monkeypatch.setattr(tariffs, "club_notice_rule", lambda: NoticeRule(department=None))
    data = {"months": "1", "period": "month", "text": ""}
    response = client_for("club_head").post(reverse("membership_notice_rules"), data)
    assert response.status_code == 200
    assert "Für den Verein gibt es schon Kündigungsregeln." in response.content.decode()
    assert NoticeRule.objects.get(department=None).months == 3
