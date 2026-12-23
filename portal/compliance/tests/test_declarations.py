"""Erklärungen abgeben, auf Papier erfassen und löschen (Spec 5.3)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from portal.billing.models import Claim, ClaimStatus
from portal.club.models import Club
from portal.compliance import catalog, declarations, rights, status
from portal.compliance.models import Audience, Channel, Cycle, Declaration, Feature, Kind
from portal.core.models import AuditEntry
from portal.events import services as event_services
from portal.events.tests import factories as f
from portal.people.models import RoleAssignment, RoleKind

pytestmark = pytest.mark.django_db


def template(department=None, name="Ehrenkodex", cycle=Cycle.ONCE, feature=Feature.NONE):
    data = {
        "kind": Kind.DECLARATION,
        "name": name,
        "audience": [Audience.TRAINERS],
        "cycle": cycle,
        "feature": feature,
    }
    made = catalog.create_template(department, data, None)
    catalog.add_version(made, "Ich verhalte mich fair.", True, None)
    return made


def adult():
    return date(timezone.localdate().year - 30, 1, 1)


def minor():
    return date(timezone.localdate().year - 15, 1, 1)


def trainer(department, birth=None, first="Theo"):
    person = f.member(department, first=first, birth=birth or adult())
    f.role(person, RoleKind.TRAINER, department)
    return person


def leader(department):
    person = f.member(department, first="Lea", birth=adult())
    f.role(person, RoleKind.DEPARTMENT_HEAD, department)
    return f.user_of(person)


def state_of(person, made, today=None):
    return next(e.state for e in status.for_person(person, today) if e.template.pk == made.pk)


def url(made, person, name="compliance_declaration"):
    return reverse(name, args=[made.pk, person.pk])


def test_give_once_and_yearly(turnen):
    once, yearly = template(turnen), template(turnen, "Pauschale", Cycle.YEARLY)
    person = trainer(turnen)
    user = f.user_of(person)
    first = declarations.give(person, once, user)
    second = declarations.give(person, yearly, user)
    assert (first.year, second.year) == (None, timezone.localdate().year)
    assert (first.channel, first.given_by, first.given_by_name) == (Channel.PORTAL, user, person.display_name)
    assert state_of(person, once) == state_of(person, yearly) == status.State.VALID
    for made in (once, yearly):
        with pytest.raises(declarations.DeclarationError):
            declarations.give(person, made, user)
    assert Declaration.objects.count() == 2


@pytest.mark.parametrize(
    ("moment", "year"),
    [
        (datetime(2027, 12, 31, 22, 30, tzinfo=UTC), 2027),  # 31.12. 23:30 Uhr Ortszeit
        (datetime(2027, 12, 31, 23, 30, tzinfo=UTC), 2028),  # 01.01. 00:30 Uhr Ortszeit
    ],
)
def test_yearly_declaration_by_local_year(turnen, monkeypatch, moment, year):
    made = template(turnen, cycle=Cycle.YEARLY)
    person = trainer(turnen)
    user = f.user_of(person)
    monkeypatch.setattr(timezone, "now", lambda: moment)
    assert declarations.give(person, made, user).year == year
    assert state_of(person, made) == status.State.VALID
    monkeypatch.setattr(timezone, "now", lambda: moment + timedelta(days=366))
    assert state_of(person, made) == status.State.OPEN


def test_new_content_version_reopens(turnen):
    made = template(turnen)
    person = trainer(turnen)
    user = f.user_of(person)
    old = declarations.give(person, made, user)
    catalog.add_version(made, "Ganz neuer Inhalt.", True, None)
    assert state_of(person, made) == status.State.OPEN
    new = declarations.give(person, made, user)
    old.refresh_from_db()
    assert (old.version.number, new.version.number) == (1, 2)
    assert state_of(person, made) == status.State.VALID


def test_text_change_keeps_answer(turnen):
    made = template(turnen)
    person = trainer(turnen)
    declarations.give(person, made, f.user_of(person))
    catalog.add_version(made, "Tippfehler behoben.", False, None)
    entry = status.for_person(person)[0]
    assert entry.state == status.State.VALID
    assert entry.answer.version.number == 1


def test_read_version_must_be_current(turnen):
    made = template(turnen)
    person = trainer(turnen)
    user = f.user_of(person)
    catalog.add_version(made, "Neu.", True, None)
    with pytest.raises(declarations.DeclarationError):
        declarations.give(person, made, user, read_version=1)
    assert not Declaration.objects.exists()


def test_who_may_answer(turnen):
    made = template(turnen)
    parent = f.member(turnen, first="Petra", birth=adult())
    parent_user = f.user_of(parent)

    grown = trainer(turnen)
    grown_user = f.user_of(grown)
    child = trainer(turnen, birth=minor(), first="Kim")
    child_user = f.user_of(child)
    unknown = trainer(turnen, first="Uli")
    unknown.birth_date = None
    unknown.save()
    unknown_user = f.user_of(unknown)
    without_user = trainer(turnen, first="Ohne")
    f.represent(parent, grown, child, unknown, without_user)

    assert declarations.can_answer(grown_user, grown)
    assert not declarations.can_answer(parent_user, grown)
    assert not declarations.can_answer(child_user, child)
    assert declarations.can_answer(parent_user, child)
    assert declarations.can_answer(unknown_user, unknown)  # nicht bekannt minderjährig
    assert not declarations.can_answer(parent_user, unknown)
    assert declarations.can_answer(parent_user, without_user)

    with pytest.raises(PermissionDenied):
        declarations.give(child, made, child_user)

    head = f.client_of(leader(turnen))
    assert head.get(url(made, grown)).status_code == 403
    assert head.post(url(made, grown), {"version": "1"}).status_code == 403
    stranger = f.client_of(f.user_of(f.member(turnen, first="Fremd", birth=adult())))
    assert stranger.get(url(made, grown)).status_code == 404
    assert stranger.post(url(made, grown), {"version": "1"}).status_code == 404
    assert f.client_of(parent_user).get(url(made, grown)).status_code == 403
    assert f.client_of(child_user).get(url(made, child)).status_code == 403
    assert not Declaration.objects.exists()

    assert f.client_of(parent_user).get(url(made, child)).status_code == 200
    response = f.client_of(parent_user).post(url(made, child), {"version": "1"})
    assert response.status_code == 302
    assert Declaration.objects.get().given_by == parent_user


def test_page_shows_text_and_gives(turnen):
    made = template(turnen)
    person = trainer(turnen)
    client = f.client_of(f.user_of(person))
    page = client.get(url(made, person)).content.decode()
    for part in ("Ehrenkodex", "Version 1", "Ich verhalte mich fair.", "Erklärung abgeben"):
        assert part in page
    response = client.post(url(made, person), {"version": "1"}, follow=True)
    content = response.content.decode()
    assert "Erklärung „Ehrenkodex“ abgegeben." in content
    assert 'type="submit" form="declaration-form"' not in content
    assert Declaration.objects.get().person == person


def test_not_demanded_is_404(turnen, athletics):
    made = template(athletics)
    person = trainer(turnen)
    assert f.client_of(f.user_of(person)).get(url(made, person)).status_code == 404


def test_confirmation_mail_sent(turnen, django_capture_on_commit_callbacks):
    made = template(turnen, cycle=Cycle.YEARLY)
    person = trainer(turnen)
    user = f.user_of(person)
    with django_capture_on_commit_callbacks(execute=True):
        declarations.give(person, made, user)
    assert [m.to for m in mail.outbox] == [[user.email]]
    message = mail.outbox[0]
    assert "Erklärung abgegeben: Ehrenkodex" in message.subject
    today = timezone.localdate()
    assert f"{today:%d.%m.%Y}" in message.body
    assert "Version 1" in message.body and f"für das Jahr {today.year}" in message.body
    assert "Ich verhalte mich fair." not in message.body

    child = trainer(turnen, birth=minor(), first="Kim")
    parent = f.member(turnen, first="Petra", birth=adult())
    parent_user = f.user_of(parent)
    f.represent(parent, child)
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        declarations.give(child, made, parent_user)
    assert [m.to for m in mail.outbox] == [[parent_user.email]]
    assert child.display_name in mail.outbox[0].body


@pytest.mark.parametrize(("limit", "shown"), [(Decimal("3000.00"), True), (None, False)])
def test_allowance_shown(turnen, limit, shown):
    club = Club.load()
    club.tax_free_allowance = limit
    club.save()
    made = template(turnen, "Pauschale", Cycle.YEARLY, Feature.TRAINER_ALLOWANCE)
    plain = template(turnen)
    person = trainer(turnen)
    Claim.objects.create(
        person=person,
        department=turnen,
        month=timezone.localdate().replace(month=1, day=1),
        status=ClaimStatus.SUBMITTED,
        submitted_at=timezone.now(),
        total_amount=Decimal("225.00"),
    )
    client = f.client_of(f.user_of(person))
    page = client.get(url(made, person)).content.decode()
    assert ("Bisher abgerechnet 225,00 € von 3.000,00 €" in page) is shown
    assert "Bisher abgerechnet" not in client.get(url(plain, person)).content.decode()


def test_paper_and_delete_by_leader(turnen, athletics, django_capture_on_commit_callbacks):
    made = template(turnen)
    person = trainer(turnen)
    head = leader(turnen)
    admin_person = f.member(turnen, first="Ada", birth=adult())
    f.role(admin_person, RoleKind.DEPARTMENT_ADMIN, turnen)
    admin = f.user_of(admin_person)
    own = f.user_of(person)
    yesterday = timezone.localdate() - timedelta(days=1)

    for user in (admin, own, leader(athletics)):
        with pytest.raises(PermissionDenied):
            declarations.record_paper(person, made, user, yesterday)
    with pytest.raises(declarations.DeclarationError):
        declarations.record_paper(person, made, head, yesterday + timedelta(days=2))
    with django_capture_on_commit_callbacks(execute=True):
        entry = declarations.record_paper(person, made, head, yesterday)
    assert (entry.channel, entry.given_by, entry.recorded_by_name) == (Channel.PAPER, None, head.person.display_name)
    assert timezone.localtime(entry.given_at).date() == yesterday
    assert len(mail.outbox) == 1
    assert state_of(person, made) == status.State.VALID
    with pytest.raises(declarations.DeclarationError):
        declarations.record_paper(person, made, head, yesterday)

    for user in (admin, own):
        with pytest.raises(PermissionDenied):
            declarations.delete(entry, user)
    declarations.delete(entry, head)
    assert not Declaration.objects.exists()
    assert state_of(person, made) == status.State.OPEN


def test_paper_takes_version_of_signing_day(turnen):
    made = template(turnen, cycle=Cycle.YEARLY)
    made.versions.update(created_at=timezone.now() - timedelta(days=800))
    person = trainer(turnen)
    head = leader(turnen)
    catalog.add_version(made, "Neu.", True, None)
    signed = timezone.localdate() - timedelta(days=400)
    entry = declarations.record_paper(person, made, head, signed)
    assert (entry.version.number, entry.year) == (1, signed.year)
    assert state_of(person, made) == status.State.OPEN


def test_who_may_record(turnen, athletics):
    club = template()
    own = template(turnen, "Regeln")
    person = trainer(turnen)
    club_head_person = f.member(first="Vera", birth=adult())
    f.role(club_head_person, RoleKind.CLUB_HEAD)
    club_head = f.user_of(club_head_person)
    club_admin_person = f.member(first="Volker", birth=adult())
    f.role(club_admin_person, RoleKind.CLUB_ADMIN)
    club_admin = f.user_of(club_admin_person)
    head, other = leader(turnen), leader(athletics)
    for made in (club, own):
        assert rights.can_record(club_head, made, person)
        assert rights.can_record(head, made, person)
        assert not rights.can_record(other, made, person)
        assert not rights.can_record(club_admin, made, person)


def test_own_record_follows_approval_rule(turnen):
    club = template()
    own = template(turnen, "Regeln")
    head = leader(turnen)
    person = head.person
    f.role(person, RoleKind.TRAINER, turnen)
    assert not rights.can_record(head, own, person)
    RoleAssignment.objects.filter(person=person, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert rights.can_record(head, own, person)
    assert not rights.can_record(head, club, person)


def test_paper_and_delete_pages(turnen):
    made = template(turnen)
    person = trainer(turnen)
    head = f.client_of(leader(turnen))
    own = f.client_of(f.user_of(person))
    paper = url(made, person, "compliance_declaration_paper")
    assert own.get(paper).status_code == 403
    stranger = f.client_of(f.user_of(f.member(turnen, first="Fremd", birth=adult())))
    assert stranger.get(paper).status_code == 404
    assert "Unterschrieben am" in head.get(paper).content.decode()
    response = head.post(paper, {"given_on": timezone.localdate().isoformat()})
    assert response.status_code == 302
    entry = Declaration.objects.get()
    assert "auf Papier" in head.get(paper).content.decode()

    delete = reverse("compliance_declaration_delete", args=[entry.pk])
    assert stranger.post(delete, {"confirmed": "1"}).status_code == 404
    assert own.post(delete, {"confirmed": "1"}).status_code == 403
    assert head.get(delete).status_code == 405
    assert head.post(delete).url == f"{paper}?loeschen={entry.pk}"
    assert head.post(delete, {"confirmed": "1"}).url == paper
    assert not Declaration.objects.exists()


def test_declarations_audited(turnen):
    made = template(turnen)
    person, other = trainer(turnen), trainer(turnen, first="Tina")
    head = leader(turnen)
    given = declarations.give(person, made, f.user_of(person))
    declarations.record_paper(other, made, head, timezone.localdate())
    declarations.delete(given, head)
    rows = AuditEntry.objects.filter(action__startswith="declaration_").order_by("pk")
    assert [(row.action, row.person_id) for row in rows] == [
        ("declaration_give", person.pk),
        ("declaration_paper", other.pk),
        ("declaration_delete", person.pk),
    ]
    assert not any("fair" in row.summary for row in rows)


def test_version_usage_registered(turnen):
    made = template(turnen, cycle=Cycle.YEARLY)
    person = trainer(turnen)
    declarations.give(person, made, f.user_of(person))
    version = made.versions.get()
    assert catalog.has_answers(version)
    with pytest.raises(catalog.CatalogError):
        catalog.edit_version(version, "Anders", None)
    with pytest.raises(catalog.CatalogError):
        catalog.delete_version(version, None)
    with pytest.raises(catalog.CatalogError):
        catalog.update_template(made, {"cycle": Cycle.ONCE}, None)


def test_export_and_person_deletion(turnen):
    made = template(turnen)
    person = trainer(turnen)
    declarations.give(person, made, f.user_of(person))
    exported = event_services.export_person(person)
    part = exported["Erklärungen, Nachweise und Einwilligungen"]["Erklärungen"]
    assert (part[0]["Vorlage"], part[0]["Version"], part[0]["Weg"]) == ("Ehrenkodex", 1, "im Portal")
    person.user.delete()
    person.claims.all().delete()
    person.delete()
    assert not Declaration.objects.exists()


def test_mail_goes_to_those_who_may_answer(turnen, django_capture_on_commit_callbacks):
    made = template(turnen)
    child = trainer(turnen, birth=minor(), first="Kim")
    f.user_of(child)
    parent = f.member(turnen, first="Petra", birth=adult())
    parent_user = f.user_of(parent)
    f.represent(parent, child)
    assert declarations.answerers(child) == [parent_user]
    with django_capture_on_commit_callbacks(execute=True):
        declarations.give(child, made, parent_user)
    assert [m.to for m in mail.outbox] == [[parent_user.email]]


def test_answerers_without_birth_date_and_without_user(turnen):
    parent = f.member(turnen, first="Petra", birth=adult())
    parent_user = f.user_of(parent)
    unknown = trainer(turnen, first="Uli")
    unknown.birth_date = None
    unknown.save()
    without_user = trainer(turnen, first="Ohne")
    f.represent(parent, unknown, without_user)
    assert declarations.answerers(without_user) == [parent_user]
    assert declarations.answerers(unknown) == [parent_user]
    own = f.user_of(unknown)
    unknown.refresh_from_db()
    assert declarations.answerers(unknown) == [own]
    own.is_active = False
    own.save()
    unknown.refresh_from_db()
    assert declarations.answerers(unknown) == [parent_user]


def test_admin_cannot_delete_declaration_but_person(turnen, client):
    made = template(turnen)
    person = trainer(turnen)
    entry = declarations.give(person, made, f.user_of(person))
    boss = f.member(first="Root", birth=adult())
    f.role(boss, RoleKind.CLUB_ADMIN)
    root = f.user_of(boss)
    root.is_staff = root.is_superuser = True
    root.save()
    client.force_login(root)
    delete = reverse("admin:compliance_declaration_delete", args=[entry.pk])
    assert client.post(delete, {"post": "yes"}).status_code == 403
    client.post(
        reverse("admin:compliance_declaration_changelist"),
        {"action": "delete_selected", "_selected_action": [entry.pk], "post": "yes"},
    )
    assert Declaration.objects.exists()
    # Das Löschen der Person nimmt die Erklärungen weiter mit.
    other = trainer(turnen, first="Tina")
    declarations.record_paper(other, made, leader(turnen), timezone.localdate())
    response = client.post(reverse("admin:people_person_delete", args=[other.pk]), {"post": "yes"})
    assert response.status_code == 302
    assert not Declaration.objects.filter(person_id=other.pk).exists()


def test_double_submit_reports_already_given(turnen, monkeypatch):
    made = template(turnen)
    person = trainer(turnen)
    user = f.user_of(person)
    declarations.give(person, made, user)
    stale = status.Entry(made, person, status.State.OPEN)  # Stand vor dem ersten Klick
    monkeypatch.setattr(declarations, "_demanded", lambda *args: stale)
    with pytest.raises(declarations.DeclarationError, match="schon abgegeben"):
        declarations.give(person, made, user)
    assert Declaration.objects.count() == 1


def test_given_declaration_stays_visible(turnen):
    made = template(turnen)
    person = trainer(turnen)
    user = f.user_of(person)
    declarations.give(person, made, user)
    made.is_active = False
    made.save()
    response = f.client_of(user).get(url(made, person))
    content = response.content.decode()
    assert response.status_code == 200
    assert "Ich verhalte mich fair." in content and "Abgegeben am" in content
    assert 'form="declaration-form"' not in content and "gültig" not in content
    assert f.client_of(user).post(url(made, person), {"version": "1"}).status_code == 404


def test_paper_page_has_back_link(turnen):
    made = template(turnen)
    person = trainer(turnen)
    head = f.client_of(leader(turnen))
    content = head.get(url(made, person, "compliance_declaration_paper")).content.decode()
    assert f'href="{reverse("people:detail", args=[person.pk])}"' in content
