"""Technische Verwaltung: Einstellungen, Kündigungsregeln und Tarife nur ansehen; ändern nur Vereinsleiter im
Portal (Vereinsadministratoren haben Zugang zur technischen Verwaltung)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.urls import reverse

from portal.membership.models import MembershipSettings, NoticeRule, Tariff

pytestmark = pytest.mark.django_db


@pytest.fixture
def root(users, client):
    user = users["club_admin"]
    user.is_staff = user.is_superuser = True
    user.save()
    client.force_login(user)
    return client


def test_admin_cannot_add_change_or_delete(root):
    items = {
        "membershipsettings": MembershipSettings.load(),
        "noticerule": NoticeRule.objects.create(months=3),
        "tariff": Tariff.objects.create(name="Erwachsene", amount=Decimal("60")),
    }
    for name, item in items.items():
        change = reverse(f"admin:membership_{name}_change", args=[item.pk])
        page = root.get(change)
        assert page.status_code == 200, name
        assert 'name="_save"' not in page.content.decode(), name
        assert root.post(change, {"name": "Geändert", "months": "5"}).status_code == 403, name
        assert root.get(reverse(f"admin:membership_{name}_add")).status_code == 403, name
        assert root.post(reverse(f"admin:membership_{name}_delete", args=[item.pk]), {"post": "yes"}).status_code == 403
    assert NoticeRule.objects.get().months == 3
    assert Tariff.objects.get().name == "Erwachsene"
    assert MembershipSettings.objects.exists()


def test_request_admin_shows_bank_data_masked(root, turnen):
    from portal.membership.models import MembershipRequest, RequestItem

    tariff = Tariff.objects.create(name="Erwachsene", amount=Decimal("60"))
    found = MembershipRequest(applicant={"first_name": "Erika", "last_name": "Neu"}, email="erika@example.org")
    found.set_bank("Kontoinhaberin Beispiel", "DE89370400440532013000")
    found.save()
    item = RequestItem.objects.create(request=found, tariff=tariff)
    page = root.get(reverse("admin:membership_membershiprequest_change", args=[found.pk])).content.decode()
    assert "•••• 3000" in page
    assert "DE89370400440532013000" not in page and "Kontoinhaberin" not in page
    assert root.get(reverse("admin:membership_membershiprequest_add")).status_code == 403
    assert root.post(reverse("admin:membership_requestitem_delete", args=[item.pk]), {"post": "yes"}).status_code == 403


def test_mandate_admin_shows_bank_data_masked(root, person):
    from datetime import date

    from portal.membership.models import Mandate, MandateKind, TariffAssignment

    mandate = Mandate(person=person, reference="M-2026-00001", granted_on=date(2026, 1, 1), kind=MandateKind.REQUEST)
    mandate.set_bank("Kontoinhaberin Beispiel", "DE89370400440532013000")
    mandate.save()
    page = root.get(reverse("admin:membership_mandate_change", args=[mandate.pk])).content.decode()
    assert "•••• 3000" in page and "M-2026-00001" in page
    assert "DE89370400440532013000" not in page and "Kontoinhaberin" not in page
    assert root.get(reverse("admin:membership_mandate_add")).status_code == 403
    assert root.post(reverse("admin:membership_mandate_delete", args=[mandate.pk]), {"post": "yes"}).status_code == 403
    tariff = Tariff.objects.create(name="Erwachsene", amount=Decimal("60"))
    assigned = TariffAssignment.objects.create(person=person, tariff=tariff, since=date(2026, 1, 1))
    assert root.get(reverse("admin:membership_tariffassignment_change", args=[assigned.pk])).status_code == 200
    assert root.get(reverse("admin:membership_mandatenumber_changelist")).status_code == 200
