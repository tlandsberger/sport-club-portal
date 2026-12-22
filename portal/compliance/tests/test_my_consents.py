"""Einwilligungen unter „Meine Daten“ und die eigene Seite je Person und Vorlage (Spec 5.4, 5.6)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from portal.compliance import catalog, consents
from portal.compliance.models import Audience, ConsentRecord, Kind
from portal.core.models import AuditEntry
from portal.events.tests import factories as f
from portal.people import services as people
from portal.people.models import DepartmentMembership

pytestmark = pytest.mark.django_db


def consent(department=None, audiences=(Audience.CLUB_MEMBERS,), name="Fotos", text="Text über Fotos"):
    data = {"kind": Kind.CONSENT, "name": name, "audience": list(audiences), "is_active": True}
    made = catalog.create_template(department, data, None)
    catalog.add_version(made, text, True, None)
    return made


def born(years):
    return date(timezone.localdate().year - years, 1, 1)


def person_with_user(first, birth, *departments):
    person = f.member(*departments, first=first, birth=birth)
    return person, f.user_of(person)


@pytest.fixture
def family(db):
    """Elternteil (volljährig) und Kind (minderjährig, ohne Benutzer)."""
    parent, parent_user = person_with_user("Petra", born(40))
    kid = f.member(first="Kira", birth=born(10))
    people.link_representative(parent, kid, None)
    return parent, parent_user, kid


def login(client, user):
    client.force_login(user)
    return client


def my_data(client, person):
    return client.get(reverse("people:my_data"), {"person": person.pk})


def page_url(person, template):
    return reverse("compliance_consent", args=[person.pk, template.pk])


def post(client, person, template, granted, version=1, **extra):
    return client.post(page_url(person, template), {"granted": granted, "version": version, **extra})


def test_my_data_shows_consents_for_person_and_represented(client, family):
    parent, parent_user, kid = family
    photos = consent()
    login(client, parent_user)
    for person in (parent, kid):
        content = my_data(client, person).content.decode()
        assert 'id="einwilligungen"' in content
        assert page_url(person, photos) in content
        assert "Lesen und entscheiden" in content
        assert "offen" in content
    consents.answer(kid, photos, True, parent_user, read_version=1)
    content = my_data(client, kid).content.decode()
    assert "eingewilligt" in content
    assert "im Portal" in content
    assert f"{timezone.localdate():%d.%m.%Y}" in content
    consents.answer(kid, photos, False, parent_user, read_version=1)
    assert "widerrufen" in my_data(client, kid).content.decode()
    consents.answer(parent, photos, False, parent_user, read_version=1)
    content = my_data(client, parent).content.decode()
    assert "abgelehnt" in content and "widerrufen" not in content


def test_my_data_read_only_for_adult_with_own_user(client, family):
    _parent, parent_user, kid = family
    kid.birth_date = born(30)
    kid.save()
    kid_user = f.user_of(kid)
    photos = consent()
    consents.answer(kid, photos, True, kid_user, read_version=1)
    content = my_data(login(client, parent_user), kid).content.decode()
    assert f"{kid} entscheidet selbst." in content
    assert "eingewilligt" in content
    assert page_url(kid, photos) not in content
    page = client.get(page_url(kid, photos))
    assert page.status_code == 200
    assert 'name="granted"' not in page.content.decode()
    assert post(client, kid, photos, "0", confirmed="1").status_code == 403


def test_minor_with_own_user_sees_only(client, family):
    _parent, _parent_user, kid = family
    kid_user = f.user_of(kid)
    photos = consent()
    content = my_data(login(client, kid_user), kid).content.decode()
    assert "Über deine Einwilligungen entscheidet" in content
    assert page_url(kid, photos) not in content
    # Sobald das Kind einen Benutzer hat, aber minderjährig ist, antwortet weiter der Vertreter.
    assert 'name="granted"' not in client.get(page_url(kid, photos)).content.decode()
    assert post(client, kid, photos, "1").status_code == 403


def test_consent_page_rights(client, users, turnen, family):
    parent, parent_user, kid = family
    f.member(turnen, first="Tom", birth=born(30))
    own = consent(turnen, [Audience.DEPARTMENT_MEMBERS], "Turnen-Fotos")
    member, member_user = person_with_user("Mona", born(30), turnen)

    assert login(client, member_user).get(page_url(member, own)).status_code == 200
    for leader in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        login(client, users[leader])
        assert client.get(page_url(member, own)).status_code == 403
        assert post(client, member, own, "1").status_code == 403
    for stranger in (users["athletics_member"], parent_user):
        login(client, stranger)
        assert client.get(page_url(member, own)).status_code == 404
        assert post(client, member, own, "1").status_code == 404
    # Vorlage betrifft die Person nicht und es gibt keinen Eintrag.
    assert login(client, parent_user).get(page_url(kid, own)).status_code == 404
    declaration = catalog.create_template(
        None, {"kind": Kind.DECLARATION, "name": "Kodex", "audience": ["trainers"], "cycle": "once"}, None
    )
    assert client.get(page_url(parent, declaration)).status_code == 404
    assert not ConsentRecord.objects.exists()


def test_answer_and_withdraw_via_page(client, family):
    _parent, parent_user, kid = family
    photos = consent()
    url = page_url(kid, photos)
    login(client, parent_user)
    content = client.get(url).content.decode()
    assert "Text über Fotos" in content and "Version 1" in content
    assert "Einwilligen" in content and "Ablehnen" in content and "Widerrufen" not in content

    assert post(client, kid, photos, "1").url == url
    content = client.get(url).content.decode()
    assert "Widerrufen" in content and "Ablehnen" not in content

    # Ohne Rückfrage kein Widerruf (ohne JavaScript zeigt die Seite den Dialog offen).
    response = post(client, kid, photos, "0")
    assert response.url == url + "?widerrufen=1"
    assert ConsentRecord.objects.count() == 1
    assert " open>" in client.get(response.url).content.decode()

    post(client, kid, photos, "0", confirmed="1")
    assert [row.granted for row in ConsentRecord.objects.order_by("pk")] == [True, False]
    content = client.get(url).content.decode()
    assert "widerrufen" in content and "Verlauf" in content and "im Portal" in content
    post(client, kid, photos, "1")
    assert ConsentRecord.objects.count() == 3


def test_outdated_version_is_refused(client, family):
    _parent, parent_user, kid = family
    photos = consent()
    catalog.add_version(photos, "Neuer Text", True, None)
    login(client, parent_user)
    response = client.post(page_url(kid, photos), {"granted": "1", "version": 1}, follow=True)
    assert "neue Version" in response.content.decode()
    assert not ConsentRecord.objects.exists()
    assert client.post(page_url(kid, photos), {"version": 2}).status_code == 400


# Widerruf, auch wenn die Einwilligung nicht mehr abgefragt wird (so einfach wie die Erteilung)


def deactivate_template(template, person, turnen):
    template.is_active = False
    template.save()


def deactivate_department(template, person, turnen):
    turnen.is_active = False
    turnen.save()


def leave(template, person, turnen):
    person.department_memberships.update(left_on=timezone.localdate() - timedelta(days=1))


RETIRE = [deactivate_template, deactivate_department, leave]
HINT = "Diese Einwilligung wird nicht mehr abgefragt."


def retired_consent(turnen, family, retire):
    """Kind mit erteilter Einwilligung der Abteilung, die danach nicht mehr abgefragt wird."""
    _, parent_user, kid = family
    DepartmentMembership.objects.create(person=kid, department=turnen, joined_on=date(2020, 1, 1))
    photos = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    consents.answer(kid, photos, True, parent_user, read_version=1)
    retire(photos, kid, turnen)
    turnen.refresh_from_db()
    photos.refresh_from_db()
    return photos


def stored():
    return [(row.granted, row.channel) for row in ConsentRecord.objects.order_by("pk")]


@pytest.mark.parametrize("retire", RETIRE)
def test_withdraw_retired_consent_via_page(client, turnen, family, retire):
    _, parent_user, kid = family
    photos = retired_consent(turnen, family, retire)
    url = page_url(kid, photos)
    login(client, parent_user)
    section = my_data(client, kid).content.decode()
    assert url in section and HINT in section and "Widerrufen" in section
    assert "Lesen und entscheiden" not in section

    content = client.get(url).content.decode()
    assert f"{HINT} Du kannst sie widerrufen." in content and "Widerrufen" in content
    assert "Einwilligen" not in content and "Ablehnen" not in content
    # Ein neues Ja bleibt an die Zielgruppe gebunden.
    assert post(client, kid, photos, "1").status_code == 404
    with pytest.raises(consents.ConsentError):
        consents.answer(kid, photos, True, parent_user, read_version=1)

    assert post(client, kid, photos, "0").url == url + "?widerrufen=1"
    assert post(client, kid, photos, "0", confirmed="1").url == url
    assert stored() == [(True, "portal"), (False, "portal")]
    assert AuditEntry.objects.filter(action="consent_decline", summary__endswith="widerrufen").exists()
    content = client.get(url).content.decode()
    assert "widerrufen" in content and 'name="granted"' not in content
    assert 'id="einwilligungen"' not in my_data(client, kid).content.decode()
    # Ohne bestehende Einwilligung keine Ablehnung mehr.
    with pytest.raises(consents.ConsentError):
        consents.answer(kid, photos, False, parent_user, read_version=1)
    assert post(client, kid, photos, "0", confirmed="1").status_code == 404


@pytest.mark.parametrize("retire", RETIRE)
def test_withdraw_retired_consent_on_paper(users, turnen, family, retire):
    _, _, kid = family
    photos = retired_consent(turnen, family, retire)
    today = timezone.localdate()
    by = users["club_head"]
    with pytest.raises(consents.ConsentError):
        consents.record_paper(kid, photos, True, by, today)
    # Bei deaktivierter Abteilung nur noch Vereinsleiter und -administratoren.
    if retire is deactivate_department:
        with pytest.raises(PermissionDenied):
            consents.record_paper(kid, photos, False, users["turnen_head"], today)
    else:
        by = users["turnen_head"]
    consents.record_paper(kid, photos, False, by, today)
    assert stored() == [(True, "portal"), (False, "paper")]
    with pytest.raises(consents.ConsentError):
        consents.record_paper(kid, photos, False, by, today)


def test_retired_consent_is_read_only_for_viewers(client, turnen, family):
    """Wer nicht antwortet, sieht Stand und Hinweis, aber keinen Widerruf."""
    _, _, kid = family
    photos = retired_consent(turnen, family, deactivate_template)
    kid_user = f.user_of(kid)
    login(client, kid_user)
    section = my_data(client, kid).content.decode()
    assert HINT in section and page_url(kid, photos) not in section
    content = client.get(page_url(kid, photos)).content.decode()
    assert HINT in content and 'name="granted"' not in content
    assert post(client, kid, photos, "0", confirmed="1").status_code == 403


def test_second_no_is_a_decline(users, family):
    """Schiebt sich ein älteres Nein auf Papier dazwischen, ist dieses der Widerruf und das spätere eine Ablehnung."""
    _, _, kid = family
    photos = consent()
    version = catalog.current_version(photos)
    version.created_at = timezone.now() - timedelta(days=30)
    version.save(update_fields=["created_at"])
    for granted, days in ((True, 20), (False, 5), (False, 10)):
        day = timezone.localdate() - timedelta(days=days)
        consents.record_paper(kid, photos, granted, users["club_head"], day)
    labels = [row.label for row in consents.history(kid, [photos])[photos.pk]]
    assert labels == ["abgelehnt", "widerrufen", "eingewilligt"]


@pytest.mark.parametrize("after_midnight", [False, True])
def test_answerer_switches_on_18th_birthday(client, family, monkeypatch, after_midnight):
    _parent, parent_user, kid = family
    birthday = timezone.localdate() + timedelta(days=2)
    if (birthday.month, birthday.day) == (2, 29):
        birthday += timedelta(days=1)
    kid.birth_date = birthday.replace(year=birthday.year - 18)
    kid.save()
    kid_user = f.user_of(kid)
    photos = consent()
    consents.answer(kid, photos, True, parent_user, read_version=1)
    login(client, parent_user)
    midnight = timezone.make_aware(datetime.combine(birthday, time.min))
    moment = midnight + timedelta(minutes=30 if after_midnight else -30)
    monkeypatch.setattr(timezone, "now", lambda: moment)

    response = post(client, kid, photos, "0", confirmed="1")
    assert response.status_code == (403 if after_midnight else 302)
    # Am Vortag steht das neue Nein; ab dem Geburtstag gilt die Einwilligung der Eltern weiter.
    latest = consents.current([kid.pk], [photos])[(kid.pk, photos.pk)]
    assert latest.granted is after_midnight
    assert ConsentRecord.objects.count() == (1 if after_midnight else 2)
    login(client, kid_user)
    assert post(client, kid, photos, "0", confirmed="1").status_code == (302 if after_midnight else 403)


def test_no_section_without_templates(client, family):
    _parent, parent_user, kid = family
    login(client, parent_user)
    assert "Einwilligungen" not in my_data(client, kid).content.decode()
    consent(audiences=[Audience.GUESTS])  # betrifft die Person nicht
    assert "Einwilligungen" not in my_data(client, kid).content.decode()


def test_my_data_sections_register_once(client, family):
    parent, parent_user, kid = family
    saved = people.snapshot_my_data_sections()

    def section(request, person):
        return "<p>Zusatz-Abschnitt</p>" if person == kid else None

    try:
        people.register_my_data_section(section)
        people.register_my_data_section(section)
        content = my_data(login(client, parent_user), kid).content.decode()
        assert content.count("Zusatz-Abschnitt") == 1
        assert "Zusatz-Abschnitt" not in my_data(client, parent).content.decode()
    finally:
        people.restore_my_data_sections(saved)


# Doppelt abgeschickt, veraltete Version beim Widerruf, Sicht vor Recht


def test_double_withdraw_stores_one_entry(client, family):
    _parent, parent_user, kid = family
    photos = consent()
    login(client, parent_user)
    post(client, kid, photos, "1")
    post(client, kid, photos, "0", confirmed="1")
    response = client.post(page_url(kid, photos), {"granted": "0", "version": 1, "confirmed": "1"}, follow=True)
    content = response.content.decode()
    assert "Einwilligung „Fotos“ ist schon so gespeichert." in content
    assert "Einwilligung „Fotos“ abgelehnt." not in content
    assert [row.granted for row in ConsentRecord.objects.order_by("pk")] == [True, False]
    assert AuditEntry.objects.filter(action__startswith="consent_").count() == 2


def test_double_grant_via_service_returns_existing_entry(family):
    _parent, parent_user, kid = family
    photos = consent()
    first = consents.answer(kid, photos, True, parent_user, read_version=1)
    assert not first.unchanged
    again = consents.answer(kid, photos, True, parent_user, read_version=1)
    assert again.pk == first.pk and again.unchanged
    assert ConsentRecord.objects.count() == 1


def test_withdraw_with_outdated_version(client, family):
    """Widerrufen geht auch, wenn seit dem Laden der Seite eine neue Version dazukam."""
    _parent, parent_user, kid = family
    photos = consent()
    login(client, parent_user)
    post(client, kid, photos, "1")
    catalog.add_version(photos, "Tippfehler behoben", False, None)
    response = client.post(page_url(kid, photos), {"granted": "0", "version": 1, "confirmed": "1"}, follow=True)
    content = response.content.decode()
    assert "Einwilligung „Fotos“ widerrufen." in content and "neue Version" not in content
    latest = ConsentRecord.objects.latest("pk")
    assert (latest.granted, latest.version.number) == (False, 2)


def test_consent_page_hides_foreign_persons_from_department_leaders(client, users, turnen, athletics):
    """Wer die Person nicht sieht, erfährt nichts über sie, auch wenn er zur Vorlage Papier erfassen dürfte."""
    own = consent(turnen, [Audience.DEPARTMENT_MEMBERS], "Turnen-Fotos")
    foreign = f.member(athletics, first="Fremd", birth=born(30))
    for name in ("turnen_head", "turnen_admin"):
        login(client, users[name])
        assert client.get(page_url(foreign, own)).status_code == 404
        assert post(client, foreign, own, "1").status_code == 404
