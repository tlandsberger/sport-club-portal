"""Nacharbeiten zu PR #15, Teil B: Zwischenstand, eigene Anträge, fehlendes Mandat, „Zu tun“, Seitenaufteilung."""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.accounts.tests.factories import make_user
from portal.core import scheduler, todo
from portal.membership import mandates, request_views, resignation, resignation_views, services
from portal.membership.models import Mandate, MembershipRequest, RequestStatus, Resignation
from portal.people.models import ClubMembership, DepartmentMembership, Person, Representation, RoleKind

from .test_apply import ADULT, _adult, _data
from .test_decide import _all, _decide, _public
from .test_resignation_views import _rule

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


# B1: Zwischenstand verfällt ohne weiteren Aufruf


def _session(**values) -> str:
    store = SessionStore()
    store.update(values)
    store.create()
    return store.session_key


def _state(age: float) -> dict:
    return {"at": time.time() - age, "applicant": {"first_name": "Kim"}}


def test_periodic_job_removes_stale_form_states_only():
    old, fresh = services.FORM_STATE_MAX_AGE + 60, 60
    key = _session(membership_apply_own=_state(old), membership_apply=_state(fresh), _auth_user_id="7", other="bleibt")
    public = _session(membership_apply=_state(old))
    untouched = _session(other="x")
    expired = _session(membership_apply=_state(old))
    Session.objects.filter(pk=expired).update(expire_date=timezone.now() - timedelta(seconds=1))
    before = {row.pk: (row.session_data, row.expire_date) for row in Session.objects.all()}

    assert services.expire_form_states_job in scheduler._periodic
    services.expire_form_states_job()

    data = SessionStore(session_key=key).load()
    assert "membership_apply_own" not in data
    assert set(data) == {"membership_apply", "_auth_user_id", "other"}
    assert SessionStore(session_key=public).load() == {}
    assert Session.objects.get(pk=key).expire_date == before[key][1]
    assert Session.objects.get(pk=untouched).session_data == before[untouched][0]
    assert Session.objects.get(pk=expired).session_data == before[expired][0]


# B2: eigener Antrag eines Vereinsleiters

WAITING = (
    "Zurzeit gibt es keinen anderen Vereinsleiter. Der Antrag bleibt liegen, bis es einen weiteren gibt. Ernenne "
    "einen weiteren Vereinsleiter oder bitte einen Vereinsadministrator darum."
)


def _own_request(open_club, head):
    head.person.birth_date = ADULT
    head.person.save()
    return services.submit_own(head.person, _data(open_club), by=head)


def test_own_request_of_sole_head_says_it_waits(open_club, users, client_for):
    found = _own_request(open_club, users["club_head"])
    url = reverse("membership_request", args=[found.pk])
    page = client_for("club_head").get(url).text
    assert "Darüber entscheidet ein anderer Vereinsleiter." in page and WAITING in page

    other = make_user("zweite-leitung@example.org", RoleKind.CLUB_HEAD, first_name="Zora")
    page = client_for("club_head").get(url).text
    assert "Darüber entscheidet ein anderer Vereinsleiter." in page and WAITING not in page

    other.is_active = False
    other.save()
    assert WAITING in client_for("club_head").get(url).text


# B3: Annahme ohne laufendes Mandat

NO_MANDATE = "Mit der Annahme entsteht keine Mitgliedschaft mit laufendem SEPA-Mandat"


def _without_new_mandate(open_club, users, turnen):
    """Antrag unter „Ich“ mit laufendem Mandat, das vor der Entscheidung endet."""
    user = users["athletics_member"]
    member = _adult(user.person)
    stored = mandates.record_paper(
        member, "Kim Muster", "DE89370400440532013000", "", timezone.localdate(), by=users["club_head"]
    )
    found = services.submit_own(member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=user)
    assert not found.iban_encrypted
    return member, stored, found


def test_hint_when_acceptance_leaves_no_running_mandate(open_club, users, turnen, client_for):
    _member, stored, found = _without_new_mandate(open_club, users, turnen)
    url = reverse("membership_request", args=[found.pk])
    page = client_for("club_head").get(url).text
    assert NO_MANDATE not in page and "gilt weiter" in page

    Mandate.objects.filter(pk=stored.pk).update(ended_on=timezone.localdate() - timedelta(days=1))
    page = client_for("club_head").get(url).text
    assert NO_MANDATE in page and "gilt weiter" not in page

    decided = _decide(found, users["club_head"])
    assert any("Es gibt kein laufendes SEPA-Mandat." in note for note in decided.notes)


def test_no_mandate_hint_with_running_or_new_mandate(open_club, users, turnen, client_for):
    _, _, found = _without_new_mandate(open_club, users, turnen)
    assert not any("SEPA-Mandat" in note for note in _decide(found, users["club_head"]).notes)
    public = _public(open_club)
    assert NO_MANDATE not in client_for("club_head").get(reverse("membership_request", args=[public.pk])).text
    assert not any("kein laufendes SEPA-Mandat" in note for note in _decide(public, users["club_head"]).notes)


def test_hint_after_resignation_entered_for_the_past(open_club, users, turnen, client_for):
    """Weg der E2E-Spec: Papiermandat von früher, Antrag unter „Ich“, dann ein Austritt mit altem Eingang."""
    user, head = users["athletics_member"], users["club_head"]
    member = _adult(user.person)
    ClubMembership.objects.filter(person=member).update(joined_on=date(2020, 1, 1))
    DepartmentMembership.objects.filter(person=member).update(joined_on=date(2020, 1, 1))
    mandates.record_paper(member, "Kim Muster", "DE89370400440532013000", "", date(2020, 1, 2), by=head)
    found = services.submit_own(member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=user)
    resignation.declare(member, None, by=head, received=date(timezone.localdate().year - 1, 1, 15))
    url = reverse("membership_request", args=[found.pk])
    assert NO_MANDATE in client_for("club_head").get(url).text
    decided = _decide(found, head, items=_all(found, accept=False, reason="Beendet."))
    assert decided.status == RequestStatus.REJECTED and not decided.notes


# B4: „Zu tun“ erkennt eigene Sachen wie Seite und Service


def _request_for(open_club, first_name, birth, **over):
    applicant = _data(open_club)["applicant"] | {
        "first_name": first_name,
        "last_name": "Zwilling",
        "birth_date": birth,
        "email": over.pop("email", f"{first_name.lower()}@example.org"),
    }
    return _public(open_club, applicant=applicant, **over)


def test_todo_excludes_own_matters_by_name_and_birth_date(open_club, users):
    head = users["club_head"]
    head.person.last_name, head.person.birth_date = "Zwilling", ADULT
    head.person.save()
    child = Person.objects.create(first_name="Mika", last_name="Zwilling", birth_date=date(1995, 5, 5))
    Representation.objects.create(representative=head.person, represented=child)
    mine = [
        _request_for(open_club, head.person.first_name.upper(), ADULT),
        _request_for(open_club, "mika", date(1995, 5, 5)),
    ]
    foreign = _request_for(open_club, "Nora", ADULT)

    user = User.objects.get(pk=head.pk)
    assert [services.is_own_matter(user, found) for found in [*mine, foreign]] == [True, True, False]
    assert services.open_request_count(user) == 1
    assert "Mitgliedsantrag entscheiden" in [item.text for item in todo.collect(user)]


def test_own_matter_matches_duplicate_lists(open_club, users):
    """Die Prüfung ohne Abfragen trifft dieselben Personen wie ``duplicates``/``guardian_duplicates``."""
    head = users["club_head"]
    head.person.first_name, head.person.last_name, head.person.birth_date = "Öz", "Zwilling", ADULT
    head.person.save()
    for name in ("Öz", "öz", "ÖZ"):
        found = _request_for(open_club, name, ADULT, email=f"x{len(MembershipRequest.objects.all())}@example.org")
        expected = head.person in services.duplicates(found)
        assert services.is_own_matter(head, found) is expected, name


def test_open_request_count_query_count_fixed(open_club, users):
    def count():
        user = User.objects.get(pk=users["club_head"].pk)
        with CaptureQueriesContext(connection) as queries:
            services.open_request_count(user)
        return len(queries)

    _request_for(open_club, "Nora", ADULT)
    small = count()
    _request_for(open_club, "Frida", ADULT)
    _request_for(open_club, "Paul", ADULT)
    assert count() == small


# B6: Seitenaufteilung


def test_decided_requests_are_paginated(open_club, users, client_for, monkeypatch):
    monkeypatch.setattr(request_views, "DECIDED_PER_PAGE", 1)
    for name in ("Nora", "Frida"):
        _decide(_request_for(open_club, name, ADULT), users["club_head"])
    _request_for(open_club, "Paul", ADULT)
    _request_for(open_club, "Rita", ADULT)
    url = reverse("membership_requests")
    open_page = client_for("club_head").get(url).text
    assert "Paul Zwilling" in open_page and "Rita Zwilling" in open_page and 'rel="next"' not in open_page
    first = client_for("club_head").get(url + "?stand=entschieden").text
    assert "Frida Zwilling" in first and "Nora Zwilling" not in first and "Seite 1 von 2" in first
    assert "stand=entschieden&amp;seite=2" in first
    second = client_for("club_head").get(url + "?stand=entschieden&seite=2").text
    assert "Nora Zwilling" in second and "Frida Zwilling" not in second


def test_resignations_keep_new_ones_and_paginate_the_rest(users, client_for, monkeypatch):
    monkeypatch.setattr(resignation_views, "DONE_PER_PAGE", 1)
    _rule()
    today = timezone.localdate()

    def entry(first_name, **over):
        person = Person.objects.create(first_name=first_name, last_name="Seite")
        return Resignation.objects.create(person=person, received_on=today, left_on=today, **over)

    entry("Alt", acknowledged_at=timezone.now())
    entry("Weg", withdrawn_at=timezone.now())
    entry("Neueins")
    entry("Neuzwei")
    url = reverse("membership_resignations")
    first = client_for("club_head").get(url).text
    assert "Neueins Seite" in first and "Neuzwei Seite" in first and "Seite 1 von 2" in first
    assert "Weg Seite" in first and "Alt Seite" not in first
    second = client_for("club_head").get(url + "?seite=2").text
    assert "Neueins Seite" in second and "Neuzwei Seite" in second
    assert "Alt Seite" in second and "Weg Seite" not in second


def test_current_resignation_across_pages(users, client_for, child, monkeypatch):
    """Ein älterer Austritt derselben Person auf einer anderen Seite gilt nicht als der geltende."""
    monkeypatch.setattr(resignation_views, "DONE_PER_PAGE", 1)
    _rule()
    old = resignation.declare(child, None, by=users["parent"])
    Resignation.objects.filter(pk=old.pk).update(acknowledged_at=timezone.now())
    newer = Resignation.objects.create(
        person=child,
        received_on=old.received_on,
        left_on=old.left_on,
        joined_on=old.joined_on,
        acknowledged_at=timezone.now(),
    )
    url = reverse("membership_resignations")
    first = client_for("club_head").get(url).text
    second = client_for("club_head").get(url + "?seite=2").text
    assert reverse("membership_resignation_date", args=[newer.pk]) in first
    assert reverse("membership_resignation_date", args=[old.pk]) not in second
