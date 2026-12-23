"""Einwilligung und Widerruf auf Papier erfassen (Spec 5.4: Leiter und Administratoren, es ist keine Freigabe)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from portal.compliance import catalog, consents
from portal.compliance.models import Audience, Channel, ConsentRecord
from portal.core.models import AuditEntry
from portal.events.tests import factories as f

from .test_consents import TEXT, consent, grown, stand

pytestmark = pytest.mark.django_db

NOT_STANDING = "gilt nicht als Stand, es gibt einen jüngeren Eintrag"


def url(made, person):
    return reverse("compliance_consent_paper", args=[made.pk, person.pk])


def said(response):
    return " ".join(str(message) for message in get_messages(response.wsgi_request))


def post(client, made, person, granted, day=None, query=""):
    day = day or timezone.localdate()
    return client.post(url(made, person) + query, {"given_on": day.isoformat(), "granted": "1" if granted else "0"})


def backdate(made, days=30):
    version = catalog.current_version(made)
    version.created_at = timezone.now() - timedelta(days=days)
    version.save(update_fields=["created_at"])


def test_paper_grant_and_withdraw(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, _ = grown(turnen, "Jana")
    admin = users["turnen_admin"]
    client = f.client_of(admin)
    page = client.get(url(made, person))
    assert page.status_code == 200 and "Auf Papier erfassen" in page.content.decode()

    day = timezone.localdate() - timedelta(days=3)
    overview = reverse("compliance_overview", args=[turnen.pk])
    response = post(client, made, person, True, day, f"?next={overview}")
    assert response.status_code == 302 and response.url == f"{url(made, person)}?next={overview}"
    record = ConsentRecord.objects.get()
    assert (record.channel, record.granted, record.recorded_by) == (Channel.PAPER, True, admin)
    assert record.recorded_by_name == admin.person.display_name
    assert timezone.localtime(record.recorded_at).date() == day

    response = post(client, made, person, False, query=f"?next={overview}")
    assert response.status_code == 302 and "jüngeren" not in said(response)
    assert stand(person, made) == "declined"
    content = client.get(response.url).content.decode()
    assert "widerrufen" in content and f"erfasst von {admin.person.display_name}" in content
    assert f"{day:%d.%m.%Y}" in content and f'href="{overview}"' in content
    assert "widerrufen" in AuditEntry.objects.filter(person_id=person.pk).latest("pk").summary


def test_paper_next_is_checked(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    person, _ = grown(turnen)
    client = f.client_of(users["turnen_head"])
    content = client.get(url(made, person) + "?next=https://example.org/").content.decode()
    assert "https://example.org/" not in content


def test_paper_rejects_future_and_missing_choice(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    person, _ = grown(turnen)
    client = f.client_of(users["turnen_head"])
    response = post(client, made, person, True, timezone.localdate() + timedelta(days=1))
    assert response.status_code == 200 and "in der Zukunft" in response.content.decode()
    response = client.post(url(made, person), {"given_on": timezone.localdate().isoformat()})
    assert response.status_code == 200 and not ConsentRecord.objects.exists()


def test_backdated_entry_behind_newer_one(users, turnen):
    """Ein rückdatierter Eintrag, der nicht der Stand wird, widerruft nichts und sagt das auch."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    response = post(f.client_of(users["turnen_head"]), made, person, False, timezone.localdate() - timedelta(days=5))
    assert response.status_code == 302 and NOT_STANDING in said(response)
    assert stand(person, made) == "granted"
    summary = AuditEntry.objects.filter(person_id=person.pk).latest("pk").summary
    assert "abgelehnt" in summary and "widerrufen" not in summary and NOT_STANDING in summary
    assert TEXT not in summary


def test_backdated_entry_before_content_change(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    catalog.add_version(made, "Neuer Zweck", True, None)
    person, _ = grown(turnen)
    response = post(f.client_of(users["turnen_head"]), made, person, True, timezone.localdate() - timedelta(days=10))
    assert "gilt nicht als Stand, der Text hat sich seither geändert" in said(response)
    assert stand(person, made) == "open"


def test_paper_rights_department_persons(users, child, turnen, athletics):
    """Sicht vor Recht: 404 außerhalb der Sicht, 403 sichtbar ohne Recht; Vereinsvorlage nur für eigene Personen."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    club = consent(None, [Audience.DEPARTMENT_MEMBERS], "Verein")
    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        assert f.client_of(users[name]).get(url(made, child)).status_code == 200
        assert f.client_of(users[name]).get(url(club, child)).status_code == 200
    # Die Vertretung sieht das Kind, erfasst aber kein Papier.
    assert f.client_of(users["parent"]).get(url(made, child)).status_code == 403
    assert post(f.client_of(users["parent"]), made, child, True).status_code == 403
    assert f.client_of(users["athletics_member"]).get(url(made, child)).status_code == 404
    assert post(f.client_of(users["athletics_member"]), made, child, True).status_code == 404
    other = users["athletics_member"].person
    for name in ("turnen_head", "turnen_admin"):
        assert f.client_of(users[name]).get(url(club, other)).status_code in (403, 404)
        assert post(f.client_of(users[name]), club, other, True).status_code in (403, 404)
    assert not ConsentRecord.objects.exists()


def test_paper_unrelated_person_is_404(users, turnen, athletics):
    made = consent(athletics, [Audience.DEPARTMENT_MEMBERS])
    person, _ = grown(turnen)
    # Die Vorlage betrifft die Person nicht und es gibt keinen Eintrag.
    assert f.client_of(users["club_head"]).get(url(made, person)).status_code == 404


def test_paper_retired_consent_only_withdraws(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    made.is_active = False
    made.save()
    client = f.client_of(users["turnen_head"])
    content = client.get(url(made, person)).content.decode()
    assert 'value="0"' in content and 'value="1"' not in content
    assert post(client, made, person, False).status_code == 302
    content = client.get(url(made, person)).content.decode()
    assert "widerrufen" in content and 'name="given_on"' not in content


def labels(person, made):
    """Verlauf, der älteste zuerst."""
    return [row.label for row in reversed(consents.history(person, [made])[made.pk])]


def test_backdated_grant_turns_following_decline_into_withdrawal(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, user = grown(turnen)
    consents.answer(person, made, False, user, read_version=1)
    assert labels(person, made) == ["abgelehnt"]
    consents.record_paper(person, made, True, users["turnen_head"], timezone.localdate() - timedelta(days=5))
    assert labels(person, made) == ["eingewilligt", "widerrufen"]


def test_backdated_decline_takes_over_the_withdrawal(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, user = grown(turnen)
    head, today = users["turnen_head"], timezone.localdate()
    consents.record_paper(person, made, True, head, today - timedelta(days=10))
    consents.answer(person, made, False, user, read_version=1)
    assert labels(person, made) == ["eingewilligt", "widerrufen"]
    consents.record_paper(person, made, False, head, today - timedelta(days=5))
    assert labels(person, made) == ["eingewilligt", "widerrufen", "abgelehnt"]


def test_decline_after_content_change_is_no_withdrawal(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    catalog.add_version(made, TEXT + " neu", True, None)
    consents.answer(person, made, False, user, read_version=2)
    assert labels(person, made) == ["eingewilligt", "abgelehnt"]


# Kein zweiter Eintrag bei schon erreichtem Stand


def test_paper_same_slip_again_adds_nothing(users, turnen):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, _ = grown(turnen)
    client = f.client_of(users["turnen_head"])
    for day in (timezone.localdate() - timedelta(days=3), timezone.localdate()):
        client.get(post(client, made, person, True, day).url)  # Meldung abholen
        response = post(client, made, person, True, day)
        assert response.status_code == 302 and "ist schon so gespeichert" in said(response)
        client.get(response.url)
    # Zwei Zettel mit verschiedenem Datum, je einmal gespeichert und protokolliert.
    assert ConsentRecord.objects.count() == 2
    assert AuditEntry.objects.filter(action__startswith="consent_").count() == 2


def test_later_signature_with_same_answer_is_kept(users, turnen):
    """Die jüngere Unterschrift zählt auch, wenn ein älterer Zettel erst danach nachgetragen wird."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made, 120)
    person, _ = grown(turnen)
    head = users["turnen_head"]
    today = timezone.localdate()
    for granted, days in ((False, 90), (False, 30), (True, 60)):
        consents.record_paper(person, made, granted, head, today - timedelta(days=days))
    assert stand(person, made) == "declined"
    assert [row.record.granted for row in consents.history(person, [made])[made.pk]] == [False, True, False]


def test_backdated_no_submitted_twice_adds_one_entry(users, turnen):
    """Auch ein Zettel, der nicht der Stand ist, wird nur einmal gespeichert."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    head = users["turnen_head"]
    today = timezone.localdate()
    consents.record_paper(person, made, True, head, today - timedelta(days=10))
    first = consents.record_paper(person, made, False, head, today - timedelta(days=5))
    again = consents.record_paper(person, made, False, head, today - timedelta(days=5))
    assert again.pk == first.pk and again.unchanged
    assert ConsentRecord.objects.filter(granted=False).count() == 1


def test_backdated_no_between_two_yes_is_a_withdrawal(users, turnen):
    """Verlauf und Protokoll nennen den nachgetragenen Eintrag gleich, auch wenn er nicht der Stand wird."""
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    backdate(made)
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    client = f.client_of(users["turnen_head"])
    post(client, made, person, True, timezone.localdate() - timedelta(days=10))
    response = post(client, made, person, False, timezone.localdate() - timedelta(days=5))
    assert NOT_STANDING in said(response)
    assert [row.label for row in consents.history(person, [made])[made.pk]] == [
        "eingewilligt",
        "widerrufen",
        "eingewilligt",
    ]
    summary = AuditEntry.objects.filter(person_id=person.pk).latest("pk").summary
    assert "widerrufen" in summary and "abgelehnt" not in summary and NOT_STANDING in summary
