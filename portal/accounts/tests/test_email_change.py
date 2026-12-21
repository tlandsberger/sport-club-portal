"""E-Mail-Adresse ändern: gilt erst nach Bestätigung, alte Adresse bekommt einen Hinweis, die Kontaktdaten der Person
ziehen auf Wunsch mit."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlparse

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from portal.accounts import services
from portal.accounts.models import EmailChange, User
from portal.accounts.tests.factories import PASSWORD, make_user
from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind

pytestmark = pytest.mark.django_db


@pytest.fixture
def anna() -> User:
    user = make_user("anna@example.org", first_name="Anna")
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def login(client, user):
    assert client.login(email=user.email, password=PASSWORD)
    return client


def confirm_link() -> str:
    [message] = [m for m in mail.outbox if m.subject.endswith("Neue E-Mail-Adresse bestätigen")]
    return next(line for line in message.body.splitlines() if "/zugang/e-mail/" in line).strip()


def test_change_needs_confirmation_and_notifies_old_address(client, anna, django_capture_on_commit_callbacks):
    login(client, anna)
    page = client.get(reverse("security")).content.decode()
    assert "In die Kontaktdaten der Person übernehmen" in page
    with django_capture_on_commit_callbacks(execute=True):
        client.post(reverse("email_change"), {"action": "change", "email": "Anna.Neu@Example.org", "sync_person": "on"})
    anna.refresh_from_db()
    assert anna.email == "anna@example.org"  # gilt erst nach Bestätigung
    assert mail.outbox[-1].to == ["anna.neu@example.org"]
    assert "anna.neu@example.org" in client.get(reverse("security")).content.decode()
    path = urlparse(confirm_link()).path
    assert client.get(path).status_code == 200  # bloßes Öffnen ändert nichts
    anna.refresh_from_db()
    assert anna.email == "anna@example.org"
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(path)
    assert response.url == reverse("security")
    anna.refresh_from_db()
    assert anna.email == "anna.neu@example.org"
    assert list(EmailAddress.objects.filter(user=anna).values_list("email", flat=True)) == ["anna.neu@example.org"]
    assert Person.objects.get(pk=anna.person_id).email == "anna.neu@example.org"
    assert AuditEntry.objects.filter(action="person_update", person_id=anna.person_id).exists()
    [notice] = mail.outbox
    assert notice.to == ["anna@example.org"] and "anna.neu@example.org" in notice.body
    assert not EmailChange.objects.exists()
    assert AuditEntry.objects.filter(action="email_changed", user_id=anna.pk, person_id=anna.person_id).exists()
    assert client.post(path).status_code == 410  # Link nur einmal


def test_person_data_stays_without_checkbox(anna, rf):
    change = services.request_email_change(anna, "neu@example.org", anna, sync_person=False)
    services.confirm_email_change(change, rf.get("/"))
    assert Person.objects.get(pk=anna.person_id).email == "anna@example.org"


def test_rejects_taken_same_and_expired(anna, rf):
    make_user("ben@example.org")
    with pytest.raises(services.EmailChangeError, match="anderen Benutzer"):
        services.request_email_change(anna, "BEN@example.org", anna)
    with pytest.raises(services.EmailChangeError, match="aktuelle"):
        services.request_email_change(anna, "anna@example.org", anna)
    change = services.request_email_change(anna, "neu@example.org", anna)
    change.expires_at = timezone.now() - timedelta(minutes=1)
    change.save()
    with pytest.raises(services.EmailChangeError, match="abgelaufen"):
        services.confirm_email_change(change, rf.get("/"))
    assert services.pending_email_change(anna) is None


def test_cancel(client, anna):
    login(client, anna)
    client.post(reverse("email_change"), {"action": "change", "email": "neu@example.org"})
    client.post(reverse("email_change"), {"action": "cancel"})
    assert not EmailChange.objects.exists()


def test_club_head_changes_email_of_others_with_confirmation(client, anna, django_capture_on_commit_callbacks):
    head = make_user("leitung@example.org", RoleKind.CLUB_HEAD, first_name="Leitung")
    login(client, head)
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("user_email_change", args=[anna.pk]),
            {"action": "change", "email": "neu@example.org", "weiter": "/personen/1/"},
        )
    assert response.url == "/personen/1/#e-mail"
    change = EmailChange.objects.get()
    assert change.requested_by == head and not change.sync_person
    assert "Leitung" in mail.outbox[-1].body  # wer die Adresse eingetragen hat
    anna.refresh_from_db()
    assert anna.email == "anna@example.org"
    # Vereinsadministratoren nur durch Vereinsadministratoren
    admin = make_user("admin@example.org", RoleKind.CLUB_ADMIN)
    client.post(reverse("user_email_change", args=[admin.pk]), {"action": "change", "email": "x@example.org"})
    assert not EmailChange.objects.filter(user=admin).exists()
    login(client, anna)
    response = client.post(reverse("user_email_change", args=[head.pk]), {"action": "change", "email": "y@example.org"})
    assert response.status_code == 404  # Person außerhalb der Sicht


def test_manager_changes_email_of_others_and_person_contact(client, anna, rf, django_capture_on_commit_callbacks):
    head = make_user("leitung@example.org", RoleKind.CLUB_HEAD, first_name="Leitung")
    login(client, head)
    with django_capture_on_commit_callbacks(execute=True):
        client.post(
            reverse("user_email_change", args=[anna.pk]),
            {"action": "change", "email": "anna.neu@example.org", "sync_person": "on"},
        )
    change = EmailChange.objects.get()
    assert change.sync_person and change.requested_by == head
    with django_capture_on_commit_callbacks(execute=True):
        services.confirm_email_change(change, rf.get("/"))
    anna.refresh_from_db()
    assert anna.email == "anna.neu@example.org"
    assert Person.objects.get(pk=anna.person_id).email == "anna.neu@example.org"
    entry = AuditEntry.objects.get(action="person_update", person_id=anna.person_id)
    assert entry.actor == head and entry.changes == {"E-Mail": ["anna@example.org", "anna.neu@example.org"]}


def test_confirm_without_request_sends_notice(anna, django_capture_on_commit_callbacks):
    """Bestätigung ohne Anfrage (kein Browser, keine IP): Hinweis an die alte Adresse trotzdem, ohne leere Angaben."""
    change = services.request_email_change(anna, "anna.neu@example.org", anna)
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        services.confirm_email_change(change)
    [notice] = mail.outbox
    assert notice.to == ["anna@example.org"] and "anna.neu@example.org" in notice.body
    assert "IP-Adresse" not in notice.body and "Browser:" not in notice.body
